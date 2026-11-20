"""참석자 페이지 공통 API(docs/stage5-design.md 7-2) — 전자서명(esign)·만족도(survey)의 공통 경로. 통합 갈래가 만들었다.

main.py 등록 순서(모두 SPA 폴백보다 먼저):
  attendee_pages(설정) → recruit_api(모집 고정 경로) → esign_api(전자서명 고정 경로) → survey_api(만족도 고정 경로)
  → 이 라우터(`/pages/{module}…`). 고정 경로가 먼저라 `/pages/esign/pull`은 esign_api가, `/pages/recruit_page/…`는
  recruit_api가 받는다. 이 라우터는 module이 esign·survey가 아니면 404다.

| 메서드 | 경로(/api/events/{id}/…) | 하는 일 |
|---|---|---|
| GET  | pages/{module}                     | AttendeePageView(네트워크 호출 없음) |
| GET  | pages/{module}/inputs              | {inputs, sha256, saved}. 저장 전이면 제안값(만족도 기본 7문항) |
| PUT  | pages/{module}/inputs              | {inputs, base_sha256} → 같은 모양. 다르면 409 conflict. 서버 칸·전자서명 evidence·link_version은 덮지 않음 |
| POST | pages/{module}/publish             | 관문(409 page_gate) → ping 판(409 webapp_version) → op=config → AttendeePageView |
| PUT  | pages/{module}/status              | {status}: draft·test·open → op=config, closed → op=close(판 무관) |
| POST | pages/{module}/rotate              | {access?} 공개 토큰 교체(prev 24시간) 또는 {link_version:true} 개인 링크 판 올리기(전자서명) |
| GET  | pages/{module}/count               | [새로 보기] op=count(+기한 만료 기록 옮기기) → AttendeePageView |
| POST | pages/{module}/purge-remote        | {rids} 또는 {all, confirm:"DELETE <page id>"} → op=purge, remote:webapp 기록. 미설정이면 '해당 없음' |
| POST | pages/survey/pull                  | 만족도 응답 가져오기 → 202 JobView(kind attendee_page). 결과 GET pages/survey/pull/{job_id} |
| GET  | pages/survey/pull/{job_id}         | SurveyPullResult |
| GET  | pages/{module}/qr/{access}.{svg,png,pdf} | 공개 주소 QR(4단계 promo/qr.py). pdf는 전자서명 sign의 접수대 A4 |

전자서명 가져오기는 esign_api의 POST pages/esign/pull(대조까지)이 맡는다.
"""
from __future__ import annotations

import asyncio
import io
from typing import Literal

from fastapi import APIRouter, Body, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.attendee import config as page_config
from app.attendee import pages, tokens, webapp
from app.attendee.recruit import PullCancelled
from app.contracts import RID_RE, AttendeePageView, JobView
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict, JobNotFound
from app.llm.base import ProviderError
from app.modules import registry

router = APIRouter(prefix="/api/events", tags=["attendee-pages"])
BASE = "/{event_id}/pages/{module}"
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class InputsView(BaseModel):
    inputs: dict
    sha256: str
    saved: bool                                 # 파일로 저장된 입력인가(아니면 제안값)


class InputsSave(BaseModel):
    inputs: dict
    base_sha256: str | None = None


class StatusBody(BaseModel):
    status: Literal["draft", "test", "open", "closed"]


class RotateBody(BaseModel):
    access: Literal["sign", "kiosk", "survey"] | None = None
    link_version: bool = False


class PurgeBody(BaseModel):
    rids: list[str] = Field(default_factory=list, max_length=5000)
    all: bool = False
    confirm: str = ""


class PurgeView(BaseModel):
    applicable: bool                            # 웹 앱을 쓴 행사인가(아니면 '해당 없음')
    deleted: int = 0
    remaining: int | None = None


class SurveyPullBody(BaseModel):
    purge: bool = True


class PullJobError(ProviderError, RuntimeError):
    """가져오기 작업 실패(문구에 값·열쇠 없음)."""


# ---- 도우미 ---------------------------------------------------------------------------

_LABELS = {"esign": "전자서명부", "survey": "만족도조사"}


def _open(request: Request, event_id: str, module: str):
    if module not in pages.COMMON_MODULES:
        raise ApiError(404, "not_found", "찾을 수 없습니다")
    registry.require_enabled(module, f"{_LABELS[module]} 기능이 아직 열리지 않았습니다.")
    store, _ = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def _transport(request: Request):
    return getattr(request.app.state, "webapp_transport", None)


