"""영수증 인식 API(docs/stage6-design.md 7-2 — 영수증 갈래 몫). main.py 등록은 통합 갈래가 한다.

경로는 모두 `/api/events/{id}/accounting/receipts/…`로 모듈 이름을 글자로 박았으므로, 통합 때 이 라우터를 공통 회계
라우터(`/accounting/{module}/…`)와 SPA 경로보다 **먼저** include_router한다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/accounting/receipts | AccountingView(module receipts, records = ReceiptRecord 목록, 지적) |
| POST | /api/events/{id}/accounting/receipts/files | multipart: kind(증빙 종류, 기본 other_receipt = 영수증류), files(원본 여러 장), recog_<n>(n번째 원본의 인식용 파생본 JPEG) → {records, same_file} |
| GET | /api/events/{id}/accounting/receipts/files/{rc_id} | 원본(inline, S13). ?recog=1이면 인식용 파생본(확인 화면 — HEIC 원본은 브라우저가 못 그림) |
| POST | /api/events/{id}/accounting/receipts/recognize | {ids} → 202 JobView(kind accounting, 온프레미스 공급자 줄). 외부 공급자·공급자 없음이면 시작 전 409 provider |
| PUT | /api/events/{id}/accounting/receipts/records/{rc_id} | ReceiptUpdate(확정 값·종류·개인카드·제외·다시 열기) → ReceiptRecord |
| GET | /api/events/{id}/accounting/receipts/originals | 원본이 남아 있는 기록(+ 기록 없는 receipts/ 파일) 목록 — OriginalItem |
| POST | /api/events/{id}/accounting/receipts/originals/delete | {ids, confirm: true} → 원본 실제 삭제 + 삭제 기록 → {deleted} |

영수증·증빙 원본은 회계 기록이라 개인정보 전체 삭제에 들지 않고, 사람이 이 경로로 지울 때까지 남는다(2-7).

모듈이 열리지 않았으면(UOU_EVENT_HELPER_MODULES에 receipts 없음) 404 not_found. 응답은 Cache-Control: no-store.
인증과 Sec-Fetch-Site 규칙은 1단계 미들웨어 그대로다.
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.datastructures import UploadFile

from app.accounting import paths
from app.accounting import receipts as rc
from app.api.deps import SEOUL, ApiError
from app.api.events import _store
from app.contracts import AccountingView, JobView, ReceiptRecord, Settings
from app.docs.store import artifact_lock
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.llm import router as llm_router
from app.llm.base import ProviderConfig, ProviderError
from app.modules import registry

router = APIRouter(prefix="/api/events", tags=["receipts"])
BASE = "/{event_id}/accounting/receipts"
NO_STORE = {"Cache-Control": "no-store"}
_MULTIPART_OVERHEAD = 256 * 1024


class RecognizeRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class OriginalsDeleteRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    confirm: Literal[True]


class UploadResult(BaseModel):
    records: list[ReceiptRecord]
    same_file: list[str] = Field(default_factory=list)   # 같은 sha256이 이미 있어 새로 저장하지 않은 기록 id


def _now(request: Request) -> datetime:
    fn = getattr(request.app.state, "now", None)
    return fn() if fn is not None else datetime.now(SEOUL)


def _open(request: Request, event_id: str):
    registry.require_enabled(rc.MODULE, "영수증 인식 기능이 아직 열리지 않았습니다")
    store, settings = _store(request)
    event, name = store.get(event_id)
    return settings, event, store.root / name


def _err(e: rc.ReceiptError) -> ApiError:
    return ApiError(e.status, e.code, str(e))


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except rc.ReceiptError as e:
        raise _err(e) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", "입력값이 올바르지 않습니다.") from e


def _context(request: Request, settings: Settings, event, folder: Path) -> rc.CheckContext:
    """검사 문맥: 설정(기관 사업자번호·거래일 창)·공휴일."""
    return rc.build_context(settings, event, folder)


def build_view(request: Request, settings: Settings, event, folder: Path) -> AccountingView:
    data = rc.read_records(folder)
    rc.refresh(data, _context(request, settings, event, folder))   # 지적은 지금 값으로(쓰지 않음)
    raw = b""
    try:
        raw = paths.inputs_path(folder, rc.MODULE).read_bytes()
    except FileNotFoundError:
        pass
    return AccountingView(module="receipts", inputs={}, inputs_sha256=hashlib.sha256(raw).hexdigest(),
                          records=[r.model_dump(mode="json") for r in data.records],
                          findings=rc.view_findings(data))


@router.get(BASE, response_model=AccountingView)
def get_view(request: Request, response: Response, event_id: str) -> AccountingView:
    settings, event, folder = _open(request, event_id)
    response.headers.update(NO_STORE)
    return _guard(build_view, request, settings, event, folder)


# ---- 올리기 -------------------------------------------------------------------------------

async def _read_uploads(request: Request) -> tuple[str, list[rc.Upload]]:
    """multipart 읽기(3단계 printing/api._read_form 방식): Content-Length 선검사, 스트림 누적 상한, 파일 수 상한."""
    length = request.headers.get("content-length")
    cap = rc.REQUEST_LIMIT + _MULTIPART_OVERHEAD
    if length and length.isdigit() and int(length) > cap:
        raise ApiError(413, "too_large", "한 번에 올리는 파일이 너무 큽니다 — 나눠서 올리세요.")
    ctype = request.headers.get("content-type", "")
    if not ctype.startswith("multipart/form-data"):
        raise ApiError(422, "invalid", "multipart/form-data로 보내야 합니다.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > cap:
            raise ApiError(413, "too_large", "한 번에 올리는 파일이 너무 큽니다 — 나눠서 올리세요.")
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": bytes(body), "more_body": False}

    sub = Request(request.scope, receive)
    try:
        form = await sub.form(max_files=rc.MAX_FILES * 2 + 1, max_fields=8)
    except Exception as e:
        raise ApiError(422, "invalid", "올린 내용을 읽지 못했습니다(파일 수가 너무 많거나 형식이 다릅니다).") from e
    kind = "other_receipt"
    originals: list[rc.Upload] = []
    recogs: dict[int, bytes] = {}
    try:
        for key, value in form.multi_items():
            if key == "kind" and isinstance(value, str):
                kind = value.strip() or kind
            elif key == "files" and isinstance(value, UploadFile):
                data = await value.read(rc.FILE_LIMIT + 1)
                # 원래 파일 이름은 확장자만 쓰고 버린다(S13)
                originals.append(rc.Upload(data=data, ext=Path(value.filename or "").suffix.lower()))
            elif key.startswith("recog_") and isinstance(value, UploadFile):
                idx = key.removeprefix("recog_")
                if not idx.isdigit():
                    raise ApiError(422, "invalid", "인식용 파생본 칸 이름은 recog_<번호>입니다.")
                recogs[int(idx)] = await value.read(rc.RECOG_LIMIT + 1)
    finally:
        await form.close()
    for i, data in recogs.items():
        if i >= len(originals):
            raise ApiError(422, "invalid", "짝이 되는 원본이 없는 인식용 파생본이 있습니다.")
        originals[i].recog = data
    return kind, originals


@router.post(BASE + "/files", response_model=UploadResult)
async def post_files(request: Request, response: Response, event_id: str) -> UploadResult:
    settings, event, folder = await asyncio.to_thread(_open, request, event_id)
    kind, items = await _read_uploads(request)
    now = _now(request)

    def save():
        with artifact_lock(event.id, rc.MODULE):
            out = rc.add_uploads(folder, items, kind, now=now)
            data = rc.read_records(folder)
            rc.refresh(data, _context(request, settings, event, folder))
            rc.write_records(folder, data)
            ids = {r.id for r in out.records}
            return UploadResult(records=[r for r in data.records if r.id in ids], same_file=out.same_file)

    response.headers.update(NO_STORE)
    return await asyncio.to_thread(_guard, save)


@router.get(BASE + "/files/{rc_id}")
def get_file(request: Request, event_id: str, rc_id: str, recog: bool = Query(False)) -> FileResponse:
    _, _, folder = _open(request, event_id)
    path, media = _guard(rc.file_for_download, folder, rc_id, recog=recog)
    headers = {"X-Content-Type-Options": "nosniff", **NO_STORE}
    return FileResponse(path, media_type=media, filename=path.name, content_disposition_type="inline",
                        headers=headers)


# ---- 사람 확인 -------------------------------------------------------------------------------

@router.put(BASE + "/records/{rc_id}", response_model=ReceiptRecord)
def put_record(request: Request, response: Response, event_id: str, rc_id: str,
               body: rc.ReceiptUpdate = Body(...)) -> ReceiptRecord:
    settings, event, folder = _open(request, event_id)
    ctx = _context(request, settings, event, folder)
    response.headers.update(NO_STORE)
    with artifact_lock(event.id, rc.MODULE):
        return _guard(rc.update_record, folder, rc_id, body, ctx)


# ---- 인식 -------------------------------------------------------------------------------------

def _onprem_provider(settings: Settings) -> ProviderConfig:
    """영수증 인식 공급자. 외부(학외)·이미지를 못 보내는 공급자면 작업을 시작하기 전에 막는다(S9, 질문 24).
    router.resolve가 onprem_only로 외부를 거부하고, 여기서 locality·종류를 한 번 더 본다."""
    try:
        config = llm_router.resolve(settings, rc.MODULE)
    except ProviderError as e:
        raise ApiError(409, "provider", f"{e} — 칸은 직접 넣을 수 있습니다.") from e
    if config.locality != "onprem" or config.kind != "openai_compat":
        raise ApiError(409, "provider", "영수증 인식은 온프레미스(학내) OpenAI 호환 공급자로만 합니다. 설정에서 영수증 인식 모듈의 "
                                        "공급자를 온프레미스로 지정하거나 칸을 직접 넣으세요.")
    return config


@router.post(BASE + "/recognize", response_model=JobView, status_code=202)
async def post_recognize(request: Request, event_id: str, body: RecognizeRequest = Body(...)) -> JobView:
    settings, event, folder = await asyncio.to_thread(_open, request, event_id)
    config = _onprem_provider(settings)
    ids = await asyncio.to_thread(_guard, rc.recognizable_ids, folder, body.ids)
    ctx = await asyncio.to_thread(_context, request, settings, event, folder)
    manager = get_manager(request)
    queue = manager.queue

    async def run(job):
        return await rc.run_recognition(settings, folder, event.id, ids, ctx, job, queue=queue,
                                        lock=lambda: artifact_lock(event.id, rc.MODULE))

    try:
        return manager.submit(event_id, rc.MODULE, run, provider=config, kind="accounting",
                              initial_state="drafting", step="영수증 인식 대기", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


# ---- 원본 지우기(사람 확인 뒤) -----------------------------------------------------------------

@router.get(BASE + "/originals", response_model=list[rc.OriginalItem])
def get_originals(request: Request, response: Response, event_id: str) -> list[rc.OriginalItem]:
    _, _, folder = _open(request, event_id)
    response.headers.update(NO_STORE)
    return _guard(rc.originals, _guard(rc.read_records, folder), folder)


@router.post(BASE + "/originals/delete")
def post_originals_delete(request: Request, response: Response, event_id: str,
                          body: OriginalsDeleteRequest = Body(...)) -> dict:
    settings, event, folder = _open(request, event_id)
    response.headers.update(NO_STORE)
    with artifact_lock(event.id, rc.MODULE):
        n = _guard(rc.delete_originals, folder, body.ids, now=_now(request), department=settings.profile.department)
    return {"deleted": n}
