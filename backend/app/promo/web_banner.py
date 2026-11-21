"""웹 배너 판형 og1200(1200×630px) — 행사 소개 페이지 HTML 판의 첫 화면·카톡 미리보기 이미지
(docs/event-page-design.md 7-3, E7).

- **판형**: `OG1200`('웹 배너', 1200×630px, safe 48, min_pt 24, qr_min 0 — QR을 넣지 않으므로 QR 검사 대상 아님).
  틀은 가로 r≈1.9라 `landscape`다. 홍보물 판형 사전(`PROMO_FORMATS`)에는 넣지 않는다 — 포스터·표시판 판형
  선택지에 나타나지 않게 하려는 것이다(7-3).
- **내용**: 행사명, 일시 한 줄(`values.datetime_text`), 학교 시그니처 로고만. 소개 페이지 행사 상태가 '연기'면
  일시 줄 대신 '일정 추후 안내', '취소'면 '취소된 행사'(옛 날짜가 공유 미리보기에 나가지 않게, 설계 5-2 연기·취소). QR·식순·문의처·작은 글자는 넣지 않는다.
  카톡 미리보기는 가운데가 잘려 보일 수 있어 **글자와 로고를 가운데 1:1(630×630) 안쪽**에 둔다(추정, B-14).
- **디자인**: 포스터 대표 시안(current.html)의 테마 변수 `--t-*`를 이어받는다(안내 표시판과 같은 방식,
  `signage.resolve_theme`). 시안이 없거나 허용 짝 밖이면 학교 기본 — 초록 바탕(#006B3C)에 흰 글자(E7·5-2).
  AI를 쓰지 않는 코드 틀이다.
- **로고**: 기존 시그니처 SVG 파일을 그대로 쓴다(`signature.logo_for` — 다시 그리기·재채색 금지). 짙은 바탕이면
  공식 흰색판, 응용형은 흰 상자(4단계 규칙). 포스터 입력에 고른 시그니처가 있으면 그것을, 없으면 부서 자동 고르기.
- **렌더**: 홍보물 엔진(`render.Renderer`)으로 싣고(앱 자원 밖 요청은 막음) 화면을 찍는다. PNG(확인용)와
  JPEG(배포용, 품질 85, 300KB 이하 목표 — 넘으면 품질을 낮춰 다시 찍는다).
"""
from __future__ import annotations

import html
from dataclasses import dataclass
from pathlib import Path

from app.contracts import PromoFormat, PromoSignature, Settings, frame_for
from app.events.schema import Event
from app.promo import render as R
from app.promo import signature as sg
from app.promo import store as ps
from app.promo import values as pv
from app.promo.templates import blocks as tb
from app.promo.templates import normalize_theme, theme_pair

MODULE = "web_banner"
OG1200 = PromoFormat(id="og1200", label="웹 배너", w=1200, h=630, unit="px", frame=frame_for(1200, 630),
                     final=True, safe=48, min_pt=24, qr_min=0)
JPEG_QUALITY = 85
JPEG_TARGET = 300 * 1024                      # 300KB 이하 목표(7-3)
JPEG_FALLBACK_QUALITY = (75, 65)
SQUARE = 630                                  # 가운데 1:1 칸 한 변(px) = 판 높이
# 학교 기본 테마(E7·5-2): 초록 바탕·흰 글자·노랑 강조(큰 글자만)
SCHOOL_THEME = {"bg": "var(--c-primary)", "fg": "var(--c-on-dark)", "accent": "var(--c-accent)", "deco": "none"}
# 제목 글자 크기(px) 시작값 — 길이에 따라. 넘치면 FIT 단계에서 줄인다(하한 = 판형 min_pt 24px의 1.5배)
TITLE_STEPS = ((14, 64), (24, 56), (36, 48), (10_000, 42))
TITLE_MIN_PX = 36
WHEN_PX = 30

BANNER_CSS = """
main.wb{position:relative;box-sizing:border-box;width:var(--page-w);height:var(--page-h);margin:0;overflow:hidden;
  background:var(--t-bg);color:var(--t-fg);font-family:var(--font);word-break:keep-all;overflow-wrap:break-word}
:where(main.wb) *{box-sizing:border-box;margin:0;padding:0}
.wb-deco{position:absolute;left:0;right:0;bottom:0;height:calc(var(--u) * 2.2);background:var(--t-accent)}
.wb-core{position:absolute;top:0;bottom:0;left:50%;width:var(--wb-square);transform:translateX(-50%);
  display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;
  gap:calc(var(--u) * 4);padding:var(--safe) calc(var(--u) * 5)}
.wb-title{width:100%;max-height:calc(var(--wb-square) * 0.52);overflow:hidden;font-size:var(--wb-title);
  font-weight:var(--w-bold);line-height:1.25;letter-spacing:-0.02em}
.wb-when{width:100%;font-size:var(--wb-when);font-weight:var(--w-semibold);line-height:1.35;white-space:nowrap}
.wb-logo{height:calc(var(--u) * 10);line-height:0}
.wb-logo img{display:block;height:100%;width:auto}
.wb-logo[data-white="box"]{background:var(--c-canvas);padding:calc(var(--u) * 1.6);height:calc(var(--u) * 13.2)}
"""

