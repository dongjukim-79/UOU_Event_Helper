"""행사·일정·산출물 API."""
from __future__ import annotations

import threading
from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import ApiError, events_root, load_settings, today
from app.contracts import (
    ArtifactView, EventDetail, EventListView, EventSummary, ScheduleFile, SchedulePatch, ScheduleView, Settings,
)
from app.events.artifacts import list_artifacts
from app.events.schema import Event, EventInput, derived
from app.events.store import EventStore
from app.schedule.holidays import holidays
from app.schedule.planner import apply_patch, plan

router = APIRouter(prefix="/api/events", tags=["events"])

_DONE = {"완료", "건너뜀"}


class EventUpdate(BaseModel):
    revision: int
    data: EventInput


_stores_guard = threading.Lock()


def _store(request: Request) -> tuple[EventStore, Settings]:
    """행사 루트마다 저장소 하나를 앱에 두고 쓴다 — 캐시가 살아 있어야 단건 조회가 전체를 훑지 않는다."""
    s = load_settings(request)
    root = events_root(s)
    state = request.app.state
    with _stores_guard:
        stores: dict[str, EventStore] = getattr(state, "event_stores", None) or {}
        state.event_stores = stores
        store = stores.get(str(root))
        if store is None:
            store = stores[str(root)] = EventStore(root)
    return store, s


def _read_schedule(store: EventStore, event_id: str, folder: str | None = None) -> ScheduleFile:
    try:
        return store.read_schedule(event_id, folder)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def _detail(event: Event, folder: str) -> EventDetail:
    return EventDetail(event=event, derived=derived(event), folder=folder)


def _plan(store: EventStore, s: Settings, event: Event, today_: date,
          sf: ScheduleFile | None = None) -> ScheduleView:
    if sf is None:
        sf = _read_schedule(store, event.id)
    return plan(event, sf, today_, holidays(s.holidays_extra))


@router.get("", response_model=EventListView)
def list_events(request: Request) -> EventListView:
    """행사 목록. 읽지 못한 폴더는 조용히 빼지 않고 skipped로 알린다(더 새 앱이 저장한 행사 등)."""
    store, s = _store(request)
    t = today(request)
    hol = holidays(s.holidays_extra)
    rows, skipped = store.list_with_skipped()
    out: list[EventSummary] = []
    for event, folder in rows:
        try:
            sf = store.read_schedule(event.id, folder)
        except (OSError, ValueError):
            # 행사 하나의 일정 파일이 깨져도 목록은 떠야 한다. 다음 업무만 비워 둔다.
            out.append(EventSummary(
                id=event.id, title=event.title, kind=event.kind, starts_at=event.starts_at,
                d_day=(event.start_date - t).days, folder=folder, next_task=None,
            ))
            continue
        view = plan(event, sf, t, hol)
        nxt = next((task.title for task in view.tasks if task.status not in _DONE), None)
        out.append(EventSummary(
            id=event.id, title=event.title, kind=event.kind, starts_at=event.starts_at,
            d_day=view.d_day, folder=folder, next_task=nxt,
        ))
    return EventListView(events=out, skipped=skipped)


@router.post("", response_model=EventDetail, status_code=201)
def create_event(request: Request, data: EventInput) -> EventDetail:
    store, s = _store(request)
    if "template_bundle" not in data.model_fields_set:
        # 요청에 양식 묶음이 없으면 설정의 기본 묶음(Settings.default_bundle)으로 만든다
        data = data.model_copy(update={"template_bundle": s.default_bundle})
    event, folder = store.create(data)
    return _detail(event, folder)


@router.get("/{event_id}", response_model=EventDetail)
def get_event(request: Request, event_id: str) -> EventDetail:
    store, _ = _store(request)
    event, folder = store.get(event_id)
    return _detail(event, folder)


@router.put("/{event_id}", response_model=EventDetail)
def update_event(request: Request, event_id: str, body: EventUpdate) -> EventDetail:
    store, _ = _store(request)
    store.update(event_id, body.data, body.revision)
    # 폴더 이름이 바뀌었을 수 있어 다시 읽는다.
    event, folder = store.get(event_id)
    return _detail(event, folder)


@router.get("/{event_id}/schedule", response_model=ScheduleView)
def get_schedule(request: Request, event_id: str) -> ScheduleView:
    store, s = _store(request)
    event, folder = store.get(event_id)
    view = _plan(store, s, event, today(request), _read_schedule(store, event_id, folder))
    # 6단계: 영수증 모듈이 열렸으면 영수증 업무에 하위 상태를 단다(8장, 상태는 바꾸지 않음)
    from app.accounting.progress import annotate
    from app.retro.progress import annotate as retro_annotate
    # 7단계: 회고 메모·회고 정리 업무의 하위 상태와 완료 후보(docs/stage7-design.md 3-2-5)
    return retro_annotate(annotate(view, store.root / folder), store.root / folder)


@router.patch("/{event_id}/schedule/{task_key}", response_model=ScheduleView)
def patch_schedule(request: Request, event_id: str, task_key: str, patch: SchedulePatch) -> ScheduleView:
    store, s = _store(request)
    # 업무 여러 개를 연달아 바꾸면 요청이 동시에 온다. 읽기부터 쓰기까지 묶어 변경이 사라지지 않게 한다.
    with store.schedule_lock(event_id):
        event, folder = store.get(event_id)
        sf = _read_schedule(store, event_id, folder)
        try:
            sf = apply_patch(sf, task_key, patch, today=today(request))   # 7단계: 끝낸 날(done_on)
        except KeyError as e:
            raise ApiError(404, "not_found", f"일정에 없는 업무입니다: {task_key}") from e
        except ValueError as e:
            raise ApiError(422, "invalid", str(e)) from e
        store.write_schedule(event_id, sf)
    return _plan(store, s, event, today(request), sf)


@router.get("/{event_id}/artifacts", response_model=list[ArtifactView])
def get_artifacts(request: Request, event_id: str) -> list[ArtifactView]:
    store, _ = _store(request)
    event, folder = store.get(event_id)
    return list_artifacts(event, store.root / folder)
