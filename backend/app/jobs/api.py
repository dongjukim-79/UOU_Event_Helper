"""작업 API(stage2-design 7-2). main.py 등록은 통합 단계가 한다 — SPA 경로보다 먼저 include_router 할 것.

| GET    /api/jobs/{job_id}         | JobView (OpenAI 호환 서버 대기 수 갱신) |
| GET    /api/events/{id}/jobs      | 이 행사의 진행 중 작업 |
| DELETE /api/jobs/{job_id}         | 취소 → 멈출 때까지 잠깐 기다린 뒤 JobView |

작업을 만드는 쪽(문서 생성·내보내기·예산 제안)은 H가 `get_manager(request)`로 관리자를 얻어
`submit()`하고, 겹치면 `conflict_error()`로 409 'job'을 낸다.
"""
from __future__ import annotations

import threading

from fastapi import APIRouter, FastAPI, Request

from app.api.deps import ApiError
from app.contracts import JobView
from app.jobs.manager import JobConflict, JobManager, JobNotFound

router = APIRouter(tags=["jobs"])

_guard = threading.Lock()


def manager_for(app: FastAPI) -> JobManager:
    """앱마다 관리자 하나(app.state.jobs). 시험은 미리 넣어 둔 관리자를 쓸 수 있다."""
    with _guard:
        m = getattr(app.state, "jobs", None)
        if m is None:
            m = app.state.jobs = JobManager()
        return m


def get_manager(request: Request) -> JobManager:
    return manager_for(request.app)


def not_found_error(job_id: str) -> ApiError:
    return ApiError(404, "not_found", "작업을 찾을 수 없습니다 — 이미 끝났거나 앱을 다시 시작했습니다. 문서 화면을 새로고침하세요.")


def conflict_error(e: JobConflict) -> ApiError:
    return ApiError(409, "job", str(e))


@router.get("/api/jobs/{job_id}", response_model=JobView)
async def get_job(job_id: str, request: Request) -> JobView:
    try:
        return await get_manager(request).get_live(job_id)
    except JobNotFound:
        raise not_found_error(job_id) from None


@router.delete("/api/jobs/{job_id}", response_model=JobView)
async def cancel_job(job_id: str, request: Request) -> JobView:
    m = get_manager(request)
    try:
        # 주차 작업(kind parking·parking_session)은 래퍼가 다음 차량 경계에서 끝나기를 40초까지 기다린다(3단계 7-4).
        from app.parking.runner import cancel_timeout
        return await m.cancel_wait(job_id, timeout=cancel_timeout(m.get(job_id).kind))
    except JobNotFound:
        raise not_found_error(job_id) from None


@router.get("/api/events/{event_id}/jobs", response_model=list[JobView])
async def event_jobs(event_id: str, request: Request) -> list[JobView]:
    return await get_manager(request).list_event_live(event_id)
