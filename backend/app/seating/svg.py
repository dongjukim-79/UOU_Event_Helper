"""배치도 SVG(docs/stage3-design.md 3-3 '그림 방향'·'칸 표기'·'출력').

- 객석에서 무대를 본 그림: 맨 위 '무 대' 띠, 그림 머리에 '객석에서 본 그림' 표시(질문 20).
- 좌석 칸: 소속(위 작은 줄) / 성명 직위(아래 줄). 넘칠 때만 줄이고, 하한에서도 넘치면 textLength로 압축
  (fit.FIT_JS의 SVG 경로 — 짧은 이름 자간이 벌어지지 않게).
- names=False면 좌석 코드만(공개용 배치도).
- 화면 편집과 인쇄가 같은 SVG를 쓴다. 좌석 칸에는 data-seat(좌석 id)·data-attendee(사람 id)를 단다.
"""
from __future__ import annotations

import html
import math

from app.contracts import Attendee, SeatingPlan
from app.seating.layouts import CANVAS_H, CANVAS_W, ring_radius

PAPER_MM = {"A3": (420, 297), "A4": (297, 210)}


def _e(s: str) -> str:
    return html.escape(s or "", quote=True)


def _box_size(plan: SeatingPlan) -> tuple[float, float]:
    best = 36.0
    by_table: dict[str, list] = {}
    for s in plan.seats:
        by_table.setdefault(s.table_id, []).append(s)
    for seats in by_table.values():
        for i, a in enumerate(seats):
            for b in seats[i + 1:]:
                if abs(a.y_mm - b.y_mm) < 13:       # 같은 줄 이웃만 너비를 제한한다
                    best = min(best, math.hypot(a.x_mm - b.x_mm, a.y_mm - b.y_mm) * 0.92)
    w = max(16.0, min(36.0, best))
    return w, 13.0


ROW_LABEL_MM = 24.0      # 단상·헤드테이블 줄 이름('단상 1열')이 맨 왼쪽 좌석 칸 왼쪽에 들어갈 자리


def view_box(plan: SeatingPlan, bw: float, bh: float) -> str:
    """기본은 A3 가로 캔버스(420×297). 좌석이 캔버스를 넘으면 종이 비율을 지키며 넓혀 전체를 줄여 담는다.
    위쪽도 좌석이 캔버스 위로 나가면 넓힌다(회의 원형·장방형 틀의 무대 쪽 1번 좌석). 한 줄 테이블은 줄 이름 자리를 둔다."""
    x0, y0, x1, y1 = 0.0, 0.0, CANVAS_W, CANVAS_H
    rows = {t.id for t in plan.tables if t.shape == "row"}
    for s in plan.seats:
        left = s.x_mm - bw / 2 - 4 - (ROW_LABEL_MM if s.table_id in rows else 0)
        x0, x1 = min(x0, left), max(x1, s.x_mm + bw / 2 + 4)
        y0 = min(y0, s.y_mm - bh / 2 - 4)
        y1 = max(y1, s.y_mm + bh / 2 + 12)
    w, h = x1 - x0, y1 - y0
    ratio = CANVAS_W / CANVAS_H
    if w / h < ratio:
        extra = h * ratio - w
        x0, w = x0 - extra / 2, h * ratio
    else:
        h = w / ratio
    return f"{x0:.2f} {y0:.2f} {w:.2f} {h:.2f}"


