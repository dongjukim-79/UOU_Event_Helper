"""글 문서의 명단 해시(@roster) — 행사별 비밀값을 섞은 HMAC(docs/stage3-design.md 2-6).

- 명단을 읽는 글 문서(시나리오·결과보고)는 생성할 때 meta.field_hashes['@roster']에 **그 모듈이 읽는 필드만**
  (매니페스트 roster_fields) 모은 HMAC을 적는다(module_hashes). 연락처만 바뀌면 '명단 바뀜'이 붙지 않는다.
- 시나리오는 명단과 연결된 내빈(guest_no 있음)만 보고(app.changes._roster.doc_people), 소개 순서(순서·그룹·구분)를
  따로 '@roster:order'에 적는다 — 이름만 바뀌면 '표 다시 채우기'로 되지만 순서가 바뀌면 다시 만들어야 한다(2-7).
- 해시 식은 인쇄 갈래(app.printing.rosterdata.roster_hash)와 같은 함수다.
- 판정(문구)은 app.changes가 한다. 인쇄 명단은 출력 대상 기준의 사람별 기록(app.changes._record)과 비교한다.
"""
from __future__ import annotations

from pathlib import Path

from app import privacy
from app.contracts import Attendee, RosterFile
from app.modules import registry
from app.printing import rosterdata as rd
from app.roster import store as rs

ROSTER_KEY = privacy.ROSTER_HASH_KEY            # '@roster'
ORDER_KEY = privacy.ROSTER_HASH_KEY + ":order"  # 시나리오 소개 순서
ORDER_FIELDS = ("precedence", "intro_group", "category")


def fields_for(module_id: str) -> list[str]:
    m = registry.get(module_id)
    return list(m.roster_fields) if m is not None else []


def roster_hash(salt: bytes, people: list[Attendee], fields: list[str]) -> str:
    return rd.roster_hash(salt, people, list(fields))


def module_hashes(folder: Path, module_id: str, roster: RosterFile | None = None) -> dict[str, str]:
    """meta.field_hashes에 더할 {'@roster': …}(시나리오는 '@roster:order'도). 모듈에 roster_fields가 없거나
    명단이 없으면 빈 dict(옛 meta처럼 판정하지 않음)."""
    from app.changes._roster import doc_people

    fields = fields_for(module_id)
    if not fields:
        return {}
    if roster is None:
        roster = rs.read_optional(folder)
        if roster is None:
            return {}
    salt = rs.ensure_salt(folder)
    people = doc_people(module_id, roster)
    out = {ROSTER_KEY: roster_hash(salt, people, fields)}
    if module_id == "scenario":
        out[ORDER_KEY] = roster_hash(salt, people, [f for f in ORDER_FIELDS if f in fields])
    return out
