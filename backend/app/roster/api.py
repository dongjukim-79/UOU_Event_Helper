"""명단 API(docs/stage3-design.md 7-2 명단 부분). main.py 등록과 시작 정리는 통합 단계가 한다:

    from app.roster import api as roster_api
    app.include_router(roster_api.router)          # SPA 라우트보다 앞
    # lifespan 시작 때: roster_api.startup_cleanup(app)   — 24시간 지난 원본 사본 지우기

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/roster | RosterView |
| PUT | /api/events/{id}/roster | RosterSave → RosterView. revision이 다르면 409 roster_conflict. 고친 필드는 서버가 edited에 더하고, 빠진 사람은 묘비 |
| POST | /api/events/{id}/roster/imports | multipart(file, 10MB) → RosterImportPreview. 원본은 행사 폴더 밖 앱 캐시 roster_staging/ |
| POST | /api/events/{id}/roster/imports/{import_id}/preview | ColumnMapping → RosterImportPreview. columns를 비우면 그 시트·머리 행으로 다시 추정(header_row 1이면 머리 행도 다시 찾음) |
| POST | /api/events/{id}/roster/imports/{import_id}/commit | RosterImportCommit → RosterView. 원본 사본을 지우고 대응을 기억 |
| DELETE | /api/events/{id}/roster/imports/{import_id} | 가져오기 취소(원본 사본 삭제) → 204 |
| POST | /api/events/{id}/roster/to-scenario | 내빈·발표자를 시나리오 입력과 names.json으로(guest_no 유지·role 보존) → 시나리오 DocView |
| POST | /api/events/{id}/roster/checkin | CheckinRequest → RosterView. 실제 참석 인원을 사후 보도자료 actual_attendance 기본값으로 |

명단 값이 오가는 API는 로컬 화면 전용이다. 응답·값을 로그에 남기지 않는다. 오류 문구에도 값을 넣지 않는다.
테스트·통합은 app.state.roster_staging_dir로 앱 캐시 위치를 바꿀 수 있다(없으면 UOU_EVENT_HELPER_CACHE_DIR 또는
platformdirs 사용자 캐시).
"""
from __future__ import annotations

from pathlib import Path

import anyio
from fastapi import APIRouter, Request, Response
from pydantic import ValidationError

from app.api.deps import ApiError, config_dir
from app.api.events import _store
from app.bundles.api import _read_upload
from app.contracts import (CheckinRequest, ColumnMapping, DocView, RosterFile, RosterImportCommit,
                           RosterImportPreview, RosterSave, RosterView)
from app.docs import store as ds
from app.events.schema import Event
from app.events.store import now_kst
from app.modules import registry
from app.roster import checks as rchecks
from app.roster import importer
from app.roster import reader
from app.roster import store as rs
from app.roster.scenario import link as link_scenario

router = APIRouter(prefix="/api/events", tags=["roster"])

UPLOAD_MAX = reader.MAX_BYTES


def startup_cleanup(app=None) -> int:
    """앱 시작 때 24시간 지난 원본 사본을 지운다(2-2). 지운 원본 수."""
    root = getattr(getattr(app, "state", None), "roster_staging_dir", None) if app is not None else None
    try:
        return importer.cleanup_staging(root)
    except OSError:
        return 0


def _staging(request: Request) -> Path | None:
    return getattr(request.app.state, "roster_staging_dir", None)


def _open(request: Request, event_id: str) -> tuple:
    registry.require_enabled("@roster", "참석자 명단 기능이 아직 열리지 않았습니다.")
    startup_cleanup(request.app)            # 앱을 며칠 켜 두어도 24시간 지난 사본이 남지 않게
    store, _ = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def _read(folder: Path) -> RosterFile:
    try:
        return rs.read(folder)
    except rs.RosterInvalid as e:
        raise ApiError(422, "invalid", str(e)) from e


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except rs.RosterConflict as e:
        raise ApiError(409, "roster_conflict", e.message) from e
    except reader.ImportFormatError as e:
        raise ApiError(422, "import_format", str(e)) from e
    except importer.ImportNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", "입력값이 올바르지 않습니다") from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def roster_findings(request: Request | None, event: Event | None, roster: RosterFile) -> list:
    positions = rchecks.load_positions(config_dir(request)) if request is not None else set()
    return rchecks.check_roster(roster, event, positions)


def build_view(request: Request | None, event: Event, folder: Path, roster: RosterFile | None = None) -> RosterView:
    roster = roster if roster is not None else _read(folder)
    return RosterView(revision=roster.revision, attendees=roster.attendees, sources=roster.sources,
                      findings=roster_findings(request, event, roster), counts=rs.counts(roster),
                      shared_folder_warning=rs.looks_shared(folder))


def _mark_in_progress(store, event_id: str) -> None:
    try:
        ds.mark_tasks_in_progress(store, event_id, "roster")
    except Exception:   # 일정 파일 문제로 명단 저장이 실패하지 않게
        pass


