"""생성 작업 관리자(2단계 C 단위). 작업 본문은 콜러블로 받는다 — 무엇을 만드는지는 H 파이프라인이 정한다."""
from app.jobs.manager import (
    DEPENDENCY_FAILED, TERMINAL, JobBody, JobConflict, JobContext, JobManager, JobNotFound,
)

__all__ = ["DEPENDENCY_FAILED", "TERMINAL", "JobBody", "JobConflict", "JobContext", "JobManager", "JobNotFound"]
