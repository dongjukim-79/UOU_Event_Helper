"""진행 슬라이드(docs/stage4-design.md 3-4, 질문 24·25·26 — 슬라이드(L) 갈래).

AI를 쓰지 않는다(질문 25, `slides.uses_llm=False`). 모든 장은 코드가 짓는다:

- 화면 유형 9종(질문 26 (a)): 대기·표지·식순·식순 강조·발표자·QR·휴식·자유·폐회.
- **표지** = 포스터 대표 시안(현재본 current.html, 16:9 판형 고정 생성본이 있으면 그것)의 16:9 변환(2-7 틀
  `landscape` — 자산(S) `templates.assemble`). 포스터가 없거나 `theme_from_poster=False`면 학교 기본 블록
  (`templates.code_blocks`)·학교 기본 테마(흰 바탕).
- 나머지 장은 같은 테마 변수(`--t-bg`·`--t-fg`·`--t-accent`)를 쓰는 코드 틀이다(이 파일의 SLIDE_CSS, 토큰만).
- 식순·발표자는 `event.program`(시각·순서명·owner·affiliation·topic)에서 코드가 채운다. 발표자 사진은 넣지
  않는다(질문 24 (a)). 시나리오(2단계)는 순서 이름 대조(정보)와 바뀜 판정에만 쓴다(3-4 '내용 원천').
- 자유 글·휴식 안내는 사용자가 입력한 글 그대로다(AI가 연설 요지를 지어내지 않는다).

출력(3-4 '출력', 5장):
1. 16:9 **PDF**(장마다 1쪽, `@page{size:1920px 1080px}` + 장마다 `break-after: page`).
2. **발표 보기 묶음 zip**: `index.html` + `assets/logo/*.svg` + `fonts/*`(앱 밖 글꼴 = `fonts.resolve_vendor`,
   질문 10 확정 (b) 기본 윤고딕). Pretendard로 대신했을 때만 `fonts/LICENSE`(OFL 2항)를 넣는다. 앱이 넣는
   고정 스크립트(←/→·Space·Home/End·F·`#n`) 하나만 CSP 해시로 허용한다(완료 조건 6의 예외).
3. 장별 미리보기 PNG(`exports/pages/NN.png`) — 화면의 '이 화면에서 미리 발표'는 이 PNG를 넘긴다(AI HTML 안 띄움).

검사·맞춤 고리·PDF·묶음은 모두 **같은 앱 밖 글꼴**로 돈다(3-4 '글꼴'). 장마다 나머지 장을 빼고 1920×1080에서
엔진(R) `render_format`으로 6장 검사·맞춤 고리를 돌리고, 장별 `--fs-scale`을 덱 HTML의 그 장에 그대로 싣는다
(글자 단계 토큰을 `body>main`마다 다시 선언해 장마다 배율이 따로 먹게 한다).

개인정보(3-4·5장·11-1): 발표자 이름은 `event.json`의 `program.owner`와 같은 값이라 새 사본이 아니다. 다만 3단계
행사 뒤 삭제(`privacy.redact`)는 outputs/ 아래 **글 파일**에서 명단·names.json 이름을 찾고, 그 모듈에 이름이
든 글이 있으면 `exports/`(PDF·zip·하위 폴더 PNG)를 지운다. PDF·PNG 안 글자는 열어 보지 않으므로, 내보낼 때
덱 원본 `deck.html`(이름이 든 글)을 `outputs/slides/`에 함께 남기고 미리보기 PNG도 `exports/pages/`에 둔다.
그래서 명단·names.json에 있는 발표자 이름은 삭제 때 deck.html이 〔이름〕으로 되돌려지고 PDF·zip·PNG는 지워진다.
명단에 없는(행사 정보에만 쓴) 이름은 3단계와 같은 한계로 찾지 못한다.
"""
from __future__ import annotations

import base64
import hashlib
import html
import io
import re
import threading
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.contracts import (
    Finding, PromoExport, PromoFormat, PromoFormatResult, PromoInputs, PromoMeta, PromoSignature, PromoView, Settings,
    SlideKind, SlideSpec, SlidesInputs,
)
from app.events.schema import Event, ProgramItem
from app.promo import formats as pf
from app.promo import qr as pq
from app.promo import render as R
from app.promo import signature as sg
from app.promo import store as ps
from app.promo import templates as tp
from app.promo import values as pv
from app.prompting.values import datetime_text

MODULE = "slides"
FORMAT_ID = "w16x9"
DECK_FILE = "deck.html"            # 덱 원본(이름이 든 글 — 행사 뒤 삭제가 찾는 근거, 모듈 머리말)
PAGES_DIR = "pages"                # exports/pages/NN.png — 장별 미리보기
PDF_STEM = "진행슬라이드"
ZIP_STEM = "진행슬라이드_발표보기"
SCHOOL_EN = "University of Ulsan"

KIND_LABEL: dict[str, str] = {
    "대기": "식전 대기", "표지": "표지", "식순": "식순", "식순 강조": "식순(현재 순서)", "발표자": "발표자 소개",
    "QR": "QR", "휴식": "휴식·중식 안내", "자유": "자유 글", "폐회": "폐회",
}
DEFAULT_TEXT = {
    "대기": "잠시 후 행사가 시작됩니다",
    "QR": "참석 등록",
    "QR_LABEL": "휴대전화 카메라로 찍어 주세요",
    "휴식": "휴식",
    "폐회": "감사합니다",
    "식순": "식순",
}


class SlidesError(ValueError):
    """덱을 지을 수 없음(포스터 시안이 깨짐 등은 여기로 오지 않고 주의로 대신한다)."""


# ---- 장 목록 펼치기 --------------------------------------------------------------------------

def _speaker_rows(event: Event) -> list[int]:
    """발표자 소개 장을 기본으로 만들 식순 행 — 발표자(owner)가 있고 소속 또는 주제가 있는 행."""
    return [i for i, p in enumerate(event.program) if p.owner.strip() and (p.topic.strip() or p.affiliation.strip())]


def poster_qr_url(folder: Path) -> str | None:
    try:
        inp = ps.read_inputs(folder, "poster")
    except ps.PromoNotFound:
        return None
    return (getattr(inp, "qr_url", None) or "").strip() or None


def default_slides(event: Event, *, qr_url: str | None = None) -> list[SlideSpec]:
    """비었을 때의 기본 구성(contracts.SlidesInputs 주석): 대기·표지·식순·발표자들·QR·폐회.

    QR 장은 포스터 모집 QR 주소가 있을 때만 '참석 등록'으로 넣는다(장 주소는 사용자가 바꿀 수 있다)."""
    out: list[SlideSpec] = [SlideSpec(id="auto-wait", kind="대기"), SlideSpec(id="auto-cover", kind="표지")]
    if event.program:
        out.append(SlideSpec(id="auto-program", kind="식순"))
    out += [SlideSpec(id=f"auto-speaker-{i}", kind="발표자", program_index=i) for i in _speaker_rows(event)]
    if qr_url:
        out.append(SlideSpec(id="auto-qr", kind="QR", qr_url=qr_url, title=DEFAULT_TEXT["QR"]))
    out.append(SlideSpec(id="auto-close", kind="폐회"))
    return out


