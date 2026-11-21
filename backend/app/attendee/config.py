"""페이지 설정 짓기 — 로컬 outputs/<모듈>/inputs.json + event.json 사실 → 웹 앱 op=config 본문
(docs/stage5-design.md 2-5·2-6·2-11·4-2, 질문 28).

이 모듈은 **명단을 읽지 않는다**(2-11, 완료 조건 6). 명단 인원이 필요한 기본값(서명·만족도 건수 상한)은 호출자가
`roster_count`(숫자 하나)로 넘긴다. 보내는 값은 행사 사실·문항·시간 창·상한·정원·공개 토큰 해시·개인 링크 판·
삭제 기한·동의 문구에 끼울 값뿐이고, 공개 토큰 원문·관리 열쇠·행사 폴더 id는 넣지 않는다.

웹 앱 스크립트 속성 하나는 UTF-8 8,500바이트 이하여야 한다(4-2). 웹 앱이 `ev:<e>`(설정)·`q:<e>:<종류>`(문항)에
나눠 두므로 이 둘을 같은 직렬화(공백 없는 JSON, ensure_ascii=False)로 미리 재서 넘으면 PageTooLarge(422
page_too_large)를 낸다.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from app.attendee.tokens import MODULE_ACCESS, token_hash
from app.contracts import (ACCESS_PARAM, ATTENDEE_PAGE_INPUTS, ATTENDEE_PAGE_KIND, PAGE_ID_RE, AttendeePageSettings,
                           EsignInputs, Finding, PageCommon, RecruitPageInputs, SurveyInputs)
from app.events.schema import Event

CONFIG_FORMAT = 1
PROPERTY_LIMIT_BYTES = 8_500
# 동의·고지 문구 틀 판(문구 원문은 웹 앱 Page.html이 판과 함께 가진다, 4-2). 문구를 바꾸면 올린다
CONSENT_TEMPLATE = "consent-2"   # 2: 모집 수집·이용 목적에 '결과 보고(학내)'(7단계 P-2, Page.html 판 2)

# 질문 28 기본값
DEFAULT_MAX = 500
RECRUIT_CAPACITY_FACTOR = 2
SIGN_MARGIN = timedelta(minutes=30)
SURVEY_OPEN_BEFORE_END = timedelta(minutes=30)
SURVEY_DAYS = timedelta(days=7)
PURGE_AFTER = timedelta(days=7)
LINK_EXPIRES_AFTER_END = timedelta(minutes=30)

_WEEKDAYS = "월화수목금토일"


# 속성 이름 → 화면 문구(PageTooLarge). i1·i2는 행사 소개 페이지 화면 내용(docs/event-page-design.md 6-1)
PROP_LABELS = {"questions": "문항", "i1": "소개 페이지 첫 화면·안내 내용", "i2": "소개 페이지 소개글·일정"}


class PageTooLarge(Exception):
    """웹 앱 속성 하나가 8,500바이트를 넘음(422 page_too_large)."""

    def __init__(self, prop: str, size: int):
        self.prop = prop
        self.size = size
        what = PROP_LABELS.get(prop, "페이지 설정")
        super().__init__(f"{what}이 웹 앱 저장 한도({PROPERTY_LIMIT_BYTES:,}바이트)를 넘습니다({size:,}바이트). "
                         "문항·안내 글자 수를 줄이세요.")


class PageGate(Exception):
    """올리기를 막는 조건(409 page_gate). findings에 이유(오류 수준)를 담는다."""

    def __init__(self, findings: list[Finding]):
        self.findings = findings
        super().__init__(" / ".join(f.message for f in findings) or "페이지를 올릴 수 없습니다.")


def prop_bytes(obj: Any) -> int:
    """웹 앱이 속성에 넣는 직렬화와 같은 방식으로 UTF-8 바이트 수를 잰다."""
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def check_sizes(page_config: dict[str, Any]) -> None:
    for prop in ("settings", "questions"):
        n = prop_bytes(page_config.get(prop, {} if prop == "settings" else []))
        if n > PROPERTY_LIMIT_BYTES:
            raise PageTooLarge(prop, n)


def check_prop_sizes(props: dict[str, Any]) -> dict[str, int]:
    """속성 이름 → 값을 각각 재어 8,500바이트를 넘으면 PageTooLarge. 잰 바이트 수를 돌려준다(행사 소개 ev·i1·i2)."""
    sizes: dict[str, int] = {}
    for prop, value in props.items():
        n = prop_bytes(value)
        if n > PROPERTY_LIMIT_BYTES:
            raise PageTooLarge(prop, n)
        sizes[prop] = n
    return sizes


# ---- 시간 창·상한 기본값(질문 28) ----------------------------------------------------

def _end(event: Event) -> datetime:
    return event.ends_at or event.starts_at


def end_time(event: Event) -> datetime:
    """행사 종료 시각 — ends_at, 없으면 starts_at(행사 소개 '종료' 배지·열림 기간·.ics DTEND가 같은 규칙, 2-2)."""
    return _end(event)


def window(module: str, event: Event, inputs: PageCommon) -> tuple[datetime | None, datetime | None]:
    w = inputs.window
    if module == "recruit_page":
        assert isinstance(inputs, RecruitPageInputs)
        return w.opens_at, w.closes_at or inputs.deadline
    if module == "esign":
        return (w.opens_at or event.starts_at - SIGN_MARGIN, w.closes_at or _end(event) + SIGN_MARGIN)
    if module == "survey":
        return (w.opens_at or _end(event) - SURVEY_OPEN_BEFORE_END, w.closes_at or _end(event) + SURVEY_DAYS)
    raise ValueError("참석자 페이지 모듈이 아닙니다")


def max_responses(module: str, inputs: PageCommon, roster_count: int | None) -> int:
    if inputs.max_responses:
        return inputs.max_responses
    if module == "recruit_page":
        assert isinstance(inputs, RecruitPageInputs)
        return inputs.capacity * RECRUIT_CAPACITY_FACTOR if inputs.capacity else DEFAULT_MAX
    if roster_count:
        return int(roster_count * 1.5) + 50
    return DEFAULT_MAX


def purge_by(module: str, event: Event, inputs: PageCommon) -> datetime | None:
    if inputs.purge_by:
        return inputs.purge_by
    _, closes = window(module, event, inputs)
    return closes + PURGE_AFTER if closes else None


def link_expires(event: Event, inputs: EsignInputs) -> datetime:
    return inputs.link_expires_at or _end(event) + LINK_EXPIRES_AFTER_END


# ---- 표시 글 ------------------------------------------------------------------------

def when_text(event: Event) -> str:
    s = event.starts_at
    out = f"{s.year}. {s.month}. {s.day}.({_WEEKDAYS[s.weekday()]}) {s:%H:%M}"
    e = event.ends_at
    if e:
        out += f"~{e:%H:%M}" if e.date() == s.date() else f" ~ {e.year}. {e.month}. {e.day}.({_WEEKDAYS[e.weekday()]}) {e:%H:%M}"
    return out


def _date_text(dt: datetime | None) -> str:
    return f"{dt.year}. {dt.month}. {dt.day}." if dt else ""


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# ---- 검사(올리기 관문) -----------------------------------------------------------------

def gate_findings(module: str, event: Event, inputs: PageCommon, settings: AttendeePageSettings, *,
                  now: datetime, roster_count: int | None = None) -> list[Finding]:
    """[페이지 올리기]·접수 상태 바꾸기를 막는 것(오류)과 알릴 것(주의). 6-1·6-2·6-3·6-4 중 입력만으로 보는 것."""
    out: list[Finding] = []
    err = lambda kind, msg: out.append(Finding(level="오류", kind=kind, message=msg))  # noqa: E731
    warn = lambda kind, msg: out.append(Finding(level="주의", kind=kind, message=msg))  # noqa: E731
    if not settings.google_contact.strip():
        err("국외 보관", "국외 보관 고지의 '이전받는 자 연락처'가 비었습니다. 설정 화면에서 확인해 넣으세요.")
    if module in ("recruit_page", "esign") and inputs.under14:
        err("동의", "만 14세 미만 참석 행사입니다. 웹 신청·전자서명을 열지 않고 종이 동의서(법정대리인 서명)를 쓰세요.")
    if inputs.status == "open" and inputs.test_checked_at is None:
        err("시험 제출", "실제 주소로 시험 제출 1건을 넣고 가져오기에서 확인한 뒤에 접수를 열 수 있습니다.")
    opens, closes = window(module, event, inputs)
    if module == "recruit_page":
        assert isinstance(inputs, RecruitPageInputs)
        if closes is None:
            err("접수 기간", "모집 마감 일시가 없습니다.")
        elif inputs.status != "closed":
            if closes > event.starts_at:
                err("접수 기간", "모집 마감이 행사 시작보다 뒤입니다.")
            if closes < now:
                err("접수 기간", "모집 마감 일시가 이미 지났습니다.")
    if module == "esign":
        assert isinstance(inputs, EsignInputs)
        if opens and closes and (opens > event.starts_at or closes < _end(event)):
            err("접수 기간", "전자서명 접수 시간이 행사 시간을 덮지 않습니다.")
        if inputs.personal_links:
            if roster_count == 0:
                err("서명 대조", "명단이 비었는데 개인 서명 링크를 켰습니다.")
            if link_expires(event, inputs) < _end(event):
                err("접수 기간", "개인 링크 만료가 행사 종료보다 앞입니다.")
        if not (inputs.shared_qr or inputs.personal_links or inputs.kiosk):
            err("서명 대조", "공용 QR·개인 링크·현장 모드 가운데 하나는 켜야 합니다.")
    if module == "survey":
        assert isinstance(inputs, SurveyInputs)
        scales = [q for q in inputs.questions if q.kind == "scale5"]
        if not scales:
            err("응답 형식", "척도(5점) 문항이 없습니다.")
        if len(inputs.questions) > 30:
            warn("응답 형식", "문항이 30개를 넘습니다. 응답률이 떨어질 수 있습니다.")
    if opens and closes and opens >= closes:
        err("접수 기간", "접수 시작이 끝보다 늦습니다.")
    return out


def ensure_publishable(findings: list[Finding]) -> None:
    errors = [f for f in findings if f.level == "오류"]
    if errors:
        raise PageGate(errors)


# ---- 본문 짓기 ------------------------------------------------------------------------

def consent_version(kind: str, consent: dict[str, Any]) -> str:
    """동의·고지 문구 판(문구 틀 판 + 끼울 값의 해시 앞 8자, 2-8 '동의 기록')."""
    raw = json.dumps({"template": CONSENT_TEMPLATE, "kind": kind, **consent}, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def build_page_config(module: str, event: Event, inputs: PageCommon, settings: AttendeePageSettings, *,
                      contact: str, roster_count: int | None = None, parking: bool = False,
                      status: str | None = None) -> dict[str, Any]:
    """op=config 인자(관리 열쇠·op 제외)를 짓는다: {"e", "page", "status", "settings", "questions"}.

    contact는 문의처(부서명 + 부서 대표 전화, 4단계 질문 23). 명단·개인정보를 인자로 받지 않는다.
    PageTooLarge를 낼 수 있다. 관문 검사는 gate_findings/ensure_publishable이 따로 한다.
    """
    if module not in ATTENDEE_PAGE_INPUTS:
        raise ValueError("참석자 페이지 모듈이 아닙니다")
    if ATTENDEE_PAGE_KIND[module] == "info":
        raise ValueError("행사 소개 본문은 attendee.event_page.build_body가 짓습니다")
    if not isinstance(inputs, ATTENDEE_PAGE_INPUTS[module]):
        raise TypeError("모듈 입력 모양이 다릅니다")
    if not PAGE_ID_RE.fullmatch(inputs.page_id or ""):
        raise ValueError("페이지 id가 없습니다(tokens.ensure_tokens를 먼저 부르세요)")
    kind = ATTENDEE_PAGE_KIND[module]
    opens, closes = window(module, event, inputs)
    pb = purge_by(module, event, inputs)
    dept = event.organizer.department.strip()
    token_hashes = {ACCESS_PARAM[k]: token_hash(inputs.tokens[k]) for k in MODULE_ACCESS[module] if inputs.tokens.get(k)}
    prev = [{"p": ACCESS_PARAM[p.kind], "h": token_hash(p.token), "until": p.until.isoformat()}
            for p in inputs.prev_tokens if p.kind in MODULE_ACCESS[module]]
    consent = {
        "dept": dept,
        "contact": contact,
        "google_contact": settings.google_contact.strip(),
        "purge_by_text": _date_text(pb),
    }
    settings_obj: dict[str, Any] = {
        "fmt": CONFIG_FORMAT,
        "kind": kind,
        "facts": {
            "title": event.title,
            "when": when_text(event),
            "starts_at": event.starts_at.isoformat(),
            "ends_at": _iso(event.ends_at),
            "venue": event.venue.name,
            "dept": dept,
            "contact": contact,
        },
        "window": {"from": _iso(opens), "to": _iso(closes)},
        "max": max_responses(module, inputs, roster_count),
        "rate": settings.rate_per_min,
        "purge_by": _iso(pb),
        "under14": inputs.under14,
        "tokens": token_hashes,
        "prev": prev,
        "consent": {**consent, "version": consent_version(kind, consent)},
    }
    questions: list[dict[str, Any]] = []
    if isinstance(inputs, RecruitPageInputs):
        settings_obj["apply"] = {
            "intro": inputs.intro,
            "mode": inputs.attendance_mode,
            "capacity": inputs.capacity,
            "on_full": inputs.on_full,
            "deadline": _iso(inputs.deadline),
            "ask": {"position": inputs.ask_position, "phone": inputs.ask_phone, "email": inputs.ask_email,
                    "car": parking if inputs.ask_car is None else inputs.ask_car},
            "parking": parking,
            "sub_events": list(inputs.sub_events),
        }
        questions = [{"id": q.id, "label": q.label, "kind": q.kind, "options": list(q.options), "required": q.required}
                     for q in inputs.questions]
    elif isinstance(inputs, EsignInputs):
        settings_obj["sign"] = {
            "shared": inputs.shared_qr,
            "personal": inputs.personal_links,
            "link_v": inputs.link_version,
            "link_exp": link_expires(event, inputs).isoformat() if inputs.personal_links else None,
            "kiosk": inputs.kiosk,
            "kiosk_idle": inputs.kiosk_idle_sec,
            "offlist": inputs.allow_offlist,
        }
    elif isinstance(inputs, SurveyInputs):
        settings_obj["survey"] = {"label_set": inputs.label_set, "groups": list(inputs.groups)}
        questions = [{"id": q.id, "kind": q.kind, "label": q.label, "group": q.group, "options": list(q.options),
                      "low_reason": q.low_reason} for q in inputs.questions]
    body = {"e": inputs.page_id, "page": kind, "status": status or inputs.status,
            "settings": settings_obj, "questions": questions}
    check_sizes(body)
    return body
