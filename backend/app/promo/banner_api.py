"""현수막·배너 API(docs/stage4-design.md 7-2 현수막 몫 — 현수막(B) 갈래). main.py 등록은 통합 갈래가 한다.

모든 경로는 `registry.require_enabled("banner")`이 거르고, 열리지 않았으면 404다(UOU_EVENT_HELPER_MODULES 플래그).
포스터 갈래의 공용 홍보물 라우터(`/promo/{module}/…`)와 겹치지 않게 **고정 경로(`/promo/banner/…`)만** 둔다.
공용 라우터보다 먼저 include_router 해야 한다(FastAPI는 먼저 등록한 경로가 이긴다).

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/promo/banner/presets | 치수 프리셋·설치 방식·가공·거치대·상태·확인 4항목(화면 고르기용) |
| PUT | /api/events/{id}/promo/banner/items | 품목표 저장(BannerInputs). 상태·업체 확인 칸은 디스크 값 유지 → PromoView. 일정 banner_items '진행 중' |
| PUT | /api/events/{id}/promo/banner/items/{item}/status | 품목 상태·업체 시안 확인 4항목 `{status, vendor_checks}` → PromoView(확정 전 미체크 '주의' 포함) |
| GET | /api/events/{id}/promo/banner/items/{item}/review | 확정 전 점검(문구 원고·사실·수량·치수) → BannerReview |
| POST | /api/events/{id}/promo/banner/items/render | 품목별 시안 PNG·PDF·문구 txt `{items?: [id]}` → 202 JobView(kind promo, exporting) |
| GET / PUT | /api/events/{id}/promo/banner/order | OrderSheet → OrderView(메일 본문 미리보기·안내 줄·6-6 검사) |
| POST | /api/events/{id}/promo/banner/order/export | 지시서 PDF·메일 본문 txt·붙임 zip → OrderView. '준비' 품목은 '의뢰'로, 일정 banner_order '진행 중' |
| GET | /api/events/{id}/promo/banner | PromoView(현수막) — 공용 라우터가 같은 경로를 내면 그쪽이 이 함수를 불러도 된다 |
| POST | /api/events/{id}/promo/banner/items/{item}/ai | 이 품목만 AI 시안 `{count?, names_confirmed?}` → 202 JobView(kind promo). 포스터 입력(행사 성격)을 쓰고, 끝난 첫 시안을 품목에 고정(통합) |
| PUT | /api/events/{id}/promo/banner/items/{item}/variant | 품목 시안 고정 바꾸기·풀기 `{vid 또는 null}` → PromoView(통합) |
| GET | /api/events/{id}/promo/banner/files/{name}?inline=1 | 출력 파일(PDF·PNG만 inline, 그 밖은 첨부 + CSP sandbox)(통합) |
| GET | /api/events/{id}/promo/banner/thumbs/{vid}.png | 품목 AI 시안 썸네일(통합) |
"""
from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.checks import promo as cp
from app.contracts import (
    VENDOR_CHECKS, BannerInputs, BannerStatus, JobView, OrderSheet, PromoFormatResult, PromoView,
)
from app.docs.store import artifact_lock, mark_tasks_in_progress
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.modules import registry
from app.printing.fonts import FontNotFound
from app.printing.html_pdf import PrintError
from app.promo import banner as bn
from app.promo import formats as pf
from app.promo import order as po
from app.promo import store as ps

router = APIRouter(prefix="/api", tags=["promo-banner"])
log = logging.getLogger(__name__)
MODULE = bn.MODULE


class StatusBody(BaseModel):
    status: BannerStatus
    vendor_checks: dict[str, bool] | None = None


class RenderBody(BaseModel):
    items: list[str] | None = None            # 비면 시안 품목 전부


class PresetsView(BaseModel):
    presets: list[dict] = Field(default_factory=list)
    mounts: list[str] = Field(default_factory=lambda: list(bn.MOUNTS))
    finishing: list[str] = Field(default_factory=lambda: list(bn.FINISHING))
    stands: list[str] = Field(default_factory=lambda: list(bn.STANDS))
    statuses: list[str] = Field(default_factory=lambda: list(bn.STATUSES))
    vendor_checks: list[str] = Field(default_factory=lambda: list(VENDOR_CHECKS))
    draft_kinds: list[str] = Field(default_factory=list)


def _validation_message(e: ValidationError) -> str:
    parts = [f"{'.'.join(str(x) for x in err.get('loc', ())) or '입력'}: {err.get('msg', '')}" for err in e.errors()[:5]]
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except ps.PromoNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", _validation_message(e)) from e
    except (bn.BannerError, ValueError) as e:
        raise ApiError(422, "invalid", str(e)) from e
    except FontNotFound as e:
        raise ApiError(422, "invalid", str(e)) from e