def expand(event: Event, inputs: SlidesInputs, *, qr_url: str | None = None) -> list[SlideSpec]:
    """입력 장 목록(비면 기본 구성) + '식순 강조 자동'(auto_highlight) — 첫 '식순' 장 바로 뒤에 식순 줄마다 한 장.
    이미 같은 순번의 '식순 강조' 장이 있으면 다시 넣지 않는다."""
    base = list(inputs.slides) if inputs.slides else default_slides(event, qr_url=qr_url)
    if not inputs.auto_highlight or not event.program:
        return base
    have = {s.program_index for s in base if s.kind == "식순 강조"}
    extra = [SlideSpec(id=f"auto-hl-{i}", kind="식순 강조", program_index=i)
             for i in range(len(event.program)) if i not in have]
    at = next((k + 1 for k, s in enumerate(base) if s.kind == "식순"), len(base))
    return base[:at] + extra + base[at:]


# ---- 사실 값 -----------------------------------------------------------------------------

def host_text(event: Event) -> str:
    parts = [event.organizer.department.strip(), *(c.strip() for c in event.organizer.co_hosts)]
    return " · ".join(p for p in parts if p)


def facts_of(event: Event, folder: Path | None = None) -> dict[str, str]:
    """표식 → 값(2-5 '코드가 하는 것'). 홍보물 공용 `values.fact_values`를 쓴다(통합 — 포스터·현수막과 같은 서식).
    신청·문의는 포스터 입력. 장소가 비면 '[확인 필요: 장소]', 빈 값은 뺀다."""
    poster = None
    if folder is not None:
        try:
            raw = ps.read_inputs(folder, "poster")
            poster = raw if isinstance(raw, PromoInputs) else None
        except (ps.PromoNotFound, ValueError):
            poster = None
    out = pv.fact_values(event, poster)
    out["장소"] = out.get("장소") or "[확인 필요: 장소]"
    return {k: v for k, v in out.items() if v}


def program_time(p: ProgramItem) -> str:
    return p.start + (f"~{p.end}" if p.end else "")


# ---- 덱 -----------------------------------------------------------------------------------

@dataclass
class Slide:
    n: int                       # 1부터(쪽 번호)
    spec: SlideSpec
    main_html: str               # `<main data-slide="n" …>…</main>` — 표식 없음(모두 채움)
    text: str                    # 보이는 글자(사실 대조용, 태그 뺌)
    values: dict[str, str] = field(default_factory=dict)   # 이 장에 끼운 사실 값(그대로 보여야 함)
    slots: tuple[str, ...] = ("logo",)
    optional_slots: tuple[str, ...] = ()
    from_poster: bool = False
    logos: list[sg.LogoAsset] = field(default_factory=list)   # 표지 틀이 고른 로고(공급할 자원)

    @property
    def label(self) -> str:
        return f"{self.n}장 {KIND_LABEL.get(self.spec.kind, self.spec.kind)}"


@dataclass
class Deck:
    event_id: str
    fmt: PromoFormat
    theme: dict[str, str]
    slides: list[Slide]
    files: dict[str, Path]                   # route·묶음으로 공급할 자원(assets/logo/*.svg)
    findings: list[Finding]                  # 정적 검사(장 구성·QR 주소·시그니처·시나리오 대조·보이는 글자)
    signature: PromoSignature
    cover_source: str                        # 'poster' | 'school'
    poster_sha256: str | None = None
    css: str = ""

    def doc(self, slides: list[Slide] | None = None, *, scales: dict[int, float] | None = None) -> R.PromoDoc:
        """엔진이 렌더할 내용. slides를 주면 그 장들만(장별 검사). scales: 장 번호 → --fs-scale(덱 PDF·묶음)."""
        mains = []
        for s in (slides if slides is not None else self.slides):
            m = s.main_html
            sc = (scales or {}).get(s.n)
            if sc is not None and abs(sc - 1.0) > 1e-9:
                m = _add_style(m, f"--fs-scale:{sc:g}")
            mains.append(m)
        return R.PromoDoc(content="".join(mains), module=MODULE, files=dict(self.files), title="진행 슬라이드",
                          extra_css=self.css)


def _add_style(main_html: str, decl: str) -> str:
    """첫 `<main …>`의 style 속성 앞에 선언을 더한다(없으면 만든다)."""
    head, sep, rest = main_html.partition(">")
    if ' style="' in head:
        head = head.replace(' style="', f' style="{html.escape(decl, quote=True)};', 1)
    else:
        head += f' style="{html.escape(decl, quote=True)}"'
    return head + sep + rest


def _e(s: str) -> str:
    return html.escape(s or "", quote=False)


def _lines(s: str) -> str:
    """사용자 글 → 줄바꿈 유지(<br>), 나머지는 이스케이프."""
    return "<br>".join(_e(x) for x in (s or "").strip().split("\n"))


_TAG = re.compile(r"<(style|svg|script)\b.*?</\1>|<[^>]+>", re.S | re.I)


