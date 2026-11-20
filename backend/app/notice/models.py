"""안내 갈래 화면·내보내기 모델. 계약(contracts.py)의 NoticeInputs·RecipientsQuery·RecipientsView를 쓰고,
화면 묶음·내보내기 요청·기록만 여기 둔다(값 없는 숫자·문안만 — 연락처 목록은 RecipientsView로만 나간다).
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.contracts import ChangeItem, Finding, RecipientsQuery

Channel = Literal["문자", "메일"]


class NoticeText(BaseModel):
    """대상군·채널 하나의 공통 문안(〔받는분〕은 지움). 받는 사람별 칸이 남으면 personalized."""
    channel: Channel
    subject: str = ""
    text: str
    personalized: bool = False
    bytes: int | None = None              # 문자만: 공통 문안 바이트 수(좌석 칸은 명단의 가장 긴 좌석으로)


class AudienceStatus(BaseModel):
    key: str
    label: str
    channels: list[Channel] = Field(default_factory=list)
    recipients: int = 0                   # 받는 사람 수(제외 뒤)
    excluded: dict[str, int] = Field(default_factory=dict)
    consent_unknown: int = 0
    seat_missing: int = 0                 # 좌석 칸이 있는데 좌석이 빈 받는 사람 수
    texts: list[NoticeText] = Field(default_factory=list)


class NoticeExportEntry(BaseModel):
    """private/outputs/notice/exports.jsonl 한 줄. 이름·연락처 없음(attendee id만)."""
    at: datetime
    channel: Channel
    audience: str | None = None
    filter: str | None = None
    selected: bool = False                # 사람을 골라 보냄
    attendee_ids: list[str] = Field(default_factory=list)
    file: str = ""
    roster_hash: str = ""                 # 그 수신자의 받는 사람 필드 HMAC(app.changes.record_output). 옛 기록은 다른 식
    roster_revision: int = 0


class NoticeExportSummary(BaseModel):
    at: datetime
    channel: Channel
    audience: str | None = None
    filter: str | None = None
    selected: bool = False
    count: int = 0
    file: str = ""
    change: ChangeItem | None = None      # 그때 내보낸 수신자 기준 바뀜 항목(app.changes, batch = file)


class NoticeView(BaseModel):
    """GET /api/events/{id}/notice — 안내 화면(로컬). 연락처 값은 담지 않는다."""
    has_document: bool = False
    audiences: list[AudienceStatus] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    exports: list[NoticeExportSummary] = Field(default_factory=list)
    night: bool = False                   # 21시~08시: '야간 발송 주의'(편의 표시, 법적 의무 아님)
    roster_revision: int = 0


class NoticeExportRequest(BaseModel):
    """POST /api/events/{id}/notice/export — 받는 사람별 문안 CSV."""
    query: RecipientsQuery = Field(default_factory=RecipientsQuery)
    channel: Channel = "문자"
    text_audience: str | None = None      # 어느 대상군 문안을 쓸지. None이면 query.audience
    custom_line: str = Field(default="", max_length=500)   # 공통 짧은 문안(AI 없음). 있으면 대상군 문안 대신


class NoticeExportResult(BaseModel):
    file: str
    count: int
    personalized: bool
    excluded: dict[str, int] = Field(default_factory=dict)
    findings: list[Finding] = Field(default_factory=list)
    night: bool = False
