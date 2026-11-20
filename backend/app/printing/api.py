"""인쇄 API(docs/stage3-design.md 7-2). main.py 등록은 통합 갈래가 한다 — SPA 경로보다 먼저 include_router.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET / PUT | /api/events/{id}/print/{module}/inputs | NameplateInputs·SigninInputs(자리배치는 입력 없음 → 404) |
| POST | /api/events/{id}/print/{module} | PrintRequest → 202 JobView(kind print, 상태 exporting). 같은 모듈 작업 중이면 409 job |
| GET | /api/events/{id}/print/{module} | PrintView{files, findings, changes, squeezed_ids, last_export, roster_revision, running_job} |
| GET | /api/events/{id}/print/{module}/files/{name}?inline=1 | private/outputs/<모듈>/ 안 파일만(경로 탈출 차단) |
| POST | /api/events/{id}/print/signin_paper/evidence | 증빙 표시 + 서명 스캔본 1개(multipart, 20MB) → private/retained/signin/ |

module은 nameplate·signin_paper·seating. 명단 값이 오가므로 로컬 화면 전용이고 응답을 로그에 남기지 않는다.
등록부에서 열리지 않은 모듈(IMPLEMENTED_STAGE·UOU_EVENT_HELPER_MODULES)은 404.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.contracts import (
    JobView, NameplateInputs, PrintRequest, PrintView, SigninEvidence, SigninInputs,
)
from app.docs.store import artifact_lock, mark_tasks_in_progress
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.modules import registry
from app.printing import checks, rosterdata
from app.printing import store as pst
from app.printing.fonts import FontNotFound
from app.printing.html_pdf import PrintError
from app.printing.service import run_print
from app.privacy import retention
from app.privacy import state as privacy_state

router = APIRouter(prefix="/api/events", tags=["print"])
log = logging.getLogger(__name__)

SCAN_LIMIT = 20 * 1024 * 1024
_SCAN_EXT = retention.ALLOWED_EXT
_MULTIPART_OVERHEAD = 64 * 1024


def _validation_message(e: ValidationError) -> str:
    parts = [f"{'.'.join(str(x) for x in err.get('loc', ())) or '입력'}: {err.get('msg', '')}" for err in e.errors()[:5]]
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _open(request: Request, event_id: str, module_id: str):
    try:
        pst.check_module(module_id)
    except pst.PrintNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    registry.require_enabled(module_id)
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except pst.PrintNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except rosterdata.RosterReadError as e:
        raise ApiError(422, "invalid", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", _validation_message(e)) from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def build_view(request: Request | None, event, folder: Path, module_id: str) -> PrintView:
    from app import changes as ch
    from app.printing import nameplate as np_mod

    roster = rosterdata.load_roster(folder)
    meta = pst.read_meta(folder, module_id)
    findings = []
    squeezed: list[str] = []
    if module_id == "nameplate":
        inputs = pst.read_inputs(folder, module_id)
        findings = checks.nameplate_findings(folder, roster, inputs, meta)
    elif module_id == "signin_paper":
        inputs = pst.read_inputs(folder, module_id)
        findings = checks.signin_findings(event, roster, inputs, meta)
    else:
        from app.seating import checks as seat_checks
        from app.seating import store as sstore
        findings = seat_checks.check(sstore.read_plan(folder), roster.attendees)
    changes = ch.changes(event, folder, module_id)
    if module_id == "nameplate" and meta is not None:
        targets = {a.id for a in np_mod.targets(roster.attendees, inputs)}
        squeezed = [i for i, k in meta.squeezed.items()
                    if i in targets and k < np_mod.SQUEEZE_WARN and "바뀜" not in changes.people.get(i, [])]
    job = None
    if request is not None:
        job = get_manager(request).running(event.id, module_id)
    last = max((e.at for e in meta.exports), default=None) if meta else None
    return PrintView(files=pst.list_files(folder, module_id), findings=findings,
                     last_export=last,
                     roster_revision=meta.roster_revision if meta else None, running_job=job,
                     changes=changes, squeezed_ids=squeezed)


# ---- 입력 ---------------------------------------------------------------------------------

@router.get("/{event_id}/print/{module_id}/inputs")
def get_inputs(request: Request, event_id: str, module_id: str) -> dict:
    _, _, _, folder = _open(request, event_id, module_id)
    return _guard(pst.read_inputs, folder, module_id).model_dump(mode="json")


@router.put("/{event_id}/print/{module_id}/inputs")
def put_inputs(request: Request, event_id: str, module_id: str, body: dict = Body(...),
               reset_font: bool = Query(False)) -> dict:
    """입력 저장. 앱이 쓰는 칸은 디스크 값을 지킨다: 명패 font_sha256(reset_font=1이면 비움),
    서명부 evidence(증빙 API로만 바뀜)."""
    _, _, event, folder = _open(request, event_id, module_id)
    model = _guard(pst.inputs_model, module_id)
    data = _guard(model.model_validate, body)
    with artifact_lock(event.id, module_id):
        cur = _guard(pst.read_inputs, folder, module_id)
        if isinstance(data, NameplateInputs):
            data.font_sha256 = None if reset_font else cur.font_sha256
        if isinstance(data, SigninInputs):
            data.evidence = cur.evidence
        pst.write_inputs(folder, module_id, data)
    return data.model_dump(mode="json")


# ---- 출력 ---------------------------------------------------------------------------------

@router.get("/{event_id}/print/{module_id}", response_model=PrintView)
def get_print(request: Request, event_id: str, module_id: str) -> PrintView:
    _, _, event, folder = _open(request, event_id, module_id)
    return _guard(build_view, request, event, folder, module_id)


@router.post("/{event_id}/print/{module_id}", response_model=JobView, status_code=202)
async def post_print(request: Request, event_id: str, module_id: str,
                     body: PrintRequest | None = Body(None)) -> JobView:
    store, _, event, folder = await asyncio.to_thread(_open, request, event_id, module_id)
    body = body or PrintRequest()
    settings = load_settings(request)
    if body.only_ids is not None and module_id != "nameplate":
        raise ApiError(422, "invalid", "한 장 다시 뽑기는 명패만 됩니다.")
    browser = getattr(request.app.state, "print_browser", None)     # 시험이 넣는다
    kordoc = getattr(request.app.state, "print_kordoc", None)

    async def run(job):
        try:
            out = await asyncio.to_thread(run_print, event, folder, module_id, body, settings,
                                          browser=browser, kordoc=kordoc)
        except (FontNotFound, ValueError) as e:   # 사용자 치수 오류 등 — 클래스 이름 없이 한국어 문구만 보이게
            raise PrintError(str(e)) from e
        try:
            mark_tasks_in_progress(store, event.id, module_id)
        except Exception:   # 일정 쪽 실패로 출력을 실패로 만들지 않는다
            log.warning("일정 업무 '진행 중' 올리기 실패(%s/%s)", event.id, module_id, exc_info=True)
        return out

    try:
        return get_manager(request).submit(event_id, module_id, run, provider=None, kind="print",
                                           initial_state="exporting", step="출력 중", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/{event_id}/print/{module_id}/files/{name}")
def get_file(request: Request, event_id: str, module_id: str, name: str,
             inline: bool = Query(False)) -> FileResponse:
    _, _, _, folder = _open(request, event_id, module_id)
    path = _guard(pst.resolve_file, folder, module_id, name)
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    if inline and path.suffix.lower() == ".pdf":
        return FileResponse(path, filename=path.name, media_type="application/pdf",
                            content_disposition_type="inline", headers=headers)
    return FileResponse(path, filename=path.name, headers=headers)


# ---- 증빙 ---------------------------------------------------------------------------------

# 보존 만료일 계산·스캔본 저장은 삭제(F) 갈래의 app.privacy.state.retain_until·retention.store_signin_scan을 쓴다
# (만료일 = 완결일 다음 학년도 3월 1일 + 5년, 그날 만료).
retain_until = privacy_state.retain_until


async def _read_form(request: Request):
    length = request.headers.get("content-length")
    cap = SCAN_LIMIT + _MULTIPART_OVERHEAD
    if length and length.isdigit() and int(length) > cap:
        raise ApiError(413, "too_large", "스캔본이 20MB를 넘습니다.")
    ctype = request.headers.get("content-type", "")
    if not ctype.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        raise ApiError(422, "invalid", "multipart/form-data로 보내야 합니다.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > cap:
            raise ApiError(413, "too_large", "스캔본이 20MB를 넘습니다.")
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": bytes(body), "more_body": False}

    sub = Request(request.scope, receive)
    try:
        form = await sub.form(max_files=1, max_fields=6)
    except Exception as e:
        raise ApiError(422, "invalid", "올린 내용을 읽지 못했습니다.") from e
    try:
        fields = {k: v for k, v in form.items() if isinstance(v, str)}
        up = form.get("file")
        data, ext = None, ""
        if isinstance(up, UploadFile):
            data = await up.read()
            ext = Path(up.filename or "").suffix.lower()
    finally:
        await form.close()
    if data is not None and len(data) > SCAN_LIMIT:
        raise ApiError(413, "too_large", "스캔본이 20MB를 넘습니다.")
    return fields, data, ext


@router.post("/{event_id}/print/signin_paper/evidence", response_model=PrintView)
async def post_evidence(request: Request, event_id: str) -> PrintView:
    """증빙 표시(2-9, 3-2). 필드: funding(재원, 필수), completed_on(YYYY-MM-DD, 선택), file(서명 받은 스캔본, 선택).
    스캔본은 삭제 갈래의 retention.store_signin_scan으로 private/retained/signin/에 둔다(원래 파일 이름은 버림)."""
    _, _, event, folder = await asyncio.to_thread(_open, request, event_id, "signin_paper")
    fields, data, ext = await _read_form(request)
    funding = (fields.get("funding") or "").strip()
    if not funding:
        raise ApiError(422, "invalid", "재원(사업명)을 적으세요.")
    raw_day = (fields.get("completed_on") or "").strip()
    try:
        completed = date.fromisoformat(raw_day) if raw_day else None
    except ValueError as e:
        raise ApiError(422, "invalid", "결의 완결일은 YYYY-MM-DD로 적으세요.") from e
    if data is not None and ext not in _SCAN_EXT:
        raise ApiError(422, "invalid", "스캔본은 PDF 또는 그림 파일(png·jpg·tif·heic·webp)만 올릴 수 있습니다.")

    def save():
        with artifact_lock(event.id, "signin_paper"):
            inputs: SigninInputs = pst.read_inputs(folder, "signin_paper")
            ev = inputs.evidence or SigninEvidence(funding=funding, marked_at=pst.now())
            ev.funding = funding
            if raw_day or completed is None:
                ev.completed_on = completed
            ev.retain_until = retain_until(ev.completed_on)
            if data is not None:
                item = retention.store_signin_scan(folder, f"scan{ext}", data, completed_on=ev.completed_on)
                ev.scan_files = [*ev.scan_files, item.path]
            inputs.evidence = ev
            pst.write_inputs(folder, "signin_paper", inputs)

    await asyncio.to_thread(_guard, save)
    return await asyncio.to_thread(_guard, build_view, request, event, folder, "signin_paper")