def visible_text(main_html: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", main_html))).strip()


def slide_css() -> str:
    """장 틀 CSS(토큰만, 절대 단위 없음). 글자 단계 토큰은 장마다 --fs-scale이 따로 먹도록 `body>main`에 다시 선언한다."""
    fs = ";".join(R.fs_token(n, k) for n, k in R.FS_STEPS.items())
    return (
        "body>main{" + fs + "}"
        "body>main{break-after:page}body>main:last-of-type{break-after:auto}"
        "main.sl{position:relative;box-sizing:border-box;display:flex;flex-direction:column;gap:var(--sp-3);"
        "width:var(--page-w);height:var(--page-h);overflow:hidden;margin:0;"
        "padding:calc(var(--safe) * 1.5) calc(var(--safe) * 2);background:var(--t-bg);color:var(--t-fg);"
        "font-family:var(--font);font-weight:var(--w-regular);line-height:1.6;word-break:keep-all;"
        "overflow-wrap:break-word;-webkit-print-color-adjust:exact;print-color-adjust:exact}"
        ":where(main.sl) *{box-sizing:border-box;margin:0;padding:0}"
        "main.sl strong{font-weight:var(--w-bold)}"
        "main.sl .fact[data-fact='일시'],main.sl .fact[data-fact='시간']{white-space:nowrap}"
        ".sl-body{flex:1 1 auto;min-height:0;display:flex;flex-direction:column;justify-content:safe center;"
        "gap:var(--sp-3)}"
        ".sl-center{align-items:center;text-align:center}"
        ".sl-eyebrow{font-size:var(--fs-lead);font-weight:var(--w-semibold);line-height:1.4;color:var(--t-accent)}"
        ".sl-hero{font-size:var(--fs-hero);font-weight:var(--w-bold);line-height:1.15;letter-spacing:-0.03em}"
        ".sl-title{font-size:var(--fs-display);font-weight:var(--w-bold);line-height:1.2;letter-spacing:-0.03em}"
        ".sl-head{font-size:var(--fs-title);font-weight:var(--w-bold);line-height:1.3}"
        ".sl-sub{font-size:var(--fs-title);line-height:1.45}"
        ".sl-text{font-size:var(--fs-lead);line-height:1.6}"
        ".sl-facts{font-size:var(--fs-lead);line-height:1.6}"
        ".sl-label{font-weight:var(--w-bold);margin-right:0.6em}"
        ".sl-program{flex:1 1 auto;min-height:0;display:flex;flex-direction:column;justify-content:safe center;"
        "align-items:flex-start}"
        ".sl-program table{border-collapse:collapse;font-size:var(--fs-title);line-height:1.5}"
        ".sl-program.sl-long table{font-size:var(--fs-lead)}"
        ".sl-program td{padding:calc(var(--u) * 0.6) calc(var(--u) * 2) calc(var(--u) * 0.6) calc(var(--u) * 1);"
        "vertical-align:baseline;text-align:left}"
        ".sl-program td.t{white-space:nowrap;font-weight:var(--w-semibold)}"
        ".sl-program td.o{font-size:var(--fs-lead)}"
        ".sl-program tr[data-current] td{background:var(--t-accent);color:var(--t-bg);font-weight:var(--w-bold)}"
        ".sl-foot{display:flex;align-items:flex-end;justify-content:space-between;gap:var(--sp-4);flex:none}"
        ".sl-logo{height:calc(var(--u) * 8);line-height:0;flex:none}"
        ".sl-logo img{display:block;height:100%;width:auto}"
        ".sl-logo[data-white='box']{background:var(--c-canvas);padding:calc(var(--u) * 1.4);"
        "height:calc(var(--u) * 10.8);border-radius:var(--radius)}"
        ".sl-close .sl-logo{height:calc(var(--u) * 12)}"
        ".sl-qr{width:var(--qr-side);height:var(--qr-side);background:var(--c-canvas);line-height:0;flex:none}"
        ".sl-qr svg{display:block;width:100%;height:100%}"
        ".sl-row{display:flex;align-items:center;justify-content:space-between;gap:var(--sp-6);flex:1 1 auto;"
        "min-height:0}"
        ".sl-row>.sl-body{flex:1 1 auto}"
    )


# -- 장 틀 9종 --

def _main(n: int, kind: str, theme: dict[str, str], body: str, extra_cls: str = "", style: dict[str, str] | None = None
          ) -> str:
    st = {"--t-bg": theme["bg"], "--t-fg": theme["fg"], "--t-accent": theme["accent"], **(style or {})}
    style_attr = html.escape(";".join(f"{k}:{v}" for k, v in st.items() if v), quote=True)
    cls = f"sl sl-{_KIND_CLS[kind]}" + (f" {extra_cls}" if extra_cls else "")
    return (f'<main data-slide="{n}" data-kind="{html.escape(kind, quote=True)}" class="{cls}" '
            f'style="{style_attr}">{body}</main>')


_KIND_CLS = {"대기": "wait", "표지": "cover", "식순": "program", "식순 강조": "program", "발표자": "speaker",
             "QR": "qrpage", "휴식": "break", "자유": "free", "폐회": "close"}


def _foot(logo: sg.LogoAsset, right: str = "") -> str:
    return (f'<footer class="sl-foot"><div class="sl-logo" data-slot="logo" data-white="{logo.white}">'
            f"{logo.img_html()}</div>{right}</footer>")


def _facts_html(facts: dict[str, str], names: tuple[str, ...]) -> tuple[str, dict[str, str]]:
    used: dict[str, str] = {}
    lines = []
    for name in names:
        v = facts.get(name)
        if not v:
            continue
        used[name] = v
        lines.append(f'<p><span class="sl-label">{_e(name)}</span>{tp.fact_span(name, v)}</p>')
    return f'<div class="sl-facts" data-role="facts">{"".join(lines)}</div>', used


def _program_table(event: Event, *, current: int | None, show_owner: bool) -> str:
    rows = []
    for i, p in enumerate(event.program):
        cur = ' data-current="1"' if i == current else ""
        owner = f'<td class="o">{_e(p.owner)}</td>' if show_owner and p.owner.strip() else ("<td></td>" if show_owner else "")
        rows.append(f'<tr{cur}><td class="t">{_e(program_time(p))}</td><td>{_e(p.title)}</td>{owner}</tr>')
    long = " sl-long" if len(event.program) > 7 else ""
    return f'<div class="sl-program{long}" data-role="program"><table>{"".join(rows)}</table></div>'


@dataclass
class _Ctx:
    event: Event
    facts: dict[str, str]
    theme: dict[str, str]
    logo: sg.LogoAsset
    fmt: PromoFormat
    settings: Settings
    signature: PromoSignature | None = None


def _qr_block(ctx: _Ctx, url: str, *, big: bool) -> str | None:
    try:
        q = pq.make_qr(url)
    except pq.QrError:
        return None
    side = pq.box_side_css(ctx.fmt, q, ctx.settings.promo)
    if big:   # QR 장은 짧은 변 50% 이상(3-4 '검사' 하한 30%보다 크게)
        side = f"max({side}, calc(var(--u) * 50))"
    return f'<div class="sl-qr" data-slot="qr" style="--qr-side:{html.escape(side, quote=True)}">{q.svg}</div>'


def build_slide(ctx: _Ctx, n: int, spec: SlideSpec) -> tuple[Slide | None, list[Finding]]:
    """표지 밖 8종. 지을 수 없으면(식순 순번 없음·QR 주소 없음) (None, [주의·오류])."""
    ev, facts, theme = ctx.event, ctx.facts, ctx.theme
    where = f"{n}장 {KIND_LABEL.get(spec.kind, spec.kind)}"
    k = spec.kind
    values: dict[str, str] = {}
    slots: tuple[str, ...] = ("logo",)
    optional: tuple[str, ...] = ()
    if k in ("식순 강조", "발표자") and (spec.program_index is None or spec.program_index >= len(ev.program)):
        why = "식순 순번이 비었습니다" if spec.program_index is None else "식순에 없는 순번입니다(식순이 바뀌었는지 확인)"
        return None, [Finding(level="오류", kind="슬롯", message=f"{where}: {why}. 이 장은 빼고 만듭니다.")]
    if k == "대기":
        title = f'<h1 class="sl-title" data-role="title">{tp.fact_span("행사명", ev.title)}</h1>'
        values["행사명"] = ev.title
        fx, used = _facts_html(facts, ("일시", "장소"))
        values.update(used)
        msg = spec.body.strip() or DEFAULT_TEXT["대기"]
        body = (f'<div class="sl-body"><p class="sl-eyebrow" data-role="eyebrow">{_lines(spec.title) if spec.title.strip() else _e(host_text(ev))}</p>'
                f'{title}{fx}<p class="sl-text" data-role="subtitle">{_lines(msg)}</p></div>')
        qr_html = _qr_block(ctx, spec.qr_url, big=False) if spec.qr_url else None
        out_f: list[Finding] = []
        if spec.qr_url and qr_html is None:
            out_f.append(Finding(level="오류", kind="QR", message=f"{where}: QR 주소가 http(s) 주소가 아니라 QR을 뺐습니다."))
        if qr_html:
            body = f'<div class="sl-row">{body}{qr_html}</div>'
            slots = ("logo", "qr")
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo)), "", values, slots), out_f
    if k in ("식순", "식순 강조"):
        cur = spec.program_index if k == "식순 강조" else None
        if not ev.program:
            return None, [Finding(level="주의", kind="슬롯", message=f"{where}: 행사 정보에 식순이 없어 이 장을 뺐습니다.")]
        head = f'<h2 class="sl-head" data-role="title">{_lines(spec.title) if spec.title.strip() else DEFAULT_TEXT["식순"]}</h2>'
        body = head + _program_table(ev, current=cur, show_owner=spec.show_owner)
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo))  , "", values, slots), []
    if k == "발표자":
        p = ev.program[spec.program_index]   # type: ignore[index]
        eyebrow = f'<p class="sl-eyebrow" data-role="eyebrow">{_e(program_time(p))} · {_e(p.title)}</p>'
        name = p.owner.strip() if spec.show_owner else ""
        parts = [eyebrow]
        if name:
            parts.append(f'<h1 class="sl-hero" data-role="title">{_e(name)}</h1>')
            if p.affiliation.strip():
                parts.append(f'<p class="sl-sub" data-role="host">{_e(p.affiliation)}</p>')
            if p.topic.strip():
                parts.append(f'<p class="sl-head" data-role="subtitle">{_e(p.topic)}</p>')
        else:
            parts.append(f'<h1 class="sl-title" data-role="title">{_e(p.topic.strip() or p.title)}</h1>')
            if p.affiliation.strip():
                parts.append(f'<p class="sl-sub" data-role="host">{_e(p.affiliation)}</p>')
        body = f'<div class="sl-body">{"".join(parts)}</div>'
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo)), "", values, slots), []
    if k == "QR":
        if not (spec.qr_url or "").strip():
            return None, [Finding(level="주의", kind="QR", message=f"{where}: QR 주소가 없어 이 장을 뺐습니다.")]
        qr_html = _qr_block(ctx, spec.qr_url or "", big=True)
        if qr_html is None:
            return None, [Finding(level="오류", kind="QR",
                                  message=f"{where}: QR 주소가 http(s) 주소가 아니라 이 장을 뺐습니다.")]
        title = _lines(spec.title) if spec.title.strip() else DEFAULT_TEXT["QR"]
        label = _lines(spec.qr_label) if spec.qr_label.strip() else DEFAULT_TEXT["QR_LABEL"]
        text = f'<div class="sl-body"><h1 class="sl-title" data-role="title">{title}</h1>'
        if spec.body.strip():
            text += f'<p class="sl-text" data-role="subtitle">{_lines(spec.body)}</p>'
        text += f'<p class="sl-sub" data-role="cta">{label}</p></div>'
        body = f'<div class="sl-row">{text}{qr_html}</div>'
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo)), "", values, ("logo", "qr")), []
    if k == "휴식":
        if spec.program_index is not None and spec.program_index < len(ev.program):
            p = ev.program[spec.program_index]
            title = _lines(spec.title) if spec.title.strip() else _e(p.title)
            eyebrow = _e(program_time(p))
        else:
            title = _lines(spec.title) if spec.title.strip() else DEFAULT_TEXT["휴식"]
            eyebrow = ""
        parts = []
        if eyebrow:
            parts.append(f'<p class="sl-eyebrow" data-role="eyebrow">{eyebrow}</p>')
        parts.append(f'<h1 class="sl-hero" data-role="title">{title}</h1>')
        if spec.body.strip():
            parts.append(f'<p class="sl-sub" data-role="subtitle">{_lines(spec.body)}</p>')
        body = f'<div class="sl-body sl-center">{"".join(parts)}</div>'
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo)), "", values, slots), []
    if k == "자유":
        if not (spec.title.strip() or spec.body.strip()):
            return None, [Finding(level="주의", kind="슬롯", message=f"{where}: 제목·본문이 모두 비어 이 장을 뺐습니다.")]
        parts = []
        if spec.title.strip():
            parts.append(f'<h1 class="sl-title" data-role="title">{_lines(spec.title)}</h1>')
        if spec.body.strip():
            parts.append(f'<p class="sl-text" data-role="subtitle">{_lines(spec.body)}</p>')
        body = f'<div class="sl-body">{"".join(parts)}</div>'
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo)), "", values, slots), []
    if k == "폐회":
        title = _lines(spec.title) if spec.title.strip() else DEFAULT_TEXT["폐회"]
        parts = [f'<h1 class="sl-hero" data-role="title">{title}</h1>',
                 f'<p class="sl-sub" data-role="subtitle">{tp.fact_span("행사명", ev.title)}</p>']
        values["행사명"] = ev.title
        if spec.body.strip():
            parts.append(f'<p class="sl-text" data-role="cta">{_lines(spec.body)}</p>')
        body = f'<div class="sl-body sl-center">{"".join(parts)}</div>'
        return Slide(n, spec, _main(n, k, theme, body + _foot(ctx.logo), "sl-close"), "", values, slots), []
    raise SlidesError(f"모르는 장 종류입니다: {k}")   # pragma: no cover — SlideKind가 막는다