# ---- 명단 ------------------------------------------------------------------------------

@router.get("/{event_id}/roster", response_model=RosterView)
def get_roster(request: Request, event_id: str) -> RosterView:
    _, event, folder = _open(request, event_id)
    return build_view(request, event, folder)


@router.put("/{event_id}/roster", response_model=RosterView)
def put_roster(request: Request, event_id: str, body: RosterSave) -> RosterView:
    store, event, folder = _open(request, event_id)
    roster = _guard(rs.save_screen, event.id, folder, body.base_revision, body.attendees)
    if roster.attendees:
        _mark_in_progress(store, event_id)
    return build_view(request, event, folder, roster)


# ---- 가져오기 ------------------------------------------------------------------------

def _preview(request: Request, event: Event, folder: Path, import_id: str,
             mapping: ColumnMapping | None) -> RosterImportPreview:
    raw, ext = importer.load_staged(_staging(request), event.id, import_id)
    parsed = importer.parse(raw, ext, mapping, config_dir(request))
    roster = _read(folder)
    salt = rs.ensure_salt(folder)
    return importer.preview(roster, parsed, salt, import_id,
                            findings_fn=lambda r: roster_findings(request, event, r))


@router.post("/{event_id}/roster/imports", response_model=RosterImportPreview)
async def upload(request: Request, event_id: str) -> RosterImportPreview:
    _, event, folder = await anyio.to_thread.run_sync(_open, request, event_id)
    data, name = await _read_upload(request, UPLOAD_MAX, "명단 파일")
    ext = Path(name or "").suffix.lower()   # 파일 이름은 쓰지도 남기지도 않는다(확장자만)

    def work():
        import_id = _guard(importer.stage, _staging(request), event.id, data, ext)
        try:
            return _guard(_preview, request, event, folder, import_id, None)
        except ApiError:
            importer.discard(_staging(request), import_id)   # 읽지 못한 파일은 남기지 않는다
            raise

    return await anyio.to_thread.run_sync(work)


@router.post("/{event_id}/roster/imports/{import_id}/preview", response_model=RosterImportPreview)
def preview(request: Request, event_id: str, import_id: str, body: ColumnMapping) -> RosterImportPreview:
    _, event, folder = _open(request, event_id)
    return _guard(_preview, request, event, folder, import_id, body)


@router.post("/{event_id}/roster/imports/{import_id}/commit", response_model=RosterView)
def commit(request: Request, event_id: str, import_id: str, body: RosterImportCommit) -> RosterView:
    store, event, folder = _open(request, event_id)
    raw, ext = _guard(importer.load_staged, _staging(request), event.id, import_id)
    parsed = _guard(importer.parse, raw, ext, body.mapping, config_dir(request))
    if not body.mapping.columns:
        raise ApiError(422, "invalid", "열 대응이 비었습니다. 열 대응 확인 화면에서 확정해 주세요")
    if "name" not in parsed.mapping.columns.values():
        raise ApiError(422, "invalid", "성명 열을 골라야 명단을 만들 수 있습니다")
    extra = importer.load_extra(_staging(request), event.id, import_id) if parsed.workbook.kind == "webapp" else None
    roster = _guard(rs.update, event.id, folder, body.base_revision,
                    lambda cur, salt: importer.commit(cur, parsed, salt, body))
    if parsed.workbook.kind == "webapp":
        # 5단계 모집 페이지: 짧은 글·대기 목록 쓰기, 가져오기 커서, 구글 쪽 원본 삭제(docs/stage5-design.md 2-7·2-9)
        from app.attendee import recruit
        recruit.after_commit_from_request(request, store, event, folder, parsed.workbook, extra, roster)
    importer.discard(_staging(request), import_id)
    try:
        from app.roster.columns import remember
        remember(config_dir(request), parsed.mapping, parsed.columns)
    except OSError:
        pass   # 대응 기억 실패는 가져오기를 막지 않는다
    _mark_in_progress(store, event_id)
    return build_view(request, event, folder, roster)


@router.delete("/{event_id}/roster/imports/{import_id}", status_code=204)
def cancel_import(request: Request, event_id: str, import_id: str) -> Response:
    _, event, _ = _open(request, event_id)
    _guard(importer.load_staged, _staging(request), event.id, import_id)   # 다른 행사 것이면 404
    importer.discard(_staging(request), import_id)
    return Response(status_code=204)


# ---- 시나리오 내빈 보내기(2-7) --------------------------------------------------------

