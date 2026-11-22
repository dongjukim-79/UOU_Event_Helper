"""행사일 기준 업무 날짜 계산과 상태.

선행 관계는 알려주기만 하고 막지 않는다(decisions.md 6번).
"""
from __future__ import annotations

from datetime import date, timedelta

from app.contracts import (
    PlannedTask,
    RemovedTask,
    ScheduleFile,
    SchedulePatch,
    ScheduleView,
    TaskState,
)
from app.events.schema import Event
from app.events.store import KST
from app.modules import registry
from app.modules.manifest import ScheduleTask
from app.schedule.holidays import COVERED_YEARS
from app.schedule.template import all_tasks, default_tasks, shown_on_event

DONE = {"완료", "건너뜀"}


def shift_to_workday(d: date, holiday_set: set[date], forward: bool = False) -> date:
    """주말·공휴일이면 앞 평일로 당긴다(forward면 다음 평일로 미룬다)."""
    step = timedelta(days=1 if forward else -1)
    while d.weekday() >= 5 or d in holiday_set:
        d += step
    return d


def due_date(nominal: date, offset_days: int, holiday_set: set[date]) -> date:
    """행사 전 업무는 앞 평일, 행사 뒤 업무는 다음 평일 — 행사일을 넘어 옮기지 않는다.
    행사 당일 업무는 행사가 주말이어도 그날이다."""
    if offset_days == 0:
        return nominal
    return shift_to_workday(nominal, holiday_set, forward=offset_days > 0)


def _collect(event: Event, sf: ScheduleFile) -> list[tuple[ScheduleTask, bool]]:
    """(업무, 사용자 추가 여부). 기본 업무와 key가 겹치는 사용자 업무는 무시한다."""
    items = [(t, False) for t in default_tasks(event)]
    seen = {t.key for t, _ in items}
    for c in sf.custom:
        if c.key in seen:
            continue
        seen.add(c.key)
        items.append((ScheduleTask(key=c.key, title=c.title, offset_days=c.offset_days,
                                   module=c.module, human_only=c.human_only), True))
    return items


def created_date(event: Event) -> date:
    """행사를 만든 날(서울 날짜)."""
    c = event.created_at
    return (c.astimezone(KST) if c.tzinfo is not None else c).date()


def plan(event: Event, sf: ScheduleFile, today: date, holiday_set: set[date], *,
         for_event_screen: bool = False) -> ScheduleView:
    """for_event_screen이면 행사 화면 일정표용 — 이 행사에서 고른 열린 모듈의 업무만 보이고
    (template.shown_on_event), 나머지는 hidden으로 제목만 알린다. 문서 사실 대조·회고는 기본값(전부)을 쓴다."""
    start = event.start_date
    collected = _collect(event, sf)
    hidden: list[RemovedTask] = []
    if for_event_screen:
        by_key = {t.key: t for t, _ in collected}
        kept = []
        for t, c in collected:
            st = sf.tasks.get(t.key)
            if c or shown_on_event(event, t, st, by_key):
                kept.append((t, c))
            elif not (st is not None and st.removed):   # 이미 뺀 업무는 숨김 목록에도 넣지 않는다
                hidden.append(RemovedTask(key=t.key, title=t.title))
        collected = kept
    items = [(t, c) for t, c in collected if not sf.tasks.get(t.key, TaskState()).removed]
    removed = [RemovedTask(key=t.key, title=t.title) for t, _ in collected
               if sf.tasks.get(t.key, TaskState()).removed]
    made_on = created_date(event)
    status_of = {t.key: sf.tasks.get(t.key, TaskState()).status for t, _ in items}

    planned: list[PlannedTask] = []
    for task, custom in items:
        state = sf.tasks.get(task.key, TaskState())
        # 7단계: 회고 오프셋 제안을 [적용]한 값이 있으면 기본 오프셋 대신(행사일이 바뀌어도 따라간다, 3-2-7)
        offset = state.offset_override if state.offset_override is not None else task.offset_days
        nominal = start + timedelta(days=offset)
        if state.manual_date is not None:
            due, manual = state.manual_date, True  # 직접 정한 날짜는 당기지 않는다
        else:
            due, manual = due_date(nominal, offset, holiday_set), False
        done = state.status in DONE
        # 만든 날 이미 지난 업무는 '기한 지남'이 아니라 '만들기 전에 지난 업무'(사람이 날짜를 직접 정하면 그 날짜로 본다)
        before_created = (not done) and (not manual) and due < made_on
        mod = registry.get(task.module)
        planned.append(PlannedTask(
            key=task.key,
            title=task.title,
            offset_days=offset,
            due=due,
            nominal=nominal,
            shifted=(not manual) and due != nominal,
            manual=manual,
            status=state.status,
            module=task.module,
            module_name=mod.name if mod else None,
            human_only=task.human_only,
            depends_on=list(task.depends_on),
            # 빠진(removed) 선행 업무는 알림 대상이 아니다
            blocked_by=[k for k in task.depends_on if k in status_of and status_of[k] not in DONE],
            overdue=due < today and not done and not before_created,
            is_today=due == today,
            memo=state.memo,
            custom=custom,
            done_on=state.done_on,
            offset_override=state.offset_override,
            default_offset_days=task.offset_days,
            before_created=before_created,
        ))

    # 안정 정렬 — 같은 날·같은 기준일은 선행 순(docs/stage6-design.md 8장), 그다음 선언 순서
    depth = {p.key: _same_day_depth(p, planned) for p in planned}   # sort 중에는 목록이 비어 보이므로 미리 잰다
    planned.sort(key=lambda p: (p.due, p.offset_days, depth[p.key]))
    focus = [p.key for p in planned if p.overdue or (p.is_today and p.status not in DONE)]
    return ScheduleView(
        event_id=event.id,
        today=today,
        d_day=(start - today).days,
        tasks=planned,
        focus=focus,
        removed=removed,
        hidden=hidden,
        # 직접 정한 날짜는 공휴일을 따지지 않으므로 뺀다.
        uncovered_years=sorted({y for p in planned if not p.manual
                                for y in (p.nominal.year, p.due.year) if y not in COVERED_YEARS}),
    )


