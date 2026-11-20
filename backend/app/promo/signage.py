"""안내 표시판(docs/stage4-design.md 3-3, 질문 27 (a)) — AI를 쓰지 않는 코드 틀.

한 장의 칸(3-3 '한 장의 칸'):

    머리(행사명 작게, 선택)            ← 초록 띠(학교 기본) 또는 포스터 테마의 띠
    [화살표]  주제어(용도, 큰 글씨)     ← data-role="title", 한 줄 칸(FIT_JS)
              (장소명, 작은 글씨)       ← data-role="subtitle", 괄호는 코드가 붙인다
              시간(선택)                ← data-role="facts", 사실 조각 data-fact="시간"
    하단 시그니처                      ← data-slot="logo"

- **위계**: 큰 글씨 = 용도, 괄호 작은 글씨 = 장소명(학위수여식 2023 '용도-장소명' 결정, S9).
- **화살표**: 항목 속성(←·↑·→·↓·↖·↗·↙·↘)이다. 오른쪽(→)을 가리키는 SVG 하나를 코드가 CSS `rotate`로 돌려
  그린다(`ARROW_ANGLE`). 가로판은 오른쪽 계열(→·↗·↘)이면 주제어 오른쪽, 나머지는 왼쪽에 두고, 세로판은 ↓·↙·↘면
  주제어 아래, 나머지는 위에 둔다.
- **판형**: A4·A3 가로·세로 4종(PROMO_FORMATS 그대로). 2-7의 판형 변환 틀을 쓰지 않고 이 파일의 틀이 가로·세로를
  직접 가진다. 크기는 판형 토큰 `--u`(짧은 변 1%)의 배수라 A4 → A3가 같은 비율로 커진다.
- **주제어 하한**: A4 60pt·A3 85pt(`formats.SIGNAGE_MAIN_MIN_PT`, 추정·설정값 — `PromoSettings.min_pt`의
  `signage:<판형 id>` 또는 `signage` 키로 덮어쓴다). 주제어는 3단계 `FIT_JS` 한 줄 칸으로 줄이되(4-3 끝) 하한
  아래로는 줄이지 않고, 그래도 넘치면 가로로 누른다(`scale_x`) — 이 경우 '넘침' 주의.
- **나머지 글자**(장소·시간·화살표)는 `--fs-scale`의 곱이라 엔진 맞춤 고리(`Renderer.fit_loop`)가 세로 넘침을 줄인다.
- **디자인**: 포스터 대표 시안(current.html)의 테마 변수 `--t-*`를 이어받는다(`theme_from_poster`). 허용 짝 밖이거나
  포스터가 없으면 학교 기본(흰 바탕·초록 띠).
- **출력**: 판형별 **PDF 한 묶음**(같은 장 n부는 쪽 반복, 판형이 섞이면 판형별 파일) + 장별 PNG(150dpi 확인용).

렌더는 엔진(`app/promo/render.py`)의 Renderer를 쓴다. 스레드 쪽(`render_signage`)은 임시 폴더에만 쓰고,
옮기기·meta 기록(`commit`)은 부르는 쪽이 이벤트 루프에서 취소를 확인한 뒤에 한다(4-1 8번).
"""
from __future__ import annotations

import html
import json
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

from app.checks import promo as pchecks
from app.contracts import (
    PROMO_FORMATS, Finding, PromoExport, PromoFormat, PromoFormatResult, PromoIssue, PromoMeta, PromoSignature,
    Settings, SignageInputs, SignItem,
)
from app.events.schema import Event
from app.printing.fit import FIT_JS
from app.promo import formats as pf
from app.promo import render as R
from app.promo import signature as sg
from app.promo import store as ps
from app.promo.templates import blocks as tb
from app.promo.templates import normalize_theme, theme_pair

MODULE = "signage"
SIGN_FORMATS: tuple[str, ...] = ("a4_l", "a4_p", "a3_l", "a3_p")      # 앱 최종(3-3), 기본 A4 가로
FILE_LABEL = {"a4_l": "A4가로", "a4_p": "A4세로", "a3_l": "A3가로", "a3_p": "A3세로"}
PNG_DPI = 150                       # 장별 확인용 PNG(인쇄 원고는 PDF)
MAX_PAGES = 300                     # 한 번에 내는 묶음 쪽 수 상한(부수 포함)
KEEP_EXPORTS = 200                  # meta.json에 남기는 출력 기록 수

# 화살표: 오른쪽(→) SVG 하나를 시계 방향으로 돌린다(CSS rotate 양수 = 시계 방향, y축 아래)
ARROW_ANGLE: dict[str, int] = {"→": 0, "↘": 45, "↓": 90, "↙": 135, "←": 180, "↖": 225, "↑": 270, "↗": 315}
_RIGHT = frozenset({"→", "↗", "↘"})
_DOWN = frozenset({"↓", "↙", "↘"})
# 굵은 화살표(viewBox 100×100, 오른쪽을 가리킴). 도형만(2-5 계약 7)
ARROW_SVG = ('<svg viewBox="0 0 100 100" aria-hidden="true">'
             '<path d="M8 38 H56 V16 L94 50 L56 84 V62 H8 Z" fill="var(--sg-arrow-c)"/></svg>')

