"""행사 소개 페이지 API(docs/event-page-design.md 10-1). main.py에서 attendee_api(공통 `/pages/{module}`)보다 앞에 둔다.

| 메서드 | 경로(/api/events/{id}/pages/event_page…) | 하는 일 |
|---|---|---|
| GET  | (없음)                    | EventPageView(네트워크 호출 없음) |
| GET  | /inputs                   | {inputs, sha256, saved, suggestions}. 저장 전이면 제안값(안내 문안의 찾아오는 길) |
| PUT  | /inputs                   | {inputs, base_sha256} → 같은 모양. 다르면 409 conflict. 서버 칸은 덮지 않음, 주소는 https만(422) |
| POST | /speaker-consent          | {confirm:true} 발표자 이름 공개 켜기 + 동의 시각(E5) |
| POST | /intro/draft              | 202 JobView(kind attendee_page) — event_page_intro.draft → intro_draft에만 저장 |
| GET  | /intro/draft/{job_id}     | IntroDraftResult |
| POST | /intro/check              | {text?, headline?} → {findings}(저장 없음) |
| POST | /intro/confirm            | {text?} 검사 통과한 글을 intro로 확정 → EventPageView. 걸리면 422 intro_check |
| POST | /directions/import        | 안내 문안에서 가져오기 → inputs 모양 |
| GET  | /preview?view=mobile|desktop | 실제 틀(Page.html 조각)로 그린 미리보기 HTML(event_page_export.render_preview) |
| POST | /publish · /test-checked · /open · /close | 올리기(처음 test, 닫은 페이지는 test로 다시 열고 휴대폰 확인을 다시) · 휴대폰 확인 · 공개 · 닫기 → EventPageView |
| POST | /rotate                   | {confirm:true} 소개 공개 토큰 교체(6-6 경고 확인). confirm 없으면 409 rotate_confirm |
| GET  | /qr/info.{svg,png}        | 포스터 QR이 가리킬 주소(qr_link)의 QR |
| POST | /poster-qr                | {replace, take_external} 포스터 qr_url을 소개 주소로 → {result} |
| POST | /export                   | HTML 판 폴더·zip(event_page_export.export) → {result, view} |
| GET  | /export/download          | 마지막 HTML 판 폴더 zip |
| POST | /export/verify            | {url} 올린 주소의 ueh-event 표식 확인(바깥 접속 1회, 사람이 누를 때만) → EventPageView |

모두 registry.require_enabled('event_page')(닫혀 있으면 404). 관리 열쇠는 프런트로 보내지 않는다. 시험 transport는
app.state.webapp_transport에만. 값은 로그·오류 문구에 넣지 않는다.
"""
from __future__ import annotations

import asyncio
import inspect
import io
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import SEOUL, ApiError, load_settings
from app.api.events import _store
from app.attendee import config as page_config
from app.attendee import event_page as ep
from app.attendee import webapp
from app.contracts import EventPageView, Finding, JobView
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict, JobNotFound
from app.modules import registry
from app.pipeline.external import ExternalError

router = APIRouter(prefix="/api/events", tags=["attendee-event-page"])
BASE = "/{event_id}/pages/event_page"
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class Suggestions(BaseModel):
    headline: str = ""                      # 한 줄 요약 제안(summary 첫 문장에서 날짜·장소를 지운 값)
    directions_differ: bool = False         # 안내 문안 값과 다름


class InputsView(BaseModel):
    inputs: dict
    sha256: str
    saved: bool
    suggestions: Suggestions


class InputsSave(BaseModel):
    inputs: dict
    base_sha256: str | None = None


class ConfirmBody(BaseModel):
    confirm: bool = False


class IntroCheckBody(BaseModel):
    text: str | None = Field(default=None, max_length=8000)
    headline: str | None = Field(default=None, max_length=400)
    kind: Literal["intro", "headline"] = "intro"   # headline이면 text를 한 줄 요약으로 본다(화면 [검사])


class IntroCheckView(BaseModel):
    findings: list[Finding] = Field(default_factory=list)


class IntroConfirmBody(BaseModel):
    text: str | None = Field(default=None, max_length=8000)


class IntroDraftResult(BaseModel):
    text: str = ""
    findings: list[Finding] = Field(default_factory=list)


class PosterQrBody(BaseModel):
    replace: bool = False
    take_external: bool = False             # 외부 신청 주소를 [신청하기]로 옮기고 QR을 소개 주소로(6-4)


