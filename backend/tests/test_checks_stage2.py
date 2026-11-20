"""2단계 검사 확장 시험(docs/stage2-design.md 6장·8장 '검사 규칙'·'서식 프로필').

지어낸 행사·문서만 쓴다. 규칙마다 깨끗한 문서(오탐 0)와 일부러 틀린 문서를 둔다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.checks.budget import calc_expression, unit_limit_violations
from app.checks.facts import check_document
from app.checks.format_rules import check_format
from app.checks.hangul_num import parse_hangul_number
from app.checks.module_check import (
    check_module_document,
    check_split,
    effective_options,
    fact_dates,
    find_section,
)
from app.checks.normalize import normalize_for_check
from app.checks.quality import venue_deadline_findings
from app.contracts import BundleOptions, CheckOptions, CheckProfile
from app.events.schema import (
    Audience,
    Budget,
    BudgetItem,
    Event,
    Organizer,
    ProgramItem,
    Venue,
)
from app.modules import registry

KST = timezone(timedelta(hours=9))
B = BundleOptions()
NOFACT = CheckOptions(required_facts=[])
NOEND = CheckOptions(required_facts=[], require_end_mark=False)


def make_event(**kw) -> Event:
    now = datetime(2026, 11, 1, 9, 0, tzinfo=KST)
    data = dict(
        id="ev-s2",
        title="2026 데이터 활용 공유회",
        kind="공유회",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST),   # 금요일
        ends_at=datetime(2026, 12, 4, 16, 0, tzinfo=KST),
        venue=Venue(name="제2공학관 세미나실", kind="회의실"),
        audience=Audience(description="교직원", capacity=40),
        organizer=Organizer(department="미래전략팀", co_hosts=["데이터센터"]),
        program=[
            ProgramItem(start="14:00", end="14:10", title="개회"),
            ProgramItem(start="14:10", end="15:30", title="사례 발표"),
            ProgramItem(start="15:30", end="16:00", title="질의응답"),
        ],
        budget=Budget(source="부서 운영비", items=[
            BudgetItem(name="다과", unit_price=5000, quantity=40, unit="인", category="회의비"),
            BudgetItem(name="인쇄", unit_price=2000, quantity=40, unit="부", category="인쇄비"),
        ]),
        created_at=now,
        updated_at=now,
    )
    data.update(kw)
    return Event(**data)


def kinds(fs) -> list[str]:
    return [f.kind for f in fs]


def s2(doc: str, event: Event | None = None, opts: CheckOptions = NOEND, bundle: BundleOptions = B,
       module_id: str | None = None, **kw):
    return check_document(doc, event or make_event(), opts, kw.pop("extra_dates", ()),
                          bundle=bundle, module_id=module_id, **kw)


# ---- 이스케이프 정규화·경계 주석 ------------------------------------------------------

def test_escaped_wrong_year_is_caught():
    """행사일 2027-03-18에 '2026\\. 3. 18.(목)' → 필수 사실 누락·근거 없는 날짜가 잡힌다(2-2)."""
    ev = make_event(starts_at=datetime(2027, 3, 18, 14, 0, tzinfo=KST), ends_at=None)
    doc = "일시: 2026\\. 3. 18.(목) 14:00"
    ks = kinds(check_document(doc, ev, CheckOptions(required_facts=["date"], require_end_mark=False)))
    assert "필수 사실 누락" in ks and "근거 없는 날짜" in ks
    # 맞는 연도를 이스케이프해도 통과
    ok = "일시: 2027\\. 3. 18.(목) 14:00"
    assert check_document(ok, ev, CheckOptions(required_facts=["date"], require_end_mark=False)) == []


def test_normalize_keeps_line_numbers():
    doc = "a\n<!-- block:예산 sha=abc -->\n| x |\n<!-- /block -->\n2026\\. 12\\. 4\\. \\~ 끝"
    out = normalize_for_check(doc)
    assert out.split("\n") == ["a", "", "| x |", "", "2026. 12. 4. ~ 끝"]
    inline = "추가취재: <!-- block:연락처 sha=1 -->미래전략팀<!-- /block -->"
    assert normalize_for_check(inline) == "추가취재: 미래전략팀"


def test_block_comment_does_not_break_table_check():
    doc = ("<!-- block:예산 sha=1 -->\n| 항목 | 금액 |\n|---|---:|\n| 다과 | 200,000 |\n"
           "| 인쇄 | 80,000 |\n| 합계 | 280,000 |\n<!-- /block -->")
    assert s2(doc) == []


# ---- 한글 수사 ------------------------------------------------------------------

@pytest.mark.parametrize("text,value", [
    ("이십팔만", 280_000), ("금이십팔만원", 280_000), ("금 일백이십삼만사천 원정", 1_234_000),
    ("십만", 100_000), ("백오십", 150), ("삼천오백만", 35_000_000), ("일억오천만", 150_000_000),
    ("영", 0), ("천", 1000), ("이조삼억", 2_000_300_000_000),
])
def test_parse_hangul_number(text, value):
    assert parse_hangul_number(text) == value


@pytest.mark.parametrize("text", ["", "이삼", "만만", "만억", "이십팔만a", "28만"])
def test_parse_hangul_number_rejects(text):
    assert parse_hangul_number(text) is None


# ---- 금액 한글 병기 ---------------------------------------------------------------

def test_money_hangul_only_when_enabled():
    doc = "소요예산: 280,000원"
    assert s2(doc, module_id="budget_table") == []          # 기본 묶음: 예산표는 끔
    assert kinds(s2(doc, module_id="coop_letter")) == ["금액 한글"]   # 협조 공문은 켬
    assert s2(doc) == []                                     # module_id 없으면 안 봄


def test_money_hangul_match_and_mismatch():
    ok = "소요예산: 280,000원(금이십팔만원)"
    assert s2(ok, module_id="plan") == []
    bad = s2("소요예산: 280,000원(금이십육만원)", module_id="plan")
    assert [(f.kind, f.level) for f in bad] == [("금액 한글", "오류")]
    missing = s2("소요예산: 280,000원", module_id="plan")
    assert [(f.kind, f.level) for f in missing] == [("금액 한글", "주의")]
    assert "이십팔만" in missing[0].message


def test_money_hangul_skips_tables_and_calc_expression():
    doc = ("다과 5,000원 × 40명 = 200,000원(금이십만원)\n\n| 항목 | 금액 |\n|---|---:|\n"
           "| 다과 | 200,000원 |\n| 인쇄 | 80,000원 |\n| 합계 | 280,000원 |")
    assert s2(doc, module_id="plan") == []
    on = BundleOptions(money_hangul={"plan": True, "in_tables": True})
    assert kinds(s2(doc, bundle=on, module_id="plan")) == ["금액 한글"] * 3


# ---- 예산 표 ------------------------------------------------------------------

BUDGET_OK = """\
| 연번 | 항목 | 산출근거 | 금액(원) | 비고 |
|---|---|---|---:|---|
| 1 | 다과 | 5,000원 × 40명 | 200,000 | |
| | 회의비 소계 | | 200,000 | |
| 2 | 인쇄 | 2,000원 * 40부 | 80,000 | |
| | 인쇄비 소계 | | 80,000 | |
| 합계 | | | 280,000 | |
"""


def test_budget_clean_with_subtotals():
    assert s2(BUDGET_OK) == []


def test_budget_wrong_subtotal():
    doc = BUDGET_OK.replace("| | 회의비 소계 | | 200,000 |", "| | 회의비 소계 | | 210,000 |")
    fs = s2(doc)
    assert ("예산 계산", "오류") in [(f.kind, f.level) for f in fs]
    assert any("소계" in f.message for f in fs)


def test_budget_wrong_basis():
    doc = BUDGET_OK.replace("5,000원 × 40명", "5,000원 × 30명")
    fs = s2(doc)
    assert [(f.kind, f.level, f.line) for f in fs] == [("예산 계산", "오류", 3)]


def test_budget_unit_times_quantity():
    doc = ("| 항목 | 단가 | 수량 | 금액 |\n|---|---:|---:|---:|\n| 다과 | 5,000 | 40 | 200,000 |\n"
           "| 인쇄 | 2,000 | 40 | 90,000 |")
    fs = s2(doc)
    assert ("예산 계산", 4) in [(f.kind, f.line) for f in fs]


def test_budget_thousand_won_unit():
    doc = ("(단위: 천원)\n\n| 항목 | 산출근거 | 금액 |\n|---|---|---:|\n| 다과 | 5,000원 × 40명 | 200 |\n"
           "| 인쇄 | 2,000원 × 40부 | 80 |\n| 합계 | | 280 |")
    assert s2(doc) == []
    # 천원 단위인데 값이 틀리면 금액 주의
    bad = doc.replace("| 200 |", "| 250 |").replace("| 280 |", "| 330 |")
    assert "금액" in kinds(s2(bad))


def test_budget_unit_limit():
    lim = BundleOptions(unit_limits={"회의비": 4000})
    fs = s2(BUDGET_OK, bundle=lim)
    assert [(f.kind, f.level, f.line) for f in fs] == [("단가 한도", "주의", 3)]
    assert s2(BUDGET_OK, bundle=BundleOptions(unit_limits={"다과": 5000})) == []
    # 기본정보 화면용
    ev = make_event()
    assert unit_limit_violations(ev.budget.items, {"회의비": 4000}) == [(0, "회의비", 4000)]
    assert unit_limit_violations(ev.budget.items, {}) == []


def test_calc_expression():
    assert calc_expression("5,000원 × 40명 × 2회")[:2] == (400_000, [5000, 40, 2])
    assert calc_expression("5천원 x 40명")[0] == 200_000
    assert calc_expression("안내 자료") is None
    assert calc_expression("2026. 12. 4.") is None


def test_category_subtotal_amount_allowed_in_text():
    ev = make_event(budget=Budget(items=[
        BudgetItem(name="다과", unit_price=5000, quantity=40, category="회의비"),
        BudgetItem(name="도시락", unit_price=10000, quantity=40, category="회의비"),
        BudgetItem(name="인쇄", unit_price=2000, quantity=40, category="인쇄비"),
    ]))
    # 회의비 소계 600,000원은 단가·금액·합계 어디에도 없지만 비목 소계다
    assert check_document("회의비 600,000원", ev, NOEND) == []


# ---- 항목 기호 ------------------------------------------------------------------

LETTER_OK = """\
수신  수신자 참조
제목  2026 데이터 활용 공유회 개최에 따른 업무 협조 요청

