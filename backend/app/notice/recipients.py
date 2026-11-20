"""받는 사람 목록 — 대상군·골라 보내기·거르개와 제외 규칙(docs/stage3-design.md 3-5).

명단(private/roster/roster.json, RosterFile)을 읽기만 한다. 명단 갈래(roster)가 아직 없어도 계약 모델만으로 돈다.

제외(RecipientsView.excluded 사유):
- '불참': attendance == '불참'
- '연락 미동의': consent['연락'] == '미동의'(2-4대로 연락처가 비어 있는 것이 정상)
- '연락처 없음': 휴대전화·이메일이 모두 빔
- '형식 오류': 값은 있으나 휴대전화·이메일 형식이 모두 맞지 않음
'모름'(동의 확인 안 됨)은 목록에 남기고 consent_unknown으로 센다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.contracts import Attendee, NoticeAudience, NoticeInputs, RecipientsQuery, RecipientsView, RosterFile
from app.privacy.patterns import EMAIL_RE, PHONE_MOBILE_RE
from app.roster import store as rs

ONSITE_LABEL = "현장 서명부"     # 당일 현장 추가자 출처 label(2-10)
EXCLUDE_ABSENT = "불참"
EXCLUDE_NO_CONSENT = "연락 미동의"
EXCLUDE_NO_CONTACT = "연락처 없음"
EXCLUDE_BAD_FORMAT = "형식 오류"


# 명단 읽기는 명단(B) 갈래 app.roster.store 하나로 모았다(통합). 예외도 같은 것이다.
RosterUnreadable = rs.RosterInvalid


def load_roster(folder: Path) -> RosterFile:
    """행사 명단. 없으면 빈 명단. 깨졌으면 RosterUnreadable."""
    return rs.read(folder)


# ---- 고르기 ------------------------------------------------------------------------

def in_audience(a: Attendee, aud: NoticeAudience) -> bool:
    """대상군 = 구분(categories)과 표지(tags, 하나라도 맞으면)의 조합. 둘 다 비면 아무도 없다."""
    if not aud.categories and not aud.tags:
        return False
    if aud.categories and a.category not in aud.categories:
        return False
    if aud.tags and not (set(aud.tags) & set(a.tags)):
        return False
    return True


def onsite_ids(roster: RosterFile) -> set[str]:
    """당일 현장 추가자 — 출처가 화면 직접 입력(manual)이고 label이 '현장 서명부'인 사람."""
    src = {s.id for s in roster.sources if s.file_kind == "manual" and s.label.strip() == ONSITE_LABEL}
    return {a.id for a in roster.attendees if src & set(a.sources)}


class UnknownAudience(ValueError):
    pass


def select(roster: RosterFile, query: RecipientsQuery, inputs: NoticeInputs, *,
           sent_ids: set[str] | None = None, last_export_at: datetime | None = None) -> list[Attendee]:
    """질의에 맞는 사람(제외 전). 순서는 명단 순서.

    - attendee_ids가 있으면 그 사람들(골라 보내기). 없고 audience가 있으면 그 대상군. 둘 다 없으면 명단 전체.
    - 거르개: seat_changed_since(기준 since, 없으면 마지막 내보내기 시각), onsite_added, not_sent(내보낸 기록 기준).
    """
    people = list(roster.attendees)
    if query.attendee_ids:
        want = set(query.attendee_ids)
        people = [a for a in people if a.id in want]
    elif query.audience is not None:
        aud = next((x for x in inputs.audiences if x.key == query.audience), None)
        if aud is None:
            raise UnknownAudience(f"없는 대상군입니다: {query.audience}")
        people = [a for a in people if in_audience(a, aud)]
    if query.filter == "seat_changed_since":
        since = query.since or last_export_at
        people = [a for a in people if a.seat_changed_at is not None
                  and (since is None or a.seat_changed_at > since)]
    elif query.filter == "onsite_added":
        ids = onsite_ids(roster)
        people = [a for a in people if a.id in ids]
    elif query.filter == "not_sent":
        sent = sent_ids or set()
        people = [a for a in people if a.id not in sent]
    return people


# ---- 제외·목록 ----------------------------------------------------------------------

def valid_phone(a: Attendee) -> str:
    """문자로 보낼 수 있는 휴대전화(정규화 값). 아니면 ''."""
    p = a.phone.strip()
    return p if p and PHONE_MOBILE_RE.fullmatch(p) else ""


def valid_email(a: Attendee) -> str:
    e = a.email.strip()
    return e if e and EMAIL_RE.fullmatch(e) else ""


@dataclass
class Split:
    included: list[Attendee] = field(default_factory=list)
    excluded: dict[str, int] = field(default_factory=dict)
    consent_unknown: int = 0

    def _out(self, reason: str) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + 1


def split(people: list[Attendee], channel: str | None = None) -> Split:
    """제외 규칙을 적용한다. channel('문자'·'메일')을 주면 그 채널로 보낼 수 없는 사람도 뺀다."""
    out = Split()
    for a in people:
        if a.attendance == "불참":
            out._out(EXCLUDE_ABSENT)
            continue
        consent = a.consent_for("연락")
        if consent == "미동의":
            out._out(EXCLUDE_NO_CONSENT)
            continue
        phone, email = valid_phone(a), valid_email(a)
        if channel == "문자":
            ok, raw = bool(phone), a.phone.strip()
        elif channel == "메일":
            ok, raw = bool(email), a.email.strip()
        else:
            ok, raw = bool(phone or email), (a.phone + a.email).strip()
        if not ok:
            out._out(EXCLUDE_BAD_FORMAT if raw else EXCLUDE_NO_CONTACT)
            continue
        if consent == "모름":
            out.consent_unknown += 1
        out.included.append(a)
    return out


def view(audience: str | None, people: list[Attendee], personalized: bool) -> RecipientsView:
    """화면 전용 받는 사람 목록(저장하지 않음). 휴대전화·이메일은 중복 없이 명단 순서."""
    s = split(people)
    phones = list(dict.fromkeys(p for p in (valid_phone(a) for a in s.included) if p))
    emails = list(dict.fromkeys(e for e in (valid_email(a) for a in s.included) if e))
    return RecipientsView(audience=audience, phones=phones, emails=emails, excluded=s.excluded,
                          consent_unknown=s.consent_unknown, personalized=personalized)