class PosterQrView(BaseModel):
    result: Literal["filled", "same", "other", "printed", "external", "none"]
    findings: list[Finding] = Field(default_factory=list)


class VerifyBody(BaseModel):
    url: str = Field(max_length=300)


# ---- 도우미 ---------------------------------------------------------------------------

def _open(request: Request, event_id: str):
    registry.require_enabled(ep.MODULE, "행사 소개 페이지 기능이 아직 열리지 않았습니다.")
    store, _ = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def _now(request: Request) -> datetime:
    fn = getattr(request.app.state, "now", None)
    return fn() if fn is not None else datetime.now(SEOUL)


def _settings(request: Request):
    return load_settings(request).attendee_pages


def _transport(request: Request):
    return getattr(request.app.state, "webapp_transport", None)


def _findings_error(status: int, code: str, message: str, findings) -> Exception:
    """지적 목록이 있는 오류는 본문 최상위 findings에 싣는다(ExternalError 처리기 — 화면 ApiError.findings가 읽음)."""
    fs = [f.model_dump(mode="json") if isinstance(f, Finding) else f for f in (findings or [])]
    if fs:
        return ExternalError(status, code, message, findings=fs)
    return ApiError(status, code, message)


def _guard(fn, *args, **kw):
    from app.attendee.recruit import RecruitError
    try:
        return fn(*args, **kw)
    except page_config.PageGate as e:
        raise _findings_error(409, "page_gate", str(e), e.findings) from e
    except page_config.PageTooLarge as e:
        raise ApiError(422, "page_too_large", str(e)) from e
    except webapp.WebappError as e:
        raise ApiError(e.status, e.code, e.message) from e
    except ep.EventPageError as e:
        raise _findings_error(e.status, e.code, str(e), e.findings) from e
    except RecruitError as e:
        raise ApiError(e.status, e.code, str(e)) from e
    except ValueError as e:
        # 내보내기 갈래 오류(event_page_export.ExportError — status·code를 가짐, PageFragmentMissing — 화면 판 전)
        name = type(e).__name__
        if name == "ExportError":
            raise _findings_error(getattr(e, "status", 409), getattr(e, "code", "export_gate"), str(e),
                                  getattr(e, "findings", None)) from e
        if name == "PageFragmentMissing":
            raise ApiError(409, "not_ready", "웹 앱 화면 틀(Page.html)에 소개 화면 조각이 없습니다. 앱을 갱신하세요.") from e
        raise


def _client(request: Request) -> webapp.WebappClient:
    from app.attendee.recruit import make_client
    return _guard(make_client, _settings(request), transport=_transport(request))


def _view(request: Request, store, event, folder: Path, notes: list[Finding] | None = None) -> EventPageView:
    running = get_manager(request).running(event.id, ep.MODULE)
    view = ep.build_view(event, folder, _settings(request), now=_now(request), store=store,
                         running_job=running.id if running else None)
    if notes:
        view.findings = list(notes) + view.findings
    return view


def _inputs_view(event, folder: Path) -> InputsView:
    is_saved = ep.saved(folder)
    inputs = _guard(ep.read_inputs, folder) if is_saved else ep.default_inputs(event, folder)
    return InputsView(inputs=inputs.model_dump(mode="json"), sha256=ep.file_sha(folder), saved=is_saved,
                      suggestions=Suggestions(headline="" if inputs.headline else ep.headline_suggestion(event),
                                              directions_differ=ep.directions_differ(folder, inputs)))


def _export_mod():
    try:
        from app.attendee import event_page_export
    except ImportError:
        raise ApiError(409, "not_ready", "HTML 내보내기 기능이 아직 준비되지 않았습니다.") from None
    return event_page_export


# ---- 화면·입력 -------------------------------------------------------------------------

@router.get(BASE, response_model=EventPageView)
def get_page(request: Request, event_id: str) -> EventPageView:
    store, event, folder = _open(request, event_id)
    return _view(request, store, event, folder)


@router.get(BASE + "/inputs", response_model=InputsView)
def get_inputs(request: Request, event_id: str) -> InputsView:
    _, event, folder = _open(request, event_id)
    return _inputs_view(event, folder)


