"""자동 배치 제안(docs/stage3-design.md 3-3 '자동 배치 제안').

- 서열은 앱이 정하지 않는다. 명단의 precedence(사용자가 정함)를 쓰고, 없으면 가나다순.
- 사람 순서: 내빈·발표자(의전 순서 → 가나다) → 일반 참석자(의전 순서 → 표지·소속 묶음 → 가나다) → 스태프(뒤).
- 단상(kind 'stage')에는 내빈·발표자와 표지 '단상'인 사람만 올린다.
- 좌석 순서: layouts.priority_seats(단상 1열 → 2열, 헤드테이블 → No.1 …, 테이블 안 중앙 1번 → 교차).
- 모드: keep_pinned(기본) = 고정 좌석 유지하고 나머지 다시 / fill_empty = 지금 배정 유지하고 빈 좌석만 /
  all = 고정까지 풀고 전부 다시. 불참이 되었거나 명단에서 빠진 사람의 배정은 어느 모드에서도 지운다.
"""
from __future__ import annotations

from app.contracts import Attendee, SeatingPlan
from app.seating.layouts import priority_seats

VIP = ("내빈", "발표자")
STAGE_TAG = "단상"


def eligible(attendees: list[Attendee], plan: SeatingPlan) -> list[Attendee]:
    people = [a for a in attendees if a.attendance != "불참"]
    if plan.kind == "stage":
        people = [a for a in people if a.category in VIP or STAGE_TAG in a.tags]
    return people


def person_key(a: Attendee):
    group = 0 if a.category in VIP or STAGE_TAG in a.tags else 2 if a.category == "스태프" else 1
    prec = (a.precedence is None, a.precedence or 0)
    if group == 1:
        tag = a.tags[0] if a.tags else "￿"
        return (group, prec, tag, a.affiliation or "￿", a.name)
    return (group, prec, "", "", a.name)


def ordered(people: list[Attendee]) -> list[Attendee]:
    return sorted(people, key=person_key)


def suggest(plan: SeatingPlan, attendees: list[Attendee], mode: str = "keep_pinned") -> SeatingPlan:
    """제안한 배치(저장하지 않는다)."""
    out = plan.model_copy(deep=True)
    people = eligible(attendees, out)
    valid = {a.id for a in people}
    seat_ids = {s.id for s in out.seats}
    current = {k: v for k, v in out.assignments.items() if k in seat_ids and v in valid}
    if mode == "all":
        for s in out.seats:
            s.pinned = False
        keep: dict[str, str] = {}
    elif mode == "fill_empty":
        keep = current
    else:
        pinned = {s.id for s in out.seats if s.pinned}
        keep = {k: v for k, v in current.items() if k in pinned}
    # 한 사람이 둘 이상 고정돼 있으면 앞 좌석만 남긴다
    seen: set[str] = set()
    for sid in [s.id for s in priority_seats(out)]:
        if sid in keep:
            if keep[sid] in seen:
                del keep[sid]
            else:
                seen.add(keep[sid])
    placed = set(keep.values())
    queue = [a.id for a in ordered(people) if a.id not in placed]
    assignments = dict(keep)
    for s in priority_seats(out):
        if not queue:
            break
        if s.id in assignments:
            continue
        if s.pinned:
            continue        # 비워 둔 채 고정한 좌석은 사람이 비워 둔 자리 — 자동으로 채우면 그 사람이 고정된 것처럼 잠긴다
        assignments[s.id] = queue.pop(0)
    out.assignments = assignments
    return out
