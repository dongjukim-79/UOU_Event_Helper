"""명패(docs/stage3-design.md 3-1).

- 학교 기준: 앞뒤 같은 내용, 검은 글씨(의전행사실무편람 p.32–33, p.12).
- 대상: 기본은 구분 내빈·발표자(불참 제외). 사람마다 Attendee.nameplate로 켜고 끈다. 묶음 옵션으로 참석자도.
- 면: 위 행사명(선택, 작게) / 소속(작은 줄) / 큰 줄: 성명 + 직위(성명보다 작게). plate_text로 '직위'·'성명'만.
  한·영 병기면 큰 줄 아래 영문 성명.
- 판형: A4 세로 3단 접기(99mm × 3: 위 칸 뒷면 180도, 가운데 앞면, 아래 바닥), A4 가로 3단(70mm × 3),
  A4 텐트형 반 접기(가로 A4, 105mm × 2), 사용자 치수(한 면 크기 앞·뒤 두 장, 아크릴 꽂이 삽입지).
- 글자 맞춤: 칸 너비를 넘으면 줄이고(하한 이름 45%, 소속 60%), 하한에서도 넘치면 가로 압축. 결과는
  PrintResult.fit(앞면 칸만, id 'a_xxx:name').
- 대조표: 대상자 목록·마지막 출력 시각(누적)·다시 뽑기 필요·제작자/검수자 확인 칸.
"""
from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime

from app.contracts import Attendee, NameplateInputs, RosterSnapshot
from app.events.schema import Event
from app.printing.fit import FIT_JS
from app.printing.fonts import FontChoice

SQUEEZE_WARN = 0.75          # 이보다 많이 압축하면 '글자 압축' 주의(6-2)
_VIP = ("내빈", "발표자")


@dataclass
class Geometry:
    page_w: float
    page_h: float
    face_w: float
    face_h: float
    kind: str                # 'fold3' | 'tent' | 'custom'


def geometry(inputs: NameplateInputs) -> Geometry:
    if inputs.layout == "a4_tri_portrait":
        return Geometry(210, 297, 210, 99, "fold3")
    if inputs.layout == "a4_tri_landscape":
        return Geometry(297, 210, 297, 70, "fold3")
    if inputs.layout == "a4_tent":
        return Geometry(297, 210, 297, 105, "tent")
    w, h = inputs.custom_w_mm, inputs.custom_h_mm
    if not w or not h:
        raise ValueError("사용자 치수 명패는 한 면의 가로·세로(mm)를 적어야 합니다.")
    # 한 면 조각을 A4에 올린다(여백 10mm). 세로 A4에 안 들어가면 가로 A4
    for pw, ph in ((210, 297), (297, 210)):
        if w <= pw - 20 and h <= ph - 20:
            return Geometry(pw, ph, w, h, "custom")
    raise ValueError("사용자 치수가 A4(여백 10mm)보다 큽니다. 한 면 크기를 다시 확인하세요.")


# ---- 대상·문안 ---------------------------------------------------------------------------

def is_target(a: Attendee, inputs: NameplateInputs) -> bool:
    if a.attendance == "불참":
        return False
    if a.nameplate is not None:
        return a.nameplate
    return a.category in _VIP or (inputs.include_attendees and a.category == "참석자")


def order_key(index: dict[str, int]):
    """의전 순서(없으면 뒤) → 명단 순."""
    return lambda a: (a.precedence is None, a.precedence or 0, index.get(a.id, 0))


def targets(attendees: list[Attendee], inputs: NameplateInputs) -> list[Attendee]:
    index = {a.id: i for i, a in enumerate(attendees)}
    return sorted((a for a in attendees if is_target(a, inputs)), key=order_key(index))


def plate_text(a: Attendee, inputs: NameplateInputs) -> str:
    return a.plate_text or inputs.default_plate_text


@dataclass
class FaceText:
    sub: str            # 소속 줄
    main: str           # 큰 줄(성명 또는 직위)
    main_small: str     # 큰 줄 뒤에 작게 붙는 직위
    en: str = ""


def face_text(a: Attendee, inputs: NameplateInputs) -> FaceText:
    pt = plate_text(a, inputs)
    if pt == "직위":
        # 직위가 비면 오류(6-2 '명단 빈칸')로 알리고, 빈 명패가 나가지 않게 성명을 쓴다
        main = a.position or a.name
        return FaceText(sub=a.affiliation, main=main, main_small="",
                        en=a.name_en if inputs.bilingual and not a.position else "")
    small = a.position if pt == "성명+직위" else ""
    return FaceText(sub=a.affiliation, main=a.name, main_small=small, en=a.name_en if inputs.bilingual else "")


# ---- HTML ------------------------------------------------------------------------------

def _e(s: str) -> str:
    return html.escape(s or "", quote=True)