1. 관련: 미래전략팀-101(2026. 11. 2.)
2. 위 호와 관련하여 아래와 같이 개최하고자 하오니 협조하여 주시기 바랍니다.
  가. 행사명: 2026 데이터 활용 공유회
  나. 일시: 2026. 12. 4.(금) 14:00~16:00
    1) 등록: 13:50
    2) 본행사: 14:00
  다. 장소: 제2공학관 세미나실
3. 회신: 2026. 11. 27.(금)까지

붙임  1. 부서별 업무 협조 요청 내용 1부.
      2. 2026 데이터 활용 공유회 계획(안) 1부.  끝.
"""


def test_numbering_clean_official():
    ev = make_event()
    fs = check_document(LETTER_OK, ev, CheckOptions(required_facts=[]),
                        [date(2026, 11, 2), date(2026, 11, 27)], bundle=B)
    assert fs == []


def test_numbering_skip_level():
    doc = LETTER_OK.replace("    1) 등록: 13:50", "    (1) 등록: 13:50").replace("    2) 본행사", "    (2) 본행사")
    fs = s2(doc, extra_dates=[date(2026, 11, 2), date(2026, 11, 27)])
    assert [(f.kind, f.level) for f in fs] == [("항목 기호", "주의")]
    assert "건너" in fs[0].message


def test_numbering_order():
    doc = LETTER_OK.replace("  다. 장소", "  라. 장소")
    fs = s2(doc, extra_dates=[date(2026, 11, 2), date(2026, 11, 27)])
    assert kinds(fs) == ["항목 기호"]
    # 1. 다음이 바로 3.
    doc2 = LETTER_OK.replace("2. 위 호와", "3. 위 호와").replace("3. 회신", "4. 회신")
    assert kinds(s2(doc2, extra_dates=[date(2026, 11, 2), date(2026, 11, 27)])) == ["항목 기호"]


def test_numbering_headings_reset_and_profile_off():
    doc = "## 1. 개요\n가. 목적\n나. 일시\n## 2. 진행\n가. 순서\n"
    assert s2(doc) == []
    bad = "1. 개요\n  나. 목적\n"
    assert kinds(s2(bad)) == ["항목 기호"]
    off = CheckOptions(required_facts=[], require_end_mark=False, profile=CheckProfile(numbering=False))
    assert s2(bad, opts=off) == []


# ---- '끝.' ---------------------------------------------------------------------

def test_end_mark_spacing():
    assert kinds(s2("본문을 마칩니다.끝.", opts=NOFACT)) == ["끝 표시"]
    assert s2("본문을 마칩니다.  끝.", opts=NOFACT) == []
    # 1단계 동작(묶음 없음)은 띄움을 보지 않는다
    assert check_document("본문을 마칩니다.끝.", make_event(), NOFACT) == []


def test_end_mark_alone_after_short_line():
    fs = s2("짧은 줄입니다.\n끝.", opts=NOFACT)
    assert kinds(fs) == ["끝 표시"] and fs[0].line == 2
    long_line = "가" * 40
    assert s2(f"{long_line}\n끝.", opts=NOFACT) == []   # 한계선에 닿아 줄을 바꾼 경우(제13조②)


def test_end_mark_after_table():
    table = "| 항목 | 내용 |\n|---|---|\n| 집기 | 의자 40개 |"
    fs = s2(table, opts=NOFACT)
    assert kinds(fs) == ["끝 표시"] and "이하 빈칸" in fs[0].message
    assert s2(table + "\n| 이하 빈칸 | |", opts=NOFACT) == []
    assert s2(table + "\n\n 끝.", opts=NOFACT) == []          # 표 아래 '끝.'
    off = BundleOptions(end_after_table=False)
    assert kinds(s2(table + "\n| 이하 빈칸 | |", opts=NOFACT, bundle=off)) == ["끝 표시"]


def test_attachment_end_mark_still_checked():
    doc = "본문입니다.\n\n붙임  1. 계획(안) 1부."
    assert kinds(s2(doc, opts=NOFACT)) == ["끝 표시"]


# ---- 서식 프로필 ----------------------------------------------------------------

PRESS = """\
보도자료  미래전략팀 / 배포일 2026. 11. 27.
# 데이터 활용 사례 한자리에
## 교직원 40명 참석 예정
울산대학교 미래전략팀은 2026년 12월 4일(금) 오후 2시 제2공학관 세미나실에서 2026 데이터 활용 공유회를 개최한다.
이번 공유회는 12월 4일 오후 2시부터 두 시간 동안 열린다.
"""


def test_press_profile_no_warnings():
    ev = make_event()
    opts = registry.get("press").check
    fs = check_document(PRESS, ev, opts, [date(2026, 11, 27)], bundle=B, module_id="press")
    assert fs == []
    # 같은 문서를 기본(공문) 프로필로 보면 주의가 쏟아진다
    strict = check_document(PRESS, ev, CheckOptions(required_facts=[]), [date(2026, 11, 27)])
    assert {"날짜 표기", "시각 표기", "끝 표시"} <= set(kinds(strict))


SCENARIO = """\
# 2026 데이터 활용 공유회 진행 시나리오
일시 2026. 12. 4.(금) 14:00 / 장소 제2공학관 세미나실