def apply_patch(sf: ScheduleFile, key: str, patch: SchedulePatch, *, today: date | None = None) -> ScheduleFile:
    """업무 상태를 바꾼다. 7단계(docs/stage7-design.md 1-3, 질문 25): today를 주면 끝낸 날(done_on)을 함께 적는다 —
    완료·건너뜀이 되는 순간 오늘(이미 끝난 상태끼리 바꾸면 처음 날 유지), 예정·진행 중으로 되돌리면 지운다.
    today가 None이면 done_on을 건드리지 않는다('진행 중'만 올리는 호출 — docs/store·parking).
    patch.done_on은 사람이 끝낸 날을 고친 값이다(끝난 업무만 — 아니면 ValueError → 422)."""
    known = {t.key for t in all_tasks()} | {c.key for c in sf.custom}
    if key not in known:
        raise KeyError(key)
    new = sf.model_copy(deep=True)
    state = new.tasks.get(key, TaskState()).model_copy()
    if patch.status is not None:
        was_done = state.status in DONE
        state.status = patch.status
        if today is not None:
            if patch.status in DONE:
                if not was_done or state.done_on is None:
                    state.done_on = today
            else:
                state.done_on = None
    if patch.done_on is not None:
        if state.status not in DONE:
            raise ValueError("끝내지 않은 업무에는 끝낸 날을 적을 수 없습니다. 먼저 완료·건너뜀으로 바꾸세요")
        if today is not None and patch.done_on > today:
            # 7단계 E2E에서 찾음: 미래 날짜를 끝낸 날로 받으면 회고 지연 일수·오프셋 제안이 틀어진다
            raise ValueError("끝낸 날은 오늘보다 뒤일 수 없습니다")
        state.done_on = patch.done_on
    if patch.clear_offset_override:
        state.offset_override = None
    elif patch.offset_override is not None:
        state.offset_override = patch.offset_override
    if patch.clear_manual_date:
        state.manual_date = None
    elif patch.manual_date is not None:
        state.manual_date = patch.manual_date
    if patch.memo is not None:
        state.memo = patch.memo
    if patch.removed is not None:
        state.removed = patch.removed
    new.tasks[key] = state
    return new


def _same_day_depth(p: PlannedTask, planned: list[PlannedTask]) -> int:
    """같은 날·같은 기준일 업무들 사이의 선행 깊이(선행이 없으면 0). 순환이 있어도 끝난다."""
    group = {q.key: q for q in planned if q.due == p.due and q.offset_days == p.offset_days}
    seen: set[str] = set()

    def depth(key: str) -> int:
        if key in seen:
            return 0
        seen.add(key)
        deps = [d for d in group[key].depends_on if d in group]
        return 1 + max((depth(d) for d in deps), default=-1)

    return depth(p.key)