def _settings(request: Request):
    return load_settings(request).attendee_pages


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except page_config.PageGate as e:
        raise ApiError(409, "page_gate", str(e)) from e
    except page_config.PageTooLarge as e:
        raise ApiError(422, "page_too_large", str(e)) from e
    except webapp.WebappError as e:
        raise ApiError(e.status, e.code, e.message) from e
    except pages.PageError as e:
        raise ApiError(e.status, e.code, str(e)) from e


def _client(request: Request) -> webapp.WebappClient:
    return _guard(pages.make_client, _settings(request), transport=_transport(request))


def _view(request: Request, event, folder, module: str) -> AttendeePageView:
    running = get_manager(request).running(event.id, module)
    return pages.build_view(module, event, folder, _settings(request), running_job=running.id if running else None)


def _inputs_view(event, folder, module: str) -> InputsView:
    saved = pages.inputs_path(folder, module).exists()
    inputs = _guard(pages.read_inputs, folder, module) if saved else pages.default_inputs(module, event)
    return InputsView(inputs=inputs.model_dump(mode="json"), sha256=pages.file_sha(folder, module), saved=saved)


# ---- 보기·입력 ---------------------------------------------------------------------------

@router.get(BASE, response_model=AttendeePageView)
def get_page(request: Request, event_id: str, module: str) -> AttendeePageView:
    _, event, folder = _open(request, event_id, module)
    return _view(request, event, folder, module)


@router.get(BASE + "/inputs", response_model=InputsView)
def get_inputs(request: Request, event_id: str, module: str) -> InputsView:
    _, event, folder = _open(request, event_id, module)
    return _inputs_view(event, folder, module)


@router.put(BASE + "/inputs", response_model=InputsView)
def put_inputs(request: Request, event_id: str, module: str, body: InputsSave) -> InputsView:
    _, event, folder = _open(request, event_id, module)
    with pages._lock(event.id, module):
        if body.base_sha256 is not None and body.base_sha256 != pages.file_sha(folder, module):
            raise ApiError(409, "conflict", "그 사이 다른 곳에서 입력이 바뀌었습니다. 다시 불러온 뒤 저장하세요.")
        cur = _guard(pages.read_inputs, folder, module)
        new = _guard(pages.merge_user_inputs, module, cur, body.inputs)
        pages.write_inputs(folder, module, new)
    return _inputs_view(event, folder, module)


# ---- 올리기·상태·토큰 ---------------------------------------------------------------------

@router.post(BASE + "/publish", response_model=AttendeePageView)
def post_publish(request: Request, event_id: str, module: str) -> AttendeePageView:
    store, event, folder = _open(request, event_id, module)
    _guard(pages.publish, module, event, folder, _settings(request), _client(request), store=store)
    return _view(request, event, folder, module)


@router.put(BASE + "/status", response_model=AttendeePageView)
def put_status(request: Request, event_id: str, module: str, body: StatusBody) -> AttendeePageView:
    store, event, folder = _open(request, event_id, module)
    client = _client(request)
    if body.status == "closed":
        _guard(pages.close, module, event, folder, client)
    else:
        _guard(pages.publish, module, event, folder, _settings(request), client, status=body.status, store=store)
    return _view(request, event, folder, module)


@router.post(BASE + "/rotate", response_model=AttendeePageView)
def post_rotate(request: Request, event_id: str, module: str, body: RotateBody | None = Body(None)) -> AttendeePageView:
    store, event, folder = _open(request, event_id, module)
    body = body or RotateBody()
    inputs = _guard(pages.read_inputs, folder, module)
    client = _client(request) if inputs.status in ("test", "open") else None
    _guard(pages.rotate, module, event, folder, _settings(request), client, access=body.access,
           link_version=body.link_version, store=store)
    return _view(request, event, folder, module)


# ---- [새로 보기]·구글 쪽 지우기 ------------------------------------------------------------

@router.get(BASE + "/count", response_model=AttendeePageView)
def get_count(request: Request, event_id: str, module: str) -> AttendeePageView:
    _, event, folder = _open(request, event_id, module)
    inputs = _guard(pages.read_inputs, folder, module)
    if inputs.page_id:
        _guard(pages.refresh_count, module, event, folder, _client(request))
    return _view(request, event, folder, module)