@router.post("/{event_id}/roster/to-scenario", response_model=DocView)
def to_scenario(request: Request, event_id: str) -> DocView:
    from app.contracts import ScenarioInputs
    from app.docs.api import build_view as doc_view

    _, event, folder = _open(request, event_id)
    roster = _read(folder)

    def apply(cur: RosterFile, salt: bytes) -> RosterFile:
        raw_inputs = ds.read_inputs(folder, "scenario", strict=True)
        inputs = raw_inputs if isinstance(raw_inputs, ScenarioInputs) else ScenarioInputs()
        names = ds.read_names(folder)
        res = link_scenario(cur, inputs, names)
        ds.save_inputs(event, folder, "scenario", res.inputs.model_dump(mode="json"))
        ds.save_names(event, folder, res.names)
        return res.roster

    _guard(rs.update, event.id, folder, roster.revision, apply)
    return doc_view(request, event, folder, "scenario")


# ---- 당일 출석 반영(2-10) -------------------------------------------------------------

def apply_checkin(cur: RosterFile, req: CheckinRequest, created: dict[str, str] | None = None,
                  page_id: str | None = None) -> RosterFile:
    """출석 반영. 5단계: onsite_source='esign'이면 현장 추가자 출처를 '전자서명'(file_kind 'webapp')으로 만들고,
    onsite_rids의 서명 접수 번호 → 새 명단 id를 created에 적는다(전자서명 기록 갱신용, docs/stage5-design.md 3-2)."""
    ids = {a.id for a in cur.attendees}
    unknown = [i for i in req.checked_in if i not in ids]
    if unknown:
        raise ValueError(f"명단에 없는 사람 {len(unknown)}명의 출석이 들어왔습니다. 다시 불러온 뒤 반영하세요")
    for a in cur.attendees:
        if a.id in req.checked_in:
            a.checked_in = req.checked_in[a.id]
    if req.onsite:
        now = now_kst()
        if req.onsite_source == "esign":
            from app.attendee import esign
            src = esign.onsite_source(cur, now, page_id)
        else:
            src = rs.manual_source(cur, rs.ONSITE_LABEL, at=now)
        rids = req.onsite_rids or [None] * len(req.onsite)
        for raw, rid in zip(req.onsite, rids):
            a = rs.normalize_attendee(raw)
            if not a.name:
                raise ValueError("현장 추가자의 성명이 비었습니다")
            new_id = rs.new_attendee_id()
            if rid and created is not None:
                created[rid] = new_id
            cur.attendees.append(a.model_copy(update={
                "id": new_id, "checked_in": True if raw.checked_in is None else raw.checked_in,
                "sources": [src.id], "source_keys": {}, "source_values": {}, "edited": [], "guest_no": None,
                "seat_changed_at": None}))
            src.added += 1
    return cur


def actual_attendance(roster: RosterFile) -> int:
    return sum(1 for a in roster.attendees if a.checked_in is True)


@router.post("/{event_id}/roster/checkin", response_model=RosterView)
def checkin(request: Request, event_id: str, body: CheckinRequest) -> RosterView:
    _, event, folder = _open(request, event_id)
    created: dict[str, str] = {}
    page_id = None
    if body.onsite_source == "esign":
        from app.attendee import esign
        registry.require_enabled("esign", "전자서명부 기능이 아직 열리지 않았습니다.")
        _guard(esign.check_onsite_rids, folder, body, _read(folder))
        page_id = esign.read_inputs(folder).page_id or None
    roster = _guard(rs.update, event.id, folder, body.base_revision,
                    lambda cur, salt: apply_checkin(cur, body, created, page_id))
    _reflect_esign(event, folder, body, created, roster)
    _fill_press_attendance(event, folder, actual_attendance(roster))
    return build_view(request, event, folder, roster)


def _reflect_esign(event: Event, folder: Path, body: CheckinRequest, created: dict[str, str],
                   roster: RosterFile) -> None:
    """전자서명 기록 갱신(현장 추가자 attendee_id, 반영 표시). 서명 기록이 없으면 아무것도 하지 않는다.
    명단은 이미 저장되었으므로 여기 실패가 출석 반영을 되돌리지 않는다."""
    if not created and not any(body.checked_in.values()):
        return
    from app.attendee import config as page_config
    from app.attendee import esign
    from app.docs.store import artifact_lock
    try:
        with artifact_lock(event.id, esign.MODULE):
            inputs = esign.read_inputs(folder)
            esign.reflect_checkin(folder, body, created, roster, window=page_config.window(esign.MODULE, event, inputs))
    except (OSError, ValueError):
        pass


def _fill_press_attendance(event: Event, folder: Path, n: int) -> None:
    """사후형 보도자료 입력의 actual_attendance가 비어 있으면 실제 참석 인원으로 채운다(기본값, 덮지 않음)."""
    if n <= 0:
        return
    try:
        cur = ds.read_inputs(folder, "press", strict=True)
    except (ValueError, ds.DocNotFound):
        return
    if cur is None or getattr(cur, "actual_attendance", None) is not None:
        return
    data = cur.model_dump(mode="json")
    data["actual_attendance"] = n
    try:
        ds.save_inputs(event, folder, "press", data)
    except (ValueError, ds.DocNotFound):
        pass