def build_svg(plan: SeatingPlan, people: dict[str, Attendee], *, names: bool = True,
              font_stack: str = "sans-serif", title: str = "", edit_marks: bool = False) -> str:
    """edit_marks: 고정 좌석 점선 테두리 같은 편집용 표시(화면 편집용). 인쇄·공개용 배치도에는 넣지 않는다."""
    pw, ph = PAPER_MM.get(plan.paper, PAPER_MM["A3"])
    bw, bh = _box_size(plan)
    seat_of = plan.assignments
    vx, vy, vw, vh = (float(v) for v in view_box(plan, bw, bh).split())
    parts: list[str] = [
        f'<rect x="60" y="6" width="{CANVAS_W - 120}" height="14" fill="#e6e6e6" stroke="#333" stroke-width="0.3"/>',
        f'<text x="{CANVAS_W / 2}" y="15.6" font-size="6" text-anchor="middle" font-weight="700" '
        'letter-spacing="3">무 대</text>',
        f'<text x="{vx + vw - 8:.2f}" y="{vy + vh - 6:.2f}" font-size="3.2" text-anchor="end" fill="#555">'
        '객석에서 본 그림(위가 무대)</text>',
        f'<text x="{vx + vw - 8:.2f}" y="12" font-size="3.2" text-anchor="end" fill="#555">객석에서 본 그림</text>',
    ]
    if title:
        parts.append(f'<text x="{vx + 8:.2f}" y="{vy + vh - 6:.2f}" font-size="3.6" fill="#333">{_e(title)}</text>')
    # 테이블 모양
    for t in plan.tables:
        if t.shape == "round":
            r = ring_radius(t.seats) - 8
            parts.append(f'<circle cx="{t.x_mm}" cy="{t.y_mm}" r="{r:.1f}" fill="#f4f4f4" stroke="#333" stroke-width="0.4"/>'
                         f'<text x="{t.x_mm}" y="{t.y_mm + 1.5}" font-size="4.2" text-anchor="middle" font-weight="700">'
                         f'{_e(t.label)}</text>')
        elif t.shape == "rect":
            ys = [s.y_mm for s in plan.seats if s.table_id == t.id]
            top, bottom = (min(ys), max(ys)) if ys else (t.y_mm - 20, t.y_mm + 20)
            parts.append(f'<rect x="{t.x_mm - 22}" y="{top - 8}" width="44" height="{bottom - top + 16}" '
                         'fill="#f4f4f4" stroke="#333" stroke-width="0.4"/>')
        elif t.shape == "u":
            parts.append(f'<text x="{t.x_mm}" y="{t.y_mm + 22}" font-size="4" text-anchor="middle" fill="#555">'
                         f'{_e(t.label)}</text>')
        else:   # row(단상·헤드테이블)
            xs = [s.x_mm for s in plan.seats if s.table_id == t.id]
            if xs:
                parts.append(f'<text x="{min(xs) - bw / 2 - 3}" y="{t.y_mm + 1.5}" font-size="3.6" '
                             f'text-anchor="end" fill="#555">{_e(t.label)}</text>')
    # 좌석
    for s in plan.seats:
        aid = seat_of.get(s.id)
        a = people.get(aid) if aid else None
        x0, y0 = s.x_mm - bw / 2, s.y_mm - bh / 2
        pin = ' stroke-dasharray="1.2 0.8"' if (s.pinned and edit_marks) else ""
        fill = "#fff" if a else "#fafafa"
        g = [f'<g class="seat" data-seat="{_e(s.id)}" data-attendee="{_e(aid or "")}">',
             f'<rect x="{x0:.2f}" y="{y0:.2f}" width="{bw:.2f}" height="{bh}" rx="1.5" fill="{fill}" '
             f'stroke="#333" stroke-width="0.3"{pin}/>']
        max_w = bw - 2.4
        if names and a is not None:
            g.append(f'<text x="{x0 + 1}" y="{y0 + 2.6:.2f}" font-size="2.1" fill="#777">{_e(s.code)}</text>')
            if a.affiliation:
                g.append(f'<text class="fit" data-max="{max_w:.2f}" data-min="0.75" x="{s.x_mm:.2f}" y="{s.y_mm - 0.6:.2f}" '
                         f'font-size="2.9" text-anchor="middle" fill="#333" data-fit-id="{_e(a.id)}:sub">'
                         f'{_e(a.affiliation)}</text>')
            pos = f'<tspan font-size="2.9"> {_e(a.position)}</tspan>' if a.position else ""
            g.append(f'<text class="fit" data-max="{max_w:.2f}" data-min="0.7" x="{s.x_mm:.2f}" y="{s.y_mm + 4.2:.2f}" '
                     f'font-size="4.2" font-weight="700" text-anchor="middle" data-fit-id="{_e(a.id)}:name">'
                     f'{_e(a.name)}{pos}</text>')
        else:
            g.append(f'<text x="{s.x_mm:.2f}" y="{s.y_mm + 1.4:.2f}" font-size="3.6" text-anchor="middle" '
                     f'fill="{"#000" if (a is not None or not names) else "#aaa"}">{_e(s.code)}</text>')
        g.append("</g>")
        parts.append("".join(g))
    vb = view_box(plan, bw, bh)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}" '
            f'width="{pw}mm" height="{ph}mm" font-family="{_e(font_stack)}">' + "".join(parts) + "</svg>")


def page_html(svg: str, *, paper: str, font_css: str, title: str = "배치도", script: str = "") -> str:
    pw, ph = PAPER_MM.get(paper, PAPER_MM["A3"])
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{_e(title)}</title><style>{font_css}'
            f'@page{{size:{pw}mm {ph}mm;margin:0}}html,body{{margin:0;padding:0;background:#fff}}'
            f'svg{{display:block}}</style></head><body>{svg}<script>{script}</script></body></html>')
