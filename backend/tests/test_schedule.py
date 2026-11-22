"""D-day 일정 계산 시험 — 주말·공휴일 당김, 행사일 변경 재계산, 직접 바꾼 날짜 보존."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.contracts import CustomTask, ScheduleFile, SchedulePatch, TaskState
from app.events.schema import Audience, Event
from app.schedule.holidays import holidays
from app.schedule.planner import apply_patch, plan, shift_to_workday
from app.schedule.template import default_tasks

KST = timezone(timedelta(hours=9))
H = holidays()


def make_event(start: date = date(2026, 12, 4), **kw) -> Event:
    # 만든 날을 일정보다 앞에 둔다 — 만든 날 이전 업무는 '기한 지남'이 아니라 before_created로 따로 센다
    now = datetime(2026, 1, 5, 9, tzinfo=KST)
    return Event(id="e_test", title="가상 행사", kind="공유회",
                 starts_at=datetime(start.year, start.month, start.day, 14, tzinfo=KST),
                 created_at=now, updated_at=now, **kw)


def by_key(view):
    return {t.key: t for t in view.tasks}


# ---- 공휴일 ---------------------------------------------------------------

def test_holidays_contains_listed_dates():
    for d in [date(2026, 3, 2), date(2026, 6, 3), date(2026, 10, 5), date(2027, 2, 9),
              date(2027, 10, 11), date(2027, 12, 27)]:
        assert d in H
    # 노동절·제헌절(2026-04-28 관공서 공휴일 규정 개정)과 2027년 대체공휴일까지 — 내장 파일 kr_holidays.json
    for d in [date(2026, 5, 1), date(2026, 7, 17), date(2027, 5, 3), date(2027, 7, 19)]:
        assert d in H
    assert len([d for d in H if d.year == 2026]) == 22
    assert len([d for d in H if d.year == 2027]) == 24


def test_holidays_extra():
    extra = date(2026, 12, 3)
    assert extra in holidays([extra]) and extra not in H


# ---- 당기기 ---------------------------------------------------------------

def test_shift_weekend_to_friday():
    assert shift_to_workday(date(2026, 12, 5), H) == date(2026, 12, 4)  # 토 → 금
    assert shift_to_workday(date(2026, 12, 6), H) == date(2026, 12, 4)  # 일 → 금


def test_shift_over_holiday_chain():
    # 2026-10-05(월, 대체) → 10-04 일 → 10-03 토(개천절) → 10-02 금
    assert shift_to_workday(date(2026, 10, 5), H) == date(2026, 10, 2)
    # 2026-02-18(수, 설) → 2-13 금
    assert shift_to_workday(date(2026, 2, 18), H) == date(2026, 2, 13)


def test_plan_shifts_and_marks():
    ev = make_event(date(2026, 12, 4))  # 금요일
    v = plan(ev, ScheduleFile(), date(2026, 11, 15), H)
    t = by_key(v)
    # D-1 = 12-03(목) 그대로
    assert t["rehearsal"].due == date(2026, 12, 3) and not t["rehearsal"].shifted
    # D+1 = 12-05(토) → 행사 뒤 업무라 다음 평일 12-07(월)
    assert t["survey"].nominal == date(2026, 12, 5)
    assert t["survey"].due == date(2026, 12, 7) and t["survey"].shifted
    # D+3 = 12-07(월) 그대로
    assert t["retro"].due == date(2026, 12, 7)
    assert v.d_day == 19
    # 3단계 새 업무 5개(stage3-design 8장) + 4단계 6개(stage4-design 8장) + 5단계 4개(stage5-design 8장)
    # + 6단계 3개(stage6-design 8장) + 7단계 2개(stage7-design 7장)
    assert len(v.tasks) == 38


def test_tasks_sorted_by_due_then_offset():
    v = plan(make_event(), ScheduleFile(), date(2026, 11, 15), H)
    keys = [(t.due, t.offset_days) for t in v.tasks]
    assert keys == sorted(keys)
    t = by_key(v)
    # 행사 뒤 업무는 행사 당일보다 앞서지 않는다
    assert v.tasks.index(t["event_day"]) < v.tasks.index(t["survey"])


# ---- 상태·선행·focus --------------------------------------------------------

def test_blocked_by_and_overdue_and_focus():
    ev = make_event(date(2026, 12, 4))
    sf = ScheduleFile(tasks={
        "basic_info": TaskState(status="완료"),
        "plan_draft": TaskState(status="진행 중"),
    })
    today = date(2026, 10, 26)  # D-39
    v = plan(ev, sf, today, H)
    t = by_key(v)
    assert t["plan_draft"].blocked_by == []                      # basic_info 완료
    assert t["internal_approval"].blocked_by == ["plan_draft"]   # 진행 중이라 알림
    assert t["basic_info"].overdue is False                      # 완료는 기한 지남 아님
    # D-40 = 10-25(일) → 10-23(금) — 기한 지남
    assert t["plan_draft"].due == date(2026, 10, 23) and t["plan_draft"].overdue
    assert v.focus == ["plan_draft"]


def test_is_today_in_focus_and_order():
    ev = make_event(date(2026, 12, 4))
    today = date(2026, 11, 6)  # coop_letter D-28
    v = plan(ev, ScheduleFile(), today, H)
    t = by_key(v)
    assert t["coop_letter"].is_today
    # 앞선 업무들은 기한 지남 → due 순으로 먼저
    assert v.focus[:3] == ["basic_info", "plan_draft", "internal_approval"]
    # banner_items(D-30, 4단계)도 기한 지남
    # 5단계 recruit_page_setup(D-26 = 11-08 일 → 11-06 금)도 오늘
    assert set(v.focus) == {"basic_info", "plan_draft", "internal_approval", "venue_request", "banner_items",
                            "coop_letter", "recruit_page_setup", "event_page_setup"}


def test_done_today_not_in_focus():
    ev = make_event(date(2026, 12, 4))
    sf = ScheduleFile(tasks={"rehearsal": TaskState(status="완료")})
    v = plan(ev, sf, date(2026, 12, 3), H)
    assert by_key(v)["rehearsal"].is_today
    assert "rehearsal" not in v.focus


def test_removed_excluded_and_does_not_block():
    sf = ScheduleFile(tasks={"plan_draft": TaskState(removed=True)})
    v = plan(make_event(), sf, date(2026, 11, 15), H)
    t = by_key(v)
    assert "plan_draft" not in t
    assert t["internal_approval"].blocked_by == []


def test_custom_task_included():
    sf = ScheduleFile(custom=[CustomTask(key="custom_flowers", title="꽃 주문", offset_days=-4)])
    v = plan(make_event(), sf, date(2026, 11, 15), H)
    t = by_key(v)["custom_flowers"]
    assert t.custom and t.human_only and t.due == date(2026, 11, 30)
    assert t.module is None and t.module_name is None


def test_module_name_filled():
    t = by_key(plan(make_event(), ScheduleFile(), date(2026, 11, 15), H))
    assert t["plan_draft"].module_name == "계획서(안)"
    assert t["basic_info"].human_only and t["basic_info"].module is None


# ---- 직접 바꾼 날짜·행사일 변경 -------------------------------------------------

def test_manual_date_not_shifted_and_preserved_on_event_change():
    sf = ScheduleFile()
    sf = apply_patch(sf, "rehearsal", SchedulePatch(manual_date=date(2026, 11, 28)))  # 토요일
    ev1 = make_event(date(2026, 12, 4))
    t1 = by_key(plan(ev1, sf, date(2026, 11, 15), H))
    assert t1["rehearsal"].due == date(2026, 11, 28) and t1["rehearsal"].manual
    assert not t1["rehearsal"].shifted

    ev2 = make_event(date(2026, 12, 11))  # 행사일 한 주 미룸
    t2 = by_key(plan(ev2, sf, date(2026, 11, 15), H))
    assert t2["rehearsal"].due == date(2026, 11, 28)         # 직접 정한 날짜 유지
    assert t2["retro"].due == date(2026, 12, 14)             # 나머지는 재계산
    assert t2["scenario"].due == t1["scenario"].due + timedelta(days=7)


def test_clear_manual_date():
    sf = apply_patch(ScheduleFile(), "rehearsal", SchedulePatch(manual_date=date(2026, 11, 28), memo="a"))
    sf = apply_patch(sf, "rehearsal", SchedulePatch(clear_manual_date=True))
    assert sf.tasks["rehearsal"].manual_date is None
    assert sf.tasks["rehearsal"].memo == "a"  # 다른 값은 그대로


def test_apply_patch_fields_and_immutability():
    orig = ScheduleFile()
    new = apply_patch(orig, "basic_info", SchedulePatch(status="완료", memo="확정", removed=False))
    assert orig.tasks == {}
    assert new.tasks["basic_info"] == TaskState(status="완료", memo="확정")


def test_apply_patch_unknown_key():
    with pytest.raises(KeyError):
        apply_patch(ScheduleFile(), "없는_업무", SchedulePatch(status="완료"))


def test_apply_patch_custom_key():
    sf = ScheduleFile(custom=[CustomTask(key="custom_x", title="x", offset_days=-1)])
    assert apply_patch(sf, "custom_x", SchedulePatch(status="완료")).tasks["custom_x"].status == "완료"


# ---- 기본 업무 목록 ----------------------------------------------------------

def test_venue_deadline_does_not_depend_on_external_audience():
    """규정: 1개월 전은 대외 기관·단체가 사용자일 때만. 교내 주최 행사는 학외 참석자가 있어도 7일 전."""
    ext = {t.key: t for t in default_tasks(make_event(audience=Audience(external=True)))}
    internal = {t.key: t for t in default_tasks(make_event())}
    assert len(internal) == 38   # 5단계 4개·6단계 1개·7단계 2개·행사 소개 1개 포함(stage5~7·event-page-design 일정 장)
    for tasks in (ext, internal):
        assert tasks["venue_deadline"].offset_days == -7
        assert "7일 전" in tasks["venue_deadline"].title
        assert "1개월" not in tasks["venue_request"].title
        assert "기한" not in tasks["venue_request"].title
    assert ext["venue_request"].title == internal["venue_request"].title
    assert ext["venue_deadline"].title == internal["venue_deadline"].title


def test_default_tasks_does_not_mutate_registry():
    default_tasks(make_event(audience=Audience(external=True)))
    from app.modules import registry
    venue = registry.get("venue")
    assert venue.schedule[0].title == "장소 확보 신청 (일찍 예약 권장)"


def test_before_created_is_not_overdue_nor_focus():
    """늦게 만든 행사: 만들기 전에 지난 업무는 overdue가 아니고 '오늘 할 일·기한 지남'(focus)에도 없다 —
    화면은 이것을 '만들기 전 지난 업무'로 따로 세어 범례·오늘 할 일 문구와 맞춘다(2차 묶음 검수)."""
    now = datetime(2026, 11, 20, 9, tzinfo=KST)
    ev = Event(id="e_late", title="가상 행사", kind="공유회",
               starts_at=datetime(2026, 12, 4, 14, tzinfo=KST), created_at=now, updated_at=now)
    view = plan(ev, ScheduleFile(), date(2026, 11, 24), H)
    past = [t for t in view.tasks if t.before_created]
    assert past, "만든 날 전에 기한이 지난 기본 업무가 있어야 한다"
    assert not any(t.overdue for t in past)
    assert not set(view.focus) & {t.key for t in past}
    # 만든 뒤에 지난 업무는 기한 지남으로 센다
    late_after = [t for t in view.tasks if not t.before_created and t.due < view.today and t.status == "예정"]
    assert all(t.overdue for t in late_after)