# 종류별 기본 주제어(주제어가 비었을 때). 입구는 행사명(사실 조각)을 큰 글씨로 쓴다(3-3 '행사장 입구(행사명 + 화살표)')
KIND_DEFAULT_MAIN: dict[str, str | None] = {
    "입구": None, "화살표": "행사장", "등록": "등록", "주차": "주차장", "부대행사": "포토존",
    "대기실": "대기실", "화장실": "화장실", "출입 제한": "관계자 외 출입 금지", "자유": "",
}

# 크기(--u 배수). 주제어·머리는 FIT_JS가 폭에 맞추고, 장소·시간·화살표는 --fs-scale(맞춤 고리)로 줄어든다.
# 값은 앱 기본값(추정) — A4 가로 주제어 23u = 48.3mm ≈ 137pt(하한 60pt의 약 2.3배)
SIZES: dict[str, dict[str, float]] = {
    "landscape": {"main": 23, "sub": 10, "time": 6.5, "head": 5, "arrow": 34, "logo": 7, "gap": 4},
    "portrait": {"main": 18, "sub": 8, "time": 5.5, "head": 4.5, "arrow": 36, "logo": 12, "gap": 3},
}

# 띠·화살표 색(테마 허용 짝별, 2-2). 띠 글자는 흰색(초록 6.63:1, 짙은 초록 10.02:1)
BAND: dict[str, tuple[str, str, str]] = {
    "light": ("var(--c-primary)", "var(--c-on-dark)", "var(--c-primary)"),
    "green": ("var(--c-primary-deep)", "var(--c-on-dark)", "var(--c-accent)"),
    "deep": ("var(--c-primary)", "var(--c-on-dark)", "var(--c-accent)"),
}

SIGN_CSS = """
main.sg{position:relative;box-sizing:border-box;display:flex;flex-direction:column;width:var(--page-w);
  height:var(--page-h);margin:0;overflow:hidden;background:var(--t-bg);color:var(--t-fg);font-family:var(--font);
  font-weight:var(--w-regular);line-height:1.3;word-break:keep-all;overflow-wrap:break-word;
  break-after:page;page-break-after:always;-webkit-print-color-adjust:exact;print-color-adjust:exact}
main.sg:last-of-type{break-after:auto;page-break-after:auto}
/* :where()로 특이도 0 — 아래 칸 규칙(padding 등)이 이 초기화에 지지 않게 */
:where(main.sg) *{box-sizing:border-box;margin:0;padding:0}
.sg-head{flex:none;background:var(--sg-band);color:var(--sg-band-fg);text-align:center;
  padding:var(--safe) var(--safe) calc(var(--u) * 2);min-height:calc(var(--safe) + var(--u) * 2.5)}
.sg-head-t{display:block;font-size:var(--sg-head);font-weight:var(--w-semibold);line-height:1.3}
.sg-body{flex:1 1 auto;min-height:0;display:flex;align-items:center;justify-content:center;
  gap:var(--sg-gap);padding:calc(var(--u) * 3) var(--safe)}
main.sg[data-orient="portrait"] .sg-body{flex-direction:column}
main.sg[data-arrow-at="end"] .sg-arrow{order:2}
.sg-arrow{flex:none;width:calc(var(--sg-arrow) * var(--fs-scale));height:calc(var(--sg-arrow) * var(--fs-scale));
  line-height:0}
/* 돌리는 것은 svg 상자가 아니라 안쪽 도형이다 — 상자를 돌리면 45° 방향에서 외접 상자가 √2배로 커져 쪽 넘침이 났다(실측).
   도형은 중심 (50,50)에서 반지름 50 안에 있어 어느 각도로 돌려도 viewBox를 벗어나지 않는다 */
.sg-arrow svg{display:block;width:100%;height:100%;overflow:hidden}
.sg-arrow path{transform-box:view-box;transform-origin:50px 50px;transform:rotate(var(--sg-angle))}
.sg-words{flex:1 1 auto;min-width:0;max-width:100%;display:flex;flex-direction:column;align-items:center;
  justify-content:center;text-align:center;gap:calc(var(--u) * 1.5)}
main.sg[data-orient="portrait"] .sg-words{flex:0 1 auto;width:100%}
.sg-main{width:100%;font-size:var(--sg-main);font-weight:var(--w-bold);line-height:1.15;letter-spacing:-0.03em;
  white-space:nowrap}
.sg-sub{width:100%;font-size:calc(var(--sg-sub) * var(--fs-scale));font-weight:var(--w-semibold);line-height:1.3}
.sg-time{width:100%;font-size:calc(var(--sg-time) * var(--fs-scale));line-height:1.3}
.sg-main[data-wrap]{white-space:normal;font-size:calc(var(--sg-main) * 0.75 * var(--fs-scale));line-height:1.2}
.fit{display:inline-block;white-space:nowrap}
.sg-foot{flex:none;display:flex;justify-content:center;padding:0 var(--safe) var(--safe);line-height:0}
.sg-logo{height:var(--sg-logo);line-height:0}
.sg-logo img{display:block;height:100%;width:auto}
.sg-logo[data-white="box"]{background:var(--c-canvas);padding:calc(var(--sg-logo) * 0.18);
  height:calc(var(--sg-logo) * 1.36)}
"""


