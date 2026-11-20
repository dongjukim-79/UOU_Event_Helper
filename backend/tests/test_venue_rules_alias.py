"""장소 규칙 회귀 시험 — 일반 종류 장소가 이름의 별칭으로 규정 시설에 잘못 걸리지 않는지(3-4).

시설 이름은 모두 지어낸 값이다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.blocks.venue_rules import MANAGER_CHECK, match_builtin, venue_rule
from app.contracts import VenueInputs, VenueRule
from app.events.schema import Event, Venue
from app.schedule.holidays import holidays

KST = timezone(timedelta(hours=9))
H = holidays()


def make_event(name: str, kind: str) -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    return Event(id="e_va", title="가상 설명회", starts_at=datetime(2026, 12, 4, 14, tzinfo=KST),
                 venue=Venue(name=name, kind=kind), created_at=now, updated_at=now)


def rule(ev: Event, extra=(), **inputs):
    return venue_rule(ev, VenueInputs(**inputs), extra, H)


def test_generic_kind_does_not_match_builtin_by_name():
    r = rule(make_event("학생회관 3층 세미나실", "회의실"), external_org_user=True)
    assert r.source == "기본" and r.submit_to == MANAGER_CHECK
    assert r.lead_days == 7                       # 대외 사용자 1개월 전 규정이 붙지 않는다
    r2 = rule(make_event("체육관 앞 잔디광장", "외부"))
    assert r2.source == "기본" and r2.submit_to == MANAGER_CHECK


def test_student_hall_rule_needs_hall_or_gallery_in_name():
    assert match_builtin("학생회관 3층 세미나실") is None
    assert match_builtin("학생회관 공연장").key == "학생회관"
    assert match_builtin("학생회관 1층 전시실").key == "학생회관"
    assert match_builtin("학생회관").key == "학생회관"           # 키와 같으면 그 시설
    # 종류를 고르지 않은 경우(기타)에도 세미나실은 규정 시설이 아니다
    assert rule(make_event("학생회관 3층 세미나실", "기타")).source == "기본"


def test_generic_kind_still_uses_registered_facility():
    extra = [VenueRule(facility="학생회관 3층 세미나실", manager_dept="가상지원팀", lead_days=5)]
    r = rule(make_event("학생회관 3층 세미나실", "회의실"), extra)
    assert r.source == "등록" and r.submit_to == "가상지원팀" and r.lead_days == 5


def test_name_inferred_builtin_gets_check_note():
    r = rule(make_event("학생회관 공연장", "기타"))
    assert r.source == "규정" and r.submit_to == "학생지원처(학생복지팀)"
    assert any("시설 판정 확인 필요" in n for n in r.notes)
    # 종류로 고른 규정 시설·키와 같은 이름은 추정이 아니다
    assert not any("시설 판정" in n for n in rule(make_event("대학회관 해송홀", "해송홀")).notes)
    assert not any("시설 판정" in n for n in rule(make_event("가상 행사장", "기타"), facility="해송홀").notes)
    assert any("시설 판정" in n for n in rule(make_event("가상 행사장", "기타"), facility="해송홀 로비").notes)
