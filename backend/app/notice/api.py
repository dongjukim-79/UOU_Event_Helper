"""안내 API(docs/stage3-design.md 7-2). 문안 생성·저장·검사는 2단계 경로(/api/events/{id}/docs/notice…)를 그대로 쓴다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/notice | NoticeView — 대상군별 받는 사람 수·제외 사유·공통 문안·검사·내보내기 기록·야간 표시(연락처 값 없음) |
| POST | /api/events/{id}/notice/recipients | RecipientsQuery → RecipientsView(로컬 화면 전용, 저장 안 함). 고른 id가 길 수 있어 본문으로 받는다 |
| POST | /api/events/{id}/notice/export | NoticeExportRequest → NoticeExportResult. 받는 사람별 문안 CSV를 private/outputs/notice/에 |
| GET | /api/events/{id}/notice/files/{name} | 내보낸 CSV(경로 탈출 차단) |

명단 값이 오가는 API다 — 로컬(127.0.0.1)에서만 쓰고 응답을 앱 로그에 남기지 않는다.
모듈이 열리지 않았으면(IMPLEMENTED_STAGE·UOU_EVENT_HELPER_MODULES) 404 not_found.
이 라우터는 main.py에 등록하지 않았다 — 통합 갈래가 SPA 라우트보다 먼저 등록한다.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from app.api.deps import SEOUL, ApiError, load_settings
from app.api.events import _store
from app.contracts import RecipientsQuery, RecipientsView
from app.modules import registry
from app.notice import service
from app.notice.models import NoticeExportRequest, NoticeExportResult, NoticeView
from app.notice.recipients import RosterUnreadable

router = APIRouter(prefix="/api/events", tags=["notice"])


def _now(request: Request) -> datetime:
    """지금 시각(서울). 시험은 app.state.now로 바꿀 수 있다."""
    fn = getattr(request.app.state, "now", None)
    return fn() if fn is not None else datetime.now(SEOUL)


def _open(request: Request, event_id: str):
    registry.require_enabled(service.MODULE, "참석자 안내 기능이 아직 열리지 않았습니다")
    store, settings = _store(request)
    event, name = store.get(event_id)
    return event, store.root / name, settings


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except RosterUnreadable as e:
        raise ApiError(422, "invalid", str(e)) from e
    except service.NoticeError as e:
        raise ApiError(422, "invalid", str(e)) from e


@router.get("/{event_id}/notice", response_model=NoticeView)
def get_notice(request: Request, event_id: str) -> NoticeView:
    event, folder, _ = _open(request, event_id)
    return _guard(service.notice_view, event, folder, _now(request))


@router.post("/{event_id}/notice/recipients", response_model=RecipientsView)
def post_recipients(request: Request, event_id: str, body: RecipientsQuery) -> RecipientsView:
    event, folder, _ = _open(request, event_id)
    return _guard(service.recipients_view, event, folder, body)


@router.post("/{event_id}/notice/export", response_model=NoticeExportResult)
def post_export(request: Request, event_id: str, body: NoticeExportRequest) -> NoticeExportResult:
    event, folder, _ = _open(request, event_id)
    profile = load_settings(request).profile
    return _guard(service.export_csv, event, folder, body, profile, _now(request))


@router.get("/{event_id}/notice/files/{name}")
def get_file(request: Request, event_id: str, name: str) -> FileResponse:
    _, folder, _ = _open(request, event_id)
    try:
        path = service.resolve_file(folder, name)
    except FileNotFoundError as e:
        raise ApiError(404, "not_found", "파일을 찾을 수 없습니다") from e
    return FileResponse(path, media_type="text/csv; charset=utf-8", filename=path.name,
                        headers={"Cache-Control": "no-store"})