@router.post(BASE + "/purge-remote", response_model=PurgeView)
def post_purge_remote(request: Request, event_id: str, module: str, body: PurgeBody) -> PurgeView:
    _, event, folder = _open(request, event_id, module)
    inputs = _guard(pages.read_inputs, folder, module)
    if not inputs.page_id or not _settings(request).webapp_url:
        return PurgeView(applicable=False)
    client = _client(request)
    if body.all:
        if body.confirm != f"DELETE {inputs.page_id}":
            raise ApiError(422, "purge_confirm", "확인 문구가 맞지 않습니다.")
        deleted, remaining = _guard(pages.purge_remote_all, module, event, folder, client, inputs.page_id)
        kind = pages.ATTENDEE_PAGE_KIND[module]
        meta = pages.read_meta(folder, module)
        meta.remote_count = int(remaining.get(kind, 0))
        meta.last_purge_error = ""
        pages.write_meta(folder, module, meta)
        return PurgeView(applicable=True, deleted=sum(deleted.values()), remaining=sum(remaining.values()))
    if not body.rids:
        raise ApiError(422, "invalid", "지울 접수 번호가 없습니다.")
    if any(not RID_RE.fullmatch(r or "") for r in body.rids):
        raise ApiError(422, "invalid", "접수 번호 형식이 아닙니다.")
    deleted, remaining = _guard(pages.purge_remote_rids, module, event, folder, client, inputs.page_id, body.rids,
                                trigger="manual")
    meta = pages.read_meta(folder, module)
    meta.remote_count = remaining
    meta.last_purge_error = ""
    pages.write_meta(folder, module, meta)
    return PurgeView(applicable=True, deleted=deleted, remaining=remaining)


# ---- 만족도 응답 가져오기 ------------------------------------------------------------------

@router.post("/{event_id}/pages/survey/pull", response_model=JobView, status_code=202)
async def post_survey_pull(request: Request, event_id: str, body: SurveyPullBody | None = Body(None)) -> JobView:
    store, event, folder = await asyncio.to_thread(_open, request, event_id, "survey")
    body = body or SurveyPullBody()
    inputs = _guard(pages.read_inputs, folder, "survey")
    if not inputs.page_id or inputs.status == "draft":
        raise ApiError(409, "page_gate", "페이지를 올린 뒤에 응답을 가져올 수 있습니다.")
    client = _client(request)

    async def run(job):
        def work():
            return pages.survey_pull(event, folder, client, progress=job.set_step,
                                     cancelled=lambda: job.cancel_requested, commit=job.begin_commit,
                                     purge=body.purge, store=store)
        try:
            return await asyncio.to_thread(work)
        except (webapp.WebappError, pages.PageError) as e:
            raise PullJobError(getattr(e, "message", None) or str(e)) from None
        except PullCancelled:
            raise asyncio.CancelledError() from None

    try:
        return get_manager(request).submit(event_id, "survey", run, provider=None, kind="attendee_page",
                                           initial_state="running", step="응답 받는 중", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/{event_id}/pages/survey/pull/{job_id}", response_model=pages.SurveyPullResult)
def get_survey_pull(request: Request, event_id: str, job_id: str) -> pages.SurveyPullResult:
    _open(request, event_id, "survey")
    m = get_manager(request)
    try:
        view = m.get(job_id)
    except JobNotFound:
        raise ApiError(404, "not_found", "가져오기 작업을 찾을 수 없습니다.") from None
    if view.event_id != event_id or view.module_id != "survey":
        raise ApiError(404, "not_found", "가져오기 작업을 찾을 수 없습니다.")
    res = m.result(job_id)
    if not isinstance(res, pages.SurveyPullResult):
        raise ApiError(409, "job", "가져오기가 아직 끝나지 않았거나 실패했습니다.")
    return res


# ---- QR -------------------------------------------------------------------------------

@router.get(BASE + "/qr/{name}")
async def get_qr(request: Request, event_id: str, module: str, name: str) -> Response:
    _, event, folder = await asyncio.to_thread(_open, request, event_id, module)
    access, _, fmt = name.partition(".")
    if access not in tokens.MODULE_ACCESS.get(module, ()) or fmt not in ("svg", "png", "pdf"):
        raise ApiError(404, "not_found", "QR을 찾을 수 없습니다.")
    view = pages.build_view(module, event, folder, _settings(request))
    link = view.links.get(access)     # type: ignore[call-overload]
    if not link:
        raise ApiError(404, "not_found", "페이지를 먼저 올려야 QR이 생깁니다(꺼 둔 접근 방식은 QR이 없습니다).")
    if fmt == "pdf":
        if module != "esign" or access != "sign":
            raise ApiError(404, "not_found", "접수대 A4는 전자서명 공용 QR만 있습니다.")
        from app.attendee import esign_api
        return await esign_api.get_desk(request, event_id)
    from app.promo import qr as pq
    if fmt == "svg":
        return Response(pq.make_qr(link).svg, media_type="image/svg+xml", headers=NO_STORE)
    import segno
    buf = io.BytesIO()
    segno.make_qr(link, error=pq.ERROR_LEVEL.lower(), boost_error=False).save(buf, kind="png", scale=10,
                                                                               border=pq.DEFAULT_BORDER)
    return Response(buf.getvalue(), media_type="image/png", headers=NO_STORE)