def _face(t: FaceText | None, *, title: str, geo: Geometry, fid: str | None) -> str:
    """한 면. fid가 있으면(앞면) 맞춤 결과를 돌려받는다."""
    if t is None:
        inner = f'<div class="ttl">{_e(title)}</div>' if title else ""
        return f'<div class="face blank" data-fit-box>{inner}</div>'

    def attr(slot: str) -> str:
        return f' data-fit-id="{_e(fid)}:{slot}"' if fid else ""

    parts = []
    if title:
        parts.append(f'<div class="row"><span class="fit ttl" data-min="0.6"{attr("title")}>{_e(title)}</span></div>')
    if t.sub:
        parts.append(f'<div class="row"><span class="fit sub" data-min="0.6"{attr("sub")}>{_e(t.sub)}</span></div>')
    small = f'<span class="pos">{_e(t.main_small)}</span>' if t.main_small else ""
    parts.append(f'<div class="row"><span class="fit main" data-min="0.45"{attr("name")}>'
                 f'<span class="nm">{_e(t.main)}</span>{small}</span></div>')
    if t.en:
        parts.append(f'<div class="row"><span class="fit en" data-min="0.6"{attr("en")}>{_e(t.en)}</span></div>')
    return f'<div class="face" data-fit-box>{"".join(parts)}</div>'


def _css(geo: Geometry, font: FontChoice, *, title: bool = True, en: bool = True) -> str:
    fh = geo.face_h
    name_mm = fh * 0.40 if geo.kind != "custom" else fh * 0.36
    sub_mm = max(4.5, fh * 0.075)
    ttl_mm = max(3.5, fh * 0.05)
    en_mm = max(4.5, fh * 0.09)
    # 줄 높이(1.15배) + 줄 사이 간격의 합이 면 안쪽 높이(위아래 10%씩 뺀 80%)를 넘으면 모든 줄을 같은 비율로 줄인다.
    # 높이가 낮은 사용자 치수 삽입지에서 하한(4.5mm·3.5mm) 때문에 행사명·영문 줄이 면 밖으로 잘리는 것을 막는다
    rows = [name_mm, sub_mm] + ([ttl_mm] if title else []) + ([en_mm] if en else [])
    gaps = (len(rows) - 1) * fh * 0.025
    need = sum(rows) * 1.15 + gaps
    room = fh * 0.8
    if need > room:
        k = (room - gaps) / (sum(rows) * 1.15)       # 간격은 그대로, 글자만 줄인다
        name_mm, sub_mm, ttl_mm, en_mm = name_mm * k, sub_mm * k, ttl_mm * k, en_mm * k
    pad_x = 12 if geo.kind != "custom" else max(4, geo.face_w * 0.06)
    return f"""
{font.css()}
@page{{size:{geo.page_w}mm {geo.page_h}mm;margin:0}}
html,body{{margin:0;padding:0;background:#fff;color:#000}}
body{{font-family:{font.stack};-webkit-print-color-adjust:exact;print-color-adjust:exact}}
.pg{{width:{geo.page_w}mm;height:{geo.page_h}mm;overflow:hidden;position:relative;break-after:page}}
.pg:last-child{{break-after:auto}}
.panel{{position:relative;width:{geo.face_w}mm;height:{fh}mm;box-sizing:border-box;overflow:hidden}}
.fold3 .panel,.tent .panel{{border-bottom:0.3mm dashed #999}}
.panel:last-child{{border-bottom:none}}
.back{{transform:rotate(180deg)}}
.base{{display:flex;align-items:center;justify-content:center;color:#bbb;font-size:3mm}}
.custom .panel{{margin:10mm auto 0;border:0.2mm dashed #999}}
.face{{position:absolute;inset:{fh * 0.1:.2f}mm {pad_x}mm;display:flex;flex-direction:column;
       justify-content:center;align-items:center;gap:{fh * 0.025:.2f}mm}}
.row{{width:100%;text-align:center;line-height:1.15;white-space:nowrap}}
.fit{{display:inline-block;white-space:nowrap}}
.ttl{{font-size:{ttl_mm:.2f}mm;font-weight:400}}
.sub{{font-size:{sub_mm:.2f}mm;font-weight:400}}
.main{{font-size:{name_mm:.2f}mm;font-weight:700;letter-spacing:0.04em}}
.main .pos{{font-size:0.42em;font-weight:700;margin-left:0.35em;letter-spacing:0}}
.en{{font-size:{en_mm:.2f}mm;font-weight:400}}
"""


