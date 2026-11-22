"""쪽별 SVG(kordoc render) → A4 PDF(헤드리스 Chromium 인쇄). docs/stage2-design.md 5-2.

- Python Playwright의 동기 API를 쓴다. asyncio 루프 안에서는 부를 수 없으므로 작업 관리자는
  `asyncio.to_thread(svgs_to_pdf, …)`로 부른다.
- 브라우저: Playwright가 받은 Chromium(`playwright install chromium`)을 먼저 쓰고, 없으면 PC에 설치된
  Chrome·Edge 채널을 쓴다(다운로드하지 않는다). 셋 다 없으면 ExporterError.
- 한컴 글꼴은 재배포하지 않는다. 글꼴이 없으면 SVG에 적힌 대체 글꼴로 그려진다(5-2).
- 설정 > 글꼴에서 넣은 글꼴(<설정 폴더>/fonts, 피드백 1.6)은 글꼴 파일 안의 가족 이름으로 @font-face 선언한다.
  kordoc SVG는 HWPX의 원래 글꼴 이름(예: '함초롬바탕')을 font-family 맨 앞에 적으므로, 같은 이름의 글꼴을
  넣었으면 PC에 설치하지 않아도 그 파일로 그린다(printing/userfonts.py).
"""
from __future__ import annotations

import html
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.exporter.kordoc import ExporterError

A4_W_MM, A4_H_MM = 210, 297
_CHANNELS = ("chrome", "msedge")


@dataclass
class BrowserInfo:
    ok: bool
    how: str = ""              # 'playwright-chromium' | 'chrome' | 'msedge' | ''
    detail: str = ""           # 실행 파일 경로 또는 실패 이유
    playwright_version: str | None = None


def _playwright_version() -> str | None:
    try:
        from importlib.metadata import version
        return version("playwright")
    except Exception:
        return None


def _channel_executable(channel: str) -> str | None:
    """설치된 Chrome·Edge 실행 파일(있을 때만). Playwright 채널이 찾는 표준 위치."""
    cands: list[str] = []
    if channel == "chrome":
        cands = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            "/opt/google/chrome/chrome",
        ]
    elif channel == "msedge":
        cands = [
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            "/opt/microsoft/msedge/msedge",
        ]
    for c in cands:
        if c and Path(c).is_file():
            return c
    return None


def find_browser() -> BrowserInfo:
    """인쇄에 쓸 브라우저를 찾는다(실행하지 않는다)."""
    pv = _playwright_version()
    if pv is None:
        return BrowserInfo(ok=False, detail="Python playwright 패키지가 없습니다.")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            exe = p.chromium.executable_path
    except Exception as e:  # 루프 안 호출 등
        exe = ""
        err = str(e)
    else:
        err = ""
    if exe and Path(exe).is_file():
        return BrowserInfo(ok=True, how="playwright-chromium", detail=exe, playwright_version=pv)
    for ch in _CHANNELS:
        found = _channel_executable(ch)
        if found:
            return BrowserInfo(ok=True, how=ch, detail=found, playwright_version=pv)
    return BrowserInfo(
        ok=False, playwright_version=pv,
        detail=err or "Chromium이 없습니다. 설치 스크립트에서 'playwright install chromium'을 실행하세요.",
    )


def svg_pages_html(svgs: list[Path], title: str = "", font_css: str | None = None) -> str:
    """쪽별 SVG를 A4 한 쪽씩 쌓은 인쇄용 HTML.

    title은 <title>로 넣는다. Chromium은 이것을 PDF 문서 제목(/Title)으로 쓰고, 브라우저 PDF 보기 탭에
    그 제목이 뜬다. 비우면 임시 파일 이름('pages.html')이 제목이 되므로 늘 문서 이름을 넘긴다.
    font_css: 넣을 @font-face. None이면 설정 > 글꼴에서 넣은 글꼴을 모두 선언한다."""
    if font_css is None:
        from app.printing import userfonts
        font_css = userfonts.font_face_css()
    pages = []
    for f in svgs:
        svg = f.read_text(encoding="utf-8")
        svg = re.sub(r"<\?xml[^>]*\?>", "", svg)
        pages.append(f'<div class="pg">{svg}</div>')
    return (
        "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(_one_line(title) or '문서')}</title><style>" + font_css +
        f"@page{{size:{A4_W_MM}mm {A4_H_MM}mm;margin:0}}html,body{{margin:0;padding:0;background:#fff}}"
        f".pg{{width:{A4_W_MM}mm;height:{A4_H_MM}mm;overflow:hidden;page-break-after:always;break-after:page}}"
        ".pg:last-child{page-break-after:auto;break-after:auto}"
        f".pg>svg{{display:block;width:{A4_W_MM}mm;height:{A4_H_MM}mm}}"
        "</style></head><body>" + "\n".join(pages) + "</body></html>"
    )


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def svgs_to_pdf(svgs: list[Path], out_pdf: Path, *, browser: BrowserInfo | None = None,
                timeout_ms: int = 60_000, title: str = "") -> Path:
    """SVG 쪽들을 A4 PDF 하나로 인쇄한다. 동기 함수(이벤트 루프 밖 스레드에서 부를 것).
    title은 PDF 문서 제목(브라우저 탭 제목). 비우면 PDF 파일 이름 머리를 쓴다."""
    if not svgs:
        raise ExporterError("PDF로 찍을 쪽이 없습니다.")
    info = browser or find_browser()
    if not info.ok:
        raise ExporterError("PDF를 만들 브라우저가 없습니다: " + info.detail)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise ExporterError("Python playwright 패키지가 없습니다.") from e
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="uou_pdf_") as tmp:
        page_html = Path(tmp) / "pages.html"
        page_html.write_text(svg_pages_html(svgs, title or out_pdf.stem), encoding="utf-8")
        try:
            with sync_playwright() as p:
                kw = {} if info.how == "playwright-chromium" else {"channel": info.how}
                b = p.chromium.launch(**kw)
                try:
                    page = b.new_page()
                    page.goto(page_html.as_uri(), timeout=timeout_ms)
                    page.pdf(path=str(out_pdf), prefer_css_page_size=True, print_background=True)
                finally:
                    b.close()
        except ExporterError:
            raise
        except Exception as e:
            raise ExporterError(f"PDF 인쇄에 실패했습니다: {e}") from e
    if not out_pdf.is_file() or out_pdf.stat().st_size == 0:
        raise ExporterError("PDF 파일이 만들어지지 않았습니다.")
    return out_pdf


# ---- 시험·점검용: PDF 쪽 수와 크기(외부 의존 없이) ----------------------------------------

def pdf_page_boxes(pdf: Path) -> list[tuple[float, float]]:
    """PDF 쪽마다 MediaBox (너비, 높이) pt. Chromium PDF는 쪽 객체를 압축하지 않아 바로 읽힌다."""
    data = pdf.read_bytes().decode("latin-1")
    boxes = []
    for m in re.finditer(r"/Type\s*/Page(?!s)[\s\S]*?(?=endobj)", data):
        mb = re.search(r"/MediaBox\s*\[\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s*\]", m.group(0))
        if mb:
            x0, y0, x1, y1 = (float(v) for v in mb.groups())
            boxes.append((x1 - x0, y1 - y0))
    return boxes
