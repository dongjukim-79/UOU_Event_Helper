"""기능 요청 탭 API(동료 PC, docs/stage7-design.md 6-2, 3-3-3). main.py 등록은 통합 갈래가 한다.

| GET  /api/requests                | 연결 상태·고지문·모듈 목록·보낸 요청. `?refresh=1`이면 op=status로 상태·관리자 답을 합침 |
| POST /api/requests/check          | 보내기 전 검사·미리보기(상황 정보 포함) — `CheckView.text`가 보낼 글 |
| POST /api/requests                | 보내기(op=submit). 막음 422 precheck / 경고 미확인 409 precheck_confirm(본문에 check) |
| POST /api/requests/export-file    | `.uoufr.json` 내용(같은 검사 통과분) — {filename, content} |
| PUT  /api/requests/connection     | 요청 받는 곳 코드 넣기({code}) · 지우기({code: null}) — 토큰은 보안 저장소에만, 응답에 없음 |
| POST /api/requests/organize       | [AI로 정리](1.8) 202 JobView(kind feedback, @global, feature_request) — 기본 AI가 요청서를 만든다 |
| GET  /api/requests/organize/{job} | 끝난 정리 작업의 요청서 {organized, provider_id}(no-store, 메모리에만 — 파일에 남기지 않음) |

`feature_request`(scope=app — 단계 공개의 예외, 질문 6-1)가 열렸을 때만(아니면 404). 요청함은 백엔드가 직접 부르고
제출 토큰은 화면으로 보내지 않는다. 시험은 `app.state.feedback_transport`에 httpx.MockTransport를 넣는다.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import ApiError, config_dir, load_settings, today
from app.attendee import gas_client as gc
from app.contracts import FRKind, JobView, SentRequest
from app.feedback import colleague as col
from app.feedback import connect as code_mod
from app.feedback import organize as og
from app.feedback import precheck as pc
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict, JobNotFound
from app.modules import registry
from app.privacy import GLOBAL_EVENT_ID

router = APIRouter(prefix="/api/requests", tags=["feature-request"])
MODULE = "feature_request"


class ModuleOption(BaseModel):
    id: str
    name: str


class RequestsView(BaseModel):
    connection: col.ConnectionView
    notice: str = pc.NOTICE
    consent_state: str = pc.CONSENT_STATE
    modules: list[ModuleOption]
    sent: list[SentRequest]
    ai_available: bool = False          # [AI로 정리]를 보일까(기본 AI가 정해져 있음). 아니면 원문만 보낸다
    refreshed: bool = False
    refresh_error: str | None = None
    refresh_error_code: str | None = None


class ConnectionBody(BaseModel):
    code: str | None = Field(default=None, max_length=2000)


class OrganizeBody(BaseModel):
    text: str = Field(max_length=20_000)
    kind_user: FRKind | None = None
    module_hint: str | None = Field(default=None, max_length=80)


def _require() -> None:
    registry.require_enabled(MODULE, "기능 요청 탭이 아직 열리지 않았습니다.")


def transport(request: Request):
    return getattr(request.app.state, "feedback_transport", None)


def gas_error(e: gc.GasError) -> ApiError:
    return ApiError(e.status, e.code, e.message)


def _modules() -> list[ModuleOption]:
    return [ModuleOption(id=m.id, name=m.name) for m in registry.all_modules() if m.id != "feature_inbox"]


def _precheck_response(e: col.PrecheckFailed) -> JSONResponse:
    return JSONResponse(status_code=e.status, content={"error": e.message, "code": e.code,
                                                       "check": e.view.model_dump(mode="json")})


@router.get("", response_model=RequestsView)
async def view(request: Request, refresh: int = 0) -> RequestsView:
    _require()
    s = load_settings(request)
    cfg = config_dir(request)
    try:
        if refresh:
            r = await asyncio.to_thread(col.refresh, cfg, s, transport=transport(request))
            sent, refreshed, err, code = r.sent, r.refreshed, r.error, r.error_code
        else:
            sent, refreshed, err, code = col.read_sent(cfg), False, None, None
    except ValueError as e:
        raise ApiError(500, "requests_file", str(e)) from e
    return RequestsView(connection=col.connection(s), modules=_modules(), sent=sent, refreshed=refreshed,
                        refresh_error=err, refresh_error_code=code, ai_available=og.ai_available(s))


@router.post("/check", response_model=pc.CheckView)
def check(request: Request, body: pc.DraftIn) -> pc.CheckView:
    _require()
    try:
        return pc.check(body, load_settings(request))
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


@router.post("", response_model=col.SubmitResult)
async def submit(request: Request, body: pc.DraftIn):
    _require()
    s = load_settings(request)
    try:
        return await asyncio.to_thread(col.submit, config_dir(request), s, body, transport=transport(request))
    except col.PrecheckFailed as e:
        return _precheck_response(e)
    except gc.GasError as e:
        raise gas_error(e) from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


@router.post("/export-file", response_model=col.FileExport)
def export_file(request: Request, body: pc.DraftIn):
    _require()
    try:
        out = col.export_file(load_settings(request), body, today=today(request))
    except col.PrecheckFailed as e:
        return _precheck_response(e)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return JSONResponse(content=out.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.put("/connection", response_model=col.ConnectionView)
def put_connection(request: Request, body: ConnectionBody) -> col.ConnectionView:
    _require()
    cfg = config_dir(request)
    if body.code is None or not body.code.strip():
        return col.connection(col.disconnect(cfg))
    try:
        s = col.connect(cfg, body.code)
    except code_mod.CodeError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return col.connection(s)


# ---- [AI로 정리](1.8) ------------------------------------------------------------------------------

@router.post("/organize", status_code=202, response_model=JobView)
async def organize(request: Request, body: OrganizeBody) -> JobView:
    _require()
    s = load_settings(request)
    try:
        provider = og.resolve_provider(s)
    except og.OrganizeError as e:
        raise ApiError(e.status, e.code, e.message) from e
    if not body.text.strip():
        raise ApiError(422, "invalid", "정리할 글을 먼저 쓰세요.")
    try:
        hint = pc.valid_module_hint(body.module_hint)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    name = next((m.name for m in registry.all_modules() if m.id == hint), None) if hint else None
    m = get_manager(request)
    text, kind = body.text, body.kind_user

    async def body_fn(ctx):
        return await og.run(s, text, kind_user=kind, module_name=name, queue=m.queue)

    try:
        return m.submit(GLOBAL_EVENT_ID, MODULE, body_fn, provider=provider, kind="feedback",
                        initial_state="drafting", step="요청서로 정리하는 중", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/organize/{job_id}", response_model=og.OrganizeResult)
def organize_result(request: Request, job_id: str):
    _require()
    m = get_manager(request)
    try:
        view = m.get(job_id)
    except JobNotFound as e:
        raise ApiError(404, "not_found", "정리 작업을 찾지 못했습니다 — [AI로 정리]를 다시 누르세요.") from e
    if view.state == "failed":
        raise ApiError(409, "job", view.error or "정리하지 못했습니다 — 다시 누르거나 정리 없이 보내세요.")
    if view.state == "cancelled":
        raise ApiError(409, "job", "정리를 그만두었습니다.")
    if view.state != "done":
        raise ApiError(409, "job", "아직 정리하는 중입니다.")
    res = m.result(job_id)
    if not isinstance(res, og.OrganizeResult):
        raise ApiError(404, "not_found", "정리 작업을 찾지 못했습니다 — [AI로 정리]를 다시 누르세요.")
    return JSONResponse(content=res.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
