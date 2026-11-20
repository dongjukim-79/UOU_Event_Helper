"""비개인 출석 집계 — 행사 폴더 outputs/attendance_counts.json(7단계 P-8, docs/stage7-design.md 1-3·2-3).

3단계 계약의 작은 변경이다. 명단(private/roster/roster.json)을 저장하거나 출석을 반영할 때마다 **수만** 따로 남긴다:
신청·출석·현장 추가·역할 구분별 출석 수와 계산 시각. 이름·연락처·소속 값이 없으므로 개인정보 삭제 대상이 아니고
(private/ 밖), 전체 삭제로 명단·salt가 지워진 뒤에도 결과보고·만족도 응답률·회고가 이 값으로 출석 수를 잇는다.

- 쓰기는 명단 저장 경로(roster.store.write·save_screen·update)가 명단 잠금 안에서 부른다. 실패해도 명단 저장은
  막지 않는다(집계는 다음 저장 때 다시 쓴다).
- 개인정보 삭제가 명단을 지우기 직전에도 한 번 더 쓴다(privacy.purge) — 이 기능 전에 끝난 행사도 집계가 남게.
- 읽기(read)는 파일이 없거나 깨졌으면 None. 명단이 있으면 명단이 원천이고, 이 파일은 명단이 없을 때만 쓴다.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.contracts import AttendanceCounts, RosterFile
from app.events.store import atomic_write_text, now_kst

OUTPUTS_DIR = "outputs"
COUNTS_FILE = "attendance_counts.json"

# 당일 현장 추가자의 출처(file_kind, label) — 3단계 '현장 서명부'(roster.api), 5단계 전자서명(attendee.esign)
_ONSITE_SOURCES = {("manual", "현장 서명부"), ("webapp", "전자서명")}


def counts_path(folder: Path) -> Path:
    return Path(folder) / OUTPUTS_DIR / COUNTS_FILE


def _onsite_ids(roster: RosterFile) -> set[str]:
    return {s.id for s in roster.sources if (s.file_kind, s.label.strip()) in _ONSITE_SOURCES}


def compute(roster: RosterFile, now: datetime | None = None) -> AttendanceCounts:
    """명단에서 수만 센다. 명단이 비면 신청·출석 None, 모두 미반영이면 출석 None(0명과 구분, 질문 14)."""
    now = now or now_kst()
    people = roster.attendees
    if not people:
        return AttendanceCounts(computed_at=now)
    onsite = _onsite_ids(roster)
    walk = [a for a in people if a.sources and set(a.sources) <= onsite]
    walk_ids = {a.id for a in walk}
    # 신청 = 현장 추가를 뺀 명단 가운데 사전 불참이 아닌 사람(참석·미정). 미정이 기본값인 가져온 명단도 세어지게
    applied = sum(1 for a in people if a.id not in walk_ids and a.attendance != "불참")
    if all(a.checked_in is None for a in people):
        checked = None
        by_role: dict[str, int] = {}
    else:
        present = [a for a in people if a.checked_in is True]
        checked = len(present)
        by_role = {}
        for a in present:
            by_role[a.category] = by_role.get(a.category, 0) + 1
        by_role = dict(sorted(by_role.items()))
    return AttendanceCounts(applied=applied, checked_in=checked, walk_in=len(walk), by_role=by_role,
                            computed_at=now)


def write(folder: Path, roster: RosterFile, now: datetime | None = None) -> AttendanceCounts | None:
    """집계를 쓴다. 쓰지 못하면 None(명단 저장은 막지 않는다). 수가 같으면 다시 쓰지 않는다(계산 시각만 다름)."""
    c = compute(roster, now)
    old = read(folder)
    if old is not None and old.model_dump(exclude={"computed_at"}) == c.model_dump(exclude={"computed_at"}):
        return old
    try:
        path = counts_path(folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, c.model_dump_json(indent=2) + "\n")
    except OSError:
        return None
    return c


def read(folder: Path) -> AttendanceCounts | None:
    try:
        raw = counts_path(folder).read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return None
    try:
        return AttendanceCounts.model_validate_json(raw)
    except (ValueError, ValidationError):
        return None


def refresh(folder: Path, now: datetime | None = None) -> AttendanceCounts | None:
    """지금 명단으로 집계를 다시 쓴다. 명단 파일이 없거나 읽지 못하면 아무것도 하지 않는다(있던 집계를 지키게)."""
    from app.roster import store as roster_store
    try:
        roster = roster_store.read_optional(folder)
    except Exception:      # noqa: BLE001 — 깨진 명단으로 집계를 덮지 않는다
        return None
    if roster is None:
        return None
    return write(folder, roster, now)


def checked_in(folder: Path) -> int | None:
    """명단이 없을 때 쓰는 출석 수(응답률 분모 등). 파일이 없으면 None."""
    c = read(folder)
    return c.checked_in if c is not None else None
