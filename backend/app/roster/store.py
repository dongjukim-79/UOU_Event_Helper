"""명단 저장소 — private/roster/roster.json, 행사별 비밀값(salt), HMAC(docs/stage3-design.md 2-2·2-3·2-6).

- 쓰기는 artifact_lock(event_id, '@roster') 안에서 revision을 비교한 뒤 원자적으로 한다(다르면 RosterConflict → 409).
- salt는 32바이트 임의값. 행사 뒤 삭제 때 함께 지워지므로 그 뒤 HMAC은 되돌릴 수 없다.
- 화면 저장(save_screen): 고친 필드를 edited에 더하고, 빠진 사람은 값 없는 묘비(RosterTombstone)로 남긴다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app import privacy
from app.contracts import Attendee, RosterFile, RosterSource, RosterTombstone
from app.docs.store import artifact_lock
from app.events.store import atomic_write_text, now_kst
from app.roster import normalize as nz

SALT_BYTES = 32
MANUAL_LABEL = "직접 입력"
ONSITE_LABEL = "현장 서명부"

# 화면에서 고치면 edited에 들어가는 필드(재가져오기가 덮어쓰지 않음, 2-4 규칙 2)
EDITABLE_FIELDS = ("category", "name", "name_en", "affiliation", "position", "phone", "email", "car_plate",
                   "seat", "attendance", "intro_group", "precedence", "tags", "nameplate", "plate_text",
                   "consent", "send_affiliation", "note", "checked_in")
# 서버가 관리하는 필드 — 화면이 보낸 값은 무시하고 저장된 값을 쓴다
SERVER_FIELDS = ("sources", "source_keys", "source_values", "edited", "seat_changed_at")


class RosterConflict(Exception):
    def __init__(self, message: str = "다른 곳에서 명단이 먼저 바뀌었습니다. 다시 불러온 뒤 저장하세요."):
        super().__init__(message)
        self.message = message


class RosterInvalid(ValueError):
    pass


# ---- 읽기·쓰기 ---------------------------------------------------------------------

def read(folder: Path) -> RosterFile:
    """roster.json. 없으면 빈 명단(revision 0). 깨졌으면 RosterInvalid."""
    path = privacy.roster_path(folder)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return RosterFile()
    except (OSError, UnicodeDecodeError) as e:
        raise RosterInvalid("참석자 명단 파일(private/roster/roster.json)을 읽을 수 없습니다") from e
    try:
        return RosterFile.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise RosterInvalid("참석자 명단 파일(private/roster/roster.json)이 손상됐습니다. 명단 화면에서 확인하거나 파일을 확인해 주세요") from e


def read_optional(folder: Path) -> RosterFile | None:
    """가림·바뀜 판정용. 명단 파일이 없으면 None. 깨졌으면 RosterInvalid를 그대로 올린다
    (명단 이름을 빼고 외부로 보내는 것보다 작업을 멈추는 쪽이 안전하다)."""
    if not privacy.roster_path(folder).exists():
        return None
    return read(folder)


def write(event_id: str, folder: Path, roster: RosterFile, base_revision: int) -> RosterFile:
    """revision CAS 뒤 저장. 저장한 RosterFile(revision + 1)을 돌려준다."""
    with artifact_lock(event_id, privacy.ROSTER_LOCK):
        cur = read(folder)
        if cur.revision != base_revision:
            raise RosterConflict()
        out = roster.model_copy(update={"revision": cur.revision + 1, "updated_at": now_kst()})
        ensure_salt(folder)
        atomic_write_text(privacy.roster_path(folder), out.model_dump_json(indent=2) + "\n")
        _write_counts(folder, out)
        return out


# ---- 비밀값·HMAC ---------------------------------------------------------------------

def read_salt(folder: Path) -> bytes | None:
    try:
        data = privacy.roster_salt_path(folder).read_bytes()
    except (FileNotFoundError, OSError):
        return None
    return data or None


def ensure_salt(folder: Path) -> bytes:
    """salt가 없으면 만든다. 'xb'로 열어 두 갈래(명단·인쇄)가 동시에 만들어도 하나만 남는다
    (app.printing.rosterdata.salt와 같은 방식)."""
    s = read_salt(folder)
    if s is not None:
        return s
    path = privacy.roster_salt_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "xb") as f:
            f.write(secrets.token_bytes(SALT_BYTES))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except FileExistsError:
        pass
    return path.read_bytes()


def hmac16(salt: bytes, value) -> str:
    """HMAC-SHA256(salt, 정규화 JSON) 앞 16자."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True,
                                                            separators=(",", ":"), default=str)
    return hmac.new(salt, text.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def person_key_hashes(salt: bytes, a: Attendee) -> list[str]:
    """묘비·병합용 (성명, 전화)·(성명, 이메일) 키의 HMAC."""
    out = []
    if a.name and a.phone:
        out.append(hmac16(salt, f"np|{a.name}|{nz.phone_digits(a.phone) or a.phone}"))
    if a.name and a.email:
        out.append(hmac16(salt, f"ne|{a.name}|{a.email.lower()}"))
    return out


# ---- id ------------------------------------------------------------------------------

def new_attendee_id() -> str:
    return "a_" + secrets.token_hex(6)


def new_source_id() -> str:
    return "s_" + secrets.token_hex(6)


# ---- 화면 저장 ----------------------------------------------------------------------

def normalize_attendee(a: Attendee) -> Attendee:
    """화면에서 들어온 값도 가져오기와 같은 규칙으로 정규화한다."""
    return a.model_copy(update={
        "name": nz.name(a.name), "name_en": nz.name_en(a.name_en),
        "affiliation": nz.text(a.affiliation), "position": nz.text(a.position),
        "phone": nz.phone(a.phone), "email": nz.email(a.email), "car_plate": nz.car_plate(a.car_plate),
        "seat": nz.text(a.seat), "note": nz.text(a.note) if "\n" not in a.note else a.note.strip(),
        "tags": [t.strip() for t in a.tags if t and t.strip()],
    })


def tombstone(salt: bytes, a: Attendee, at: datetime) -> RosterTombstone:
    return RosterTombstone(removed_at=at, source_keys=dict(a.source_keys), key_hashes=person_key_hashes(salt, a))


def manual_source(roster: RosterFile, label: str = MANUAL_LABEL, at: datetime | None = None) -> RosterSource:
    """같은 이름의 manual 출처가 있으면 그것, 없으면 새로 만들어 roster.sources에 더한다."""
    for s in roster.sources:
        if s.file_kind == "manual" and s.label == label:
            return s
    src = RosterSource(id=new_source_id(), label=label, file_kind="manual", imported_at=at or now_kst())
    roster.sources.append(src)
    return src


def apply_screen_save(cur: RosterFile, incoming: list[Attendee], salt: bytes,
                      now: datetime | None = None) -> RosterFile:
    """화면 저장 내용(RosterSave.attendees)을 지금 명단에 적용한 새 RosterFile(revision은 그대로).

    - 있는 id: 고친 필드를 edited에 더한다. 서버 관리 필드는 저장된 값을 쓴다. guest_no는 None(연결 끊기)만 받는다.
    - 새 id(또는 모르는 id): 새 사람. 출처는 '직접 입력'.
    - 빠진 id: [명단에서 지우기] — 값 없는 묘비를 남긴다.
    """
    now = now or now_kst()
    out = cur.model_copy(deep=True)
    by_id = {a.id: a for a in cur.attendees}
    seen: set[str] = set()
    result: list[Attendee] = []
    for raw in incoming:
        a = normalize_attendee(raw)
        if not a.name:
            raise RosterInvalid("성명이 빈 사람이 있습니다")
        if a.id in seen:
            raise RosterInvalid("같은 id가 두 번 들어왔습니다")
        old = by_id.get(a.id)
        if old is None:
            src = manual_source(out, at=now)
            a = a.model_copy(update={
                "id": new_attendee_id(), "sources": [src.id], "source_keys": {}, "source_values": {},
                "edited": [], "seat_changed_at": None, "guest_no": None})
            src.added += 1
        else:
            changed = [f for f in EDITABLE_FIELDS if getattr(a, f) != getattr(old, f)]
            keep = {f: getattr(old, f) for f in SERVER_FIELDS}
            keep["edited"] = list(dict.fromkeys([*old.edited, *changed]))
            keep["guest_no"] = None if a.guest_no is None else old.guest_no
            a = a.model_copy(update=keep)
        seen.add(a.id)
        result.append(a)
    gone = [a for a in cur.attendees if a.id not in seen]
    out.removed = [*cur.removed, *(tombstone(salt, a, now) for a in gone)]
    out.attendees = result
    return out


def save_screen(event_id: str, folder: Path, base_revision: int, incoming: list[Attendee]) -> RosterFile:
    with artifact_lock(event_id, privacy.ROSTER_LOCK):
        cur = read(folder)
        if cur.revision != base_revision:
            raise RosterConflict()
        salt = ensure_salt(folder)
        new = apply_screen_save(cur, incoming, salt)
        out = new.model_copy(update={"revision": cur.revision + 1, "updated_at": now_kst()})
        atomic_write_text(privacy.roster_path(folder), out.model_dump_json(indent=2) + "\n")
        _write_counts(folder, out)
        # 지운 사람의 이름이 글 문서에 남아 있으면 나중 삭제(outputs:names)가 찾을 수 있게 이름만 따로 둔다
        kept = {a.id for a in out.attendees}
        gone = [n for a in cur.attendees if a.id not in kept for n in (a.name, a.name_en) if n]
        if gone:
            from app.privacy import redact
            try:
                redact.remember_removed(folder, gone)
            except OSError:
                pass
        return out


def update(event_id: str, folder: Path, base_revision: int, fn) -> RosterFile:
    """잠금 안에서 읽고 fn(roster, salt) → 새 RosterFile을 CAS로 저장한다."""
    with artifact_lock(event_id, privacy.ROSTER_LOCK):
        cur = read(folder)
        if cur.revision != base_revision:
            raise RosterConflict()
        salt = ensure_salt(folder)
        new = fn(cur.model_copy(deep=True), salt)
        out = new.model_copy(update={"revision": cur.revision + 1, "updated_at": now_kst()})
        atomic_write_text(privacy.roster_path(folder), out.model_dump_json(indent=2) + "\n")
        _write_counts(folder, out)
        return out


def _write_counts(folder: Path, roster: RosterFile) -> None:
    """7단계 P-8: 명단 저장·출석 반영 때마다 비개인 출석 집계(outputs/attendance_counts.json)를 쓴다.
    집계를 못 써도 명단 저장은 그대로 둔다(docs/stage7-design.md 2-3)."""
    from app.roster import counts
    try:
        counts.write(folder, roster)
    except Exception:      # noqa: BLE001 — 부가 기록
        pass


# ---- 화면 요약 --------------------------------------------------------------------

def counts(roster: RosterFile) -> dict[str, int]:
    out: dict[str, int] = {"전체": len(roster.attendees)}
    for a in roster.attendees:
        out[a.category] = out.get(a.category, 0) + 1
        out[a.attendance] = out.get(a.attendance, 0) + 1
        if a.checked_in is True:
            out["출석"] = out.get("출석", 0) + 1
        elif a.checked_in is False:
            out["당일 불참"] = out.get("당일 불참", 0) + 1
    return out


_SYNC_HINTS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud", "mobile documents",
               "synology", "naver mybox", "mybox", "box sync")


def looks_shared(folder: Path) -> bool:
    """행사 폴더가 동기화·공유 폴더로 보이는지(경고 띠용, 추정 규칙). UNC·/Volumes(NAS 마운트)도 본다."""
    s = str(Path(folder)).replace("\\", "/").lower()
    if s.startswith("//") or s.startswith("/volumes/"):
        return True
    parts = [p for p in s.split("/") if p]
    return any(p.startswith(h) for p in parts for h in _SYNC_HINTS)
