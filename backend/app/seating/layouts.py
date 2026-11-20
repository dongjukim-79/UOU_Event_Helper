"""배치 틀과 좌석 위치·우선 순위(docs/stage3-design.md 3-3, 의전행사실무편람 p.7–16).

그림은 **객석에서 무대를 본 방향**이다(맨 위 '무 대', 질문 20). 편람 규칙은 단상에서 아래를 본 방향이므로
"단상 기준 오른쪽"은 그림의 **왼쪽**이다. 그래서 순서는 다음과 같다.

- 한 줄(단상·헤드테이블): 1번은 중앙(짝수면 중앙 두 자리 중 단상 기준 오른쪽 = 그림 왼쪽), 그다음
  단상 기준 오른쪽(그림 왼쪽)·왼쪽(그림 오른쪽)을 번갈아 바깥으로.
- 원형(회의·원탁): 1번은 무대 쪽 맨 위, 그다음 1번 자리 사람의 오른쪽(그림 왼쪽)·왼쪽을 번갈아.
- 장방형: 무대 쪽 머리 1석이 1번, 그다음 양쪽 긴 변을 위에서부터 그림 왼쪽·오른쪽 번갈아.
- U자: 위 가로변을 한 줄 규칙으로, 그다음 두 팔을 위에서부터 번갈아.
- 원탁 테이블 우선: 앞줄부터, 같은 줄에서는 중앙 → 그림 왼쪽 → 그림 오른쪽을 번갈아. 편람 "전면에서 보아
  좌측테이블이 선순위"를 '객석에서 전면(무대)을 보아 왼쪽 = 그림 왼쪽'으로 읽었다(단상 규칙의 '단상 기준
  오른쪽 = 그림 왼쪽'과 같은 쪽이 먼저가 된다). 해석이 다르면 _banquet_tables 한 곳만 바꾸면 된다.

좌석 id는 '<테이블 id>-<순서>'로 고정이라, 테이블 좌석 수가 그대로면 다시 만들어도 배정이 유지된다.
"""
from __future__ import annotations

import math

from pydantic import BaseModel, Field

from app.contracts import Attendee, Seat, SeatingKind, SeatingPlan, SeatTable

CANVAS_W, CANVAS_H = 420.0, 297.0
SEAT_GAP = 38.0                 # 한 줄 좌석 간격
STAGE_ROW_LIMIT = 13            # 단상 한 줄 최대(좌·우 각 6 + 중앙)
MEETING_TOP_MM = 34.0           # 회의 테이블 맨 위 좌석 중심의 최소 y(무대 띠 아래 20 + 칸 반 높이 6.5 + 여유)


class LayoutError(ValueError):
    """만들 수 없는 배치 틀(질문 19 밖, 좌석 수 0 등)."""


class SeatingTemplateRequest(BaseModel):
    """POST /api/events/{id}/seating/template — 배치 틀 만들기(저장하지 않음)."""
    kind: SeatingKind = "stage"
    paper: str = "A3"
    rows: int = Field(default=1, ge=1, le=2)              # 단상 줄 수
    per_row: int = Field(default=7, ge=1, le=30)          # 단상 한 줄 좌석 수
    seats: int = Field(default=8, ge=2, le=40)            # 회의 좌석 수
    tables: int = Field(default=6, ge=1, le=30)           # 원탁 수
    per_table: int = Field(default=8, ge=2, le=14)        # 원탁당 좌석
    head_seats: int = Field(default=7, ge=0, le=20)       # 헤드테이블 좌석(0이면 없음)


def _alternate_line(n: int) -> list[int]:
    """그림 왼쪽→오른쪽 위치 0..n-1을 우선 순위대로 늘어놓는다(중앙 → 그림 왼쪽 → 그림 오른쪽 …)."""
    center = (n - 1) / 2
    return sorted(range(n), key=lambda i: (abs(i - center), 0 if i <= center else 1))


def _alternate_ring(n: int) -> list[int]:
    """원형 위치(0 = 맨 위, 시계 방향 = 그림 오른쪽으로)를 우선 순위대로: 0, 그림 왼쪽 이웃, 오른쪽 이웃 …"""
    out = [0]
    m = 1
    while len(out) < n:
        for j in (n - m, m):
            if j not in out and len(out) < n:
                out.append(j)
        m += 1
    return out


def _seats_row(t: SeatTable, prefix: str) -> list[Seat]:
    n = t.seats
    xs = [t.x_mm + (i - (n - 1) / 2) * SEAT_GAP for i in range(n)]
    return [Seat(id=f"{t.id}-{order}", code=f"{prefix}{order}", table_id=t.id, order=order,
                 x_mm=round(xs[pos], 2), y_mm=t.y_mm)
            for order, pos in enumerate(_alternate_line(n), start=1)]