## 진행표
| 시각 | 분 | 순서 | 담당 | 비고 |
|---|---:|---|---|---|
| 14:00 | 10 | 개회 | 사회자 | |
| 14:10 | 80 | 사례 발표 | 발표자 | |
| 15:30 | 30 | 질의응답 | 전체 | |

## 사회자 대본
| 순서 | 멘트 | 지문 |
|---|---|---|
| 개회 | 지금부터 오후 2시, 공유회를 시작하겠습니다. 12월 4일 함께해 주셔서 감사합니다. | 조명 |
| 사례 발표 | 첫 발표를 듣겠습니다. | 화면 전환 |
| 질의응답 | 질문을 받겠습니다. 오늘 행사는 4시에 마칩니다. | |
"""


def test_scenario_profile_no_warnings():
    ev = make_event()
    opts = registry.get("scenario").check
    assert check_document(SCENARIO, ev, opts, bundle=B, module_id="scenario") == []


def test_scenario_table_time_still_strict():
    ev = make_event()
    opts = registry.get("scenario").check
    doc = SCENARIO.replace("| 14:10 | 80 |", "| 2시 10분 | 80 |")
    assert "시각 표기" in kinds(check_document(doc, ev, opts, bundle=B, module_id="scenario"))


def test_plan_without_end_mark_ok_in_default_bundle():
    doc = "# 2026 데이터 활용 공유회 계획(안)\n\n□ 개요\n ○ 일시: 2026. 12. 4.(금) 14:00\n ○ 장소: 제2공학관 세미나실"
    fs = check_document(doc, make_event(), effective_options("plan", B), bundle=B, module_id="plan")
    assert "끝 표시" not in kinds(fs)
    # 묶음이 require_end_mark를 켜면 본다
    on = BundleOptions(require_end_mark={"plan": True})
    fs2 = check_document(doc, make_event(), effective_options("plan", on), bundle=on, module_id="plan")
    assert "끝 표시" in kinds(fs2)


def test_effective_options_override_not_for_press():
    on = BundleOptions(require_end_mark={"press": True, "coop_letter": False})
    assert not effective_options("press", on).profile.end_mark
    assert not effective_options("coop_letter", on).require_end_mark
    assert effective_options("coop_letter", B).require_end_mark
    assert effective_options("plan", B, part="approval_body").require_end_mark


# ---- 진행 시각·대본 순서 -----------------------------------------------------------

def test_program_time_backwards_is_error():
    doc = SCENARIO.replace("| 15:30 | 30 |", "| 14:05 | 30 |")
    fs = check_document(doc, make_event(), registry.get("scenario").check, bundle=B)
    assert ("시각 순서", "오류") in [(f.kind, f.level) for f in fs]


def test_program_time_outside_event_is_error():
    doc = SCENARIO.replace("| 15:30 | 30 |", "| 17:30 | 30 |")
    fs = check_document(doc, make_event(), registry.get("scenario").check, bundle=B)
    assert [(f.kind, f.level) for f in fs] == [("시각 순서", "오류")]


def test_script_order_differs_is_warning():
    doc = SCENARIO.replace("| 사례 발표 | 첫 발표를 듣겠습니다. | 화면 전환 |\n| 질의응답 | 질문을 받겠습니다. 오늘 행사는 4시에 마칩니다. | |",
                           "| 질의응답 | 질문을 받겠습니다. | |\n| 사례 발표 | 첫 발표를 듣겠습니다. | 화면 전환 |")
    fs = check_document(doc, make_event(), registry.get("scenario").check, bundle=B)
    assert [(f.kind, f.level) for f in fs] == [("시각 순서", "주의")]


# ---- 오전·오후 / 외국 문자 ---------------------------------------------------------

def test_ampm_mismatch():
    fs = s2("오전 발표를 모두 마쳤습니다.")
    assert kinds(fs) == ["오전·오후"]
    assert s2("오후 발표를 시작합니다.") == []
    assert kinds(s2("오전 14:00에 시작합니다.", opts=CheckOptions(required_facts=[], check_format_rules=False))) \
        == ["오전·오후"]
    assert s2("오전·오후로 나눠 진행합니다.") == []
    # 다른 날(준비 일정) 이야기는 보지 않는다
    assert s2("11. 27.(금) 오전 장소 점검", extra_dates=[date(2026, 11, 27)],
              opts=CheckOptions(required_facts=[], check_format_rules=False)) == []


def test_foreign_chars():
    assert kinds(s2("행사를 盛況리에 마쳤습니다.")) == ["외국 문자"]
    assert kinds(s2("データ 활용")) == ["외국 문자"]
    assert s2("“春” 인용은 그대로 둡니다.") == []
    assert s2("〔쪽나눔〕 ① ㉮ ㆍ 가나다") == []


# ---- 주최·주관 / 어림 인원 / 상투구 / 확인 필요 / 고정 블록 -------------------------------

def test_organizer_label():
    assert s2("주최: 미래전략팀\n공동주관: 데이터센터") == []
    assert s2("주최: 울산대학교 미래전략팀") == []
    fs = s2("주최: 데이터센터")
    assert kinds(fs) == ["주최·주관"] and "공동주관" in fs[0].message
    assert kinds(s2("주관: 홍보기획팀")) == ["주최·주관"]
    table = "| 구분 | 내용 |\n|---|---|\n| 주최 | 데이터센터 |"
    assert kinds(s2(table)) == ["주최·주관"]


def test_organizer_required_fact():
    opts = CheckOptions(required_facts=["organizer"], require_end_mark=False)
    assert check_document("미래전략팀이 주최한다.", make_event(), opts) == []
    fs = check_document("데이터센터가 연다.", make_event(), opts)
    assert kinds(fs) == ["필수 사실 누락"] and "미래전략팀" in fs[0].message


def test_approx_people():
    assert s2("참석인원: 약 40명") == []
    assert s2("참석 예정 인원 40여명") == []
    fs = s2("참석인원: 약 180명")
    assert kinds(fs) == ["어림 인원"]          # 1단계 '인원'과 겹쳐 나오지 않는다
    assert kinds(s2("300여명이 참석할 예정")) == ["어림 인원"]
    assert s2("발표자 약 5명이 나선다") == []   # 인원 맥락어가 없으면 보지 않는다


def test_banned_phrases():
    assert kinds(s2("귀 팀의 무궁한 발전을 기원합니다.")) == ["상투구"]
    custom = BundleOptions(banned_phrases=["삼가 아룁니다"])
    assert s2("귀 팀의 무궁한 발전을 기원합니다.", bundle=custom) == []
    assert kinds(s2("삼가  아룁니다.", bundle=custom)) == ["상투구"]


def test_confirm_needed_counted():
    fs = s2("인사말: [확인 필요: 인용문]\n후원: [확인 필요]")
    assert kinds(fs) == ["확인 필요", "확인 필요"] and [f.line for f in fs] == [1, 2]


def test_block_marks_left_are_errors():
    fs = s2("〔표:예산〕\n추가취재: 〔연락처〕\n〔내빈:2〕 축사\n〔쪽나눔〕")
    assert [(f.kind, f.level) for f in fs] == [("고정 블록", "오류")] * 3


def test_stage1_behavior_unchanged_without_bundle():
    """묶음을 넘기지 않으면 2단계 규칙은 돌지 않는다."""
    doc = "오전 발표 盛況 [확인 필요] 〔연락처〕 무궁한 발전\n1. 가\n  (1) 나"
    assert check_document(doc, make_event(), NOEND) == []


# ---- 장소 기한 -----------------------------------------------------------------

def test_venue_deadline():
    d = date(2026, 11, 27)
    assert venue_deadline_findings(d, date(2026, 11, 20)) == []
    assert [f.kind for f in venue_deadline_findings(d, date(2026, 11, 24))] == ["장소 기한"]
    assert "오늘" in venue_deadline_findings(d, d)[0].message
    assert "지났" in venue_deadline_findings(d, date(2026, 11, 30))[0].message


# ---- 근거 날짜(FACT_DATES) --------------------------------------------------------

def test_fact_dates_registered_for_six_modules():
    # 3단계 안내 문안(통합 때 추가), 7단계 결과보고(일정 날짜 — 폴더 날짜는 pipeline.ext.EXTRA_DATES, P-10)
    assert set(registry.FACT_DATES) == {"plan", "budget_table", "coop_letter", "venue", "scenario", "press",
                                      "notice", "report"}


def test_fact_dates_include_schedule_and_inputs():
    ev = make_event()
    base = fact_dates("plan", ev, {})
    assert date(2026, 11, 27) in base           # 장소 신청 기한 D-7(금)
    assert date(2026, 10, 25) in base           # 내부결재 D-40 nominal(일요일)
    assert date(2026, 10, 23) in base           # 앞 평일로 옮긴 due
    coop = fact_dates("coop_letter", ev, {
        "approval_ref": "미래전략팀-101(2026. 11. 2.)", "reply_due": "2026-11-26",
        "requests": [{"department": "시설관리팀", "request": "의자", "due": "2026-11-25"}],
    })
    assert {date(2026, 11, 2), date(2026, 11, 26), date(2026, 11, 25)} <= set(coop)
    assert date(2026, 11, 20) in fact_dates("press", ev, {"release_date": "2026-11-20"})
    assert date(2026, 11, 19) in fact_dates("venue", ev, {"equipment": [
        {"department": "시설관리팀", "request": "빔프로젝터", "due": "2026-11-19"}]})


def test_inputs_dates_accepted_by_module_check():
    ev = make_event()
    doc = "회신: 2026. 11. 26.(목)까지\n관련: 미래전략팀-101(2026. 11. 2.)"
    plain = check_document(doc, ev, NOEND)
    assert kinds(plain).count("근거 없는 날짜") == 2
    fs = check_module_document("coop_letter", doc, ev, {
        "approval_ref": "미래전략팀-101(2026. 11. 2.)", "reply_due": "2026-11-26"},
        BundleOptions(money_hangul={}), )
    assert "근거 없는 날짜" not in kinds(fs)


# ---- 구획·부속 산출물(sub_checks) --------------------------------------------------

VENUE_DOC = """\
# 제2공학관 세미나실 사용 신청 내용

