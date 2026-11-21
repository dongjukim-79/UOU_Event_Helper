"""모집 페이지 API(docs/stage5-design.md 7-2 중 recruit_page 경로). main.py 등록은 통합 갈래가 한다:

    from app.attendee import recruit_api
    app.include_router(recruit_api.router)          # SPA 라우트보다 앞

| 메서드 | 경로(/api/events/{id}/…) | 하는 일 |
|---|---|---|
| GET  | pages/recruit_page                    | AttendeePageView(네트워크 호출 없음) |
| GET  | pages/recruit_page/inputs             | RecruitInputsView {inputs, sha256, suggestions} |
| PUT  | pages/recruit_page/inputs             | {inputs, base_sha256} → RecruitInputsView. 다르면 409 conflict, 민감 낱말 422 |
| POST | pages/recruit_page/publish            | 관문(409 page_gate) → ping 판(409 webapp_version) → op=config → AttendeePageView |
| PUT  | pages/recruit_page/status             | {status}: draft·test·open → op=config, closed → op=close(판 무관) |
| POST | pages/recruit_page/pull               | 202 JobView(kind attendee_page) — 결과는 GET pull/{job_id} |
| GET  | pages/recruit_page/pull/{job_id}      | PullResult(import_id·3단계 미리보기). 이어서 roster/imports/{import_id}/preview·commit |
| GET  | pages/recruit_page/count              | [새로 보기] op=count → AttendeePageView |
| POST | pages/recruit_page/purge-remote       | {rids} 또는 {all, confirm:"DELETE <page id>"} → op=purge, remote:webapp 기록(따로) |
| POST | pages/recruit_page/rotate             | 공개 토큰 교체(prev 24시간 유예) → AttendeePageView(findings 앞에 소개 페이지 알림) |
| POST | pages/recruit_page/poster-qr          | {replace} 포스터 qr_url을 모집 주소로(비었을 때만, replace면 바꿈) |
| GET  | pages/recruit_page/qr/apply.{svg,png} | 모집 QR(4단계 promo/qr.py) |
| GET  | roster/waitlist                       | WaitlistFile(대기 목록, 명단 밖) |
| POST | roster/waitlist/{root}/promote        | {base_revision} 대기자를 명단으로 → RosterView |

모두 registry.require_enabled('recruit_page')(닫혀 있으면 404). 관리 열쇠는 프런트로 보내지 않는다. 시험 transport는
app.state.webapp_transport에만. 값은 로그·오류 문구에 넣지 않는다.
"""
from __future__ import annotations

import asyncio
import io
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import ApiError, config_dir, load_settings
from app.api.events import _store
from app.attendee import config as page_config
from app.attendee import recruit, tokens, webapp
from app.contracts import AttendeePageView, JobView, RosterView, WaitlistFile
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict, JobNotFound
from app.modules import registry
from app.roster import importer
from app.roster import store as rs

router = APIRouter(prefix="/api/events", tags=["attendee-recruit"])
BASE = "/{event_id}/pages/recruit_page"


class RecruitSuggestions(BaseModel):
    intro: str = ""                         # 안내 한 줄 제안(포스터 부제 → 행사 요약 첫 문장, 질문 23)
    deadline: str | None = None             # recruit_close 날짜 18:00(질문 20)
    ask_car: bool = False                   # 주차가 켜진 행사인가


class RecruitInputsView(BaseModel):
    inputs: dict
    sha256: str
    suggestions: RecruitSuggestions


class InputsSave(BaseModel):
    inputs: dict
    base_sha256: str | None = None


class StatusBody(BaseModel):
    status: Literal["draft", "test", "open", "closed"]


class PurgeBody(BaseModel):
    rids: list[str] = Field(default_factory=list, max_length=5000)
    all: bool = False
    confirm: str = ""


