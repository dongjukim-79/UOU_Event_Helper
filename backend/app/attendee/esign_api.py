"""전자서명부 API(docs/stage5-design.md 7-2 중 esign 경로). main.py 등록은 통합 갈래가 한다 — SPA 경로보다 먼저,
그리고 공통 라우터의 `/api/events/{id}/pages/{module}/…`보다 먼저 include_router(고정 경로 'esign'이 이기게).

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET  | /api/events/{id}/pages/esign/records | 대조 결과(EsignRecord 목록 — 서명 이미지 없음)·검사·건수 |
| PUT  | /api/events/{id}/pages/esign/records/{rid} | 대조 고치기 {attendee_id 또는 null, match} → history·staff(R19 rid만) |
| GET  | /api/events/{id}/pages/esign/sig/{rid}.png | 서명 이미지(행사 화면 확인용, inline PNG, R19 + resolve) |
| GET  | /api/events/{id}/pages/esign/checkin | 당일 출석 반영 화면의 '전자서명' 열: 일치 후보·명단 외 서명·양쪽 서명 수 |
| POST | /api/events/{id}/pages/esign/pull | 서명 가져오기·대조·구글 쪽 원본 삭제 → 202 JobView(kind attendee_page) |
| POST | /api/events/{id}/pages/esign/export | 서명부 PDF {edition: work 또는 evidence} → 202 JobView(kind print) |
| GET  | /api/events/{id}/pages/esign/files/{name} | private/outputs/esign/ 안 PDF만(경로 탈출 차단) |
| POST | /api/events/{id}/pages/esign/evidence | 증빙 표시(EsignEvidence). 재원 구분 확인이 없으면 409 page_gate |
| GET  | /api/events/{id}/pages/esign/links | 공용 서명 QR·현장 모드 주소, 개인 링크 수(관리 열쇠 없이) |
| GET  | /api/events/{id}/pages/esign/personal-links | 명단 id → 개인 서명 링크(안내 문안 〔서명 링크〕 값, no-store) |
| GET  | /api/events/{id}/pages/esign/desk.pdf | 접수대 A4(공용 서명 QR, 용도별 문구) |

출석 반영 자체는 3단계 POST /api/events/{id}/roster/checkin(onsite_source='esign'·onsite_rids)이다.
명단·서명 값이 오가므로 로컬 화면 전용이고 응답을 로그에 남기지 않는다. 모듈이 열리지 않았으면 404.
시험은 app.state.webapp_transport(웹 앱 가짜)·app.state.print_browser를 넣는다.
"""
from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.attendee import config as page_config
from app.attendee import esign, pages
from app.contracts import EsignEvidence, EsignInputs, EsignRecord, Finding, JobView
from app.docs.store import artifact_lock
from app.events.store import now_kst
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.llm.base import ProviderError
from app.modules import registry
from app.printing import rosterdata

router = APIRouter(prefix="/api/events", tags=["esign"])
log = logging.getLogger(__name__)
MODULE = esign.MODULE


class EsignJobError(ProviderError, RuntimeError):
    """가져오기 작업 실패. 문구를 그대로 작업 오류로 보인다(값·열쇠 없음)."""


class EsignRecordsView(BaseModel):
    records: list[EsignRecord] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)     # matched·check·offlist·dup·reflected
    last_seq: int = 0
    purpose: Literal["evidence", "attendance_only"] = "attendance_only"
    desk_text: str = ""
    files: list[str] = Field(default_factory=list)            # private/outputs/esign/ PDF
    findings: list[Finding] = Field(default_factory=list)
    running_job: JobView | None = None


class MatchUpdate(BaseModel):
    attendee_id: str | None = None
    match: Literal["matched", "check", "offlist", "dup"]


class PullBody(BaseModel):
    purge: bool = True                 # 가져온 행을 구글 쪽에서 바로 지움(질문 8, 끄더라도 웹 앱 삭제 기한은 그대로)


class ExportBody(BaseModel):
    edition: Literal["work", "evidence"] = "work"


class EvidenceView(BaseModel):
    inputs: EsignInputs
    files: list[str] = Field(default_factory=list)            # private/retained/ 기준
    warnings: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class LinksView(BaseModel):
    links: dict[str, str] = Field(default_factory=dict)       # sign(공용 QR)·kiosk(현장) — 비밀 아님
    personal: bool = False
    personal_count: int = 0
    window_text: str = ""
    purpose: Literal["evidence", "attendance_only"] = "attendance_only"
    desk_text: str = ""


