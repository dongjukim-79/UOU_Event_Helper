"""포스터 API(docs/stage4-design.md 7-2 — 포스터 갈래 몫). main.py 등록은 통합 갈래가 한다(SPA 경로보다 먼저).

경로에 모듈 이름을 글자로 박아(`/promo/poster/…`) 다른 홍보물 라우터(현수막·표시판·슬라이드)와 겹치지 않게 한다.
시안·대표·현재본·문구 표·판형 고정 경로는 `make_router(module)`로 짓는다 — 현수막 갈래가 'banner'로 같은 경로를
지어 쓸 수 있다(그때 입력은 그 갈래가 `inputs_for`로 넘긴다).

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/promo/poster | PromoView |
| GET / PUT | …/poster/inputs | PromoInputs(시그니처가 비면 주관 부서로 자동 고름) |
| GET | …/poster/brief-suggestion | 행사 성격 한 줄 제안값(종류 + summary 첫 문장에서 날짜·시각·장소를 지움) |
| POST | …/poster/variants | 시안 N개 → 202 JobView(kind promo). 422 promo_fact_leak·mask_check·invalid |
| POST | …/poster/revise | 말로 고치기 {request} → 202 JobView(새 생성본 origin=revise, 대표는 그대로) |
| POST | …/poster/choose/{vid} | 대표로 고르기 {base_sha256?, replace_current} → PromoView. 409 conflict |
| GET | …/poster/current | HTML 원문 {sha256, html}(JSON, HTML 고치기 칸용 — 통합) |
| PUT | …/poster/current | HTML 원문 저장 {base_sha256, html} → 정제 → PromoView. 409 conflict, 422 promo_html |
| PUT | …/poster/roles | 문구 표 저장 {base_sha256, roles} → PromoView. 잠긴 조각은 422 |
| PUT | …/poster/formats/{fid}/overrides | 판형별 문구 덮어쓰기 {roles:[{role,index,text}]} → PromoView |
| POST | …/poster/render | {formats, outputs} → 202 JobView(kind promo, exporting). 대표 없으면 409 promo_no_variant |
| POST | …/poster/formats/{fid}/ai | '이 판형만 AI 시안' → 202 JobView. 끝나면 그 판형에 고정 |
| PUT | …/poster/formats/{fid}/variant | 판형 고정 {vid|null} → PromoView |
| GET | …/poster/files/{name}?inline=1 | 출력 파일. PDF·PNG만 inline, HTML·zip은 첨부 + CSP sandbox(질문 33) |
| GET | …/poster/thumbs/{vid}.png | 시안 썸네일 |
| POST | …/poster/import | 이전 행사 {from_event_id, with_variant} → 입력은 돌려주기만, 대표 시안은 새 생성본(origin=import) |
| GET | /api/promo/signatures?q= | 시그니처 완전 일치 + 부분 일치 후보 |

모든 행사 경로는 `registry.require_enabled(module)`이 거른다(열리지 않았으면 404).
"""
from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError

from app import changes as ch
from app.changes import promo as ch_promo
from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.checks import promo as cp
from app.contracts import ErrorBody, Finding, JobView, PromoInputs, PromoSignature, PromoView, Settings
from app.docs.store import mark_tasks_in_progress
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.modules import registry
from app.promo import contract_check as cc
from app.promo import convert as cv
from app.promo import generate as gen
from app.promo import render as R
from app.promo import signature as sg
from app.promo import store as ps
from app.promo import values as pv
from app.promo.sanitize import PromoHtmlError, sanitize
from app.promo.templates import TemplateError

log = logging.getLogger(__name__)

ATTACH_CSP = "sandbox; default-src 'none'"


# ---- 요청·응답 모델 -----------------------------------------------------------------------------

class VariantsRequest(BaseModel):
    count: int | None = Field(default=None, ge=1, le=4)    # 비면 inputs.variants
    names_confirmed: bool = False


class ReviseRequest(BaseModel):
    request: str = Field(min_length=1, max_length=500)
    names_confirmed: bool = False


