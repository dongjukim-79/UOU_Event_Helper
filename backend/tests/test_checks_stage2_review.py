"""2단계 검사 확장 — 검토 지적 회귀 시험.

빈 진행 시각 크래시, 산출근거 곱셈식 오탐, 합계 칸 한글 병기, '일금' 병기, 가운뎃점 '・',
'**끝.**' 띄움, 줄머리 기호 허용 목록, 장소 규칙 기한·협조 공문 장비 기한 근거 날짜,
생성기(app.blocks.generators) 출력을 그대로 검사에 넣는 통합 시험. 지어낸 값만 쓴다.
"""
from __future__ import annotations

from datetime import date

from app.blocks import venue_rules as vr
from app.blocks.generators import budget_document, overview_block
from app.checks.budget import basis_value
from app.checks.facts import _cell_number, check_document
from app.checks.format_rules import EndRules, check_format
from app.checks.hangul_num import HANGUL_AMOUNT, parse_hangul_number
from app.checks.module_check import bundle_fact_dates, check_module_document
from app.contracts import BundleOptions, CheckOptions, VenueInputs, VenueRule
from app.events.schema import ProgramItem
from tests.test_checks_stage2 import B, NOEND, kinds, make_event, s2


# ---- 빈 진행 시각 ------------------------------------------------------------------

def test_empty_program_start_does_not_crash():
    ev = make_event(program=[
        ProgramItem(start="", title="개회"),
        ProgramItem(start="14:10", end="15:30", title="사례 발표"),
    ])
    assert ev.program[0].start is None
    doc = "| 시각 | 내용 |\n|---|---|\n| 14:00 | 개회 |\n| 14:10 | 사례 발표 |"
    assert check_document(doc, ev, NOEND, bundle=B) == []
    # 범위 밖 시각은 여전히 잡는다
    bad = doc.replace("| 14:10 |", "| 18:10 |")
    assert "시각 순서" in kinds(check_document(bad, ev, NOEND, bundle=B))
    check_module_document("plan", "# 계획\n\n" + doc, ev, {}, B)   # 예외 없이 끝난다


# ---- 산출근거 곱셈식 ----------------------------------------------------------------

def test_basis_value_rules():
    assert basis_value("5,000원 × 40명") == (200_000, 5000)
    assert basis_value("5,000원 × 40명, 2회분 포함") == (200_000, 5000)
    assert basis_value("40명 × 1회") is None          # '원' 인수가 없다
    assert basis_value("3 x 1m") is None
    assert basis_value("5,000원 × 40명 + 2,000원 × 40부") == (280_000, 5000)
    assert basis_value("5,000원 × 40명 + 10,000원") == (210_000, 5000)
    assert basis_value("5,000원 × 40명 + 별도 협의") is None


def test_quantity_cell_expression_not_flagged():
    doc = ("| 항목 | 단가 | 수량 | 금액 |\n|---|---:|---|---:|\n"
           "| 다과 | 5,000 | 40명 × 1회 | 200,000 |")
    assert "예산 계산" not in kinds(s2(doc))


def test_item_name_expression_not_flagged():
    doc = ("| 항목 | 산출근거 | 금액(원) |\n|---|---|---:|\n"
           "| 현수막 3 x 1m | 80,000원 × 1개 | 80,000 |")
    assert "예산 계산" not in kinds(s2(doc))
    # 산출근거가 틀리면 여전히 잡는다
    assert "예산 계산" in kinds(s2(doc.replace("80,000원 × 1개", "80,000원 × 2개")))


def test_plus_expression_summed():
    doc = ("| 항목 | 산출근거 | 금액(원) |\n|---|---|---:|\n"
           "| 회의 | 5,000원 × 40명 + 2,000원 × 40부 | 280,000 |")
    assert "예산 계산" not in kinds(s2(doc))
    bad = doc.replace("| 280,000 |", "| 300,000 |")
    assert "예산 계산" in kinds(s2(bad))


def test_unit_limit_uses_won_factor():
    doc = ("| 항목 | 산출근거 | 금액(원) |\n|---|---|---:|\n"
           "| 다과 | 40명 × 5,000원 | 200,000 |")
    fs = s2(doc, bundle=BundleOptions(unit_limits={"다과": 4000}))
    assert [f.kind for f in fs if f.kind == "단가 한도"] == ["단가 한도"]
    assert "5,000원" in next(f.message for f in fs if f.kind == "단가 한도")


# ---- 합계 칸 한글 병기 --------------------------------------------------------------

def test_cell_number_reads_hangul_total():
    assert _cell_number("금640,000원(금육십사만원)") == 640_000
    assert _cell_number("640,000원 (일금 육십사만원정)") == 640_000
    assert _cell_number("(가)") is None


def test_table_sum_checked_with_hangul_total():
    doc = ("| 항목 | 금액(원) |\n|---|---:|\n| 다과 | 200,000 |\n| 인쇄 | 80,000 |\n"
           "| 합계 | 금290,000원(금이십구만원) |")
    assert "표 합계" in kinds(s2(doc))


# ---- '일금' 병기 --------------------------------------------------------------------

def test_ilgeum_hangul_amount():
    m = HANGUL_AMOUNT.search("280,000원(일금 이십팔만원정)")
    assert m and parse_hangul_number(m.group(1)) == 280_000
    assert parse_hangul_number("일금이십팔만원정") == 280_000
    on = BundleOptions(money_hangul={"plan": True})
    doc = "예산은 280,000원(일금 이십팔만원정)이다."
    assert "금액 한글" not in kinds(s2(doc, bundle=on, module_id="plan"))


