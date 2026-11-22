"""문서 화면 편집기(rhwp) 경로 — 편집본 HWPX 열기·저장·계속 쓰기·초안으로 다시 시작(docs/hwpx-edit-design.md).

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/docs/{module}/editor/file?source=auto\\|draft | 편집기에 띄울 HWPX. auto: 편집본이 있으면 편집본, 없으면 초안 MD로 만든 HWPX. 머리 X-Doc-Source(edited\\|draft)·X-Doc-Sha·X-From-Md-Sha |
| PUT | /api/events/{id}/docs/{module}/editor/file?base=&from_md= | 편집본 저장(본문=HWPX 바이트). base는 연 편집본 해시(처음이면 비움) — 다르면 409 doc_conflict. 다시 읽어 검사한 DocView |
| POST | /api/events/{id}/docs/{module}/editor/keep | {base_sha256} 초안이 바뀌었다는 알림 끄기(편집본 계속 쓰기) → DocView |
| POST | /api/events/{id}/docs/{module}/editor/discard | {base_sha256} 편집본을 보관함(edited_old/)으로 치우고 AI 초안으로 다시 시작 → DocView |

초안 HWPX는 내보내기와 같은 옵션(묶음 견본·두문·글꼴)으로 kordoc이 만든다(남은 〔…〕 표시가 있어도 만든다 —
편집기에서 채우게). 만든 파일은 초안 해시 + 생성 옵션(묶음·두문·글꼴·견본·사진) 키별로 editor_cache/에 둔다.
"""
from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.api.deps import ApiError
from app.contracts import DocView
from app.docs import api as docs_api
from app.docs import hwpx_edit as he
from app.docs import store as ds

router = APIRouter(prefix="/api/events", tags=["docs-editor"])
log = logging.getLogger(__name__)

HWPX_MEDIA = "application/hwp+zip"


class EditorBase(BaseModel):
    base_sha256: str | None = None


def _ctx(request: Request, event_id: str, module_id: str):
    from app.pipeline import api as pipeline_api
    return pipeline_api._context(request, event_id, module_id)


def _file_sha(p: Path | None) -> str:
    if p is None:
        return ""
    try:
        return ds.sha256_bytes(Path(p).read_bytes())
    except OSError:
        return ""


def _draft_key(ctx, md_sha: str, opts) -> str:
    """편집 시작용 HWPX 캐시 키: 초안 해시 + 만든 HWPX를 바꾸는 모든 값(묶음 id·해시, 두문, 글꼴·합계 행,
    견본 파일 해시, 사진 폴더 지문). 설정·묶음·사진이 바뀌면 옛 캐시를 띄우지 않고 새로 만든다."""
    official = opts.official.model_dump_json() if opts.official is not None else ""
    return he.draft_cache_key(
        md_sha, ctx.bundle.id, ctx.bundle.sha256 or "", official, str(opts.font), str(opts.total_row),
        str(opts.doc_kind or ""), _file_sha(opts.template), he.files_fingerprint(opts.image_dir))


def _draft_hwpx(request: Request, event_id: str, module_id: str) -> tuple[Path, str]:
    """초안 MD → 편집 시작용 HWPX(캐시). (경로, 초안 해시). 초안이 없으면 404."""
    from app.exporter import ExporterError, export_document
    from app.exporter.markdown import ExportPrepError
    from app.pipeline import export as export_mod

    _, ctx = _ctx(request, event_id, module_id)
    disk = ds.read_part(ctx.folder, module_id, ds.MAIN)
    if disk.sha256 is None or not disk.text.strip():
        raise ApiError(404, "not_found", "아직 문서가 없습니다 — 먼저 [만들기]를 누르세요")
    opts = export_mod.export_options(ctx, ds.MAIN, "draft", ["hwpx"])
    key = _draft_key(ctx, disk.sha256, opts)
    hit = he.cached_draft(ctx.folder, module_id, key)
    if hit is not None:
        return hit, disk.sha256
    with tempfile.TemporaryDirectory(prefix="hwpx-draft-") as tmp:
        opts.plaintext = False
        opts.allow_markers = True
        try:
            res = export_document(disk.text, Path(tmp), opts, node_path=ctx.settings.exporter.node_path)
        except ExportPrepError as e:
            raise ApiError(422, "exporter", str(e)) from e
        except ExporterError as e:
            raise ApiError(503, "exporter", f"한글 파일을 만들지 못했습니다 — {e}") from e
        main = next((f.path for f in res.files if f.format == "hwpx" and f.role == "main"), None)
        if main is None:
            raise ApiError(503, "exporter", "한글 파일을 만들지 못했습니다")
        return he.store_draft(ctx.folder, module_id, key, main), disk.sha256


