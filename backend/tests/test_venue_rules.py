"""장소 규칙 시험 — 시설 × 신분 × 대외 사용자 → 기한·경유·제출처(docs/stage2-design.md 3-4, 8장).

행사·시설 이름은 모두 지어낸 값이다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.blocks.api import router
from app.blocks.venue_rules import (
    MANAGER_CHECK,
    deadline_finding,
    fact_dates,
    manager_check_task,
    match_builtin,
    venue_rule,
)
from app.contracts import VenueInputs, VenueRule
from app.events.schema import Event, Venue
from app.schedule.holidays import holidays

KST = timezone(timedelta(hours=9))
H = holidays()


def make_event(day: date = date(2026, 12, 4), name: str = "대학회관 해송홀", kind: str = "해송홀") -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    return Event(id="e_v", title="가상 설명회", starts_at=datetime(day.year, day.month, day.day, 14, tzinfo=KST),
                 venue=Venue(name=name, kind=kind), created_at=now, updated_at=now)


def rule(ev: Event, extra=(), **inputs):
    return venue_rule(ev, VenueInputs(**inputs), extra, H)


# ---- 규정 시설 -----------------------------------------------------------------------

def test_haesong_staff_7_days():
    r = rule(make_event(), applicant_role="직원")
    assert r.source == "규정"
    assert r.deadline == date(2026, 11, 27) and not r.shifted
    assert r.via == "총무처장"
    assert r.submit_to == "총무처(시설관리팀)"
    assert r.basis == "3-1-16 제4조"
    assert r.lead_label == "사용 7일 전"


def test_haesong_roles():
    ev = make_event()
    assert rule(ev, applicant_role="전임교원").via == "교무처장"
    assert rule(ev, applicant_role="학생").via == "학생복지처장"
    r = rule(ev, applicant_role="비전임교원")
    assert "확인 필요" in r.via_text
    assert any("확인 필요" in n for n in r.notes)


def test_haesong_external_org_has_no_month_rule():
    r = rule(make_event(), external_org_user=True)
    assert r.deadline == date(2026, 11, 27)          # 별도 규정 없음 → 7일
    assert r.via == ""
    assert any("별도 기한 규정이 없어" in n for n in r.notes)


def test_student_hall_roles_and_external_month():
    ev = make_event(name="학생회관 공연장", kind="학생회관")
    r = rule(ev, applicant_role="학생")
    assert r.via == "학생지원처장" and r.submit_to == "학생지원처(학생복지팀)"
    assert r.deadline == date(2026, 11, 27)
    assert rule(ev, applicant_role="비전임교원").via == "교무처장"
    assert rule(ev, applicant_role="직원").via == "총무처장"
    ext = rule(ev, external_org_user=True)
    assert ext.deadline == date(2026, 11, 4)          # 1개월 전(수)
    assert "1개월" in ext.lead_label
    assert ext.lead_days == 30


def test_gym_student_via_welfare_and_staff_none():
    ev = make_event(name="체육관", kind="체육관")
    s = rule(ev, applicant_role="학생")
    assert s.via == "학생복지부"
    assert any("확인 필요" in n for n in s.notes)
    assert s.lead_label == "사용 1주일 전"
    assert s.basis.startswith("3-1-17 제10조")
    staff = rule(ev, applicant_role="직원")
    assert staff.via == "" and staff.via_text == "없음"
    assert staff.submit_to == "총무처(시설관리팀)"
    assert rule(ev, external_org_user=True).deadline == date(2026, 11, 4)


def test_external_attendees_do_not_change_deadline():
    ev = make_event(name="학생회관 전시실", kind="학생회관")
    ev.audience.external = True
    assert rule(ev).deadline == date(2026, 11, 27)    # 학외 참석자 여부와 무관하게 D-7


def test_month_before_clamps_day():
    ev = make_event(day=date(2027, 3, 31), name="체육관", kind="체육관")
    r = rule(ev, external_org_user=True)
    assert r.nominal_deadline == date(2027, 2, 28)
    assert r.deadline == date(2027, 2, 26)            # 2/28 일요일 → 금요일


# ---- 주말·공휴일 --------------------------------------------------------------------

def test_weekend_deadline_moves_to_previous_weekday():
    r = rule(make_event(day=date(2026, 12, 12)))      # 토요일 행사 → 12/5 토 → 12/4 금
    assert r.nominal_deadline == date(2026, 12, 5)
    assert r.deadline == date(2026, 12, 4) and r.shifted


def test_holiday_deadline_moves_to_previous_weekday():
    r = rule(make_event(day=date(2026, 10, 16)))      # 10/9 한글날 → 10/8 목
    assert r.deadline == date(2026, 10, 8) and r.shifted
    assert fact_dates(r) == [date(2026, 10, 8), date(2026, 10, 9)]


# ---- 등록 시설·미등록 시설 ------------------------------------------------------------

EXTRA = [
    VenueRule(facility="세미나실", manager_dept="가상대학 행정실", lead_days=5, method="예약 화면", via="학과장"),
    VenueRule(facility="가상관 101호"),
]


def test_registered_facility_by_venue_name():
    ev = make_event(name="가상공학관 세미나실", kind="강의실")
    r = rule(ev, EXTRA)
    assert r.source == "등록"
    assert r.nominal_deadline == date(2026, 11, 29)    # 5일 전(일요일)
    assert r.deadline == date(2026, 11, 27) and r.shifted
    assert r.submit_to == "가상대학 행정실" and r.method == "예약 화면" and r.via == "학과장"
    assert not r.needs_manager_check


def test_registered_facility_without_lead_or_dept():
    ev = make_event(name="가상관 101호", kind="강의실")
    r = rule(ev, EXTRA)
    assert r.source == "등록"
    assert r.deadline == date(2026, 11, 27)            # lead_days None → D-7
    assert r.submit_to == MANAGER_CHECK and r.needs_manager_check


def test_unregistered_facility_defaults_and_task():
    ev = make_event(name="가상관 202호", kind="강의실")
    r = rule(ev, EXTRA)
    assert r.source == "기본"
    assert r.deadline == date(2026, 11, 27)
    assert r.submit_to == MANAGER_CHECK and r.needs_manager_check
    task = manager_check_task(r, ev.start_date)
    assert task is not None and task.offset_days == -14 and task.human_only
    assert "관리부서 확인" in task.title
    assert manager_check_task(rule(make_event()), date(2026, 12, 4)) is None


def test_inputs_facility_overrides_and_name_match():
    ev = make_event(name="가상관 202호", kind="기타")
    assert rule(ev, facility="체육관").submit_to == "총무처(시설관리팀)"
    assert rule(ev, EXTRA, facility="세미나실").source == "등록"
    ev2 = make_event(name="본관 옆 체육관", kind="기타")
    assert rule(ev2).basis.startswith("3-1-17")
    assert match_builtin("대학회관해송홀").key == "해송홀"
    assert match_builtin("가상관") is None


# ---- 기한 알림 ------------------------------------------------------------------------

def test_deadline_finding():
    r = rule(make_event())                             # 기한 11/27
    assert deadline_finding(r, date(2026, 11, 20)) is None
    near = deadline_finding(r, date(2026, 11, 25))
    assert near.level == "주의" and near.kind == "장소 기한" and "2일 남았" in near.message
    assert "오늘" in deadline_finding(r, date(2026, 11, 27)).message
    assert "지났" in deadline_finding(r, date(2026, 11, 30)).message


def test_rules_api():
    app = FastAPI()
    app.include_router(router)
    rows = TestClient(app).get("/api/venue-rules").json()
    assert [r["key"] for r in rows] == ["해송홀", "학생회관", "체육관"]
    assert rows[1]["external"] == "1개월 전"
    assert rows[2]["via"]["직원"] == "없음"