# -- 표지(포스터 대표 시안의 16:9 변환) --

@dataclass
class PosterSource:
    html: str | None          # 대표 시안 현재본(또는 16:9 고정 생성본). None = 포스터 없음
    sha256: str | None
    overrides: dict[str, str] = field(default_factory=dict)
    qr_url: str | None = None


def poster_source(folder: Path) -> PosterSource:
    """포스터 현재본(16:9 판형 고정 생성본이 있으면 그것, 2-1 format_variants)과 16:9 문구 덮어쓰기."""
    cur = ps.current_path(folder, "poster")
    meta = ps.read_meta(folder, "poster")
    qr_url = poster_qr_url(folder)
    text: str | None = None
    src = cur
    if meta is not None and meta.format_variants.get(FORMAT_ID):
        vid = meta.format_variants[FORMAT_ID]
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", vid or ""):
            cand = ps.artifact_dir(folder, "poster") / ps.VARIANTS_DIR / f"{vid}.html"
            if cand.is_file():
                src = cand
    try:
        data = src.read_bytes()
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return PosterSource(None, None, qr_url=qr_url)
    ov = dict(meta.overrides.get(FORMAT_ID, {})) if meta is not None else {}
    return PosterSource(text, ps.current_sha(folder, "poster"), ov, qr_url)


