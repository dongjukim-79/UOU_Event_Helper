"""자리배치 검사(docs/stage3-design.md 6-4). 알림 문구에 이름을 넣지 않는다(좌석 코드·인원만)."""
from __future__ import annotations

from app.contracts import Attendee, Finding, SeatingPlan
from app.seating.layouts import priority_seats
from app.seating.suggest import VIP, eligible

STAGE_SIDE_LIMIT = 6         # 단상 한 줄 좌·우 각 6명(노션 53회 후기 기준)
STAGE_ROWS_LIMIT = 2


def _codes(codes: list[str], n: int = 8) -> str:
    return ", ".join(codes[:n]) + (f" 외 {len(codes) - n}곳" if len(codes) > n else "")


def check(plan: SeatingPlan, attendees: list[Attendee]) -> list[Finding]:
    out: list[Finding] = []
    by_id = {a.id: a for a in attendees}
    seats = {s.id: s for s in plan.seats}
    people = eligible(attendees, plan)

    # 좌석 부족
    if plan.seats and len(plan.seats) < len(people):
        out.append(Finding(level="오류", kind="좌석 부족",
                           message=f"좌석 {len(plan.seats)}석이 배치 대상 {len(people)}명보다 적습니다."))

    # 한 사람이 두 좌석 / 같은 좌석 코드 두 번
    where: dict[str, list[str]] = {}
    for sid, aid in plan.assignments.items():
        if sid in seats:
            where.setdefault(aid, []).append(seats[sid].code)
    dup = [codes for codes in where.values() if len(codes) > 1]
    if dup:
        out.append(Finding(level="오류", kind="좌석 중복",
                           message=f"한 사람이 두 좌석 이상에 배정됐습니다({len(dup)}명): "
                                   + "; ".join(_codes(c, 4) for c in dup[:3])))
    codes = [s.code for s in plan.seats]
    same = sorted({c for c in codes if codes.count(c) > 1})
    if same:
        out.append(Finding(level="오류", kind="좌석 중복", message=f"같은 좌석 코드가 둘 이상입니다: {_codes(same)}"))

    # 미배정 / 명단에서 빠졌거나 불참인데 좌석이 있음
    if plan.seats:
        placed = set(where)
        missing = [a for a in people if a.id not in placed]
        if missing:
            out.append(Finding(level="주의", kind="좌석 미배정",
                               message=f"배치 대상 {len(missing)}명이 아직 좌석이 없습니다."))
        gone = [seats[sid].code for sid, aid in plan.assignments.items()
                if sid in seats and (aid not in by_id or by_id[aid].attendance == "불참")]
        if gone:
            out.append(Finding(level="주의", kind="좌석 미배정",
                               message=f"명단에서 빠졌거나 불참인 사람에게 배정된 좌석이 있습니다: {_codes(gone)}"))

    # 단상 인원
    stage_rows = [t for t in plan.tables if t.id.startswith("stage")]
    if len(stage_rows) > STAGE_ROWS_LIMIT:
        out.append(Finding(level="주의", kind="단상 인원", message=f"단상이 {len(stage_rows)}줄입니다(권장 {STAGE_ROWS_LIMIT}줄 이하)."))
    for t in [*stage_rows, *[t for t in plan.tables if t.id == "head"]]:
        side = (t.seats - 1) // 2 if t.seats % 2 else t.seats // 2
        if side > STAGE_SIDE_LIMIT:
            out.append(Finding(level="주의", kind="단상 인원",
                               message=f"{t.label}이 좌·우 각 {side}명입니다(권장 각 {STAGE_SIDE_LIMIT}명 이하)."))

    # 서열 배치(정보): 같은 테이블에서 의전 순서가 앞선 사람이 더 뒤 좌석(order 큼)에 있음
    rank = {s.id: i for i, s in enumerate(priority_seats(plan))}
    vips = [(rank[sid], by_id[aid].precedence, seats[sid].code) for sid, aid in plan.assignments.items()
            if sid in rank and aid in by_id and by_id[aid].precedence is not None and by_id[aid].category in VIP]
    vips.sort()
    bad = [code for i, (_, prec, code) in enumerate(vips) if any(p2 < prec for _, p2, _ in vips[i + 1:])]
    if bad:
        out.append(Finding(level="주의", kind="서열 배치",
                           message="의전 순서와 중앙 기준 교차 순서(편람)가 다른 좌석이 있습니다: " + _codes(bad)
                                   + ". 일부러 옮긴 것이면 그대로 두어도 됩니다."))
    return out
