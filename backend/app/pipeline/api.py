"""파이프라인 API(docs/stage2-design.md 7-2) — 생성·표 다시 채우기·내보내기·예산 제안·견본 시험.

2026-11-20 대표 결정 D3·D4·D6: 학내/학외 구분·이름 후보 확인(422 mask_check, …/mask-check)·정밀 모드를 없앴다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| POST | /api/events/{id}/docs/{module}/generate | GenerateRequest → 202 JobView. 필수 항목 누락 422(detail 없이 문구), 같은 문서 작업 중 409 job |
| POST | /api/events/{id}/docs/{module}/refill | RefillRequest → RefillView. 경계 주석이 사라지면 422 refill_refused, base가 다르면 409 doc_conflict |
| POST | /api/events/{id}/docs/{module}/export | ExportRequest → 202 JobView(exporting). 남은 표식이면 422 exporter |
| POST | /api/events/{id}/generate-all | GenerateAllRequest → GenerateAllView(작업 목록, 건너뛴 문서와 이유) |
| POST | /api/events/{id}/budget/suggest | SuggestRequest → 202 JobView |
| GET | /api/events/{id}/budget/suggest/{job_id} | BudgetSuggestion(작업이 끝났을 때만, 아니면 409 job) |
| POST | /api/bundles/{id}/try/{module} | SuggestRequest(추가 지침) → 202 JobView. 지어낸 예시 행사로 생성·내보내기 |
| GET | /api/bundle-trials/{job_id} | TrialView |
| GET | /api/bundle-trials/{job_id}/files/{name} | 시험 산출 파일 |
| GET | /api/events/{id}/docs/{module}/brief | MCP: 작성 지침(BriefView — 앱 초안 지침 그대로 + brief_token) |
| POST | /api/events/{id}/docs/{module}/check | MCP: 저장 없는 검사(CheckRequest → CheckResult) |
| POST | /api/events/{id}/docs/{module}/drafts | MCP: 바깥 초안 저장(DraftRequest → 202 DraftAccepted, 검토·재작성 작업) |
| GET | /api/events/{id}/docs/{module}/drafts/{job_id} | MCP: 바깥 초안 작업 상태·결과(DraftStatus) |

MCP 경로(docs/mcp-design.md 3·7장)는 app.pipeline.external의 공용 함수를 부른다. 1차는 계획서·협조 공문만 쓴다.

진행 상황은 GET /api/jobs/{job_id}(1초 폴링)로 본다. 끝나면(state=done) 문서 화면은 GET …/docs/{module}을 다시 읽는다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Body, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import ApiError, config_dir, load_settings, today
from app.api.events import _store
from app.blocks import RefillRefused
from app.bundles import BundleStore
from app.bundles.store import BundleError
from app.contracts import BudgetSuggestion, DocView, ExportRecord, ExportRequest, GenerateRequest, JobView
from app.docs import api as docs_api
from app.docs import store as ds
from app.jobs import JobConflict, JobNotFound
from app.jobs.api import conflict_error, get_manager, not_found_error
from app.pipeline import budget as budget_mod
from app.pipeline import external as ext_mod
from app.pipeline import export as export_mod
from app.pipeline import generate as gen
from app.pipeline import refill as refill_mod
from app.pipeline import trial as trial_mod
from app.pipeline.context import DocContext, load_context

router = APIRouter(tags=["pipeline"])

# 6종 모두 만들기 순서: 예산표(코드) → 계획서 → 계획서를 읽는 문서들. 장소 확보는 기다리지 않는다(7-4)
ALL_ORDER = ("budget_table", "plan", "venue", "coop_letter", "scenario", "press")


# ---- 요청·응답 모델 -------------------------------------------------------------------

class RefillRequest(BaseModel):
    base_sha256: str | None = None      # 읽을 때 받은 해시. 주면 디스크 해시와 비교(다르면 409 doc_conflict)
    confirm: bool = False               # 사용자가 블록 안을 고쳤어도 덮어쓴다
    # 7단계: 다시 채울 part — 'main'(기본, 기안 본문 함께), 결과보고 'summary'(1장 요약), 'approval_body'(기안 본문만)
    part: str = "main"


class RefillView(BaseModel):
    saved: bool                         # 원고를 바꿔 저장했는지
    replaced: list[str] = Field(default_factory=list)          # 새 값으로 바꾼 표식 key
    needs_confirm: list[str] = Field(default_factory=list)     # 사용자가 고친 블록 — confirm=true로 다시
    orphaned: list[str] = Field(default_factory=list)          # 문서에 있으나 새 값이 없는 블록(그대로 둠)
    not_in_document: list[str] = Field(default_factory=list)   # 새 값은 있으나 문서에 경계가 없는 블록
    regenerated: bool = False           # 고치지 않은 예산표를 새 생성본(kind 'code')으로 다시 만들었는지
    parts_saved: list[str] = Field(default_factory=list)       # main 밖에서 바꿔 저장한 part('approval_body')
    cleared_fields: list[str] = Field(default_factory=list)    # 바뀜을 끈 필드 경로('기본정보') + '@inputs…'(문서별 입력)
    cleared_artifacts: list[str] = Field(default_factory=list)  # 7단계: '산출물 바뀜'을 끈 산출물 id('@roster' 포함)
    doc: DocView


class SuggestRequest(BaseModel):
    extra_instruction: str = ""


class GenerateAllRequest(BaseModel):
    modules: list[str] | None = None    # None이면 6종 모두
    extra_instruction: str = ""


class GenerateAllView(BaseModel):
    jobs: list[JobView] = Field(default_factory=list)
    skipped: dict[str, str] = Field(default_factory=dict)   # 모듈 id → 건너뛴 이유


class TrialView(BaseModel):
    job: JobView
    module_id: str
    markdown: str = ""
    exports: list[ExportRecord] = Field(default_factory=list)
    export_error: str | None = None


# ---- 도우미 -------------------------------------------------------------------------

def _pipeline_error(e: gen.PipelineError) -> ApiError:
    return ApiError(e.status, e.code, e.message)


def _context(request: Request, event_id: str, module_id: str, *, bundle_id: str | None = None) -> tuple:
    store, settings = _store(request)
    try:
        ctx = load_context(store, settings, config_dir(request), event_id, module_id, today=today(request),
                           bundle_id=bundle_id)
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", docs_api._validation_message(e)) from e
    except ValueError as e:   # inputs.json·names.json·schedule.json 손상
        raise ApiError(422, "invalid", str(e)) from e
    return store, ctx


def _prepare_generate(ctx: DocContext, body: GenerateRequest) -> gen.Prepared:
    return gen.prepare(ctx, body)


def _submit_generate(request: Request, store, event_id: str, prep: gen.Prepared,
                     depends_on: list[str] | None = None) -> JobView:
    manager = get_manager(request)
    queue = manager.queue

    async def body(job):
        return await gen.run(prep, job, queue, store=store, event_id=event_id)

    return manager.submit(event_id, prep.module_id, body, provider=prep.provider, kind="generate",
                          initial_state="drafting" if prep.uses_ai else "checking", depends_on=depends_on)


# ---- 생성 ---------------------------------------------------------------------------

@router.post("/api/events/{event_id}/docs/{module_id}/generate", response_model=JobView, status_code=202)
async def generate(request: Request, event_id: str, module_id: str,
                   body: GenerateRequest | None = Body(None)) -> JobView:
    body = body or GenerateRequest()
    store, ctx = await asyncio.to_thread(_context, request, event_id, module_id)
    try:
        prep = await asyncio.to_thread(_prepare_generate, ctx, body)
    except gen.PipelineError as e:
        raise _pipeline_error(e) from e
    try:
        return _submit_generate(request, store, event_id, prep)
    except JobConflict as e:
        raise conflict_error(e) from e


@router.post("/api/events/{event_id}/generate-all", response_model=GenerateAllView)
async def generate_all(request: Request, event_id: str,
                       body: GenerateAllRequest | None = Body(None)) -> GenerateAllView:
    """6종 모두 만들기(7-4). 계획서를 읽는 문서는 계획서 작업이 끝난 뒤 줄에 선다(depends_on).
    보도자료는 사전형 입력 그대로 만든다. 막힌 문서는 건너뛰고 이유를 돌려준다."""
    body = body or GenerateAllRequest()
    wanted = [m for m in ALL_ORDER if body.modules is None or m in body.modules]
    out = GenerateAllView()
    made: dict[str, str] = {}     # 이번 호출에서 받은 작업(모듈 → 작업 id)
    for mid in wanted:
        try:
            store, ctx = await asyncio.to_thread(_context, request, event_id, mid)
            prep = await asyncio.to_thread(
                _prepare_generate, ctx, GenerateRequest(extra_instruction=body.extra_instruction))
            # 선행(reads_artifacts) 작업을 이번 호출에서 받았으면 그 id를 직접 넘긴다. 맡겨 두면(None) 제출 순간
            # '진행 중'인 작업만 선행으로 잡혀, 계획서가 그 사이에 곧바로 실패하면 의존 문서가 계획서 없이 돈다.
            deps = [made[r] for r in ctx.module.reads_artifacts if r in made]
            view = _submit_generate(request, store, event_id, prep, depends_on=deps or None)
            made[mid] = view.id
            out.jobs.append(view)
        except gen.PipelineError as e:
            out.skipped[mid] = e.message
        except ApiError as e:
            out.skipped[mid] = e.message
        except JobConflict as e:
            out.skipped[mid] = str(e)
    return out


# ---- 표 다시 채우기 --------------------------------------------------------------------

@router.post("/api/events/{event_id}/docs/{module_id}/refill", response_model=RefillView)
def refill(request: Request, event_id: str, module_id: str,
           body: RefillRequest | None = Body(None)) -> RefillView:
    body = body or RefillRequest()
    store, ctx = _context(request, event_id, module_id)
    try:
        out = refill_mod.refill_document(ctx, base_sha256=body.base_sha256, confirm=body.confirm, part=body.part)
    except RefillRefused as e:
        raise ApiError(422, "refill_refused", "표를 다시 채울 수 없습니다 — " + "; ".join(e.reasons)) from e
    except ds.DocConflict as e:
        raise ApiError(409, "doc_conflict", str(e)) from e
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    if out.first_created:
        try:
            ds.mark_tasks_in_progress(store, event_id, module_id)
        except Exception:   # noqa: BLE001
            pass
    view = docs_api.build_view(request, ctx.event, ctx.folder, module_id, body.part)
    return RefillView(saved=out.saved, replaced=out.replaced, needs_confirm=out.needs_confirm,
                      orphaned=out.orphaned, not_in_document=out.not_in_document,
                      regenerated=out.regenerated, parts_saved=out.parts_saved,
                      cleared_fields=out.cleared_fields, cleared_artifacts=out.cleared_artifacts, doc=view)


# ---- 내보내기 -------------------------------------------------------------------------

@router.post("/api/events/{event_id}/docs/{module_id}/export", response_model=JobView, status_code=202)
async def export(request: Request, event_id: str, module_id: str,
                 body: ExportRequest | None = Body(None)) -> JobView:
    body = body or ExportRequest()
    if body.bundle_id is not None:
        try:
            BundleStore(config_dir(request)).get(body.bundle_id)
        except BundleError as e:
            raise ApiError(e.status, e.code, e.message) from e
    _, ctx = await asyncio.to_thread(_context, request, event_id, module_id, bundle_id=body.bundle_id)
    try:
        prep = await asyncio.to_thread(export_mod.prepare_export, ctx, body)
    except gen.PipelineError as e:
        raise _pipeline_error(e) from e

    async def run(job):
        return await export_mod.run_export(prep, job)

    try:
        return get_manager(request).submit(event_id, module_id, run, provider=None, kind="export",
                                           initial_state="exporting", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


# ---- 예산 항목 제안 ----------------------------------------------------------------------

SUGGEST_JOB = "budget_suggest"   # 작업 관리자 안의 모듈 자리(예산표 문서 생성과 겹치지 않게)


@router.post("/api/events/{event_id}/budget/suggest", response_model=JobView, status_code=202)
async def budget_suggest(request: Request, event_id: str, body: SuggestRequest | None = Body(None)) -> JobView:
    body = body or SuggestRequest()
    _, ctx = await asyncio.to_thread(_context, request, event_id, "budget_table")
    try:
        prep = await asyncio.to_thread(budget_mod.prepare_suggest, ctx, body.extra_instruction)
    except gen.PipelineError as e:
        raise _pipeline_error(e) from e
    manager = get_manager(request)
    queue = manager.queue

    async def run(job):
        return await budget_mod.run_suggest(prep, job, queue)

    try:
        return manager.submit(event_id, SUGGEST_JOB, run, provider=prep.provider, kind="budget_suggest",
                              depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/api/events/{event_id}/budget/suggest/{job_id}", response_model=BudgetSuggestion)
def budget_suggest_result(request: Request, event_id: str, job_id: str) -> BudgetSuggestion:
    manager = get_manager(request)
    try:
        view = manager.get(job_id)
    except JobNotFound:
        raise not_found_error(job_id) from None
    if view.event_id != event_id or view.module_id != SUGGEST_JOB:
        raise not_found_error(job_id)
    if view.state != "done":
        raise ApiError(409, "job", view.error or f"제안 작업이 아직 끝나지 않았습니다(상태: {view.state})")
    result = manager.result(job_id)
    if not isinstance(result, BudgetSuggestion):
        raise ApiError(409, "job", "제안 결과가 없습니다")
    return result


# ---- 양식 묶음 견본 시험 ------------------------------------------------------------------

_TRIALS: dict[str, tuple[str, Path, str]] = {}    # job id → (묶음 id, 행사 폴더, 모듈 id)


@router.post("/api/bundles/{bundle_id}/try/{module_id}", response_model=JobView, status_code=202)
async def bundle_try(request: Request, bundle_id: str, module_id: str,
                     body: SuggestRequest | None = Body(None)) -> JobView:
    body = body or SuggestRequest()
    settings = load_settings(request)
    cfg = config_dir(request)
    try:
        BundleStore(cfg).get(bundle_id)
        ds.doc_module(module_id)
    except BundleError as e:
        raise ApiError(e.status, e.code, e.message) from e
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    store, event_id, _ = await asyncio.to_thread(trial_mod.new_trial, cfg, bundle_id, module_id, today(request))
    ctx = await asyncio.to_thread(load_context, store, settings, cfg, event_id, module_id, today=today(request))
    try:
        prep = await asyncio.to_thread(gen.prepare, ctx, GenerateRequest(extra_instruction=body.extra_instruction))
    except gen.PipelineError as e:
        raise _pipeline_error(e) from e
    manager = get_manager(request)
    queue = manager.queue

    async def run(job):
        outcome = await gen.run(prep, job, queue)
        exports: list[ExportRecord] = []
        err = None
        try:
            eprep = await asyncio.to_thread(export_mod.prepare_export, ctx, ExportRequest())
            exports = await export_mod.run_export(eprep, job)
        except Exception as e:   # noqa: BLE001 — 내보내기 도구가 없어도 원고는 보여 준다
            err = str(e) or type(e).__name__
        return trial_mod.TrialResult(ctx.folder, module_id, outcome.generation_id, exports, err)

    try:
        view = manager.submit(event_id, module_id, run, provider=prep.provider, kind="bundle_try",
                              initial_state="drafting" if prep.uses_ai else "checking", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e
    _TRIALS[view.id] = (bundle_id, ctx.folder, module_id)
    return view


def _trial(request: Request, job_id: str) -> tuple[JobView, Path, str, trial_mod.TrialResult | None]:
    info = _TRIALS.get(job_id)
    if info is None:
        raise not_found_error(job_id)
    manager = get_manager(request)
    try:
        view = manager.get(job_id)
    except JobNotFound:
        raise not_found_error(job_id) from None
    result = manager.result(job_id)
    return view, info[1], info[2], result if isinstance(result, trial_mod.TrialResult) else None


@router.get("/api/bundle-trials/{job_id}", response_model=TrialView)
def bundle_trial(request: Request, job_id: str) -> TrialView:
    view, folder, module_id, result = _trial(request, job_id)
    md = ds.read_part(folder, module_id).text if result is not None else ""
    return TrialView(job=view, module_id=module_id, markdown=md,
                     exports=result.exports if result else [], export_error=result.export_error if result else None)


@router.get("/api/bundle-trials/{job_id}/files/{name:path}")
def bundle_trial_file(request: Request, job_id: str, name: str) -> FileResponse:
    _, folder, module_id, _ = _trial(request, job_id)
    try:
        path = ds.resolve_export_file(folder, module_id, name)
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    return FileResponse(path, filename=path.name)


# ---- MCP 커넥터: 지침·검사·바깥 초안(docs/mcp-design.md 3장·7-2·12장) -------------------------------

def _ext_context(request: Request, event_id: str, module_id: str, *, write: bool) -> tuple:
    ext_mod.open_doc_module(module_id, write=write)
    return _context(request, event_id, module_id)


def _names(request: Request, ctx: DocContext) -> ext_mod.NameFilter:
    return ext_mod.NameFilter.for_event(ctx.event, ctx.folder, ctx.settings)


def _rate(request: Request) -> ext_mod.RateLimiter:
    r = getattr(request.app.state, "mcp_rate", None)
    if r is None:
        r = request.app.state.mcp_rate = ext_mod.RateLimiter()
    return r


def _mcp_jobs(request: Request) -> dict:
    jobs = getattr(request.app.state, "mcp_jobs", None)
    if jobs is None:
        jobs = request.app.state.mcp_jobs = {}
    return jobs


@router.get("/api/events/{event_id}/docs/{module_id}/brief", response_model=ext_mod.BriefView)
async def external_brief(request: Request, event_id: str, module_id: str, part: str | None = None) -> ext_mod.BriefView:
    ext_mod.main_part(part)
    _, ctx = await asyncio.to_thread(_ext_context, request, event_id, module_id, write=True)
    prep = await asyncio.to_thread(ext_mod.prepare, ctx)
    return await asyncio.to_thread(ext_mod.brief, prep)


@router.post("/api/events/{event_id}/docs/{module_id}/check", response_model=ext_mod.CheckResult)
async def external_check(request: Request, event_id: str, module_id: str, body: ext_mod.CheckRequest,
                         part: str | None = None) -> ext_mod.CheckResult:
    """저장 없는 검사 — 디스크에 아무것도 쓰지 않는다. 끼운 최종 본문은 돌려주지 않는다(실명이 들어가므로)."""
    ext_mod.main_part(part)
    ext_mod.check_size(body.markdown)
    _, ctx = await asyncio.to_thread(_ext_context, request, event_id, module_id, write=True)
    prep = await asyncio.to_thread(ext_mod.prepare, ctx)
    names = await asyncio.to_thread(_names, request, ctx)
    return await asyncio.to_thread(ext_mod.check, prep, body.markdown, names)


@router.post("/api/events/{event_id}/docs/{module_id}/drafts", response_model=ext_mod.DraftAccepted,
             status_code=202)
async def external_draft(request: Request, event_id: str, module_id: str, body: ext_mod.DraftRequest,
                         part: str | None = None) -> ext_mod.DraftAccepted:
    """바깥 초안 저장. 순서: 열림·크기 → 필수 기본정보(422 missing_inputs) → 지침 지문(409 stale_brief) →
    모르는 표식(422 invalid_markers) → 분당 상한(429 rate_limited) → 작업 등록(409 job_busy).
    작업 안에서 앱 [만들기]와 같은 정리·블록·검사·검토·재작성을 돌리고 생성본으로 남긴다(adopt='never')."""
    ext_mod.main_part(part)
    ext_mod.check_size(body.markdown)
    store, ctx = await asyncio.to_thread(_ext_context, request, event_id, module_id, write=True)
    prep = await asyncio.to_thread(ext_mod.prepare, ctx)
    size, _ = await asyncio.to_thread(ext_mod.validate_submit, prep, body)
    names = await asyncio.to_thread(_names, request, ctx)
    manager = get_manager(request)
    queue = manager.queue
    reviewed = bool(ctx.module.review_rewrite)
    if manager.running(event_id, module_id) is not None:
        raise ext_mod.ExternalError(409, "job_busy", "이 문서는 앱에서 작업 중입니다 — 앱 작업이 끝난 뒤 다시 저장하세요.")
    _rate(request).take(event_id, module_id)
    source = gen.ExternalSource(markdown={ds.MAIN: body.markdown}, note=body.note.strip(), author=ext_mod.AUTHOR)
    expected = "kept_as_new_draft" if ds.current_sha(ctx.folder, module_id) is not None else "became_current"

    async def run(job):
        rec = {"tool": "submit_draft", "event_id": event_id, "module_id": module_id, "job_id": job.job_id,
               "note": source.note, "bytes": size}
        try:
            outcome = await gen.run(prep, job, queue, store=store, event_id=event_id, external=source)
        except BaseException as e:
            await asyncio.to_thread(ext_mod.write_log, ctx.folder,
                                    {**rec, "state": "cancelled" if isinstance(e, asyncio.CancelledError) else "failed",
                                     "error": type(e).__name__})
            raise
        result = await asyncio.to_thread(ext_mod.draft_result, ctx.event, ctx.folder, module_id, outcome, names)
        await asyncio.to_thread(ext_mod.write_log, ctx.folder,
                                {**rec, "state": "done", "generation_id": result.generation_id,
                                 "outcome": result.outcome, "reviewed": result.reviewed})
        return result

    try:
        view = manager.submit(event_id, module_id, run, provider=prep.provider if reviewed else None,
                              kind=ext_mod.JOB_KIND, initial_state="checking", depends_on=[])
    except JobConflict as e:
        raise ext_mod.ExternalError(409, "job_busy", "이 문서는 앱에서 작업 중입니다 — 앱 작업이 끝난 뒤 다시 저장하세요.") from e
    _mcp_jobs(request)[view.id] = (event_id, module_id)
    return ext_mod.DraftAccepted(
        job_id=view.id, job=view, expected_outcome=expected, review_after_submit=reviewed, bytes=size,
        status_path=f"/api/events/{event_id}/docs/{module_id}/drafts/{view.id}",
        app_hint=ext_mod.APP_HINT_CURRENT if expected == "became_current" else ext_mod.APP_HINT)


@router.get("/api/events/{event_id}/docs/{module_id}/drafts/{job_id}", response_model=ext_mod.DraftStatus)
async def external_draft_status(request: Request, event_id: str, module_id: str, job_id: str) -> ext_mod.DraftStatus:
    if _mcp_jobs(request).get(job_id) != (event_id, module_id):
        raise not_found_error(job_id)
    manager = get_manager(request)
    try:
        view = await manager.get_live(job_id)
    except JobNotFound:
        raise not_found_error(job_id) from None
    result = manager.result(job_id) if view.state == "done" else None
    return ext_mod.DraftStatus(job=view, done=view.state in ("done", "failed", "cancelled"),
                               result=result if isinstance(result, ext_mod.DraftResult) else None,
                               error=view.error)