def resolve_signature(folder: Path, event: Event, inputs: SlidesInputs) -> PromoSignature:
    """슬라이드 입력 → 포스터 입력 → 주관 부서 자동 고르기(2-3) 순."""
    dept = event.organizer.department
    if inputs.signature is not None:
        return sg.effective(inputs.signature, dept)
    try:
        p = ps.read_inputs(folder, "poster")
        if getattr(p, "signature", None) is not None:
            return sg.effective(p.signature, dept)   # type: ignore[arg-type]
    except ps.PromoNotFound:
        pass
    return sg.choose(event.organizer.department).signature


def build_deck(event: Event, folder: Path, settings: Settings | None = None,
               inputs: SlidesInputs | None = None) -> Deck:
    """입력·행사·포스터 → 덱(장 HTML·CSS·자원·정적 검사). 브라우저를 쓰지 않는다."""
    settings = settings or Settings()
    folder = Path(folder)
    inputs = inputs if inputs is not None else ps.read_inputs(folder, MODULE)   # type: ignore[assignment]
    assert isinstance(inputs, SlidesInputs)
    fmt = pf.app_format(FORMAT_ID, settings.promo)
    poster = poster_source(folder) if inputs.theme_from_poster else PosterSource(None, None, qr_url=poster_qr_url(folder))
    findings: list[Finding] = []

    vb = tp.extract(poster.html) if poster.html else None
    theme, replaced = tp.normalize_theme(vb.theme if vb is not None else None)
    if vb is None:
        theme = dict(tp.DEFAULT_THEME)
    elif replaced:
        findings.append(Finding(level="정보", kind="토큰",
                                message="포스터 시안의 테마 변수가 허용 짝 밖이라 슬라이드는 흰 바탕(학교 기본)으로 그립니다."))
    sig = resolve_signature(folder, event, inputs)
    logo = sg.logo_for(sig, "horizontal", dark=tp.is_dark(theme))
    facts = facts_of(event, folder)
    ctx = _Ctx(event, facts, theme, logo, fmt, settings, sig)
    files: dict[str, Path] = {}

    def keep_logo(a: sg.LogoAsset) -> None:
        p = sg.asset_path(a.asset_id)
        if p is not None:
            files[a.src] = p

    keep_logo(logo)
    from app.checks import promo as cp
    findings += cp.signature_findings(sig)

    specs = expand(event, inputs, qr_url=poster.qr_url)
    slides: list[Slide] = []
    cover_source = "school"
    for spec in specs:
        n = len(slides) + 1
        if spec.kind == "표지":
            s, fs = _cover(ctx, n, spec, poster, vb)
            if s is not None and s.from_poster:
                cover_source = "poster"
            if s is not None:
                for a in s.logos:
                    keep_logo(a)
        else:
            s, fs = build_slide(ctx, n, spec)
        findings += fs
        if s is not None:
            s.text = visible_text(s.main_html)
            slides.append(s)
    if not slides:
        findings.append(Finding(level="오류", kind="슬롯", message="만들 장이 없습니다. 장을 하나 이상 넣으세요."))
    # 장 주소(QR) 검사·보이는 글자 사실 대조(6-1)
    for s in slides:
        if s.spec.qr_url and s.spec.kind in ("대기", "QR"):
            for f in pq.url_findings(s.spec.qr_url):
                if f.level != "오류":   # 오류(주소 형태)는 장을 지을 때 이미 냈다
                    findings.append(f.model_copy(update={"message": f"{s.label}: {f.message}"}))
        for f in cp.visible_text_findings(s.text, event, values=s.values, prefix=s.label,
                                          inserted=list(facts.values()) + list(s.values.values())):
            # 장마다 싣는 사실이 다르다(식순·발표자 장에는 일시·장소가 없음) — 필수 사실은 그 장에 끼운 값만 본다
            if f.kind == "필수 사실 누락" and "값이 보이는 글자에 없습니다" not in f.message:
                continue
            findings.append(f)
    findings += scenario_findings(event, folder)
    return Deck(event_id=event.id, fmt=fmt, theme=theme, slides=slides, files=files, findings=findings,
                signature=sig, cover_source=cover_source, poster_sha256=poster.sha256,
                css=tp.frame_css("landscape") + slide_css())



def _cover(ctx: _Ctx, n: int, spec: SlideSpec, poster: PosterSource, vb) -> tuple[Slide | None, list[Finding]]:
    """표지 = 포스터 대표 시안의 16:9 변환(2-7 landscape 틀). 포스터가 없거나 옮기기에 실패하면 학교 기본 블록."""
    findings: list[Finding] = []
    qr = None
    if poster.qr_url:
        try:
            qr = pq.make_qr(poster.qr_url)
        except pq.QrError:
            qr = None
    from_poster = vb is not None
    # 학교 기본 표지는 주최 줄을 두지 않는다 — 하단 부서 시그니처가 주관 부서를 이미 보인다
    blocks = vb if vb is not None else tp.code_blocks(title="{{행사명}}", host="", facts=("일시", "장소"), theme=None)
    include = {"program": False}
    try:
        doc = tp.assemble(None, ctx.fmt, blocks=blocks, signature=ctx.signature, qr=qr, include=include,
                          overrides=poster.overrides if from_poster else None, facts=ctx.facts, program_html="",
                          settings=ctx.settings.promo)
    except tp.TemplateError as e:
        findings.append(Finding(level="주의", kind="슬롯", message=f"{n}장 표지: 포스터 시안을 16:9로 옮기지 못해 학교 기본 표지로 대신합니다({e})."))
        from_poster = False
        doc = tp.assemble(None, ctx.fmt, blocks=tp.code_blocks(title="{{행사명}}", facts=("일시", "장소")),
                          signature=ctx.signature, qr=None, facts=ctx.facts, settings=ctx.settings.promo)
    if doc.markers:
        findings.append(Finding(level="주의", kind="표식", message=f"{n}장 표지: 값이 없는 표식이 남았습니다({', '.join(doc.markers)}).",
                                excerpt=", ".join(doc.markers)[:80]))
    if doc.rejected_overrides:
        findings.append(Finding(level="정보", kind="표식", message=f"{n}장 표지: 표식이 달라진 16:9 문구 덮어쓰기는 쓰지 않았습니다."))
    main = doc.main_html.replace("<main ", f'<main data-slide="{n}" data-kind="표지" ', 1)
    # 표지는 틀 CSS가 정하는 data-role="poster"(측정이 블록으로 보지 않음)를 그대로 둔다
    values = {k: v for k, v in ctx.facts.items() if k in ("행사명", "일시", "장소")}
    slots = ("logo", "qr") if doc.qr is not None else ("logo",)
    logos = [doc.logo] if doc.logo is not None else []
    return Slide(n, spec, main, "", values, slots, ("qr",), from_poster=from_poster, logos=logos), findings



