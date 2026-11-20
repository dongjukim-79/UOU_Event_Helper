"""인쇄 명단 어댑터 — 명패·서명부·자리배치(docs/changes-design.md 3장, decisions.md 5장 '바뀜 표시').

명단 바뀜은 그 모듈의 **출력 대상**(targets) 기준으로, 사람별로 마지막에 뽑은 값(changes._record)과 비교한다.
- 명패: 명패 대상(np_mod.targets). '빠짐'을 보인다. 전체 출력 때 기록을 교체하고 일부 다시 뽑기는 합친다.
- 서명부: 서명부 행(signin.rows).
- 자리배치: 배치도에 앉힌 사람(seating.layouts.seated). 자리 없는 배치 대상은 기존 '좌석 미배정' 검사가 맡는다.
사람별 기록이 없는(옛 출력·깨진 기록·salt 없음) 출력은 숫자 없이 '판정 못 함'. 처방은 모두 [다시 출력].
"""
from __future__ import annotations

import logging
from pathlib import Path

from app.changes import _record
from app.changes._core import Hit
from app.changes._roster import BROKEN, Reads, compare, describe
from app.contracts import Attendee, PersonMark, RosterFile
from app.events.artifacts import FIELD_LABELS
from app.events.schema import Event

log = logging.getLogger(__name__)

PRINT_MODULES = frozenset({"nameplate", "signin_paper", "seating"})
CAN = frozenset({"reprint"})
UNKNOWN_TEXT = "명단 판정 못 함 — 한 번 다시 출력하면 사람별로 봅니다"
BROKEN_TEXT = "명단 바뀜(명단을 읽을 수 없음)"
PLAN_TEXT = "자리배치 바뀜(출력 뒤 배치를 고침)"


def targets(folder: Path, module_id: str, roster: RosterFile, *, inputs=None, plan=None) -> list[Attendee]:
    """그 모듈이 지금 출력할 사람(출력 순서). inputs·plan을 주지 않으면 디스크에서 읽는다."""
    from app.printing import nameplate as np_mod
    from app.printing import signin
    from app.printing import store as pst

    if module_id == "nameplate":
        return np_mod.targets(roster.attendees, inputs if inputs is not None else pst.read_inputs(folder, module_id))
    if module_id == "signin_paper":
        return signin.rows(roster.attendees, inputs if inputs is not None else pst.read_inputs(folder, module_id))
    if module_id == "seating":
        from app.seating import store as sstore
        from app.seating.layouts import seated
        return [a for a, _ in seated(plan if plan is not None else sstore.read_plan(folder), roster.attendees)]
    raise ValueError(f"인쇄 모듈이 아닙니다: {module_id}")


def person_marks(folder: Path, module_id: str, people: list[Attendee], *, reads: Reads | None = None
                 ) -> tuple[dict[str, list[PersonMark]], dict[str, int]] | None:
    """출력 대상 people과 사람별 기록의 비교 (사람 id → 표시, 개수). 기록·salt가 없으면 None(판정 못 함)."""
    reads = reads or Reads(Path(folder))
    snap = _record.read_snapshot(folder, module_id)
    salt = reads.salt()
    if snap is None or salt is None:
        return None
    return compare(salt, snap, people, _record.fields_for(module_id))


def compare_snapshot(folder: Path, module_id: str, snap, people: list[Attendee]) -> dict[str, list[PersonMark]]:
    """주어진 기록(출력 전에 미리 만든 _record.preview)과 출력 대상의 비교 — 명패 대조표의 '다시 뽑기 필요' 줄."""
    salt = Reads(Path(folder)).salt()
    if salt is None:
        return {}
    return compare(salt, snap, people, _record.fields_for(module_id))[0]


def _roster_hit(folder: Path, module_id: str, reads: Reads, plan) -> tuple[Hit | None, dict]:
    roster = reads.roster()
    if roster is BROKEN:
        return Hit("명단", BROKEN_TEXT, None, "명단"), {}
    roster = roster if isinstance(roster, RosterFile) else RosterFile()
    try:
        people = targets(folder, module_id, roster, plan=plan)
    except Exception:   # noqa: BLE001 — 입력·배치 파일이 깨져도 다른 항목은 낸다
        log.warning("출력 대상을 정하지 못함(%s) — 명단 항목 없음", module_id, exc_info=True)
        return None, {}
    got = person_marks(folder, module_id, people, reads=reads)
    if got is None:
        return Hit("판정 못 함", UNKNOWN_TEXT, "reprint"), {}
    marks, counts = got
    if not counts:
        return None, {}
    return Hit("명단", describe("명단 바뀜", counts), "reprint", "명단"), marks


def judge(event: Event, folder: Path, module_id: str, meta, reads: Reads):
    """(조각, 사람 표시)."""
    from app.docs import stale as doc_stale

    folder = Path(folder)
    info = doc_stale.compute(event, folder, meta)       # 기본정보(인쇄 meta에는 입력·산출물 근거가 없다)
    hits = [Hit("기본정보", label, "reprint")
            for label in dict.fromkeys(FIELD_LABELS.get(p, p) for p in info.fields)]
    plan = None
    if module_id == "seating":
        from app.seating import store as sstore
        try:
            plan = sstore.read_plan(folder)
        except ValueError:
            plan = None
        if plan is not None and meta.source_revision is not None and plan.revision != meta.source_revision:
            hits.append(Hit("문서별 입력", PLAN_TEXT, "reprint", whole=True))
    hit, people = _roster_hit(folder, module_id, reads, plan)
    if hit is not None:
        hits.append(hit)
    return hits, people
