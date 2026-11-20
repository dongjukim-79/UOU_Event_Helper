"""장소 규칙 표 API — 장소 확보 화면에 규정 시설의 기한·경유·제출처를 조문과 함께 보여 준다(3-4).

main.py 등록은 통합 단계가 한다. 읽기 전용이고 행사 정보를 받지 않는다.
"""
from __future__ import annotations

from fastapi import APIRouter

from app.blocks.venue_rules import rules_table

router = APIRouter(prefix="/api/venue-rules", tags=["venue"])


@router.get("")
def list_venue_rules() -> list[dict]:
    """규정에 있는 시설(해송홀·학생회관·체육관)의 신청 기한·경유·제출처·근거 조문."""
    return rules_table()
