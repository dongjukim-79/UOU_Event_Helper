"""모집 페이지(recruit_page) — 페이지 설정·올리기·접수 상태·응답 가져오기·명단 반영·대기 목록·포스터 QR 연결
(docs/stage5-design.md 3-1·2-6·2-7·2-9·6-2·6-6, 질문 4·5·10·19·20·21·22·23·30).

AI를 쓰지 않는다(질문 23). 웹 앱 호출은 attendee.webapp.WebappClient, 보내는 본문은 attendee.config.build_page_config
(명단을 읽지 않음, 2-11)만 짓는다. 이 모듈은 명단 값을 웹 앱으로 보내지 않는다.

흐름
- 입력 저장(PUT inputs): 사용자 문항 최대 5개(고르기 → 명단 tags, 짧은 글 → private/roster/extra.json), 문항·부대행사
  이름에 민감 낱말(주민·생년·주소·계좌·학번 …, 3단계 columns.SENSITIVE_HEADS)이 있으면 저장을 막는다(질문 19).
- [페이지 올리기]·접수 상태(draft → test → open → closed): 관문 검사(오류면 409 page_gate) → ping 판 확인(409
  webapp_version) → op=config. closed는 판과 무관한 op=close. open은 시험 신청을 가져와 확인한 뒤에만(질문 22).
- [응답 가져오기](작업 kind attendee_page): op=export 쪽 단위(after_seq 커서) → validate_export(6-5) → 시험 행은
  바로 구글에서 지우고 시험 확인 시각을 적음 → rows.webapp_to_import → staging '<id>.webapp.json' + 곁 자료(.extra) →
  3단계 미리보기. 같은 import id로 /api/events/{id}/roster/imports/{import_id}/preview·commit이 이어진다.
- 확정 직후(after_commit): 짧은 글·동의 메타를 extra.json, 대기자를 waitlist.json(명단 밖, 질문 20)에 쓰고, 가져오기
  커서(last_seq)를 옮기고, 가져온 접수 번호를 구글 쪽에서 지운 뒤(op=purge) 삭제 기록(remote:webapp)을 값 없이 남긴다.
- [명단으로 올리기]: 대기자 한 명을 명단에 넣는다(출처 키 w|root — 다음 가져오기에서 같은 사람).
- 4단계 연결: 포스터 qr_url이 비었을 때만 모집 주소로 채운다(다른 주소면 묻는다, 질문 30). 행사 소개 페이지 주소면
  바꾸기를 권하지 않는다. 공개 토큰을 바꾸면 행사 소개 웹 앱판도 다시 올린다(docs/event-page-design.md 6-4·6-6).

값(이름·연락처·접수 번호)은 로그·예외 문구에 넣지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from app import privacy
from app.attendee import config as page_config
from app.attendee import rows as att_rows
from app.attendee import tokens
from app.attendee import validate as att_validate
from app.attendee import webapp
from app.contracts import (RID_RE, AttendeePageSettings, AttendeePageView, Finding, RecruitPageInputs, RosterFile,
                           RosterImportPreview, WaitlistEntry, WaitlistFile)
from app.events.schema import Event
from app.events.store import KST, atomic_write_text, now_kst
from app.roster import columns as roster_columns
from app.roster import importer
from app.roster import normalize as nz
from app.roster import reader
from app.roster import store as rs

log = logging.getLogger(__name__)

MODULE = "recruit_page"
KIND = "apply"
ACCESS = "apply"
INPUTS_FILE = "inputs.json"
META_FILE = "meta.json"
EXTRA_FILE = "extra.json"
WAITLIST_SOURCE_LABEL = "모집 대기자 올리기"
DEADLINE_TIME = time(18, 0)                 # 질문 20: 마감 기본 = recruit_close 날짜 18:00
EXPORT_PAGE = 100                            # 쪽당 건수(2-7)
MAX_PAGES = 200                              # 한 번 가져오기의 쪽 상한(100 × 200 = 2만 건, 명단 상한과 같음)
PURGE_CHUNK = 1000                           # op=purge rids 상한(gas 갈래)
QUESTION_IDS = ("q1", "q2", "q3", "q4", "q5")
OPTION_MAX = 40
# 민감 낱말(질문 19). 3단계 열 사전에 없는 문항 문구 낱말을 덧붙인다
_EXTRA_SENSITIVE = ("주민번호", "생년월일", "주소", "계좌", "학번", "여권", "카드번호", "비밀번호")

Status = Literal["draft", "test", "open", "closed"]


class RecruitError(ValueError):
    """입력·상태 오류(422 invalid 또는 409 code). 메시지에 값은 넣지 않는다."""

    def __init__(self, message: str, *, status: int = 422, code: str = "invalid"):
        super().__init__(message)
        self.status = status
        self.code = code


# ---- 경로·읽기·쓰기 ------------------------------------------------------------------

def module_dir(folder: Path) -> Path:
    return Path(folder) / "outputs" / MODULE


def inputs_path(folder: Path) -> Path:
    return module_dir(folder) / INPUTS_FILE


def meta_path(folder: Path) -> Path:
    return module_dir(folder) / META_FILE


def extra_path(folder: Path) -> Path:
    """짧은 글 답·동의 메타(국외 보관·14세·문구 판) — 명단 삭제 범위(private/roster) 안."""
    return privacy.roster_dir(Path(folder)) / EXTRA_FILE


def read_inputs(folder: Path, strict: bool = True) -> RecruitPageInputs:
    p = inputs_path(folder)
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return RecruitPageInputs()
    try:
        return RecruitPageInputs.model_validate_json(raw)
    except (ValidationError, ValueError) as e:
        if strict:
            raise RecruitError("모집 페이지 입력(inputs.json)이 손상됐습니다. 입력을 다시 저장하세요.") from e
        return RecruitPageInputs()


def file_sha(folder: Path) -> str:
    try:
        return hashlib.sha256(inputs_path(folder).read_bytes()).hexdigest()
    except OSError:
        return ""


def write_inputs(folder: Path, inputs: RecruitPageInputs) -> str:
    text = inputs.model_dump_json(indent=2) + "\n"
    atomic_write_text(inputs_path(folder), text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RecruitMeta(BaseModel):
    """outputs/recruit_page/meta.json — 값 없음(해시·시각·건수만)."""
    published_at: datetime | None = None
    config_sha256: str = ""                    # 올린 페이지 설정(status 제외) 해시 — 바뀜 판정
    remote_count: int | None = None            # 마지막으로 본 구글 쪽 남은 응답(op=count)
    remote_valid: int | None = None            # 마지막으로 본 유효 신청 수
    counted_at: datetime | None = None
    last_pulled_at: datetime | None = None
    last_purge_error: str = ""                 # 확정 직후 구글 쪽 삭제 실패 이유(값 없음)
    poster_qr: str = ""                        # 포스터 QR 연결 결과(filled·same·other·none)
    remote_logs_seen: list[str] = Field(default_factory=list)   # 옮겨 적은 웹 앱 기한 만료 기록 'kind|at'(통합 갈래)
    published_max: int | None = None           # 올린 건수 상한(settings.max) — 명단 인원으로 정한 상한의 바뀜 판정
    config_parts: dict[str, str] = Field(default_factory=dict)   # 부분 이름(CONFIG_PARTS) → 해시. 옛 meta는 빈 값
    unconfirmed_opens: list[datetime] = Field(default_factory=list)   # 개인정보 처리 확인 기록 없이 [접수 열기]한 시각(질문 3)


UNCONFIRMED_KEEP = 20


def note_unconfirmed_open(meta: RecruitMeta, settings: AttendeePageSettings, target: str, now: datetime) -> None:
    """담당 부서 확인 기록(privacy_ack) 없이 접수를 열면 그 시각을 meta에 남긴다(질문 3 (a) '확인 전 운영')."""
    if target == "open" and settings.privacy_ack is None:
        meta.unconfirmed_opens = [*meta.unconfirmed_opens, now][-UNCONFIRMED_KEEP:]


def unconfirmed_finding(meta: RecruitMeta) -> Finding | None:
    if not meta.unconfirmed_opens:
        return None
    latest = max(meta.unconfirmed_opens)
    last = latest.astimezone(KST) if latest.tzinfo else latest
    return Finding(level="주의", kind="국외 보관",
                   message=f"개인정보 처리 확인 기록 없이 접수를 연 기록이 {len(meta.unconfirmed_opens)}건 있습니다"
                           f"(확인 전 운영, 마지막 {last:%Y-%m-%d %H:%M}).")


def read_meta(folder: Path) -> RecruitMeta:
    try:
        return RecruitMeta.model_validate_json(meta_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return RecruitMeta()


def write_meta(folder: Path, meta: RecruitMeta) -> None:
    atomic_write_text(meta_path(folder), meta.model_dump_json(indent=2) + "\n")


def _lock(event_id: str):
    from app.docs.store import artifact_lock
    return artifact_lock(event_id, MODULE)


# ---- 입력 검사(질문 19) ---------------------------------------------------------------

def sensitive_word(label: str) -> bool:
    if roster_columns.sensitive_head(label):
        return True
    h = roster_columns.norm_head(label)
    return any(w in h for w in _EXTRA_SENSITIVE)


def question_errors(inputs: RecruitPageInputs) -> list[str]:
    """저장을 막는 문항 오류(값 없는 문구)."""
    out: list[str] = []
    ids = [q.id for q in inputs.questions]
    if len(set(ids)) != len(ids) or any(i not in QUESTION_IDS for i in ids):
        out.append("사용자 문항 id는 q1~q5에서 겹치지 않게 써야 합니다.")
    for n, q in enumerate(inputs.questions, 1):
        if not q.label.strip():
            out.append(f"사용자 문항 {n}의 질문이 비었습니다.")
        if sensitive_word(q.label) or any(sensitive_word(o) for o in q.options):
            out.append(f"사용자 문항 {n}에 주민번호·생년월일·주소·계좌·학번 같은 민감 정보를 묻는 낱말이 있습니다. 묻지 마세요.")
        if q.kind in ("choice", "multi"):
            opts = [o.strip() for o in q.options if o.strip()]
            if len(opts) < 2:
                out.append(f"사용자 문항 {n}(고르기)에는 보기가 둘 이상 있어야 합니다.")
            if len(set(opts)) != len(opts):
                out.append(f"사용자 문항 {n}의 보기가 겹칩니다.")
            if any(len(o) > OPTION_MAX or "|" in o or "," in o for o in opts):
                out.append(f"사용자 문항 {n}의 보기는 {OPTION_MAX}자 이하, '|'·',' 없이 써야 합니다.")
        elif q.options:
            out.append(f"사용자 문항 {n}(짧은 글)에는 보기를 두지 않습니다.")
    subs = [s.strip() for s in inputs.sub_events]
    if any(not s or len(s) > OPTION_MAX or "|" in s or "," in s for s in subs) or len(set(subs)) != len(subs):
        out.append(f"부대행사 이름은 비지 않고 겹치지 않게 {OPTION_MAX}자 이하, '|'·',' 없이 써야 합니다.")
    if any(sensitive_word(s) for s in subs):
        out.append("부대행사 이름에 민감 정보를 묻는 낱말이 있습니다.")
    if inputs.capacity is not None and inputs.capacity < 1:
        out.append("모집인원(정원)은 1명 이상이어야 합니다.")
    return out


def check_inputs(inputs: RecruitPageInputs) -> None:
    errs = question_errors(inputs)
    if errs:
        raise RecruitError(" ".join(errs))


# 사람이 화면에서 바꾸지 않는 칸 — PUT inputs가 보낸 값은 버리고 저장된 값을 쓴다
SERVER_FIELDS = ("page_id", "tokens", "prev_tokens", "last_seq", "test_checked_at", "consent_version", "status")


def merge_user_inputs(current: RecruitPageInputs, body: dict) -> RecruitPageInputs:
    data = {k: v for k, v in body.items() if k not in SERVER_FIELDS}
    base = current.model_dump(mode="json")
    base.update(data)
    try:
        new = RecruitPageInputs.model_validate(base)
    except ValidationError as e:
        raise RecruitError("모집 페이지 입력이 올바르지 않습니다.") from e
    check_inputs(new)
    return new


# ---- 기본값(질문 20·23·28) -------------------------------------------------------------

def parking_on(event: Event) -> bool:
    return "parking" in event.modules


def recruit_close_date(event: Event, store=None) -> datetime:
    """recruit_close(D-7) 업무 날짜 18:00(KST). 일정표에서 직접 정한 날짜가 있으면 그것."""
    from app.schedule.holidays import holidays
    from app.schedule.planner import due_date
    offset = -7
    nominal = event.start_date + timedelta(days=offset)
    day = due_date(nominal, offset, holidays())
    if store is not None:
        try:
            sf = store.read_schedule(event.id)
            st = sf.tasks.get("recruit_close")
            if st is not None and st.manual_date is not None:
                day = st.manual_date
        except Exception:   # 일정 파일 문제로 페이지 기본값이 막히지 않게
            pass
    return datetime.combine(day, DEADLINE_TIME, tzinfo=KST)


def intro_suggestion(event: Event, folder: Path) -> str:
    """안내 한 줄 제안: 4단계 포스터 부제 → 행사 summary 첫 문장(질문 23). 사람이 확인해 넣는다."""
    try:
        from app.promo import store as ps
        sub = (getattr(ps.read_inputs(folder, "poster"), "subtitle", "") or "").strip()
    except Exception:
        sub = ""
    if sub:
        return sub[:200]
    import re
    s = (event.summary or "").strip()
    m = re.match(r"(.+?[.!?。])(?:\s|$)", s, re.S)
    if m:
        s = m.group(1)
    return s.split("\n", 1)[0].strip()[:200]


def contact_text(event: Event, folder: Path) -> str:
    """문의처: 4단계 포스터 입력의 문의처 → 주관 부서명(부서 대표 전화, 4단계 질문 23)."""
    try:
        from app.promo import store as ps
        c = (getattr(ps.read_inputs(folder, "poster"), "contact", "") or "").strip()
    except Exception:
        c = ""
    return c or event.organizer.department.strip()


def with_defaults(event: Event, inputs: RecruitPageInputs, store=None) -> RecruitPageInputs:
    upd: dict[str, Any] = {}
    if inputs.deadline is None and inputs.window.closes_at is None:
        upd["deadline"] = recruit_close_date(event, store)
    return inputs.model_copy(update=upd) if upd else inputs


# ---- 검사(6-2) -------------------------------------------------------------------------

def recruit_findings(event: Event, folder: Path, inputs: RecruitPageInputs, settings: AttendeePageSettings, *,
                     now: datetime, store=None, roster: RosterFile | None = None,
                     meta: RecruitMeta | None = None) -> list[Finding]:
    out = page_config.gate_findings(MODULE, event, inputs, settings, now=now)
    err = lambda kind, msg: out.append(Finding(level="오류", kind=kind, message=msg))  # noqa: E731
    warn = lambda kind, msg: out.append(Finding(level="주의", kind=kind, message=msg))  # noqa: E731
    info = lambda kind, msg: out.append(Finding(level="정보", kind=kind, message=msg))  # noqa: E731
    for msg in question_errors(inputs):
        err("확인 필요", msg)
    if not contact_text(event, folder):
        err("문의처", "문의처(주관 부서)가 없습니다. 행사 기본정보의 주관 부서나 포스터 문의처를 넣으세요.")
    closes = inputs.window.closes_at or inputs.deadline
    if closes is not None:
        rc = recruit_close_date(event, store)
        if closes.date() > rc.date():
            warn("접수 기간", "모집 마감이 '모집 마감·명단 정리'(D-7) 업무 날짜보다 뒤입니다. 명단 정리 시간이 모자랄 수 있습니다.")
    ask_car = parking_on(event) if inputs.ask_car is None else inputs.ask_car
    if parking_on(event) and not ask_car:
        warn("동의", "주차가 켜진 행사인데 차량번호 칸을 껐습니다.")
    if not parking_on(event) and inputs.ask_car:
        warn("동의", "주차가 없는 행사인데 차량번호 칸을 켰습니다. 쓰지 않는 개인정보는 받지 마세요.")
    if settings.privacy_ack is None:
        warn("국외 보관", "개인정보 처리에 대한 담당 부서 확인 기록이 없습니다(질문 3). 접수를 열 때 확인하세요.")
    if roster is not None and inputs.capacity:
        wl = read_waitlist(folder)
        waiting = [e for e in wl.entries if e.promoted_at is None]
        attending = sum(1 for a in roster.attendees if a.attendance != "불참")
        if waiting and attending < inputs.capacity:
            info("정원", f"대기자 {len(waiting)}명이 있고 명단 인원({attending}명)이 정원보다 적습니다 — 자리가 났습니다. "
                       "대기자 연락은 사람이 합니다.")
    if meta is not None and meta.remote_count:
        pb = page_config.purge_by(MODULE, event, inputs)
        if pb is not None and pb < now:
            err("국외 보관", "고지한 보관 기한이 지났습니다 — 구글 쪽 응답을 지우세요.")
    return out


def poster_findings(folder: Path, inputs: RecruitPageInputs, webapp_url: str | None) -> list[Finding]:
    """포스터 QR이 옛 모집 주소(토큰 회전 전)이면 주의(6-6 '모집 주소가 바뀌었는데 이미 인쇄한 포스터')."""
    links = tokens.public_links(webapp_url, inputs, MODULE)
    link = links.get(ACCESS)
    if not link:
        return []
    cur = _poster_qr(folder)
    if cur and cur != link and _same_page(cur, inputs.page_id):
        return [Finding(level="주의", kind="QR", message="포스터 QR이 옛 모집 주소(바꾸기 전 토큰)입니다. 포스터를 다시 내야 합니다.")]
    return []


def _same_page(url: str, page_id: str) -> bool:
    from urllib.parse import parse_qs, urlsplit
    try:
        q = parse_qs(urlsplit(url).query)
    except ValueError:
        return False
    return q.get("e", [""])[0] == page_id and q.get("p", [""])[0] == "a"


# ---- 웹 앱 연결 --------------------------------------------------------------------------

def make_client(settings: AttendeePageSettings, *, transport=None) -> webapp.WebappClient:
    from app import secrets as secret_store
    url = settings.webapp_url
    if webapp.classify_url(url) not in ("exec", "workspace"):
        raise webapp.WebappError("webapp", "웹 앱 주소가 설정되지 않았거나 형식이 아닙니다. 설정 화면에서 넣으세요.", status=409)
    try:
        key = secret_store.get_secret(secret_store.webapp_key())
    except secret_store.SecretStoreError as e:
        raise webapp.WebappError("webapp_key", "보안 저장소에서 관리 열쇠를 읽지 못했습니다.", status=409) from e
    return webapp.WebappClient(url or "", key or "", transport=transport)


def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def config_hash(body: dict) -> str:
    return _sha({k: v for k, v in body.items() if k != "status"})


# 올린 본문(attendee.config.build_page_config)의 부분 — 사람이 아는 이름 → (윗단 칸, settings 칸).
# '올린 페이지 바뀜(행사 사실, 문항)'의 괄호 이름(docs/changes-design.md 11-3 ⑤). 문의처는 사실과 고지 양쪽에 있다.
# 어느 부분에도 없는 칸은 '페이지 형식'에 넣는다(칸이 늘어도 바뀜을 놓치지 않게)
CONFIG_PARTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "행사 사실": ((), ("facts",)),
    "문항": (("questions",), ()),
    "접수 설정": ((), ("window", "max", "under14", "apply", "sign", "survey", "rate")),
    "개인정보 고지": ((), ("consent", "purge_by")),
    "공개 주소": ((), ("tokens", "prev")),
    "페이지 형식": (("e", "page"), ("fmt", "kind")),
}
CATCH_ALL_PART = "페이지 형식"


def config_parts(body: dict) -> dict[str, str]:
    """본문 부분 이름 → 그 부분 해시(status 뺌). 올릴 때 config_sha256과 함께 meta에 적는다."""
    settings = body.get("settings") or {}
    top_seen = {"status", "settings"}
    set_seen: set[str] = set()
    out: dict[str, str] = {}
    for name, (top, sub) in CONFIG_PARTS.items():
        top_seen |= set(top)
        set_seen |= set(sub)
        out[name] = _sha({"top": {k: body.get(k) for k in top}, "settings": {k: settings.get(k) for k in sub}})
    rest = {"top": {k: v for k, v in body.items() if k not in top_seen},
            "settings": {k: v for k, v in settings.items() if k not in set_seen}}
    if rest["top"] or rest["settings"]:
        out[CATCH_ALL_PART] = _sha([out[CATCH_ALL_PART], rest])
    return out


def build_body(event: Event, folder: Path, inputs: RecruitPageInputs, settings: AttendeePageSettings,
               status: str) -> dict:
    return page_config.build_page_config(MODULE, event, inputs, settings, contact=contact_text(event, folder),
                                         parking=parking_on(event), status=status)


def publish(event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient, *,
            status: Status | None = None, now: datetime | None = None, store=None,
            transform: Callable[[RecruitPageInputs], RecruitPageInputs] | None = None
            ) -> tuple[RecruitPageInputs, list[Finding]]:
    """[페이지 올리기]·접수 상태 바꾸기(draft·test·open). 관문 → 판 확인 → op=config → 입력·meta 저장 → 포스터 QR.

    PageGate(409 page_gate)·PageTooLarge(422)·WebappError·RecruitError를 낼 수 있다. 돌려주는 것: (새 입력, 정보 알림).
    """
    now = now or now_kst()
    with _lock(event.id):
        inputs = read_inputs(folder)
        if transform is not None:          # 공개 토큰 교체 등 — 웹 앱에 올리기가 성공해야 저장된다
            inputs = transform(inputs)
        # [페이지 올리기]는 처음이면 시험 상태(test)로 올린다(질문 22). 이미 열렸으면 그 상태 그대로 다시 보낸다
        # 닫은 페이지를 [다시 올리기]로 시험 중(test)으로 되돌리면 그 사이 실제 신청이 시험 행으로 지워진다.
        # 다시 열기는 상태 바꾸기(status 명시)로만
        if status is None and inputs.status == "closed":
            raise RecruitError("접수를 닫은 페이지입니다. 다시 열려면 상태 바꾸기로 하세요.", status=409, code="page_gate")
        target = status or (inputs.status if inputs.status in ("test", "open") else "test")
        if target == "closed":
            raise RecruitError("접수 닫기는 상태 바꾸기로 하세요.")
        check_inputs(inputs)
        inputs = with_defaults(event, inputs, store)
        inputs, _ = tokens.ensure_tokens(inputs, MODULE, now=now)
        assert isinstance(inputs, RecruitPageInputs)
        probe = inputs.model_copy(update={"status": target})
        findings = recruit_findings(event, folder, probe, settings, now=now, store=store)
        page_config.ensure_publishable(findings)
        body = build_body(event, folder, inputs, settings, target)   # PageTooLarge
        ping = client.ping()
        webapp.require_same_version(ping)
        client.config(body)
        inputs = inputs.model_copy(update={"status": target,
                                           "consent_version": body["settings"]["consent"]["version"]})
        write_inputs(folder, inputs)
        meta = read_meta(folder)
        meta.published_at = now
        meta.config_sha256 = config_hash(body)
        meta.config_parts = config_parts(body)
        note_unconfirmed_open(meta, settings, target, now)
    notes: list[Finding] = []
    link = tokens.public_links(settings.webapp_url, inputs, MODULE).get(ACCESS)
    if link:
        meta.poster_qr = fill_poster_qr(event, folder, link, event_page_state=True)
        if meta.poster_qr == "filled":
            notes.append(Finding(level="정보", kind="QR", message="포스터 QR 주소를 모집 페이지 주소로 채웠습니다."))
        elif meta.poster_qr == "event_page":
            # 행사 소개 페이지가 [신청하기]로 모집 페이지를 잇는다 — 바꾸기를 권하지 않는다(docs/event-page-design.md 6-4)
            notes.append(Finding(level="정보", kind="QR", message="포스터 QR은 행사 소개 페이지를 가리킵니다."))
        elif meta.poster_qr == "other":
            notes.append(Finding(level="정보", kind="QR",
                                 message="포스터 QR에 다른 주소가 있어 그대로 두었습니다. [모집 페이지 주소로 바꾸기]로 바꿀 수 있습니다."))
    write_meta(folder, meta)
    if store is not None:
        keys = {"recruit_page_setup"} | ({"recruit_open"} if target == "open" else set())
        _mark(store, event.id, keys)
    return inputs, notes


def close(event: Event, folder: Path, client: webapp.WebappClient) -> RecruitPageInputs:
    """접수 닫기 — 판과 무관한 op=close(4-1)."""
    with _lock(event.id):
        inputs = read_inputs(folder)
        if not inputs.page_id:
            raise RecruitError("아직 올리지 않은 페이지입니다.", status=409, code="page_gate")
        client.close(inputs.page_id, KIND)
        inputs = inputs.model_copy(update={"status": "closed"})
        write_inputs(folder, inputs)
    return inputs


def rotate(event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient | None, *,
           now: datetime | None = None, store=None) -> tuple[RecruitPageInputs, list[Finding]]:
    """공개 토큰 교체(옛 값은 prev로 24시간 유예). 올린 페이지면 설정을 다시 보낸다(prev 해시 포함).
    돌려주는 것: (새 입력, 행사 소개 페이지 쪽 알림 — 없으면 [])."""
    now = now or now_kst()

    def change(inputs: RecruitPageInputs) -> RecruitPageInputs:
        new = tokens.rotate_public_token(inputs, ACCESS, now=now)
        assert isinstance(new, RecruitPageInputs)
        return new

    cur = read_inputs(folder)
    if cur.status in ("test", "open") and client is not None:
        # 올린 페이지: 웹 앱에 새 토큰을 보내는 데 성공했을 때만 로컬 토큰을 바꾼다(실패하면 옛 토큰 그대로)
        new, _ = publish(event, folder, settings, client, status=cur.status, now=now, store=store, transform=change)
    else:
        with _lock(event.id):
            new = change(read_inputs(folder))
            write_inputs(folder, new)
    # 행사 소개 웹 앱판 i1에 박힌 모집 주소를 같은 흐름에서 갱신한다(docs/event-page-design.md 6-6). 실패해도 알림만
    from app.attendee import event_page
    notes = event_page.after_recruit_rotate(event, folder, settings, client, now=now, store=store)
    return new, list(notes or [])


def _mark(store, event_id: str, keys: set[str]) -> None:
    from app.docs.store import mark_tasks_in_progress
    try:
        mark_tasks_in_progress(store, event_id, MODULE, keys_only=keys)
    except Exception:   # 일정 파일 문제로 페이지 작업이 실패하지 않게
        log.warning("일정 업무 '진행 중' 올리기 실패(%s)", MODULE, exc_info=True)


# ---- 4단계 포스터 QR 연결(질문 30) ---------------------------------------------------------

def _poster_qr(folder: Path) -> str:
    try:
        from app.promo import store as ps
        return (getattr(ps.read_inputs(folder, "poster"), "qr_url", None) or "").strip()
    except Exception:
        return ""


def fill_poster_qr(event: Event, folder: Path, link: str, *, replace: bool = False,
                   event_page_state: bool = False) -> str:
    """포스터 qr_url이 비었을 때만 모집 주소로 채운다. replace면 바꾼다(사람이 [바꾸기]를 눌렀을 때).

    돌려주는 것: filled(채움·바꿈) · same(이미 같음) · other(다른 주소가 있어 그대로) · none(포스터 입력을 못 씀).
    event_page_state면 지금 주소가 이 행사 소개 페이지(웹 앱판 p=i·HTML 판)일 때 'event_page'를 돌려준다 —
    모집 올리기가 '포스터 QR은 행사 소개 페이지를 가리킵니다'만 알리고 바꾸기를 권하지 않게(docs/event-page-design.md 6-4).
    """
    try:
        from app.promo import store as ps
        with ps.artifact_lock(event.id, "poster"):
            cur = ps.read_inputs(folder, "poster", strict=True)
            now_url = (cur.qr_url or "").strip()
            if now_url == link:
                return "same"
            if now_url and not replace:
                if event_page_state and _event_page_url(folder, now_url):
                    return "event_page"
                return "other"
            ps.write_inputs(folder, "poster", cur.model_copy(update={"qr_url": link}))
        return "filled"
    except Exception:   # 포스터 입력이 깨졌거나 모듈 계약이 없으면 모집 쪽은 계속 간다
        log.warning("포스터 QR 연결 실패", exc_info=True)
        return "none"


def _event_page_url(folder: Path, url: str) -> bool:
    try:
        from app.attendee import event_page
        return event_page.is_event_page_url(folder, url)
    except Exception:   # noqa: BLE001 — 소개 페이지 입력이 깨졌으면 '다른 주소'로
        return False


# ---- 응답 가져오기(2-7) -------------------------------------------------------------------

class PullCancelled(Exception):
    """가져오기 작업이 취소됨 — 받은 쪽은 버리고 아무것도 쓰지 않았다(7-4)."""


class PullResult(BaseModel):
    """[응답 가져오기] 작업 결과(값 없음 — 미리보기는 3단계 마법사 응답 모양)."""
    import_id: str | None = None
    preview: RosterImportPreview | None = None
    fetched: int = 0                 # 받은 행(시험·대기 포함, 격리 제외)
    test_rows: int = 0
    waitlist: int = 0
    quarantined: int = 0
    next_seq: int = 0
    test_checked: bool = False       # 이번에 시험 신청을 확인했는가(질문 22)
    findings: list[Finding] = Field(default_factory=list)


class PullExtra(BaseModel):
    """staging 곁 자료(.extra). 확정 때만 행사 폴더에 쓴다. 가져오기를 취소하거나 24시간 지나면 원본과 함께 지운다."""
    page_id: str
    next_seq: int
    rids: list[str] = Field(default_factory=list)                       # 확정 뒤 구글에서 지울 접수 번호(R19)
    extras: dict[str, dict[str, str]] = Field(default_factory=dict)     # root → {q id: 짧은 글}
    consent_meta: dict[str, dict[str, str]] = Field(default_factory=dict)
    received_at: dict[str, str] = Field(default_factory=dict)          # root → 접수 시각(동의 시각)
    waitlist: list[WaitlistEntry] = Field(default_factory=list)
    cancelled: list[str] = Field(default_factory=list)                 # 신청 취소로 끝난 root(대기 목록에서 뺌)


def pull(event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient, *,
         staging_root: Path | None, config_dir: Path | None, now: datetime | None = None,
         progress: Callable[[str], None] | None = None,
         findings_fn: Callable[[RosterFile], list[Finding]] | None = None,
         cancelled: Callable[[], bool] | None = None,
         commit: Callable[[], bool] | None = None) -> PullResult:
    """cancelled가 참이면 받은 쪽을 버리고 아무것도 쓰지 않는다(7-4, PullCancelled). commit: 쓰기 직전에 부르는 관문(JobContext.begin_commit) — 거짓이면 취소로 보고 아무것도 쓰지 않는다."""
    now = now or now_kst()
    inputs = read_inputs(folder)
    if not inputs.page_id or inputs.status == "draft":
        raise RecruitError("페이지를 올린 뒤에 응답을 가져올 수 있습니다.", status=409, code="page_gate")
    cursor = inputs.last_seq
    pages: list[att_validate.ValidatedExport] = []
    for n in range(1, MAX_PAGES + 1):
        if cancelled is not None and cancelled():
            raise PullCancelled()
        if progress:
            progress(f"응답 받는 중 {n}쪽")
        page = client.export(inputs.page_id, KIND, after_seq=cursor, limit=EXPORT_PAGE, with_sig=False)
        try:
            v = att_validate.validate_export(page, KIND, max_rows=EXPORT_PAGE)
        except att_validate.SchemaError as e:
            raise RecruitError(str(e), status=502, code="webapp") from e
        pages.append(v)
        if page.next_seq <= cursor or len(page.rows) < EXPORT_PAGE:
            cursor = max(cursor, page.next_seq)
            break
        cursor = page.next_seq
    if (cancelled is not None and cancelled()) or (commit is not None and not commit()):
        raise PullCancelled()
    rows = [r for p in pages for r in p.rows]
    result = PullResult(fetched=len(rows), next_seq=cursor,
                        quarantined=sum(len(p.quarantined) for p in pages))
    for p in pages:
        result.findings += p.findings()
    # ---- 시험 행: 가져오기에 보였으면 확인 시각을 적고 구글에서 바로 지운다(질문 22) ----
    test_rids = [r.rid for r in rows if r.test]
    result.test_rows = len(test_rids)
    if test_rids:
        _purge_remote(event, folder, client, inputs.page_id, test_rids)
        result.test_checked = True
        result.findings.append(Finding(level="정보", kind="시험 제출",
                                       message=f"시험 신청 {len(test_rids)}건을 확인했고 구글 쪽에서 지웠습니다. 이제 접수를 열 수 있습니다."))
    conv = att_rows.webapp_to_import(pages, page_id=inputs.page_id, questions=inputs.questions,
                                     sub_events=inputs.sub_events)
    result.waitlist = len(conv.waitlist)
    real = [r for r in rows if not r.test]
    with _lock(event.id):
        cur = read_inputs(folder)
        upd: dict[str, Any] = {}
        if test_rids and cur.test_checked_at is None:
            upd["test_checked_at"] = now
        if not real:
            upd["last_seq"] = max(cur.last_seq, cursor)   # 확정할 것이 없으면 커서만 옮긴다(시험 행은 이미 지움)
        if upd:
            write_inputs(folder, cur.model_copy(update=upd))
        meta = read_meta(folder)
        meta.last_pulled_at = now
        write_meta(folder, meta)
    if not real:
        if not test_rids:
            result.findings.append(Finding(level="정보", kind="확인 필요", message="새 응답이 없습니다."))
        return result
    raw = conv.import_file.model_dump_json().encode("utf-8")
    import_id = importer.stage(staging_root, event.id, raw, reader.WEBAPP_EXT, allow_webapp=True)
    extra = PullExtra(page_id=inputs.page_id, next_seq=cursor, rids=[r.rid for r in real],
                      extras=conv.extras, consent_meta=conv.consent_meta,
                      received_at={(r.root or r.rid): r.at.isoformat() for r in real},
                      waitlist=conv.waitlist, cancelled=conv.cancel_roots)
    importer.stage_extra(staging_root, import_id, extra.model_dump_json().encode("utf-8"))
    try:
        parsed = importer.parse(raw, reader.WEBAPP_EXT, None, config_dir)
        roster = rs.read(folder)
        salt = rs.ensure_salt(folder)
        result.preview = importer.preview(roster, parsed, salt, import_id, findings_fn=findings_fn)
    except Exception:
        importer.discard(staging_root, import_id)
        raise
    result.import_id = import_id
    return result


def _purge_remote(event: Event, folder: Path, client: webapp.WebappClient, page_id: str, rids: list[str], *,
                  trigger: str = "confirm") -> tuple[int, int]:
    """구글 쪽 접수 번호 지우기 + remote:webapp 삭제 기록(값 없음). (지운 수, 남은 수)."""
    from app.privacy import purge as pg
    rids = [r for r in dict.fromkeys(rids) if RID_RE.fullmatch(r or "")]
    deleted = 0
    remaining = 0
    for i in range(0, len(rids), PURGE_CHUNK):
        res = client.purge_rids(page_id, KIND, rids[i:i + PURGE_CHUNK])
        deleted += res.deleted if isinstance(res.deleted, int) else sum(res.deleted.values())
        remaining = res.remaining if isinstance(res.remaining, int) else sum(res.remaining.values())
    if rids:
        pg.record_remote(folder, {KIND: deleted}, {KIND: remaining}, trigger=trigger,
                         department=event.organizer.department)
    return deleted, remaining


# ---- 확정 뒤(2-7·2-9, 질문 8·20) ------------------------------------------------------------

def read_extra_file(folder: Path) -> dict:
    try:
        data = json.loads(extra_path(folder).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def read_waitlist(folder: Path) -> WaitlistFile:
    try:
        return WaitlistFile.model_validate_json(privacy.waitlist_path(Path(folder)).read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return WaitlistFile()


def write_waitlist(folder: Path, wl: WaitlistFile) -> None:
    p = privacy.waitlist_path(Path(folder))
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, wl.model_dump_json(indent=2) + "\n")


def _clean_waitlist_values(values: dict[str, object]) -> dict[str, object]:
    """대기자 값도 명단과 같은 동의 규칙: 연락 미동의면 전화·이메일, 주차업체 미동의면 차량번호를 두지 않는다."""
    v = dict(values)
    refused_all = nz.consent(v.get("consent_collect", "")) == "미동의"
    if refused_all or nz.consent(v.get("consent_contact", "")) == "미동의":
        v.pop("phone", None)
        v.pop("email", None)
    if refused_all or nz.consent(v.get("consent_parking", "")) == "미동의":
        v.pop("car_plate", None)
    return v


def after_commit(store, event: Event, folder: Path, wb: reader.Workbook, extra_raw: bytes | None,
                 roster: RosterFile, settings: AttendeePageSettings, *, transport=None,
                 now: datetime | None = None) -> dict:
    """3단계 확정 직후(roster/api.commit이 부름). 결과 요약(값 없음)을 돌려준다. 실패해도 확정은 되돌리지 않는다."""
    now = now or now_kst()
    summary: dict[str, Any] = {"extras": 0, "waitlist": 0, "purged": 0, "remaining": None, "purge_error": ""}
    try:
        extra = PullExtra.model_validate_json(extra_raw) if extra_raw else None
    except (ValidationError, ValueError):
        extra = None
    salt = rs.ensure_salt(folder)
    if extra is not None:
        by_key = {}
        for a in roster.attendees:
            for k in a.source_keys.values():
                by_key[k] = a.id
        aid = {root: by_key.get(importer.webapp_source_key(salt, root)) for root in extra.received_at}
        # 짧은 글 답·동의 메타 → private/roster/extra.json(사람 id 열쇠, 질문 19)
        data = read_extra_file(folder)
        answers: dict = data.get("answers", {}) if isinstance(data.get("answers"), dict) else {}
        consents: dict = data.get("consent", {}) if isinstance(data.get("consent"), dict) else {}
        for root, qa in extra.extras.items():
            if aid.get(root):
                answers[aid[root]] = dict(qa)
                summary["extras"] += 1
        for root, cm in extra.consent_meta.items():
            if aid.get(root):
                consents[aid[root]] = {**cm, "at": extra.received_at.get(root, "")}
        p = extra_path(folder)
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(p, json.dumps({"format": 1, "page_id": extra.page_id, "answers": answers,
                                         "consent": consents}, ensure_ascii=False, indent=2) + "\n")
        # 대기자 → waitlist.json(명단 밖, 질문 20). 같은 root는 갱신, 올린 사람은 올린 시각 유지
        wl = read_waitlist(folder)
        known = {e.root: e for e in wl.entries}
        in_roster = {r for r, i in aid.items() if i}
        for e in extra.waitlist:
            if e.root in in_roster:
                continue
            old = known.get(e.root)
            entry = e.model_copy(update={"values": _clean_waitlist_values(e.values),
                                         "promoted_at": old.promoted_at if old else None})
            known[e.root] = entry
            summary["waitlist"] += 1
        # 대기자의 신청 취소: 아직 명단으로 올리지 않았으면 대기 목록에서 뺀다(올린 사람은 명단 쪽 '취소 확인 필요')
        for root in extra.cancelled:
            old = known.get(root)
            if old is not None and old.promoted_at is None:
                del known[root]
                summary["waitlist_cancelled"] = summary.get("waitlist_cancelled", 0) + 1
        write_waitlist(folder, WaitlistFile(entries=sorted(known.values(), key=lambda x: (x.wl_no, x.received_at))))
    # 가져오기 커서(2-7) — 확정했을 때만 옮긴다
    with _lock(event.id):
        cur = read_inputs(folder, strict=False)
        nxt = max(cur.last_seq, int(wb.next_seq or 0))
        if nxt != cur.last_seq:
            write_inputs(folder, cur.model_copy(update={"last_seq": nxt}))
    if store is not None:
        _mark(store, event.id, {"recruit_open", "recruit_close"})
    # 확정 즉시 구글 쪽 원본 삭제(질문 8). 실패해도 기한(purge_by)에 웹 앱이 스스로 지운다
    if extra is not None and extra.rids:
        meta = read_meta(folder)
        try:
            client = make_client(settings, transport=transport)
            summary["purged"], summary["remaining"] = _purge_remote(event, folder, client, extra.page_id, extra.rids)
            meta.last_purge_error = ""
            meta.remote_count = summary["remaining"]
        except webapp.WebappError as e:
            summary["purge_error"] = e.code
            meta.last_purge_error = e.code
            log.warning("확정 뒤 구글 쪽 삭제 실패(%s)", e.code)
        write_meta(folder, meta)
    return summary


def after_commit_from_request(request, store, event: Event, folder: Path, wb: reader.Workbook,
                              extra_raw: bytes | None, roster: RosterFile) -> dict:
    """roster/api.commit에서 부르는 얇은 감싸개(설정·시험 transport를 요청에서 꺼냄). 예외를 밖으로 내지 않는다."""
    try:
        from app.api.deps import load_settings
        settings = load_settings(request).attendee_pages
        transport = getattr(request.app.state, "webapp_transport", None)
        return after_commit(store, event, folder, wb, extra_raw, roster, settings, transport=transport)
    except Exception:
        log.warning("모집 페이지 확정 뒤 처리 실패", exc_info=True)
        return {}


# ---- 대기자 → 명단(질문 20) ------------------------------------------------------------------

_CONSENT_COLS = {"consent_collect": "수집", "consent_contact": "연락", "consent_parking": "주차업체"}


def promote(event: Event, folder: Path, root: str, base_revision: int, *, now: datetime | None = None) -> RosterFile:
    """대기자 한 명을 명단에 넣는다(사람이 누름). 출처 키 w|root를 달아 다음 가져오기에서 같은 사람으로 잇는다."""
    if not RID_RE.fullmatch(root or ""):
        raise RecruitError("대기자 번호 형식이 아닙니다.")
    now = now or now_kst()
    wl = read_waitlist(folder)
    entry = next((e for e in wl.entries if e.root == root), None)
    if entry is None:
        raise RecruitError("대기 목록에 없는 사람입니다.", status=404, code="not_found")
    if entry.promoted_at is not None:
        raise RecruitError("이미 명단으로 올린 사람입니다.", status=409, code="roster_conflict")
    v = _clean_waitlist_values(entry.values)

    def apply(cur: RosterFile, salt: bytes) -> RosterFile:
        from app.contracts import Attendee
        skey = importer.webapp_source_key(salt, root)
        if any(skey in a.source_keys.values() for a in cur.attendees):
            raise RecruitError("이미 명단에 있는 사람입니다.", status=409, code="roster_conflict")
        name = nz.name(str(v.get("name") or ""))
        if not name:
            raise RecruitError("대기자의 성명이 비었습니다.")
        src = rs.manual_source(cur, WAITLIST_SOURCE_LABEL, at=now)
        consent = {purpose: c for col, purpose in _CONSENT_COLS.items()
                   if (c := nz.consent(v.get(col, ""))) != "모름"}
        att = nz.attendance(v.get("attendance", ""))
        person = Attendee(id=rs.new_attendee_id(), name=name, affiliation=nz.text(v.get("affiliation", "")),
                          position=nz.text(v.get("position", "")), phone=nz.phone(str(v.get("phone", "") or "")),
                          email=nz.email(str(v.get("email", "") or "")),
                          car_plate=nz.car_plate(str(v.get("car_plate", "") or "")),
                          attendance="참석" if att == "미정" else att, tags=nz.tags(v.get("tags", "")),
                          consent=consent, sources=[src.id], source_keys={src.id: skey})
        cur.attendees.append(person)
        src.added += 1
        return cur

    try:
        roster = rs.update(event.id, folder, base_revision, apply)
    except rs.RosterConflict:
        raise
    wl = read_waitlist(folder)
    for e in wl.entries:
        if e.root == root:
            e.promoted_at = now
    write_waitlist(folder, wl)
    return roster


# ---- 화면 응답 -------------------------------------------------------------------------------

def build_view(event: Event, folder: Path, settings: AttendeePageSettings, *, now: datetime | None = None,
               store=None, running_job: str | None = None) -> AttendeePageView:
    now = now or now_kst()
    inputs = read_inputs(folder, strict=False)
    meta = read_meta(folder)
    try:
        roster = rs.read(folder)
    except rs.RosterInvalid:
        roster = None
    findings = recruit_findings(event, folder, inputs, settings, now=now, store=store, roster=roster, meta=meta)
    from app.attendee.pages import publish_gate
    gate = publish_gate(findings, inputs)          # 관문 목록(publish와 같은 recruit_findings) — 아래 덧붙임 전
    findings += poster_findings(folder, inputs, settings.webapp_url)
    findings += _event_page_findings(event, folder, inputs, settings, now)
    if (uf := unconfirmed_finding(meta)) is not None:
        findings.append(uf)
    from app.promo import qr as pq
    link = tokens.public_links(settings.webapp_url, inputs, MODULE).get(ACCESS)
    if link:
        findings += [f for f in pq.url_findings(link) if f.level != "정보" or "모듈" in f.message]
    if meta.last_purge_error:
        findings.append(Finding(level="주의", kind="웹 앱", message="확정 뒤 구글 쪽 원본을 지우지 못했습니다. [구글 쪽 지우기]를 다시 누르세요."))
    imported = sum(s.added for s in (roster.sources if roster else []) if s.file_kind == "webapp" and s.page_id == inputs.page_id)
    from app import changes as ch   # 바뀜 항목 — 행사 화면 카드(changes_all)와 같은 판정(changes/pages.py)
    changes = ch.changes(event, folder, MODULE)
    return AttendeePageView(
        module=MODULE, inputs=inputs.model_dump(mode="json"), status=inputs.status,
        links=tokens.public_links(settings.webapp_url, inputs, MODULE),
        remote_count=meta.remote_count, imported=imported, last_pulled_at=meta.last_pulled_at,
        published_at=meta.published_at, changes=changes, publish_gate=gate,
        findings=findings, running_job=running_job)


def _event_page_findings(event: Event, folder: Path, inputs: RecruitPageInputs, settings: AttendeePageSettings,
                         now: datetime) -> list[Finding]:
    """모집 토큰을 바꾼 뒤(옛 토큰 유예 중) 행사 소개 HTML 판이 옛 모집 주소를 담고 있으면 다시 내보내라고(6-6)."""
    if not any(p.kind == ACCESS and tokens._aware(p.until) > now for p in inputs.prev_tokens):
        return []
    try:
        from app.attendee import event_page
        if event_page.read_meta(folder).exported_at is None or not event_page.export_changed(event, folder, settings):
            return []
    except Exception:   # noqa: BLE001
        return []
    return [Finding(level="주의", kind="QR",
                    message="행사 소개 HTML 판을 24시간 안에 다시 내보내 올려야 [신청하기]가 계속 열립니다.")]


def refresh_count(folder: Path, client: webapp.WebappClient, *, now: datetime | None = None,
                  department: str = "") -> RecruitMeta:
    """[새로 보기] — op=count로 구글 쪽 남은 응답 수만 받아 meta에 적는다(자동 주기 확인 없음, 질문 11).
    웹 앱이 기한 만료로 지운 기록이 있으면 삭제 기록(remote:webapp, expired)으로 옮기고 웹 앱 쪽 기록을 지운다."""
    inputs = read_inputs(folder, strict=False)
    meta = read_meta(folder)
    if not inputs.page_id:
        return meta
    res = client.count(inputs.page_id)
    meta.remote_count = int(res.counts.get(KIND, 0))
    meta.remote_valid = res.valid
    meta.counted_at = now or now_kst()
    from app.attendee.pages import record_remote_logs
    meta.remote_logs_seen = record_remote_logs(folder, client, inputs.page_id, res, seen=meta.remote_logs_seen,
                                               department=department)
    write_meta(folder, meta)
    return meta
