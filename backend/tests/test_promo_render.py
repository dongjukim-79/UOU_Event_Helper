"""4단계 렌더 엔진(app/promo/render.py·check.js) 통합 시험 — docs/stage4-design.md 4장, 9장 '측정'·'맞춤 고리'·
'PNG'·'PDF'·'렌더 차단'·'작업·취소'.

헤드리스 Chromium(2단계 find_browser)과 글꼴(fonts.resolve — 윤고딕 또는 앱 동봉 Pretendard)이 있어야 돈다.
없으면 건너뛴다(3단계 렌더 시험과 같은 규칙). 표본 문구는 모두 지어낸 값이다.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.contracts import PROMO_FORMATS, PromoFormat, Settings, frame_for
from app.exporter.pdf import find_browser
from app.promo import render as R

FX = Path(__file__).parent / "fixtures" / "promo"
REPO = Path(__file__).resolve().parents[2]
LOGO = REPO / "Claude_Design_MD_UOU" / "UOU_CI" / "svg" / "uou-signature-uou-horizontal.svg"
FALLBACK_LOGO = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 290 58"><rect width="58" height="58" fill="#00A663"/>'
                 b'<rect x="70" y="10" width="210" height="38" fill="#5C5B5C"/></svg>')


# ---- 준비 -----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def font() -> R.RenderFont:
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    from app.printing import fonts as pf
    try:
        return R.RenderFont.of(pf.resolve(Settings()))
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")


@pytest.fixture(scope="module")
def renderer(font):
    with R.Renderer(settings=Settings()) as r:
        yield r


def qr_svg(url: str = "https://forms.gle/AbCdEfGhIjKlMnOp1") -> str:
    import segno
    q = segno.make(url, error="m", boost_error=False)
    b = io.BytesIO()
    q.save(b, kind="svg", border=4, xmldecl=False, svgns=True, omitsize=True, light="#fff")
    return b.getvalue().decode()


def logo_files() -> dict:
    return {"assets/logo/sig.svg": LOGO if LOGO.is_file() else FALLBACK_LOGO}


def fill(content: str) -> str:
    return content.replace("{{QR}}", qr_svg()).replace("{{LOGO}}", '<img src="assets/logo/sig.svg" alt="">')


def normal_doc(module: str = "poster") -> R.PromoDoc:
    return R.PromoDoc(content=fill((FX / "normal_a4.html").read_text(encoding="utf-8")), module=module,
                      files=logo_files())


def fmt_mm(id: str, w: float, h: float, *, safe: float, min_pt: float, qr_min: float, pdf_scale: float = 1.0,
           keepout=()) -> PromoFormat:
    return PromoFormat(id=id, label=id, w=w, h=h, unit="mm", frame=frame_for(w, h), final=False, safe=safe,
                       min_pt=min_pt, qr_min=qr_min, pdf_scale=pdf_scale, keepout=list(keepout))


BANNER = fmt_mm("banner_5000x900", 5000, 900, safe=70, min_pt=120, qr_min=300, pdf_scale=0.1)
XBANNER = fmt_mm("xbanner_600x1800", 600, 1800, safe=30, min_pt=36, qr_min=100,
                 keepout=[(0, 0, 60, 60), (540, 0, 60, 60), (0, 1740, 60, 60), (540, 1740, 60, 60)])
LAMP = fmt_mm("lamp_700x1500", 700, 1500, safe=30, min_pt=36, qr_min=100)
STAND = fmt_mm("stand_3600x1800", 3600, 1800, safe=30, min_pt=36, qr_min=100)


def by_where(issues) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for i in issues:
        out.setdefault(i.where, set()).add(i.check)
    return out


def serious(issues) -> list:
    from app.checks.promo import ISSUE_RULES
    return [i for i in issues if ISSUE_RULES.get(i.check, ("", "정보", ""))[1] in ("오류", "주의")]


# ---- 결함 18종 ------------------------------------------------------------------------------------

def test_defects_18_caught_at_least_16(renderer, font):
    spec = json.loads((FX / "defects.json").read_text(encoding="utf-8"))["defects"]
    doc = R.PromoDoc(content=(FX / "defects_a4.html").read_text(encoding="utf-8"))
    fr = renderer.render_format(doc, PROMO_FORMATS["a4_p"], font, Path("."), fit=False, outputs=(), slots=["date"])
    got = by_where(fr.result.issues)
    caught, missed = [], []
    for d in spec:
        role = d["role"]
        checks = set()
        for w, cs in got.items():
            if w == role or w.startswith(role + "/") or w.endswith("/" + role):
                checks |= cs
        (caught if checks & set(d["expect"]) else missed).append(d["id"])
    # 설계 4-2: DOM·CDP 15 + 화소 대비(D6·D16) → 17. 끝까지 놓치는 것은 ::after 글(D11)
    assert len(caught) >= 16, (caught, missed)
    assert missed == ["D11"]
    assert {"contrast_pixel"} <= got["d6"] and {"contrast_pixel"} <= got["d16"]     # canvas 화소 읽기로
    assert "glyph_fallback" in got["d15"]                                         # CDP 글꼴
    assert "pseudo_text" in got["d11"]                                             # 경고(정보)만
    assert any(f.startswith("Apple Color Emoji") or "Emoji" in f for f in fr.result.fonts) or \
        any(v for k, v in fr.result.fonts.items() if k not in ("YDYGO 135", "YDYGO 165", "Pretendard"))


def test_normal_poster_has_no_false_positives(renderer, font):
    for fid in ("a4_p", "a3_p"):
        fr = renderer.render_format(normal_doc(), PROMO_FORMATS[fid], font, Path("."), outputs=())
        assert serious(fr.result.issues) == [], (fid, fr.result.issues)
        assert fr.fit.steps == 0 and fr.result.fs_scale == 1.0
        assert fr.result.blocked_requests == 0
        assert fr.pixel and min(p["ratio"] for p in fr.pixel) >= 3.0      # 흰 글 6.63, 노랑 큰 글 3.3(큰 글 기준 3.0)


def test_result_has_no_text_content(renderer, font):
    fr = renderer.render_format(normal_doc(), PROMO_FORMATS["a4_p"], font, Path("."), outputs=(), fit=False)
    blob = json.dumps(fr.raw, ensure_ascii=False) + fr.result.model_dump_json()
    for text in ("생성형", "사례 공유회", "가상관", "교직원", "신청하세요"):
        assert text not in blob


# ---- 싣기·CSP·차단 -------------------------------------------------------------------------------

def test_csp_blocks_page_scripts_but_evaluate_runs(renderer, font):
    doc = normal_doc()
    doc.content += '<script>document.title = "RAN"; window.__ran = 1;</script>'
    op = renderer.open(doc, PROMO_FORMATS["a4_p"], font)
    try:
        assert op.page.title() != "RAN"
        assert op.page.evaluate("() => window.__ran === undefined && typeof window.__check") == "function"
        csp = op.page.evaluate("() => document.querySelector('meta[http-equiv=Content-Security-Policy]').content")
        assert "script-src 'none'" in csp
        assert all(f["status"] == "loaded" for f in op.faces)
    finally:
        op.close()


def test_external_requests_blocked_and_counted(renderer, font):
    doc = normal_doc()
    doc.content = ('<style>@import url("https://example.com/c.css");</style>'
                   '<style>.ext{width:10px;height:10px;background:url(https://example.com/b.png)}</style>'
                   + doc.content.replace(
                       "</main>", '<img src="https://example.com/a.png" width="5" height="5">'
                                  '<link rel="stylesheet" href="https://example.com/x.css"><div class="ext"></div></main>'))
    op = renderer.open(doc, PROMO_FORMATS["a4_p"], font)
    try:
        op.page.wait_for_timeout(200)
        assert op.blocked_requests == 4                          # 넣은 수 = 막은 수
        loaded = op.page.evaluate("() => { const i = document.querySelector('[data-slot=logo] img'); return i.complete && i.naturalWidth > 0; }")
        assert loaded                                            # route 자원(로고)은 공급
    finally:
        op.close()


def test_missing_font_file_is_render_error(renderer, font, tmp_path):
    bad = tmp_path / "broken.ttf"
    bad.write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 64)
    with pytest.raises(R.RenderError):
        renderer.open(normal_doc(), PROMO_FORMATS["a4_p"], R.RenderFont(faces=[(bad, 400)], sha256="x"))


def test_animation_is_off_in_shell(renderer, font):
    doc = normal_doc()
    doc.content = doc.content.replace("</style>", "@keyframes fade{from{opacity:0}to{opacity:1}}"
                                                  "[data-role=title]{opacity:1;animation:fade 30s}</style>", 1)
    op = renderer.open(doc, PROMO_FORMATS["a4_p"], font)
    try:
        assert op.page.evaluate("() => getComputedStyle(document.querySelector('[data-role=title]')).animationName") == "none"
    finally:
        op.close()


# ---- 맞춤 고리 ---------------------------------------------------------------------------------

FRAME_CSS = {
    "portrait": "main{display:flex;flex-direction:column;gap:var(--sp-3)}.bottom{margin-top:auto;display:flex;"
                "justify-content:space-between;align-items:flex-end;gap:var(--sp-4)}",
    "tall": "main{display:flex;flex-direction:column;gap:var(--sp-4);text-align:center;align-items:center}"
            ".bottom{margin-top:auto;display:flex;flex-direction:column;align-items:center;gap:var(--sp-3)}",
    "landscape": "main{display:grid;grid-template-columns:1fr auto;grid-template-rows:auto 1fr auto;"
                 "column-gap:var(--sp-6);grid-template-areas:'logo qr' 'head qr' 'facts qr'}"
                 ".brand{grid-area:logo}.head{grid-area:head;align-self:center}.facts{grid-area:facts}"
                 ".bottom{display:contents}.qrbox{grid-area:qr;align-self:end}",
    "strip": "main{display:grid;grid-template-columns:auto 1fr auto;column-gap:var(--sp-6);align-items:center;"
             "grid-template-rows:auto auto;grid-template-areas:'logo head qr' 'logo facts qr'}"
             ".brand{grid-area:logo}.head{grid-area:head;text-align:center;align-self:end}"
             ".facts{grid-area:facts;display:flex;justify-content:center;gap:var(--sp-4);align-self:start}"
             ".bottom{display:contents}.qrbox{grid-area:qr}.title{white-space:nowrap}",
}
QR_U = {"portrait": 20, "tall": 26, "landscape": 26, "strip": 60}


def seven_slot(fmt: PromoFormat, title: str = "가상 행사 AI 혁신 성과 공유회") -> R.PromoDoc:
    frame = fmt.frame
    qr_u = 42 if fmt.unit == "px" else QR_U[frame]
    css = (":root{--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:band}"
           "main[data-role=poster]{background:var(--t-bg);color:var(--t-fg);padding:calc(var(--safe) + var(--sp-2))}"
           ".title{font-size:var(--fs-hero);font-weight:var(--w-bold);line-height:1.15;margin:0;letter-spacing:-0.03em}"
           ".subtitle{font-size:var(--fs-lead);margin:0}.facts{font-size:var(--fs-body);line-height:1.6}"
           "[data-slot=logo]{height:calc(7 * var(--u));background:var(--c-canvas)}"
           "[data-slot=logo] img{height:100%;width:auto;display:block}"
           f"[data-slot=qr]{{width:calc({qr_u} * var(--u));background:var(--c-canvas)}}"
           "[data-slot=qr] svg{display:block;width:100%;height:auto}.qrcap{font-size:var(--fs-caption);text-align:center}"
           + FRAME_CSS[frame])
    body = (f'<main data-role="poster"><div class="brand"><div data-slot="logo">{{{{LOGO}}}}</div></div>'
            f'<div class="head"><h1 class="title" data-role="title">{title}</h1>'
            '<p class="subtitle" data-role="subtitle">교직원·학생이 함께 만드는 사례 발표</p></div>'
            '<div class="bottom"><div class="facts" data-role="facts">'
            '<div><span class="fact" data-fact="일시">2026. 12. 3.(목) 14:00</span></div>'
            '<div><span class="fact" data-fact="장소">가상관 1층 강당</span></div>'
            '<div data-role="host"><span class="fact" data-fact="주최">주최 가상행정팀</span></div></div>'
            '<div class="qrbox"><div data-slot="qr">{{QR}}</div><div class="qrcap" data-role="cta">참가 신청</div></div>'
            "</div></main>")
    return R.PromoDoc(content=fill(f"<style>{css}</style>{body}"), module="poster", files=logo_files())


TEN = [PROMO_FORMATS[k] for k in ("a4_p", "a4_l", "a3_p", "a3_l", "w16x9", "t9x16")] + [BANNER, XBANNER, LAMP, STAND]


@pytest.mark.parametrize("fmt", TEN, ids=[f.id for f in TEN])
def test_fit_loop_passes_ten_formats(renderer, font, fmt):
    op = renderer.open(seven_slot(fmt), fmt, font)
    try:
        opts = R.check_opts(fmt, renderer.settings)
        fr = renderer.fit_loop(op, opts)
        assert fr.ok and fr.reason == "pass", (fmt.id, fr.history, fr.raw["issues"])
        assert fr.steps <= R.FIT_MAX_STEPS
        assert op.page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--fs-scale').trim()") \
            == str(fr.fs_scale if fr.steps else 1)
    finally:
        op.close()


def test_fit_loop_shrinks_ai_css_through_fs_scale_only(renderer, font):
    doc = normal_doc()
    doc.content = doc.content.replace("생성형 <span data-em>AI</span> 활용<br>사례 공유회",
                                      "생성형 <span data-em>AI</span> 활용 사례를 부서마다 모아 함께 나누는 아주 긴 제목 공유회 " * 3)
    fmt = PROMO_FORMATS["a4_p"]
    op = renderer.open(doc, fmt, font)
    try:
        before = op.page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('[data-role=title]')).fontSize)")
        fr = renderer.fit_loop(op, R.check_opts(fmt))
        after = op.page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('[data-role=title]')).fontSize)")
        assert fr.ok and 1 <= fr.steps <= R.FIT_MAX_STEPS
        assert fr.fs_scale == pytest.approx(R.FIT_STEP ** fr.steps, abs=1e-3)
        assert after == pytest.approx(before * fr.fs_scale, rel=0.02)
    finally:
        op.close()


def test_fit_loop_gives_up_with_overflow_error(renderer, font, tmp_path):
    doc = normal_doc()
    doc.content = doc.content.replace(
        '<p data-role="cta">아래 QR로 신청하세요</p>',
        '<p data-role="cta" style="white-space:nowrap;font-size:var(--fs-display)">'
        + "줄바꿈 없이 아주 길게 이어지는 안내 문구가 판을 넘어갑니다 " * 3 + "</p>")
    fmt = PROMO_FORMATS["a4_p"]
    fr = renderer.render_format(doc, fmt, font, tmp_path, outputs=(), pixel=False)
    assert not fr.fit.ok and fr.fit.reason in ("floor", "stalled", "max_steps")
    assert fr.fit.steps <= R.FIT_MAX_STEPS and fr.result.fs_scale >= 0.5 - 1e-6
    assert "fit_failed" in {i.check for i in fr.result.issues}
    from app.checks.promo import issue_findings
    assert ("오류", "넘침") in {(f.level, f.kind) for f in issue_findings(fr.result.issues, fmt)}


# ---- 화소 ------------------------------------------------------------------------------------

def test_pixel_screenshot_stays_under_cap_for_banner(renderer, font):
    W, H = R.css_size(BANNER)
    cap = renderer.settings.promo.png_max_pixels
    op = renderer.open(seven_slot(BANNER), BANNER, font, dsf=min(2.0, (cap / (W * H)) ** 0.5))
    try:
        assert round(W * op.dsf) * round(H * op.dsf) <= cap * 1.001
        raw = renderer.check(op, R.check_opts(BANNER))
        t = time.perf_counter()
        px = renderer.pixel_contrast(op, raw)
        assert px and time.perf_counter() - t < 20
    finally:
        op.close()


def _bands_painted(renderer, png: bytes) -> dict:
    res = renderer.bands(png, None)["main"]
    for band in (res["bottom"], res["right"]):
        assert band[3] > 250 and min(band[:3]) < 200, res      # 초록 바탕이 끝까지 칠해짐(흰색·투명 아님)
    return res


def test_png_a3_300dpi_real_content_painted_to_last_row(renderer, font, tmp_path):
    fmt = PROMO_FORMATS["a3_p"]
    res = renderer.png(normal_doc(), fmt, font, tmp_path / "a3.png", dpi=300)
    assert not res.capped and res.dpi == 300 and res.width * res.height <= 18_000_000
    assert res.retries == 0 and not res.blank
    _bands_painted(renderer, res.path.read_bytes())


def test_png_cap_lowers_xbanner_dpi(renderer, font, tmp_path):
    res = renderer.png(seven_slot(XBANNER), XBANNER, font, tmp_path / "xb.png", dpi=300)
    assert res.capped and res.width * res.height <= 18_000_000 and 95 <= res.dpi <= 110
    _bands_painted(renderer, res.path.read_bytes())


def test_blank_detector_on_bands():
    green = [0, 87, 48.6, 255]
    white = [255, 255, 255, 255]
    assert R.bands_blank({"main": {"bottom": white, "right": green}, "sample": {"bottom": green, "right": green}})
    assert not R.bands_blank({"main": {"bottom": green, "right": green}, "sample": {"bottom": green, "right": green}})
    # 원래 흰 바탕인 판은 빈 결과로 보지 않는다
    assert not R.bands_blank({"main": {"bottom": white, "right": white}, "sample": {"bottom": white, "right": white}})
    assert not R.bands_blank({"main": {"bottom": white, "right": white}, "sample": None})


# ---- PDF -----------------------------------------------------------------------------------------

def _need(tool: str) -> str:
    p = shutil.which(tool)
    if not p:
        pytest.skip(f"{tool} 없음")
    return p


def _pdfinfo(path: Path) -> tuple[int, float, float]:
    out = subprocess.run([_need("pdfinfo"), str(path)], capture_output=True, text=True, check=True).stdout
    pages = int(re.search(r"Pages:\s+(\d+)", out).group(1))
    w, h = map(float, re.search(r"Page size:\s+([\d.]+) x ([\d.]+)", out).groups())
    return pages, w, h


def _text_box(path: Path) -> tuple[float, float, float]:
    """pdftotext -bbox: (쪽 폭, 글 상자 왼쪽, 오른쪽)."""
    out = subprocess.run([_need("pdftotext"), "-bbox", str(path), "-"], capture_output=True, text=True, check=True).stdout
    pw = float(re.search(r'<page width="([\d.]+)"', out).group(1))
    xs = [(float(a), float(b)) for a, b in re.findall(r'<word xMin="([\d.]+)" yMin="[\d.]+" xMax="([\d.]+)"', out)]
    return pw, min(x[0] for x in xs), max(x[1] for x in xs)


def test_pdf_a4_size_one_page(renderer, font, tmp_path):
    fmt = PROMO_FORMATS["a4_p"]
    op = renderer.open(normal_doc(), fmt, font)
    try:
        out = renderer.pdf(op, tmp_path / "a4.pdf")
    finally:
        op.close()
    pages, w, h = _pdfinfo(out)
    mm = 25.4 / 72
    assert pages == 1 and abs(w * mm - 210) <= 0.3 and abs(h * mm - 297) <= 0.3


SCALE_DOC = ('<style>main[data-role=poster]{background:#006B3C}.t{position:absolute;left:5%;top:20%;'
             'font-size:calc(30 * var(--u));color:#fff;white-space:nowrap;line-height:1}</style>'
             '<main data-role="poster"><div class="t" data-role="title">가상 행사 AI 공유회</div></main>')


def test_pdf_banner_one_tenth_scale_shell(renderer, font, tmp_path):
    doc = R.PromoDoc(content=SCALE_DOC, module="banner")
    op = renderer.open(doc, BANNER, font)
    try:
        dom = op.page.evaluate("() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('.t'));"
                               " const b = r.getBoundingClientRect(); return [b.left / innerWidth, b.right / innerWidth]; }")
        good = renderer.pdf(op, tmp_path / "good.pdf")                       # 1/10 @page 껍데기 + scale 0.1
        wrong1 = renderer.pdf(op, tmp_path / "full.pdf", variant="full_pref")
        wrong2 = renderer.pdf(op, tmp_path / "wh.pdf", variant="wh")
        assert op.page.evaluate("() => document.getElementById('ueh-page').textContent") == R.page_rule(BANNER)
    finally:
        op.close()
    pages, w, h = _pdfinfo(good)
    mm = 25.4 / 72
    assert pages == 1 and abs(w * mm - 500) <= 0.3 and abs(h * mm - 90) <= 0.3
    pw, l, r = _text_box(good)
    assert l / pw == pytest.approx(dom[0], abs=0.01) and r / pw == pytest.approx(dom[1], abs=0.02)
    # 틀린 두 껍데기(4-5 표): 실치수 쪽에 1/10 글 / 맞는 쪽 크기에 1/100 글
    _, w1, _ = _pdfinfo(wrong1)
    pw1, l1, r1 = _text_box(wrong1)
    assert w1 * mm > 4000 and (r1 - l1) / pw1 < (r - l) / pw * 0.2
    _, w2, _ = _pdfinfo(wrong2)
    pw2, l2, r2 = _text_box(wrong2)
    assert abs(w2 * mm - 500) <= 0.5 and (r2 - l2) / pw2 < (r - l) / pw * 0.2


def test_pdf_xbanner_is_one_to_one(renderer, font, tmp_path):
    op = renderer.open(seven_slot(XBANNER), XBANNER, font)
    try:
        out = renderer.pdf(op, tmp_path / "xb.pdf")
    finally:
        op.close()
    pages, w, h = _pdfinfo(out)
    mm = 25.4 / 72
    assert pages == 1 and abs(w * mm - 600) <= 0.3 and abs(h * mm - 1800) <= 0.3


def test_pdf_font_is_embedded_not_type3(renderer, font, tmp_path):
    op = renderer.open(normal_doc(), PROMO_FORMATS["a4_p"], font)
    try:
        out = renderer.pdf(op, tmp_path / "f.pdf")
    finally:
        op.close()
    rep = subprocess.run([_need("pdffonts"), str(out)], capture_output=True, text=True, check=True).stdout
    lines = [ln for ln in rep.splitlines()[2:] if ln.strip()]
    assert lines and all("Type 3" not in ln for ln in lines), rep
    assert any("CID TrueType" in ln for ln in lines)


# ---- 판형 하나 전체·글꼴별 --------------------------------------------------------------------------

def test_render_format_writes_only_temp_files(renderer, font, tmp_path):
    fr = renderer.render_format(normal_doc(), PROMO_FORMATS["a4_p"], font, tmp_path, source_sha256="abc",
                                thumb_long_side=480)
    assert set(fr.files) == {"pdf", "png", "thumb"} and all(p.parent == tmp_path for p in fr.files.values())
    assert fr.result.format_id == "a4_p" and fr.result.font_sha256 == font.sha256 and fr.result.source_sha256 == "abc"
    assert fr.result.png_dpi == 300 and fr.result.fonts and fr.result.frame == "portrait"


def test_fonts_for_outputs_vendor_setting(font):
    s = Settings()
    assert [f.sha256 for f in R.fonts_for_outputs(s)] == [font.sha256]          # 질문 10 (b): 하나
    s2 = Settings.model_validate({"promo": {"vendor_font": "pretendard"}})
    got = R.fonts_for_outputs(s2)
    assert got[0].sha256 == font.sha256 and len(got) in (1, 2)


def test_fonts_for_outputs_uses_resolve_vendor(monkeypatch, tmp_path):
    """연결 정리(실측 갈래): 앱 밖 글꼴은 printing.fonts.resolve_vendor가 정한다 — 해시가 다르면 둘째로 붙는다."""
    from types import SimpleNamespace

    from app.printing import fonts as pfonts
    a, b = tmp_path / "a.ttf", tmp_path / "b.ttf"
    a.write_bytes(b"a")
    b.write_bytes(b"b")
    app_choice = SimpleNamespace(faces=[(a, 400)], sha256="app", label="앱", kind="brand")
    vendor_choice = SimpleNamespace(faces=[(b, 400)], sha256="vendor", label="업체", kind="pretendard")
    calls = []
    monkeypatch.setattr(pfonts, "resolve", lambda s, **kw: app_choice)
    monkeypatch.setattr(pfonts, "resolve_vendor", lambda s: calls.append(s) or vendor_choice)
    got = R.fonts_for_outputs(Settings())
    assert calls and [f.sha256 for f in got] == ["app", "vendor"] and got[1].kind == "pretendard"
    monkeypatch.setattr(pfonts, "resolve_vendor", lambda s: app_choice)
    assert [f.sha256 for f in R.fonts_for_outputs(Settings())] == ["app"]




def test_shell_theme_default_is_light_pair_and_ai_root_overrides(renderer, font):
    bare = R.PromoDoc(content='<main data-role="poster"><h1 data-role="title">가상 행사</h1></main>')
    op = renderer.open(bare, PROMO_FORMATS["a4_p"], font)
    try:
        assert op.page.evaluate("() => getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"
        assert op.page.evaluate("() => getComputedStyle(document.body).color") == "rgb(26, 26, 26)"
    finally:
        op.close()
    op = renderer.open(normal_doc(), PROMO_FORMATS["a4_p"], font)
    try:
        assert op.page.evaluate("() => getComputedStyle(document.querySelector('main')).backgroundColor") == "rgb(0, 107, 60)"
        # 껍데기 규칙은 특이도 0이라 시안의 main{display:…}가 이긴다
        assert op.page.evaluate("() => getComputedStyle(document.querySelector('main')).display") == "flex"
    finally:
        op.close()