# ---- 시나리오 대조(정보) --------------------------------------------------------------------------

def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


_JOSA = "을를이가은는과와도의에로서만께"
_SC_TIME = re.compile(r"(?<![\d:])([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?![\d])")


def _hm_norm(m: re.Match) -> str:
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _title_at(line: str, title: str) -> bool:
    """줄에 순서 이름이 낱말로 있는가(공백 무시). '축사자'의 '축사'처럼 다른 낱말 안에 든 것은 아니다 — 뒤 글자가
    한글이면 조사(을·를·이·가…)일 때만 받는다."""
    flat, t = _squash(line), _squash(title)
    if not t:
        return False
    k = flat.find(t)
    while k >= 0:
        nxt = flat[k + len(t): k + len(t) + 1]
        if not nxt or not ("가" <= nxt <= "힣") or nxt in _JOSA:
            return True
        k = flat.find(t, k + 1)
    return False


def _scenario_segments(text: str) -> list[str]:
    """시나리오에서 순서 이름으로 보이는 조각 — 시각으로 시작하는 줄의 나머지, '→'로 이은 짧은 조각."""
    out: list[str] = []
    for line in text.splitlines():
        line = line.strip(" \t-*·#|")
        if "→" in line:
            out += [p.strip() for p in line.split("→") if 0 < len(p.strip()) <= 20]
            continue
        m = _SC_TIME.match(line)
        if m:
            rest = re.sub(r"^[~\-–\s\d:]*", "", line[m.end():]).strip(" \t|·:-")
            if 0 < len(rest) <= 20:
                out.append(rest)
    return out


def scenario_findings(event: Event, folder: Path) -> list[Finding]:
    """시나리오(2단계 글 문서)가 있으면 식순과 대조한다(3-4 '내용 원천', 모두 정보).

    순서 이름이 보이는지에 더해(검토 2026-11-17) 순서가 뒤바뀌었는지, 같은 줄에 적힌 시각이 다른지, 시나리오에만 있는
    순서(시상·기념 촬영 등)가 있는지도 본다. 낱말 안에 든 짧은 이름(축사 ⊂ 축사자)은 보인 것으로 치지 않는다."""
    from app.docs import store as ds
    try:
        disk = ds.read_part(folder, "scenario")
    except (ValueError, ds.DocNotFound):
        return []
    if not disk.sha256 or not disk.text.strip():
        return []
    lines = disk.text.splitlines()
    items = [p for p in event.program if p.title.strip()]
    miss: list[str] = []
    pos: list[tuple[int, object]] = []
    wrong_time: list[str] = []
    for p in items:
        at = next((i for i, ln in enumerate(lines) if _title_at(ln, p.title)), None)
        if at is None:
            miss.append(p.title)
            continue
        pos.append((at, p))
        times = [_hm_norm(m) for m in _SC_TIME.finditer(lines[at])]
        start = _SC_TIME.match(p.start or "")
        if times and start and _hm_norm(start) not in times:
            wrong_time.append(p.title)
    out: list[Finding] = []
    if miss:
        out.append(Finding(level="정보", kind="확인 필요",
                           message=f"식순 순서 이름 {len(miss)}개가 시나리오에 보이지 않습니다. 식순이나 시나리오가 바뀌었는지 확인하세요.",
                           excerpt=", ".join(miss)[:80]))
    order = [at for at, _ in pos]
    if any(b < a for a, b in zip(order, order[1:])):
        out.append(Finding(level="정보", kind="확인 필요",
                           message="식순 순서가 시나리오와 다릅니다. 식순이나 시나리오가 바뀌었는지 확인하세요."))
    if wrong_time:
        out.append(Finding(level="정보", kind="확인 필요",
                           message=f"식순 시각이 시나리오에 적힌 시각과 다른 순서가 {len(wrong_time)}개 있습니다.",
                           excerpt=", ".join(wrong_time)[:80]))
    extra = [seg for seg in dict.fromkeys(_scenario_segments(disk.text))
             if not any(_title_at(seg, p.title) or _squash(seg) in _squash(p.title) for p in items)]
    if extra and items:
        out.append(Finding(level="정보", kind="확인 필요",
                           message=f"시나리오에만 있는 순서가 {len(extra)}개 있습니다. 식순에 넣어야 하는지 확인하세요.",
                           excerpt=", ".join(extra)[:80]))
    return out


# ---- 발표 보기(앱 고정 스크립트) ---------------------------------------------------------------

PRESENT_JS = """(function(){
  if (window.matchMedia && matchMedia('print').matches) return;
  var s = Array.prototype.slice.call(document.querySelectorAll('body>main[data-slide]'));
  if (!s.length) return;
  var i = 0, b = document.body;
  b.classList.add('present');
  function fit(){ b.style.setProperty('--k', String(Math.min(innerWidth / 1920, innerHeight / 1080))); }
  function show(n){
    i = Math.max(0, Math.min(s.length - 1, n));
    for (var j = 0; j < s.length; j++) s[j].classList.toggle('on', j === i);
    if (history.replaceState) history.replaceState(null, '', '#' + (i + 1));
    window.__slide = i;
  }
  function fromHash(){ var n = parseInt(location.hash.slice(1), 10); show(isNaN(n) ? 0 : n - 1); }
  fit(); addEventListener('resize', fit); fromHash(); addEventListener('hashchange', fromHash);
  addEventListener('keydown', function(e){
    var k = e.key;
    if (k === 'ArrowRight' || k === 'PageDown' || k === ' ' || k === 'Enter') { show(i + 1); e.preventDefault(); }
    else if (k === 'ArrowLeft' || k === 'PageUp' || k === 'Backspace') { show(i - 1); e.preventDefault(); }
    else if (k === 'Home') { show(0); e.preventDefault(); }
    else if (k === 'End') { show(s.length - 1); e.preventDefault(); }
    else if (k === 'f' || k === 'F') {
      if (document.fullscreenElement) { document.exitFullscreen(); }
      else if (document.documentElement.requestFullscreen) { document.documentElement.requestFullscreen().catch(function(){}); }
    }
  });
  addEventListener('click', function(){ show(i + 1); });
})();"""

PRESENT_CSS = (
    "@media screen{html,body{background:#000}"
    "body.present{overflow:hidden;width:100vw;height:100vh;margin:0}"
    "body.present>main{position:absolute;left:50%;top:50%;margin:0;transform:translate(-50%,-50%) scale(var(--k,1))}"
    "body.present>main:not(.on){display:none}"
    ".ueh-hint{position:fixed;right:12px;bottom:8px;z-index:9;font:14px sans-serif;color:#888}}"
    "@media print{.ueh-hint{display:none}}"
)
HINT = '<div class="ueh-hint" aria-hidden="true">← → 넘김 · F 전체 화면 · Home/End 처음·끝</div>'