class PurgeView(BaseModel):
    applicable: bool                         # 웹 앱을 쓴 행사인가(아니면 '해당 없음')
    deleted: int = 0
    remaining: int | None = None


class PosterQrBody(BaseModel):
    replace: bool = False


class PosterQrView(BaseModel):
    result: Literal["filled", "same", "other", "none"]


class PromoteBody(BaseModel):
    base_revision: int


# ---- 도우미 ---------------------------------------------------------------------------

def _open(request: Request, event_id: str):
    registry.require_enabled(recruit.MODULE, "모집 페이지 기능이 아직 열리지 않았습니다.")
    store, _ = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def _transport(request: Request):
    return getattr(request.app.state, "webapp_transport", None)


def _settings(request: Request):
    return load_settings(request).attendee_pages


def _client(request: Request) -> webapp.WebappClient:
    return _guard(recruit.make_client, _settings(request), transport=_transport(request))


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except page_config.PageGate as e:
        raise ApiError(409, "page_gate", str(e)) from e
    except page_config.PageTooLarge as e:
        raise ApiError(422, "page_too_large", str(e)) from e
    except webapp.WebappError as e:
        raise ApiError(e.status, e.code, e.message) from e
    except recruit.RecruitError as e:
        raise ApiError(e.status, e.code, str(e)) from e
    except rs.RosterConflict as e:
        raise ApiError(409, "roster_conflict", e.message) from e
    except importer.ImportNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e


def _view(request: Request, store, event, folder: Path) -> AttendeePageView:
    running = get_manager(request).running(event.id, recruit.MODULE)
    return recruit.build_view(event, folder, _settings(request), store=store,
                              running_job=running.id if running else None)


def _inputs_view(store, event, folder: Path) -> RecruitInputsView:
    inputs = _guard(recruit.read_inputs, folder)
    return RecruitInputsView(
        inputs=inputs.model_dump(mode="json"), sha256=recruit.file_sha(folder),
        suggestions=RecruitSuggestions(intro=recruit.intro_suggestion(event, folder),
                                       deadline=recruit.recruit_close_date(event, store).isoformat(),
                                       ask_car=recruit.parking_on(event)))


# ---- 화면·입력 -------------------------------------------------------------------------

@router.get(BASE, response_model=AttendeePageView)
def get_page(request: Request, event_id: str) -> AttendeePageView:
    store, event, folder = _open(request, event_id)
    return _view(request, store, event, folder)


@router.get(BASE + "/inputs", response_model=RecruitInputsView)
def get_inputs(request: Request, event_id: str) -> RecruitInputsView:
    store, event, folder = _open(request, event_id)
    return _inputs_view(store, event, folder)


@router.put(BASE + "/inputs", response_model=RecruitInputsView)
def put_inputs(request: Request, event_id: str, body: InputsSave) -> RecruitInputsView:
    store, event, folder = _open(request, event_id)
    with recruit._lock(event.id):
        if body.base_sha256 is not None and body.base_sha256 != recruit.file_sha(folder):
            raise ApiError(409, "conflict", "그 사이 다른 곳에서 입력이 바뀌었습니다. 다시 불러온 뒤 저장하세요.")
        cur = _guard(recruit.read_inputs, folder)
        new = _guard(recruit.merge_user_inputs, cur, body.inputs)
        recruit.write_inputs(folder, new)
    return _inputs_view(store, event, folder)


# ---- 올리기·상태 -----------------------------------------------------------------------

@router.post(BASE + "/publish", response_model=AttendeePageView)
def post_publish(request: Request, event_id: str) -> AttendeePageView:
    store, event, folder = _open(request, event_id)
    client = _client(request)
    _, notes = _guard(recruit.publish, event, folder, _settings(request), client, store=store)
    view = _view(request, store, event, folder)
    view.findings = notes + view.findings
    return view