class SignageError(ValueError):
    """표시판 입력이 출력할 수 없는 상태(장 없음·쪽 수 초과·id 중복 등). API는 422로 낸다."""


# ---- 입력·판형 -----------------------------------------------------------------------------

def validate(inputs: SignageInputs) -> None:
    ids = [i.id for i in inputs.items]
    dup = sorted({x for x in ids if ids.count(x) > 1})
    if dup:
        raise SignageError(f"표시판 id가 겹칩니다: {', '.join(dup)}")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", x) for x in ids):
        raise SignageError("표시판 id는 영문·숫자·_·-로 1~40자여야 합니다.")
    if inputs.signature is not None and not sg.is_allowed(inputs.signature.file):
        raise SignageError("고를 수 없는 시그니처 파일입니다.")
    pages = sum(i.copies for i in inputs.items)
    if pages > MAX_PAGES:
        raise SignageError(f"한 번에 {MAX_PAGES}쪽까지 낼 수 있습니다(지금 {pages}쪽).")


def sign_format(item: SignItem) -> PromoFormat:
    return PROMO_FORMATS[item.format_id]


def orient(fmt: PromoFormat) -> str:
    return "landscape" if fmt.w > fmt.h else "portrait"


def main_min_pt(format_id: str, settings: Settings | None = None) -> float:
    """주제어 하한(pt). 설정 PromoSettings.min_pt의 'signage:<판형 id>' → 'signage' → 기본 표 순."""
    table = (settings or Settings()).promo.min_pt
    for k in (f"signage:{format_id}", "signage"):
        if k in table:
            return float(table[k])
    return float(pf.SIGNAGE_MAIN_MIN_PT[format_id])


def arrow_place(arrow: str, o: str) -> str:
    """'start'(왼쪽·위) 또는 'end'(오른쪽·아래)."""
    if not arrow:
        return "start"
    if o == "landscape":
        return "end" if arrow in _RIGHT else "start"
    return "end" if arrow in _DOWN else "start"


def starter_items() -> list[SignItem]:
    """처음 화면에 제안하는 장 목록(저장하지 않음). 실무 목록(artifacts.md 5장)에서 자주 쓰는 셋."""
    return [
        SignItem(id="s1", kind="입구", main="", arrow="→"),
        SignItem(id="s2", kind="등록", main="등록", sub=""),
        SignItem(id="s3", kind="화장실", main="화장실", arrow="←"),
    ]


# ---- 사실 값 --------------------------------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def time_text(event: Event, item: SignItem) -> str:
    """시간 줄. 주제어·장소와 이름이 같은 식순 줄이 있으면 그 줄 시각, 없으면 행사 시각(24시각제)."""
    keys = [k for k in (_norm(item.main), _norm(item.sub)) if k]
    for p in event.program:
        t = _norm(p.title)
        if t and any(k == t or k in t or t in k for k in keys):
            return f"{p.start}~{p.end}" if p.end else p.start
    s = event.starts_at.strftime("%H:%M")
    if event.ends_at is not None and event.ends_at.date() == event.starts_at.date():
        return f"{s}~{event.ends_at:%H:%M}"
    return s


def main_html(event: Event, item: SignItem) -> tuple[str, bool]:
    """주제어 칸 안쪽 HTML, 행사명을 주제어로 썼는가. 비면 종류 기본값(입구는 행사명)."""
    text = item.main.strip()
    if not text:
        d = KIND_DEFAULT_MAIN.get(item.kind)
        if d is None:
            return tb.fact_span("행사명", event.title), True
        text = d
    return html.escape(text, quote=False), False


def sub_text(item: SignItem) -> str:
    """'체육관' → '(체육관)'. 사용자가 괄호를 이미 붙였으면 그대로."""
    s = item.sub.strip()
    if not s:
        return ""
    if s.startswith(("(", "（")) and s.endswith((")", "）")):
        return s
    return f"({s})"


# ---- 테마·로고 ------------------------------------------------------------------------------

@dataclass
class Theme:
    values: dict[str, str]          # bg·fg·accent·deco → var(--c-*)
    pair: str                       # light·green·deep
    from_poster: bool
    replaced: bool                  # 포스터 테마가 허용 짝 밖이라 기본으로 바꿈


