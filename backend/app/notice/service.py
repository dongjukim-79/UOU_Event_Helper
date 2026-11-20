"""안내 화면·받는 사람 목록·받는 사람별 CSV 내보내기(docs/stage3-design.md 3-5, 7-2).

- 문안은 2단계 문서 저장소(outputs/notice/document.md)에서 읽는다. 생성·저장·검사는 2단계 문서 기계 그대로.
- 받는 사람 목록과 받는 사람별 칸은 명단(private/roster/roster.json)에서 코드가 만든다. AI에 보내지 않는다.
- CSV와 내보내기 기록은 private/outputs/notice/ 아래(개인정보 하위 폴더, 결정 37). 기록에는 attendee id만.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app import privacy
from app.textsafe import neutralize_formula
from app.contracts import Finding, NoticeInputs, Profile, RecipientsQuery, RecipientsView
from app.docs import store as ds
from app.events.schema import Event
from app.notice import recipients as rc
from app.notice.blocks import contact_line
from app.notice.models import (
    AudienceStatus, NoticeExportEntry, NoticeExportRequest, NoticeExportResult, NoticeExportSummary, NoticeText,
    NoticeView,
)
from app.notice.prompt import MAIL, SMS, audience_label
from app.notice.text import (
    SEAT_MISSING, MessageSection, common_text, custom_text, fill_text, find_section, leftover_marks,
    parse_sections, section_text, sms_bytes,
)

MODULE = "notice"
LOG_FILE = "exports.jsonl"
NOTICE_LOCK = "@notice"
NIGHT_FROM, NIGHT_TO = 21, 8          # 21시~08시 '야간 발송 주의'


class NoticeError(ValueError):
    """화면에 그대로 보이는 입력 오류(422)."""


# ---- 읽기 --------------------------------------------------------------------------

def out_dir(folder: Path) -> Path:
    return privacy.private_outputs_dir(folder, MODULE)


def log_path(folder: Path) -> Path:
    return out_dir(folder) / LOG_FILE


def read_inputs(folder: Path) -> NoticeInputs:
    inp = ds.read_inputs(folder, MODULE, strict=False)
    return inp if isinstance(inp, NoticeInputs) else NoticeInputs()


def read_log(folder: Path) -> list[NoticeExportEntry]:
    """내보내기 기록(오래된 것부터). 읽을 수 없는 줄은 건너뛴다."""
    try:
        raw = log_path(folder).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    out: list[NoticeExportEntry] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            out.append(NoticeExportEntry.model_validate_json(line))
        except (ValidationError, ValueError):
            continue
    return out


def _sent_ids(log: list[NoticeExportEntry]) -> set[str]:
    return {i for e in log for i in e.attendee_ids}


def _last_at(log: list[NoticeExportEntry]) -> datetime | None:
    return max((e.at for e in log), default=None)


def is_night(now: datetime) -> bool:
    return now.hour >= NIGHT_FROM or now.hour < NIGHT_TO


def _sections(folder: Path) -> tuple[bool, list[MessageSection]]:
    disk = ds.read_part(folder, MODULE)
    return disk.sha256 is not None, parse_sections(disk.text)


# ---- 화면 ------------------------------------------------------------------------

def notice_view(event: Event, folder: Path, now: datetime) -> NoticeView:
    """대상군별 받는 사람 수·제외 사유·공통 문안·검사, 내보내기 기록. 연락처 값은 담지 않는다."""
    inp = read_inputs(folder)
    roster = rc.load_roster(folder)
    log = read_log(folder)
    has_doc, sections = _sections(folder)
    findings: list[Finding] = []
    auds: list[AudienceStatus] = []
    for a in inp.audiences:
        people = rc.select(roster, RecipientsQuery(audience=a.key), inp)
        sp = rc.split(people)
        status = AudienceStatus(key=a.key, label=audience_label(a), channels=list(a.channels),
                                recipients=len(sp.included), excluded=sp.excluded,
                                consent_unknown=sp.consent_unknown)
        longest = max((p.seat for p in sp.included), key=sms_bytes, default="") or "가가가가가"
        seat_used = False
        for ch in a.channels:
            sec = find_section(sections, a, ch)
            if sec is None:
                continue
            seat_used = seat_used or sec.has_seat
            text = common_text(sec)
            status.texts.append(NoticeText(
                channel=ch, subject=sec.subject if ch == MAIL else "", text=text,
                personalized=sec.personalized,
                bytes=sms_bytes(text.replace("〔좌석〕", longest)) if ch == SMS else None))
        if seat_used:
            status.seat_missing = sum(1 for p in sp.included if not p.seat.strip())
        auds.append(status)
        if (a.categories or a.tags) and status.recipients == 0:
            findings.append(Finding(level="주의", kind="받는 사람 없음",
                                    message=f"'{status.label}' 대상군에 받는 사람이 없습니다."))
        if status.seat_missing:
            findings.append(Finding(level="오류", kind="끼움 칸",
                                    message=f"'{status.label}' 문안에 좌석 칸이 있는데 좌석이 정해지지 않은 "
                                            f"받는 사람이 {status.seat_missing}명 있습니다. 자리배치를 확정하세요."))
    from app import changes as ch
    exports = []
    # 그때 내보낸 수신자 기준(app.changes.notice_send) — 내보내기 한 번 = 묶음(batch, 파일 이름)
    judged = ch.changes_batches(event, folder, [e.file for e in log if e.file])
    for e in log:
        found = judged[e.file].items if e.file else []
        change = found[0] if found else None
        exports.append(NoticeExportSummary(at=e.at, channel=e.channel, audience=e.audience, filter=e.filter,
                                           selected=e.selected, count=len(e.attendee_ids), file=e.file,
                                           change=change))
    return NoticeView(has_document=has_doc, audiences=auds, findings=findings, exports=exports,
                      night=is_night(now), roster_revision=roster.revision)


def _personalized_for(query: RecipientsQuery, inp: NoticeInputs, sections: list[MessageSection]) -> bool:
    if query.audience is None:
        return False
    a = next((x for x in inp.audiences if x.key == query.audience), None)
    if a is None:
        return False
    return any((s := find_section(sections, a, ch)) is not None and s.personalized for ch in a.channels)


def recipients_view(event: Event, folder: Path, query: RecipientsQuery) -> RecipientsView:
    """화면 전용 받는 사람 목록(저장하지 않음)."""
    inp = read_inputs(folder)
    roster = rc.load_roster(folder)
    log = read_log(folder)
    try:
        people = rc.select(roster, query, inp, sent_ids=_sent_ids(log), last_export_at=_last_at(log))
    except rc.UnknownAudience as e:
        raise NoticeError(str(e)) from e
    _, sections = _sections(folder)
    return rc.view(query.audience, people, _personalized_for(query, inp, sections))


# ---- 내보내기 ----------------------------------------------------------------------

def _cell(v: str) -> str:
    """CSV 수식 주입 막기 — 공용 규칙(app/textsafe.py, 5단계 R18)으로 앞 공백·줄바꿈·전각까지 무력화."""
    return neutralize_formula(v)


def _template(event: Event, folder: Path, inp: NoticeInputs, req: NoticeExportRequest,
              profile: Profile) -> str:
    if req.custom_line.strip():
        return custom_text(event.title, req.custom_line, contact_line(profile), req.channel)
    key = req.text_audience or req.query.audience
    if key is None:
        raise NoticeError("어느 대상군의 문안을 쓸지 고르거나 짧은 문안을 입력하세요")
    a = next((x for x in inp.audiences if x.key == key), None)
    if a is None:
        raise NoticeError(f"없는 대상군입니다: {key}")
    has_doc, sections = _sections(folder)
    sec = find_section(sections, a, req.channel) if has_doc else None
    if sec is None:
        raise NoticeError(f"'{audience_label(a)}' {req.channel} 문안이 없습니다. 안내 문안을 먼저 만드세요")
    return section_text(sec)


def _next_name(folder: Path, channel: str, now: datetime) -> str:
    base = f"안내_{channel}_{now:%Y-%m-%d}_"
    d = out_dir(folder)
    n = 1
    while (d / f"{base}{n:02d}.csv").exists():
        n += 1
    return f"{base}{n:02d}.csv"


def export_csv(event: Event, folder: Path, req: NoticeExportRequest, profile: Profile,
               now: datetime) -> NoticeExportResult:
    """받는 사람별 문안 CSV(UTF-8 BOM, 열: 구분·성명·휴대전화·이메일·[제목]·완성 문안)를 쓰고 기록을 남긴다."""
    from app.checks.message import _sms_finding

    inp = read_inputs(folder)
    roster = rc.load_roster(folder)
    log = read_log(folder)
    try:
        people = rc.select(roster, req.query, inp, sent_ids=_sent_ids(log), last_export_at=_last_at(log))
    except rc.UnknownAudience as e:
        raise NoticeError(str(e)) from e
    template = _template(event, folder, inp, req, profile)
    sp = rc.split(people, req.channel)
    if not sp.included:
        raise NoticeError("보낼 사람이 없습니다(제외: " + (", ".join(f"{k} {v}명" for k, v in sp.excluded.items())
                          or "없음") + ")")
    mail = req.channel == MAIL
    header = ["구분", "성명", "휴대전화", "이메일"] + (["제목"] if mail else []) + ["완성 문안"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    seat_missing = 0
    left: dict[str, int] = {}
    longest = 0
    for a in sp.included:
        text = fill_text(template, a.name, a.seat)
        if SEAT_MISSING in text:
            seat_missing += 1
        for mark in leftover_marks(text):
            left[mark] = left.get(mark, 0) + 1
        subject = ""
        if mail and text.startswith("제목:"):
            first, _, rest = text.partition("\n")
            subject, text = first[len("제목:"):].strip(), rest.lstrip("\n")
        if not mail:
            longest = max(longest, sms_bytes(text))
        row = [a.category, a.name, rc.valid_phone(a), rc.valid_email(a)] + ([subject] if mail else []) + [text]
        w.writerow([_cell(c) for c in row])
    findings: list[Finding] = []
    if seat_missing:
        findings.append(Finding(level="오류", kind="끼움 칸",
                                message=f"좌석이 정해지지 않은 받는 사람 {seat_missing}명은 좌석 칸을 "
                                        f"'{SEAT_MISSING}'로 채웠습니다. 자리배치를 확정한 뒤 다시 내보내세요."))
    for mark, n in left.items():
        findings.append(Finding(level="오류", kind="끼움 칸", excerpt=mark,
                                message=f"채우지 못한 표식 {mark}이(가) {n}명의 문안에 남았습니다."))
    if sp.consent_unknown:
        findings.append(Finding(level="주의", kind="동의",
                                message=f"연락 동의를 확인하지 못한 사람 {sp.consent_unknown}명이 들어 있습니다. "
                                        "연락 근거를 확인하세요."))
    if sp.excluded.get(rc.EXCLUDE_BAD_FORMAT):
        findings.append(Finding(level="주의", kind="명단 형식",
                                message=f"{req.channel} 연락처 형식이 맞지 않아 뺀 사람이 "
                                        f"{sp.excluded[rc.EXCLUDE_BAD_FORMAT]}명 있습니다."))
    if not mail:
        f = _sms_finding("받는 사람별", longest, 0)
        if f is not None:
            findings.append(f.model_copy(update={"line": None}))
    q = req.query
    entry_people = sp.included
    with ds.artifact_lock(event.id, NOTICE_LOCK):
        d = out_dir(folder)
        d.mkdir(parents=True, exist_ok=True)
        name = _next_name(folder, req.channel, now)
        tmp = d / (name + ".tmp")
        tmp.write_bytes(buf.getvalue().encode("utf-8-sig"))
        tmp.replace(d / name)
        from app import changes as ch
        recorded = ch.record_output(event, folder, MODULE, entry_people, at=now, batch=name)   # 그때 값 그대로
        entry = NoticeExportEntry(
            at=now, channel=req.channel, audience=req.text_audience or q.audience, filter=q.filter,
            selected=bool(q.attendee_ids), attendee_ids=[a.id for a in entry_people], file=name,
            roster_hash=recorded, roster_revision=roster.revision)
        with log_path(folder).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.model_dump(mode="json"), ensure_ascii=False) + "\n")
    return NoticeExportResult(file=name, count=len(entry_people), personalized="〔" in template,
                              excluded=sp.excluded, findings=findings, night=is_night(now))


def resolve_file(folder: Path, name: str) -> Path:
    """private/outputs/notice/ 안의 CSV. 경로 탈출·기록 파일·없는 파일은 FileNotFoundError."""
    base = out_dir(folder).resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError) as e:
        raise FileNotFoundError(name) from e
    if (not target.is_relative_to(base) or target == base or target.suffix.lower() != ".csv"
            or not target.is_file()):
        raise FileNotFoundError(name)
    return target