class ChooseRequest(BaseModel):
    base_sha256: str | None = None
    replace_current: bool = False


class CurrentRequest(BaseModel):
    base_sha256: str
    html: str = Field(max_length=400_000)


class CurrentSource(BaseModel):
    """HTML 고치기 칸에 채울 현재본 원문(JSON 글자 — 앱 출처에서 문서로 띄우지 않는다, 질문 33)."""
    sha256: str
    html: str


class RoleEdit(BaseModel):
    role: str
    index: int
    part: int
    text: str


class RolesRequest(BaseModel):
    base_sha256: str
    roles: list[RoleEdit]


class OverrideEdit(BaseModel):
    role: str
    index: int
    text: str = ""


class OverridesRequest(BaseModel):
    roles: list[OverrideEdit]


class RenderRequest(BaseModel):
    formats: list[str] | None = None                      # 비면 inputs.formats
    outputs: list[str] = Field(default_factory=lambda: ["pdf", "png", "html"])


class FormatAiRequest(BaseModel):
    names_confirmed: bool = False


class FormatVariantRequest(BaseModel):
    vid: str | None = None


class ImportRequest(BaseModel):
    from_event_id: str
    with_variant: bool = False


class ImportView(BaseModel):
    inputs: dict
    variant_id: str | None = None
    view: PromoView


class BriefSuggestion(BaseModel):
    brief: str


class SignatureList(BaseModel):
    exact: PromoSignature | None = None
    candidates: list[PromoSignature] = Field(default_factory=list)
    warning: str | None = None


# ---- 도우미 -------------------------------------------------------------------------------------

