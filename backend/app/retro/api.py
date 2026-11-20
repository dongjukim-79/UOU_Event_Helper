"""회고 API(docs/stage7-design.md 6-2 — 회고 갈래 몫). main.py 등록은 통합 갈래가 한다(`app.include_router(router)`,
SPA 경로보다 앞). 모든 경로는 require_enabled("retro") — 열리지 않았으면 404 not_found.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/retro | RetroView(기록 + 지금 사실 카드(확정이면 확정 때 스냅샷) + 붙여 넣은 의견 + 제안 주의). no-store |
| PUT | /api/events/{id}/retro | RetroSave(base_revision CAS → 409 conflict). S6·S7 오류 → 422 invalid(쓰지 않음) |
| PUT | /api/events/{id}/retro/pasted | {texts:[…]} 붙여 넣은 의견(private/retro/pasted.json) — 같은 검사, AI로 보내지 않음 |
| POST | /api/events/{id}/retro/suggest | AI 제안 → 202 JobView(kind retro). 공급자 없음 409 provider, 가림 남음 422 provider |
| GET | /api/events/{id}/retro/suggest/{job_id} | {job: JobView, outcome: 마지막 제안 결과(이 작업 것일 때)} |
| POST | /api/events/{id}/retro/finalize | {base_revision?, clear_pasted=true} 확정(확정본만 결과보고·다음 행사가 읽음) |
| GET | /api/events/{id}/retro/previous | 지난 회고 후보(같은 PC 확정 회고 + retro_library/ + 공유 폴더) |
| GET | /api/events/{id}/retro/export | 확정 회고 .uouretro.json 내려받기(이름 검사 다시) |
| POST | /api/retro-library/import | multipart(file) .uouretro.json 가져오기 → Candidate |
| GET·PUT | /api/events/{id}/retro/carry | 이어받기 상태(CarryFile) — 같은 행사 422, 출처 없음 404 |
| POST | /api/events/{id}/retro/carry/{item_id}/task | {offset_days, title?} 이 행사 CustomTask 만들기 |
| GET | /api/events/{id}/retro/offset-suggestions | 오프셋 조정 제안(적용은 PATCH /schedule/{key}의 offset_override) |

붙여 넣은 의견·회고 글이 오가는 경로는 앱 로그에 값을 남기지 않는다(오류 문구에도 값 없음).
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.api.deps import SEOUL, ApiError, today
from app.api.events import _store
from app.contracts import CarryFile, Finding, JobView, RetroFactLine, RetroRecord, RetroSave
from app.docs.store import mark_tasks_in_progress
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict, JobNotFound
from app.llm.masking import MaskLeak
from app.modules import registry
from app.retro import MODULE
from app.retro import carry as cy
from app.retro import checks as ck
from app.retro import store as rs
from app.retro import suggest as sg
from app.retro import service as sv
from app.retro import transfer as tf

router = APIRouter(tags=["retro"])
BASE = "/api/events/{event_id}/retro"
NO_STORE = {"Cache-Control": "no-store"}


class RetroView(BaseModel):
    event_id: str
    record: RetroRecord
    facts: list[RetroFactLine] = Field(default_factory=list)     # 메모: 지금 계산 / 확정: 확정 때 스냅샷
    facts_live: bool = True
    pasted: list[str] = Field(default_factory=list)              # 로컬 화면 전용(no-store)
    findings: list[Finding] = Field(default_factory=list)        # 지금 항목의 주의(오류는 저장 때 막힘)
    suggestion_findings: list[list[Finding]] = Field(default_factory=list)
    suggest_outcome: dict | None = None
    running_job: JobView | None = None      # 진행 중인 AI 제안 작업(화면을 떠났다 와도 다시 붙는다)
    role_notice: str = ck.ROLE_NOTICE


class PastedSave(BaseModel):
    texts: list[str] = Field(default_factory=list)


class PastedView(BaseModel):
    pasted: list[str]
    findings: list[Finding] = Field(default_factory=list)


class FinalizeRequest(BaseModel):
    base_revision: int | None = None
    clear_pasted: bool = True        # 붙여 넣은 의견 지우기 — 기본 체크(3-2-9)


class TaskRequest(BaseModel):
    offset_days: int = Field(ge=-365, le=365)
    title: str | None = Field(default=None, max_length=120)


class SuggestStatus(BaseModel):
    job: JobView
    outcome: dict | None = None


def _now(request: Request) -> datetime:
    fn = getattr(request.app.state, "now", None)
    return fn() if fn is not None else datetime.now(SEOUL)


def _open(request: Request, event_id: str):
    registry.require_enabled(MODULE, "회고 기능이 아직 열리지 않았습니다")
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def _config_dir(request: Request) -> Path | None:
    return getattr(request.app.state, "config_dir", None)


def _err(e: rs.RetroError) -> ApiError:
    return ApiError(e.status, e.code, str(e))


def _names(settings, event, folder) -> list[str]:
    try:
        return sv.names(settings, event, folder)
    except rs.RetroError as e:
        raise _err(e) from e


def _sources(request, store, settings, event):
    return cy.all_sources(store, event, _config_dir(request), settings.retro_library_paths)


def _facts(request, store, settings, event, folder) -> list[RetroFactLine]:
    try:
        return sv.build_facts(store, settings, event, folder, today=today(request), config_dir=_config_dir(request))
    except rs.RetroError as e:
        raise _err(e) from e


def _view(request, store, settings, event, folder, *, findings: list[Finding] | None = None) -> RetroView:
    try:
        rec = rs.read_record(folder)
    except rs.RetroError as e:
        raise _err(e) from e
    live = rec.state != "확정"
    facts = _facts(request, store, settings, event, folder) if live else list(rec.facts)
    if findings is None:
        findings = [f for f in rs.record_findings(rec.items, rec.venue_notes, rec.vendor_notes,
                                                  _names(settings, event, folder)) if f.level != "오류"]
    return RetroView(event_id=event.id, record=rec, facts=facts, facts_live=live, pasted=rs.read_pasted(folder),
                     findings=findings, suggestion_findings=sg.suggestion_findings(rec),
                     suggest_outcome=sg.read_outcome(folder), running_job=_running(request, event.id))


def _running(request, event_id: str) -> JobView | None:
    try:
        return get_manager(request).running(event_id, MODULE)
    except Exception:      # noqa: BLE001 — 작업 관리자가 없는 시험 앱 등: 진행 중 작업 없음으로
        return None


def _json(model: BaseModel) -> JSONResponse:
    return JSONResponse(model.model_dump(mode="json"), headers=NO_STORE)


# ---- 읽기·저장 ------------------------------------------------------------------------

@router.get(BASE, response_model=RetroView)
def get_retro(request: Request, event_id: str) -> JSONResponse:
    store, settings, event, folder = _open(request, event_id)
    return _json(_view(request, store, settings, event, folder))


@router.put(BASE, response_model=RetroView)
def put_retro(request: Request, event_id: str, body: RetroSave) -> JSONResponse:
    store, settings, event, folder = _open(request, event_id)
    names = _names(settings, event, folder)
    first = not rs.exists(folder)
    try:
        _, findings = rs.save(event, folder, body, names, now=_now(request))
    except rs.RetroError as e:
        raise _err(e) from e
    if first:
        mark_tasks_in_progress(store, event.id, MODULE, keys_only={"retro"})
    return _json(_view(request, store, settings, event, folder, findings=[f for f in findings if f.level != "오류"]))


@router.put(BASE + "/pasted", response_model=PastedView)
def put_pasted(request: Request, event_id: str, body: PastedSave) -> JSONResponse:
    _, settings, event, folder = _open(request, event_id)
    try:
        texts, findings = rs.save_pasted(event, folder, body.texts, _names(settings, event, folder))
    except rs.RetroError as e:
        raise _err(e) from e
    return _json(PastedView(pasted=texts, findings=[f for f in findings if f.level != "오류"]))


@router.post(BASE + "/finalize", response_model=RetroView)
def post_finalize(request: Request, event_id: str, body: FinalizeRequest | None = Body(None)) -> JSONResponse:
    store, settings, event, folder = _open(request, event_id)
    body = body or FinalizeRequest()
    try:
        sv.finalize_now(store, settings, event, folder, today=today(request), now=_now(request),
                        config_dir=_config_dir(request), base_revision=body.base_revision,
                        clear_pasted=body.clear_pasted)
    except rs.RetroError as e:
        raise _err(e) from e
    return _json(_view(request, store, settings, event, folder))


# ---- AI 제안 --------------------------------------------------------------------------

@router.post(BASE + "/suggest", response_model=JobView, status_code=202)
async def post_suggest(request: Request, event_id: str) -> JobView:
    store, settings, event, folder = _open(request, event_id)
    facts = await asyncio.to_thread(_facts, request, store, settings, event, folder)
    names = _names(settings, event, folder)
    try:
        prep = await asyncio.to_thread(sg.prepare, settings, event, folder, facts, names)
    except sg.SuggestError as e:
        raise ApiError(e.status, e.code, str(e)) from e
    except rs.RetroError as e:
        raise _err(e) from e
    manager = get_manager(request)
    queue = manager.queue
    now = _now(request)
    holder: dict[str, str] = {}

    async def body(job):
        try:
            return await sg.run(prep, job, queue, now=now, job_id=holder.get("id", ""))
        except MaskLeak as e:
            raise RuntimeError("가린 뒤에도 이름·연락처가 남아 제안을 보내지 않았습니다") from e

    try:
        view = manager.submit(event_id, MODULE, body, provider=prep.provider, kind="retro",
                              initial_state="drafting", step="회고 제안 대기")
    except JobConflict as e:
        raise conflict_error(e) from e
    holder["id"] = view.id
    return view


@router.get(BASE + "/suggest/{job_id}", response_model=SuggestStatus)
async def get_suggest(request: Request, event_id: str, job_id: str) -> SuggestStatus:
    _, _, _, folder = _open(request, event_id)
    try:
        job = await get_manager(request).get_live(job_id)
    except JobNotFound as e:
        raise ApiError(404, "not_found", "작업을 찾을 수 없습니다 — 이미 끝났거나 앱을 다시 시작했습니다.") from e
    if job.event_id != event_id or job.module_id != MODULE:
        raise ApiError(404, "not_found", "이 행사의 회고 제안 작업이 아닙니다.")
    out = sg.read_outcome(folder)
    return SuggestStatus(job=job, outcome=out if out and out.get("job_id") == job_id else None)


# ---- 지난 회고·이어받기 ----------------------------------------------------------------

@router.get(BASE + "/previous", response_model=list[cy.Candidate])
def get_previous(request: Request, event_id: str) -> list[cy.Candidate]:
    store, settings, event, _ = _open(request, event_id)
    return cy.candidates(_sources(request, store, settings, event), event)


@router.get(BASE + "/export")
def get_export(request: Request, event_id: str) -> Response:
    _, settings, event, folder = _open(request, event_id)
    try:
        exp = tf.build_export(event, rs.read_record(folder), _names(settings, event, folder))
    except rs.RetroError as e:
        raise _err(e) from e
    return Response(tf.dump(exp), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{tf.export_filename(exp)}"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/api/retro-library/import", response_model=cy.Candidate)
async def post_library_import(request: Request, file: UploadFile = File(...)) -> cy.Candidate:
    registry.require_enabled(MODULE, "회고 기능이 아직 열리지 않았습니다")
    cfg = _config_dir(request)
    if cfg is None:
        raise ApiError(500, "settings", "설정 폴더를 알 수 없습니다.")
    raw = await file.read(tf.MAX_BYTES + 1)
    try:
        src = await asyncio.to_thread(tf.import_file, raw, cfg)
    except rs.RetroError as e:
        raise _err(e) from e
    except OSError as e:
        raise ApiError(500, "write_failed", "가져온 회고를 설정 폴더에 저장하지 못했습니다.") from e
    return cy.Candidate(id=src.id, source=src.source, title=src.title, kind=src.kind, venue=src.venue,
                        date=src.date.isoformat(), next_count=sum(1 for i in src.items if i.section == "next"))


@router.get(BASE + "/carry", response_model=cy.CarryView)
def get_carry(request: Request, event_id: str) -> cy.CarryView:
    store, settings, event, folder = _open(request, event_id)
    sources = _sources(request, store, settings, event)
    cf = cy.read_carry(folder)
    src = next((s for s in sources if s.id == cf.from_event_id), None) if cf.from_event_id else None
    return cy.carry_view(event, folder, src, sources)


@router.put(BASE + "/carry", response_model=cy.CarryView)
def put_carry(request: Request, event_id: str, body: CarryFile) -> cy.CarryView:
    store, settings, event, folder = _open(request, event_id)
    src = None
    if body.from_event_id and body.from_event_id != event.id:
        src = cy.find_source(store, event, body.from_event_id, _config_dir(request), settings.retro_library_paths)
    try:
        cy.save_carry(event, folder, body, src)
    except rs.RetroError as e:
        raise _err(e) from e
    return cy.carry_view(event, folder, src, _sources(request, store, settings, event))


@router.post(BASE + "/carry/{item_id}/task", response_model=cy.CarryView)
def post_carry_task(request: Request, event_id: str, item_id: str, body: TaskRequest) -> cy.CarryView:
    store, settings, event, folder = _open(request, event_id)
    src = sv.carry_source(store, settings, event, folder, _config_dir(request))
    try:
        cy.make_task(store, event, folder, src, item_id, body.offset_days, body.title)
    except rs.RetroError as e:
        raise _err(e) from e
    return cy.carry_view(event, folder, src, _sources(request, store, settings, event))


@router.get(BASE + "/offset-suggestions", response_model=cy.OffsetView)
def get_offset_suggestions(request: Request, event_id: str) -> cy.OffsetView:
    store, settings, event, folder = _open(request, event_id)
    sources = _sources(request, store, settings, event)
    cf = cy.read_carry(folder)
    src = next((s for s in sources if s.id == cf.from_event_id), None) if cf.from_event_id else None
    try:
        sf = store.read_schedule(event.id)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return cy.offset_suggestions(event, sf, src, [s for s in sources if s is not src])