def script_hash(script: str = PRESENT_JS) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")


_CSP_NONE = "<meta http-equiv=\"Content-Security-Policy\" content=\"script-src 'none'\">"


class _LocalFont(R.RenderFont):
    """맑은 고딕(시스템 글꼴)은 묶음에 넣지 않는다 — 발표장 PC의 글꼴을 이름으로 부른다."""

    def css(self) -> str:   # noqa: D102
        return "".join(f"@font-face{{font-family:'{R.FAMILY}';src:local('Malgun Gothic');font-weight:{w};"
                       f"font-style:normal}}" for w in sorted({w for _, w in self.faces} or {400}))

    def served(self) -> dict[str, Path]:   # noqa: D102
        return {}


def bundle_font(font: R.RenderFont) -> R.RenderFont:
    if font.kind == "malgun":
        return _LocalFont(faces=list(font.faces), sha256=font.sha256, label=font.label, kind=font.kind)
    return font


def deck_document(deck: Deck, font: R.RenderFont, *, scales: dict[int, float] | None = None,
                  settings: Settings | None = None, present: bool = True) -> str:
    """덱 HTML 한 장(엔진 껍데기 그대로 + 장별 --fs-scale). present면 발표 보기 스크립트·CSS·안내 문구를 넣고,
    CSP는 그 스크립트 해시 하나만 허용한다(`script-src 'sha256-…'`)."""
    doc = R.build_html(deck.doc(scales=scales), deck.fmt, bundle_font(font) if present else font, settings=settings)
    if not present:
        return doc
    csp = (f"<meta http-equiv=\"Content-Security-Policy\" content=\"script-src '{script_hash()}'; "
           f"{R.BUNDLE_RES_CSP}\">")
    if _CSP_NONE not in doc:   # pragma: no cover — 엔진 껍데기가 바뀌면 알린다
        raise SlidesError("렌더 껍데기의 CSP 줄을 찾지 못했습니다.")
    doc = doc.replace(_CSP_NONE, csp, 1)
    doc = doc.replace("</head>", f'<style id="ueh-present">{PRESENT_CSS}</style></head>', 1)
    return doc.replace("</body>", f"{HINT}<script>{PRESENT_JS}</script></body>", 1)


def bundle_zip(deck: Deck, font: R.RenderFont, *, scales: dict[int, float] | None = None,
               settings: Settings | None = None, license_path: Path | None = None) -> bytes:
    """발표 보기 묶음 zip: index.html + assets/logo/*.svg + fonts/*(+ Pretendard면 fonts/LICENSE).

    글꼴은 덱을 검사·PDF로 낸 것과 같은 앱 밖 글꼴이다(3-4 '글꼴'). 사용자 PC의 원래 파일 이름은 넣지 않는다."""
    from app.printing import fonts as pfonts
    bf = bundle_font(font)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("index.html", deck_document(deck, font, scales=scales, settings=settings, present=True))
        for rel, p in sorted(deck.files.items()):
            z.write(p, rel)
        for rel, p in sorted(bf.served().items()):
            z.write(p, rel)
        if font.kind == "pretendard":
            lic = license_path or pfonts.bundled_license()
            z.write(lic, "fonts/LICENSE")
    return buf.getvalue()


# ---- 렌더(스레드 쪽) ---------------------------------------------------------------------------

@dataclass
class SlideRender:
    n: int
    result: PromoFormatResult
    png: Path | None


@dataclass
class DeckRender:
    slides: list[SlideRender]
    pdf: Path
    scales: dict[int, float]
    font: R.RenderFont


def render_deck(deck: Deck, font: R.RenderFont, tmp: Path, *, flag: threading.Event | None = None,
                browser: Any = None, settings: Settings | None = None, source_sha256: str = "") -> DeckRender:
    """장마다 나머지 장을 빼고 1920×1080에서 검사·맞춤 고리·미리보기 PNG, 그다음 덱 PDF 한 개(장마다 1쪽).
    임시 폴더에만 쓴다. 취소 깃발은 장 사이·맞춤 걸음 사이에서 본다(엔진 규칙)."""
    flag = flag or threading.Event()
    if flag.is_set():
        raise R.RenderCancelled()
    if not deck.slides:
        raise SlidesError("만들 장이 없습니다. 장을 하나 이상 넣으세요.")
    tmp = Path(tmp)
    out: list[SlideRender] = []
    scales: dict[int, float] = {}
    with R.Renderer(browser, cancel=flag, settings=settings) as r:
        for s in deck.slides:
            r.check_cancel()
            d = tmp / f"slide{s.n:02d}"
            d.mkdir(parents=True, exist_ok=True)
            fr = r.render_format(deck.doc([s]), deck.fmt, font, d, source_sha256=source_sha256, outputs=("png",),
                                 slots=s.slots, optional_slots=s.optional_slots)
            res = fr.result.model_copy(update={"format_id": f"slide_{s.n:02d}"})
            scales[s.n] = res.fs_scale
            out.append(SlideRender(s.n, res, fr.files.get("png")))
        r.check_cancel()
        op = r.open(deck.doc(scales=scales), deck.fmt, font)
        try:
            pdf = r.pdf(op, tmp / "deck.pdf")
        finally:
            op.close()
    return DeckRender(out, pdf, scales, font)


def render_findings(deck: Deck, rendered: DeckRender) -> list[Finding]:
    from app.checks import promo as cp
    labels = {s.n: s.label for s in deck.slides}
    out: list[Finding] = []
    for sr in rendered.slides:
        out += cp.issue_findings(sr.result.issues, deck.fmt, prefix=labels.get(sr.n, f"{sr.n}장"))
    return out


# ---- 저장(이벤트 루프 쪽, 취소 확인 뒤) ------------------------------------------------------------

class SlidePage(BaseModel):
    """화면의 장 목록 한 줄(문구 없음 — 종류·순번·미리보기 PNG 이름)."""
    n: int
    id: str
    kind: SlideKind
    label: str
    program_index: int | None = None
    png: str | None = None                    # exports/pages/NN.png(마지막 출력 때 같은 장이면)
    fit_steps: int | None = None
    fs_scale: float | None = None


class SlidesView(PromoView):
    """GET /api/events/{id}/promo/slides/deck — PromoView + 펼친 장 목록."""
    pages: list[SlidePage] = Field(default_factory=list)
    cover_source: str = "school"              # 'poster'(포스터 대표 시안 변환) | 'school'(학교 기본)
    font_label: str = ""
    script_sha256: str = ""                   # 발표 보기 묶음이 허용하는 유일한 스크립트(CSP 해시)


PAGES_INDEX = "pages.json"