| 항목 | 내용 |
|---|---|
| 행사명 | 2026 데이터 활용 공유회 |
| 사용 일자·시간 | 2026. 12. 4.(금) 14:00~16:00 |
| 장소 | 제2공학관 세미나실 |
| 인원 | 40명 |

## 협조 공문 초안

수신  시설관리팀
제목  2026 데이터 활용 공유회 장소 사용 협조 요청

1. 위 호와 관련하여 2026 데이터 활용 공유회를 개최하고자 하오니 협조하여 주시기 바랍니다.
  가. 일시: 2026. 12. 4.(금) 14:00~16:00
  나. 장소: 제2공학관 세미나실

붙임  1. 장비·집기 요청 1부.  끝.
"""


def test_find_section():
    assert find_section(VENUE_DOC, "협조 공문 초안") == 9
    assert find_section("본문", "협조 공문 초안") is None


def test_venue_split_check_clean():
    fs = check_module_document("venue", VENUE_DOC, make_event(), {}, B)
    assert fs == []


def test_venue_split_letter_uses_official_profile():
    # 공문 구획에서 '끝.'을 빼면 공문(official) 프로필이라 주의, 줄 번호는 원고 기준
    doc = VENUE_DOC.replace("1부.  끝.", "1부.")
    fs = check_module_document("venue", doc, make_event(), {}, B)
    assert [(f.kind, f.line) for f in fs] == [("끝 표시", 19)]
    # 정리표(report) 구획의 날짜 표기 문제는 앞 구획 설정으로, 줄 번호 그대로
    doc2 = VENUE_DOC.replace("| 사용 일자·시간 | 2026. 12. 4.(금)", "| 사용 일자·시간 | 2026-12-04")
    fs2 = check_module_document("venue", doc2, make_event(), {}, B)
    assert ("날짜 표기", 6) in [(f.kind, f.line) for f in fs2]


def test_check_split_labels_missing_fact():
    ev = make_event()
    main = CheckOptions(required_facts=[], require_end_mark=False)
    sub = CheckOptions(required_facts=["venue"], require_end_mark=False)
    fs = check_split("머리\n## 공문\n본문", ev, main, sub, 1, sub_label="공문")
    assert [f.kind for f in fs] == ["필수 사실 누락"] and fs[0].message.startswith("[공문]")


def test_approval_body_part():
    body = """\