def resolve_theme(folder: Path | None, inputs: SignageInputs) -> Theme:
    """포스터 대표 시안 현재본의 --t-*를 이어받는다(3-3 '디자인'). 없거나 끔이면 학교 기본."""
    raw: dict[str, str] = {}
    from_poster = False
    if folder is not None and inputs.theme_from_poster:
        try:
            text = ps.current_path(folder, "poster").read_text(encoding="utf-8")
        except (FileNotFoundError, OSError, UnicodeDecodeError):
            text = ""
        if text:
            raw = tb.extract(text).theme
            from_poster = True
    values, replaced = normalize_theme(raw)
    pair = theme_pair(values) or "light"
    return Theme(values=values, pair=pair, from_poster=from_poster, replaced=bool(from_poster and raw and replaced))


def resolve_signature(event: Event, inputs: SignageInputs) -> tuple[PromoSignature, str | None]:
    if inputs.signature is not None and inputs.signature.matched == "user":
        return inputs.signature, None
    ch = sg.choose(event.organizer.department)
    return ch.signature, ch.warning


# ---- 한 장 ----------------------------------------------------------------------------------

@dataclass
class Sheet:
    """한 장(부수 반복 전). where는 화면 위치 이름('2번 표시판(A4 가로)')."""
    no: int
    item: SignItem
    fmt: PromoFormat
    main: str                       # <main class="sg">…</main>
    logo: sg.LogoAsset
    min_pt: float
    where: str


def _px_per_unit(fmt: PromoFormat) -> float:
    return R.unit_px(fmt)


def sheet_main(event: Event, item: SignItem, fmt: PromoFormat, theme: Theme, logo: sg.LogoAsset, *,
               min_pt: float, no: int = 1) -> str:
    """한 장의 <main>. 크기는 --u 배수, 색은 --t-*·--c-*만 쓴다(토큰만)."""
    o = orient(fmt)
    z = SIZES[o]
    band, band_fg, arrow_c = BAND.get(theme.pair, BAND["light"])
    t = theme.values
    u_px = min(fmt.w, fmt.h) / 100 * _px_per_unit(fmt)
    base_px = z["main"] * u_px
    min_px = min_pt * R.PT_PX
    data_min = max(0.05, min(1.0, min_px / base_px))
    head_min = 0.6
    style = {
        "--t-bg": t["bg"], "--t-fg": t["fg"], "--t-accent": t["accent"], "--t-deco": t.get("deco", "none"),
        "--sg-band": band, "--sg-band-fg": band_fg, "--sg-arrow-c": arrow_c,
        "--sg-main": f"calc({z['main']:g} * var(--u))", "--sg-sub": f"calc({z['sub']:g} * var(--u))",
        "--sg-time": f"calc({z['time']:g} * var(--u))", "--sg-head": f"calc({z['head']:g} * var(--u))",
        "--sg-arrow": f"calc({z['arrow']:g} * var(--u))", "--sg-logo": f"calc({z['logo']:g} * var(--u))",
        "--sg-gap": f"calc({z['gap']:g} * var(--u))",
        "--sg-angle": f"{ARROW_ANGLE.get(item.arrow, 0)}deg",
    }
    style_attr = html.escape(";".join(f"{k}:{v}" for k, v in style.items()), quote=True)
    m_html, title_as_main = main_html(event, item)
    show_head = item.show_title and not title_as_main
    head = (f'<header class="sg-head" data-role="eyebrow" data-fit-box>'
            f'<span class="sg-head-t fit" data-min="{head_min}" data-fit-id="head:{no}">'
            f'{tb.fact_span("행사명", event.title)}</span></header>') if show_head else \
        '<header class="sg-head" data-role="deco"></header>'
    arrow = (f'<div class="sg-arrow" data-role="deco" data-arrow="{html.escape(item.arrow, quote=True)}" '
             f'data-angle="{ARROW_ANGLE[item.arrow]}">{ARROW_SVG}</div>') if item.arrow else ""
    if title_as_main:
        # 행사명을 주제어로 쓸 때(입구)는 길어서 한 줄 칸 대신 줄바꿈 + 맞춤 고리(--fs-scale)로 맞춘다
        words = [f'<h1 class="sg-main" data-role="title" data-wrap><span class="sg-main-t">{m_html}</span></h1>']
    else:
        words = [f'<h1 class="sg-main" data-role="title" data-fit-box><span class="sg-main-t fit" '
                 f'data-min="{data_min:.4f}" data-fit-id="main:{no}">{m_html}</span></h1>']
    st = sub_text(item)
    if st:
        words.append(f'<p class="sg-sub" data-role="subtitle">{html.escape(st, quote=False)}</p>')
    if item.show_time:
        words.append(f'<p class="sg-time" data-role="facts">{tb.fact_span("시간", time_text(event, item))}</p>')
    foot = (f'<footer class="sg-foot"><div class="sg-logo" data-slot="logo" data-white="{logo.white}">'
            f'{logo.img_html()}</div></footer>')
    return (f'<main data-role="poster" class="sg" data-kind="{html.escape(item.kind, quote=True)}" '
            f'data-sign="{html.escape(item.id, quote=True)}" data-format="{fmt.id}" data-orient="{o}" '
            f'data-arrow-at="{arrow_place(item.arrow, o)}" data-theme="{theme.pair}" style="{style_attr}">'
            f'{head}<div class="sg-body">{arrow}<div class="sg-words">{"".join(words)}</div></div>{foot}</main>')