def _next_name(d: Path, stem: str, ext: str) -> str:
    """'진행슬라이드.pdf'가 있으면 '진행슬라이드_02.pdf' …(덮어쓰지 않는다, 5장)."""
    if not (d / f"{stem}{ext}").exists():
        return f"{stem}{ext}"
    n = 2
    while (d / f"{stem}_{n:02d}{ext}").exists():
        n += 1
    return f"{stem}_{n:02d}{ext}"


def commit(event: Event, folder: Path, deck: Deck, rendered: DeckRender, snapshot, *,
           settings: Settings | None = None, license_path: Path | None = None,
           now: datetime | None = None) -> PromoMeta:
    """임시 폴더의 결과를 outputs/slides/로 옮기고 meta.json을 쓴다(산출물 잠금 안). 덱 원본 deck.html도 남긴다
    (행사 뒤 삭제가 이름을 찾는 근거 — 모듈 머리말)."""
    from app.checks import promo as cp
    from app.events.store import atomic_write_text, now_kst
    folder = Path(folder)
    now = now or now_kst()
    font = rendered.font
    with ps.artifact_lock(event.id, MODULE):
        base = ps.artifact_dir(folder, MODULE)
        exp = ps.exports_dir(folder, MODULE)
        exp.mkdir(parents=True, exist_ok=True)
        html_text = deck_document(deck, font, scales=rendered.scales, settings=settings, present=True)
        atomic_write_text(base / DECK_FILE, html_text)
        src_sha = hashlib.sha256(html_text.encode("utf-8")).hexdigest()
        pdf_name = _next_name(exp, PDF_STEM, ".pdf")
        (exp / pdf_name).write_bytes(rendered.pdf.read_bytes())
        zip_name = _next_name(exp, ZIP_STEM, ".zip")
        (exp / zip_name).write_bytes(bundle_zip(deck, font, scales=rendered.scales, settings=settings,
                                                license_path=license_path))
        # 미리보기 PNG: 지난 것을 지우고 새로(파생물)
        pages = exp / PAGES_DIR
        pages.mkdir(exist_ok=True)
        for old in pages.glob("*.png"):
            old.unlink()
        fdir = base / ps.FORMATS_DIR
        fdir.mkdir(exist_ok=True)
        for old in fdir.glob("slide_*.json"):
            old.unlink()
        index = []
        results: list[str] = []
        by_n = {sr.n: sr for sr in rendered.slides}
        for s in deck.slides:
            sr = by_n.get(s.n)
            png = None
            if sr is not None and sr.png is not None and sr.png.is_file():
                png = f"{s.n:02d}.png"
                (pages / png).write_bytes(sr.png.read_bytes())
            if sr is not None:
                name = f"slide_{s.n:02d}.{font.sha256[:8]}.json"
                atomic_write_text(fdir / name, sr.result.model_dump_json(indent=2) + "\n")
                results.append(name)
            index.append({"n": s.n, "id": s.spec.id, "kind": s.spec.kind, "png": png,
                          "fit_steps": sr.result.fit_steps if sr else None,
                          "fs_scale": sr.result.fs_scale if sr else None})
        import json
        atomic_write_text(base / PAGES_INDEX, json.dumps(index, ensure_ascii=False, indent=2) + "\n")
        found = render_findings(deck, rendered)
        meta = ps.read_meta(folder, MODULE) or PromoMeta(module_id=MODULE, created_at=now, files=[], field_hashes={})
        meta.created_at = now
        meta.field_hashes = dict(snapshot.field_hashes)
        meta.artifact_hashes = dict(snapshot.artifact_hashes)
        meta.files = [pdf_name, zip_name]
        meta.findings = found
        meta.checked_sha256 = src_sha
        meta.finding_counts = cp.counts(deck.findings + found)
        meta.format_results = results
        warn = [] if font.kind != "malgun" else ["맑은 고딕은 묶음에 넣지 않았습니다(발표장 PC 글꼴로 보임)."]
        meta.promo_exports += [
            PromoExport(format="pdf", format_id=FORMAT_ID, file=pdf_name, from_sha256=src_sha,
                        font_sha256=font.sha256, at=now),
            PromoExport(format="zip", format_id=FORMAT_ID, file=zip_name, from_sha256=src_sha,
                        font_sha256=font.sha256, at=now, warnings=warn),
        ]
        ps.write_meta(folder, meta)
    return meta


# ---- 화면 ------------------------------------------------------------------------------------

def _pages_index(folder: Path) -> list[dict]:
    import json
    try:
        data = json.loads((ps.artifact_dir(folder, MODULE) / PAGES_INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def existing_exports(folder: Path, meta: PromoMeta | None) -> list[PromoExport]:
    """기록 중 실제로 남은 파일만(행사 뒤 삭제가 exports/를 지웠을 수 있다)."""
    if meta is None:
        return []
    exp = ps.exports_dir(folder, MODULE)
    return [e for e in meta.promo_exports if (exp / e.file).is_file()]


def build_view(event: Event, folder: Path, settings: Settings | None = None, *, running_job=None) -> SlidesView:
    from app.printing import fonts as pfonts
    folder = Path(folder)
    settings = settings or Settings()
    inputs = ps.read_inputs(folder, MODULE)
    deck = build_deck(event, folder, settings, inputs)   # type: ignore[arg-type]
    meta = ps.read_meta(folder, MODULE)
    idx = {(d.get("n"), d.get("id"), d.get("kind")): d for d in _pages_index(folder)}
    pages_dir = ps.exports_dir(folder, MODULE) / PAGES_DIR
    pages = []
    for s in deck.slides:
        d = idx.get((s.n, s.spec.id, s.spec.kind), {})
        png = d.get("png") if d.get("png") and (pages_dir / str(d.get("png"))).is_file() else None
        pages.append(SlidePage(n=s.n, id=s.spec.id, kind=s.spec.kind, label=s.label,
                               program_index=s.spec.program_index, png=png, fit_steps=d.get("fit_steps"),
                               fs_scale=d.get("fs_scale")))
    from app import changes as ch   # 바뀜 항목 — 행사 화면 카드와 같은 판정(changes/promo.py)
    changes = ch.changes(event, folder, MODULE)
    try:
        font_label = pfonts.resolve_vendor(settings).label
    except Exception:   # 글꼴이 없어도 화면은 뜬다(출력 때 오류)
        font_label = ""
    view = SlidesView(module=MODULE, inputs=inputs.model_dump(mode="json"), files=existing_exports(folder, meta),
                      findings=deck.findings + (list(meta.findings) if meta else []), pages=pages,
                      cover_source=deck.cover_source, font_label=font_label, script_sha256=script_hash(),
                      running_job=running_job, changes=changes)
    return view


def font_for(settings: Settings) -> tuple[R.RenderFont, Any]:
    """앱 밖 글꼴(질문 10 확정 (b) — vendor_font 기본 'brand' = 윤고딕, 없으면 동봉 Pretendard)."""
    from app.printing import fonts as pfonts
    choice = pfonts.resolve_vendor(settings)
    return R.RenderFont.of(choice), choice
