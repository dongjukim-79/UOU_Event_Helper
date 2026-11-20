"""HTML → PDF(헤드리스 Chromium). docs/stage3-design.md 5장 `html_to_pdf`.

1. HTML을 임시 폴더의 파일로 쓰고 `page.goto(file URI)`로 연다. `set_content`(about:blank)에서는
   @font-face의 file:// 글꼴이 로드되지 않는다(검토 실측).
2. 선언된 모든 FontFace를 `load()`하고 `document.fonts.ready`를 기다린 뒤, 하나라도 `loaded`가 아니면
   PrintError로 끝낸다(대체 글꼴로 조용히 인쇄하지 않는다).
3. 그 뒤에 글자 맞춤(`evaluate`, 보통 window.__fit())을 부르고 결과를 PrintResult.fit에 담는다.
4. `page.pdf(prefer_css_page_size=True, print_background=True)`. 쪽 크기는 HTML @page가 정한다.

동기 함수다(Playwright 동기 API). 작업 관리자는 `asyncio.to_thread`로 부른다. 브라우저 찾기는 2단계
`exporter.pdf.find_browser`(Playwright Chromium → Chrome → Edge)를 그대로 쓴다.

구현 차이(2026-11-16): 2단계 `svgs_to_pdf`는 이 함수 위로 옮기지 않았다(인쇄 갈래 소유 밖, 기존 호출 그대로).

5단계(docs/stage5-design.md R16, 1-3 '서명부 출력'): 렌더 동안 `page.route`로 앱 자원(file:·data:·about:) 밖 요청을
모두 abort하고 그 수를 PrintJob.blocked에 센다(4단계 promo/render.py 본보기). 학외 사람이 쓴 값(전자서명 응답 등)이
HTML에 들어가도 헤드리스 브라우저가 바깥 주소를 부르지 않는다.
"""
from __future__ import annotations

import html as html_mod
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.contracts import PrintResult
from app.exporter.pdf import BrowserInfo, find_browser
from app.llm.base import ProviderError


class PrintError(ProviderError, RuntimeError):
    """인쇄 실패. 메시지는 화면에 그대로 보여 줄 한국어.

    작업 관리자는 ProviderError의 문구를 그대로 작업 오류로 보인다(일반 예외처럼 'PrintError: …' 클래스 이름이
    붙지 않게)."""


@dataclass
class PrintJob:
    html: str
    out_pdf: Path
    title: str
    evaluate: str | None = None
    require_fonts: bool = True        # @font-face가 하나도 없으면 오류(인쇄 산출물은 글꼴을 늘 선언한다)
    blocked: int = 0                  # 렌더 중 막은 바깥 요청 수(앱이 씀, R16)


# 렌더 중 허용하는 주소: 임시 HTML·글꼴 파일(file:), 검증한 그림(data:), 빈 문서(about:). 나머지는 abort(R16)
ALLOWED_SCHEMES = ("file:", "data:", "about:")


def allowed_url(url: str) -> bool:
    return (url or "").lower().startswith(ALLOWED_SCHEMES)


_FONTS_JS = """async () => {
  const faces = [...document.fonts];
  const errs = await Promise.all(faces.map(f => f.load().then(() => null, e => String(e && e.message || e))));
  await document.fonts.ready;
  return faces.map((f, i) => ({family: f.family.replace(/^["']|["']$/g, ''), weight: String(f.weight),
                               status: f.status, error: errs[i]}));
}"""


def _with_title(doc: str, title: str) -> str:
    t = "<title>" + html_mod.escape(re.sub(r"\s+", " ", title or "").strip() or "문서") + "</title>"
    if re.search(r"<title>.*?</title>", doc, flags=re.S):
        return re.sub(r"<title>.*?</title>", lambda _: t, doc, count=1, flags=re.S)
    return re.sub(r"<head([^>]*)>", lambda m: f"<head{m.group(1)}>{t}", doc, count=1)


def _launch(p, info: BrowserInfo):
    kw = {} if info.how == "playwright-chromium" else {"channel": info.how}
    return p.chromium.launch(**kw)


_MM_PX = 96 / 25.4
_PAGE_RE = re.compile(r"@page\s*\{[^{}]*?size\s*:\s*([\d.]+)mm\s+([\d.]+)mm\s*;(?:[^{}]*?margin\s*:\s*([^;{}]+);)?")


def page_box_px(doc: str) -> tuple[int, int] | None:
    """HTML의 첫 @page에서 인쇄 본문 상자(쪽 크기 - 여백)를 CSS px로. 못 읽으면 None.

    글자 맞춤(window.__fit)은 화면 배치에서 잰다. 화면 폭(기본 1280px)과 인쇄 본문 폭(A4 세로 약 700px)이 다르면
    %로 너비를 잡는 칸(서명부 표)은 넘치지 않는다고 판단해 줄이지 않고, PDF에서는 잘린다. 그래서 맞춤 전에
    화면 폭을 인쇄 본문 폭에 맞춘다."""
    m = _PAGE_RE.search(doc or "")
    if not m:
        return None
    w, h = float(m.group(1)), float(m.group(2))
    margins = [0.0, 0.0, 0.0, 0.0]
    if m.group(3):
        vals = [float(x) for x in re.findall(r"([\d.]+)mm", m.group(3))]
        if len(vals) == 1:
            margins = vals * 4
        elif len(vals) == 2:
            margins = [vals[0], vals[1], vals[0], vals[1]]
        elif len(vals) == 3:
            margins = [vals[0], vals[1], vals[2], vals[1]]
        elif len(vals) >= 4:
            margins = vals[:4]
    cw = (w - margins[1] - margins[3]) * _MM_PX
    ch = (h - margins[0] - margins[2]) * _MM_PX
    if cw < 50 or ch < 50:
        return None
    return int(cw), int(ch)


