"""개인정보 삭제 API(docs/stage3-design.md 7-2 끝, 7-3 8번).

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/privacy | PrivacyView(항목표 값 없이·기한 둘·보존 목록·삭제 기록·확인 문구) |
| POST | /api/events/{id}/privacy/settled | {on?: date, clear?: bool} 정산 완료 표시(on 없으면 오늘) → PrivacyView |
| POST | /api/events/{id}/privacy/purge | PurgeRequest → DeletionRecord. 확인 문구가 다르면 422 purge_confirm, 이 행사에 도는 작업이 있으면 409 job |
| GET | /api/events/{id}/privacy/alerts | 행사 화면용 기한 알림 list[str](값 없음, 통합 때 추가) |
| PUT | /api/events/{id}/privacy/retained | {path, completed_on?} 보존 스캔본의 결의 완결일 → PrivacyView (설계 7-2에 없던 것, 7-3 8번 '완결일 입력') |

이 라우터는 main.py에 등록하지 않았다 — 통합 갈래가 SPA 라우트보다 먼저 등록한다.
명단 값이 오가지 않는다(항목표·기록은 개수만). 응답을 앱 로그에 남기지 않는다.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import ApiError, load_settings, today
from app.api.events import _store
from app.contracts import DeletionRecord, PrivacyView, PurgeRequest
from app.modules import registry
from app.privacy import purge as pg
from app.privacy import service

router = APIRouter(prefix="/api/events", tags=["privacy"])


class SettledRequest(BaseModel):
    on: date | None = None        # 없으면 오늘
    clear: bool = False           # 표시 지우기


class RetainedDate(BaseModel):
    path: str                     # private/retained/ 아래 상대 경로(RetainedItem.path)
    completed_on: date | None = None


def _open(request: Request, event_id: str):
    registry.require_enabled("@roster", "개인정보 화면이 아직 열리지 않았습니다.")
    store, s = _store(request)
    event, name = store.get(event_id)
    return store, s, event, store.root / name


def _view(request: Request, store, s, event, folder) -> PrivacyView:
    try:
        return service.build_view(event, folder, today(request), store=store, events_root=s.events_root)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


@router.get("/{event_id}/privacy", response_model=PrivacyView)
def get_privacy(event_id: str, request: Request) -> PrivacyView:
    store, s, event, folder = _open(request, event_id)
    return _view(request, store, s, event, folder)


@router.post("/{event_id}/privacy/settled", response_model=PrivacyView)
def post_settled(event_id: str, request: Request, body: SettledRequest | None = None) -> PrivacyView:
    store, s, event, folder = _open(request, event_id)
    body = body or SettledRequest()
    on = None if body.clear else (body.on or today(request))
    try:
        service.mark_settled(event, folder, on, store=store)
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return _view(request, store, s, event, folder)


def _busy(request: Request, event_id: str) -> bool:
    jobs = getattr(request.app.state, "jobs", None)
    if jobs is None:
        return False
    try:
        return bool(jobs.list_event(event_id))
    except Exception:   # 작업 관리자 모양이 바뀌어도 삭제 자체는 막지 않는다
        return False


@router.post("/{event_id}/privacy/purge", response_model=DeletionRecord)
def post_purge(event_id: str, body: PurgeRequest, request: Request) -> DeletionRecord:
    store, s, event, folder = _open(request, event_id)
    try:
        pg.check_confirm(body.confirm)
        pg.normalize_scopes(body.scopes)
    except pg.PurgeConfirmError as e:
        raise ApiError(422, "purge_confirm", str(e)) from e
    except pg.UnknownScope as e:
        raise ApiError(422, "invalid", str(e)) from e
    if _busy(request, event_id):
        raise ApiError(409, "job", "이 행사에서 도는 작업(생성·출력·주차 등록)이 끝난 뒤에 지우세요.")
    settings = load_settings(request)
    try:
        out = service.run_purge(event, folder, body.scopes, body.confirm, store=store,
                                department=settings.profile.department, today=today(request))
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e
    # 확정·취소하지 않은 명단 원본 사본(행사 폴더 밖 앱 캐시, 민감 열 포함)도 이 행사 것은 지운다
    try:
        from app.roster import importer
        importer.discard_event(getattr(request.app.state, "roster_staging_dir", None), event_id)
    except OSError:
        pass
    return out.record


@router.put("/{event_id}/privacy/retained", response_model=PrivacyView)
def put_retained(event_id: str, body: RetainedDate, request: Request) -> PrivacyView:
    store, s, event, folder = _open(request, event_id)
    try:
        service.set_retained_completed(event, folder, body.path, body.completed_on)
    except FileNotFoundError as e:
        raise ApiError(404, "not_found", "보존 파일을 찾을 수 없습니다") from e
    return _view(request, store, s, event, folder)


@router.get("/{event_id}/privacy/alerts", response_model=list[str])
def get_privacy_alerts(event_id: str, request: Request) -> list[str]:
    """행사 화면용 기한 알림만(값 없음). 행사 화면이 PrivacyView 전체를 읽지 않게 따로 둔다(통합 때 추가)."""
    return privacy_alerts(request, event_id)


def privacy_alerts(request: Request, event_id: str) -> list[str]:
    """행사 화면(통합 갈래)이 부르는 기한 알림 훅. 값 없음."""
    store, _s, event, folder = _open(request, event_id)
    return service.alerts(event, folder, today(request))
