"""양식 묶음 API(docs/stage2-design.md 7-2). main.py 등록은 통합 단계가 한다:

    from app.bundles import api as bundles_api
    app.include_router(bundles_api.router)

인증·Sec-Fetch-Site 규칙은 main.py 미들웨어가 /api 전체에 건다(업로드도 같음).
"""
from __future__ import annotations

from urllib.parse import quote

import anyio
from fastapi import APIRouter, Request, Response
from starlette.datastructures import UploadFile

from app.api.deps import ApiError, config_dir, load_settings
from app.bundles import skeleton as skeleton_mod
from app.bundles.models import (BundleCreate, BundleDetail, BundleUpdate, ImportResult, KindUploadResult,
                                SkeletonView, TextBody)
from app.bundles.store import TEMPLATE_MAX_BYTES, ZIP_MAX_BYTES, BundleError, BundleStore
from app.contracts import BundleView

router = APIRouter(prefix="/api/bundles", tags=["bundles"])

_MULTIPART_OVERHEAD = 64 * 1024   # 경계·머리글 몫


def _store(request: Request) -> BundleStore:
    s = load_settings(request)
    return BundleStore(config_dir(request), node_path=s.exporter.node_path)


def _err(e: BundleError) -> ApiError:
    return ApiError(e.status, e.code, e.message)


def _detail(store: BundleStore, bundle_id: str) -> BundleDetail:
    return BundleDetail(bundle=store.get(bundle_id), official=store.official(bundle_id), view=store.view(bundle_id))


async def _read_upload(request: Request, limit: int, label: str) -> tuple[bytes, str]:
    """multipart 요청에서 파일 하나(필드 이름 file)를 읽는다. 본문을 읽으면서 상한을 넘으면 413으로 끊는다."""
    cap = limit + _MULTIPART_OVERHEAD
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > cap:
        raise ApiError(413, "too_large", f"{label}이 {limit // (1024 * 1024)}MB를 넘습니다.")
    ctype = request.headers.get("content-type", "")
    if not ctype.startswith("multipart/form-data"):
        raise ApiError(422, "invalid", "파일을 multipart/form-data로 보내야 합니다.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > cap:
            raise ApiError(413, "too_large", f"{label}이 {limit // (1024 * 1024)}MB를 넘습니다.")

    # 다 읽은 본문을 다시 흘려 python-multipart로 푼다
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": bytes(body), "more_body": False}

    sub = Request(request.scope, receive)
    try:
        form = await sub.form(max_files=1, max_fields=5)
    except Exception as e:   # 깨진 multipart
        raise ApiError(422, "invalid", "올린 파일을 읽지 못했습니다.") from e
    try:
        up = form.get("file")
        if not isinstance(up, UploadFile):
            raise ApiError(422, "invalid", "올린 파일이 없습니다(필드 이름: file).")
        data = await up.read()
        name = up.filename or ""
    finally:
        await form.close()
    if len(data) > limit:
        raise ApiError(413, "too_large", f"{label}이 {limit // (1024 * 1024)}MB를 넘습니다.")
    return data, name


# ---- 목록·만들기 ----------------------------------------------------------------

@router.get("", response_model=list[BundleView])
def list_bundles(request: Request) -> list[BundleView]:
    try:
        return _store(request).list()
    except BundleError as e:
        raise _err(e) from e


@router.post("", response_model=BundleDetail, status_code=201)
def create_bundle(body: BundleCreate, request: Request) -> BundleDetail:
    store = _store(request)
    try:
        b = store.create(body.name, body.from_)
        return _detail(store, b.id)
    except BundleError as e:
        raise _err(e) from e


@router.post("/import", response_model=ImportResult, status_code=201)
async def import_bundle(request: Request) -> ImportResult:
    data, _ = await _read_upload(request, ZIP_MAX_BYTES, "묶음 zip")
    store = _store(request)
    try:
        b, warnings = store.import_zip(data)
        return ImportResult(view=store.view(b.id), warnings=warnings)
    except BundleError as e:
        raise _err(e) from e


# ---- 묶음 하나 ------------------------------------------------------------------

@router.get("/{bundle_id}", response_model=BundleDetail)
def get_bundle(bundle_id: str, request: Request) -> BundleDetail:
    try:
        return _detail(_store(request), bundle_id)
    except BundleError as e:
        raise _err(e) from e


@router.put("/{bundle_id}", response_model=BundleDetail)
def update_bundle(bundle_id: str, body: BundleUpdate, request: Request) -> BundleDetail:
    store = _store(request)
    try:
        store.update(bundle_id, body)
        return _detail(store, bundle_id)
    except BundleError as e:
        raise _err(e) from e


@router.delete("/{bundle_id}", status_code=204)
def delete_bundle(bundle_id: str, request: Request) -> Response:
    try:
        _store(request).delete(bundle_id)
    except BundleError as e:
        raise _err(e) from e
    return Response(status_code=204)


@router.get("/{bundle_id}/export")
def export_bundle(bundle_id: str, request: Request) -> Response:
    store = _store(request)
    try:
        data = store.export_zip(bundle_id)
        name = store.get(bundle_id).name
    except BundleError as e:
        raise _err(e) from e
    fname = f"양식묶음_{name}.zip".replace("/", "_").replace("\\", "_")
    return Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename=\"bundle-{bundle_id}.zip\"; filename*=UTF-8''{quote(fname)}",
        "Cache-Control": "no-store",
    })