@router.put(BASE + "/inputs", response_model=InputsView)
def put_inputs(request: Request, event_id: str, body: InputsSave) -> InputsView:
    _, event, folder = _open(request, event_id)
    settings = _settings(request)
    with ep.lock(event.id):
        if body.base_sha256 is not None and body.base_sha256 != ep.file_sha(folder):
            raise ApiError(409, "conflict", "그 사이 다른 곳에서 입력이 바뀌었습니다. 다시 불러온 뒤 저장하세요.")
        cur = _guard(ep.read_inputs, folder) if ep.saved(folder) else ep.default_inputs(event, folder)
        new = _guard(ep.merge_user_inputs, cur, body.inputs, now=_now(request))
        ep.write_inputs(folder, new)
    # 'QR이 가리킬 판'(또는 HTML 판 주소)이 바뀌었으면 — 인쇄 기록이 없을 때 포스터 QR도 새 판 주소로(6-4)
    if ep.qr_link(folder, settings, cur) != ep.qr_link(folder, settings, new):
        ep.relink_stale_poster(event, folder, settings)
    return _inputs_view(event, folder)


@router.post(BASE + "/speaker-consent", response_model=EventPageView)
def post_speaker_consent(request: Request, event_id: str, body: ConfirmBody) -> EventPageView:
    store, event, folder = _open(request, event_id)
    if not body.confirm:
        raise ApiError(422, "speaker_consent", "발표자에게 공개 동의를 받았는지 확인해야 이름을 공개할 수 있습니다.")
    if not ep.saved(folder):
        ep.write_inputs(folder, ep.default_inputs(event, folder))
    _guard(ep.consent_speakers, folder, event.id, now=_now(request))
    return _view(request, store, event, folder)


@router.post(BASE + "/directions/import", response_model=EventPageView)
def post_directions_import(request: Request, event_id: str) -> EventPageView:
    store, event, folder = _open(request, event_id)
    _guard(ep.import_directions, event, folder)
    return _view(request, store, event, folder)


# ---- 소개글(4-2) ------------------------------------------------------------------------

@router.post(BASE + "/intro/check", response_model=IntroCheckView)
def post_intro_check(request: Request, event_id: str, body: IntroCheckBody | None = Body(None)) -> IntroCheckView:
    _, event, folder = _open(request, event_id)
    body = body or IntroCheckBody()
    inputs = _guard(ep.read_inputs, folder) if ep.saved(folder) else ep.default_inputs(event, folder)
    if body.kind == "headline":
        return IntroCheckView(findings=ep.text_findings(event, folder, body.text or "", "headline"))
    text = inputs.intro_draft if body.text is None else body.text
    return IntroCheckView(findings=ep.check_intro(event, folder, text, headline=body.headline))


@router.post(BASE + "/intro/confirm", response_model=EventPageView)
def post_intro_confirm(request: Request, event_id: str,
                       body: IntroConfirmBody | None = Body(None)) -> EventPageView:
    store, event, folder = _open(request, event_id)
    _guard(ep.confirm_intro, event, folder, (body or IntroConfirmBody()).text, now=_now(request))
    return _view(request, store, event, folder)