def _open(request: Request, event_id: str):
    registry.require_enabled(MODULE, "전자서명부 기능이 아직 열리지 않았습니다.")
    store, _ = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except esign.EsignNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except page_config.PageGate as e:
        raise ApiError(409, "page_gate", " ".join(f.message for f in e.findings) or "증빙 조건이 맞지 않습니다.") from e
    except rosterdata.RosterReadError as e:
        raise ApiError(422, "invalid", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", "입력값이 올바르지 않습니다") from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def _window(event, inputs: EsignInputs):
    return page_config.window(MODULE, event, inputs)


def build_view(request: Request | None, event, folder: Path) -> EsignRecordsView:
    settings = load_settings(request) if request is not None else None
    s_pages = settings.attendee_pages if settings is not None else None
    inputs = esign.read_inputs(folder)
    roster = rosterdata.load_roster(folder)
    recs = esign.load_records(folder)
    counts = {k: 0 for k in ("matched", "check", "offlist", "dup", "reflected")}
    for r in recs.records:
        counts[r.match] += 1
        counts["reflected"] += int(r.reflected)
    findings = esign.esign_findings(event, folder, inputs, roster, s_pages) if s_pages is not None else []
    purpose = esign.purpose(inputs, s_pages) if s_pages is not None else "attendance_only"
    job = get_manager(request).running(event.id, MODULE) if request is not None else None
    return EsignRecordsView(records=recs.records, counts=counts, last_seq=recs.last_seq, purpose=purpose,
                            desk_text=esign.DESK_TEXT[purpose], files=esign.list_files(folder), findings=findings,
                            running_job=job)


@router.get("/{event_id}/pages/esign/records", response_model=EsignRecordsView)
def get_records(request: Request, event_id: str) -> EsignRecordsView:
    _, event, folder = _open(request, event_id)
    return _guard(build_view, request, event, folder)


@router.put("/{event_id}/pages/esign/records/{rid}", response_model=EsignRecord)
def put_record(request: Request, event_id: str, rid: str, body: MatchUpdate) -> EsignRecord:
    _, event, folder = _open(request, event_id)

    def run() -> EsignRecord:
        with artifact_lock(event.id, MODULE):
            inputs = esign.read_inputs(folder)
            return esign.update_match(folder, rid, body.attendee_id, body.match, rosterdata.load_roster(folder),
                                      window=_window(event, inputs))
    return _guard(run)


@router.get("/{event_id}/pages/esign/sig/{rid}.png")
def get_signature(request: Request, event_id: str, rid: str) -> FileResponse:
    _, _, folder = _open(request, event_id)
    path = _guard(esign.signature_path, folder, rid)
    return FileResponse(path, media_type="image/png", content_disposition_type="inline", filename="signature.png",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
                                 "Content-Security-Policy": "default-src 'none'"})


@router.get("/{event_id}/pages/esign/checkin", response_model=esign.EsignCheckinView)
def get_checkin(request: Request, event_id: str) -> esign.EsignCheckinView:
    _, _, folder = _open(request, event_id)
    return _guard(lambda: esign.checkin_view(folder, rosterdata.load_roster(folder)))


KEY_READ_FAILED = "보안 저장소에서 관리 열쇠를 읽지 못했습니다. 키체인 잠금을 풀고 다시 하세요(열쇠를 새로 만들지 마세요)."


def _admin_key() -> str | None:
    """저장된 관리 열쇠. 보안 저장소를 읽지 못하면 '없음'과 구분해 409 webapp_key로 알린다 — 없다고 안내하면
    사람이 멀쩡한 열쇠를 새로 만들어 모든 개인 서명 링크가 무효가 된다."""
    from app.api.attendee_pages import read_key
    key, err = read_key()
    if err:
        raise ApiError(409, "webapp_key", KEY_READ_FAILED)
    return key