def _headers(source: str, sha: str, from_md: str | None) -> dict[str, str]:
    return {"X-Doc-Source": source, "X-Doc-Sha": sha, "X-From-Md-Sha": from_md or "",
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Access-Control-Expose-Headers": "X-Doc-Source, X-Doc-Sha, X-From-Md-Sha"}


@router.get("/{event_id}/docs/{module_id}/editor/file")
def get_editor_file(request: Request, event_id: str, module_id: str,
                    source: str = Query("auto")) -> FileResponse:
    if source not in ("auto", "draft"):
        raise ApiError(422, "invalid", f"알 수 없는 source: {source}")
    _, _, folder = docs_api._open(request, event_id, module_id)
    if source == "auto":
        ed = he.read_edited(folder, module_id)
        if ed is not None:
            return FileResponse(ed.hwpx, media_type=HWPX_MEDIA,
                                headers=_headers("edited", ed.state.sha256, ed.state.from_md_sha256))
    path, md_sha = _draft_hwpx(request, event_id, module_id)
    return FileResponse(path, media_type=HWPX_MEDIA, headers=_headers("draft", md_sha, md_sha))


def _reread(request: Request, data: bytes) -> str:
    """편집본 HWPX → MD(kordoc). 검사·평문용."""
    from app.api.deps import load_settings
    from app.importer import convert
    reader = convert.KordocReader(load_settings(request).exporter.node_path)
    with tempfile.TemporaryDirectory(prefix="hwpx-read-") as tmp:
        src = Path(tmp) / "edited.hwpx"
        src.write_bytes(data)
        try:
            text = reader(src, Path(tmp) / "edited.md")
        except convert.ToolMissing as e:
            raise ApiError(503, "exporter", str(e)) from e
        except convert.ConvertFailed as e:
            raise ApiError(422, "invalid", "저장한 한글 파일을 다시 읽지 못했습니다 — 편집기에서 다시 저장해 보세요"
                           f" ({str(e)[:120]})") from e
    return convert._unescape_kordoc(text)


@router.put("/{event_id}/docs/{module_id}/editor/file", response_model=DocView)
async def put_editor_file(request: Request, event_id: str, module_id: str,
                          base: str | None = Query(None), from_md: str | None = Query(None)) -> DocView:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > he.MAX_HWPX_BYTES:
        raise ApiError(413, "too_large", "파일이 너무 큽니다")
    data = await request.body()
    _, event, folder = docs_api._open(request, event_id, module_id)
    try:
        he.check_hwpx(data)
    except he.HwpxInvalid as e:
        raise ApiError(e.status, "invalid", str(e)) from e
    md = await asyncio.to_thread(_reread, request, data)

    def save():
        try:
            he.save_edited(folder, module_id, data, base_sha256=base or None,
                           from_md_sha256=from_md or ds.current_sha(folder, module_id, ds.MAIN), markdown=md)
        except ds.DocConflict as e:
            raise ApiError(409, "doc_conflict", str(e)) from e
        except he.HwpxInvalid as e:
            raise ApiError(e.status, "invalid", str(e)) from e
        return docs_api.build_view(request, event, folder, module_id)

    return await asyncio.to_thread(save)


@router.post("/{event_id}/docs/{module_id}/editor/keep", response_model=DocView)
def keep(request: Request, event_id: str, module_id: str, body: EditorBase | None = Body(None)) -> DocView:
    _, event, folder = docs_api._open(request, event_id, module_id)
    docs_api._guard(he.keep_edited, folder, module_id, body.base_sha256 if body else None)
    return docs_api._guard(docs_api.build_view, request, event, folder, module_id)


@router.post("/{event_id}/docs/{module_id}/editor/discard", response_model=DocView)
def discard(request: Request, event_id: str, module_id: str, body: EditorBase | None = Body(None)) -> DocView:
    _, event, folder = docs_api._open(request, event_id, module_id)
    docs_api._guard(he.discard_edited, folder, module_id, body.base_sha256 if body else None)
    return docs_api._guard(docs_api.build_view, request, event, folder, module_id)
