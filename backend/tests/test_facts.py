"""사실 대조 시험 — 지어낸 행사로 깨끗한 문서(오탐 0)와 오류를 하나씩 넣은 문서."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.checks.facts import check_document, money_value
from app.checks.format_rules import check_format, find_dates
from app.contracts import CheckOptions
from app.events.schema import Audience, Budget, BudgetItem, Event, Venue

KST = timezone(timedelta(hours=9))
EXTRA = [date(2026, 11, 20), date(2026, 11, 27)]


def make_event(**kw) -> Event:
    now = datetime(2026, 11, 1, 9, 0, tzinfo=KST)
    data = dict(
        id="ev-test",
        title="2026 AI 활용 사례 공유회",
        kind="공유회",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST),   # 금요일
        ends_at=datetime(2026, 12, 4, 16, 0, tzinfo=KST),
        venue=Venue(name="제1공학관 세미나실", kind="회의실"),
        audience=Audience(description="교직원", capacity=40),
        budget=Budget(source="부서 운영비", items=[
            BudgetItem(name="다과", unit_price=5000, quantity=40, unit="인"),
            BudgetItem(name="인쇄", unit_price=2000, quantity=40, unit="부"),
        ]),
        created_at=now,
        updated_at=now,
    )
    data.update(kw)
    return Event(**data)


CLEAN = """\
# 2026 AI 활용 사례 공유회 계획(안)

2026. 11. 15. 작성

□ 목적
 ○ 부서별 AI 활용 사례를 공유하여 업무 효율을 높임

□ 개요
 ○ 일시: 2026. 12. 4.(금) 14:00~16:00
 ○ 장소: 제1공학관 세미나실
 ○ 대상: 교직원 40명
  - 사전 신청자 우선, 2시간 진행

□ 세부 일정

| 시간 | 내용 | 담당 |
|---|---|---|
| 14:00~14:10 | 개회 및 인사 | 기획팀장 |
| 14:10~15:30 | 사례 발표 | 발표자 |
| 15:30~16:00 | 질의응답 | 전체 |

□ 소요 예산: 280,000원(부서 운영비)

| 항목 | 단가 | 수량 | 금액 | 비고 |
|---|---:|---:|---:|---|
| 다과 | 5,000 | 40 | 200,000 | 5,000원 * 40명 |
| 인쇄 | 2,000 | 40 | 80,000 | 안내 자료 |
| 합계 | | 80 | 280,000 | |

□ 추진 일정
 - 11. 20.(금) 장소 사용 신청
 - 11. 27.(금) 안내 공문 발송
 - 12. 4.(금) 행사 진행

붙임  1. 행사 안내문 1부.
      2. 참석 신청서 1부.  끝.