@router.put(BASE + "/status", response_model=AttendeePageView)
def put_status(request: Request, event_id: str, body: StatusBody) -> AttendeePageView:
    store, event, folder = _open(request, event_id)
    client = _client(request)
    if body.status == "closed":
        _guard(recruit.close, event, folder, client)
    else:
        _guard(recruit.publish, event, folder, _settings(request), client, status=body.status, store=store)
    return _view(request, store, event, folder)


@router.post(BASE + "/rotate", response_model=AttendeePageView)
def post_rotate(request: Request, event_id: str) -> AttendeePageView:
    store, event, folder = _open(request, event_id)
    inputs = _guard(recruit.read_inputs, folder)
    client = _client(request) if inputs.status in ("test", "open") else None
    _, notes = _guard(recruit.rotate, event, folder, _settings(request), client, store=store)
    view = _view(request, store, event, folder)
    view.findings = list(notes) + view.findings          # 행사 소개 페이지 쪽 알림(다시 올림·HTML 판 다시 내보내기)
    return view


@router.post(BASE + "/poster-qr", response_model=PosterQrView)
def post_poster_qr(request: Request, event_id: str, body: PosterQrBody | None = None) -> PosterQrView:
    _, event, folder = _open(request, event_id)
    inputs = _guard(recruit.read_inputs, folder)
    link = tokens.public_links(_settings(request).webapp_url, inputs, recruit.MODULE).get(recruit.ACCESS)
    if not link:
        raise ApiError(409, "page_gate", "모집 페이지를 먼저 올려야 주소가 생깁니다.")
    return PosterQrView(result=recruit.fill_poster_qr(event, folder, link, replace=bool(body and body.replace)))


@router.get(BASE + "/qr/{name}")
def get_qr(request: Request, event_id: str, name: str) -> Response:
    from app.promo import qr as pq
    _, _, folder = _open(request, event_id)
    if name not in ("apply.svg", "apply.png"):
        raise ApiError(404, "not_found", "QR은 apply.svg·apply.png만 있습니다.")
    inputs = _guard(recruit.read_inputs, folder)
    link = tokens.public_links(_settings(request).webapp_url, inputs, recruit.MODULE).get(recruit.ACCESS)
    if not link:
        raise ApiError(404, "not_found", "모집 페이지를 먼저 올려야 QR이 생깁니다.")
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if name.endswith(".svg"):
        return Response(pq.make_qr(link).svg, media_type="image/svg+xml", headers=headers)
    import segno
    buf = io.BytesIO()
    segno.make_qr(link, error=pq.ERROR_LEVEL.lower(), boost_error=False).save(buf, kind="png", scale=10,
                                                                               border=pq.DEFAULT_BORDER)
    return Response(buf.getvalue(), media_type="image/png", headers=headers)


# ---- 가져오기 ---------------------------------------------------------------------------