# 제목이 칸을 넘거나 일시 한 줄이 칸보다 넓으면 글자를 줄인다(하한까지). CSP 아래에서도 evaluate는 돈다(render.py)
_FIT = """([minTitle, minWhen]) => {
  const t = document.querySelector('.wb-title'), w = document.querySelector('.wb-when');
  const px = el => parseFloat(getComputedStyle(el).fontSize);
  let steps = 0;
  while (t && t.scrollHeight > t.clientHeight + 1 && px(t) > minTitle && steps < 40) {
    t.style.fontSize = Math.max(minTitle, px(t) - 2) + 'px'; steps++; }
  while (w && w.scrollWidth > w.clientWidth + 1 && px(w) > minWhen && steps < 80) {
    w.style.fontSize = Math.max(minWhen, px(w) - 1) + 'px'; steps++; }
  const core = document.querySelector('.wb-core').getBoundingClientRect();
  const inside = el => { const r = el.getBoundingClientRect();
    return r.left >= core.left - 0.5 && r.right <= core.right + 0.5 && r.top >= -0.5 && r.bottom <= innerHeight + 0.5; };
  return {titlePx: t ? px(t) : null, whenPx: w ? px(w) : null, steps,
          titleOverflow: t ? t.scrollHeight > t.clientHeight + 1 : false,
          whenOverflow: w ? w.scrollWidth > w.clientWidth + 1 : false,
          inside: [...document.querySelectorAll('.wb-title,.wb-when,.wb-logo')].every(inside)};
}"""


class WebBannerError(ValueError):
    """배너를 그릴 수 없음(브라우저·글꼴 없음 등). 화면 문구."""


@dataclass
class BannerTheme:
    values: dict[str, str]
    pair: str
    from_poster: bool


def resolve_theme(folder: Path | None) -> BannerTheme:
    """포스터 대표 시안 현재본의 --t-*. 없거나 허용 짝 밖이면 학교 기본(초록 바탕·흰 글자)."""
    raw: dict[str, str] = {}
    if folder is not None:
        try:
            text = ps.current_path(Path(folder), "poster").read_text(encoding="utf-8")
        except (FileNotFoundError, OSError, UnicodeDecodeError):
            text = ""
        if text:
            try:
                raw = tb.extract(text).theme
            except Exception:   # noqa: BLE001 — 시안이 깨져도 배너는 학교 기본으로 그린다
                raw = {}
    if raw:
        values, replaced = normalize_theme(raw)
        if not replaced:
            return BannerTheme(values=values, pair=theme_pair(values) or "light", from_poster=True)
    return BannerTheme(values=dict(SCHOOL_THEME), pair="green", from_poster=False)


def resolve_signature(event: Event, folder: Path | None) -> PromoSignature:
    """포스터 입력에 고른 시그니처가 있으면 그것, 없으면 주관 부서 자동 고르기(4단계 2-3)."""
    if folder is not None:
        try:
            sig = getattr(ps.read_inputs(Path(folder), "poster"), "signature", None)
        except Exception:   # noqa: BLE001
            sig = None
        if sig is not None and sg.is_allowed(sig.file):
            return sig
    return sg.choose(event.organizer.department).signature


def title_px(title: str) -> int:
    n = len(title.strip())
    return next(px for limit, px in TITLE_STEPS if n <= limit)


STATUS_LINE = {"연기": "일정 추후 안내", "취소": "취소된 행사"}


def event_status(folder: Path | None) -> str:
    """행사 소개 페이지 입력의 행사 상태(정상·연기·취소). 입력이 없거나 못 읽으면 '정상'."""
    if folder is None:
        return "정상"
    try:
        from app.attendee import event_page
        return event_page.read_inputs(Path(folder), strict=False).event_status
    except Exception:   # noqa: BLE001 — 소개 페이지 입력 문제로 배너가 깨지지 않게
        return "정상"