def build_sheets(event: Event, inputs: SignageInputs, *, folder: Path | None = None,
                 settings: Settings | None = None) -> tuple[list[Sheet], Theme, list[Finding]]:
    """입력 → 장 목록 + 렌더 전 Finding(시그니처 대체·테마 대체·빈 주제어)."""
    settings = settings or Settings()
    validate(inputs)
    theme = resolve_theme(folder, inputs)
    sig, warn = resolve_signature(event, inputs)
    dark = theme.pair in ("green", "deep")
    pre: list[Finding] = []
    if warn:
        pre.append(Finding(level="주의", kind="로고", message=warn))
    if theme.replaced:
        pre.append(Finding(level="주의", kind="토큰",
                           message="포스터 대표 시안의 테마가 허용 짝 밖이라 표시판은 학교 기본(흰 바탕·초록 띠)으로 그립니다."))
    sheets: list[Sheet] = []
    logo_warned: set[str] = set()
    for no, item in enumerate(inputs.items, 1):
        fmt = sign_format(item)
        o = orient(fmt)
        logo = sg.logo_for(sig, "horizontal" if o == "landscape" else "vertical", dark=dark)
        if logo.warning and not warn and logo.warning not in logo_warned:
            logo_warned.add(logo.warning)
            pre.append(Finding(level="주의", kind="로고", message=logo.warning))
        mp = main_min_pt(fmt.id, settings)
        where = f"{no}번 표시판({fmt.label})"
        if not item.main.strip() and KIND_DEFAULT_MAIN.get(item.kind, "") == "":
            pre.append(Finding(level="오류", kind="슬롯", message=f"{where}: 주제어(용도)가 비어 있습니다."))
        sheets.append(Sheet(no=no, item=item, fmt=fmt, main=sheet_main(event, item, fmt, theme, logo, min_pt=mp, no=no),
                            logo=logo, min_pt=mp, where=where))
    return sheets, theme, pre


def logo_files(sheets: Iterable[Sheet]) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for s in sheets:
        p = sg.CI_ROOT / s.logo.file
        if p.is_file():
            out[s.logo.src] = p
    return out


def sheet_doc(sheet: Sheet, event: Event) -> R.PromoDoc:
    return R.PromoDoc(content=sheet.main, module=MODULE, files=logo_files([sheet]),
                      title=f"안내 표시판 {sheet.no}", extra_css=SIGN_CSS)


def bundle_doc(sheets: list[Sheet], event: Event) -> R.PromoDoc:
    """같은 판형 장들을 부수만큼 쪽으로 반복한 묶음(3-3 '같은 장 n부는 쪽 반복')."""
    pages = [s.main for s in sheets for _ in range(s.item.copies)]
    return R.PromoDoc(content="".join(pages), module=MODULE, files=logo_files(sheets),
                      title="안내 표시판 묶음", extra_css=SIGN_CSS)


def group_by_format(sheets: list[Sheet]) -> dict[str, list[Sheet]]:
    out: dict[str, list[Sheet]] = {}
    for fid in SIGN_FORMATS:
        grp = [s for s in sheets if s.fmt.id == fid]
        if grp:
            out[fid] = grp
    return out


# ---- 렌더(스레드 쪽) --------------------------------------------------------------------------

# FIT_JS 뒤: 가로로 누른(scaleX) 칸은 transform이 배치 폭을 줄이지 않아 쪽 넘침으로 잡혔다(실측). 누른 만큼 오른쪽
# 바깥 여백을 음수로 줘 배치 폭 = 보이는 폭으로 맞춘다(보이는 모양은 그대로)
_RUN_FIT = ("(() => {" + FIT_JS + "\n; const r = window.__fit();"
            " document.querySelectorAll('.fit[data-squeezed]').forEach(el => {"
            " const k = parseFloat(el.dataset.squeezed); const w = el.getBoundingClientRect().width / k;"
            " el.style.marginRight = (-(w * (1 - k))) + 'px'; });"
            " return r; })()")

