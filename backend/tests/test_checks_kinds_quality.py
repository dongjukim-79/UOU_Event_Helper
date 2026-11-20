"""2단계 마무리(2026-11-16 3차) — 검사 종류 분리와 AI 문장 품질 검사·지침.

- 기존 종류를 빌려 쓰던 검사가 제 종류(근거 없는 시각·내빈·기관명 겹침·항목 줄 길이)로 나온다. 옛 값도 읽힌다.
- 말로 쓴 시간 길이('15분 후'·'3시간 동안')가 진행표 시각으로 잰 길이와 다르면 '시간 길이' 주의.
- 보도자료의 예산 금액은 '보도자료 금액' 주의(공개하는 시상금은 예외).
- '본교 ○○대학교' 겹침은 '기관명 겹침' 주의.
- 지침(사실성 규칙·보도자료·장소 확보)에 위 규칙이 들어 있다.

행사 시각은 test_checks_stage2.make_event(14:00~16:00, 진행 14:00·14:10·15:30·16:00)를 쓴다.
진행표 시각 사이 간격은 10·30·80·90·110·120분이다. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import datetime

from app.checks.guests import check_guest_honorific, check_guest_roles
from app.checks.module_check import check_module_document, effective_options
from app.contracts import Finding, Guest, ScenarioInputs
from tests.test_checks_stage2 import KST, make_event, s2

# ---- 1. 종류 분리와 하위 호환 ---------------------------------------------------------------

NEW_KINDS = ("근거 없는 시각", "시간 길이", "내빈", "기관명 겹침", "항목 줄 길이", "보도자료 금액")


def test_new_kinds_are_valid_and_old_values_still_load():
    for k in NEW_KINDS:
        assert Finding(level="주의", kind=k, message="가짜").kind == k
    # 예전에 저장된 결과(빌려 쓰던 종류)도 그대로 읽힌다
    for old in ("시각 순서", "고정 블록", "상투구", "항목 기호"):
        f = Finding.model_validate({"level": "주의", "kind": old, "message": "옛 결과", "excerpt": "", "line": 1})
        assert f.kind == old


def test_frontend_finding_kind_union_lists_new_kinds():
    from pathlib import Path
    api = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    for k in NEW_KINDS:
        assert f"'{k}'" in api, k


def test_guest_findings_use_guest_kind():
    guests = ScenarioInputs(guests=[Guest(no=1, position="총장", role="축사")])
    assert [f.kind for f in check_guest_roles("내용 없음", guests)] == ["내빈"]
    assert [f.kind for f in check_guest_honorific("〔내빈:1〕께서 축사를 해 주시겠습니다.")] == ["내빈"]


def test_spoken_clock_and_item_length_have_own_kinds():
    fs = s2("오후 2시 10분부터 2시 30분까지 사례 발표가 이어진다.",
            opts=effective_options("press"), module_id="press")
    assert "근거 없는 시각" in [f.kind for f in fs]
    assert "시각 순서" not in [f.kind for f in fs]
    fs = s2("ㅇ " + "가" * 45, opts=effective_options("plan"), module_id="plan")
    assert [f.kind for f in fs if "항목 한 줄" in f.message] == ["항목 줄 길이"]


# ---- 2. 시간 길이 --------------------------------------------------------------------------

def _dur(doc: str, module_id: str = "scenario", event=None):
    fs = s2(doc, event=event, opts=effective_options(module_id), module_id=module_id)
    return [f for f in fs if f.kind == "시간 길이"]


SCRIPT_HEAD = "| 순서 | 멘트 | 지문(동작·음향·화면) |\n| --- | --- | --- |\n"


def test_wrong_minutes_after_is_warned_even_when_clock_is_right():
    """종단 확인 3차: '15분 후인 오후 3시 30분' — 시각은 맞고 길이(실제 간격에 15분 없음)가 틀림."""
    doc = SCRIPT_HEAD + "| 휴식 | 15분 후인 오후 3시 30분에 질의응답을 시작하겠습니다. | |"
    fs = _dur(doc)
    assert len(fs) == 1 and fs[0].level == "주의" and fs[0].line == 3
    assert "'15분 후'" in fs[0].message and "15분 후" in fs[0].excerpt
    # 시각은 진행표에 있으므로 '근거 없는 시각'은 아니다
    assert not [f for f in s2(doc, opts=effective_options("scenario"), module_id="scenario")
                if f.kind == "근거 없는 시각"]


def test_durations_matching_program_are_clean():
    doc = ("10분간 개회를 하고, 1시간 20분간 사례 발표를 한다.\n"
           "질의응답은 30분 동안 이어지고 행사는 2시간 동안 열린다.\n"
           "한 시간 반 동안 발표가 이어진다. 잠시 후 시작합니다. 시간 동안 자리를 지켜 주십시오.")
    assert _dur(doc) == []


def test_wrong_hours_and_hour_minute_durations_are_warned():
    fs = _dur("행사는 3시간 동안 열린다.\n발표는 1시간 10분간 이어진다.\n세 시간 뒤에 마칩니다.\n두 시간 뒤에 마칩니다.")
    assert [f.line for f in fs] == [1, 2, 3]                         # 두 시간(120분)은 행사 길이와 같다
    assert "(3시간)" in fs[0].message and "(1시간 10분)" in fs[1].message and "(3시간)" in fs[2].message
    # '1시간 10분간'은 '10분간'만 따로 잡지 않는다(10분은 진행표 간격이라 맞는 값으로 오해할 수 있다)
    assert "'1시간 10분간'" in fs[1].message


def test_clock_minutes_before_hu_are_not_durations():
    assert _dur("오후 3시 30분 후에는 질의응답이 이어집니다.") == []


def test_duration_check_scope():
    doc = "행사는 3시간 동안 열린다."
    # 보도자료의 '간·동안'은 '시각 표기'가 알린다(같은 구절에 두 번 나오지 않게). '후·뒤'는 '시간 길이'로 본다
    assert _dur(doc, "press") == []
    assert len(_dur("세 시간 뒤에 마칩니다.", "press")) == 1
    assert _dur(doc, "plan") == []                                   # 계획서는 준비·설치 시간을 쓸 수 있다
    multi = make_event(ends_at=datetime(2026, 12, 5, 12, 0, tzinfo=KST))
    assert _dur(doc, event=multi) == []                              # 여러 날 행사
    assert _dur("2026. 11. 20.(금) 사전 회의는 3시간 동안 한다.") == []   # 다른 날 이야기
    assert _dur(doc, event=make_event(ends_at=None, program=[])) == []   # 잴 시각이 하나뿐


def test_press_style_flags_hour_durations_too():
    fs = [f for f in s2("오후 2시부터 3시간 동안 행사가 열린다.\n발표 시간은 2시간이다.",
                        opts=effective_options("press"), module_id="press") if f.kind == "시각 표기"]
    assert len(fs) == 1 and fs[0].line == 1 and "'3시간 동안'" in fs[0].message


# ---- 3. 보도자료 금액 ------------------------------------------------------------------------

def _money(doc: str, module_id: str = "press"):
    return [f for f in s2(doc, opts=effective_options(module_id), module_id=module_id)
            if f.kind == "보도자료 금액"]


def test_press_budget_amount_is_warned():
    # 다과 단가 5,000원은 예산에 있는 금액이라 1단계 '금액'은 통과하지만 보도자료에는 쓰지 않는다
    fs = _money("이번 행사는 예산 280,000원으로 열린다.\n다과는 1인 5,000원이다.\n총 1억 규모 사업이다.")
    assert [f.line for f in fs] == [1, 2, 3] and all(f.level == "주의" for f in fs)
    assert "'280,000원'" in fs[0].message


def test_press_money_only_for_press():
    assert _money("예산 280,000원", "plan") == []
    assert _money("참석 인원은 40명, 1억 5천만 원") != []


def test_press_award_money_allowed_from_plan_awards_or_results():
    ev = make_event()
    doc = "# 보도자료\n\n대상 1팀에는 상금 1,000,000원을 수여한다.\n예산 280,000원이 들었다.\n"
    plan = {"awards": [{"name": "대상", "teams": 1, "prize": 1_000_000}]}
    fs = [f for f in check_module_document("press", doc, ev, {}, related_inputs={"plan": plan})
          if f.kind in ("보도자료 금액", "금액")]
    assert [(f.kind, f.line) for f in fs] == [("보도자료 금액", 4)]
    post = {"mode": "사후", "actual_attendance": 30, "results": [{"text": "대상 1팀 상금 100만 원 수여"}]}
    fs = [f for f in check_module_document("press", doc, ev, post) if f.kind == "보도자료 금액"]
    assert [f.line for f in fs] == [4]
    # 시상 내역이 없으면 상금도 주의
    fs = [f for f in check_module_document("press", doc, ev, {}) if f.kind == "보도자료 금액"]
    assert [f.line for f in fs] == [3, 4]


# ---- 4. '본교'와 기관 이름 겹침 ----------------------------------------------------------------

def test_school_name_overlap_variants():
    doc = ("본교 예시대학교 구성원이 참석함\n"
           "본교(예시대학교) 교직원\n"
           "본교의 예시대학교 학생\n"
           "본교 대학교육혁신원이 주관함\n"
           "본교 교직원과 예시대학교 학생")
    fs = [f for f in s2(doc) if f.kind == "기관명 겹침"]
    assert [f.line for f in fs] == [1, 2, 3] and all(f.level == "주의" for f in fs)
    assert not [f for f in s2(doc) if f.kind == "상투구" and "본교" in f.message]


# ---- 5. 지침 -----------------------------------------------------------------------------

def test_prompts_carry_quality_rules():
    from tests.test_prompting import draft_for

    for mid in ("scenario", "press", "venue", "plan"):
        p, _, _ = draft_for(mid)
        assert "시간 길이('15분 후', '10분간', '3시간 동안', '1시간 10분간')를 직접 계산해 쓰지 않는다" in p.system, mid
        assert "진행 순서 표의 시작·끝 시각만 쓴다" in p.system, mid
        assert "'본교 ○○대학교'" in p.system, mid
    press, _, _ = draft_for("press")
    assert "예산·사업비·단가 같은 금액" in press.system and "공개하는 시상금만 예외" in press.system
    assert "'3시간 동안'" in press.system
    venue, _, _ = draft_for("venue")
    assert "'행사명 개최' 꼴의 짧은 명사형" in venue.system
    assert "□ 사용 목적: 2026 데이터 활용 공유회 개최" in venue.system
    assert "<'행사명 개최' 꼴로 짧게 쓴 사용 목적>" in venue.system
