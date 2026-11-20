"""판형 틀 4종과 조립 함수(docs/stage4-design.md 2-7 4번, 질문 4·15·16 — 자산(S) 갈래).

틀은 **순수 HTML/CSS 조각**이다. 이 모듈은 대표 시안(또는 판형 고정 생성본)에서 블록을 뽑아 틀 HTML
(`<main data-role="poster" class="ft ft-<frame>">`)과 틀 CSS를 돌려줄 뿐, 렌더·측정·맞춤 고리는 엔진(R)
`promo/render.py`가 한다. 껍데기(@page·토큰·@font-face·측정 스크립트)도 엔진 몫이다 — 판형 토큰 값은
`promo.formats.format_vars(fmt)`가 낸다.

틀 배정은 방향 + 비율(`contracts.frame_for`, r = 긴 변 / 짧은 변):
세로 r < 1.6 portrait, 세로 r ≥ 1.6 tall, 가로 r < 3.0 landscape, 가로 r ≥ 3.0 strip(경계값은 위쪽 구간).

슬롯(질문 16 (a)):
- 필수(어느 틀도 뺄 수 없음): 행사명·일시·장소·시그니처(logo).
- 틀이 선언한 '생략 가능' 슬롯만 뺄 수 있다(`FRAME_SPECS[frame].optional`). 뺀 것은 `FrameDoc.omitted`에
  적어 검사가 '의도 생략'으로 통과시킨다. strip은 QR·식순·신청(+ 머리 문구·행동 문구·대상·문의) 기본 끔.
- QR은 주소가 없으면 어느 틀에서든 빠진다(2-4 — '모집 QR 없음' 정보는 qr.url_findings).
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app.contracts import PromoFormat, PromoFrame, PromoSettings, PromoSignature, frame_for
from app.promo import formats as pf
from app.promo import qr as pq
from app.promo import signature as sg
from app.promo.templates.blocks import (
    MARKER_RE,
    MOVE_ROLES,
    VariantBlocks,
    extract,
    fact_span,
    inline_html,
    markers_in,
    parse,
)

TEMPLATE_DIR = Path(__file__).resolve().parent
FRAMES: tuple[PromoFrame, ...] = ("portrait", "tall", "landscape", "strip")

# ---- 사실 줄(facts 블록을 다시 짓는 순서와 이름) --------------------------------------------
FACT_MARKERS = ("행사명", "일시", "시간", "장소", "대상", "주최", "신청", "문의")
# 한 줄 = (줄 이름·표시 이름, 그 줄에 담는 표식)
FACT_LINES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("행사명", ("행사명",)),
    ("일시", ("일시", "시간")),
    ("장소", ("장소",)),
    ("대상", ("대상",)),
    ("주최", ("주최",)),
    ("신청", ("신청",)),
    ("문의", ("문의",)),
)
REQUIRED = frozenset({"행사명", "일시", "장소", "logo"})
OVERRIDE_ROLES = ("eyebrow", "title", "subtitle", "cta")      # 질문 15 — 판형별 문구 덮어쓰기
SLOT_NAMES = frozenset({"qr", "program", *MOVE_ROLES, *FACT_MARKERS, "logo"})


@dataclass(frozen=True)
class FrameSpec:
    frame: PromoFrame
    optional: frozenset[str]          # 이 틀이 뺄 수 있다고 선언한 슬롯
    default_off: frozenset[str]       # 기본으로 끈 슬롯(include로 켤 수 있음)


_COMMON_OPTIONAL = frozenset({"qr", "program"})   # 주소 없음·식순 끔(입력이 정함)
FRAME_SPECS: dict[str, FrameSpec] = {
    "portrait": FrameSpec("portrait", _COMMON_OPTIONAL, frozenset()),
    "tall": FrameSpec("tall", _COMMON_OPTIONAL, frozenset()),
    "landscape": FrameSpec("landscape", _COMMON_OPTIONAL, frozenset()),
    # 현수막 띠: 한 줄 제목 + 일시·장소 한 줄 + 시그니처(3-2). QR·식순·신청은 기본 끔(질문 16)
    "strip": FrameSpec(
        "strip",
        _COMMON_OPTIONAL | {"신청", "eyebrow", "subtitle", "cta", "대상", "문의", "host", "주최"},
        frozenset({"qr", "program", "신청", "eyebrow", "cta", "대상", "문의"}),
    ),
}

# ---- 테마(2-2 허용 짝) ----------------------------------------------------------------------
DECO_NAMES = ("none", "bar", "band", "frame")
_C = {
    "canvas": "var(--c-canvas)", "canvas-warm": "var(--c-canvas-warm)", "ink": "var(--c-ink)",
    "primary": "var(--c-primary)", "primary-deep": "var(--c-primary-deep)", "on-dark": "var(--c-on-dark)",
    "accent": "var(--c-accent)",
}
# (bg 후보, fg 후보, accent 후보)
THEME_PAIRS: dict[str, tuple[frozenset[str], frozenset[str], frozenset[str]]] = {
    "light": (frozenset({"canvas", "canvas-warm"}), frozenset({"ink", "primary"}), frozenset({"primary"})),
    "green": (frozenset({"primary"}), frozenset({"on-dark"}), frozenset({"accent"})),
    "deep": (frozenset({"primary-deep"}), frozenset({"on-dark"}), frozenset({"accent"})),
}
DEFAULT_THEME = {"bg": _C["canvas"], "fg": _C["ink"], "accent": _C["primary"], "deco": "none"}
_VAR_RE = re.compile(r"^var\(\s*--c-([a-z-]+)\s*\)$")


def _color_name(v: str | None) -> str | None:
    m = _VAR_RE.match((v or "").strip())
    return m.group(1) if m else None


def theme_pair(theme: dict[str, str]) -> str | None:
    """허용 짝 이름('light'·'green'·'deep') 또는 None(정의 없음·짝 밖)."""
    bg, fg, ac = (_color_name(theme.get(k)) for k in ("bg", "fg", "accent"))
    for name, (bgs, fgs, acs) in THEME_PAIRS.items():
        if bg in bgs and fg in fgs and ac in acs:
            return name
    return None


def normalize_theme(theme: dict[str, str] | None) -> tuple[dict[str, str], bool]:
    """시안 테마 → 틀 테마. 허용 짝 밖이면 '밝은 바탕' 짝으로 대체(2-5 표 — '토큰' 주의는 엔진 몫).

    돌려주는 값: (테마, 대체했는가)."""
    t = theme or {}
    pair = theme_pair(t)
    deco = (t.get("deco") or "").strip().strip("'\"")
    deco = deco if deco in DECO_NAMES else "none"
    if pair is None:
        return dict(DEFAULT_THEME, deco=deco), True
    out = {k: f"var(--c-{_color_name(t[k])})" for k in ("bg", "fg", "accent")}
    out["deco"] = deco
    return out, False


def is_dark(theme: dict[str, str]) -> bool:
    return _color_name(theme.get("bg")) in ("primary", "primary-deep")


# ---- 틀 CSS -------------------------------------------------------------------------------

@lru_cache(maxsize=8)
def frame_css(frame: str) -> str:
    """공통 + 틀 CSS(순수 CSS 조각, 토큰만)."""
    if frame not in FRAME_SPECS:
        raise KeyError(f"모르는 틀입니다: {frame}")
    base = (TEMPLATE_DIR / "base.css").read_text(encoding="utf-8")
    own = (TEMPLATE_DIR / f"{frame}.css").read_text(encoding="utf-8")
    return base + "\n" + own


def frame_of(fmt: PromoFormat) -> PromoFrame:
    return frame_for(fmt.w, fmt.h)


def use_variant_css(source: PromoFormat, target: PromoFormat, *, absolute_units: bool) -> bool:
    """같은 방향·같은 비율이면 대표 시안 CSS를 그대로 쓴다(2-7). 절대 단위가 남은 시안은 언제나 틀."""
    return (not absolute_units) and pf.same_proportion(source, target)


# ---- 조립 ---------------------------------------------------------------------------------

class TemplateError(ValueError):
    """틀 조립 요청이 계약을 어김(필수 슬롯 끄기·모르는 슬롯·표식 바꾼 덮어쓰기)."""


@dataclass
class FrameDoc:
    """틀에 옮긴 결과 — 엔진이 껍데기를 씌워 렌더한다."""
    format_id: str
    frame: PromoFrame
    main_html: str
    css: str
    theme: dict[str, str]
    theme_replaced: bool                      # 허용 짝 밖이라 '밝은 바탕'으로 대체함
    omitted: list[str] = field(default_factory=list)          # 틀이 선언한 생략으로 뺀 슬롯(의도 생략)
    logo: sg.LogoAsset | None = None          # 렌더가 page.route로 공급할 파일
    qr: pq.QrSvg | None = None
    markers: list[str] = field(default_factory=list)          # 남은(채우지 않은) 표식
    rejected_overrides: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)         # '로고' 주의 문구 등


def _resolve_include(frame: str, include: dict[str, bool] | None) -> set[str]:
    """켜진 생략 가능 슬롯 집합을 돌려준다(필수 슬롯은 늘 켜짐)."""
    spec = FRAME_SPECS[frame]
    off = set(spec.default_off)
    for name, on in (include or {}).items():
        if name not in SLOT_NAMES:
            raise TemplateError(f"모르는 슬롯입니다: {name}")
        if on:
            off.discard(name)
            continue
        if name in REQUIRED:
            raise TemplateError(f"{name}은(는) 어느 판형에서도 뺄 수 없습니다.")
        if name not in spec.optional:
            raise TemplateError(f"{frame} 틀은 {name}을(를) 뺄 수 있다고 선언하지 않았습니다.")
        off.add(name)
    return off


def _check_override(key: str, text: str, original: list[str]) -> bool:
    """덮어쓰기 글자가 원래 블록과 같은 표식을 갖는가(표식 조각은 바꿀 수 없다, 질문 15)."""
    if "<" in text or ">" in text:
        return False
    return sorted(m.group(1) for m in MARKER_RE.finditer(text)) == sorted(original)


def _override_html(text: str) -> str:
    lines = [html.escape(x, quote=False) for x in text.split("\n")]
    return "<br>".join(lines).strip()


def _fill(html_text: str, facts: dict[str, str] | None, program_html: str | None) -> str:
    def rep(m: re.Match) -> str:
        name = m.group(1)
        if name == "식순표" and program_html is not None:
            return program_html
        if facts is not None and name in facts:
            return fact_span(name, facts[name])
        return m.group(0)
    return MARKER_RE.sub(rep, html_text)


def _style_attr(values: dict[str, str]) -> str:
    body = ";".join(f"{k}:{v}" for k, v in values.items() if v)
    return html.escape(body, quote=True)


def assemble(variant_html: str | None, fmt: PromoFormat, *,
             signature: PromoSignature | None = None,
             qr: pq.QrSvg | None = None,
             include: dict[str, bool] | None = None,
             overrides: dict[str, str] | None = None,
             facts: dict[str, str] | None = None,
             program_html: str | None = None,
             settings: PromoSettings | None = None,
             blocks: VariantBlocks | None = None) -> FrameDoc:
    """대표 시안(또는 판형 고정 생성본) → 이 판형 틀의 `<main>`·CSS.

    - variant_html: 시안 원고 또는 현재본. None이면 `blocks`(코드가 만든 블록, `code_blocks`)를 쓴다.
    - signature: inputs.json의 시그니처. 판형 형(가로·세로)과 테마(짙은 바탕)에 맞는 파일로 바꿔 끼운다.
    - qr: make_qr 결과. None이면 QR 자리를 뺀다('qr'는 모든 틀의 생략 가능 슬롯).
    - include: 생략 가능 슬롯 켬/끔(예: 현수막 품목 show_qr → {'qr': True}). 필수 슬롯을 끄면 TemplateError.
    - overrides: PromoMeta.overrides[format_id] — {'title#0': '한 줄 제목 {{행사명}}'}. 표식이 원래 블록과
      다르면 덮어쓰지 않고 rejected_overrides에 적는다.
    - facts·program_html: 주면 표식을 사실 조각으로 채운다. 안 주면 표식을 그대로 둔다(엔진·포스터가 채움).
    """
    frame = frame_of(fmt)
    vb = blocks if blocks is not None else extract(variant_html or "")
    off = _resolve_include(frame, include)
    theme, replaced = normalize_theme(vb.theme)
    dark = is_dark(theme)
    omitted: list[str] = []
    rejected: list[str] = []
    warnings: list[str] = []
    ov = overrides or {}
    for k in ov:
        role = k.split("#")[0]
        if role not in OVERRIDE_ROLES:
            rejected.append(k)

    # 1) 옮기는 블록
    def block(role: str, tag: str, cls: str) -> str:
        keys = vb.keys(role)
        if role in off:
            if keys:
                omitted.append(role)
            return ""
        out = []
        for k in keys:
            node = vb.blocks[k]
            if k in ov and role in OVERRIDE_ROLES:
                if _check_override(k, ov[k], markers_in(node)):
                    inner = _override_html(ov[k])
                else:
                    rejected.append(k)
                    inner = inline_html(node, facts)
            else:
                inner = inline_html(node, facts)
            if inner:
                out.append(f'<{tag} class="{cls}" data-role="{role}">{inner}</{tag}>')
        return "".join(out)

    head_parts = [block("eyebrow", "p", "ft-eyebrow"), block("title", "h1", "ft-title"),
                  block("subtitle", "p", "ft-subtitle")]
    moved_markers = set(vb.moved_markers)
    if not vb.keys("title"):
        # 제목 블록이 없는 시안(정적 검사 '슬롯' 오류 대상)도 행사명은 틀이 제목으로 지킨다
        head_parts[1] = '<h1 class="ft-title" data-role="title">{{행사명}}</h1>'
        moved_markers.add("행사명")
    cta = block("cta", "p", "ft-cta")
    host = block("host", "p", "ft-host")

    # 2) 사실 줄 — 시안에 있던 표식(옮긴 블록 안의 것 제외) + 필수(일시·장소, 행사명은 제목에 없을 때)
    present = set(vb.markers) - moved_markers
    need = {"일시", "장소"} | ({"행사명"} - moved_markers)
    lines = []
    for line, names in FACT_LINES:
        use = [n for n in names if n in present or n in need]
        if not use:
            continue
        if line in off:
            omitted.append(line)
            continue
        use = [n for n in use if n not in off or n in REQUIRED]
        vals = " ".join("{{" + n + "}}" for n in use)
        label = "" if line == "행사명" else f'<span class="ft-label">{html.escape(line)}</span>'
        lines.append(f'<p class="ft-fact" data-line="{line}">{label}<span class="ft-val">{vals}</span></p>')
    facts_html = f'<div class="ft-facts" data-role="facts">{"".join(lines)}</div>'
    info = f'<div class="ft-info">{facts_html}{cta}</div>'

    # 3) 식순
    program = ""
    if "식순표" in vb.markers or "program" in vb.roles:
        if "program" in off:
            omitted.append("program")
        else:
            program = '<div class="ft-program" data-role="program">{{식순표}}</div>'

    # 4) QR
    style: dict[str, str] = {"--t-bg": theme["bg"], "--t-fg": theme["fg"], "--t-accent": theme["accent"],
                             "--t-deco": theme["deco"]}
    qr_html = ""
    if qr is None:
        if "qr" not in off:
            omitted.append("qr")
    elif "qr" in off:
        omitted.append("qr")
        qr = None
    else:
        style["--qr-side"] = pq.box_side_css(fmt, qr, settings)
        qr_html = f'<div class="ft-qr" data-slot="qr">{qr.svg}</div>'

    # 5) 시그니처 — 판형 형 하나(한 판 안에서는 한 형만), 짙은 바탕이면 흰색판 또는 흰 바탕 상자
    logo = sg.logo_for(signature, pf.orientation_of(fmt), dark=dark)
    if logo.warning:
        warnings.append(logo.warning)
    logo_html = f'<div class="ft-logo" data-slot="logo" data-white="{logo.white}">{logo.img_html()}</div>'

    if fmt.keepout:
        style["--keep"] = f"{max(max(k[2], k[3]) for k in fmt.keepout):g}{fmt.unit}"

    body = ('<div class="ft-deco" data-role="deco" aria-hidden="true"></div>'
            f'<header class="ft-head">{"".join(head_parts)}</header>'
            f"{program}{info}{qr_html}{logo_html}{host}")
    body = _fill(body, facts, program_html)
    left = sorted({m.group(1) for m in MARKER_RE.finditer(body)})
    omitted_attr = " ".join(dict.fromkeys(omitted))
    main = (f'<main data-role="poster" class="ft ft-{frame}" data-frame="{frame}" '
            f'data-format="{html.escape(fmt.id, quote=True)}" data-theme="{"dark" if dark else "light"}" '
            f'data-deco="{theme["deco"]}" data-omitted="{html.escape(omitted_attr, quote=True)}" '
            f'style="{_style_attr(style)}">{body}</main>')
    return FrameDoc(format_id=fmt.id, frame=frame, main_html=main, css=frame_css(frame), theme=theme,
                    theme_replaced=replaced, omitted=list(dict.fromkeys(omitted)), logo=logo, qr=qr,
                    markers=left, rejected_overrides=list(dict.fromkeys(rejected)), warnings=warnings)


def code_blocks(*, title: str = "{{행사명}}", subtitle: str = "", host: str = "{{주최}}",
                facts: tuple[str, ...] = ("일시", "장소"), theme: dict[str, str] | None = None) -> VariantBlocks:
    """시안 없이 코드가 짓는 블록(포스터 없는 슬라이드 표지·표시판 등 — 학교 기본 테마).

    글자는 이스케이프되고 표식 `{{…}}`는 그대로 남는다."""
    parts = [f'<h1 data-role="title">{html.escape(title, quote=False)}</h1>']
    if subtitle:
        parts.append(f'<p data-role="subtitle">{html.escape(subtitle, quote=False)}</p>')
    if host:
        parts.append(f'<p data-role="host">{html.escape(host, quote=False)}</p>')
    parts.append('<div data-role="facts">' + "".join("{{" + f + "}}" for f in facts) + "</div>")
    vb = extract('<main data-role="poster">' + "".join(parts) + "</main>")
    vb.theme = dict(theme or {})
    return vb


def page_document(doc: FrameDoc, fmt: PromoFormat, *, extra_head: str = "") -> str:
    """시험·미리보기용 최소 껍데기(판형 토큰 + 틀). 실제 출력 껍데기(@page·글꼴·글자 단계 토큰·측정 스크립트)는
    엔진(R)이 짓는다 — 이 함수는 틀이 토큰만으로 그려지는지 확인하는 용도다."""
    return ("<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
            f"<style>{pf.format_vars_css(fmt)}{extra_head}{doc.css}</style></head>"
            f"<body style=\"margin:0\">{doc.main_html}</body></html>")


__all__ = [
    "DECO_NAMES", "FACT_LINES", "FACT_MARKERS", "FRAMES", "FRAME_SPECS", "FrameDoc", "FrameSpec", "OVERRIDE_ROLES",
    "REQUIRED", "THEME_PAIRS", "TemplateError", "VariantBlocks", "assemble", "code_blocks", "extract", "fact_span",
    "frame_css", "frame_of", "is_dark", "normalize_theme", "page_document", "parse", "theme_pair",
    "use_variant_css",
]
