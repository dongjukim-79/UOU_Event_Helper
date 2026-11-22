"""event.json 모델 — 행사 1건의 기본정보(원본).

계산할 수 있는 값(합계, 요일, 소요 시간)은 저장하지 않는다. `derived` 함수들이 매번 계산한다.
필드를 추가하면 SCHEMA_VERSION을 올리고 store.py의 migrate()에 변환을 넣는다.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SCHEMA_VERSION = 2
# 2: BudgetItem.category·basis, ProgramItem.section·note·affiliation·topic 추가(docs/stage2-design.md 7-1)

# 특강은 2026-11-22에 더했다(옛 저장 값은 그대로 읽힌다 — 새 값만 늘었다)
EventKind = Literal["세미나", "특강", "공유회", "경진대회", "설명회", "워크숍", "기타"]
VenueKind = Literal["강의실", "회의실", "강당", "해송홀", "학생회관", "체육관", "외부", "기타"]

WEEKDAYS_KO = "월화수목금토일"


class Venue(BaseModel):
    name: str = ""
    kind: VenueKind = "기타"
    map_url: str | None = None


class Audience(BaseModel):
    description: str = ""
    capacity: int | None = Field(default=None, ge=0)
    external: bool = False  # 학외 참석자 포함 여부 (장소 신청 기한과는 무관: 교내 주최 행사는 7일 전)


class Organizer(BaseModel):
    department: str = ""
    co_hosts: list[str] = Field(default_factory=list)


class ProgramItem(BaseModel):
    start: str  # "HH:MM"
    end: str | None = None
    title: str
    owner: str = ""
    section: str = ""        # 1부/2부·휴식 같은 구획 (스키마 2)
    note: str = ""           # 비고·큐: 준비물·음향·화면 (스키마 2)
    affiliation: str = ""    # 발표 행의 소속 (스키마 2)
    topic: str = ""          # 발표 행의 주제 (스키마 2)

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        hh, _, mm = v.partition(":")
        if not (hh.isdigit() and mm.isdigit() and 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59 and len(mm) == 2):
            raise ValueError("시각은 HH:MM(24시각제) 형식이어야 합니다")
        return f"{int(hh):02d}:{mm}"


class BudgetItem(BaseModel):
    name: str
    unit_price: int = Field(ge=0)
    quantity: int = Field(ge=0)
    unit: str = ""
    note: str = ""
    category: str = ""       # 비목 — 있으면 예산표에 비목별 소계 행 (스키마 2)
    basis: str = ""          # 산출근거 보충. 곱하는 수(횟수·일수)는 넣지 않는다 (스키마 2)

    @property
    def amount(self) -> int:
        return self.unit_price * self.quantity


class Budget(BaseModel):
    source: str = ""
    items: list[BudgetItem] = Field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(i.amount for i in self.items)


class Event(BaseModel):
    schema_version: int = SCHEMA_VERSION
    id: str
    revision: int = 0
    title: str
    kind: EventKind = "기타"
    purpose: str = ""
    summary: str = ""
    starts_at: datetime  # timezone-aware, 기본 +09:00
    ends_at: datetime | None = None
    venue: Venue = Field(default_factory=Venue)
    audience: Audience = Field(default_factory=Audience)
    organizer: Organizer = Field(default_factory=Organizer)
    program: list[ProgramItem] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    template_bundle: str = "example-default"
    modules: list[str] = Field(default_factory=lambda: ["schedule"])
    notes: str = ""
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _check_times(self) -> "Event":
        if self.starts_at.tzinfo is None:
            raise ValueError("starts_at에는 시간대가 있어야 합니다")
        if self.ends_at is not None and self.ends_at < self.starts_at:
            raise ValueError("종료 시각이 시작 시각보다 빠릅니다")
        return self

    @property
    def start_date(self) -> date:
        return self.starts_at.date()


class EventInput(BaseModel):
    """만들기·수정 요청 본문. id·revision·시각 기록은 서버가 채운다."""

    title: str = Field(min_length=1)
    kind: EventKind = "기타"
    purpose: str = ""
    summary: str = ""
    starts_at: datetime
    ends_at: datetime | None = None
    venue: Venue = Field(default_factory=Venue)
    audience: Audience = Field(default_factory=Audience)
    organizer: Organizer = Field(default_factory=Organizer)
    program: list[ProgramItem] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    template_bundle: str = "example-default"
    modules: list[str] = Field(default_factory=lambda: ["schedule"])
    notes: str = ""


# ---- 계산값 ---------------------------------------------------------------

def weekday_ko(d: date) -> str:
    return WEEKDAYS_KO[d.weekday()]


def format_date_ko(d: date, with_weekday: bool = True) -> str:
    """학교 서식: '2026. 12. 4.(금)'"""
    s = f"{d.year}. {d.month}. {d.day}."
    return f"{s}({weekday_ko(d)})" if with_weekday else s


def derived(event: Event) -> dict:
    """AI에게 넘기거나 사실 대조에 쓰는 계산값. 저장하지 않는다."""
    d = event.start_date
    out: dict = {
        "date_text": format_date_ko(d),
        "weekday": weekday_ko(d),
        "start_time": event.starts_at.strftime("%H:%M"),
        "end_time": event.ends_at.strftime("%H:%M") if event.ends_at else None,
        "budget_total": event.budget.total,
        "budget_amounts": [i.amount for i in event.budget.items],
    }
    if event.ends_at:
        out["duration_minutes"] = int((event.ends_at - event.starts_at).total_seconds() // 60)
    return out


def get_field(event: Event, path: str):
    """'venue.name' 같은 점 경로로 값을 읽는다. 없으면 None."""
    cur: object = event
    for part in path.split("."):
        if cur is None:
            return None
        cur = getattr(cur, part, None)
    return cur
