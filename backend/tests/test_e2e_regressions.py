"""종단 확인(2026-11-16, 당시 OpenAI 호환 공급자로 6종 생성)에서 나온 문제의 회귀 시험.

- 협조 공문: AI가 〔표:협조〕 대신 표를 직접 그려 보충한 블록과 표가 두 번 나옴
- 협조 공문: AI가 '수신자 참조'를 '시설팀장, 홍보팀장 참조'로 바꿔 씀
- 시나리오: '예시원 원장 〔내빈:2〕' → '예시원 원장 예시원 원장 이가상' (이름 칸 겹침)
- 시나리오: AI가 '〔확인 필요: 발표자〕'로 써서 확인 필요 검사에 안 잡힘
- 계획서: 행정사항에 일정표 화면용 안내 '(일찍 예약 권장)'이 그대로 실림
- 장소 확보: 공문 사용 일시를 준비~정리(13:00~18:00)로 바르게 써도 '시작 시각 14:00 없음' 오류
- 바뀜 문구: '내부결재 본문 전자결재 본문 평문'

행사·이름·전화는 모두 지어낸 값이다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.blocks import insert_blocks, required_from_skeleton, strip_boundaries
from app.blocks.generators import doc_task_title, schedule_lines
from app.checks.module_check import _letter_options, check_module_document, effective_options
from app.checks.quality import _CONFIRM
from app.contracts import ExportRecord, PlannedTask
from app.changes.labels import export_label
from app.events.schema import Audience, Event, Organizer, ProgramItem, Venue
from app.pipeline.generate import clean_reply, pin_recipient

KST = timezone(timedelta(hours=9))


def make_event(**kw) -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    base = dict(
        id="e_e2e", title="가상 성과공유회", kind="공유회",
        starts_at=datetime(2026, 12, 10, 14, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, tzinfo=KST),
        venue=Venue(name="가상관 301호", kind="회의실"),
        audience=Audience(description="교직원", capacity=60),
        organizer=Organizer(department="가상학과"),
        program=[ProgramItem(start="14:00", end="14:10", title="개회")],
        created_at=now, updated_at=now,
    )
    base.update(kw)
    return Event(**base)


# ---- 보충한 표 아래 AI가 그린 표 ------------------------------------------------------------

COOP_SKELETON = "# 붙임 1 부서별 업무 협조 요청 내용\n〔표:협조〕\n"
COOP_TABLE = "| 연번 | 부서 | 요청 내용 |\n| --- | --- | --- |\n| 1 | 시설팀 | 마이크 2대 |"


def test_supplemented_table_replaces_ai_drawn_table():
    draft = ("수신  수신자 참조\n\n붙임  1. 부서별 업무 협조 요청 내용 1부.  끝.\n\n"
             "# 붙임 1 부서별 업무 협조 요청 내용\n\n"
             "| 부서 | 요청 사항 |\n| --- | --- |\n| 시설팀 | 마이크 2대 |\n")
    r = insert_blocks(draft, {"표:협조": COOP_TABLE}, required=required_from_skeleton(COOP_SKELETON))
    assert r.supplemented == ["표:협조"]
    plain = strip_boundaries(r.markdown)
    assert "| 부서 | 요청 사항 |" not in plain          # AI 표는 지움
    assert plain.count("시설팀") == 1
    assert "AI가 따로 쓴 표는 지웠습니다" in r.findings[0].message


def test_supplement_keeps_table_mixed_with_prose():
    # 표 말고 다른 글이 섞였으면 건드리지 않는다
    draft = ("# 붙임 1 부서별 업무 협조 요청 내용\n\n요청 내용은 아래와 같습니다.\n\n"
             "| 부서 | 요청 사항 |\n| --- | --- |\n| 시설팀 | 마이크 2대 |\n")
    r = insert_blocks(draft, {"표:협조": COOP_TABLE}, required=required_from_skeleton(COOP_SKELETON))
    assert "| 부서 | 요청 사항 |" in strip_boundaries(r.markdown)
    assert "지웠습니다" not in r.findings[0].message


def test_supplement_stops_at_next_heading():
    draft = ("# 붙임 1 부서별 업무 협조 요청 내용\n\n# 붙임 2 참고\n\n"
             "| 가 | 나 |\n| --- | --- |\n| 1 | 2 |\n")
    r = insert_blocks(draft, {"표:협조": COOP_TABLE}, required=required_from_skeleton(COOP_SKELETON))
    assert "| 가 | 나 |" in strip_boundaries(r.markdown)


# ---- 이름 칸 겹침 ----------------------------------------------------------------------------

def test_inline_block_absorbs_repeated_affiliation():
    draft = ("| 개회 | 먼저 외부 내빈으로 가상연구원 원장 〔내빈:2〕님께서 함께해 주셨습니다. "
             "사회를 맡은 가상학과 조교수 〔사회자〕입니다. |  |\n")
    r = insert_blocks(draft, {"내빈:2": "가상연구원 원장 이가상", "사회자": "가상학과 조교수 김가상"})
    plain = strip_boundaries(r.markdown)
    assert "외부 내빈으로 가상연구원 원장 이가상님께서" in plain
    assert "사회를 맡은 가상학과 조교수 김가상입니다" in plain
    assert plain.count("가상연구원") == 1


def test_inline_block_absorbs_position_only():
    r = insert_blocks("이어서 원장 〔내빈:2〕님의 축사가 있겠습니다.\n", {"내빈:2": "가상연구원 원장 이가상"})
    assert strip_boundaries(r.markdown) == "이어서 가상연구원 원장 이가상님의 축사가 있겠습니다.\n"


def test_inline_block_without_overlap_unchanged():
    r = insert_blocks("일시 … / 사회 〔사회자〕\n", {"사회자": "가상학과 조교수 김가상"})
    assert strip_boundaries(r.markdown) == "일시 … / 사회 가상학과 조교수 김가상\n"
    # 낱말 중간에서 겹치는 꼴은 겹침으로 보지 않는다('부원장' ≠ '원장')
    r2 = insert_blocks("부원장 〔내빈:1〕\n", {"내빈:1": "원장 이가상"})
    assert strip_boundaries(r2.markdown) == "부원장 원장 이가상\n"


def test_inline_dedupe_keeps_boundary_and_refill_safe():
    r = insert_blocks("가상연구원 원장 〔내빈:2〕님\n", {"내빈:2": "가상연구원 원장 이가상"})
    assert r.markdown.startswith("<!-- block:내빈:2 sha=")
    assert r.block_hashes["내빈:2"]


# ---- 〔확인 필요〕 꼴 ------------------------------------------------------------------------

def test_clean_reply_normalizes_bracket_confirm():
    out = clean_reply("첫 번째 발표자 〔확인 필요: 발표자〕의 발표를 시작하겠습니다.")
    assert "[확인 필요: 발표자]" in out and "〔" not in out


def test_confirm_check_catches_marker_bracket_form():
    assert _CONFIRM.search("발표자 〔확인 필요: 발표자〕의") is not None
    assert _CONFIRM.search("[확인 필요: 인용문]") is not None


# ---- 계획서 행정사항 업무 이름 -----------------------------------------------------------------

def _task(key: str, title: str, custom: bool = False) -> PlannedTask:
    d = date(2026, 11, 10)
    return PlannedTask(key=key, title=title, offset_days=-30, due=d, nominal=d, shifted=False, manual=False,
                       status="예정", module=None, module_name=None, human_only=False, depends_on=[],
                       blocked_by=[], overdue=False, is_today=False, memo="", custom=custom)


def test_plan_schedule_drops_screen_hint():
    t = _task("venue_request", "장소 확보 신청 (일찍 예약 권장)")
    assert doc_task_title(t) == "장소 확보 신청"
    assert schedule_lines([t]) == "ㅇ 2026. 11. 10.(화): 장소 확보 신청"
    # 사용자가 만든 업무는 이름을 그대로 쓴다
    assert doc_task_title(_task("venue_request", "장소 (가)", custom=True)) == "장소 (가)"


# ---- 장소 확보 공문 시각 ----------------------------------------------------------------------

def test_venue_letter_time_not_required_when_setup_window():
    ev = make_event()
    base = effective_options("venue", None, "letter")
    assert "time" in base.required_facts
    got = _letter_options("venue", base, ev, {"setup_from": "13:00", "teardown_to": "18:00"})
    assert "time" not in got.required_facts
    # 준비 시작이 없거나 행사 시작과 같으면 그대로 본다
    assert "time" in _letter_options("venue", base, ev, {}).required_facts
    assert "time" in _letter_options("venue", base, ev, {"setup_from": "14:00"}).required_facts


def test_venue_letter_with_setup_window_has_no_time_error():
    ev = make_event()
    md = ("# 가상관 301호 사용 신청 내용\n\n| 사용 일자·시간 | 2026. 12. 10.(목) 13:00~18:00(행사 14:00~17:00) |\n"
          "| 인원 | 60명 |\n| 행사명 | 가상 성과공유회 |\n\n## 협조 공문 초안\n\n수신  가상팀장\n"
          "제목  가상 성과공유회 개최에 따른 가상관 301호 사용 협조 요청\n\n"
          "1. 가상 성과공유회를 아래와 같이 개최하고자 하오니 협조하여 주시기 바랍니다.\n"
          "  가. 행사명: 가상 성과공유회\n  나. 사용 일시: 2026. 12. 10.(목) 13:00~18:00(설치·철수 포함)\n"
          "  다. 사용 장소: 가상관 301호\n\n붙임  장비 요청 내용 1부.  끝.\n")
    found = check_module_document("venue", md, ev, {"setup_from": "13:00", "teardown_to": "18:00"})
    assert not [f for f in found if f.kind == "필수 사실 누락" and "시각" in f.message]


# ---- 수신 줄 되돌리기 -------------------------------------------------------------------------

def test_pin_recipient_coop_letter():
    body = "수신  시설팀장, 홍보팀장 참조\n제목  가상 요청\n\n1. 관련: 가상"
    out = pin_recipient("coop_letter", {"recipient": "수신자 참조"}, body)
    assert out.splitlines()[0] == "수신  수신자 참조"
    assert out.splitlines()[1:] == body.splitlines()[1:]


def test_pin_recipient_venue_only_in_letter_section():
    body = ("# 가상관 사용 신청 내용\n\n수신 부서는 아래에 적는다\n\n## 협조 공문 초안\n\n수신  시설팀\n제목  가상")
    out = pin_recipient("venue", {"venue_recipient": "[확인 필요: 관리부서]"}, body)
    lines = out.splitlines()
    assert lines[2] == "수신 부서는 아래에 적는다"       # 정리표 쪽은 그대로
    assert lines[6] == "수신  [확인 필요: 관리부서]"


def test_pin_recipient_other_modules_untouched():
    body = "수신  아무개\n"
    assert pin_recipient("press", {"recipient": "x"}, body) == body
    assert pin_recipient("coop_letter", {}, body) == body


# ---- 바뀜 문구 --------------------------------------------------------------------------------

def _rec(role: str, fmt: str) -> ExportRecord:
    return ExportRecord.model_validate({
        "format": fmt, "role": role, "file": f"exports/x.{fmt}", "at": "2026-11-16T05:21:00Z",
        "from_sha256": "0" * 64, "bundle_id": "example-default", "kordoc_version": "4.24.80",
    })


def test_export_labels_not_doubled():
    assert export_label(_rec("approval_body", "txt")) == "내부결재 기안 본문 평문"
    assert export_label(_rec("main", "txt")) == "전자결재 본문 평문"
    assert export_label(_rec("attachment", "hwpx")) == "붙임 HWPX"


# ---- 기안 전문 마침표 -------------------------------------------------------------------------

def test_approval_body_intro_gets_period():
    from app.blocks import approval_body
    body = approval_body(make_event(), intro="가상 공유회를 개최하고자 하니 결재해 주시기 바랍니다")
    assert "결재해 주시기 바랍니다.  - 아 래 -" in body
    body2 = approval_body(make_event(), intro="가상 공유회를 개최하고자 합니다.")
    assert "합니다.  - 아 래 -" in body2 and ".." not in body2


# ---- 표식을 잃은 재작성본은 버린다 -------------------------------------------------------------

def test_lost_markers():
    from app.pipeline.generate import lost_markers
    before = "## 1. 개요\n〔표:개요〕\n## 3. 예산\n〔표:예산〕\n"
    assert lost_markers(before, "## 1. 개요\n| a |\n## 3. 예산\n〔표:예산〕\n") == ["표:개요"]
    assert lost_markers(before, before + "덧붙임\n") == []
