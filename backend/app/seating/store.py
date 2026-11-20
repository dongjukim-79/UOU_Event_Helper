"""private/seating.json과 [좌석 확정](docs/stage3-design.md 3-3 '확정', 7-2).

- 저장은 revision CAS(다르면 SeatingConflict → 409 roster_conflict). 잠금 artifact_lock(event_id, '@seating').
- 확정: 배정을 명단 seat에 쓴다(명단(B)의 roster.store.update — 잠금 '@roster'·revision CAS·+1). 이전 확정과 비교해 좌석이 바뀐 사람만
  seat_changed_at을 남기고, 바뀐 좌석 코드 목록(이름 없음)을 돌려준다. 확정으로 좌석을 받았던 사람이 이번
  배정에서 빠지면 seat를 비운다(가져온 좌석 열 값은 건드리지 않는다).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app import privacy
from app.contracts import RosterFile, SeatingPlan
from app.docs.store import artifact_lock
from app.events.store import atomic_write_text, now_kst
from app.printing import rosterdata
from app.roster import store as rstore
from app.seating.layouts import rebuild


class SeatingConflict(Exception):
    def __init__(self, message: str = "다른 곳에서 자리배치나 명단이 먼저 바뀌었습니다. 다시 불러온 뒤 고치세요.") -> None:
        super().__init__(message)


def read_plan(folder: Path) -> SeatingPlan:
    path = privacy.seating_path(folder)
    try:
        return SeatingPlan.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return SeatingPlan()
    except (ValueError, ValidationError) as e:
        raise ValueError("자리배치 파일(private/seating.json)이 손상됐습니다.") from e


def _write(folder: Path, plan: SeatingPlan) -> None:
    atomic_write_text(privacy.seating_path(folder), plan.model_dump_json(indent=2) + "\n")


def validate_assignments(plan: SeatingPlan, roster: RosterFile) -> None:
    ids = {a.id for a in roster.attendees}
    unknown = [aid for aid in plan.assignments.values() if aid not in ids]
    if unknown:
        raise ValueError(f"명단에 없는 사람이 배정돼 있습니다({len(unknown)}명). 명단을 다시 불러오세요.")


def save_plan(event_id: str, folder: Path, plan: SeatingPlan) -> SeatingPlan:
    """plan.revision = 읽은 revision. 다르면 SeatingConflict. 좌석은 테이블 선언에서 다시 계산한다."""
    plan = rebuild(plan)
    with artifact_lock(event_id, privacy.SEATING_LOCK):
        cur = read_plan(folder)
        if cur.revision != plan.revision:
            raise SeatingConflict()
        validate_assignments(plan, rosterdata.load_roster(folder))
        plan.revision = cur.revision + 1
        plan.confirmed_at = cur.confirmed_at
        _write(folder, plan)
    return plan


def confirm(event_id: str, folder: Path, *, base_revision: int, roster_revision: int | None = None,
            at: datetime | None = None) -> tuple[RosterFile, list[str]]:
    """배정을 명단 seat에 쓴다. (새 명단, 바뀐 좌석 코드 목록)."""
    at = at or now_kst()
    with artifact_lock(event_id, privacy.SEATING_LOCK):
        plan = read_plan(folder)
        if plan.revision != base_revision:
            raise SeatingConflict()
        codes = {s.id: s.code for s in plan.seats}
        new_seat: dict[str, str] = {}
        for sid, aid in plan.assignments.items():
            if sid in codes and aid not in new_seat:
                new_seat[aid] = codes[sid]
        changed: set[str] = set()

        def apply(roster: RosterFile, _salt: bytes) -> RosterFile:
            validate_assignments(plan, roster)
            for a in roster.attendees:
                old = a.seat
                if a.id in new_seat:
                    new = new_seat[a.id]
                elif a.seat_changed_at is not None:   # 지난 확정으로 받은 좌석 → 이번에 빠짐
                    new = ""
                else:
                    continue
                if new != old:
                    a.seat = new
                    a.seat_changed_at = at
                    changed.update(c for c in (old, new) if c)
            return roster

        base = roster_revision if roster_revision is not None else rosterdata.load_roster(folder).revision
        try:
            roster = rstore.update(event_id, folder, base, apply)      # 명단(B) 저장 경로: 잠금·CAS·salt
        except rstore.RosterConflict as e:
            raise SeatingConflict("다른 곳에서 명단이 먼저 바뀌었습니다. 명단을 다시 불러온 뒤 확정하세요.") from e
        plan.confirmed_at = at
        plan.revision += 1
        _write(folder, plan)
    return roster, sorted(changed)