def ring_radius(n: int) -> float:
    return max(26.0, n * 36.0 / (2 * math.pi))


def _seats_round(t: SeatTable, prefix: str) -> list[Seat]:
    n = t.seats
    r = ring_radius(n)
    out = []
    for order, j in enumerate(_alternate_ring(n), start=1):
        a = -math.pi / 2 + 2 * math.pi * j / n
        out.append(Seat(id=f"{t.id}-{order}", code=f"{prefix}{order}", table_id=t.id, order=order,
                        x_mm=round(t.x_mm + r * math.cos(a), 2), y_mm=round(t.y_mm + r * math.sin(a), 2)))
    return out


def _seats_rect(t: SeatTable, prefix: str) -> list[Seat]:
    """머리 1석(5석 이상일 때) + 양쪽 긴 변."""
    n = t.seats
    head = 1 if n >= 5 else 0
    side = n - head
    rows = math.ceil(side / 2)
    top = t.y_mm - (rows - 1) * 16 / 2
    pts: list[tuple[float, float]] = []
    if head:
        pts.append((t.x_mm, top - 24))
    for r in range(rows):
        y = top + r * 16
        pts.append((t.x_mm - 40, y))          # 그림 왼쪽 먼저
        if len(pts) < n:
            pts.append((t.x_mm + 40, y))
    return [Seat(id=f"{t.id}-{i}", code=f"{prefix}{i}", table_id=t.id, order=i,
                 x_mm=round(x, 2), y_mm=round(y, 2)) for i, (x, y) in enumerate(pts[:n], start=1)]


def _seats_u(t: SeatTable, prefix: str) -> list[Seat]:
    n = t.seats
    top_n = max(1, math.ceil(n / 3))
    arms = n - top_n
    pts: list[tuple[float, float]] = []
    xs = [t.x_mm + (i - (top_n - 1) / 2) * SEAT_GAP for i in range(top_n)]
    for pos in _alternate_line(top_n):
        pts.append((xs[pos], t.y_mm))
    half_w = max(60.0, (top_n + 1) * SEAT_GAP / 2)
    for r in range(math.ceil(arms / 2)):
        y = t.y_mm + 22 + r * 16
        pts.append((t.x_mm - half_w, y))
        if len(pts) < n:
            pts.append((t.x_mm + half_w, y))
    return [Seat(id=f"{t.id}-{i}", code=f"{prefix}{i}", table_id=t.id, order=i,
                 x_mm=round(x, 2), y_mm=round(y, 2)) for i, (x, y) in enumerate(pts[:n], start=1)]


def _prefix(t: SeatTable) -> str:
    if t.id.startswith("stage"):
        row = t.id[len("stage"):] or "1"
        return "단상-" if row == "1" else f"단상{row}-"
    if t.id == "head":
        return "H-"
    if t.id.startswith("t") and t.id[1:].isdigit():
        return f"T{t.id[1:]}-"
    return {"round": "R-", "rect": "M-", "u": "U-"}.get(t.shape, f"{t.id}-")


def seats_for(t: SeatTable) -> list[Seat]:
    if t.shape == "grid":
        raise LayoutError("객석 지정석(격자)은 3단계에서 지원하지 않습니다(질문 19).")
    fn = {"row": _seats_row, "round": _seats_round, "rect": _seats_rect, "u": _seats_u}[t.shape]
    return fn(t, _prefix(t))


def template(req: SeatingTemplateRequest) -> SeatingPlan:
    """배치 틀 하나(배정 없음)."""
    tables: list[SeatTable] = []
    if req.kind == "theater":
        raise LayoutError("객석 지정석(격자·좌석 카드)은 3단계에서 넣지 않았습니다(질문 19). 단상·회의·원탁 중에서 고르세요.")
    if req.kind == "stage":
        if req.per_row > STAGE_ROW_LIMIT + 10:
            raise LayoutError("단상 한 줄 좌석이 너무 많습니다.")
        tables.append(SeatTable(id="stage1", label="단상 1열", shape="row", seats=req.per_row, x_mm=210, y_mm=78))
        if req.rows == 2:
            tables.append(SeatTable(id="stage2", label="단상 2열", shape="row", seats=req.per_row, x_mm=210, y_mm=52))
    elif req.kind == "meeting_round":
        # 좌석이 많아 반지름이 커져도 무대 쪽 1번 좌석이 '무 대' 띠(y 6~20) 아래에 오게 중심을 내린다
        y = max(160.0, MEETING_TOP_MM + ring_radius(req.seats))
        tables.append(SeatTable(id="round", label="회의 테이블", shape="round", seats=req.seats, x_mm=210, y_mm=y))
    elif req.kind == "meeting_rect":
        rows = math.ceil((req.seats - (1 if req.seats >= 5 else 0)) / 2)
        y = max(160.0, MEETING_TOP_MM + 24 + (rows - 1) * 8)       # _seats_rect의 머리 좌석 = top - 24
        tables.append(SeatTable(id="rect", label="회의 테이블", shape="rect", seats=req.seats, x_mm=210, y_mm=y))
    elif req.kind == "meeting_u":
        tables.append(SeatTable(id="u", label="회의 테이블", shape="u", seats=req.seats, x_mm=210, y_mm=70))
    elif req.kind == "banquet":
        top = 40.0
        if req.head_seats:
            tables.append(SeatTable(id="head", label="HEAD TABLE", shape="row", seats=req.head_seats,
                                    x_mm=210, y_mm=top))
        tables += _banquet_tables(req.tables, req.per_table, start_y=top + 50 if req.head_seats else top + 20)
    plan = SeatingPlan(kind=req.kind, paper="A4" if req.paper == "A4" else "A3", tables=tables)
    plan.seats = [s for t in tables for s in seats_for(t)]
    return plan