_SIGN_MEASURE = """() => {
  const px = el => el ? parseFloat(getComputedStyle(el).fontSize) : null;
  const out = [];
  document.querySelectorAll('main.sg').forEach(m => {
    const f = m.querySelector('.sg-main-t');
    const sub = m.querySelector('.sg-sub');
    const tm = m.querySelector('.sg-time');
    const head = m.querySelector('.sg-head-t');
    const ar = m.querySelector('.sg-arrow path');
    let angle = null;
    if (ar) { const t = getComputedStyle(ar).transform;
      const mm = /matrix\\(([^)]+)\\)/.exec(t);
      if (mm) { const v = mm[1].split(',').map(Number); angle = (Math.round(Math.atan2(v[1], v[0]) * 180 / Math.PI) + 360) % 360; }
      else if (t === 'none') angle = 0; }
    const box = f ? f.closest('[data-fit-box]') : null;
    out.push({sign: m.dataset.sign, mainPx: px(f), squeezed: f && f.dataset.squeezed ? +f.dataset.squeezed : 1,
              mainW: f ? f.getBoundingClientRect().width : null, boxW: box ? box.clientWidth : null,
              subPx: px(sub), timePx: px(tm), headPx: px(head), angle,
              arrowAt: m.dataset.arrowAt, orient: m.dataset.orient});
  });
  return out;
}"""


@dataclass
class SheetRender:
    sheet: Sheet
    result: PromoFormatResult
    measure: dict
    png: Path | None
    seconds: float = 0.0


@dataclass
class SignageRender:
    """스레드 쪽 결과. 파일은 tmp에만 있다."""
    sheets: list[SheetRender] = field(default_factory=list)
    bundles: dict[str, Path] = field(default_factory=dict)        # 판형 id → 묶음 PDF(임시)
    pages: dict[str, int] = field(default_factory=dict)           # 판형 id → 쪽 수
    font_sha256: str = ""
    source_sha256: str = ""
    theme: Theme | None = None
    pre_findings: list[Finding] = field(default_factory=list)
    seconds: dict[str, float] = field(default_factory=dict)


def sign_issues(sheet: Sheet, m: dict) -> list[PromoIssue]:
    """표시판 전용 측정(문구 없음): 주제어 하한·가로 누름·위계."""
    out: list[PromoIssue] = []
    min_px = sheet.min_pt * R.PT_PX
    main_px = m.get("mainPx")
    sq = float(m.get("squeezed") or 1)
    if main_px is not None:
        eff = main_px * sq
        if eff < min_px - 0.01:
            out.append(PromoIssue(check="sign_main_small", where="title", value=round(eff / R.PT_PX, 1),
                                  limit=sheet.min_pt))
        if sq < 0.999:
            out.append(PromoIssue(check="sign_squeezed", where="title", value=round(sq, 3), limit=1.0))
        sub = m.get("subPx")
        if sub is not None and sub >= main_px:
            out.append(PromoIssue(check="sign_hierarchy", where="subtitle", value=round(sub, 1),
                                  limit=round(main_px, 1)))
    return out


SIGN_SKIP = frozenset({"empty_area"})

SIGN_RULES: dict[str, tuple[str, str, str]] = {
    "sign_main_small": ("글자 크기", "주의", "주제어가 표시판 하한보다 작습니다"),
    "sign_squeezed": ("넘침", "주의", "주제어가 길어 하한 크기에서도 넘쳐 가로로 눌렀습니다 — 줄이거나 판형을 키우세요"),
    "sign_hierarchy": ("글자 크기", "주의", "장소명이 주제어보다 크거나 같습니다(위계)"),
}


def sheet_findings(sr: SheetRender) -> list[Finding]:
    """한 장 측정 → Finding(위치 '2번 표시판(A4 가로) · 제목 블록'). 문구는 넣지 않는다."""
    # 빈 공간(정보)은 표시판에서 늘 뜬다(큰 글씨 한 줄이 본래 모양) — 표시판에서는 내지 않는다
    out = pchecks.issue_findings([i for i in sr.result.issues
                                  if not i.check.startswith("sign_") and i.check not in SIGN_SKIP],
                                 prefix=sr.sheet.where)
    for i in sr.result.issues:
        rule = SIGN_RULES.get(i.check)
        if rule is None:
            continue
        kind, level, msg = rule
        detail = ""
        if i.check == "sign_main_small" and i.value is not None:
            detail = f" ({i.value:g}pt, 기준 {i.limit:g}pt)"
        elif i.check == "sign_squeezed" and i.value is not None:
            detail = f" (가로 {i.value * 100:.0f}%)"
        out.append(Finding(level=level, kind=kind, message=f"{sr.sheet.where} · 주제어: {msg}{detail}",  # type: ignore[arg-type]
                           excerpt=i.where))
    return out