def when_line(event: Event, folder: Path | None = None, *, status: str | None = None) -> str:
    """일시 줄 — 연기·취소면 상태 문구(STATUS_LINE), 아니면 values.datetime_text."""
    st = status if status is not None else event_status(folder)
    return STATUS_LINE.get(st) or pv.datetime_text(event)


def banner_main(event: Event, theme: BannerTheme, logo: sg.LogoAsset, *, when: str | None = None) -> str:
    """배너 <main>. 색은 --t-*·--c-*만, 크기는 --u 배수와 고정 px 시작값(맞춤은 _FIT). when: 일시 줄(없으면 일시)."""
    when_text = when if when is not None else pv.datetime_text(event)
    t = theme.values
    style = {"--t-bg": t["bg"], "--t-fg": t["fg"], "--t-accent": t["accent"], "--t-deco": t.get("deco", "none"),
             "--wb-square": f"{SQUARE}px", "--wb-title": f"{title_px(event.title)}px", "--wb-when": f"{WHEN_PX}px"}
    style_attr = html.escape(";".join(f"{k}:{v}" for k, v in style.items()), quote=True)
    deco = '<div class="wb-deco" data-role="deco" aria-hidden="true"></div>' if theme.pair != "light" else ""
    return (f'<main data-role="poster" class="wb" data-format="{OG1200.id}" data-theme="{theme.pair}" '
            f'style="{style_attr}">{deco}<div class="wb-core">'
            f'<h1 class="wb-title" data-role="title">{tb.fact_span("행사명", event.title.strip())}</h1>'
            f'<p class="wb-when" data-role="facts">{tb.fact_span("일시", when_text)}</p>'
            f'<div class="wb-logo" data-slot="logo" data-white="{logo.white}">{logo.img_html()}</div>'
            f"</div></main>")


def build_doc(event: Event, folder: Path | None) -> tuple[R.PromoDoc, BannerTheme, sg.LogoAsset]:
    theme = resolve_theme(folder)
    sig = resolve_signature(event, folder)
    logo = sg.logo_for(sig, "horizontal", dark=theme.pair in ("green", "deep"))
    files: dict[str, bytes | Path] = {}
    p = sg.CI_ROOT / logo.file
    if p.is_file():
        files[logo.src] = p
    doc = R.PromoDoc(content=banner_main(event, theme, logo, when=when_line(event, folder)), module=MODULE, files=files, title="웹 배너",
                     extra_css=BANNER_CSS)
    return doc, theme, logo


@dataclass
class BannerRender:
    png: bytes
    jpg: bytes
    quality: int
    measure: dict


def render_full(event: Event, folder: Path | None, *, settings: Settings | None = None, browser=None,
                font: R.RenderFont | None = None) -> BannerRender:
    """스레드에서 부른다(동기 Playwright). 측정값(제목 글자 크기·가운데 칸 안쪽 여부)을 함께 돌려준다."""
    settings = settings or Settings()
    doc, _, _ = build_doc(event, folder)
    try:
        font = font or R.fonts_for_outputs(settings)[0]
    except Exception as e:   # noqa: BLE001 — 글꼴 없음은 화면 문구로
        raise WebBannerError(f"웹 배너 글꼴을 찾지 못했습니다: {e}") from e
    try:
        with R.Renderer(browser, settings=settings) as r:
            op = r.open(doc, OG1200, font, dsf=1.0)
            try:
                measure = op.page.evaluate(_FIT, [TITLE_MIN_PX, OG1200.min_pt])
                png = op.page.screenshot(type="png", animations="disabled", full_page=False)
                quality = JPEG_QUALITY
                jpg = op.page.screenshot(type="jpeg", quality=quality, animations="disabled", full_page=False)
                for q in JPEG_FALLBACK_QUALITY:
                    if len(jpg) <= JPEG_TARGET:
                        break
                    quality = q
                    jpg = op.page.screenshot(type="jpeg", quality=q, animations="disabled", full_page=False)
                measure["blocked"] = op.blocked_requests
            finally:
                op.close()
    except R.RenderError as e:
        raise WebBannerError(str(e)) from e
    return BannerRender(png=png, jpg=jpg, quality=quality, measure=measure)


def render(event: Event, folder: Path | None, *, settings: Settings | None = None, browser=None
           ) -> tuple[bytes, bytes]:
    """(PNG 바이트, JPEG 바이트) 1200×630. 부록 A-4 계약. 브라우저·글꼴이 없으면 WebBannerError."""
    res = render_full(event, folder, settings=settings, browser=browser)
    return res.png, res.jpg