수신  내부결재
제목  2026 데이터 활용 공유회 계획

데이터 활용 사례를 공유하고자 아래와 같이 공유회를 개최하고자 합니다.

- 아 래 -

1. 운영기간: 2026. 12. 4.(금) 14:00~16:00
2. 대상: 교직원(40명)
3. 주요내용: 사례 발표, 질의응답
4. 소요예산: 280,000원(금이십팔만원)

붙임  1. 2026 데이터 활용 공유회 계획(안) 1부.  끝.
"""
    assert check_module_document("plan", body, make_event(), {}, B, part="approval_body") == []
    bad = body.replace("(금이십팔만원)", "").replace("1부.  끝.", "1부.")
    ks = kinds(check_module_document("plan", bad, make_event(), {}, B, part="approval_body"))
    assert sorted(ks) == ["금액 한글", "끝 표시"]


def test_plan_award_prize_allowed():
    ev = make_event()
    doc = "시상: 최우수상 1팀 300,000원"
    assert "금액" in kinds(check_document(doc, ev, NOEND))
    fs = check_module_document("plan", doc, ev, {"awards": [{"name": "최우수상", "teams": 1, "prize": 300000}]},
                               BundleOptions(money_hangul={}))
    assert "금액" not in kinds(fs)


def test_module_check_venue_deadline():
    fs = check_module_document("venue", VENUE_DOC, make_event(), {}, B,
                               today=date(2026, 11, 25), venue_deadline=date(2026, 11, 27))
    assert kinds(fs) == ["장소 기한"]


def test_check_format_profile_scopes_direct():
    doc = "2026-12-04 오후 2시\n| 2026-12-04 | 오후 2시 |"
    prof = CheckProfile(date_scope="tables", time_scope="none", end_mark=False)
    fs = check_format(doc, True, prof)
    assert [(f.kind, f.line) for f in fs] == [("날짜 표기", 2)]