@router.post(BASE + "/intro/draft", response_model=JobView, status_code=202)
async def post_intro_draft(request: Request, event_id: str) -> JobView:
    _, event, folder = await asyncio.to_thread(_open, request, event_id)
    try:
        from app.attendee import event_page_intro
        draft_fn = event_page_intro.draft
    except (ImportError, AttributeError):
        raise ApiError(409, "not_ready", "소개글 초안 기능이 아직 준비되지 않았습니다.") from None
    settings = load_settings(request)
    from app.llm import router as llm_router
    from app.llm.base import ProviderError
    try:
        llm_router.resolve(settings, ep.MODULE)      # 공급자가 정해지지 않았으면 작업을 시작하기 전에 막는다
    except ProviderError as e:
        raise ApiError(409, "provider", str(e)) from e

    queue = get_manager(request).queue
    takes_queue = "queue" in inspect.signature(draft_fn).parameters

    async def run(job):
        job.set_step("소개글 초안 쓰는 중")
        if inspect.iscoroutinefunction(draft_fn):
            text = await (draft_fn(event, folder, settings, queue=queue) if takes_queue
                          else draft_fn(event, folder, settings))
        else:
            text = await asyncio.to_thread(draft_fn, event, folder, settings)
        if inspect.isawaitable(text):
            text = await text
        text = str(text or "").strip()
        await asyncio.to_thread(ep.save_draft, event, folder, text)
        return IntroDraftResult(text=text, findings=await asyncio.to_thread(ep.check_intro, event, folder, text))

    try:
        return get_manager(request).submit(event_id, ep.MODULE, run, provider=None, kind="attendee_page",
                                           initial_state="drafting", step="소개글 초안 대기", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get(BASE + "/intro/draft/{job_id}", response_model=IntroDraftResult)
def get_intro_draft(request: Request, event_id: str, job_id: str) -> IntroDraftResult:
    _open(request, event_id)
    m = get_manager(request)
    try:
        view = m.get(job_id)
    except JobNotFound:
        raise ApiError(404, "not_found", "초안 작업을 찾을 수 없습니다.") from None
    if view.event_id != event_id or view.module_id != ep.MODULE:
        raise ApiError(404, "not_found", "초안 작업을 찾을 수 없습니다.")
    res = m.result(job_id)
    if not isinstance(res, IntroDraftResult):
        raise ApiError(409, "job", "초안이 아직 끝나지 않았거나 실패했습니다.")
    return res


# ---- 미리보기(5-5) ----------------------------------------------------------------------

@router.get(BASE + "/preview")
def get_preview(request: Request, event_id: str, view: Literal["mobile", "desktop"] = "mobile") -> Response:
    _, event, folder = _open(request, event_id)
    mod = _export_mod()
    html = _guard(mod.render_preview, event, folder, _settings(request), view=view, now=_now(request))
    return HTMLResponse(html, headers=NO_STORE)


# ---- 올리기·확인·공개·닫기·토큰(6-2·6-6) ---------------------------------------------------

@router.post(BASE + "/publish", response_model=EventPageView)
def post_publish(request: Request, event_id: str) -> EventPageView:
    store, event, folder = _open(request, event_id)
    client = _client(request)
    _, notes = _guard(ep.publish, event, folder, _settings(request), client, now=_now(request), store=store)
    return _view(request, store, event, folder, notes)


@router.post(BASE + "/test-checked", response_model=EventPageView)
def post_test_checked(request: Request, event_id: str) -> EventPageView:
    store, event, folder = _open(request, event_id)
    _guard(ep.test_checked, event, folder, now=_now(request))
    return _view(request, store, event, folder)


@router.post(BASE + "/open", response_model=EventPageView)
def post_open(request: Request, event_id: str) -> EventPageView:
    store, event, folder = _open(request, event_id)
    inputs = _guard(ep.read_inputs, folder)
    if inputs.test_checked_at is None:
        raise ApiError(409, "page_gate", "휴대폰으로 열어 본 뒤 [휴대폰으로 열어 봤습니다]를 눌러야 공개할 수 있습니다.")
    client = _client(request)
    _, notes = _guard(ep.open_page, event, folder, _settings(request), client, now=_now(request), store=store)
    return _view(request, store, event, folder, notes)


@router.post(BASE + "/close", response_model=EventPageView)
def post_close(request: Request, event_id: str) -> EventPageView:
    store, event, folder = _open(request, event_id)
    client = _client(request)
    _, notes = _guard(ep.close, event, folder, client)
    return _view(request, store, event, folder, notes)


@router.post(BASE + "/rotate", response_model=EventPageView)
def post_rotate(request: Request, event_id: str, body: ConfirmBody | None = Body(None)) -> EventPageView:
    store, event, folder = _open(request, event_id)
    if not (body and body.confirm):
        raise ApiError(409, "rotate_confirm", ep.ROTATE_WARNING)
    inputs = _guard(ep.read_inputs, folder)
    client = _client(request) if inputs.status in ("test", "open") else None
    _, notes = _guard(ep.rotate, event, folder, _settings(request), client, now=_now(request), store=store)
    return _view(request, store, event, folder, notes)


# ---- QR(6-4) ----------------------------------------------------------------------------

@router.get(BASE + "/qr/{name}")
def get_qr(request: Request, event_id: str, name: str) -> Response:
    from app.promo import qr as pq
    _, _, folder = _open(request, event_id)
    if name not in ("info.svg", "info.png"):
        raise ApiError(404, "not_found", "QR은 info.svg·info.png만 있습니다.")
    link = ep.qr_link(folder, _settings(request))
    if not link:
        raise ApiError(404, "not_found", "소개 페이지를 먼저 올려야 QR이 생깁니다.")
    if name.endswith(".svg"):
        return Response(pq.make_qr(link).svg, media_type="image/svg+xml", headers=NO_STORE)
    import segno
    buf = io.BytesIO()
    segno.make_qr(link, error=pq.ERROR_LEVEL.lower(), boost_error=False).save(buf, kind="png", scale=10,
                                                                               border=pq.DEFAULT_BORDER)
    return Response(buf.getvalue(), media_type="image/png", headers=NO_STORE)


@router.post(BASE + "/poster-qr", response_model=PosterQrView)
def post_poster_qr(request: Request, event_id: str, body: PosterQrBody | None = Body(None)) -> PosterQrView:
    _, event, folder = _open(request, event_id)
    body = body or PosterQrBody()
    if not ep.qr_link(folder, _settings(request)):
        raise ApiError(409, "page_gate", "소개 페이지를 먼저 올려야 주소가 생깁니다.")
    settings = _settings(request)
    res = _guard(ep.link_poster_qr, event, folder, settings, replace=body.replace,
                 take_external=body.take_external)
    state = ep.poster_state(folder, ep.poster_qr_url(folder), settings=settings)
    return PosterQrView(result=res, findings=ep.poster_notes(res, state))


# ---- HTML 판(7장) -------------------------------------------------------------------------

@router.post(BASE + "/export")
def post_export(request: Request, event_id: str) -> JSONResponse:
    store, event, folder = _open(request, event_id)
    mod = _export_mod()
    settings = _settings(request)
    now = _now(request)
    inputs = _guard(ep.read_inputs, folder) if ep.saved(folder) else ep.default_inputs(event, folder)
    _guard(page_config.ensure_publishable, ep.gate_findings(event, folder, inputs, settings, now=now))   # 같은 관문
    _guard(ep.ensure_marker, event, folder)
    before = ep.read_meta(folder).exported_at
    result = _guard(mod.export, event, folder, settings, now=now)
    meta = ep.read_meta(folder)
    if meta.exported_at is None or meta.exported_at == before:      # export가 meta를 적지 않았으면 여기서
        got = result.get if isinstance(result, dict) else (lambda k, d=None: getattr(result, k, d))
        export_dir = str(got("export_dir", "") or got("dir", "") or "")
        ep.note_exported(event, folder, settings, now=now, export_dir=Path(export_dir).name if export_dir else "")
    view = _view(request, store, event, folder)
    return JSONResponse({"result": _export_summary(result), "view": jsonable_encoder(view)}, headers=NO_STORE)


def _export_summary(result) -> dict:
    """화면에 돌려줄 내보내기 결과 — 폴더 이름·파일·배너·주의만(로컬 절대 경로는 넣지 않는다)."""
    if isinstance(result, dict):
        return jsonable_encoder(result)
    d = getattr(result, "dir", None)
    return {"export_dir": Path(d).name if d else "", "files": list(getattr(result, "files", []) or []),
            "banner": getattr(result, "banner", None), "warnings": list(getattr(result, "warnings", []) or []),
            "exported_at": jsonable_encoder(getattr(getattr(result, "meta", None), "exported_at", None))}


@router.get(BASE + "/export/download")
def get_export_download(request: Request, event_id: str) -> Response:
    _, _, folder = _open(request, event_id)
    meta = ep.read_meta(folder)
    root = ep.export_root(folder)
    name = Path(meta.export_dir or "").name
    target = root / name if name else None
    if target is None or not target.is_dir():
        raise ApiError(404, "not_found", "내보낸 HTML 판이 없습니다. [HTML 내보내기]를 먼저 하세요.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(target.rglob("*")):
            if p.is_file() and not p.is_symlink():
                zf.write(p, f"{name}/{p.relative_to(target).as_posix()}")
    from urllib.parse import quote
    headers = {**NO_STORE, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.zip')}"}
    return Response(buf.getvalue(), media_type="application/zip", headers=headers)


@router.post(BASE + "/export/verify", response_model=EventPageView)
async def post_export_verify(request: Request, event_id: str, body: VerifyBody) -> EventPageView:
    store, event, folder = await asyncio.to_thread(_open, request, event_id)
    mod = _export_mod()
    url = _guard(ep.check_url, body.url, "HTML 판을 올린 주소")
    if not url:
        raise ApiError(422, "invalid", "확인할 주소를 넣으세요.")
    inputs = _guard(ep.read_inputs, folder)
    if not inputs.export_marker:
        raise ApiError(409, "page_gate", "HTML 판을 먼저 내보내 올린 뒤에 확인할 수 있습니다.")
    ok = await asyncio.to_thread(mod.verify, url, inputs.export_marker)      # 바깥 접속 1회 — 이벤트 루프를 막지 않게
    if inspect.isawaitable(ok):
        ok = await ok
    if not ok:
        raise ApiError(409, "export_verify", "그 주소에서 이 행사의 HTML 판 표식을 찾지 못했습니다. 올린 파일과 주소를 확인하세요.")
    await asyncio.to_thread(_guard, ep.mark_verified, event, folder, url, now=_now(request))
    return await asyncio.to_thread(_view, request, store, event, folder)