"""


def run(doc: str, event: Event | None = None, **opt) -> list:
    return check_document(doc, event or make_event(), CheckOptions(**opt) if opt else CheckOptions(),
                          extra_dates=EXTRA)


def kinds(findings) -> set[str]:
    return {f.kind for f in findings}


# ---- 깨끗한 문서 -------------------------------------------------------------

def test_clean_document_has_no_findings():
    all_facts = ["title", "date", "time", "venue", "capacity", "budget_total"]
    assert run(CLEAN, required_facts=all_facts) == []


def test_clean_document_format_rules_alone():
    assert check_format(CLEAN) == []


# ---- 오류를 하나씩 넣은 문서 -----------------------------------------------------

def _only(findings, kind: str):
    assert kinds(findings) == {kind}, [f.model_dump() for f in findings]
    return [f for f in findings if f.kind == kind]


def test_wrong_weekday():
    doc = CLEAN.replace("2026. 12. 4.(금) 14:00", "2026. 12. 4.(목) 14:00")
    [f] = _only(run(doc), "요일")
    assert f.level == "오류" and f.line == 9 and "금요일" in f.message


def test_wrong_weekday_full_word_and_yearless():
    doc = CLEAN.replace(" - 11. 20.(금)", " - 11. 20.(토요일)")
    [f] = _only(run(doc), "요일")
    assert f.line == 31


def test_table_total_wrong():
    doc = CLEAN.replace("| 인쇄 | 2,000 | 40 | 80,000 |", "| 인쇄 | 2,000 | 40 | 90,000 |")
    fs = run(doc)
    assert "표 합계" in kinds(fs) and kinds(fs) <= {"표 합계", "금액"}
    [t] = [f for f in fs if f.kind == "표 합계"]
    assert t.level == "오류" and t.line == 28 and "290,000" in t.message


def test_table_total_quantity_column():
    doc = CLEAN.replace("| 합계 | | 80 |", "| 합계 | | 70 |")
    [f] = _only(run(doc), "표 합계")
    assert "수량" in f.message


def test_missing_venue():
    doc = CLEAN.replace(" ○ 장소: 제1공학관 세미나실\n", "")
    [f] = _only(run(doc), "필수 사실 누락")
    assert f.level == "오류" and "장소" in f.message and f.line is None


def test_missing_title_ignores_spacing():
    doc = CLEAN.replace("# 2026 AI 활용 사례 공유회 계획(안)", "# 2026 AI활용 사례공유회 계획(안)")
    assert run(doc) == []
    doc = CLEAN.replace("# 2026 AI 활용 사례 공유회 계획(안)", "# 사례 발표회 계획(안)")
    [f] = _only(run(doc), "필수 사실 누락")
    assert "행사명" in f.message


def test_missing_date():
    doc = CLEAN.replace("2026. 12. 4.(금) 14:00", "2026. 12. 11.(금) 14:00")
    doc = doc.replace(" - 12. 4.(금) 행사 진행\n", "")
    fs = run(doc)
    assert kinds(fs) == {"필수 사실 누락", "근거 없는 날짜"}
    assert any("행사일" in f.message for f in fs if f.kind == "필수 사실 누락")


def test_required_time_capacity_budget():
    req = CheckOptions(required_facts=["time", "capacity", "budget_total"], check_format_rules=False)
    ok = "일시 14:00, 참석 40명, 예산 280,000원"
    assert check_document(ok, make_event(), req) == []
    assert check_document("일시 14:00, 참석 40명, 예산 280000", make_event(), req) == []
    for broken, word in [("일시 14:30, 참석 40명, 예산 280,000원", "시작 시각"),
                         ("일시 14:00, 참석 인원 미정, 예산 280,000원", "인원"),
                         ("일시 14:00, 참석 40명, 예산 1,280,000", "예산 합계")]:
        fs = [f for f in check_document(broken, make_event(), req) if f.kind == "필수 사실 누락"]
        assert len(fs) == 1 and word in fs[0].message, broken


def test_budget_total_in_manwon_form():
    doc = "행사 예산은 총 28만 원이다. 끝."
    fs = check_document(doc, make_event(), CheckOptions(required_facts=["budget_total"]))
    assert fs == []


def test_unfounded_date():
    doc = CLEAN.replace(" - 11. 27.(금) 안내 공문 발송", " - 12. 1.(화) 안내 공문 발송")
    [f] = _only(run(doc), "근거 없는 날짜")
    assert f.level == "주의" and f.line == 32


def test_header_date_outside_first_lines_is_checked():
    doc = CLEAN.replace("□ 목적", "□ 목적 (2026. 11. 15. 작성)")
    # 5줄 안이라 제외되는 첫 작성일은 그대로, 이 줄도 5번째 줄이라 제외
    assert run(doc) == []
    doc = CLEAN + "\n2026. 11. 15. 작성\n"
    assert "근거 없는 날짜" in kinds(run(doc, require_end_mark=False))


def test_wrong_amount():
    doc = CLEAN.replace("280,000원(부서 운영비)", "300,000원(부서 운영비)")
    [f] = _only(run(doc), "금액")
    assert f.level == "주의" and f.line == 22 and "300,000" in f.message


def test_amount_korean_units():
    assert money_value("20만") == 200_000
    assert money_value("5천") == 5_000
    assert money_value("1만 5천") == 15_000
    assert money_value("280,000") == 280_000
    ok = "다과비 20만 원, 인쇄비 8만원, 1인당 5천원. 끝."
    fs = check_document(ok, make_event(), CheckOptions(required_facts=[]))
    assert fs == []
    bad = check_document("다과비 25만 원. 끝.", make_event(), CheckOptions(required_facts=[]))
    assert [f.kind for f in bad] == ["금액"] and "250,000" in bad[0].message


def test_unit_price_formula_is_unit_price():
    doc = "산출: 2,000원 * 40명 = 80,000원. 끝."
    assert check_document(doc, make_event(), CheckOptions(required_facts=[])) == []


def test_amount_column_without_won():
    doc = CLEAN.replace("| 다과 | 5,000 |", "| 다과 | 6,000 |")
    [f] = _only(run(doc), "금액")
    assert f.line == 26 and "6,000" in f.message


def test_wrong_people_count():
    doc = CLEAN.replace("교직원 40명", "교직원 50명")
    [f] = _only(run(doc), "인원")
    assert f.level == "주의" and f.line == 11


def test_people_without_context_is_ignored():
    doc = "다과 50명분 준비. 끝."
    assert check_document(doc, make_event(), CheckOptions(required_facts=[])) == []
    doc = "참석 인원은 30명 내외. 끝."
    assert [f.kind for f in check_document(doc, make_event(), CheckOptions(required_facts=[]))] == ["인원"]


@pytest.mark.parametrize("token", ["[이름1]", "[전화2]", "[메일3]", "[차량1]", "[주민번호]"])
def test_leftover_symbol(token):
    doc = CLEAN.replace("기획팀장", f"기획팀장 {token}")
    [f] = _only(run(doc), "남은 기호")
    assert f.level == "오류" and f.line == 18 and token in f.excerpt


# ---- 학교 서식 ----------------------------------------------------------------

@pytest.mark.parametrize("bad", ["2026-12-04", "2026.12.4", "2026년 12월 4일", "2026. 12. 04.", "2026. 12. 4"])
def test_date_format(bad):
    doc = CLEAN.replace("2026. 12. 4.(금) 14:00", f"{bad}(금) 14:00")
    [f] = _only(run(doc), "날짜 표기")
    assert f.level == "주의" and f.line == 9


@pytest.mark.parametrize("bad", ["오후 2시", "2:00 PM", "14시", "오후 2시 30분", "9:00"])
def test_time_format(bad):
    doc = CLEAN.replace(" - 사전 신청자 우선, 2시간 진행", f" - 접수 {bad}부터")
    [f] = _only(run(doc), "시각 표기")
    assert f.level == "주의" and f.line == 12


def test_time_words_not_flagged():
    assert check_format("2시간 진행, 24시각제 사용, 1시험장. 끝.") == []


def test_end_mark_missing_with_attachment():
    doc = CLEAN.replace("1부.  끝.", "1부.")
    [f] = _only(run(doc), "끝 표시")
    assert f.line == 36


def test_end_mark_without_attachment():
    body = "□ 개요\n ○ 내용\n\n위와 같이 시행하고자 합니다.  끝.\n"
    assert check_format(body) == []
    fs = check_format(body.replace("  끝.", ""))
    assert [f.kind for f in fs] == ["끝 표시"] and fs[0].line == 4
    assert check_format(body.replace("  끝.", ""), require_end_mark=False) == []


def test_format_rules_can_be_turned_off():
    doc = CLEAN.replace("2026. 12. 4.(금) 14:00", "2026-12-04(금) 14:00").replace("  끝.", "")
    assert run(doc, check_format_rules=False) == []


# ---- 날짜 찾기·공통 ------------------------------------------------------------

def test_find_dates_forms():
    line = "2026. 12. 4.(금), 2026.12.4, 2026-12-04, 2026년 12월 4일(금요일), 12월 4일, 12. 4.(금)"
    ds = find_dates(line)
    assert [(d.year, d.month, d.day) for d in ds] == [
        (2026, 12, 4), (2026, 12, 4), (2026, 12, 4), (2026, 12, 4), (None, 12, 4), (None, 12, 4)]
    assert [d.weekday for d in ds] == ["금", None, None, "금", None, "금"]


def test_find_dates_ignores_numbers():
    assert find_dates("010-0000-0000, 1.5배, 붙임 1. 안내문, 버전 2.3") == []


def test_yearless_date_crosses_year():
    ev = make_event(starts_at=datetime(2027, 1, 15, 14, 0, tzinfo=KST), ends_at=None)
    doc = "2027. 1. 15.(금) 행사, 준비 12. 18.(금) 장소 신청. 끝."
    fs = check_document(doc, ev, CheckOptions(required_facts=[]), extra_dates=[date(2026, 12, 18)])
    assert fs == []


def test_multi_day_event_range_allowed():
    ev = make_event(ends_at=datetime(2026, 12, 5, 17, 0, tzinfo=KST))
    doc = "2026. 12. 4.(금) ~ 2026. 12. 5.(토) 이틀간. 끝."
    assert check_document(doc, ev, CheckOptions(required_facts=[])) == []


def test_no_duplicates_and_excerpt_limit():
    long = "가" * 100 + " 2026. 12. 4.(목) " + "나" * 100 + " 끝."
    fs = check_document(long + "\n" + long, make_event(), CheckOptions(required_facts=[]))
    keys = [(f.kind, f.line, f.excerpt) for f in fs]
    assert len(keys) == len(set(keys))
    assert [f.kind for f in fs] == ["요일", "요일"]
    assert all(len(f.excerpt) <= 80 and "4.(목)" in f.excerpt for f in fs)
    assert [f.line for f in fs] == [1, 2]
