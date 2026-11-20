"""종단 확인(2026-11-16 2차) 시각 문제 코드 검사 — 말로 쓴 시각의 근거, 대본 멘트의 24시각제, '1시간 10분간'.

행사 시각은 test_checks_stage2.make_event(14:00~16:00, 진행 14:00·14:10·15:30·16:00)를 쓴다. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import datetime

from app.checks.module_check import effective_options
from tests.test_checks_stage2 import KST, make_event, s2


def _clock(doc: str, module_id: str = "press", event=None):
    fs = s2(doc, event=event, opts=effective_options(module_id), module_id=module_id)
    return [f for f in fs if f.kind == "근거 없는 시각"]


# ---- 1. 말로 쓴 시각의 근거 ----------------------------------------------------------------

def test_spoken_clock_not_in_program_is_warned():
    """진행 14:10~15:30을 '오후 2시 10분부터 2시 30분까지'로 잘못 옮기면 '2시 30분'만 주의."""
    fs = _clock("오후 2시 10분부터 2시 30분까지 사례 발표가 이어진다.")
    assert len(fs) == 1 and fs[0].level == "주의" and "'2시 30분'" in fs[0].message and fs[0].line == 1


def test_spoken_clock_matching_program_is_clean():
    doc = ("행사는 오후 2시부터 4시까지 열린다.\n"
           "오후 2시 10분부터 3시 30분까지 사례 발표, 3시 반부터 질의응답이 이어진다.\n"
           "발표 시간은 2시간이고 1시간 동안 질의응답을 한다.")
    assert _clock(doc) == []


def test_spoken_clock_wrong_period_is_warned():
    """오전·오후를 붙였으면 그 쪽 시각만 본다 — '오전 2시'는 14:00이 아니다."""
    assert len(_clock("행사는 오전 2시에 시작한다.")) == 1


def test_spoken_clock_skips_other_day_lines_and_multiday_events():
    assert _clock("2026. 11. 20.(금) 오전 10시에 사전 회의를 한다.") == []
    multi = make_event(ends_at=datetime(2026, 12, 5, 12, 0, tzinfo=KST))
    assert _clock("둘째 날 오전 9시에 시작한다.", event=multi) == []


def test_spoken_clock_in_scenario_script():
    doc = ("| 순서 | 멘트 | 지문(동작·음향·화면) |\n| --- | --- | --- |\n"
           "| 휴식 | 15분 후인 오후 3시 45분에 다시 시작하겠습니다. | |\n"
           "| 질의응답 | 오후 3시 30분부터 질의응답을 하겠습니다. | |")
    fs = _clock(doc, "scenario")
    assert len(fs) == 1 and fs[0].line == 3 and "3시 45분" in fs[0].message


# ---- 2. 대본 멘트의 24시각제 ---------------------------------------------------------------

SCRIPT = ("| 순서 | 멘트 | 지문(동작·음향·화면) |\n| --- | --- | --- |\n"
          "| 휴식 | 15시 30분까지 쉬신 후 다시 시작하겠습니다. | |\n"
          "| 질의응답 | 15:30부터 질의응답을 하겠습니다. | |\n"
          "| 폐회 | 오후 4시에 마치겠습니다. | |")


def _script_time(doc: str):
    fs = s2(doc, opts=effective_options("scenario"), module_id="scenario")
    return [f for f in fs if f.kind == "시각 표기"]


def test_script_24h_clock_in_ment_is_warned():
    fs = _script_time(SCRIPT)
    assert [f.line for f in fs] == [3, 4]
    assert all(f.level == "주의" and "'오후 3시 30분'" in f.message for f in fs)


def test_script_time_table_outside_ment_untouched():
    """진행표(멘트 열 없음)의 HH:MM은 대본 검사 대상이 아니다."""
    doc = "| 시각 | 순서 |\n| --- | --- |\n| 14:00~14:10 | 개회 |\n| 15:30~16:00 | 질의응답 |"
    assert _script_time(doc) == []


# ---- 3. 보도자료 '1시간 10분간' --------------------------------------------------------------

def test_press_duration_with_hours_is_one_finding_with_full_excerpt():
    fs = [f for f in s2("오후 2시 10분부터 1시간 20분간 사례 발표가 진행된다.",
                        opts=effective_options("press"), module_id="press")
          if f.kind == "시각 표기"]
    assert len(fs) == 1 and "'1시간 20분간'" in fs[0].message


# ---- 4. 지침에 말로 쓴 시각을 준다 ------------------------------------------------------------

def test_press_and_scenario_facts_carry_spoken_times():
    from app.prompting.values import program_table
    ev = make_event()
    table = program_table(ev, include_owner=False, spoken=True)
    assert "말로 쓴 시각" in table.splitlines()[0]
    assert "오후 2시 10분~오후 3시 30분" in table
    assert "말로 쓴 시각" not in program_table(ev, include_owner=False)


# ---- 5. □ 항목 줄 너비(내보내기 줄넘침과 같은 기준) -------------------------------------------

def test_box_item_over_export_width_is_warned():
    """종단 확인 2차: 너비 34짜리 '□ 사용 목적' 줄이 내보내기에서 두 줄로 꺾였다(□ 경계 약 32)."""
    from app.checks.quality import BOX_LINE_MAX, ITEM_LINE_MAX, display_len
    line = "□ 사용 목적: 2026학년도 교육혁신 사업 성과 공유 및 우수 사례 확산을 함"
    assert BOX_LINE_MAX < display_len(line[2:]) <= ITEM_LINE_MAX
    fs = [f for f in s2(line, opts=effective_options("venue"), module_id="venue") if f.kind == "항목 줄 길이"]
    assert len(fs) == 1 and f"{BOX_LINE_MAX}자 이내" in fs[0].message
    ok = "□ 사용 목적: 교육혁신 사업 성과 공유 및 우수 사례 확산"
    assert [f for f in s2(ok, opts=effective_options("venue"), module_id="venue") if f.kind == "항목 줄 길이"] == []
    # ㅇ 항목은 예전 기준 그대로
    assert [f for f in s2("ㅇ " + line[2:], opts=effective_options("plan"), module_id="plan")
            if f.kind == "항목 줄 길이"] == []


def test_box_item_width_boundary_matches_export():
    """□ 31.5까지 한 줄, 32부터 꺾임(kordoc 보고서·계획서 프리셋에서 잰 값)."""
    def warned(body: str) -> bool:
        return bool([f for f in s2("□ " + body, opts=effective_options("venue"), module_id="venue")
                     if f.kind == "항목 줄 길이"])
    assert not warned("가" * 31 + "1")          # 31.5
    assert warned("가" * 32)                    # 32
    assert warned("사용 목적: 학부생 창의적 설계 역량 제고 및 우수 작품 발굴·시상함")   # 실제로 꺾인 줄(32)
