"""파이프라인 API(docs/stage2-design.md 7-2) — 생성·이름 후보 확인·표 다시 채우기·내보내기·예산 제안·견본 시험.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| POST | /api/events/{id}/docs/{module}/generate | PipelineGenerateRequest → 202 JobView. 필수 항목 누락 422(detail 없이 문구), 같은 문서 작업 중 409 job, 외부 공급자인데 확인 안 한 이름 후보 422 mask_check(detail: NameCandidate[]) |
| POST | /api/events/{id}/docs/{module}/mask-check | MaskCheckRequest(+precise) → MaskCheckView(외부 공급자 여부, 이름 후보) |
| POST | /api/events/{id}/docs/{module}/refill | RefillRequest → RefillView. 경계 주석이 사라지면 422 refill_refused, base가 다르면 409 doc_conflict |
| POST | /api/events/{id}/docs/{module}/export | ExportRequest → 202 JobView(exporting). 남은 표식이면 422 exporter |
| POST | /api/events/{id}/generate-all | GenerateAllRequest → GenerateAllView(작업 목록, 건너뛴 문서와 이유) |
| POST | /api/events/{id}/budget/suggest | SuggestRequest → 202 JobView. 외부 공급자인데 확인 안 한 이름 후보 422 mask_check |
| GET | /api/events/{id}/budget/suggest/{job_id} | BudgetSuggestion(작업이 끝났을 때만, 아니면 409 job) |
| POST | /api/bundles/{id}/try/{module} | SuggestRequest(추가 지침) → 202 JobView. 지어낸 예시 행사로 생성·내보내기. 외부 공급자면 추가 지침·묶음 지침·골격의 이름 후보 422 mask_check |
| GET | /api/bundle-trials/{job_id} | TrialView |
| GET | /api/bundle-trials/{job_id}/files/{name} | 시험 산출 파일 |

진행 상황은 GET /api/jobs/{job_id}(1초 폴링)로 본다. 끝나면(state=done) 문서 화면은 GET …/docs/{module}을 다시 읽는다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Body, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import ApiError, config_dir, load_settings, today
from app.api.events import _store
from app.blocks import RefillRefused
from app.bundles import BundleStore
from app.bundles.store import BundleError
from app.contracts import BudgetSuggestion, DocView, ErrorBody, ExportRecord, ExportRequest, GenerateRequest, JobView
from app.docs import api as docs_api
from app.docs import store as ds
from app.jobs import JobConflict, JobNotFound
from app.jobs.api import conflict_error, get_manager, not_found_error
from app.pipeline import budget as budget_mod
from app.pipeline import export as export_mod
from app.pipeline import generate as gen
from app.pipeline import refill as refill_mod
from app.pipeline import trial as trial_mod
from app.pipeline.context import DocContext, load_context
from app.pipeline.names import NameCandidate, find_candidates, free_texts, mask_names
from app.prompting.skeleton import SKELETON_MODULES
from app.prompting.values import withheld_affiliations

router = APIRouter(tags=["pipeline"])

# 6종 모두 만들기 순서: 예산표(코드) → 계획서 → 계획서를 읽는 문서들. 장소 확보는 기다리지 않는다(7-4)
ALL_ORDER = ("budget_table", "plan", "venue", "coop_letter", "scenario", "press")


# ---- 요청·응답 모델 -------------------------------------------------------------------

class PipelineGenerateRequest(GenerateRequest):
    """GenerateRequest + 이름 후보 확인 표시. 외부 공급자로 보낼 때 이름 후보가 있으면 화면이 확인받은 뒤
    names_confirmed=true로 다시 보낸다('그대로 보내기'). '가림 사전에 넣기'는 PUT …/private/names로 한다."""
    names_confirmed: bool = False


class MaskCheckRequest(BaseModel):
    extra_instruction: str = ""
    precise: bool = False               # 정밀 모드로 보낼 때 — 정밀 모드 공급자(precise_provider)로 판정한다


class MaskCheckView(BaseModel):
    external: bool                       # 외부(학외) 공급자로 나가는가 — 그때만 가린다
    provider_id: str | None = None
    provider_name: str = ""
    candidates: list[NameCandidate] = Field(default_factory=list)
    masked: list[str] = Field(default_factory=list)   # 가림 사전에 있어 가려질 이름(화면 표시용, 이 PC 안에서만)
    affiliation_markers: int = 0         # 시나리오: 소속 대신 〔소속:n〕 표식으로 보낼 내빈 수(질문 6, 값 없이 건수만)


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
    names_confirmed: bool = False       # 외부 공급자일 때 이름 후보를 확인했음(생성 요청과 같은 규칙)


class GenerateAllRequest(BaseModel):
    modules: list[str] | None = None    # None이면 6종 모두
    extra_instruction: str = ""
    names_confirmed: bool = False       # 외부 공급자일 때 이름 후보 확인(없으면 그 문서는 건너뛰고 이유를 돌려준다)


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


def _mask_check_response(e: gen.PipelineError) -> JSONResponse:
    """422 mask_check는 ErrorBody(error·code)에 detail(이름 후보 목록 NameCandidate[])을 더해 준다.
    화면이 mask-check를 다시 부르지 않고 바로 확인 판을 그릴 수 있게 한다. ApiError 처리기는 detail을
    싣지 않아 여기서 직접 만든다."""
    body = ErrorBody(error=e.message, code=e.code).model_dump()
    body["detail"] = e.detail if isinstance(e.detail, list) else []
    return JSONResponse(body, status_code=e.status)


def _raise_or_mask(e: gen.PipelineError) -> JSONResponse:
    """mask_check면 detail을 실은 응답을 돌려주고, 아니면 평소 ApiError로 던진다."""
    if e.code == "mask_check":
        return _mask_check_response(e)
    raise _pipeline_error(e) from e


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


def _candidates(ctx: DocContext, extra_instruction: str, *, user_texts_only: bool = False) -> list[NameCandidate]:
    """이름 후보. user_texts_only면(묶음 견본 시험 — 행사는 지어낸 예시) 사용자가 쓴 글(추가 지침·묶음
    추가 지침·묶음 골격)만 본다."""
    if user_texts_only:
        texts = _bundle_texts(ctx.bundle, ctx.module_id, extra_instruction)
    else:
        texts = free_texts(ctx.event, module_id=ctx.module_id, inputs=ctx.inputs, related=ctx.related,
                           bundle_guide=ctx.bundle.guide(ctx.module_id), skeleton=ctx.skeleton_override(),
                           extra_instruction=extra_instruction)
    known = mask_names(ctx.event, ctx.names, ctx.roster) + [ctx.settings.profile.name]
    return find_candidates(texts, known)


def _bundle_texts(bundle, module_id: str, extra_instruction: str) -> list[tuple[str, str]]:
    """사용자가 직접 쓴 글: 이번 요청 추가 지침, 양식 묶음 추가 지침, 양식 묶음 골격."""
    skeleton = bundle.skeleton(module_id) if module_id in SKELETON_MODULES else None
    return [(label, t) for label, t in (("이번 요청 추가 지침", extra_instruction),
                                         ("양식 묶음 추가 지침", bundle.guide(module_id)),
                                         ("양식 묶음 골격", skeleton or "")) if t]


def _names_gate(ctx: DocContext, provider, confirmed: bool, extra_instruction: str, *,
                user_texts_only: bool = False) -> None:
    """외부 공급자로 보내는데 확인하지 않은 이름 후보가 있으면 422 mask_check(생성·예산 제안·견본 시험 공통)."""
    if provider is None or provider.locality != "external" or confirmed:
        return
    cands = _candidates(ctx, extra_instruction, user_texts_only=user_texts_only)
    if cands:
        listed = ", ".join(f"{c.name}({c.title})" for c in cands[:10])
        raise gen.PipelineError(
            f"외부 AI로 보내기 전에 이름으로 보이는 글을 확인하세요: {listed} — 가림 사전에 넣거나 "
            "'그대로 보내기'를 고르세요", code="mask_check", detail=[c.model_dump() for c in cands])


def _prepare_generate(ctx: DocContext, body: PipelineGenerateRequest) -> gen.Prepared:
    prep = gen.prepare(ctx, GenerateRequest(**body.model_dump(exclude={"names_confirmed"})))
    _names_gate(ctx, prep.provider, body.names_confirmed, body.extra_instruction)
    return prep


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
                   body: PipelineGenerateRequest | None = Body(None)) -> JobView:
    body = body or PipelineGenerateRequest()
    store, ctx = await asyncio.to_thread(_context, request, event_id, module_id)
    try:
        prep = await asyncio.to_thread(_prepare_generate, ctx, body)
    except gen.PipelineError as e:
        return _raise_or_mask(e)   # mask_check는 detail(이름 후보)을 실어 422
    try:
        return _submit_generate(request, store, event_id, prep)
    except JobConflict as e:
        raise conflict_error(e) from e


@router.post("/api/events/{event_id}/docs/{module_id}/mask-check", response_model=MaskCheckView)
def mask_check(request: Request, event_id: str, module_id: str,
               body: MaskCheckRequest | None = Body(None)) -> MaskCheckView:
    body = body or MaskCheckRequest()
    _, ctx = _context(request, event_id, module_id)
    try:
        _, provider = gen.resolve_provider(ctx.settings, module_id, body.precise)
    except gen.PipelineError:
        provider = None     # 공급자 없음·시나리오 정밀 모드 등 — 생성 요청에서 그 오류가 그대로 난다
    external = provider is not None and provider.locality == "external"
    return MaskCheckView(
        external=external, provider_id=provider.id if provider else None,
        provider_name=(provider.name or provider.id) if provider else "",
        candidates=_candidates(ctx, body.extra_instruction) if external else [],
        masked=mask_names(ctx.event, ctx.names, ctx.roster) if external else [],
        affiliation_markers=(len(withheld_affiliations(gen.prompt_inputs(ctx), external=True))
                             if external and module_id == "scenario" else 0),
    )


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
                _prepare_generate, ctx, PipelineGenerateRequest(extra_instruction=body.extra_instruction,
                                                                names_confirmed=body.names_confirmed))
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
        await asyncio.to_thread(_names_gate, ctx, prep.provider, body.names_confirmed, body.extra_instruction)
    except gen.PipelineError as e:
        return _raise_or_mask(e)   # mask_check는 detail(이름 후보)을 실어 422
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
        _names_gate(ctx, prep.provider, body.names_confirmed, body.extra_instruction, user_texts_only=True)
    except gen.PipelineError as e:
        return _raise_or_mask(e)   # mask_check는 detail(이름 후보)을 실어 422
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


@router.post("/api/bundles/{bundle_id}/try/{module_id}/mask-check", response_model=MaskCheckView)
def bundle_try_mask_check(request: Request, bundle_id: str, module_id: str,
                          body: MaskCheckRequest | None = Body(None)) -> MaskCheckView:
    """견본 시험 전 이름 후보 확인. 예시 행사는 지어낸 것이라 사용자가 쓴 글(추가 지침·묶음 지침·골격)만 본다."""
    body = body or MaskCheckRequest()
    settings = load_settings(request)
    cfg = config_dir(request)
    try:
        BundleStore(cfg).get(bundle_id)
        ds.doc_module(module_id)
        bundle = BundleStore(cfg, node_path=settings.exporter.node_path).resolve(bundle_id)
    except BundleError as e:
        raise ApiError(e.status, e.code, e.message) from e
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    provider = None
    if module_id != "budget_table":
        try:
            _, provider = gen.resolve_provider(settings, module_id, False)
        except gen.PipelineError:
            provider = None
    external = provider is not None and provider.locality == "external"
    cands = find_candidates(_bundle_texts(bundle, module_id, body.extra_instruction),
                            [settings.profile.name]) if external else []
    return MaskCheckView(external=external, provider_id=provider.id if provider else None,
                         provider_name=(provider.name or provider.id) if provider else "", candidates=cands)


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