def _page(geo: Geometry, front: str, back: str) -> str:
    if geo.kind == "fold3":
        return (f'<section class="pg fold3"><div class="panel back">{back}</div><div class="panel front">{front}</div>'
                '<div class="panel base"><span>점선을 따라 접어 세우세요</span></div></section>')
    if geo.kind == "tent":
        return (f'<section class="pg tent"><div class="panel back">{back}</div>'
                f'<div class="panel front">{front}</div></section>')
    # 사용자 치수: 앞·뒤 두 장(둘 다 바로 선 글씨) — 한 쪽에 둘이 들어가면 같이, 아니면 쪽을 나눈다
    if 2 * geo.face_h + 30 <= geo.page_h:
        return (f'<section class="pg custom"><div class="panel front">{front}</div>'
                f'<div class="panel back-upright">{back}</div></section>')
    return (f'<section class="pg custom"><div class="panel front">{front}</div></section>'
            f'<section class="pg custom"><div class="panel back-upright">{back}</div></section>')


def build_html(event: Event, people: list[Attendee], inputs: NameplateInputs, font: FontChoice, *,
               blanks: int = 0) -> str:
    geo = geometry(inputs)
    title = event.title if inputs.show_event_title else ""
    pages = []
    for a in people:
        t = face_text(a, inputs)
        pages.append(_page(geo, _face(t, title=title, geo=geo, fid=a.id), _face(t, title=title, geo=geo, fid=None)))
    for _ in range(blanks):
        pages.append(_page(geo, _face(None, title=title, geo=geo, fid=None), _face(None, title=title, geo=geo, fid=None)))
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>명패</title>'
            f'<style>{_css(geo, font, title=bool(title), en=inputs.bilingual)}</style></head><body>{"".join(pages)}'
            f'<script>{FIT_JS}</script></body></html>')


# ---- 대조표 -------------------------------------------------------------------------------

def _fmt(dt: datetime | None) -> str:
    # %-m은 윈도우에서 안 되므로 직접 쓴다
    return f"{dt.year}. {dt.month}. {dt.day}. {dt:%H:%M}" if dt else ""


def _fmt_cell(dt: datetime | None) -> str:
    """대조표 칸: 날짜와 시각을 두 줄로(좁은 칸에서도 시각이 보이게)."""
    if not dt:
        return ""
    return f"{dt.year}. {dt.month}. {dt.day}.<br>{dt:%H:%M}"


def checklist_html(event: Event, people: list[Attendee], inputs: NameplateInputs, font: FontChoice,
                   snap: RosterSnapshot | None, changed_ids: set[str], *, at: datetime) -> str:
    rows = []
    for i, a in enumerate(people, start=1):
        printed = snap.printed.get(a.id) if snap else None
        state = "누락" if printed is None else ("다시 뽑기 필요" if a.id in changed_ids else "출력됨")
        rows.append(
            f"<tr><td>{i}</td><td>{_e(a.category)}</td><td class=l>{_e(a.affiliation)}</td><td>{_e(a.position)}</td>"
            f"<td>{_e(a.name)}</td><td>{_e(plate_text(a, inputs))}</td><td>{_fmt_cell(printed)}</td>"
            f"<td class=st>{_e(state)}</td><td></td><td></td></tr>")
    missing = sum(1 for a in people if not (snap and a.id in snap.printed))
    css = f"""{font.css()}
@page{{size:210mm 297mm;margin:14mm 10mm 14mm 10mm;
  @bottom-right{{content:counter(page) ' / ' counter(pages);font-family:{font.stack};font-size:8pt}}}}
body{{font-family:{font.stack};font-size:9pt;margin:0;color:#000}}
h1{{font-size:14pt;text-align:center;margin:0 0 2mm}}
.meta{{font-size:9pt;margin-bottom:3mm;display:flex;justify-content:space-between}}
table{{width:100%;border-collapse:collapse;table-layout:fixed}}
th,td{{border:0.25mm solid #000;padding:1mm;text-align:center;white-space:normal;word-break:keep-all;
  overflow-wrap:anywhere}}
td.l{{text-align:left}} thead{{display:table-header-group}} th{{background:#eee;font-size:8pt}} tr{{break-inside:avoid}}
td{{height:7mm}}
td.st{{font-weight:700}}
"""
    # 대조표는 1:1 대조가 목적이라 말줄임으로 자르지 않고 칸 안에서 줄을 바꾼다. 제작·검수 칸은 손으로 표시할 자리
    cols = ("<colgroup><col style='width:5%'><col style='width:7%'><col style='width:19%'><col style='width:11%'>"
            "<col style='width:12%'><col style='width:9%'><col style='width:12%'><col style='width:9%'>"
            "<col style='width:8%'><col style='width:8%'></colgroup>")
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>명패 대조표</title><style>{css}</style>'
            f'</head><body><h1>{_e(event.title)} 명패 대조표</h1>'
            f'<div class="meta"><span>대상 {len(people)}명 · 출력 기록 없음 {missing}명</span>'
            f'<span>만든 때 {_e(_fmt(at))}</span></div>'
            f'<table>{cols}<thead><tr><th>연번</th><th>구분</th><th>소속</th><th>직위</th><th>성명</th><th>문안</th>'
            f'<th>마지막 출력</th><th>상태</th><th>제작</th><th>검수</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></body></html>')