# ---- 견본 ----------------------------------------------------------------------

@router.put("/{bundle_id}/kinds/{module}", response_model=KindUploadResult)
async def put_kind(bundle_id: str, module: str, request: Request) -> KindUploadResult:
    store = _store(request)
    try:
        store.get(bundle_id)   # 없는 묶음이면 본문을 읽기 전에 404
        if store.is_builtin(bundle_id):
            raise BundleError(403, "forbidden", "내장 묶음은 고치거나 지울 수 없습니다. 복제한 뒤 고치세요.")
    except BundleError as e:
        raise _err(e) from e
    data, filename = await _read_upload(request, TEMPLATE_MAX_BYTES, "견본 파일")
    try:
        # 정제·kordoc 호출은 블로킹이라 스레드에서
        r = await anyio.to_thread.run_sync(lambda: store.put_kind(bundle_id, module, data, filename))
        return KindUploadResult(view=store.view(bundle_id), module_id=r.module_id, missing_roles=r.missing_roles,
                                warnings=r.warnings, dropped_files=r.dropped_files,
                                removed_elements=r.removed_elements)
    except BundleError as e:
        raise _err(e) from e


@router.delete("/{bundle_id}/kinds/{module}", response_model=BundleView)
def delete_kind(bundle_id: str, module: str, request: Request) -> BundleView:
    store = _store(request)
    try:
        store.delete_kind(bundle_id, module)
        return store.view(bundle_id)
    except BundleError as e:
        raise _err(e) from e


# ---- 추가 지침 ------------------------------------------------------------------

@router.get("/{bundle_id}/guide/{module}", response_model=TextBody)
def get_guide(bundle_id: str, module: str, request: Request) -> TextBody:
    try:
        return TextBody(text=_store(request).get_guide(bundle_id, module))
    except BundleError as e:
        raise _err(e) from e


@router.put("/{bundle_id}/guide/{module}", response_model=TextBody)
def put_guide(bundle_id: str, module: str, body: TextBody, request: Request) -> TextBody:
    store = _store(request)
    try:
        store.put_guide(bundle_id, module, body.text)
        return TextBody(text=store.get_guide(bundle_id, module))
    except BundleError as e:
        raise _err(e) from e


# ---- 골격 ----------------------------------------------------------------------

def _skeleton_view(store: BundleStore, bundle_id: str, module: str) -> SkeletonView:
    override = store.get_skeleton(bundle_id, module)
    default = skeleton_mod.default_skeleton(module) or ""
    return SkeletonView(module_id=module, text=override if override is not None else default, default=default,
                        overridden=override is not None, locked_reason=skeleton_mod.locked_reason(module))


@router.get("/{bundle_id}/skeleton/{module}", response_model=SkeletonView)
def get_skeleton(bundle_id: str, module: str, request: Request) -> SkeletonView:
    try:
        return _skeleton_view(_store(request), bundle_id, module)
    except BundleError as e:
        raise _err(e) from e


@router.put("/{bundle_id}/skeleton/{module}", response_model=SkeletonView)
def put_skeleton(bundle_id: str, module: str, body: TextBody, request: Request) -> SkeletonView:
    store = _store(request)
    try:
        store.put_skeleton(bundle_id, module, body.text)
        return _skeleton_view(store, bundle_id, module)
    except BundleError as e:
        raise _err(e) from e


@router.delete("/{bundle_id}/skeleton/{module}", response_model=SkeletonView)
def delete_skeleton(bundle_id: str, module: str, request: Request) -> SkeletonView:
    store = _store(request)
    try:
        store.delete_skeleton(bundle_id, module)
        return _skeleton_view(store, bundle_id, module)
    except BundleError as e:
        raise _err(e) from e