# ---- 가운뎃점 ----------------------------------------------------------------------

def test_katakana_middle_dot_not_foreign():
    assert "외국 문자" not in kinds(s2("주최・주관: 미래전략팀"))
    assert "외국 문자" in kinds(s2("주최: 未來戰略팀"))


# ---- '**끝.**' ---------------------------------------------------------------------

def test_bold_end_mark_spacing():
    rules = EndRules()
    assert check_format("본문입니다. **끝.**", end_rules=rules) == []
    assert kinds(check_format("본문입니다.**끝.**", end_rules=rules)) == ["끝 표시"]


# ---- 줄머리 기호 허용 목록 ----------------------------------------------------------

def test_bullets_allowed():
    doc = "□ 개요\n  ○ 목적\n    - 공유\n    ㅇ 일정\n※ 참고\n---"
    assert "항목 기호" not in kinds(s2(doc))
    fs = s2("◎ 개요\n• 목적")
    assert [(f.kind, f.line) for f in fs] == [("항목 기호", 1), ("항목 기호", 2)]
    # 묶음이 허용하면 주의 없음
    assert s2("◎ 개요", bundle=BundleOptions(bullets_allowed=["◎"])) == []
    # 'ㅇ'으로 시작하는 낱말은 기호가 아니다
    assert s2("ㅇㅇ대학교 소개") == []


# ---- 근거 날짜: 장소 규칙 기한 · 협조 공문 장비 기한 --------------------------------

EXTRA = BundleOptions(venue_rules_extra=[VenueRule(facility="제2공학관 세미나실", lead_days=18,
                                                   manager_dept="공과대학 행정실")])


def test_venue_rule_deadline_is_fact_date():
    ev = make_event()
    res = vr.venue_rule(ev, VenueInputs(), EXTRA.venue_rules_extra)
    assert res.deadline == date(2026, 11, 16)
    assert date(2026, 11, 16) in bundle_fact_dates("venue", ev, {}, EXTRA)
    doc = "# 장소 확보\n\n신청 기한: 2026. 11. 16.(월)\n"
    assert "근거 없는 날짜" not in kinds(check_module_document("venue", doc, ev, {}, EXTRA))
    # 묶음 등록이 없으면 그 날짜는 근거가 없다
    assert "근거 없는 날짜" in kinds(check_module_document("venue", doc, ev, {}, B))


def test_manager_check_task_date_is_fact_date():
    ev = make_event()
    res = vr.venue_rule(ev, VenueInputs(), ())
    assert res.needs_manager_check
    task = vr.manager_check_task(res, ev.start_date)
    assert task is not None
    dates = bundle_fact_dates("venue", ev, {}, B)
    assert res.deadline in dates
    assert date(2026, 11, 20) in dates   # 기한(11. 27.)보다 7일 앞


def test_coop_letter_reads_venue_equipment_due():
    ev = make_event()
    venue_in = {"equipment": [{"department": "시설관리팀", "request": "빔프로젝터", "due": "2026-11-23"}]}
    doc = ("# 협조 요청\n\n| 연번 | 부서 | 요청 내용 | 기한 | 회신 방법 |\n|---|---|---|---|---|\n"
           "| 1 | 시설관리팀 | 장비·집기: 빔프로젝터 | 2026. 11. 23. | 전화 |\n")
    without = check_module_document("coop_letter", doc, ev, {}, B)
    assert "근거 없는 날짜" in kinds(without)
    with_ = check_module_document("coop_letter", doc, ev, {}, B, related_inputs={"venue": venue_in})
    assert "근거 없는 날짜" not in kinds(with_)
    # reads_inputs에 없는 모듈은 다른 모듈 inputs를 읽지 않는다
    assert date(2026, 11, 23) not in bundle_fact_dates("press", ev, {}, B, {"venue": venue_in})


# ---- 생성기 출력 통합 ---------------------------------------------------------------

def _gen_bundles():
    return [
        BundleOptions(),
        BundleOptions(total_row="top", money_hangul={"in_tables": True, "budget_table": True}),
    ]


def test_generated_budget_document_clean():
    ev = make_event()
    for opt in _gen_bundles():
        doc = budget_document(ev, opt)
        assert check_module_document("budget_table", doc, ev, {}, opt) == [], opt


def test_generated_budget_document_wrong_total_caught():
    ev = make_event()
    for opt in _gen_bundles():
        doc = budget_document(ev, opt).replace("280,000", "290,000", 1)
        assert "표 합계" in kinds(check_module_document("budget_table", doc, ev, {}, opt)), opt


def test_generated_budget_wrong_subtotal_caught():
    ev = make_event()
    doc = budget_document(ev, BundleOptions())
    bad = doc.replace("| 소계 | 회의비 |  | 200,000 |", "| 소계 | 회의비 |  | 210,000 |")
    assert bad != doc
    assert "예산 계산" in kinds(check_module_document("budget_table", bad, ev, {}, B))


def test_generated_overview_with_co_host_clean():
    ev = make_event()
    doc = "# 계획\n\n" + overview_block(ev, BundleOptions()) + "\n"
    assert "공동 주최" in doc
    fs = check_document(doc, ev, CheckOptions(required_facts=[], require_end_mark=False), bundle=B,
                        module_id="plan")
    assert fs == []