def _banquet_tables(count: int, per_table: int, *, start_y: float) -> list[SeatTable]:
    cols = 3 if count <= 6 else 4 if count <= 12 else 5
    rows = math.ceil(count / cols)
    # 테이블 간격은 좌석 칸이 겹치지 않게 잡는다. 종이를 넘으면 그림 쪽(svg.build_svg)이 전체를 줄여 담는다
    r = ring_radius(per_table) + 16
    dx = 2 * r + 12
    dy = 2 * r + 4
    positions: list[tuple[float, float]] = []
    for row in range(rows):
        n = min(cols, count - row * cols)
        xs = [210 + (i - (n - 1) / 2) * dx for i in range(n)]
        y = start_y + r + row * dy
        for pos in _alternate_line(n):          # 같은 줄: 중앙 → 그림 왼쪽 → 그림 오른쪽
            positions.append((xs[pos], y))
    return [SeatTable(id=f"t{no}", label=f"No.{no}", shape="round", seats=per_table,
                      x_mm=round(x, 2), y_mm=round(y, 2)) for no, (x, y) in enumerate(positions, start=1)]


def rebuild(plan: SeatingPlan) -> SeatingPlan:
    """테이블 선언에 맞게 좌석 목록을 다시 만든다. 같은 id 좌석의 고정 표시는 유지하고, 없어진 좌석의 배정은 지운다."""
    if any(t.shape == "grid" for t in plan.tables) or plan.kind == "theater":
        raise LayoutError("객석 지정석(격자)은 3단계에서 지원하지 않습니다(질문 19).")
    ids = [t.id for t in plan.tables]
    if len(set(ids)) != len(ids):
        raise LayoutError("테이블 id가 겹칩니다.")
    by_table: dict[str, list[Seat]] = {}
    for s in plan.seats:
        by_table.setdefault(s.table_id, []).append(s)
    seats: list[Seat] = []
    for t in plan.tables:
        old = {s.id: s for s in by_table.get(t.id, [])}
        for s in seats_for(t):          # 위치는 늘 테이블에서 다시 계산(끌어 놓기는 배정만 옮긴다)
            if s.id in old:
                s.pinned = old[s.id].pinned
            seats.append(s)
    plan = plan.model_copy(deep=True)
    plan.seats = seats
    valid = {s.id for s in seats}
    plan.assignments = {k: v for k, v in plan.assignments.items() if k in valid}
    return plan


def priority_seats(plan: SeatingPlan) -> list[Seat]:
    """자동 배치가 채우는 순서: 테이블 순서(단상 1열 → 2열, 헤드 → No.1 …) → 테이블 안 order."""
    rank = {t.id: i for i, t in enumerate(plan.tables)}
    # 단상은 1열(앞줄)을 먼저
    def key(s: Seat):
        tid = s.table_id
        if tid.startswith("stage"):
            return (0, int(tid[5:] or 1), s.order)
        if tid == "head":
            return (0, 0, s.order)
        return (1, rank.get(tid, 999), s.order)
    return sorted(plan.seats, key=key)


def seated(plan: SeatingPlan, attendees: list[Attendee]) -> list[tuple[Attendee, str]]:
    """배치도에 앉힌 사람과 좌석 코드(우선 순위 순). 자리배치 출력과 그 출력 대상(바뀜 판정)이 같이 쓴다."""
    people = {a.id: a for a in attendees}
    return [(people[aid], s.code) for s in priority_seats(plan)
            for aid in [plan.assignments.get(s.id)] if aid in people]
