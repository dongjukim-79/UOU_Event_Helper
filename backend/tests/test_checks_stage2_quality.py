"""종단 확인(2026-11-16) 품질 문제 코드 검사 — 내빈 역할 순서·높임, 보도자료 시각 표기, 항목 줄 길이, '본교' 겹침.

값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from app.checks.guests import check_guest_honorific, check_guest_roles, marker_findings
from app.checks.module_check import check_module_document, effective_options
from app.checks.quality import ITEM_LINE_MAX, display_len
from app.contracts import Guest, ScenarioInputs
from tests.test_checks_stage2 import make_event, s2

GUESTS = ScenarioInputs(guests=[
    Guest(no=1, affiliation="가상대학교", position="총장", role="인사말씀"),
    Guest(no=2, affiliation="가상시청", position="국장", role="축사"),
    Guest(no=3, affiliation="가상기업", position="대표", role="없음"),
])

SCRIPT_OK = """## 사회자 대본

| 순서 | 멘트 | 지문(동작·음향·화면) |
| --- | --- | --- |
| 개회 | 지금부터 행사를 시작하겠습니다. | |
| 내빈 소개 | 〔내빈:3〕님께서 함께해 주셨습니다. | |
| 인사말씀 | 〔내빈:1〕님께서 인사말씀을 해 주시겠습니다. | (단상 조명) |
| 축사 | 〔내빈:2〕님께서 축사를 해 주시겠습니다. | |
"""


# ---- 1. 시나리오: 역할 있는 내빈의 순서 ---------------------------------------------------

def test_guest_roles_clean_when_each_role_row_present():
    assert check_guest_roles(SCRIPT_OK, GUESTS) == []
    assert marker_findings("scenario", SCRIPT_OK, GUESTS) == []


def test_guest_role_missing_row_is_warned():
    doc = SCRIPT_OK.replace("| 축사 | 〔내빈:2〕님께서 축사를 해 주시겠습니다. | |\n", "")
    fs = check_guest_roles(doc, GUESTS)
    assert len(fs) == 1 and fs[0].level == "주의"
    assert "내빈 2번(국장)" in fs[0].message and "축사" in fs[0].message and fs[0].line is None


def test_guest_marker_only_in_intro_row_is_warned():
    """표식은 소개 행에만 있고 축사 행이 없으면(축사 낱말이 다른 행에만 있으면) 주의."""
    doc = SCRIPT_OK.replace("| 축사 | 〔내빈:2〕님께서 축사를 해 주시겠습니다. | |",
                            "| 내빈 소개2 | 〔내빈:2〕님께서 오셨습니다. | |\n| 축사 | 축사가 이어집니다. | |")
    fs = check_guest_roles(doc, GUESTS)
    assert len(fs) == 1 and fs[0].line == doc.split("\n").index(
        "| 내빈 소개2 | 〔내빈:2〕님께서 오셨습니다. | |") + 1


def test_guest_roles_read_boundary_comments_without_names():
    """최종 원고(경계 주석 안 이름)에서도 번호로 읽고, 알림에 이름을 넣지 않는다."""
    doc = ("| 인사말씀 | <!-- block:내빈:1 sha=885e486ba082 -->가상대학교 총장 가나다<!-- /block -->님께서 "
           "인사말씀을 해 주시겠습니다. | |\n")
    fs = check_guest_roles(doc, GUESTS)
    assert len(fs) == 1 and "내빈 2번" in fs[0].message
    assert all("가나다" not in f.message and "가나다" not in f.excerpt for f in fs)


def test_guest_role_outside_table_uses_adjacent_line():
    doc = "다음은 축사 순서입니다.\n〔내빈:2〕님을 모시겠습니다.\n〔내빈:1〕님께서 인사말씀을 해 주시겠습니다."
    assert check_guest_roles(doc, GUESTS) == []


def test_guest_roles_need_role_and_dict_inputs():
    assert check_guest_roles(SCRIPT_OK, None) == []
    assert check_guest_roles("내용 없음", {"guests": [{"no": 4, "role": "축사"}]})[0].message.startswith("내빈 4번")
    assert marker_findings("press", "내용 없음", GUESTS) == []


def test_guest_honorific_missing_nim():
    doc = "| 인사말씀 | 〔내빈:1〕께서 인사말씀을 해 주시겠습니다. | |\n| 축사 | 〔내빈:2〕님께서 축사를 | |"
    fs = check_guest_honorific(doc)
    assert len(fs) == 1 and fs[0].line == 1 and fs[0].excerpt == "〔내빈:1〕께서"
    boundary = "<!-- block:내빈:2 sha=abcdef123456 -->가상시청 국장 라마바<!-- /block --> 께서"
    fs = check_guest_honorific(boundary)
    assert len(fs) == 1 and "라마바" not in fs[0].excerpt


# ---- '본교 ○○대학교' 겹침 ---------------------------------------------------------------

def test_school_name_duplicate_warned():
    fs = [f for f in s2("본교 가상대학교 구성원이 참석함\n본교 교직원\n가상대학교 학생") if "본교" in f.message]
    assert len(fs) == 1 and fs[0].level == "주의" and fs[0].line == 1


# ---- 2. 보도자료 시각 표기 ----------------------------------------------------------------

def _press_time(doc: str):
    return [f for f in s2(doc, opts=effective_options("press"), module_id="press") if f.kind == "시각 표기"]


def test_press_time_24h_word_and_clock_warned():
    fs = _press_time("행사는 14시 10분에 시작한다.\n행사는 14:10에 시작한다.")
    assert len(fs) == 2
    assert "'오후 2시 10분'" in fs[0].message and "'오후 2시 10분'" in fs[1].message


def test_press_time_without_period_and_minutes_duration_warned():
    fs = _press_time("행사는 2시에 시작해 60분간 진행한다.")
    assert len(fs) == 2 and any("오전·오후" in f.message for f in fs) and any("분간" in f.message for f in fs)


def test_press_time_good_forms_clean():
    doc = ("가상팀은 12월 4일(금) 오후 2시 10분 세미나실에서 행사를 연다.\n"
           "행사는 오후 2시부터 4시까지, 발표는 오전 10시~11시 30분에 이어진다.\n"
           "발표 시간은 2시간이다.\n"
           "| 시각 | 순서 |\n| --- | --- |\n| 14:00 | 개회 |")
    assert _press_time(doc) == []


def test_press_time_only_for_press():
    fs = s2("행사는 14시 10분에 시작한다.", opts=effective_options("plan"), module_id="plan")
    assert [f for f in fs if f.message.startswith("보도자료")] == []


# ---- 3. 계획서·장소 확보 항목 줄 길이 --------------------------------------------------------

LONG = "ㅇ " + "가" * (ITEM_LINE_MAX + 1)
SHORT = "ㅇ " + "가" * ITEM_LINE_MAX


def test_display_len_half_width():
    assert display_len("가나") == 2 and display_len("ab 1") == 2


def test_item_line_length_warned_for_plan_and_venue_only():
    for mid in ("plan", "venue"):
        fs = [f for f in s2(f"{SHORT}\n{LONG}\n□ {'나' * 45}", module_id=mid) if "항목 한 줄" in f.message]
        assert [f.line for f in fs] == [2, 3], mid
    assert [f for f in s2(LONG, module_id="press") if "항목 한 줄" in f.message] == []


def test_item_line_length_through_module_check():
    ev = make_event()
    fs = check_module_document("plan", f"# 계획\n\n{LONG}\n", ev)
    assert any("항목 한 줄" in f.message for f in fs)
