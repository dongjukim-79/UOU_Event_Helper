"""만족도조사 API(docs/stage5-design.md 7-2 — 만족도 갈래 몫). main.py 등록은 통합 갈래가 한다.

공통 경로(`/api/events/{id}/pages/{module}` 보기·입력·올리기·상태·pull·purge-remote)는 공통 라우터(app/attendee/api.py)가
맡는다. 여기 경로는 모두 `/pages/survey/…`로 모듈 이름을 글자로 박았으므로, 통합 때 이 라우터를 공통 라우터
(`/pages/{module}/…`)와 SPA 경로보다 **먼저** include_router한다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/pages/survey/template | 문항 틀 제안 ?template=event7·unit_area·custom&session=0·1&presenter=0·1&bank=key,… → SurveyQuestion 목록 |
| GET | /api/events/{id}/pages/survey/bank | 문항 은행 {key: {kind, label}} |
| POST | /api/events/{id}/pages/survey/questions/check | SurveyInputs → 문항 검사 Finding 목록(저장 안 함) |
| GET | /api/events/{id}/pages/survey/summary | SurveySummary(저장한 집계. 없으면 지금 원본으로 계산한 값, 저장 안 함) |
| POST | /api/events/{id}/pages/survey/summary | {score100_formula?} → 다시 집계해 outputs/survey/summary.json에 저장 |
| GET | /api/events/{id}/pages/survey/free-text | 주관식 원문 목록 + 요약 초안 + 확정본(로컬 화면 전용, no-store) |
| PUT | /api/events/{id}/pages/survey/free-text | {text} → 사람이 확정한 요약. 이름·연락처 형태면 422 invalid(저장 안 함) |
| POST | /api/events/{id}/pages/survey/summarize | 주관식 요약 → 202 JobView(kind attendee_page). 외부 공급자면 시작 전 409 provider |
| POST | /api/events/{id}/pages/survey/import | multipart(file) → SurveyImportPreview(열 대응 추정). 원본은 행사 폴더 밖 staging |
| POST | /api/events/{id}/pages/survey/import/{import_id}/preview | SurveyImportMapping → SurveyImportPreview |
| POST | /api/events/{id}/pages/survey/import/{import_id}/commit | SurveyImportMapping → SurveySummary(원본에 더하고 다시 집계·저장, staging 삭제) |
| DELETE | /api/events/{id}/pages/survey/import/{import_id} | 가져오기 취소 → 204 |
| POST | /api/events/{id}/pages/survey/export | {formats:[xlsx,md,svg,png,raw]} → SurveyExportResult |
| GET | /api/events/{id}/pages/survey/files/{name} | 내보낸 표·그래프(outputs/survey/exports/ 안만) |

모듈이 열리지 않았으면(UOU_EVENT_HELPER_MODULES) 404 not_found. 응답 원문이 오가는 경로는 앱 로그에 값을 남기지 않는다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, File, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import SEOUL, ApiError, load_settings
from app.api.events import _store
from app.attendee import survey as sv
from app.attendee import survey_summarize as ss
from app.contracts import Finding, JobView, SurveyInputs, SurveyQuestion, SurveySummary
from app.docs.store import artifact_lock
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.llm.masking import MaskLeak
from app.modules import registry
from app.roster import importer
from app.roster import reader as roster_reader

router = APIRouter(prefix="/api/events", tags=["survey"])
BASE = "/{event_id}/pages/survey"
NO_STORE = {"Cache-Control": "no-store"}


class SummaryRequest(BaseModel):
    score100_formula: Literal["mean_over_5", "linear_1_5"] | None = None


class FreeTextRequest(BaseModel):
    text: str = Field(max_length=sv.SUMMARY_MAX)


class ExportRequest(BaseModel):
    formats: list[Literal["xlsx", "md", "svg", "png", "raw"]] = Field(default_factory=lambda: ["xlsx", "md", "svg"])


def _now(request: Request) -> datetime:
    fn = getattr(request.app.state, "now", None)
    return fn() if fn is not None else datetime.now(SEOUL)


def _open(request: Request, event_id: str):
    registry.require_enabled(sv.MODULE, "만족도조사 기능이 아직 열리지 않았습니다")
    store, settings = _store(request)
    event, name = store.get(event_id)
    return event, store.root / name


def _staging(request: Request) -> Path | None:
    return getattr(request.app.state, "roster_staging_dir", None)


def _err(e: sv.SurveyError, status: int = 422) -> ApiError:
    msg = str(e)
    if e.findings:
        msg += " " + " ".join(f.message for f in e.findings)
    return ApiError(status, "invalid", msg)


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except sv.SurveyError as e:
        raise _err(e) from e


# ---- 문항 --------------------------------------------------------------------------

@router.get(BASE + "/template", response_model=list[SurveyQuestion])
def get_template(request: Request, event_id: str,
                 template: Literal["event7", "unit_area", "custom"] = "event7",
                 session: bool = False, presenter: bool = False, bank: str = "") -> list[SurveyQuestion]:
    event, _ = _open(request, event_id)
    keys = [k for k in bank.split(",") if k.strip()]
    return _guard(sv.build_questions, event, template, session=session, presenter=presenter, bank=keys)


@router.get(BASE + "/bank")
def get_bank(request: Request, event_id: str) -> dict:
    _open(request, event_id)
    return {k: {"kind": kind, "label": label} for k, (kind, label) in sv.BANK.items()}


@router.post(BASE + "/questions/check", response_model=list[Finding])
def check_questions(request: Request, event_id: str, body: SurveyInputs) -> list[Finding]:
    _open(request, event_id)
    return sv.input_findings(body)


# ---- 집계 --------------------------------------------------------------------------

@router.get(BASE + "/summary", response_model=SurveySummary)
def get_summary(request: Request, event_id: str) -> SurveySummary:
    event, folder = _open(request, event_id)
    saved = _guard(sv.current_summary, folder)     # 저장한 집계 + 지금 출석 수(응답률 분모)
    if saved is not None:
        return saved
    return _guard(sv.refresh_summary, folder, event, now=_now(request), write=False)


@router.post(BASE + "/summary", response_model=SurveySummary)
def post_summary(request: Request, event_id: str, body: SummaryRequest | None = Body(None)) -> SurveySummary:
    event, folder = _open(request, event_id)
    body = body or SummaryRequest()
    with artifact_lock(event.id, sv.MODULE):
        return _guard(sv.refresh_summary, folder, event, now=_now(request), formula=body.score100_formula)


# ---- 주관식 ------------------------------------------------------------------------

@router.get(BASE + "/free-text", response_model=sv.FreeTextView)
def get_free_text(request: Request, event_id: str) -> JSONResponse:
    _, folder = _open(request, event_id)
    view = _guard(sv.free_text_view, folder)
    return JSONResponse(view.model_dump(mode="json"), headers=NO_STORE)


@router.put(BASE + "/free-text", response_model=SurveySummary)
def put_free_text(request: Request, event_id: str, body: FreeTextRequest) -> SurveySummary:
    event, folder = _open(request, event_id)
    names = _guard(sv.summary_names, event, folder) + [load_settings(request).profile.name]
    with artifact_lock(event.id, sv.MODULE):
        return _guard(sv.confirm_free_text, folder, event, body.text, names, now=_now(request))


@router.post(BASE + "/summarize", response_model=JobView, status_code=202)
async def post_summarize(request: Request, event_id: str) -> JobView:
    event, folder = _open(request, event_id)
    settings = load_settings(request)
    try:
        prep = await asyncio.to_thread(ss.prepare, settings, event, folder)
    except ss.SummarizeError as e:
        raise ApiError(e.status, e.code, str(e)) from e
    except MaskLeak as e:
        raise ApiError(422, "provider", str(e)) from e
    except sv.SurveyError as e:
        raise _err(e) from e
    manager = get_manager(request)
    queue = manager.queue
    now = _now(request)

    async def body(job):
        return await ss.run(prep, job, queue, now=now)

    try:
        return manager.submit(event_id, sv.MODULE, body, provider=prep.provider, kind="attendee_page",
                              initial_state="drafting", step="주관식 요약 대기", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


# ---- 파일 가져오기(결정 34) ----------------------------------------------------------

def _preview(request: Request, event_id: str, import_id: str, req: sv.SurveyImportMapping | None):
    _, folder = _open(request, event_id)
    try:
        raw, ext = importer.load_staged(_staging(request), event_id, import_id)
    except importer.ImportNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    inputs = _guard(sv.read_inputs, folder)
    if not inputs.questions:
        raise ApiError(422, "invalid", "만족도 문항이 없습니다. 문항을 먼저 저장하세요.")
    have = {r.rid for r in _guard(sv.read_responses, folder).responses}
    return folder, raw, _guard(sv.file_preview, raw, ext, inputs, import_id, req, have)


@router.post(BASE + "/import", response_model=sv.SurveyImportPreview)
async def post_import(request: Request, event_id: str, file: UploadFile = File(...)) -> JSONResponse:
    _, folder = _open(request, event_id)
    raw = await file.read(roster_reader.MAX_BYTES + 1)
    name = (file.filename or "").lower()
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if name.endswith(roster_reader.WEBAPP_EXT):
        raise ApiError(422, "import_format", "만족도 파일은 .xlsx·.csv·.tsv·.txt만 올릴 수 있습니다.")
    try:
        import_id = importer.stage(_staging(request), event_id, raw, ext)
    except roster_reader.ImportFormatError as e:
        raise ApiError(422, "import_format", str(e)) from e
    try:
        _, _, (pv, _) = _preview(request, event_id, import_id, None)
    except ApiError:
        importer.discard(_staging(request), import_id)
        raise
    return JSONResponse(pv.model_dump(mode="json"), headers=NO_STORE)


@router.post(BASE + "/import/{import_id}/preview", response_model=sv.SurveyImportPreview)
def post_import_preview(request: Request, event_id: str, import_id: str,
                        body: sv.SurveyImportMapping | None = Body(None)) -> JSONResponse:
    _, _, (pv, _) = _preview(request, event_id, import_id, body)
    return JSONResponse(pv.model_dump(mode="json"), headers=NO_STORE)


@router.post(BASE + "/import/{import_id}/commit", response_model=SurveySummary)
def post_import_commit(request: Request, event_id: str, import_id: str,
                       body: sv.SurveyImportMapping | None = Body(None)) -> SurveySummary:
    event, _ = _open(request, event_id)
    folder, _, (pv, rows) = _preview(request, event_id, import_id, body)
    now = _now(request)
    with artifact_lock(event.id, sv.MODULE):
        _guard(sv.merge_responses, folder, rows.responses, source="file", now=now, quarantined=len(rows.quarantined))
        summary = _guard(sv.refresh_summary, folder, event, now=now)
    importer.discard(_staging(request), import_id)
    return summary


@router.delete(BASE + "/import/{import_id}", status_code=204)
def delete_import(request: Request, event_id: str, import_id: str) -> Response:
    _open(request, event_id)
    try:
        importer.load_staged(_staging(request), event_id, import_id)
    except importer.ImportNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    importer.discard(_staging(request), import_id)
    return Response(status_code=204)


# ---- 출력 --------------------------------------------------------------------------

@router.post(BASE + "/export", response_model=sv.SurveyExportResult)
async def post_export(request: Request, event_id: str, body: ExportRequest | None = Body(None)) -> sv.SurveyExportResult:
    event, folder = _open(request, event_id)
    body = body or ExportRequest()
    renderer = getattr(request.app.state, "survey_png_renderer", None)    # 시험이 넣는다

    def run():
        with artifact_lock(event.id, sv.MODULE):
            return sv.export(folder, event, body.formats, png_renderer=renderer)

    try:
        return await asyncio.to_thread(run)
    except sv.SurveyError as e:
        raise _err(e, 409) from e


@router.get(BASE + "/files/{name}")
def get_file(request: Request, event_id: str, name: str, inline: bool = Query(False)) -> FileResponse:
    _, folder = _open(request, event_id)
    try:
        path = sv.resolve_export(folder, name)
    except FileNotFoundError as e:
        raise ApiError(404, "not_found", "파일을 찾을 수 없습니다") from e
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    suf = path.suffix.lower()
    if inline and suf == ".png":
        return FileResponse(path, media_type="image/png", content_disposition_type="inline", headers=headers)
    if suf == ".svg":
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return FileResponse(path, filename=path.name, content_disposition_type="attachment", headers=headers)