def _sheet_render(r: R.Renderer, sheet: Sheet, event: Event, font: R.RenderFont, tmp: Path,
                  settings: Settings, *, png: bool, source_sha: str) -> SheetRender:
    t0 = time.perf_counter()
    fmt = sheet.fmt
    W, H = R.css_size(fmt)
    dsf = PNG_DPI / 96
    cap = settings.promo.png_max_pixels
    if cap and W * H * dsf * dsf > cap:
        dsf = (cap / (W * H)) ** 0.5
    doc = sheet_doc(sheet, event)
    op = r.open(doc, fmt, font, dsf=dsf)
    try:
        op.page.evaluate(_RUN_FIT)                      # 주제어·머리 한 줄 칸(FIT_JS)
        opts = R.check_opts(fmt, settings, slots=("logo",))
        fr = r.fit_loop(op, opts)                       # 장소·시간·화살표 세로 넘침(--fs-scale)
        raw = fr.raw
        measure = op.page.evaluate(_SIGN_MEASURE)[0]
        totals, fallback = r.platform_fonts(op)
        r.check_cancel()
        px = r.pixel_contrast(op, raw)
        texts = {x["i"]: x for x in raw.get("texts", [])}
        extra = [PromoIssue(check="glyph_fallback", where=texts[f["i"]]["where"] if f["i"] in texts else "body",
                            value=f["glyphs"]) for f in fallback]
        if not fr.ok:
            extra.append(PromoIssue(check="fit_failed", where="page", value=fr.steps, limit=R.FIT_MAX_STEPS))
        extra += sign_issues(sheet, measure)
        png_path = None
        if png:
            r.check_cancel()
            png_path = tmp / f"sheet_{sheet.no:03d}.png"
            png_path.write_bytes(op.page.screenshot(type="png", animations="disabled", full_page=False))
        if op.blocked_requests:
            extra.append(PromoIssue(check="blocked_requests", where="page", value=op.blocked_requests))
        res = PromoFormatResult(
            format_id=f"{fmt.id}@{sheet.item.id}", frame=fmt.frame, font_sha256=font.sha256,
            source_sha256=source_sha, fit_steps=fr.steps, fs_scale=round(op.fs_scale, 4),
            floor_hits=fr.floor_hits, issues=R.to_issues(raw, px, extra=extra), blocked_requests=op.blocked_requests,
            fonts=totals, png_dpi=round(dsf * 96, 1) if png else None)
    finally:
        op.close()
    return SheetRender(sheet=sheet, result=res, measure=measure, png=png_path,
                       seconds=round(time.perf_counter() - t0, 3))


def source_sha(sheets: list[Sheet]) -> str:
    return R.sha256_bytes(("\n".join(s.main + f"#{s.item.copies}" for s in sheets) + SIGN_CSS).encode("utf-8"))


def render_signage(event: Event, inputs: SignageInputs, tmp: Path, *, folder: Path | None = None,
                   settings: Settings | None = None, cancel: threading.Event | None = None,
                   browser=None, outputs: Iterable[str] = ("pdf", "png"), font: R.RenderFont | None = None
                   ) -> SignageRender:
    """스레드에서 부른다. 장마다 측정·PNG, 판형마다 묶음 PDF. tmp에만 쓴다."""
    settings = settings or Settings()
    outputs = set(outputs)
    sheets, theme, pre = build_sheets(event, inputs, folder=folder, settings=settings)
    if not sheets:
        raise SignageError("표시판을 하나 이상 추가하세요.")
    font = font or R.fonts_for_outputs(settings)[0]       # 앱 PC 프린터 출력물 — 앱 글꼴(질문 10 (b))
    out = SignageRender(font_sha256=font.sha256, source_sha256=source_sha(sheets), theme=theme, pre_findings=pre)
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    with R.Renderer(browser, cancel=cancel, settings=settings) as r:
        for s in sheets:
            r.check_cancel()
            out.sheets.append(_sheet_render(r, s, event, font, tmp, settings, png="png" in outputs,
                                            source_sha=out.source_sha256))
        out.seconds["sheets"] = round(time.perf_counter() - t0, 3)
        if "pdf" in outputs:
            t1 = time.perf_counter()
            scale_of = {sr.sheet.no: sr.result.fs_scale for sr in out.sheets}
            for fid, grp in group_by_format(sheets).items():
                r.check_cancel()
                fmt = PROMO_FORMATS[fid]
                op = r.open(bundle_doc(grp, event), fmt, font)
                try:
                    op.page.evaluate(_RUN_FIT)
                    # 장마다 맞춤 고리가 정한 --fs-scale을 그 장(main)에만 다시 건다
                    op.page.evaluate("""s => { document.querySelectorAll('main.sg').forEach(m => {
                        const v = s[m.dataset.sign]; if (v && v !== 1) m.style.setProperty('--fs-scale', String(v)); }); }""",
                                     {s.item.id: scale_of[s.no] for s in grp})
                    path = r.pdf(op, tmp / f"bundle_{fid}.pdf", scale=1.0)
                finally:
                    op.close()
                out.bundles[fid] = path
                out.pages[fid] = sum(s.item.copies for s in grp)
            out.seconds["pdf"] = round(time.perf_counter() - t1, 3)
    return out


# ---- 옮기기·meta(이벤트 루프 쪽) ------------------------------------------------------------------

_SAFE_NAME = re.compile(r"^[^/\\\x00]{1,120}$")