@router.post(BASE + "/pull", response_model=JobView, status_code=202)
async def post_pull(request: Request, event_id: str) -> JobView:
    store, event, folder = await asyncio.to_thread(_open, request, event_id)
    inputs = _guard(recruit.read_inputs, folder)
    if not inputs.page_id or inputs.status == "draft":
        raise ApiError(409, "page_gate", "페이지를 올린 뒤에 응답을 가져올 수 있습니다.")
    settings = _settings(request)
    client = _client(request)
    staging = getattr(request.app.state, "roster_staging_dir", None)
    cfg = config_dir(request)

    def findings_fn(r):
        from app.roster.api import roster_findings
        return roster_findings(request, event, r)

    async def run(job):
        def work():
            return recruit.pull(event, folder, settings, client, staging_root=staging, config_dir=cfg,
                                progress=job.set_step, findings_fn=findings_fn,
                                cancelled=lambda: job.cancel_requested, commit=job.begin_commit)
        try:
            return await asyncio.to_thread(work)
        except webapp.WebappError as e:
            raise RuntimeError(e.message) from None
        except recruit.RecruitError as e:
            raise RuntimeError(str(e)) from None

    try:
        return get_manager(request).submit(event_id, recruit.MODULE, run, provider=None, kind="attendee_page",
                                           initial_state="running", step="응답 받는 중", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get(BASE + "/pull/{job_id}", response_model=recruit.PullResult)
def get_pull(request: Request, event_id: str, job_id: str) -> recruit.PullResult:
    _open(request, event_id)
    m = get_manager(request)
    try:
        view = m.get(job_id)
    except JobNotFound:
        raise ApiError(404, "not_found", "가져오기 작업을 찾을 수 없습니다.") from None
    if view.event_id != event_id or view.module_id != recruit.MODULE:
        raise ApiError(404, "not_found", "가져오기 작업을 찾을 수 없습니다.")
    res = m.result(job_id)
    if not isinstance(res, recruit.PullResult):
        raise ApiError(409, "job", "가져오기가 아직 끝나지 않았거나 실패했습니다.")
    return res


@router.get(BASE + "/count", response_model=AttendeePageView)
def get_count(request: Request, event_id: str) -> AttendeePageView:
    store, event, folder = _open(request, event_id)
    _guard(recruit.refresh_count, folder, _client(request), department=event.organizer.department)
    return _view(request, store, event, folder)


@router.post(BASE + "/purge-remote", response_model=PurgeView)
def post_purge_remote(request: Request, event_id: str, body: PurgeBody) -> PurgeView:
    _, event, folder = _open(request, event_id)
    inputs = _guard(recruit.read_inputs, folder)
    if not inputs.page_id:
        return PurgeView(applicable=False)
    client = _client(request)
    if body.all:
        if body.confirm != f"DELETE {inputs.page_id}":
            raise ApiError(422, "purge_confirm", "확인 문구가 맞지 않습니다.")
        from app.privacy import purge as pg
        res = _guard(client.purge_all, inputs.page_id)
        deleted = res.deleted if isinstance(res.deleted, dict) else {recruit.KIND: res.deleted}
        remaining = res.remaining if isinstance(res.remaining, dict) else {recruit.KIND: res.remaining}
        pg.record_remote(folder, deleted, remaining, trigger="manual", department=event.organizer.department)
        meta = recruit.read_meta(folder)
        meta.remote_count = int(remaining.get(recruit.KIND, 0))
        meta.last_purge_error = ""
        recruit.write_meta(folder, meta)
        return PurgeView(applicable=True, deleted=sum(deleted.values()), remaining=sum(remaining.values()))
    if not body.rids:
        raise ApiError(422, "invalid", "지울 접수 번호가 없습니다.")
    from app.contracts import RID_RE
    if any(not RID_RE.fullmatch(r or "") for r in body.rids):
        raise ApiError(422, "invalid", "접수 번호 형식이 아닙니다.")
    deleted, remaining = _guard(recruit._purge_remote, event, folder, client, inputs.page_id, body.rids,
                                trigger="manual")
    meta = recruit.read_meta(folder)
    meta.remote_count = remaining
    meta.last_purge_error = ""
    recruit.write_meta(folder, meta)
    return PurgeView(applicable=True, deleted=deleted, remaining=remaining)


# ---- 대기 목록(질문 20) ------------------------------------------------------------------

@router.get("/{event_id}/roster/waitlist", response_model=WaitlistFile)
def get_waitlist(request: Request, event_id: str) -> WaitlistFile:
    _, _, folder = _open(request, event_id)
    return recruit.read_waitlist(folder)


@router.post("/{event_id}/roster/waitlist/{root}/promote", response_model=RosterView)
def post_promote(request: Request, event_id: str, root: str, body: PromoteBody) -> RosterView:
    from app.roster.api import build_view as roster_view
    _, event, folder = _open(request, event_id)
    roster = _guard(recruit.promote, event, folder, root, body.base_revision)
    return roster_view(request, event, folder, roster)
