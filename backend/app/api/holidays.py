"""내장 공휴일 보기 API — 설정 화면이 '앱에 든 공휴일(2026·2027년)'을 보여 줄 때 쓴다(읽기 전용).

| GET | /api/holidays | 내장 연도·갱신일·날짜 목록(이름 포함) |
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schedule import holidays as hol

router = APIRouter(prefix="/api/holidays", tags=["holidays"])


class HolidayItem(BaseModel):
    date: date
    name: str


class HolidayList(BaseModel):
    covered_years: list[int] = Field(default_factory=list)
    items: list[HolidayItem] = Field(default_factory=list)


@router.get("", response_model=HolidayList)
def get_holidays() -> HolidayList:
    items = [HolidayItem(date=d, name=n) for d, n in sorted(hol.HOLIDAY_NAMES.items())]
    return HolidayList(covered_years=list(hol.COVERED_YEARS), items=items)