def _render_one(page, job: PrintJob, tmp: Path, timeout_ms: int) -> PrintResult:
    src = tmp / f"page-{uuid.uuid4().hex}.html"
    src.write_text(_with_title(job.html, job.title), encoding="utf-8")
    box = page_box_px(job.html)
    if box is not None:
        page.set_viewport_size({"width": box[0], "height": box[1]})
    try:
        page.emulate_media(media="print")       # 맞춤을 인쇄 매체 규칙(@media print)으로 잰다
    except Exception:   # noqa: BLE001 — 옛 브라우저에서 못 해도 인쇄는 한다
        pass

    def guard(route) -> None:
        if allowed_url(route.request.url):
            route.continue_()
            return
        job.blocked += 1
        route.abort()

    page.route("**/*", guard)
    try:
        return _render_page(page, job, src, timeout_ms)
    finally:
        try:
            page.unroute("**/*", guard)
        except Exception:   # noqa: BLE001 — 페이지가 이미 닫힘
            pass


def _render_page(page, job: PrintJob, src: Path, timeout_ms: int) -> PrintResult:
    page.goto(src.as_uri(), timeout=timeout_ms)
    faces = page.evaluate(_FONTS_JS)
    bad = [f for f in faces if f.get("status") != "loaded"]
    if bad:
        what = ", ".join(f"{f['family']} {f['weight']}" for f in bad[:3])
        raise PrintError(f"글꼴을 불러오지 못했습니다: {what}. 글꼴 파일이 옮겨졌거나 손상됐는지 확인하세요.")
    if job.require_fonts and not faces:
        raise PrintError("인쇄 글꼴이 선언되지 않았습니다(@font-face 없음).")
    fit: list[dict] = []
    if job.evaluate:
        got = page.evaluate(job.evaluate)
        fit = [dict(x) for x in got] if isinstance(got, list) else []
    job.out_pdf.parent.mkdir(parents=True, exist_ok=True)
    part = job.out_pdf.with_name(f".{job.out_pdf.name}.{uuid.uuid4().hex}.part")
    try:
        page.pdf(path=str(part), prefer_css_page_size=True, print_background=True)
        if not part.is_file() or part.stat().st_size == 0:
            raise PrintError("PDF 파일이 만들어지지 않았습니다.")
        os.replace(part, job.out_pdf)
    finally:
        part.unlink(missing_ok=True)
    fonts = list(dict.fromkeys(f"{f['family']} {f['weight']}" for f in faces))
    return PrintResult(pdf=str(job.out_pdf), fit=fit, fonts=fonts)


def render_many(jobs: list[PrintJob], *, browser: BrowserInfo | None = None,
                timeout_ms: int = 60_000) -> list[PrintResult]:
    """브라우저 하나로 여러 PDF를 찍는다. 하나라도 실패하면 PrintError(이미 찍은 파일은 그대로 둔다 —
    부르는 쪽이 임시 폴더에 찍고 다 된 뒤에 옮긴다)."""
    if not jobs:
        return []
    info = browser or find_browser()
    if not info.ok:
        raise PrintError("PDF를 만들 브라우저가 없습니다: " + info.detail)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise PrintError("Python playwright 패키지가 없습니다.") from e
    out: list[PrintResult] = []
    with tempfile.TemporaryDirectory(prefix="uou_print_") as tmp:
        try:
            with sync_playwright() as p:
                b = _launch(p, info)
                try:
                    page = b.new_page()
                    for job in jobs:
                        out.append(_render_one(page, job, Path(tmp), timeout_ms))
                finally:
                    b.close()
        except PrintError:
            raise
        except Exception as e:   # noqa: BLE001 — Playwright 오류를 화면용 문구로
            raise PrintError(f"PDF 인쇄에 실패했습니다: {e}") from e
    return out


def html_to_pdf(html: str, out_pdf: Path, *, title: str, assets_dir: Path | None = None,
                evaluate: str | None = None, browser: BrowserInfo | None = None,
                timeout_ms: int = 60_000, require_fonts: bool = True) -> PrintResult:
    """HTML 한 장 → PDF. assets_dir는 계약상 받지만 글꼴·그림은 HTML 안에서 file:// URI로 가리킨다
    (임시 파일 위치가 매번 달라 상대 경로를 쓰지 않는다)."""
    del assets_dir
    (res,) = render_many([PrintJob(html=html, out_pdf=Path(out_pdf), title=title, evaluate=evaluate,
                                   require_fonts=require_fonts)], browser=browser, timeout_ms=timeout_ms)
    return res


def timed_render(jobs: list[PrintJob], **kw) -> tuple[list[PrintResult], float]:
    """시험·실측용: (결과, 걸린 초)."""
    t = time.perf_counter()
    res = render_many(jobs, **kw)
    return res, time.perf_counter() - t