def _validation_message(e: ValidationError) -> str:
    parts = [f"{'.'.join(str(x) for x in err.get('loc', ())) or '입력'}: {err.get('msg', '')}" for err in e.errors()[:5]]
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _guard(fn: Callable, *args, **kw):
    """저장소·변환 오류 → ApiError(ErrorBody)."""
    try:
        return fn(*args, **kw)
    except ps.PromoNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ps.PromoConflict as e:
        raise ApiError(409, "conflict", str(e)) from e
    except ps.PromoInvalid as e:
        raise ApiError(422, "invalid", str(e)) from e
    except PromoHtmlError as e:
        raise ApiError(422, "promo_html", str(e)) from e
    except pv.FactLeakError as e:
        raise ApiError(422, "promo_fact_leak", str(e)) from e
    except cv.ConvertError as e:
        raise ApiError(e.status, e.code, str(e)) from e
    except TemplateError as e:
        raise ApiError(422, "invalid", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", _validation_message(e)) from e


def _promo_error(e: gen.PromoError) -> Response:
    if e.code == "mask_check":
        body = ErrorBody(error=e.message, code=e.code).model_dump()
        body["detail"] = e.detail if isinstance(e.detail, list) else []
        return JSONResponse(body, status_code=e.status)
    raise ApiError(e.status, e.code, e.message) from e


def _open(request: Request, event_id: str, module: str):
    registry.require_enabled(module)
    store, settings = _store(request)
    # 없음(NotFound)·더 새 앱의 행사(NeedsUpdate 409)·입출력 오류는 앱 공통 처리기에 맡긴다 — 모두 404로 바꾸면
    # 화면이 '아직 열리지 않은 기능'으로 잘못 안내했다(검토 2026-11-17, 다른 홍보물 _open과 같게)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def default_inputs(folder: Path, module: str) -> PromoInputs:
    raw = ps.read_inputs(folder, module)
    return raw if isinstance(raw, PromoInputs) else PromoInputs()


def view_findings(event, folder: Path, module: str, inputs: PromoInputs, meta) -> list[Finding]:
    """화면 오른쪽 판(6장). 마지막 검사가 지금 현재본 것이면 그 결과, 아니면 정적 검사 + '다시 렌더' 정보."""
    out = cv.input_findings(inputs)
    cur_sha = ps.current_sha(folder, module)
    if meta is None or cur_sha is None:
        return cv.dedupe(out)
    if meta.checked_sha256 == cur_sha:
        out += meta.findings
        # 출력 기록이 정적 검사를 덮어써도(옛 기록 포함) 현재본 정적 계약 위반은 늘 보인다(같은 글은 dedupe)
        out += cv.source_static_findings(ps.read_current(folder, module) or "")
    else:
        cur = ps.read_current(folder, module) or ""
        try:
            out += cc.to_findings(gen.static_violations(sanitize(cur)))
        except PromoHtmlError as e:
            out.append(Finding(level="오류", kind="슬롯", message=str(e)))
        out.append(Finding(level="정보", kind="슬롯", message="대표 시안이 바뀌었습니다. 출력(다시 렌더)하면 판형 검사를 다시 합니다."))
    for fid, table in sorted(meta.overrides.items()):
        try:
            label = cv.pf.get_format(fid).label
        except KeyError:
            label = fid
        out += cc.override_findings(table, label)
    return cv.dedupe(out)


def build_view(request: Request | None, event, folder: Path, module: str, *,
               inputs_for: Callable[[Path], PromoInputs] | None = None) -> PromoView:
    meta = ps.read_meta(folder, module)
    inputs_model = ps.read_inputs(folder, module)
    inputs = cv.ensure_signature(event, (inputs_for or (lambda f: default_inputs(f, module)))(folder))
    cur = ps.read_current(folder, module)
    cur_sha = ps.current_sha(folder, module)
    values = pv.fact_values(event, inputs)
    roles = ps.roles_of(pv.refill_spans(cur, values)) if cur else []
    changes = ch.changes(event, folder, module)    # 바뀜 항목 — 행사 화면 카드와 같은 판정(changes/promo.py)
    existing = set(ps.list_exports(folder, module))
    files = [e for e in (meta.promo_exports if meta else []) if e.file in existing]
    cands: list[PromoSignature] = []
    if inputs.signature is None or inputs.signature.matched == "fallback":
        cands = sg.candidates(event.organizer.department)
    job = get_manager(request).running(event.id, module) if request is not None else None
    return PromoView(
        module=module, inputs=inputs_model.model_dump(mode="json"), variants=list(meta.variants) if meta else [],
        chosen_variant=meta.chosen_variant if meta else None, current_sha256=cur_sha,
        user_edited=ps.user_edited(meta, cur_sha), has_newer_generation=ps.has_newer_generation(meta),
        roles=roles, formats=ps.read_results(folder, module, meta), files=files,
        findings=view_findings(event, folder, module, inputs, meta), changes=changes, signature_candidates=cands,
        running_job=job, format_variants=dict(meta.format_variants) if meta else {},
        overrides={k: dict(v) for k, v in meta.overrides.items()} if meta else {},
        format_sources=ch_promo.format_sources(folder, module, inputs))


def _submit(request: Request, event_id: str, module: str, prep: gen.PromoPrep) -> JobView:
    manager = get_manager(request)
    queue = manager.queue
    prep.browser = getattr(request.app.state, "promo_browser", None)       # 시험이 넣는다
    prep.checker = getattr(request.app.state, "promo_checker", None)

    async def body(job):
        return await gen.run(prep, job, queue)

    try:
        return manager.submit(event_id, module, body, provider=prep.provider, kind="promo",
                              initial_state="drafting" if prep.mode != "revise" else "rewriting", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


def _static_findings(html_text: str) -> list[Finding]:
    return cc.to_findings(gen.static_violations(sanitize(html_text, require=False)))


def file_response(path: Path, inline: bool) -> FileResponse:
    """홍보물 출력 파일 응답(모든 홍보물 모듈 공용, 질문 33). PDF·PNG만 inline으로 낸다. HTML·zip(그리고 inline이
    아닌 모든 파일)은 첨부 + CSP sandbox — AI HTML을 앱 출처에서 문서로 띄우지 않는다."""
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    suf = path.suffix.lower()
    if inline and suf in (".pdf", ".png"):
        return FileResponse(path, filename=path.name, content_disposition_type="inline", headers=headers,
                            media_type="application/pdf" if suf == ".pdf" else "image/png")
    headers["Content-Security-Policy"] = ATTACH_CSP
    return FileResponse(path, filename=path.name, content_disposition_type="attachment", headers=headers,
                        media_type="application/octet-stream" if suf in (".html", ".htm", ".zip") else None)


def thumb_response(path: Path) -> FileResponse:
    if not path.is_file():
        raise ApiError(404, "not_found", "썸네일이 없습니다.")
    return FileResponse(path, media_type="image/png", content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


# ---- 라우터 짓기 -------------------------------------------------------------------------------

def make_router(module: str, *, inputs_for: Callable[[Path], PromoInputs] | None = None,
                with_inputs: bool = True) -> APIRouter:
    """`/api/events/{event_id}/promo/<module>/…` 경로 묶음. inputs_for: 생성·변환에 쓸 PromoInputs(포스터는 inputs.json)."""
    r = APIRouter(tags=[f"promo:{module}"])
    base = f"/api/events/{{event_id}}/promo/{module}"
    get_inputs = inputs_for or (lambda folder: default_inputs(folder, module))

    def view(request, event, folder) -> PromoView:
        return _guard(build_view, request, event, folder, module, inputs_for=inputs_for)

    @r.get(base, response_model=PromoView)
    def get_view(request: Request, event_id: str) -> PromoView:
        _, _, event, folder = _open(request, event_id, module)
        return view(request, event, folder)

    if with_inputs:
        @r.get(base + "/inputs")
        def read_inputs(request: Request, event_id: str) -> dict:
            _, _, _, folder = _open(request, event_id, module)
            return _guard(ps.read_inputs, folder, module, strict=True).model_dump(mode="json")

        @r.put(base + "/inputs")
        def write_inputs(request: Request, event_id: str, body: dict = Body(...)) -> dict:
            _, _, event, folder = _open(request, event_id, module)
            model = ps.inputs_model(module)
            data = _guard(model.model_validate, body)
            if isinstance(data, PromoInputs):
                try:   # 5단계 R12: 서명·현장 토큰 주소는 홍보물 QR에 넣지 않는다(422 qr_token)
                    cv.pq.check_token_url(data.qr_url)
                except cv.pq.QrTokenError as e:
                    raise ApiError(422, "qr_token", str(e)) from e
                data = cv.ensure_signature(event, data)
                for fid in data.formats:
                    try:
                        cv.pf.get_format(fid)
                    except KeyError as e:
                        raise ApiError(422, "invalid", f"모르는 판형입니다: {fid}") from e
            with ps.artifact_lock(event.id, module):
                ps.write_inputs(folder, module, data)
            return data.model_dump(mode="json")

        @r.get(base + "/brief-suggestion", response_model=BriefSuggestion)
        def brief_suggestion(request: Request, event_id: str) -> BriefSuggestion:
            _, _, event, _ = _open(request, event_id, module)
            return BriefSuggestion(brief=pv.brief_suggestion(event))

    # -- 시안 --
    @r.post(base + "/variants", response_model=JobView, status_code=202)
    async def post_variants(request: Request, event_id: str, body: VariantsRequest | None = Body(None)):
        body = body or VariantsRequest()
        _, settings, event, folder = await asyncio.to_thread(_open, request, event_id, module)
        try:
            prep = await asyncio.to_thread(_guard, gen.prepare, event, folder, module, settings, mode="draft",
                                           count=body.count, names_confirmed=body.names_confirmed,
                                           inputs=get_inputs(folder) if inputs_for else None)
        except gen.PromoError as e:
            return _promo_error(e)
        await asyncio.to_thread(_save_signature, event, folder, module, prep.inputs)
        return _submit(request, event_id, module, prep)

    @r.post(base + "/revise", response_model=JobView, status_code=202)
    async def post_revise(request: Request, event_id: str, body: ReviseRequest):
        _, settings, event, folder = await asyncio.to_thread(_open, request, event_id, module)
        try:
            prep = await asyncio.to_thread(_guard, gen.prepare, event, folder, module, settings, mode="revise",
                                           request=body.request, names_confirmed=body.names_confirmed,
                                           inputs=get_inputs(folder) if inputs_for else None)
        except gen.PromoError as e:
            return _promo_error(e)
        return _submit(request, event_id, module, prep)

    @r.post(base + "/formats/{format_id}/ai", response_model=JobView, status_code=202)
    async def post_format_ai(request: Request, event_id: str, format_id: str,
                             body: FormatAiRequest | None = Body(None)):
        body = body or FormatAiRequest()
        _, settings, event, folder = await asyncio.to_thread(_open, request, event_id, module)
        try:
            prep = await asyncio.to_thread(_guard, gen.prepare, event, folder, module, settings, mode="format_ai",
                                           format_id=format_id, names_confirmed=body.names_confirmed,
                                           inputs=get_inputs(folder) if inputs_for else None)
        except gen.PromoError as e:
            return _promo_error(e)
        return _submit(request, event_id, module, prep)

    @r.post(base + "/choose/{vid}", response_model=PromoView)
    def post_choose(request: Request, event_id: str, vid: str, body: ChooseRequest | None = Body(None)) -> PromoView:
        body = body or ChooseRequest()
        store, _, event, folder = _open(request, event_id, module)
        inputs = get_inputs(folder)
        _guard(ps.choose, event, folder, module, vid, values=pv.fact_values(event, inputs),
               base_sha256=body.base_sha256, replace_current=body.replace_current)
        try:
            mark_tasks_in_progress(store, event.id, module)   # 8장: 대표를 고르면 '진행 중'
        except Exception:   # noqa: BLE001 — 일정 쪽 실패로 고르기를 실패시키지 않는다
            log.warning("일정 업무 '진행 중' 올리기 실패(%s/%s)", event.id, module, exc_info=True)
        return view(request, event, folder)

    @r.get(base + "/current", response_model=CurrentSource)
    def get_current(request: Request, event_id: str) -> JSONResponse:
        """현재본 원문(사실 조각은 지금 값). JSON으로만 내고 nosniff·sandbox를 붙인다(통합 — 7-3 'HTML 고치기')."""
        _, _, event, folder = _open(request, event_id, module)
        cur = ps.read_current(folder, module)
        sha = ps.current_sha(folder, module)
        if cur is None or sha is None:
            raise ApiError(404, "not_found", "대표 시안을 먼저 고르세요.")
        body = CurrentSource(sha256=sha, html=cur).model_dump()
        return JSONResponse(body, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
                                           "Content-Security-Policy": ATTACH_CSP})

    @r.put(base + "/current", response_model=PromoView)
    def put_current(request: Request, event_id: str, body: CurrentRequest) -> PromoView:
        _, _, event, folder = _open(request, event_id, module)
        disk = ps.current_sha(folder, module)
        if disk is not None and disk != body.base_sha256:   # 정제보다 먼저(낡은 화면에서 저장)
            raise ApiError(409, "conflict", "다른 곳에서 대표 시안이 바뀌었습니다. 화면을 새로 읽은 뒤 다시 저장하세요.")
        res = _guard(sanitize, body.html)
        findings = cc.to_findings(gen.static_violations(res))
        _guard(ps.save_current, event.id, folder, module, res.html, body.base_sha256, findings=findings)
        return view(request, event, folder)

    @r.put(base + "/roles", response_model=PromoView)
    def put_roles(request: Request, event_id: str, body: RolesRequest) -> PromoView:
        _, _, event, folder = _open(request, event_id, module)
        cur = ps.read_current(folder, module)
        if cur is None:
            raise ApiError(404, "not_found", "대표 시안을 먼저 고르세요.")
        if ps.current_sha(folder, module) != body.base_sha256:
            raise ApiError(409, "conflict", "다른 곳에서 대표 시안이 바뀌었습니다. 화면을 새로 읽은 뒤 다시 저장하세요.")
        new = _guard(ps.apply_roles, cur, [e.model_dump() for e in body.roles])
        res = _guard(sanitize, new)
        _guard(ps.save_current, event.id, folder, module, res.html, body.base_sha256,
               findings=cc.to_findings(gen.static_violations(res)))
        return view(request, event, folder)

    @r.put(base + "/formats/{format_id}/overrides", response_model=PromoView)
    def put_overrides(request: Request, event_id: str, format_id: str, body: OverridesRequest) -> PromoView:
        _, settings, event, folder = _open(request, event_id, module)
        try:
            cv.pf.get_format(format_id, settings.promo)
        except KeyError as e:
            raise ApiError(404, "not_found", f"모르는 판형입니다: {format_id}") from e
        _guard(ps.set_overrides, event.id, folder, module, format_id, [e.model_dump() for e in body.roles])
        return view(request, event, folder)

    @r.put(base + "/formats/{format_id}/variant", response_model=PromoView)
    def put_format_variant(request: Request, event_id: str, format_id: str, body: FormatVariantRequest) -> PromoView:
        _, settings, event, folder = _open(request, event_id, module)
        try:
            cv.pf.get_format(format_id, settings.promo)
        except KeyError as e:
            raise ApiError(404, "not_found", f"모르는 판형입니다: {format_id}") from e
        _guard(ps.set_format_variant, event.id, folder, module, format_id, body.vid)
        return view(request, event, folder)

    # -- 출력 --
    @r.post(base + "/render", response_model=JobView, status_code=202)
    async def post_render(request: Request, event_id: str, body: RenderRequest | None = Body(None)) -> JobView:
        body = body or RenderRequest()
        _, settings, event, folder = await asyncio.to_thread(_open, request, event_id, module)
        outputs = tuple(o for o in body.outputs if o in ("pdf", "png", "html"))
        if not outputs:
            raise ApiError(422, "invalid", "출력 형식(pdf·png·html)을 하나 이상 고르세요.")
        inputs = cv.ensure_signature(event, get_inputs(folder))
        fids = body.formats or list(inputs.formats)
        plans = await asyncio.to_thread(_guard, cv.plan_formats, event, folder, module, fids, settings=settings,
                                        inputs=inputs)
        browser = getattr(request.app.state, "promo_browser", None)
        renderer = getattr(request.app.state, "promo_render", None)   # 시험이 가짜 렌더를 넣는다

        async def run(job):
            job.set_step("판형 렌더·검사하는 중")
            cancel = threading.Event()
            facts = cv.facts_for(event, inputs)
            tmp = R.temp_dir()
            try:
                fn = renderer or cv.render_plans

                def work():
                    return fn(plans, Path(tmp.name), settings=settings, outputs=outputs, event=event, facts=facts,
                              cancel=cancel, browser=browser)
                outcome = await R.run_cancellable(work, cancel=cancel)
                names = cv.export_names(folder, module, event, outcome)
                recs = cv.export_records(outcome, names, at=ps.now())
                findings = cv.dedupe(cv.input_findings(inputs) + outcome.findings)
                await R.commit_in_thread(ps.record_render, event, folder, module, results=outcome.results,
                                         exports=recs, findings=findings, moves=names)
                return {"files": sorted(names.values())}
            finally:
                tmp.cleanup()

        try:
            return get_manager(request).submit(event_id, module, run, provider=None, kind="promo",
                                               initial_state="exporting", step="출력 중", depends_on=[])
        except JobConflict as e:
            raise conflict_error(e) from e

    @r.get(base + "/files/{name}")
    def get_file(request: Request, event_id: str, name: str, inline: bool = Query(False)) -> FileResponse:
        _, _, _, folder = _open(request, event_id, module)
        return file_response(_guard(ps.resolve_file, folder, module, name), inline)

    @r.get(base + "/thumbs/{vid}.png")
    def get_thumb(request: Request, event_id: str, vid: str) -> FileResponse:
        _, _, _, folder = _open(request, event_id, module)
        return thumb_response(_guard(ps.thumb_path, folder, module, vid))

    # -- 이전 행사 가져오기(질문 30 (d)) --
    @r.post(base + "/import", response_model=ImportView)
    async def post_import(request: Request, event_id: str, body: ImportRequest) -> ImportView:
        store, settings, event, folder = await asyncio.to_thread(_open, request, event_id, module)
        if body.from_event_id == event_id:
            raise ApiError(422, "invalid", "같은 행사에서는 가져올 수 없습니다.")
        try:
            _, other_name = await asyncio.to_thread(store.get, body.from_event_id)
        except Exception as e:   # noqa: BLE001
            raise ApiError(404, "not_found", "가져올 행사를 찾을 수 없습니다.") from e
        other = store.root / other_name
        imported = await asyncio.to_thread(_guard, ps.read_inputs, other, module, strict=True)
        vid = None
        if body.with_variant:
            vid = await asyncio.to_thread(import_variant, event, folder, other, module, settings, request)
        v = await asyncio.to_thread(view, request, event, folder)
        return ImportView(inputs=imported.model_dump(mode="json"), variant_id=vid, view=v)

    return r


def _save_signature(event, folder: Path, module: str, inputs: PromoInputs) -> None:
    """자동 고른 시그니처를 inputs.json에 적는다(2-3 5번 — 시안·변환·재출력이 같은 파일을 쓰게)."""
    if module != "poster":
        return
    with ps.artifact_lock(event.id, module):
        cur = ps.read_inputs(folder, module)
        if isinstance(cur, PromoInputs) and cur.signature is None and inputs.signature is not None:
            ps.write_inputs(folder, module, cur.model_copy(update={"signature": inputs.signature}))


def import_variant(event, folder: Path, other: Path, module: str, settings: Settings,
                   request: Request | None = None) -> str | None:
    """이전 행사 대표 시안 현재본 → 새 생성본(origin=import). 사실 조각은 표식으로 되돌려 새 행사 값으로 끼운다.
    표식 밖 숫자·연도·회차와 사실 불일치는 같은 검사를 지난다. AI를 부르지 않는다."""
    cur = ps.read_current(other, module)
    if cur is None:
        raise ps.PromoNotFound("가져올 행사에 대표 시안이 없습니다.")
    res = sanitize(pv.to_markers(cur))
    viol = gen.static_violations(res)
    inputs = cv.ensure_signature(event, default_inputs(folder, module))
    facts = cv.facts_for(event, inputs)
    built = cv.build_variant_doc(res.html, cv.PROMO_FORMATS[cv.BASE_FORMAT], facts, settings=settings, module=module,
                                 title=event.title)
    checker = (getattr(request.app.state, "promo_checker", None) if request is not None else None)
    run = (checker or (lambda b, s, c: gen.default_checker(b, s, c)))(built, settings, threading.Event())
    findings = cc.to_findings(viol) + cv.input_findings(inputs)
    if run.result is not None:
        findings += cv.render_findings(built, run.result, event, facts)
    findings = cv.dedupe(findings)
    snap = ps.take_snapshot(event, folder, module)
    rec = ps.PromoVariant(id=ps.ds.new_generation_id("v"), created_at=ps.now(), file="", sha256="",
                          concept="이전 행사 가져오기", origin="import", summary=cp.counts(findings))
    side = ps.VariantSide(findings=findings, field_hashes=snap.field_hashes, artifact_hashes=snap.artifact_hashes,
                          abs_units=cc.uses_frame_for_same_ratio(viol))
    saved = ps.add_variant(event.id, folder, module, res.html, rec, side=side, thumb=run.thumb,
                           keep=settings.promo.variant_keep)
    return saved.id


# ---- 포스터 라우터 + 공용 경로 ----------------------------------------------------------------------

router = make_router("poster")


@router.get("/api/promo/signatures", response_model=SignatureList, include_in_schema=True)
def get_signatures(q: str = Query("", max_length=60)) -> SignatureList:
    """시그니처 후보(2-3): 정규화 완전 일치 + 부분 일치 목록(자동으로 고르지 않음). 화면이 고르면 inputs에 적는다."""
    if not registry.is_enabled(registry.get("poster")):
        raise ApiError(404, "not_found", "아직 열리지 않은 모듈입니다.")
    choice = sg.choose(q)
    exact = choice.signature if choice.signature.matched == "exact" else None
    return SignatureList(exact=exact, candidates=choice.candidates, warning=choice.warning)