def _open(request: Request, event_id: str):
    registry.require_enabled(MODULE)
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def _browser(request: Request):
    return getattr(request.app.state, "promo_browser", None)     # 시험이 넣는다


def _mark(store, event_id: str, keys: list[str]) -> None:
    try:
        mark_tasks_in_progress(store, event_id, MODULE, keys_only=keys)
    except Exception:   # 일정 쪽 실패로 저장을 실패로 만들지 않는다
        log.warning("일정 업무 '진행 중' 올리기 실패(%s/%s)", event_id, keys, exc_info=True)


# ---- 화면 응답 ------------------------------------------------------------------------------

def format_results(folder: Path, meta, inputs: BannerInputs) -> list[PromoFormatResult]:
    """지금 품목의 마지막 판형 결과(formats/<item_fid>.<글꼴>.json)."""
    want = {pf.item_format_id(it) for it in inputs.items if bn.is_draft_kind(it.kind)}
    base = ps.artifact_dir(folder, MODULE)
    got: dict[str, PromoFormatResult] = {}
    for rel in (meta.format_results if meta else []):
        try:
            r = PromoFormatResult.model_validate_json((base / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if r.format_id in want:
            got[r.format_id] = r
    order = [pf.item_format_id(it) for it in inputs.items]
    return [got[f] for f in order if f in got]


def build_view(request: Request | None, event, folder: Path, settings) -> PromoView:
    inputs: BannerInputs = ps.read_inputs(folder, MODULE)   # type: ignore[assignment]
    meta = ps.read_meta(folder, MODULE)
    formats = format_results(folder, meta, inputs)
    findings = bn.module_findings(event, folder, settings)
    labels = {pf.item_format_id(it): (n, it) for n, it in enumerate(inputs.items, 1)}
    for r in formats:
        n, it = labels[r.format_id]
        findings += cp.issue_findings(r.issues, prefix=f"{n}번 품목({it.kind}) {bn.size_label(it)}")
    job = get_manager(request).running(event.id, MODULE) if request is not None else None
    flags = ps.card_flags(folder, MODULE)
    from app import changes as ch   # 바뀜 항목 — 행사 화면 카드와 같은 판정(changes/promo.py)
    changes = ch.changes(event, folder, MODULE)
    return PromoView(
        module=MODULE, inputs=inputs.model_dump(mode="json"), variants=list(meta.variants) if meta else [],
        chosen_variant=meta.chosen_variant if meta else None, current_sha256=None,
        user_edited=bool(flags.get("user_edited")), has_newer_generation=bool(flags.get("has_newer_generation")),
        formats=formats, files=_existing_files(folder, meta), findings=findings,
        changes=changes, running_job=job)


def _existing_files(folder: Path, meta) -> list:
    """출력 기록 중 실제로 남은 파일만(행사 뒤 삭제·손으로 지운 파일은 화면에서 뺀다)."""
    if meta is None:
        return []
    have = set(ps.list_exports(folder, MODULE))
    return [e for e in meta.promo_exports if e.file in have]


@router.get("/promo/banner/presets", response_model=PresetsView)
def get_presets() -> PresetsView:
    registry.require_enabled(MODULE)
    from app.contracts import BANNER_DRAFT_KINDS
    return PresetsView(presets=bn.presets(), draft_kinds=list(BANNER_DRAFT_KINDS))


@router.get("/events/{event_id}/promo/banner", response_model=PromoView)
def get_view(request: Request, event_id: str) -> PromoView:
    _, settings, event, folder = _open(request, event_id)
    return _guard(build_view, request, event, folder, settings)


# ---- 품목표 ---------------------------------------------------------------------------------

@router.put("/events/{event_id}/promo/banner/items", response_model=PromoView)
def put_items(request: Request, event_id: str, body: dict = Body(...)) -> PromoView:
    store, settings, event, folder = _open(request, event_id)
    incoming = _guard(BannerInputs.model_validate, body)
    with artifact_lock(event.id, MODULE):
        disk: BannerInputs = _guard(ps.read_inputs, folder, MODULE, True)
        merged = _guard(bn.merge_for_save, disk, incoming)
        ps.write_inputs(folder, MODULE, merged)
    if merged.items:
        _mark(store, event.id, ["banner_items"])
    return _guard(build_view, request, event, folder, settings)


@router.put("/events/{event_id}/promo/banner/items/{item_id}/status", response_model=PromoView)
def put_status(request: Request, event_id: str, item_id: str, body: StatusBody) -> PromoView:
    _, settings, event, folder = _open(request, event_id)
    with artifact_lock(event.id, MODULE):
        disk: BannerInputs = _guard(ps.read_inputs, folder, MODULE, True)
        new, _ = _guard(bn.set_status, disk, item_id, body.status, body.vendor_checks)
        ps.write_inputs(folder, MODULE, new)
    return _guard(build_view, request, event, folder, settings)


@router.get("/events/{event_id}/promo/banner/items/{item_id}/review", response_model=bn.BannerReview)
def get_review(request: Request, event_id: str, item_id: str) -> bn.BannerReview:
    _, settings, event, folder = _open(request, event_id)
    return _guard(bn.review, event, folder, item_id, settings)


@router.post("/events/{event_id}/promo/banner/items/render", response_model=JobView, status_code=202)
async def post_render(request: Request, event_id: str, body: RenderBody | None = Body(None)) -> JobView:
    _, settings, event, folder = await asyncio.to_thread(_open, request, event_id)
    body = body or RenderBody()
    inputs: BannerInputs = await asyncio.to_thread(_guard, ps.read_inputs, folder, MODULE, True)
    targets = _guard(bn.draft_items, inputs, body.items)
    if not targets:
        raise ApiError(422, "invalid", "시안을 만들 품목이 없습니다(가로·세로 현수막·X배너·가로등 배너·입간판).")
    browser = _browser(request)

    async def run(job):
        from app.printing import fonts as pfonts
        from app.promo import render as R
        try:
            font = await asyncio.to_thread(lambda: R.RenderFont.of(pfonts.resolve_vendor(settings)))
        except FontNotFound as e:
            raise PrintError(str(e)) from e
        snap = await asyncio.to_thread(ps.take_snapshot, event, folder, MODULE)
        cancel = threading.Event()
        with R.temp_dir("uou_banner_") as tmp:
            try:
                results = await R.run_cancellable(bn.render_items, event, folder, settings, targets, Path(tmp),
                                                  browser=browser, cancel=cancel, font=font)
            except (bn.BannerError, ValueError) as e:
                raise PrintError(str(e)) from e

            def commit():
                with artifact_lock(event.id, MODULE):
                    return bn.commit_renders(event, folder, results, snap, font.sha256)
            meta = await R.commit_in_thread(commit)
        return {"files": [e.file for e in meta.promo_exports[-3 * len(results):]], "counts": meta.finding_counts}

    try:
        return get_manager(request).submit(event_id, MODULE, run, provider=None, kind="promo",
                                           initial_state="exporting", step="현수막 시안 출력 중")
    except JobConflict as e:
        raise conflict_error(e) from e


# ---- 발주 지시서 -----------------------------------------------------------------------------

@router.get("/events/{event_id}/promo/banner/order", response_model=po.OrderView)
def get_order(request: Request, event_id: str) -> po.OrderView:
    _, settings, event, folder = _open(request, event_id)
    return _guard(po.view, event, folder, settings)


@router.put("/events/{event_id}/promo/banner/order", response_model=po.OrderView)
def put_order(request: Request, event_id: str, body: dict = Body(...)) -> po.OrderView:
    _, settings, event, folder = _open(request, event_id)
    order = _guard(OrderSheet.model_validate, body)
    with artifact_lock(event.id, MODULE):
        bn.write_order(folder, order)
    return _guard(po.view, event, folder, settings)


@router.post("/events/{event_id}/promo/banner/order/export", response_model=po.OrderView)
async def post_order_export(request: Request, event_id: str) -> po.OrderView:
    store, settings, event, folder = await asyncio.to_thread(_open, request, event_id)
    browser = _browser(request)
    if get_manager(request).running(event.id, MODULE) is not None:
        raise ApiError(409, "job", "현수막 시안을 출력하는 중입니다. 끝난 뒤 지시서를 내보내세요.")

    def work():
        with po.temp_dir() as tmp:
            try:
                out = po.render_order(event, folder, settings, Path(tmp), browser=browser)
            except FontNotFound as e:
                raise ApiError(422, "invalid", str(e)) from e
            except PrintError as e:
                raise ApiError(500, "export", str(e)) from e
            with artifact_lock(event.id, MODULE):
                po.commit_order(folder, out, from_sha=po.order_sha(folder))
                inputs: BannerInputs = ps.read_inputs(folder, MODULE, strict=True)   # type: ignore[assignment]
                inputs, changed = bn.mark_requested(inputs)
                if changed:
                    ps.write_inputs(folder, MODULE, inputs)
        v = po.view(event, folder, settings, changed=changed)
        v.findings = [*out.findings, *v.findings]
        return v

    v = await asyncio.to_thread(_guard, work)
    await asyncio.to_thread(_mark, store, event.id, ["banner_order"])
    return v


# ---- 품목 AI 시안·고정(통합 — 7-2 'formats/{fid}/ai'의 현수막 몫, 질문 4·9) ----------------------------------

class ItemAiBody(BaseModel):
    count: int | None = Field(default=1, ge=1, le=4)
    names_confirmed: bool = False


class ItemVariantBody(BaseModel):
    vid: str | None = None


@router.post("/events/{event_id}/promo/banner/items/{item_id}/ai", response_model=JobView, status_code=202)
async def post_item_ai(request: Request, event_id: str, item_id: str, body: ItemAiBody | None = Body(None)):
    """이 품목 치수로 AI 시안을 쓴다. 행사 성격·문구는 포스터 입력(outputs/poster/inputs.json)을 쓴다(포스터가 없을 때
    '띠 골격에 AI가 따로 쓴다', 1-1 4번). 끝난 첫 시안을 품목에 고정한다."""
    from app.promo import generate as gen
    from app.promo import poster_api
    body = body or ItemAiBody()
    _, settings, event, folder = await asyncio.to_thread(_open, request, event_id)
    inputs: BannerInputs = await asyncio.to_thread(_guard, ps.read_inputs, folder, MODULE, True)
    n, item = _guard(bn.find_item, inputs, item_id)
    if not bn.is_draft_kind(item.kind):
        raise ApiError(422, "invalid", f"{n}번 품목({item.kind})은 시안을 만들지 않는 품목입니다(지시서 행만).")
    poster_m = registry.get("poster")
    if poster_m is None or not registry.is_enabled(poster_m):
        # 행사 성격 한 줄·확인은 포스터 화면에서만 고친다 — 포스터가 열리지 않았으면 고칠 곳이 없는 422를 내지 않고
        # 여기서 까닭을 알린다(검토 2026-11-17)
        raise ApiError(409, "invalid", "품목 AI 시안은 포스터 화면의 '행사 성격 한 줄'을 씁니다. 포스터 화면이 열리지 "
                                       "않은 설정이라 쓸 수 없습니다 — 포스터 대표 시안 또는 학교 기본 띠로 [시안 출력]하세요.")
    fid = pf.item_format_id(item)
    fmt = _guard(pf.get_format, fid, settings.promo, inputs.items)
    poster_inputs = await asyncio.to_thread(poster_api.default_inputs, folder, "poster")
    try:
        prep = await asyncio.to_thread(poster_api._guard, gen.prepare, event, folder, MODULE, settings,
                                       mode="draft", count=body.count, names_confirmed=body.names_confirmed,
                                       inputs=poster_inputs, draft_format=fmt, pin_item=fid)
    except gen.PromoError as e:
        return poster_api._promo_error(e)
    return poster_api._submit(request, event_id, MODULE, prep)


@router.put("/events/{event_id}/promo/banner/items/{item_id}/variant", response_model=PromoView)
def put_item_variant(request: Request, event_id: str, item_id: str, body: ItemVariantBody) -> PromoView:
    _, settings, event, folder = _open(request, event_id)
    with artifact_lock(event.id, MODULE):
        inputs: BannerInputs = _guard(ps.read_inputs, folder, MODULE, True)
        _, item = _guard(bn.find_item, inputs, item_id)
        if body.vid is not None:
            meta = ps.read_meta(folder, MODULE)
            if meta is None or all(v.id != body.vid for v in meta.variants):
                raise ApiError(404, "not_found", "시안을 찾을 수 없습니다.")
        _guard(bn.pin_item_variant, folder, pf.item_format_id(item), body.vid)
    return _guard(build_view, request, event, folder, settings)


# ---- 파일·썸네일(통합 — 포스터와 같은 응답 규칙, 질문 33) -----------------------------------------------------

@router.get("/events/{event_id}/promo/banner/files/{name}")
def get_file(request: Request, event_id: str, name: str, inline: bool = Query(False)) -> FileResponse:
    from app.promo.poster_api import file_response
    _, _, _, folder = _open(request, event_id)
    return file_response(_guard(bn.resolve_export, folder, name), inline)


@router.get("/events/{event_id}/promo/banner/thumbs/{vid}.png")
def get_thumb(request: Request, event_id: str, vid: str) -> FileResponse:
    from app.promo.poster_api import thumb_response
    _, _, _, folder = _open(request, event_id)
    return thumb_response(_guard(ps.thumb_path, folder, MODULE, vid))
