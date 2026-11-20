"""사람별 출력 기록 읽고 쓰기 — record_output의 몸(docs/changes-design.md 3장).

- 인쇄(명패·서명부·자리배치): private/outputs/<모듈>/roster_snapshot.json(RosterSnapshot). 사람별 마지막 출력
  시각과 그때의 필드별 HMAC(앞 16자, 행사별 salt). partial=False(전체 출력)면 교체, True(일부 다시 뽑기)면 합친다.
- 안내 문자: 내보내기 묶음마다 private/outputs/notice/recipients/<내보낸 파일 이름>.json(같은 모양). 그때 내보낸
  수신자만 적는다.
- 이름·연락처는 적지 않는다(id와 HMAC만).
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app import privacy
from app.contracts import Attendee, RosterSnapshot
from app.events.store import atomic_write_text

NOTICE = "notice"
_BATCH_RE = re.compile(r"[^/\\\x00]{1,200}")


def fields_for(module_id: str) -> list[str]:
    """그 모듈이 사람별로 적는 명단 필드. 안내 문자는 받는 사람 필드(registry.NOTICE_RECIPIENT_FIELDS)."""
    from app.modules import registry
    if module_id == NOTICE:
        return list(registry.NOTICE_RECIPIENT_FIELDS)
    m = registry.get(module_id)
    return list(m.roster_fields) if m is not None else []


def snapshot_path(folder: Path, module_id: str, batch: str | None = None) -> Path | None:
    """기록 파일 경로. 안내 문자는 batch(내보낸 파일 이름)가 있어야 하고, 경로 문자가 섞이면 None."""
    if module_id != NOTICE:
        return privacy.roster_snapshot_path(folder, module_id)
    if not batch or not _BATCH_RE.fullmatch(batch) or batch in (".", ".."):
        return None
    return privacy.private_outputs_dir(folder, NOTICE) / "recipients" / f"{batch}.json"


def read_snapshot(folder: Path, module_id: str, batch: str | None = None) -> RosterSnapshot | None:
    """없거나 깨졌으면 None(판정은 '판정 못 함')."""
    path = snapshot_path(folder, module_id, batch)
    if path is None:
        return None
    try:
        return RosterSnapshot.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return None


def _write(folder: Path, module_id: str, batch: str | None, snap: RosterSnapshot) -> None:
    path = snapshot_path(folder, module_id, batch)
    if path is None:
        raise ValueError(f"내보내기 묶음 이름이 올바르지 않습니다: {batch!r}")
    atomic_write_text(path, snap.model_dump_json(indent=2) + "\n")


def merged(old: RosterSnapshot | None, *, revision: int, printed: list[Attendee], key: bytes, fields: list[str],
           at: datetime, partial: bool) -> RosterSnapshot:
    """이번 출력분을 더한 기록. partial=False면 이번 출력분으로 바꾼다."""
    from app.printing.rosterdata import field_hashes

    snap = RosterSnapshot(roster_revision=revision)
    if old is not None and partial:
        snap.printed = dict(old.printed)
        snap.fields = {k: dict(v) for k, v in old.fields.items()}
    for a in printed:
        snap.printed[a.id] = at
        snap.fields[a.id] = field_hashes(key, a, fields)
    return snap


def _people(folder: Path, module_id: str, printed: list) -> tuple[int, list[Attendee], list[str]]:
    """(명단 revision, 적을 사람, 필드). printed는 id 또는 Attendee — Attendee면 그 값(출력이 읽은 사본)을 적는다
    (출력 도중 명단이 바뀌어도 실제로 뽑은 값이 남게). id는 지금 명단에서 찾는다."""
    from app.roster import store as rs

    fields = fields_for(module_id)
    if not fields:
        raise ValueError(f"명단을 읽지 않는 모듈입니다: {module_id}")
    roster = rs.read(folder)     # 깨졌으면 RosterInvalid(ValueError)
    by_id = {a.id: a for a in roster.attendees}
    missing = [p for p in printed if not isinstance(p, Attendee) and p not in by_id]
    if missing:
        raise ValueError(f"명단에 없는 사람입니다: {len(missing)}명")
    people: dict[str, Attendee] = {}
    for p in printed:
        a = p if isinstance(p, Attendee) else by_id[p]
        people.setdefault(a.id, a)
    return roster.revision, list(people.values()), fields


def preview(folder: Path, module_id: str, printed: list, *, at: datetime, partial: bool) -> RosterSnapshot:
    """record가 적을 기록을 쓰지 않고 만든다(명패 대조표가 출력 전에 그린다). salt가 없으면 만든다."""
    from app.roster import store as rs

    revision, people, fields = _people(folder, module_id, printed)
    salt = rs.ensure_salt(folder)
    old = read_snapshot(folder, module_id) if partial else None
    return merged(old, revision=revision, printed=people, key=salt, fields=fields, at=at, partial=partial)


def record(folder: Path, module_id: str, printed: list, *, at: datetime, partial: bool,
           batch: str | None = None) -> str:
    """사람별 값을 적고 그 사람들의 명단 해시(ExportRecord.from_sha256·안내 기록 roster_hash)를 돌려준다."""
    from app.printing.rosterdata import roster_hash
    from app.roster import store as rs

    if module_id == NOTICE and snapshot_path(folder, module_id, batch) is None:
        raise ValueError("안내 문자 기록에는 내보내기 묶음(batch)이 있어야 합니다")
    revision, people, fields = _people(folder, module_id, printed)
    salt = rs.ensure_salt(folder)
    old = read_snapshot(folder, module_id, batch) if partial else None
    snap = merged(old, revision=revision, printed=people, key=salt, fields=fields, at=at, partial=partial)
    _write(folder, module_id, batch, snap)
    return roster_hash(salt, people, fields)
