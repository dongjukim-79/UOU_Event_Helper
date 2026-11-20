"""홍보물 렌더·측정·맞춤·출력 엔진(docs/stage4-design.md 4장, 11-2 3번 R).

한 판형을 이렇게 다룬다.

1. **껍데기**(`build_html`): 코드가 `@page`(판형 실치수), 토큰 블록(2-2: `--page-w/h`·`--u`·`--safe`·
   `--fs-scale`·`--fs-floor`·`--fs-*`·색·서체·간격), `@font-face`(가짜 상대 주소 `fonts/<kind>-<굵기>.ttf`),
   `word-break: keep-all`, 애니메이션 끄기, CSP `script-src 'none'`을 넣는다. AI·틀이 쓴 내용
   (`<style>` + `<main>`)은 그 안에 그대로 들어간다.
2. **싣기**(`Renderer.open`): `https://ueh.invalid/<module>/page.html`로 `goto`하고 글꼴·로고·QR은
   `page.route`로 공급한다. **나머지 요청은 모두 abort하고 수를 센다**(4-1 2번). 뷰포트 = 판형 실치수
   (mm × 96/25.4 CSS px), `emulate_media("print")`. 선언된 모든 FontFace가 `loaded`가 아니면 RenderError
   (3단계 PrintError 규칙 그대로).
3. **측정**(`check.js`의 `window.__check`): `page.evaluate`로 넣는다(CSP 아래에서도 돈다 — 실측).
   CDP `CSS.getPlatformFontsForNode`로 글자별 실제 글꼴을 세어 '글꼴 대체'를 알린다.
4. **맞춤 고리**(`fit_loop`, 4-3): 넘침 계열이 남으면 `--fs-scale`을 8%씩 줄여 다시 잰다(최대 8걸음,
   하한 `fit_floor`, 바닥 닿은 뒤 개선 없으면 멈춤). 고리 안에서는 DOM 검사만 돈다.
5. **화소 대비**(`pixel_contrast`): 고리가 끝난 뒤 한 번. 스크린샷을 같은 브라우저의 분석 페이지
   `<canvas>`(OffscreenCanvas)에 그려 `getImageData`로 읽는다(질문 5 — Pillow 안 씀). 글자 상자 **둘레 3px 고리**
   화소를 배경 표본으로 잡고 하위 10% 대비를 쓴다. 찍는 화소가 상한(1,800만)을 넘지 않게 dsf를 낮춘다.
6. **PNG**(`png`, 4-4): 화소 상한으로 dsf를 낮추고, 긴 변 1,000px 축소 표본과 맨 아래·오른쪽 띠(2%) 평균색을
   비교하는 **빈 결과 검사**로 빈 PNG를 잡으면 dsf를 0.7배로 낮춰 다시 찍는다(최대 2회). 끝까지 비면 축소 표본을 낸다.
7. **PDF**(`pdf`, 4-5): `prefer_css_page_size=True`. 1:10 축척(현수막)은 `@page` size를 1/10로 바꾼 껍데기 +
   `scale=0.1`로 낸다(뷰포트는 실치수 그대로 — 검사한 배치와 같게). 틀린 두 껍데기는 시험 표본으로만 남긴다.

스레드·취소(4-1 8번): 렌더는 동기 Playwright다. `run_cancellable`이 `asyncio.to_thread` + `asyncio.shield`로
돌리고, 취소되면 깃발(`threading.Event`)을 켠 뒤 **스레드가 끝날 때까지 기다렸다가** 취소를 다시 올린다.
스레드 쪽(`render_formats`)은 판형 사이·맞춤 걸음 사이에 깃발을 보고 `RenderCancelled`로 끝난다. 임시 폴더에만
쓰고, 옮기기·meta 기록은 부르는 쪽이 이벤트 루프에서 취소를 확인한 뒤에 한다.

글꼴별 렌더(4-1 9번): `fonts_for_outputs`가 앱 안 글꼴과 앱 밖(업체·배포) 글꼴을 해시로 묶는다. 질문 10 확정
(b)이면 둘이 같아 렌더가 한 번이다. 결과(`PromoFormatResult.font_sha256`)는 글꼴마다 따로 남는다.

3단계 `printing/html_pdf.render_many`는 건드리지 않는다(그쪽은 file:// goto 방식 그대로).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import math
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from app.contracts import PromoFormat, PromoFormatResult, PromoIssue, Settings
from app.exporter.pdf import BrowserInfo, find_browser
from app.printing.html_pdf import PrintError

ORIGIN = "https://ueh.invalid/"
FAMILY = "UEH Brand"
MM_PX = 96 / 25.4
PT_PX = 96 / 72

CHECK_JS = (Path(__file__).with_name("check.js")).read_text(encoding="utf-8")

# 맞춤 고리를 계속 돌리는 측정(4-3): 판 밖·쪽 넘침·잘림·넘친 글·겹침·그림 판 밖
FIT_CHECKS = frozenset({"out_of_page", "page_overflow", "clipped", "text_spills", "clipped_by_ancestor",
                        "overlap", "image_out_of_page", "occluded"})
FIT_STEP = 0.92
FIT_MAX_STEPS = 8

# 글자 크기 단계 배율 k(2-2, 짧은 변 1% = --u 기준). 배율은 추정 — 첫 구현에서 조정(11-2)
FS_STEPS = {"hero": 11, "display": 7, "title": 4.5, "lead": 3.2, "body": 2.4, "caption": 1.8, "min": 1.6}
# 바닥 배율 r(2-2 구현 차이, 실측 갈래 2026-11-17): 단계 크기의 둘째 하한 = r × --fs-floor × --fs-scale.
# u 배수가 판형 하한보다 작은 판형(현수막 5000×900은 title·lead·body·caption·min이 모두 120pt 미만,
# 16:9는 caption·min이 24px 미만)에서 여러 단계가 바닥 한 값으로 뭉쳐 위계가 사라지는 것을 막는다.
# A4·A3는 u 배수가 늘 더 커서(A4 min 9.5pt > 8pt) 값이 바뀌지 않는다. 근거: _local/research/stage4/probe-impl.md
FS_FLOOR_RATIO = {"hero": 3.0, "display": 2.2, "title": 1.6, "lead": 1.3, "body": 1.15, "caption": 1.0, "min": 1.0}
SP_STEPS = (0.5, 1, 1.5, 2, 3, 4, 6, 8)        # --sp-1…8 (u 배수)
COLORS = {
    "primary": "#006B3C", "primary-deep": "#004D2B", "primary-light": "#2E8B57", "accent": "#F2A900",
    "gray": "#58595B", "ink": "#1A1A1A", "body": "#222222", "canvas": "#FFFFFF", "canvas-warm": "#F7F7F5",
    "on-dark": "#FFFFFF",
}


class RenderError(PrintError):
    """렌더 실패(글꼴 로드 실패·브라우저 없음 등). 화면에 그대로 보이는 한국어 — 작업 오류로 끝난다(6-5)."""


class RenderCancelled(Exception):
    """취소 깃발을 보고 스레드가 판형 경계에서 멈췄다."""


# ---- 글꼴 ------------------------------------------------------------------------------

@dataclass
class RenderFont:
    """렌더에 쓸 글꼴(파일·굵기·해시). printing.fonts.FontChoice에서 만든다."""
    faces: list[tuple[Path, int]]
    sha256: str
    label: str = ""
    kind: str = "brand"

    @classmethod
    def of(cls, choice: Any) -> "RenderFont":
        if isinstance(choice, RenderFont):
            return choice
        return cls(faces=[(Path(p), int(w)) for p, w in choice.faces], sha256=getattr(choice, "sha256", "") or "",
                   label=getattr(choice, "label", ""), kind=getattr(choice, "kind", "brand") or "brand")

    def served(self) -> dict[str, Path]:
        """공급 이름(`fonts/brand-400.ttf`) → 실제 파일. 사용자 PC 경로를 HTML에 드러내지 않는다."""
        return {f"fonts/{self.kind}-{w}{p.suffix.lower()}": p for p, w in sorted(self.faces, key=lambda f: f[1])}

    def css(self) -> str:
        out = []
        for name, p in self.served().items():
            w = int(name.rsplit("-", 1)[1].split(".")[0])
            fmt = "opentype" if p.suffix.lower() == ".otf" else "truetype"
            out.append(f"@font-face{{font-family:'{FAMILY}';src:url('{name}') format('{fmt}');"
                       f"font-weight:{w};font-style:normal;font-display:block}}")
        return "".join(out)


def fonts_for_outputs(settings: Settings) -> list[RenderFont]:
    """앱 안 글꼴과 앱 밖 글꼴(Settings.promo.vendor_font)을 해시로 묶어 돌려준다(4-1 9번).

    질문 10 확정 (b) — 기본 'brand'면 둘 다 `fonts.resolve()` 기본 순서라 하나다. 'pretendard'면 앱 밖 파일만
    `resolve(include_brand=False)`."""
    from app.printing import fonts as pf
    app_font = RenderFont.of(pf.resolve(settings))
    out = [app_font]
    # 앱 밖 글꼴은 글꼴(F) 갈래의 resolve_vendor 한 곳에서 정한다(실측 갈래 연결 정리)
    v = RenderFont.of(pf.resolve_vendor(settings))
    if v.sha256 != app_font.sha256:
        out.append(v)
    return out


# ---- 판형 수치 ---------------------------------------------------------------------------

def unit_px(fmt: PromoFormat) -> float:
    return MM_PX if fmt.unit == "mm" else 1.0


def css_size(fmt: PromoFormat) -> tuple[float, float]:
    k = unit_px(fmt)
    return fmt.w * k, fmt.h * k


@dataclass
class Limits:
    safe: float          # 판형 단위
    min_pt: float        # mm 판형은 pt, px 판형은 px
    qr_min: float        # 판형 단위


def limits_for(fmt: PromoFormat, settings: Settings | None = None, group: str | None = None) -> Limits:
    """판형 기본값에 PromoSettings 덮어쓰기 표(판형 id → 갈래 순)를 얹는다."""
    ps = (settings or Settings()).promo
    keys = [fmt.id] + ([group] if group else [])

    def pick(table: dict[str, float], default: float) -> float:
        for k in keys:
            if k in table:
                return float(table[k])
        return default
    return Limits(safe=pick(ps.safe_mm, fmt.safe), min_pt=pick(ps.min_pt, fmt.min_pt), qr_min=pick(ps.qr_min, fmt.qr_min))


def floor_css(fmt: PromoFormat, lim: Limits) -> str:
    return f"{lim.min_pt:g}pt" if fmt.unit == "mm" else f"{lim.min_pt:g}px"


def min_font_px(fmt: PromoFormat, lim: Limits) -> float:
    return lim.min_pt * PT_PX if fmt.unit == "mm" else lim.min_pt


def check_opts(fmt: PromoFormat, settings: Settings | None = None, *, group: str | None = None,
               slots: Iterable[str] = ("logo", "qr"), optional_slots: Iterable[str] = (),
               qr_border: int = 4, overflow_only: bool = False) -> dict:
    """window.__check 인자(px). 하한은 6-2·6-4 설정값(추정)."""
    settings = settings or Settings()
    lim = limits_for(fmt, settings, group)
    k = unit_px(fmt)
    W, H = css_size(fmt)
    fpx = min_font_px(fmt, lim)
    return {
        "safePx": lim.safe * k, "minFontPx": fpx, "floorPx": fpx,
        "keepout": [[x * k, y * k, w * k, h * k] for (x, y, w, h) in fmt.keepout],
        "minLogoPx": min(W, H) * 0.05,
        "qrMinPx": lim.qr_min * k,
        "minModulePx": settings.promo.qr_min_module_px if fmt.unit == "px" else None,
        "qrBorder": qr_border,
        "slots": list(slots), "optionalSlots": list(optional_slots),
        "emptyBand": 0.4, "emptyFill": 0.03,
        "overflowOnly": overflow_only,
    }


# ---- 껍데기 ----------------------------------------------------------------------------

@dataclass
class PromoDoc:
    """렌더할 내용. content = 정제된 `<style>…</style><main …>…</main>`(표식 값·로고·QR이 이미 끼워진 것).

    files: route로 공급할 자원(상대 경로 → 바이트 또는 파일). 예: 'assets/logo/x.svg', 'assets/qr.svg'.
    extra_css: 틀(자산 S)이 주는 CSS. 토큰 블록 뒤, 내용 앞에 들어간다."""
    content: str
    module: str = "poster"
    files: dict[str, bytes | Path] = field(default_factory=dict)
    title: str = "홍보물"
    extra_css: str = ""


def fs_token(name: str, k: float) -> str:
    """--fs-<이름> = max(k·u·s, r·바닥·s, 바닥). r=1이면 가운데 항은 바닥과 같아 뺀다."""
    r = FS_FLOOR_RATIO.get(name, 1.0)
    mid = f"calc({r:g} * var(--fs-floor) * var(--fs-scale)), " if r > 1 else ""
    return f"--fs-{name}:max(calc({k:g} * var(--u) * var(--fs-scale)), {mid}var(--fs-floor))"


def fs_px(fmt: PromoFormat, lim: Limits, name: str, scale: float = 1.0) -> float:
    """토큰 글자 크기(CSS px)를 파이썬에서 같은 식으로 계산(시험·실측 표용)."""
    u = min(fmt.w, fmt.h) / 100 * unit_px(fmt)
    floor = min_font_px(fmt, lim)
    return max(FS_STEPS[name] * u * scale, FS_FLOOR_RATIO.get(name, 1.0) * floor * scale, floor)


def tokens_css(fmt: PromoFormat, lim: Limits, fs_scale: float = 1.0) -> str:
    """디자인 토큰 블록(2-2). 글자 크기는 모두 --fs-scale의 곱이고 판형 하한(--fs-floor)이 바닥이다.
    fs_scale: 맞춤 고리가 정한 배율을 박아 둔다(HTML 묶음 — PDF·PNG와 같은 배치가 되게)."""
    u = f"{min(fmt.w, fmt.h) / 100:.4f}{fmt.unit}"
    parts = [f"--page-w:{fmt.w:g}{fmt.unit}", f"--page-h:{fmt.h:g}{fmt.unit}", f"--u:{u}",
             f"--safe:{lim.safe:g}{fmt.unit}", f"--fs-scale:{round(fs_scale, 4):g}", f"--fs-floor:{floor_css(fmt, lim)}",
             # 테마 기본값 = '밝은 바탕' 짝(2-2). 시안 :root의 --t-*가 뒤에 와서 덮는다(정의 없으면 이 짝으로 대체)
             "--t-bg:var(--c-canvas)", "--t-fg:var(--c-ink)", "--t-accent:var(--c-primary)", "--t-deco:none",
             f"--font:'{FAMILY}',sans-serif", "--w-regular:400", "--w-semibold:600", "--w-bold:700",
             "--radius:calc(0.5 * var(--u))"]
    parts += [f"--c-{k}:{v}" for k, v in COLORS.items()]
    parts += [fs_token(n, k) for n, k in FS_STEPS.items()]
    parts += [f"--sp-{i}:calc({k} * var(--u))" for i, k in enumerate(SP_STEPS, 1)]
    return ":root{" + ";".join(parts) + "}"


def page_rule(fmt: PromoFormat, scale: float = 1.0) -> str:
    return f"@page{{size:{fmt.w * scale:g}{fmt.unit} {fmt.h * scale:g}{fmt.unit};margin:0}}"


_SHELL_BASE = (
    "html,body{margin:0;padding:0}"
    ":where(body){font-family:var(--font);word-break:keep-all;overflow-wrap:break-word;line-height:1.7;"
    "-webkit-print-color-adjust:exact;print-color-adjust:exact;background:var(--t-bg,var(--c-canvas));"
    "color:var(--t-fg,var(--c-ink))}"
    # :where()로 특이도 0 — AI·틀 CSS의 main{display:grid} 같은 규칙이 늘 이긴다(판 크기만 기본값)
    ":where(body>main){display:block;position:relative;width:var(--page-w);height:var(--page-h);overflow:hidden;"
    "box-sizing:border-box}"
    "*,*::before,*::after{animation:none!important;transition:none!important}"
    # 2-5: nowrap은 날짜·시각 묶음만(쪼개짐 예방). 모든 사실 조각에 걸면 긴 행사명·장소가 줄을 못 바꿔
    # 세로 긴 판에서 안전 여백·넘침으로 번졌다(실측 갈래 2026-11-17, 틀 base.css와 같은 규칙)
    '[data-fact="일시"],[data-fact="시간"]{white-space:nowrap}'
)


SHELL_CSP = "<meta http-equiv=\"Content-Security-Policy\" content=\"script-src 'none'\">"
# 내보낸 묶음(사용자 PC에서 여는 index.html)의 자원 제한 — 정제기를 빠져나간 외부 url()이 있어도 요청이 나가지
# 않게 한다(검토 2026-11-17, 이중 방어). 묶음 안 상대 경로(file:·같은 출처)와 data:만 허용
BUNDLE_RES_CSP = ("default-src 'none'; img-src 'self' file: data:; font-src 'self' file: data:; "
                  "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'none'")
BUNDLE_CSP = f"<meta http-equiv=\"Content-Security-Policy\" content=\"script-src 'none'; {BUNDLE_RES_CSP}\">"


def build_html(doc: PromoDoc, fmt: PromoFormat, font: RenderFont, *, settings: Settings | None = None,
               group: str | None = None, page_scale: float = 1.0, fs_scale: float = 1.0) -> str:
    """껍데기 + 내용. `<style id="ueh-page">`의 @page만 축척 PDF 때 바꾼다(4-5)."""
    import html as html_mod
    lim = limits_for(fmt, settings, group)
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        + SHELL_CSP +
        f"<title>{html_mod.escape(doc.title or '홍보물')}</title>"
        f'<style id="ueh-page">{page_rule(fmt, page_scale)}</style>'
        f'<style id="ueh-shell">{font.css()}{tokens_css(fmt, lim, fs_scale)}{_SHELL_BASE}</style>'
        + (f'<style id="ueh-frame">{doc.extra_css}</style>' if doc.extra_css else "")
        + "</head><body>" + doc.content + "</body></html>"
    )


# ---- 브라우저 쪽 스크립트 ---------------------------------------------------------------------

_FONTS_JS = """async () => {
  const faces = [...document.fonts];
  const errs = await Promise.all(faces.map(f => f.load().then(() => null, e => String(e && e.message || e))));
  await document.fonts.ready;
  return faces.map((f, i) => ({family: f.family.replace(/^["']|["']$/g, ''), weight: String(f.weight),
                               status: f.status, error: errs[i]}));
}"""

_INSTALL_CHECK = "(() => {" + CHECK_JS + "\n; return typeof window.__check; })()"

PDF_CLIP_CSS = ("html,body{overflow:hidden!important;height:calc(var(--page-h) - 4px)!important;"
                "max-height:calc(var(--page-h) - 4px)!important}")
_PDF_CLIP_ON = ("css => { const s = document.createElement('style'); s.id = 'ueh-pdfclip'; s.textContent = css; "
                "document.head.appendChild(s); }")
_PDF_CLIP_OFF = "() => { const s = document.getElementById('ueh-pdfclip'); if (s) s.remove(); }"
# 화소 찍기 한 변 상한(Chromium 텍스처 한 변 약 16384px — 넘으면 'Unable to capture screenshot', 검토 2026-11-17)
MAX_SIDE_PX = 16000

_SET_SCALE = "s => { document.documentElement.style.setProperty('--fs-scale', String(s)); return getComputedStyle(document.documentElement).getPropertyValue('--fs-scale'); }"

# 분석 페이지(about:blank)에서 PNG를 canvas로 읽는다(질문 5)
_LAB_DECODE = """async (b64) => {
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return await createImageBitmap(new Blob([arr], {type: 'image/png'}));
}"""

_LAB_CONTRAST = """async ({png, scale, items, ring}) => {
  const decode = """ + _LAB_DECODE + """;
  const bmp = await decode(png);
  const cv = new OffscreenCanvas(bmp.width, bmp.height);
  const cx = cv.getContext('2d', {willReadFrequently: true}); cx.drawImage(bmp, 0, 0);
  const lum = (r, g, b) => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const out = [];
  for (const it of items) {
    const [l, t, r, b] = it.rect.map(v => v * scale);
    const x0 = Math.max(0, Math.floor(l) - ring), y0 = Math.max(0, Math.floor(t) - ring);
    const x1 = Math.min(bmp.width, Math.ceil(r) + ring), y1 = Math.min(bmp.height, Math.ceil(b) + ring);
    if (x1 - x0 < 3 || y1 - y0 < 3) continue;
    const d = cx.getImageData(x0, y0, x1 - x0, y1 - y0).data;
    const w = x1 - x0;
    const fl = lum(it.color[0], it.color[1], it.color[2]);
    const ratios = []; let inside = 0, fgPx = 0;
    const il = Math.floor(l), it_ = Math.floor(t), ir = Math.ceil(r), ib = Math.ceil(b);
    for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
      const k = ((y - y0) * w + (x - x0)) * 4;
      const pr = d[k], pg = d[k + 1], pb = d[k + 2];
      const inBox = x >= il && x < ir && y >= it_ && y < ib;
      if (inBox) { inside++;
        const dist = Math.sqrt((pr - it.color[0]) ** 2 + (pg - it.color[1]) ** 2 + (pb - it.color[2]) ** 2);
        if (dist < 80) fgPx++; continue; }
      const bl = lum(pr, pg, pb);
      ratios.push((Math.max(fl, bl) + 0.05) / (Math.min(fl, bl) + 0.05));
    }
    if (!ratios.length) continue;
    ratios.sort((a, b) => a - b);
    out.push({i: it.i, ratio: +ratios[Math.floor(ratios.length * 0.10)].toFixed(2), fg: fgPx, inside});
  }
  return out;
}"""

_LAB_BANDS = """async ({main, sample}) => {
  const decode = """ + _LAB_DECODE + """;
  const bands = async (b64) => {
    const bmp = await decode(b64);
    const avg = (sx, sy, sw, sh) => {
      const cw = Math.max(1, Math.min(512, Math.round(sw))), ch = Math.max(1, Math.min(64, Math.round(sh)));
      const cv = new OffscreenCanvas(cw, ch); const cx = cv.getContext('2d', {willReadFrequently: true});
      cx.drawImage(bmp, sx, sy, sw, sh, 0, 0, cw, ch);
      const d = cx.getImageData(0, 0, cw, ch).data; const s = [0, 0, 0, 0]; const n = d.length / 4;
      for (let i = 0; i < d.length; i += 4) { s[0] += d[i]; s[1] += d[i + 1]; s[2] += d[i + 2]; s[3] += d[i + 3]; }
      return s.map(v => +(v / n).toFixed(1));
    };
    const bw = bmp.width, bh = bmp.height;
    const bh2 = Math.max(1, Math.round(bh * 0.02)), bw2 = Math.max(1, Math.round(bw * 0.02));
    return {w: bw, h: bh, bottom: avg(0, bh - bh2, bw, bh2), right: avg(bw - bw2, 0, bw2, bh)};
  };
  return {main: await bands(main), sample: sample ? await bands(sample) : null};
}"""


def _is_blank_band(main: list[float], sample: list[float]) -> bool:
    """본 PNG 띠가 바탕색(흰색·투명)인데 축소 표본 띠는 칠해져 있으면 빈 결과다(4-4)."""
    whiteish = main[3] < 10 or min(main[:3]) >= 245
    dist = math.sqrt(sum((a - b) ** 2 for a, b in zip(main[:3], sample[:3])))
    return whiteish and dist > 40


def bands_blank(res: dict) -> bool:
    s = res.get("sample")
    if not s:
        return False
    m = res["main"]
    return _is_blank_band(m["bottom"], s["bottom"]) or _is_blank_band(m["right"], s["right"])


# ---- 결과 묶음 -------------------------------------------------------------------------

@dataclass
class Opened:
    ctx: Any
    page: Any
    fmt: PromoFormat
    blocked: list[int]
    faces: list[dict]
    dsf: float
    fs_scale: float = 1.0

    @property
    def blocked_requests(self) -> int:
        return self.blocked[0]

    def close(self) -> None:
        try:
            self.ctx.close()
        except Exception:   # noqa: BLE001 — 닫기 실패는 무시(브라우저가 이미 닫힘)
            pass


@dataclass
class FitResult:
    steps: int
    fs_scale: float
    floor_hits: int
    ok: bool
    reason: str                     # 'pass' | 'floor' | 'stalled' | 'max_steps'
    raw: dict
    history: list[float] = field(default_factory=list)   # 걸음마다 넘침 계열 크기 합(px)


@dataclass
class PngResult:
    path: Path
    dsf: float
    width: int
    height: int
    dpi: float | None
    capped: bool = False
    retries: int = 0
    blank: bool = False             # 끝까지 비어 축소 표본으로 냄
    seconds: float = 0.0


@dataclass
class FormatRender:
    """판형 하나 렌더 결과(스레드 쪽). 파일은 임시 폴더에만 있다."""
    result: PromoFormatResult
    raw: dict
    pixel: list[dict]
    files: dict[str, Path] = field(default_factory=dict)      # 'pdf'·'png'·'thumb' → 임시 파일
    png: PngResult | None = None
    fit: FitResult | None = None
    seconds: dict[str, float] = field(default_factory=dict)


def to_issues(raw: dict, pixel: Iterable[dict] = (), *, extra: Iterable[PromoIssue] = ()) -> list[PromoIssue]:
    out = [PromoIssue(check=i["check"], where=i["where"], value=i.get("value"), limit=i.get("limit"))
           for i in raw.get("issues", [])]
    out += list(pixel_issues(raw, pixel))
    out += list(extra)
    return out


def pixel_issues(raw: dict, pixel: Iterable[dict]) -> Iterable[PromoIssue]:
    """화소 대비 결과 → 측정 건. CSS로 이미 잡은 요소(대비·투명)는 겹쳐 내지 않는다."""
    texts = {t["i"]: t for t in raw.get("texts", [])}
    flagged = {(i["check"], i["where"]) for i in raw.get("issues", [])}
    seen: set[tuple[str, str]] = set()
    for p in pixel:
        t = texts.get(p["i"])
        if not t:
            continue
        where = t["where"]
        if ("invisible", where) in flagged:
            continue
        if p.get("fg", 1) == 0 and p.get("inside", 0) >= 30:
            key = ("pixel_no_text", where)
            if key not in seen:
                seen.add(key)
                yield PromoIssue(check="pixel_no_text", where=where, value=0)
            continue
        need = 3.0 if t.get("large") else 4.5
        if p["ratio"] < need and ("contrast_css", where) not in flagged:
            key = ("contrast_pixel", where)
            if key not in seen:
                seen.add(key)
                yield PromoIssue(check="contrast_pixel", where=where, value=p["ratio"], limit=need)


# ---- 렌더러 ----------------------------------------------------------------------------

def _mime(name: str) -> str:
    n = name.lower()
    for ext, m in ((".svg", "image/svg+xml"), (".ttf", "font/ttf"), (".otf", "font/otf"), (".woff2", "font/woff2"),
                   (".png", "image/png"), (".html", "text/html; charset=utf-8"), (".css", "text/css")):
        if n.endswith(ext):
            return m
    return "application/octet-stream"


class Renderer:
    """브라우저 하나로 판형 여러 개를 연달아 처리한다(3단계 render_many와 같은 수명).

    with Renderer() as r:
        op = r.open(doc, fmt, font) ; raw = r.check(op, opts) ; r.pdf(op, out) ; op.close()
    """

    def __init__(self, browser: BrowserInfo | None = None, *, cancel: threading.Event | None = None,
                 settings: Settings | None = None, timeout_ms: int = 60_000) -> None:
        self.info = browser
        self.cancel = cancel or threading.Event()
        self.settings = settings or Settings()
        self.timeout_ms = timeout_ms
        self._pw = None
        self._browser = None
        self._lab = None
        self._lab_ctx = None

    # -- 수명 --
    def __enter__(self) -> "Renderer":
        info = self.info or find_browser()
        if not info.ok:
            raise RenderError("홍보물을 렌더할 브라우저가 없습니다: " + info.detail)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise RenderError("Python playwright 패키지가 없습니다.") from e
        self._pw = sync_playwright().start()
        try:
            kw = {} if info.how == "playwright-chromium" else {"channel": info.how}
            self._browser = self._pw.chromium.launch(**kw)
        except Exception as e:   # noqa: BLE001
            self._pw.stop()
            raise RenderError(f"브라우저를 띄우지 못했습니다: {e}") from e
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
        finally:
            if self._pw is not None:
                self._pw.stop()

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise RenderCancelled()

    # -- 싣기 --
    def open(self, doc: PromoDoc, fmt: PromoFormat, font: RenderFont, *, dsf: float = 1.0, fs_scale: float = 1.0,
             group: str | None = None, html: str | None = None) -> Opened:
        """판형 실치수 뷰포트로 연다. 앱 자원(페이지·글꼴·doc.files) 밖 요청은 abort하고 센다."""
        W, H = css_size(fmt)
        base = f"{ORIGIN}{doc.module}/"
        page_html = html if html is not None else build_html(doc, fmt, font, settings=self.settings, group=group)
        served: dict[str, bytes | Path] = {"page.html": page_html.encode("utf-8")}
        served.update(font.served())
        served.update(doc.files)
        blocked = [0]

        def handle(route) -> None:
            url = route.request.url
            if url.startswith(base):
                rel = url[len(base):].split("?", 1)[0].split("#", 1)[0]
                body = served.get(rel)
                if body is not None:
                    data = body.read_bytes() if isinstance(body, Path) else body
                    route.fulfill(status=200, body=data, headers={
                        "Content-Type": _mime(rel), "Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"})
                    return
            if url == f"{ORIGIN}favicon.ico" or url == f"{base}favicon.ico":
                route.fulfill(status=404, body=b"")
                return
            blocked[0] += 1
            route.abort()

        ctx = self._browser.new_context(viewport={"width": max(1, round(W)), "height": max(1, round(H))},
                                        device_scale_factor=dsf)
        try:
            ctx.route("**/*", handle)
            page = ctx.new_page()
            page.set_default_timeout(self.timeout_ms)
            page.emulate_media(media="print")
            page.goto(base + "page.html", wait_until="load", timeout=self.timeout_ms)
            faces = page.evaluate(_FONTS_JS)
            bad = [f for f in faces if f.get("status") != "loaded"]
            if bad:
                what = ", ".join(f"{f['family']} {f['weight']}" for f in bad[:3])
                raise RenderError(f"글꼴을 불러오지 못했습니다: {what}. 글꼴 파일이 옮겨졌거나 손상됐는지 확인하세요.")
            if not faces:
                raise RenderError("홍보물 글꼴이 선언되지 않았습니다(@font-face 없음).")
            page.evaluate(_INSTALL_CHECK)
            op = Opened(ctx=ctx, page=page, fmt=fmt, blocked=blocked, faces=faces, dsf=dsf)
            if fs_scale != 1.0:
                self.set_scale(op, fs_scale)
            return op
        except RenderError:
            ctx.close()
            raise
        except Exception as e:   # noqa: BLE001 — Playwright 오류를 화면용 문구로
            ctx.close()
            raise RenderError(f"홍보물 렌더에 실패했습니다: {e}") from e

    def set_scale(self, op: Opened, s: float) -> None:
        op.page.evaluate(_SET_SCALE, s)
        op.fs_scale = s

    # -- 측정 --
    def check(self, op: Opened, opts: dict) -> dict:
        return op.page.evaluate("o => window.__check(o)", opts)

    def platform_fonts(self, op: Opened) -> tuple[dict[str, int], list[dict]]:
        """CDP로 글자별 실제 글꼴(D15). → (글꼴 이름 → 글자 수, 대체 글꼴을 쓴 요소 [{i, glyphs}])."""
        cdp = op.ctx.new_cdp_session(op.page)
        try:
            cdp.send("DOM.enable")
            cdp.send("CSS.enable")
            root = cdp.send("DOM.getDocument", {"depth": -1})
            ids = cdp.send("DOM.querySelectorAll", {"nodeId": root["root"]["nodeId"], "selector": "[data-ueh-t]"})["nodeIds"]
            totals: dict[str, int] = {}
            fallback: list[dict] = []
            for nid in ids:
                attrs = cdp.send("DOM.getAttributes", {"nodeId": nid}).get("attributes", [])
                idx = None
                for k in range(0, len(attrs) - 1, 2):
                    if attrs[k] == "data-ueh-t":
                        idx = int(attrs[k + 1])
                fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": nid}).get("fonts", [])
                fb = 0
                for f in fonts:
                    name = f.get("familyName") or f.get("postScriptName") or "?"
                    totals[name] = totals.get(name, 0) + int(f.get("glyphCount", 0))
                    if not f.get("isCustomFont"):
                        fb += int(f.get("glyphCount", 0))
                if fb and idx is not None:
                    fallback.append({"i": idx, "glyphs": fb})
            return totals, fallback
        finally:
            try:
                cdp.detach()
            except Exception:   # noqa: BLE001
                pass

    def fit_loop(self, op: Opened, opts: dict, *, floor: float | None = None) -> FitResult:
        """4-3: 넘침 계열이 없어질 때까지 --fs-scale을 8%씩 줄인다(DOM 검사만)."""
        floor = self.settings.promo.fit_floor if floor is None else floor
        o = dict(opts, overflowOnly=True)
        base = op.fs_scale

        def bad(r: dict) -> float:
            # 넘침 계열의 크기 합(px). 건수만 보면 한 걸음 줄여 넘친 양이 줄어도 '개선 없음'으로 오판한다
            return sum(max(1.0, abs(i["value"] or 0)) if i["check"] != "overlap" else max(1.0, (i["value"] or 0) ** 0.5)
                       for i in r["issues"] if i["check"] in FIT_CHECKS)

        raw = self.check(op, o)
        n = bad(raw)
        history = [round(n, 1)]
        steps = 0
        reason = "pass" if n == 0 else "max_steps"
        floor_seen = bool(raw.get("floorHits"))
        best_n, best_scale = n, op.fs_scale
        while n:
            self.check_cancel()
            nxt = base * FIT_STEP ** (steps + 1)
            if steps >= FIT_MAX_STEPS or nxt < base * floor - 1e-9:
                reason = "floor" if nxt < base * floor - 1e-9 else "max_steps"
                break
            # 멈춤 3(4-3): 바닥에 닿은 글자가 생긴 뒤 한 걸음 더 줄여도 넘침이 줄지 않음.
            # 구현 차이(검토 2026-11-17): 바닥과 무관하게 두 걸음 연속 줄지 않아도 멈춘다 — 글자와 무관한 넘침(판 밖
            # 그림·QR 하한 상자)은 글자를 줄여도 그대로라 8걸음을 다 돌고 멀쩡한 글자까지 절반으로 줄였다
            if steps and floor_seen and history[-1] >= history[-2] - 0.5:
                reason = "stalled"
                break
            if steps >= 2 and history[-1] >= history[-3] - 0.5:
                reason = "stalled"
                break
            self.set_scale(op, nxt)
            steps += 1
            raw = self.check(op, o)
            floor_seen = floor_seen or bool(raw.get("floorHits"))
            n = bad(raw)
            history.append(round(n, 1))
            if n < best_n - 0.5:
                best_n, best_scale = n, op.fs_scale
            if n == 0:
                reason = "pass"
        if n and op.fs_scale < best_scale - 1e-9:
            # 줄여도 나아지지 않은 걸음은 되돌린다(넘친 양이 가장 적었던 가장 큰 배율)
            self.set_scale(op, best_scale)
        full = self.check(op, opts)
        return FitResult(steps=steps, fs_scale=round(op.fs_scale, 4), floor_hits=int(full.get("floorHits", 0)),
                         ok=(n == 0), reason=reason, raw=full, history=history)

    # -- 화소 --
    def _lab_page(self):
        if self._lab is None:
            self._lab_ctx = self._browser.new_context(viewport={"width": 64, "height": 64})
            self._lab = self._lab_ctx.new_page()
            self._lab.goto("about:blank")
        return self._lab

    def pixel_contrast(self, op: Opened, raw: dict, *, ring: int = 3) -> list[dict]:
        """글자 상자 둘레 3px 고리 화소로 대비(4-2). 화소는 같은 브라우저 canvas로 읽는다."""
        items = [{"i": t["i"], "rect": t["rect"], "color": t["color"][:3]} for t in raw.get("texts", [])
                 if t.get("color") and len(t["color"]) >= 3]
        if not items:
            return []
        png = op.page.screenshot(type="png", animations="disabled", full_page=False)
        b64 = base64.b64encode(png).decode("ascii")
        return self._lab_page().evaluate(_LAB_CONTRAST, {"png": b64, "scale": op.dsf, "items": items, "ring": ring})

    def bands(self, main_png: bytes, sample_png: bytes | None) -> dict:
        lab = self._lab_page()
        return lab.evaluate(_LAB_BANDS, {"main": base64.b64encode(main_png).decode("ascii"),
                                         "sample": base64.b64encode(sample_png).decode("ascii") if sample_png else None})

    # -- 출력 --
    def pdf(self, op: Opened, out: Path, *, scale: float | None = None, variant: str = "page") -> Path:
        """PDF(4-5). scale<1이면 @page를 1/scale로 바꾼 껍데기 + prefer_css_page_size + scale.

        variant는 시험용: 'page'(맞음), 'full_pref'(실치수 @page + scale — 틀림), 'wh'(width·height 인자 +
        prefer 끔 — 틀림)."""
        fmt = op.fmt
        scale = fmt.pdf_scale if scale is None else scale
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        page = op.page
        if scale == 1.0 and variant == "page":
            page.pdf(path=str(out), prefer_css_page_size=True, print_background=True)
            return out
        orig = page_rule(fmt)
        if variant == "page":
            page.evaluate("t => { document.getElementById('ueh-page').textContent = t; }", page_rule(fmt, scale))
            # 축척 PDF: Chromium이 1/scale 쪽 크기를 CSS px로 내림해 판이 쪽보다 1~2px 커지면 빈 둘째 쪽이 붙었다
            # (검토 2026-11-17, 가로 5003×907 실측). 찍는 동안만 문서 높이를 판보다 조금 작게 잘라 한 쪽에 담는다
            page.evaluate(_PDF_CLIP_ON, PDF_CLIP_CSS)
            try:
                page.pdf(path=str(out), prefer_css_page_size=True, print_background=True, scale=scale)
            finally:
                page.evaluate("t => { document.getElementById('ueh-page').textContent = t; }", orig)
                page.evaluate(_PDF_CLIP_OFF)
        elif variant == "full_pref":
            page.pdf(path=str(out), prefer_css_page_size=True, print_background=True, scale=scale)
        elif variant == "wh":
            page.pdf(path=str(out), prefer_css_page_size=False, print_background=True, scale=scale,
                     width=f"{fmt.w * scale:g}{fmt.unit}", height=f"{fmt.h * scale:g}{fmt.unit}")
        else:
            raise ValueError(variant)
        return out

    def screenshot(self, doc: PromoDoc, fmt: PromoFormat, font: RenderFont, dsf: float, *, fs_scale: float = 1.0,
                   group: str | None = None) -> bytes:
        op = self.open(doc, fmt, font, dsf=dsf, fs_scale=fs_scale, group=group)
        try:
            return op.page.screenshot(type="png", animations="disabled", full_page=False)
        finally:
            op.close()

    def png(self, doc: PromoDoc, fmt: PromoFormat, font: RenderFont, out: Path, *, dpi: float | None = None,
            long_side: float | None = None, dsf: float | None = None, max_pixels: int | None = None,
            fs_scale: float = 1.0, group: str | None = None, blank_check: bool = True,
            sample_long: float = 1000, retry_factor: float = 0.7, max_retries: int = 2) -> PngResult:
        """PNG(4-4). 화소 상한(설정 1,800만)으로 dsf를 낮추고 빈 결과면 dsf를 0.7배로 다시 찍는다(최대 2회)."""
        t0 = time.perf_counter()
        W, H = css_size(fmt)
        if dsf is None:
            if long_side:
                dsf = long_side / max(W, H)
            elif dpi and fmt.unit == "mm":
                dsf = dpi / 96
            else:
                dsf = 1.0
        cap = self.settings.promo.png_max_pixels if max_pixels is None else max_pixels
        capped = False
        if cap and W * H * dsf * dsf > cap:
            dsf = math.sqrt(cap / (W * H))
            capped = True
        if max(W, H) * dsf > MAX_SIDE_PX:
            dsf = MAX_SIDE_PX / max(W, H)
            capped = True
        sample = None
        s_dsf = min(sample_long / max(W, H), dsf)
        if blank_check and s_dsf < dsf * 0.95:
            sample = self.screenshot(doc, fmt, font, s_dsf, fs_scale=fs_scale, group=group)
        retries = 0
        blank = False
        while True:
            self.check_cancel()
            try:
                data = self.screenshot(doc, fmt, font, dsf, fs_scale=fs_scale, group=group)
                failed = sample is not None and bands_blank(self.bands(data, sample))
            except RenderError as e:
                # 'Unable to capture screenshot'(100dpi 현수막 실측)도 빈 결과처럼 dsf를 낮춰 다시 찍는다
                if "screenshot" not in str(e).lower() and "capture" not in str(e).lower():
                    raise
                data, failed = None, True
            except Exception as e:   # noqa: BLE001 — Playwright 찍기 오류
                if "screenshot" not in str(e).lower() and "capture" not in str(e).lower():
                    raise RenderError(f"PNG를 찍지 못했습니다: {e}") from e
                data, failed = None, True
            if not failed:
                break
            if retries >= max_retries:
                if sample is None:
                    sample = self.screenshot(doc, fmt, font, s_dsf, fs_scale=fs_scale, group=group)
                data, dsf, blank = sample, s_dsf, True
                break
            retries += 1
            dsf *= retry_factor
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return PngResult(path=out, dsf=round(dsf, 4), width=round(W * dsf), height=round(H * dsf),
                         dpi=round(dsf * 96, 1) if fmt.unit == "mm" else None, capped=capped, retries=retries,
                         blank=blank, seconds=round(time.perf_counter() - t0, 3))

    # -- 판형 하나 전체 --
    def render_format(self, doc: PromoDoc, fmt: PromoFormat, font: RenderFont, tmp: Path, *,
                      source_sha256: str = "", variant_id: str | None = None, group: str | None = None,
                      outputs: Iterable[str] = ("pdf", "png"), fit: bool = True, pixel: bool = True,
                      slots: Iterable[str] = ("logo", "qr"), optional_slots: Iterable[str] = (),
                      qr_border: int = 4, png_dpi: float | None = None, png_long_side: float | None = None,
                      thumb_long_side: float | None = None) -> FormatRender:
        """측정 → 맞춤 고리 → 화소 대비 → PDF·PNG(임시 폴더). 옮기기·meta 기록은 하지 않는다."""
        secs: dict[str, float] = {}
        W, H = css_size(fmt)
        cap = self.settings.promo.png_max_pixels
        check_dsf = min(2.0, math.sqrt(cap / (W * H)), MAX_SIDE_PX / max(W, H)) if pixel else 1.0
        opts = check_opts(fmt, self.settings, group=group, slots=slots, optional_slots=optional_slots,
                          qr_border=qr_border)
        t = time.perf_counter()
        op = self.open(doc, fmt, font, dsf=check_dsf, group=group)
        secs["open"] = round(time.perf_counter() - t, 3)
        files: dict[str, Path] = {}
        try:
            t = time.perf_counter()
            if fit:
                fr = self.fit_loop(op, opts)
                raw = fr.raw
            else:
                fr = None
                raw = self.check(op, opts)
            secs["check"] = round(time.perf_counter() - t, 3)
            t = time.perf_counter()
            totals, fallback = self.platform_fonts(op)
            secs["fonts"] = round(time.perf_counter() - t, 3)
            px: list[dict] = []
            if pixel:
                self.check_cancel()
                t = time.perf_counter()
                px = self.pixel_contrast(op, raw)
                secs["pixel"] = round(time.perf_counter() - t, 3)
            texts = {x["i"]: x for x in raw.get("texts", [])}
            extra = [PromoIssue(check="glyph_fallback", where=texts[f["i"]]["where"] if f["i"] in texts else "body",
                                value=f["glyphs"]) for f in fallback]
            if fr is not None and not fr.ok:
                extra.append(PromoIssue(check="fit_failed", where="page", value=fr.steps, limit=FIT_MAX_STEPS))
            if "pdf" in outputs:
                self.check_cancel()
                t = time.perf_counter()
                files["pdf"] = self.pdf(op, tmp / f"{fmt.id}.{font.sha256[:8]}.pdf")
                secs["pdf"] = round(time.perf_counter() - t, 3)
            blocked = op.blocked_requests
            scale = op.fs_scale
        finally:
            op.close()
        png_res = None
        if "png" in outputs:
            self.check_cancel()
            if png_dpi is None and png_long_side is None:
                png_dpi = 300 if fmt.unit == "mm" else None
            png_res = self.png(doc, fmt, font, tmp / f"{fmt.id}.{font.sha256[:8]}.png", dpi=png_dpi,
                               long_side=png_long_side, fs_scale=scale, group=group)
            files["png"] = png_res.path
            secs["png"] = png_res.seconds
            if png_res.capped:
                extra.append(PromoIssue(check="png_capped", where="page", value=png_res.dpi or png_res.dsf))
            if png_res.retries and not png_res.blank:
                extra.append(PromoIssue(check="png_retry", where="page", value=png_res.retries))
            if png_res.blank:
                extra.append(PromoIssue(check="png_blank", where="page", value=png_res.retries))
        if thumb_long_side:
            self.check_cancel()
            tp = self.png(doc, fmt, font, tmp / f"{fmt.id}.{font.sha256[:8]}.thumb.png", long_side=thumb_long_side,
                          fs_scale=scale, group=group, blank_check=False)
            files["thumb"] = tp.path
        if blocked:
            extra.append(PromoIssue(check="blocked_requests", where="page", value=blocked))
        issues = to_issues(raw, px, extra=extra)
        res = PromoFormatResult(
            format_id=fmt.id, frame=fmt.frame, font_sha256=font.sha256, source_sha256=source_sha256,
            variant_id=variant_id, fit_steps=fr.steps if fr else 0, fs_scale=round(scale, 4),
            floor_hits=fr.floor_hits if fr else int(raw.get("floorHits", 0)), issues=issues,
            blocked_requests=blocked, fonts=totals, png_dpi=png_res.dpi if png_res else None,
            png_retries=png_res.retries if png_res else 0)
        return FormatRender(result=res, raw=raw, pixel=px, files=files, png=png_res, fit=fr, seconds=secs)


# ---- 스레드·취소 ---------------------------------------------------------------------------

@dataclass
class RenderJob:
    doc: PromoDoc
    fmt: PromoFormat
    font: RenderFont
    source_sha256: str = ""
    variant_id: str | None = None
    group: str | None = None
    outputs: tuple[str, ...] = ("pdf", "png")
    kwargs: dict = field(default_factory=dict)


def render_formats(jobs: list[RenderJob], tmp: Path, *, cancel: threading.Event | None = None,
                   browser: BrowserInfo | None = None, settings: Settings | None = None,
                   on_done: Callable[[RenderJob, FormatRender], None] | None = None) -> list[FormatRender]:
    """스레드에서 부른다. 판형 사이마다 취소 깃발을 보고, 켜져 있으면 RenderCancelled로 끝난다.
    임시 폴더 tmp에만 쓴다(4-1 8번)."""
    cancel = cancel or threading.Event()
    out: list[FormatRender] = []
    if cancel.is_set():
        raise RenderCancelled()
    with Renderer(browser, cancel=cancel, settings=settings) as r:
        for job in jobs:
            r.check_cancel()
            fr = r.render_format(job.doc, job.fmt, job.font, tmp, source_sha256=job.source_sha256,
                                 variant_id=job.variant_id, group=job.group, outputs=job.outputs, **job.kwargs)
            out.append(fr)
            if on_done:
                on_done(job, fr)
    return out


async def run_cancellable(fn: Callable[..., Any], *args, cancel: threading.Event, **kwargs) -> Any:
    """`fn`을 스레드에서 돌린다. 작업이 취소되면 깃발을 켜고 **스레드가 끝날 때까지 기다린 뒤** 취소를 다시 올린다.

    그래서 태스크가 스레드보다 먼저 끝나지 않고, 그동안 작업 관리자는 같은 모듈을 busy로 본다(4-1 8번)."""
    fut = asyncio.ensure_future(asyncio.to_thread(fn, *args, **kwargs))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(fut)
            break
        except asyncio.CancelledError:
            if fut.done():
                raise
            cancelled = True
            cancel.set()
            continue
        except RenderCancelled:
            if cancelled:
                raise asyncio.CancelledError() from None
            raise
    if cancelled:
        raise asyncio.CancelledError()
    return result


async def commit_in_thread(fn: Callable[..., Any], *args, **kwargs) -> Any:
    """옮기기·meta 기록(취소 확인 뒤에 시작한 커밋)을 스레드에서 끝까지 돌린다(4-1 8번).

    기다리는 동안 작업이 취소되면 커밋이 끝난 뒤에 취소를 전한다 — 바로 전하면 부르는 쪽 임시 폴더(with·finally)가
    커밋 도중 지워져 exports/에 고아 파일이 남거나 출력이 반쯤 반영됐다(검토 2026-11-17)."""
    fut = asyncio.ensure_future(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(fut)
    except asyncio.CancelledError:
        while not fut.done():
            try:
                await asyncio.wait({fut})
            except asyncio.CancelledError:
                continue
        if not fut.cancelled():
            fut.exception()      # 커밋 오류는 취소 뒤라 알리지 않는다(기록만 막지 않음)
        raise


def temp_dir(prefix: str = "uou_promo_") -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix=prefix)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()