@router.post("/{event_id}/pages/esign/pull", response_model=JobView, status_code=202)
async def post_pull(request: Request, event_id: str, body: PullBody | None = Body(None)) -> JobView:
    _, event, folder = await asyncio.to_thread(_open, request, event_id)
    body = body or PullBody()
    settings = load_settings(request)
    url = settings.attendee_pages.webapp_url
    if not url:
        raise ApiError(409, "webapp", "웹 앱 주소가 없습니다. 설정 화면에서 웹 앱을 연결하세요.")
    inputs = esign.read_inputs(folder)
    recs = esign.load_records(folder)
    page_id = inputs.page_id or recs.page_id
    if not page_id:
        raise ApiError(409, "page_gate", "전자서명 페이지를 아직 올리지 않았습니다.")
    transport = getattr(request.app.state, "webapp_transport", None)
    dept = event.organizer.department

    def work(job) -> dict:
        from app.attendee.webapp import WebappClient, WebappError
        from app.attendee.validate import SchemaError
        from app.api.attendee_pages import read_key
        key, key_err = read_key()
        if key_err:
            raise EsignJobError(KEY_READ_FAILED)
        try:
            client = WebappClient(url, key or "", transport=transport)
            roster = rosterdata.load_roster(folder)
            cur = esign.read_inputs(folder)
            res = esign.pull(folder, client, roster, page_id=page_id,
                             after_seq=esign.load_records(folder).last_seq, window=_window(event, cur),
                             purge=body.purge, progress=lambda n: job.set_step(f"서명 {n}쪽 받음"),
                             department=dept, lock=lambda: artifact_lock(event.id, MODULE),
                             cancelled=lambda: job.cancel_requested, commit=job.begin_commit)
            # 모집·만족도와 같이 가져온 시각·구글 쪽 남은 수·삭제 실패를 meta에 남긴다(화면 경고·개인정보 화면 근거)
            with artifact_lock(event.id, MODULE):
                meta = pages.read_meta(folder, MODULE)
                meta.last_pulled_at = now_kst()
                if res.purge_error:
                    meta.last_purge_error = "purge"
                elif res.remaining is not None:
                    meta.remote_count = res.remaining
                    meta.last_purge_error = ""
                pages.write_meta(folder, MODULE, meta)
            if res.imported.test_rows:      # 시험 제출을 가져와 확인함(질문 22) — 접수 열기 관문
                with artifact_lock(event.id, MODULE):
                    latest = esign.read_inputs(folder)
                    if latest.status == "test" and latest.test_checked_at is None:
                        esign.write_inputs(folder, latest.model_copy(update={"test_checked_at": now_kst()}))
        except WebappError as e:
            raise EsignJobError(e.message) from e
        except SchemaError as e:
            raise EsignJobError(str(e)) from e
        imp = res.imported
        return {"added": imp.added, "test_rows": imp.test_rows, "already": imp.already, "over_limit": imp.over_limit,
                "no_signature": imp.no_signature, "quarantined": imp.quarantined, "pages": res.pages,
                "purged": res.purged, "remaining": res.remaining, "purge_error": res.purge_error,
                "findings": [f.model_dump(mode="json") for f in imp.findings]}

    async def run(job):
        return await asyncio.to_thread(work, job)

    try:
        return get_manager(request).submit(event_id, MODULE, run, provider=None, kind="attendee_page",
                                           initial_state="running", step="서명 가져오는 중", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.post("/{event_id}/pages/esign/export", response_model=JobView, status_code=202)
async def post_export(request: Request, event_id: str, body: ExportBody | None = Body(None)) -> JobView:
    _, event, folder = await asyncio.to_thread(_open, request, event_id)
    body = body or ExportBody()
    settings = load_settings(request)
    if body.edition == "evidence":   # 막히는 조건이면 작업을 내기 전에 409(질문 17·18)
        inputs = esign.read_inputs(folder)
        if esign.purpose(inputs, settings.attendee_pages) != "evidence":
            raise ApiError(409, "page_gate", "증빙용 서명부는 용도가 '증빙용'이고 그 재원 구분의 증빙 인정 확인 기록이 "
                                             "있을 때만 만듭니다. 그 전에는 종이 서명부가 전원의 증빙입니다.")
    browser = getattr(request.app.state, "print_browser", None)

    async def run(job):
        from app.printing.html_pdf import PrintError
        try:
            out = await asyncio.to_thread(esign.run_print, event, folder, body.edition, settings, browser=browser)
        except (esign.EsignError, page_config.PageGate) as e:
            raise PrintError(str(e) if not isinstance(e, page_config.PageGate)
                             else " ".join(f.message for f in e.findings)) from e
        return {"file": out.file, "signed": out.signed, "warnings": out.warnings, "blocked": out.blocked}

    try:
        return get_manager(request).submit(event_id, MODULE, run, provider=None, kind="print",
                                           initial_state="exporting", step="출력 중", depends_on=[])
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/{event_id}/pages/esign/files/{name}")
def get_file(request: Request, event_id: str, name: str) -> FileResponse:
    _, _, folder = _open(request, event_id)
    path = _guard(esign.resolve_file, folder, name)
    return FileResponse(path, filename=path.name, media_type="application/pdf", content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.post("/{event_id}/pages/esign/evidence", response_model=EvidenceView)
async def post_evidence(request: Request, event_id: str, body: EsignEvidence) -> EvidenceView:
    _, event, folder = await asyncio.to_thread(_open, request, event_id)
    settings = load_settings(request)
    if not body.funding.strip():
        raise ApiError(422, "invalid", "재원(사업명)을 적으세요.")
    browser = getattr(request.app.state, "print_browser", None)

    def run() -> esign.EvidenceOutcome:
        from app.printing.html_pdf import PrintError
        with artifact_lock(event.id, MODULE):
            try:
                return esign.mark_evidence(event, folder, body, settings, browser=browser)
            except PrintError as e:
                raise ValueError(str(e)) from e

    out = await asyncio.to_thread(_guard, run)
    findings = esign.evidence_findings(out.inputs, settings.attendee_pages)
    return EvidenceView(inputs=out.inputs, files=out.files, warnings=out.warnings, findings=findings)


@router.get("/{event_id}/pages/esign/links", response_model=LinksView)
def get_links(request: Request, event_id: str) -> LinksView:
    _, event, folder = _open(request, event_id)
    s = load_settings(request).attendee_pages
    inputs = esign.read_inputs(folder)
    roster = rosterdata.load_roster(folder)
    count = sum(1 for a in roster.attendees if a.attendance != "불참") if inputs.personal_links else 0
    p = esign.purpose(inputs, s)
    return LinksView(links=esign.links(s, inputs), personal=inputs.personal_links, personal_count=count,
                     window_text=esign.window_text(event, inputs), purpose=p, desk_text=esign.DESK_TEXT[p])


@router.get("/{event_id}/pages/esign/personal-links")
def get_personal_links(request: Request, event_id: str, response: Response) -> dict:
    """명단 id → 개인 서명 링크. 관리 열쇠는 응답에 넣지 않는다(링크 서명 s만). 안내 문안 〔서명 링크〕 칸의 값."""
    _, event, folder = _open(request, event_id)
    s = load_settings(request).attendee_pages
    inputs = esign.read_inputs(folder)
    if not inputs.personal_links:
        raise ApiError(409, "page_gate", "개인 서명 링크를 켜지 않았습니다.")
    key = _admin_key()
    if not key:
        raise ApiError(409, "webapp_key", "관리 열쇠가 저장되어 있지 않습니다. 설정 화면에서 열쇠를 만들거나 넣으세요.")
    links = _guard(esign.personal_links, event, inputs, rosterdata.load_roster(folder), s.webapp_url, key)
    response.headers["Cache-Control"] = "no-store"
    return {"field": esign.SIGN_LINK_FIELD, "links": links}


@router.get("/{event_id}/pages/esign/desk.pdf")
async def get_desk(request: Request, event_id: str) -> Response:
    _, event, folder = await asyncio.to_thread(_open, request, event_id)
    settings = load_settings(request)
    inputs = esign.read_inputs(folder)
    link = esign.links(settings.attendee_pages, inputs).get("sign")
    if not link:
        raise ApiError(409, "page_gate", "공용 서명 QR 주소가 없습니다. 웹 앱을 연결하고 전자서명 페이지를 올리세요.")
    browser = getattr(request.app.state, "print_browser", None)

    def render() -> bytes:
        from app.printing.fonts import FontNotFound, resolve
        from app.printing.html_pdf import html_to_pdf
        try:
            font = resolve(settings)
        except FontNotFound as e:
            raise ValueError(str(e)) from e
        doc = esign.desk_html(event, inputs, settings.attendee_pages, link, font)
        with tempfile.TemporaryDirectory(prefix="uou_desk_") as tmp:
            out = Path(tmp) / "desk.pdf"
            html_to_pdf(doc, out, title=f"{event.title} 전자서명 안내", browser=browser)
            return out.read_bytes()

    from app.printing.html_pdf import PrintError
    try:
        data = await asyncio.to_thread(_guard, render)
    except PrintError as e:
        raise ApiError(502, "exporter", str(e)) from e
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": "inline; filename=desk.pdf", "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff"})
