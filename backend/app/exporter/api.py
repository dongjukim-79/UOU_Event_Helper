"""내보내기 점검 API. 통합 단계가 main.py에 `app.include_router(exporter.api.router)`로 등록한다.

GET /api/exporter/check — Node·kordoc·Chromium 상태(docs/stage2-design.md 5-3, 7-2).
동기 함수로 둔다: Playwright 동기 API는 이벤트 루프 안에서 부를 수 없어 FastAPI 스레드풀에서 돌린다.
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import load_settings
from app.exporter.check import ExporterCheck, run_check

router = APIRouter(prefix="/api/exporter", tags=["exporter"])


@router.get("/check", response_model=ExporterCheck)
def exporter_check(request: Request) -> ExporterCheck:
    s = load_settings(request)
    return run_check(s.exporter.node_path)
