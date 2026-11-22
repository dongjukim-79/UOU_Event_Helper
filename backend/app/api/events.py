"""행사·일정·산출물 API."""
from __future__ import annotations

import threading
from datetime import date, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import ApiError, events_root, load_settings, today
from app.contracts import (
    ArtifactView, EventDetail, EventListView, EventSummary, ScheduleBulkPatch, ScheduleFile, SchedulePatch,
    ScheduleView, Settings,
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


class TrashResult(BaseModel):
    folder: str          # 옮긴 뒤 '지운 행사' 안의 폴더 이름


class TrashedEvent(BaseModel):
    folder: str                      # '지운 행사' 안의 폴더 이름(되돌리기에 쓴다)
    title: str | None = None         # 읽지 못한 폴더면 None
    starts_at: datetime | None = None


class RestoreResult(BaseModel):
    folder: str
    event_id: str | None = None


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
    return plan(event, sf, today_, holidays(s.holidays_extra), for_event_screen=True)


def _new_drafts(root, folder: str) -> list[str]:
    """새 생성본(새 초안)이 있는 글 문서 이름 — 행사 화면 카드의 '새 초안 있음'(docs.stale.doc_flags)과 같은 판정.
    목록이 가벼워야 하므로 meta.json에 최신 생성본이 있는 글 문서만 원고 해시를 잰다. 읽기 오류는 건너뛴다."""
    from app.docs import store as ds
    from app.modules import registry
    path = root / folder
    out: list[str] = []
    for m in registry.all_modules():
        if m.doc_kind is None:
            continue
        try:
            meta = ds.read_meta(path, m.id)
            if meta is None or meta.latest_generation is None:
                continue
            if ds.has_newer_generation(meta, ds.current_sha(path, m.id)):
                out.append(m.name)
        except (OSError, ValueError):
            continue
    return out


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
                new_drafts=_new_drafts(store.root, folder),
            ))
            continue
        view = plan(event, sf, t, hol, for_event_screen=True)
        # 만들기 전에 이미 지난 업무는 '다음 할 일'로 내세우지 않는다
        nxt = next((task.title for task in view.tasks if task.status not in _DONE and not task.before_created), None)
        out.append(EventSummary(
            id=event.id, title=event.title, kind=event.kind, starts_at=event.starts_at,
            d_day=view.d_day, folder=folder, next_task=nxt, new_drafts=_new_drafts(store.root, folder),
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


@router.get("/trash", response_model=list[TrashedEvent])
def list_trash(request: Request) -> list[TrashedEvent]:
    """지운 행사(행사 루트의 '지운 행사' 폴더) 목록."""
    store, _ = _store(request)
    return [TrashedEvent(folder=name, title=ev.title if ev else None, starts_at=ev.starts_at if ev else None)
            for name, ev in store.list_trash()]


@router.post("/trash/{folder}/restore", response_model=RestoreResult)
def restore_event(request: Request, folder: str) -> RestoreResult:
    store, _ = _store(request)
    try:
        name = store.restore(folder)
    except OSError as e:
        raise ApiError(409, "restore_failed", "행사를 되돌리지 못했습니다. 폴더가 다른 프로그램에서 열려 있는지 확인하세요") from e
    found = next((ev.id for ev, n in store.list() if n == name), None)
    return RestoreResult(folder=name, event_id=found)


@router.delete("/{event_id}", response_model=TrashResult)
def trash_event(request: Request, event_id: str) -> TrashResult:
    """행사 지우기 — 폴더를 지우지 않고 행사 루트의 '지운 행사' 폴더로 옮긴다(되돌릴 수 있음).
    문서를 만드는 중이면 막는다(작업이 옮긴 폴더에 쓰지 못한다)."""
    store, _ = _store(request)
    store.get(event_id)   # 없으면 404
    from app.jobs.api import get_manager
    if get_manager(request).list_event(event_id):   # 끝나지 않은 작업만
        raise ApiError(409, "busy", "이 행사에서 만드는 중인 작업이 있습니다. 끝난 뒤 지우세요")
    with store.schedule_lock(event_id):
        try:
            name = store.trash(event_id)
        except OSError as e:
            raise ApiError(409, "trash_failed",
                           "행사를 지우지 못했습니다. 폴더나 그 안의 파일이 다른 프로그램에서 열려 있는지 확인하세요") from e
    return TrashResult(folder=name)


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


@router.post("/{event_id}/schedule/bulk", response_model=ScheduleView)
def bulk_patch_schedule(request: Request, event_id: str, body: ScheduleBulkPatch) -> ScheduleView:
    """여러 업무의 상태를 한 번에 바꾼다(만들기 전에 지난 업무를 모두 완료·건너뜀으로). 하나라도 없는 업무면 바꾸지 않는다."""
    store, s = _store(request)
    with store.schedule_lock(event_id):
        event, folder = store.get(event_id)
        sf = _read_schedule(store, event_id, folder)
        for key in dict.fromkeys(body.keys):
            try:
                sf = apply_patch(sf, key, SchedulePatch(status=body.status), today=today(request))
            except KeyError as e:
                raise ApiError(404, "not_found", "일정에 없는 업무가 있습니다. 화면을 새로 고친 뒤 다시 하세요") from e
        store.write_schedule(event_id, sf)
    return _plan(store, s, event, today(request), sf)


@router.get("/{event_id}/artifacts", response_model=list[ArtifactView])
def get_artifacts(request: Request, event_id: str) -> list[ArtifactView]:
    store, _ = _store(request)
    event, folder = store.get(event_id)
    return list_artifacts(event, store.root / folder)
