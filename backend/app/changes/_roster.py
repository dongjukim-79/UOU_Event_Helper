"""명단 바뀜의 공통 조각 — 명단·salt 한 번 읽기, 사람별 비교, 문구(docs/changes-design.md 3장).

- 사람별 비교: 출력 대상(인쇄)·그 묶음 수신자(안내 문자)를 사람별 마지막 출력 기록(RosterSnapshot)과 비교한다.
  대상이 됐는데 기록이 없음 '추가', 기록이 있는데 대상이 아님 '빠짐', 기록한 필드 값이 다름 '바뀜'.
- 글 문서(시나리오 내빈·결과보고 출석)는 사람별 기록이 없고 모듈 해시('@roster')만 비교한다(app.changes.doc).
- 문구는 이름 없이 개수만: '명단 바뀜(1명 추가, 1명 빠짐, 2명 직위)'.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.contracts import Attendee, PersonMark, RosterFile, RosterSnapshot

FIELD_LABELS = {
    "name": "성명", "name_en": "영문 성명", "affiliation": "소속", "position": "직위", "category": "구분",
    "attendance": "참석 여부", "nameplate": "명패 여부", "plate_text": "명패 문안", "precedence": "의전 순서",
    "tags": "표지", "seat": "좌석", "car_plate": "차량번호", "intro_group": "소개 그룹",
    "phone": "전화", "email": "이메일", "consent": "동의", "checked_in": "출석",
}

# 글 문서가 명단에서 보는 사람. 없으면 전원. 시나리오는 명단과 연결된 내빈(guest_no 있음)만(stage3-design 2-7)
_DOC_SELECT: dict[str, Callable[[Attendee], bool]] = {
    "scenario": lambda a: a.guest_no is not None,
}


def doc_people(module_id: str, roster: RosterFile) -> list[Attendee]:
    """글 문서의 '@roster' 해시에 넣는 사람(생성 때 app.roster.hashing.module_hashes, 판정 때 app.changes.doc)."""
    sel = _DOC_SELECT.get(module_id)
    return [a for a in roster.attendees if sel is None or sel(a)]


class _Broken:
    pass


BROKEN = _Broken()   # 깨진 명단


@dataclass
class Reads:
    """한 번의 판정(changes·changes_all·changes_batches) 동안 명단·salt·안내 내보내기 기록을 한 번만 읽는다.
    파일을 만들지 않는다."""
    folder: Path
    _roster: object = field(default=None, init=False)
    _salt: object = field(default=None, init=False)
    _notice_log: object = field(default=None, init=False)
    _read: set[str] = field(default_factory=set, init=False)

    def roster(self) -> RosterFile | None | _Broken:
        """명단(없으면 None, 깨졌으면 BROKEN)."""
        if "roster" not in self._read:
            from app.roster import store as rs
            try:
                self._roster = rs.read_optional(self.folder)
            except Exception:   # noqa: BLE001 — 깨진 명단은 판정에서 '읽을 수 없음'으로
                self._roster = BROKEN
            self._read.add("roster")
        return self._roster   # type: ignore[return-value]

    def salt(self) -> bytes | None:
        if "salt" not in self._read:
            from app.roster import store as rs
            self._salt = rs.read_salt(self.folder)
            self._read.add("salt")
        return self._salt   # type: ignore[return-value]

    def notice_log(self) -> list:
        """안내 문자 내보내기 기록(app.notice.service.read_log)."""
        if "notice_log" not in self._read:
            from app.notice import service as nsvc
            self._notice_log = nsvc.read_log(self.folder)
            self._read.add("notice_log")
        return self._notice_log   # type: ignore[return-value]


def compare(salt: bytes, snap: RosterSnapshot, targets: list[Attendee], fields: list[str], *,
            added: bool = True) -> tuple[dict[str, list[PersonMark]], dict[str, int]]:
    """(사람 id → 표시, 개수 {'추가': n, '빠짐': n, <필드>: n}). added=False(안내 문자 묶음)면 '추가'를 보지 않는다
    — 그때 내보낸 수신자만 본다. targets 순서대로, 빠진 사람은 기록 순서대로."""
    from app.printing.rosterdata import field_hashes

    marks: dict[str, list[PersonMark]] = {}
    counts: dict[str, int] = {}
    cur = {a.id: a for a in targets}
    for a in targets:
        old = snap.fields.get(a.id)
        if old is None:
            if added:
                marks[a.id] = ["추가"]
                counts["추가"] = counts.get("추가", 0) + 1
            continue
        now = field_hashes(salt, a, fields)
        diff = [f for f in fields if f in old and old[f] != now[f]]
        if diff:
            marks[a.id] = ["바뀜"]
            for f in diff:
                counts[f] = counts.get(f, 0) + 1
    for i in snap.fields:
        if i not in cur:
            marks[i] = ["빠짐"]
            counts["빠짐"] = counts.get("빠짐", 0) + 1
    return marks, counts


def describe(head: str, counts: dict[str, int]) -> str:
    """'명단 바뀜(1명 추가, 1명 빠짐, 2명 직위)'. head는 '명단 바뀜'·'받는 사람 바뀜'."""
    parts = []
    if counts.get("추가"):
        parts.append(f"{counts['추가']}명 추가")
    if counts.get("빠짐"):
        parts.append(f"{counts['빠짐']}명 빠짐")
    parts += [f"{n}명 {FIELD_LABELS.get(f, f)}" for f, n in counts.items() if f not in ("추가", "빠짐")]
    return f"{head}({', '.join(parts)})" if parts else head
