"""인쇄·자리배치가 쓰는 명단 읽기와 명단 HMAC(docs/stage3-design.md 2-6, 6-2).

- 명단은 `private/roster/roster.json`(RosterFile). 없으면 빈 명단으로 본다.
- 해시: HMAC-SHA256(key = private/roster/salt 32바이트, 정규화 JSON)의 앞 16자.
  * 필드 값 하나: msg = json.dumps(값, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
  * @roster(meta.field_hashes): msg = 같은 방식으로 직렬화한
    [{"id": a.id, <필드>: 값, …} for a in id 순 정렬한 전체 명단] — 그 모듈의 roster_fields만.
  명단(B) 갈래의 stale 판정이 같은 식을 쓰도록 이 모듈의 `roster_hash`를 그대로 불러도 된다.
- salt가 없으면 만든다(32바이트 임의값, 이미 있으면 그대로 — 'xb'로 열어 두 갈래가 동시에 만들어도 하나만 남는다).
- 사람별 출력 기록(roster_snapshot.json)과 바뀜 판정은 app.changes(record_output·changes)가 맡는다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel

from app import privacy
from app.contracts import Attendee, RosterFile
from app.events.store import atomic_write_text
from app.roster import store as rs

# 명단 읽기·salt는 명단(B) 갈래 app.roster.store 하나로 모았다(통합). 예외도 같은 것이다.
RosterReadError = rs.RosterInvalid


def load_roster(folder: Path) -> RosterFile:
    """명단. 파일이 없으면 빈 명단(revision 0). 깨졌으면 RosterReadError(= roster.store.RosterInvalid)."""
    return rs.read(folder)


def write_roster(folder: Path, roster: RosterFile) -> None:
    """명단 쓰기(호출하는 쪽이 artifact_lock(event_id, ROSTER_LOCK)을 쥐고 revision을 맞춘다)."""
    atomic_write_text(privacy.roster_path(folder), roster.model_dump_json(indent=2) + "\n")
    rs._write_counts(folder, roster)   # 7단계 P-8: 비개인 출석 집계도 함께(docs/stage7-design.md 2-3)


def salt(folder: Path, *, create: bool = True) -> bytes | None:
    """명단 salt. create면 없을 때 만든다(roster.store.ensure_salt — 'xb'로 만들어 하나만 남는다)."""
    return rs.ensure_salt(folder) if create else rs.read_salt(folder)


def _jsonable(v):
    if isinstance(v, BaseModel):
        return v.model_dump(mode="json")
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def _dumps(v) -> bytes:
    return json.dumps(_jsonable(v), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def hmac16(key: bytes, value) -> str:
    return hmac.new(key, _dumps(value), hashlib.sha256).hexdigest()[:16]


def field_hashes(key: bytes, a: Attendee, fields: list[str]) -> dict[str, str]:
    return {f: hmac16(key, getattr(a, f, None)) for f in fields}


def roster_hash(key: bytes, attendees: list[Attendee], fields: list[str]) -> str:
    """meta.field_hashes['@roster'] 값."""
    rows = [{"id": a.id, **{f: getattr(a, f, None) for f in fields}} for a in sorted(attendees, key=lambda a: a.id)]
    return hmac16(key, rows)