def _next_name(d: Path, stem: str, ext: str) -> str:
    """같은 이름이 있으면 _NN을 붙여 덮어쓰지 않는다(5장, 3단계 next_name과 같은 규칙: 첫 파일도 _01)."""
    n = 1
    while (d / f"{stem}_{n:02d}{ext}").exists():
        n += 1
    return f"{stem}_{n:02d}{ext}"


def _kind_label(item: SignItem) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", item.kind)[:10] or "표시판"


def commit(event: Event, folder: Path, res: SignageRender, *, now: datetime | None = None) -> PromoMeta:
    """임시 파일을 exports/로 옮기고 meta.json(PromoMeta)·formats/*.json을 쓴다. 잠금은 부르는 쪽이 쥔다."""
    from app.events.store import now_kst
    now = now or now_kst()
    d = ps.artifact_dir(folder, MODULE)
    ex = d / ps.EXPORTS_DIR
    fdir = d / ps.FORMATS_DIR
    ex.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)
    records: list[PromoExport] = []
    findings: list[Finding] = list(res.pre_findings)
    files: list[str] = []
    for fid, tmp_pdf in res.bundles.items():
        name = _next_name(ex, f"표시판_{FILE_LABEL[fid]}", ".pdf")
        shutil.move(str(tmp_pdf), ex / name)
        files.append(name)
        records.append(PromoExport(format="pdf", format_id=fid, file=name, from_sha256=res.source_sha256,
                                   font_sha256=res.font_sha256, at=now,
                                   warnings=[f"{res.pages.get(fid, 0)}쪽"]))
    result_files: list[str] = []
    for sr in res.sheets:
        it = sr.sheet.item
        if sr.png is not None and sr.png.exists():
            name = _next_name(ex, f"표시판_{sr.sheet.no:02d}_{_kind_label(it)}_{FILE_LABEL[sr.sheet.fmt.id]}", ".png")
            shutil.move(str(sr.png), ex / name)
            files.append(name)
            records.append(PromoExport(format="png", format_id=sr.result.format_id, file=name,
                                       from_sha256=res.source_sha256, font_sha256=res.font_sha256, at=now))
        rel = f"{ps.FORMATS_DIR}/{it.id}.{res.font_sha256[:8]}.json"
        (d / rel).write_text(sr.result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        result_files.append(rel)
        findings += sheet_findings(sr)
    snap = ps.take_snapshot(event, folder, MODULE)
    old = ps.read_meta(folder, MODULE)
    meta = PromoMeta(
        module_id=MODULE, created_at=now, files=files, field_hashes=snap.field_hashes,
        artifact_hashes=snap.artifact_hashes, findings=findings,
        promo_exports=((old.promo_exports if old else []) + records)[-KEEP_EXPORTS:],
        format_results=result_files, finding_counts=pchecks.counts(findings),
    )
    ps.write_meta(folder, meta)
    return meta


def read_results(folder: Path) -> list[PromoFormatResult]:
    meta = ps.read_meta(folder, MODULE)
    if meta is None:
        return []
    d = ps.artifact_dir(folder, MODULE)
    out: list[PromoFormatResult] = []
    for rel in meta.format_results:
        try:
            out.append(PromoFormatResult.model_validate_json((d / rel).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def list_exports(folder: Path) -> list[str]:
    d = ps.exports_dir(folder, MODULE)
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".pdf", ".png"))


def resolve_export(folder: Path, name: str) -> Path:
    """exports/ 안 PDF·PNG만(경로 탈출·숨은 파일 차단)."""
    if not name or not _SAFE_NAME.match(name) or name.startswith(".") or Path(name).suffix.lower() not in (".pdf", ".png"):
        raise ps.PromoNotFound("파일을 찾을 수 없습니다.")
    base = ps.exports_dir(folder, MODULE).resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError) as e:
        raise ps.PromoNotFound("파일을 찾을 수 없습니다.") from e
    if target.parent != base or not target.is_file():
        raise ps.PromoNotFound("파일을 찾을 수 없습니다.")
    return target


def dumps_measure(res: SignageRender) -> str:
    """실측 보고용(시험·스크래치) — 장별 주제어 크기·누름·화살표 각도(문구 없음)."""
    rows = [{"no": sr.sheet.no, "format": sr.sheet.fmt.id, "min_pt": sr.sheet.min_pt,
             "main_pt": round((sr.measure.get("mainPx") or 0) / R.PT_PX, 1),
             "sub_pt": round((sr.measure.get("subPx") or 0) / R.PT_PX, 1) if sr.measure.get("subPx") else None,
             "squeezed": sr.measure.get("squeezed"), "angle": sr.measure.get("angle"),
             "fit_steps": sr.result.fit_steps, "issues": sorted({i.check for i in sr.result.issues}),
             "seconds": sr.seconds} for sr in res.sheets]
    return json.dumps({"sheets": rows, "pages": res.pages, "seconds": res.seconds}, ensure_ascii=False, indent=1)
