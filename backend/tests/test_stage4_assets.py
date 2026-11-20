"""4단계 자산(S) 갈래 시험 — 판형 표·시그니처 고르기·모집 QR·판형 틀 4종(docs/stage4-design.md 2-3·2-4·2-7, 9장).

지어낸 값만 쓴다(가상NN, 052-000-0000, forms.gle 자리표시 주소). 렌더 시험은 브라우저가 없으면 건너뛴다.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.contracts import BANNER_PRESETS, PROMO_FORMATS, BannerItem, PromoSettings, PromoSignature, frame_for
from app.promo import formats as pf
from app.promo import qr as pq
from app.promo import signature as sg
from app.promo import templates as tpl
from app.promo.templates import blocks as tb

SHORT_URL = "https://forms.gle/AbCdEfGh1234567"
LONG_URL = ("https://docs.google.com/forms/d/e/1FAIpQLSc_EXAMPLE_PLACEHOLDER_0123456789abcdefghijk/"
            "viewform?usp=sf_link")


# =============================================================================
# 판형 표(PROMO_FORMATS + 현수막·배너) — 틀 배정
# =============================================================================

@pytest.mark.parametrize("w,h,frame", [
    (100, 100, "portrait"),          # 정사각은 세로(portrait)
    (100, 159.9, "portrait"),
    (100, 160, "tall"),              # r = 1.6은 tall(경계값은 위쪽 구간)
    (210, 297, "portrait"), (297, 420, "portrait"), (1080, 1920, "tall"),
    (600, 1800, "tall"), (500, 1500, "tall"), (700, 1500, "tall"), (700, 4000, "tall"), (900, 5000, "tall"),
    (100.1, 100, "landscape"), (299.9, 100, "landscape"),
    (300, 100, "strip"),             # r = 3.0은 strip
    (297, 210, "landscape"), (1920, 1080, "landscape"), (1200, 700, "landscape"), (3600, 1800, "landscape"),
    (2500, 1000, "landscape"),
    (4000, 700, "strip"), (5000, 700, "strip"), (5000, 900, "strip"), (6000, 900, "strip"),
])
def test_frame_assignment_boundaries(w, h, frame):
    assert frame_for(w, h) == frame
    # 틀 CSS가 정확히 하나 있다
    assert f"main.ft-{frame}" in tpl.frame_css(frame)


def test_every_preset_and_app_format_gets_exactly_one_frame():
    seen = {}
    for f in list(PROMO_FORMATS.values()) + list(pf.preset_formats().values()):
        frames = [fr for fr in tpl.FRAMES if tpl.frame_of(f) == fr]
        assert len(frames) == 1 and frames[0] == f.frame
        seen[f.id] = f.frame
    assert seen["a4_l"] == "landscape" and seen["a3_l"] == "landscape"
    assert seen["bn_5000x900"] == "strip" and seen["bn_600x1800"] == "tall" and seen["bn_3600x1800"] == "landscape"
    assert len(pf.preset_formats()) == len(BANNER_PRESETS)


def test_banner_format_defaults_and_keepout():
    hb = pf.banner_format("가로 현수막", 5000, 900)
    assert (hb.safe, hb.min_pt, hb.qr_min, hb.pdf_scale, hb.final, hb.unit) == (70, 120, 300, 0.1, False, "mm")
    assert hb.keepout == [] and hb.id == "bn_5000x900"
    vb = pf.banner_format("세로 현수막", 700, 4000)
    assert vb.pdf_scale == 0.1 and vb.frame == "tall"
    xb = pf.banner_format("X배너", 600, 1800)
    assert (xb.safe, xb.min_pt, xb.qr_min, xb.pdf_scale) == (30, 36, 100, 1.0)
    # 아일렛 금지 구역: 네 모서리 60×60mm
    assert sorted(xb.keepout) == sorted([(0, 0, 60, 60), (540, 0, 60, 60), (0, 1740, 60, 60), (540, 1740, 60, 60)])
    assert pf.keepout_px(xb)[1][0] == pytest.approx(540 * pf.MM_PX)
    lamp = pf.banner_format("가로등 배너", 700, 1500)
    assert lamp.keepout == [] and lamp.pdf_scale == 1.0 and lamp.safe == 30
    stand = pf.banner_format("입간판", 3600, 1800)
    assert stand.frame == "landscape" and stand.pdf_scale == 1.0
    for bad in ("포토존", "바닥 스티커", "기타"):
        with pytest.raises(ValueError):
            pf.banner_format(bad, 1000, 1000)
    with pytest.raises(ValueError):
        pf.banner_format("X배너", 0, 1800)


def test_settings_overrides_group_then_id():
    ps = PromoSettings(min_pt={"banner": 100, "bn_5000x900": 150, "a4_p": 9},
                       safe_mm={"xbanner": 40}, qr_min={"a3_p": 40})
    assert pf.banner_format("가로 현수막", 5000, 900, settings=ps).min_pt == 150   # id가 이긴다
    assert pf.banner_format("가로 현수막", 4000, 700, settings=ps).min_pt == 100   # 갈래 값
    assert pf.banner_format("입간판", 3600, 1800, settings=ps).safe == 40
    assert pf.app_format("a4_p", ps).min_pt == 9 and pf.app_format("a3_p", ps).qr_min == 40
    assert pf.app_format("a4_l", ps).min_pt == 8                                  # 덮어쓰기 없음
    assert PROMO_FORMATS["a4_p"].min_pt == 8                                       # 원본은 그대로
    with pytest.raises(ValueError):
        pf.app_format("a4_p", PromoSettings(min_pt={"a4_p": 0}))


def test_get_format_item_preset_unknown():
    it = BannerItem(id="가상/01 ../x", kind="X배너", w_mm=600, h_mm=1800)
    fid = pf.item_format_id(it)
    assert re.fullmatch(r"item_[A-Za-z0-9_-]+", fid)
    assert pf.get_format(fid, items=[it]).keepout
    assert pf.get_format("bn_4000x700").frame == "strip"
    assert pf.get_format("w16x9").unit == "px"
    with pytest.raises(KeyError):
        pf.get_format("nope")
    photo = BannerItem(id="p1", kind="포토존", w_mm=2000, h_mm=2000)
    with pytest.raises(KeyError):
        pf.get_format(pf.item_format_id(photo), items=[photo])


def test_format_vars_and_proportion():
    v = pf.format_vars(PROMO_FORMATS["a4_p"])
    assert v == {"--page-w": "210mm", "--page-h": "297mm", "--u": "2.1mm", "--safe": "8mm", "--fs-floor": "8pt"}
    s = pf.format_vars(PROMO_FORMATS["w16x9"])
    assert s["--u"] == "10.8px" and s["--fs-floor"] == "24px" and s["--safe"] == "48px"
    assert pf.format_vars_css(PROMO_FORMATS["a3_l"]).startswith(":root{--page-w:420mm")
    assert pf.min_font_px(PROMO_FORMATS["a4_p"]) == pytest.approx(8 * 96 / 72)
    assert pf.page_px(PROMO_FORMATS["a4_p"])[0] == pytest.approx(210 * 96 / 25.4)
    a4p, a3p, a4l = PROMO_FORMATS["a4_p"], PROMO_FORMATS["a3_p"], PROMO_FORMATS["a4_l"]
    assert pf.same_proportion(a4p, a3p) and pf.same_proportion(a4l, PROMO_FORMATS["a3_l"])
    assert not pf.same_proportion(a4p, a4l) and not pf.same_proportion(a4p, PROMO_FORMATS["t9x16"])
    assert tpl.use_variant_css(a4p, a3p, absolute_units=False)
    assert not tpl.use_variant_css(a4p, a3p, absolute_units=True)      # 절대 단위가 남으면 A3에도 틀
    assert not tpl.use_variant_css(a4p, a4l, absolute_units=False)
    assert pf.orientation_of(pf.get_format("bn_600x1800")) == "vertical"
    assert pf.orientation_of(a4p) == "horizontal" and pf.orientation_of(pf.get_format("bn_5000x900")) == "horizontal"
    assert pf.SIGNAGE_MAIN_MIN_PT["a3_l"] == 85


# =============================================================================
# 시그니처(2-3, 질문 12·13)
# =============================================================================

def test_normalize_names():
    assert sg.normalize("경영 · 공공정책대학") == sg.normalize("경영ㆍ공공정책 대학") == "경영공공정책대학"
    assert sg.normalize(" 산학연협력선도대학육성(LINC3.0)사업단 ") == "산학연협력선도대학육성(linc3.0)사업단"
    assert sg.normalize(None) == ""


def test_index_files_exist_and_address_excluded():
    entries = sg.load_index()
    assert len(entries) == 343 - 69 - 69         # address 2종(개편 전 47+개편 후 22 = 69씩) 제외
    assert all("address" not in e.type for e in entries)
    for e in entries:
        assert (sg.CI_ROOT / e.file).is_file(), e.file
    addr = "svg/applied/uou-horizontal-address/" + next(
        p.name for p in (sg.CI_ROOT / "svg/applied/uou-horizontal-address").iterdir())
    assert not sg.is_allowed(addr)
    with pytest.raises(ValueError):
        sg.user_signature(addr)


@pytest.mark.parametrize("dept,section", [
    ("교무처", "개편 전"),                       # 행정부서는 개편 전에만
    ("산학협력단", "개편 전"),
    ("의과대학", "개편 후"),                     # 두 구역 모두 → 개편 후
    ("경영 ㆍ 공공정책 대학", "개편 후"),         # 공백·가운뎃점 정규화 완전 일치
    ("ICT융합학부", "개편 후"),
])
def test_choose_exact(dept, section):
    c = sg.choose(dept)
    assert c.signature.matched == "exact" and c.signature.section == section and c.warning is None
    assert c.signature.file.startswith("svg/applied/kirin-horizontal/")
    assert sg.is_allowed(c.signature.file)


def test_choose_partial_is_candidate_only_and_fallback_warns():
    c = sg.choose("공공정책")
    assert c.signature.matched == "fallback" and c.signature.section == "기본"
    assert c.signature.file == "svg/uou-signature-uou-horizontal.svg"
    assert c.warning and "학교 기본" in c.warning
    assert any("경영·공공정책대학" in s.file for s in c.candidates)
    assert all(s.matched == "user" for s in c.candidates)
    empty = sg.choose("")
    assert empty.signature.matched == "fallback" and "비어" in empty.warning and empty.candidates == []
    assert sg.choose("가상01처").signature.matched == "fallback"
    # 한 글자는 후보도 내지 않는다
    assert sg.candidates("처") == []


def test_choose_without_index_falls_back(tmp_path):
    c = sg.choose("교무처", ci_root=tmp_path)
    assert c.signature.matched == "fallback" and c.warning


def test_logo_for_orientation_and_white():
    sig = sg.choose("교무처").signature
    h = sg.logo_for(sig, "horizontal")
    v = sg.logo_for(sig, "vertical")
    assert h.file == sig.file and h.white == "none" and h.warning is None
    assert v.file.startswith("svg/applied/kirin-vertical/") and "교무처" in v.file and v.section == "개편 전"
    # 짙은 바탕: 응용형은 흰 바탕 상자(재채색 금지), 파일은 원색 그대로
    vd = sg.logo_for(sig, "vertical", dark=True)
    assert vd.white == "box" and vd.file == v.file
    # 학교 기본은 공식 흰색판
    base = sg.base_signature()
    assert sg.logo_for(base, "horizontal", dark=True).file == "svg/uou-signature-uou-horizontal-white.svg"
    assert sg.logo_for(base, "vertical", dark=True).white == "official"
    assert sg.logo_for(base, "vertical").warning                      # fallback이면 늘 '로고' 주의
    # 기린형 기본(흰색판 없음)은 상자, 세로 짝으로 바뀜
    kirin = sg.user_signature("svg/uou-signature-kirin-horizontal.svg")
    kd = sg.logo_for(kirin, "vertical", dark=True)
    assert kd.file == "svg/uou-signature-kirin-vertical.svg" and kd.white == "box" and kd.warning is None
    # 세로 짝이 없는 부서(개편 전 공학교육혁신센터) → 학교 기본 + 주의
    only_h = sg.choose("공학교육혁신센터").signature
    assert only_h.matched == "exact"
    ov = sg.logo_for(only_h, "vertical")
    assert ov.file == "svg/uou-signature-uou-vertical.svg" and ov.warning
    # 'derived'(재채색 흰색판)는 만들지 않는다
    for s in (sig, base, kirin, None):
        for o in ("horizontal", "vertical"):
            assert sg.logo_for(s, o, dark=True).white in ("official", "box")
    # 모르는 파일
    lost = sg.logo_for(PromoSignature(file="svg/없음.svg", section="기본", matched="user"), "horizontal")
    assert lost.file == "svg/uou-signature-uou-horizontal.svg" and lost.warning


def test_asset_route_whitelist():
    a = sg.logo_for(sg.choose("의과대학").signature, "horizontal")
    assert a.src == f"assets/logo/{a.asset_id}.svg" and re.fullmatch(r"[0-9a-f]{16}", a.asset_id)
    p = sg.asset_path(a.asset_id + ".svg")
    assert p is not None and p.is_file() and p.read_bytes().lstrip().startswith(b"<?xml")
    assert sg.asset_path(a.asset_id) == p
    assert sg.asset_path("0" * 16 + ".svg") is None
    assert sg.asset_path("../../etc/passwd") is None
    html = a.img_html()
    assert html.startswith('<img class="logo" src="assets/logo/')
    assert "svg/applied" not in html            # 경로 조각이 밖으로 나가지 않는다
    assert sg.describe(sg.choose("교무처").signature).startswith("교무처(개편 전")


# =============================================================================
# 모집 QR(2-4, 6-4)
# =============================================================================

_RUN = re.compile(r"M(\d+) (\d+)h(\d+)v1h-\d+z")


def _raster(q: pq.QrSvg, scale: int = 4) -> tuple[bytearray, int]:
    """우리 SVG(흰 바탕 + 가로 줄 사각형 경로)를 회색조 버퍼로 — Pillow 없이."""
    m = re.search(r'd="([^"]*)"', q.svg)
    n = q.total * scale
    buf = bytearray([255]) * (n * n)
    for x, y, w in _RUN.findall(m.group(1)):
        x, y, w = int(x), int(y), int(w)
        for yy in range(y * scale, (y + 1) * scale):
            buf[yy * n + x * scale: yy * n + (x + w) * scale] = bytes(w * scale)
    return buf, n


def test_qr_shape_fixed():
    a = pq.make_qr(SHORT_URL)
    b = pq.make_qr(SHORT_URL)
    assert a == b                                     # 결정적
    assert (a.version, a.modules, a.border, a.total) == (3, 29, 4, 37)   # v3-M 29모듈(설계 2-4)
    lg = pq.make_qr(LONG_URL)
    assert (lg.version, lg.modules) == (6, 41)          # v6-M 41모듈
    assert 'viewBox="0 0 37 37"' in a.svg and "width=" not in a.svg.split(">")[0]
    assert a.svg.count("<path") == 1 and '<rect width="37" height="37" fill="#FFFFFF"/>' in a.svg
    assert 'data-qr-modules="29"' in a.svg and 'data-qr-border="4"' in a.svg
    for bad in ("<script", "href", "<image", "<text", "<use"):
        assert bad not in a.svg
    # 오류 정정은 M 고정(boost_error=False) — segno가 남는 용량으로 올린 판과 다를 수 있다
    import segno
    u = "https://forms.gle/x"
    assert segno.make_qr(u, error="m", boost_error=True).error != "M"       # 올림이 일어나는 주소
    assert pq.make_qr(u).modules == segno.make_qr(u, error="m", boost_error=False).symbol_size(border=0)[0] == 25


@pytest.mark.parametrize("bad", ["", "   ", "ftp://example.com/x", "javascript:alert(1)", "forms.gle/abc",
                                 "https://exa mple.com", "https://"])
def test_qr_rejects_non_http(bad):
    with pytest.raises(pq.QrError):
        pq.make_qr(bad)


def test_qr_decodes_with_zxing():
    zx = pytest.importorskip("zxingcpp")
    for url in (SHORT_URL, LONG_URL, "https://example.com/가상01?x=1"):
        q = pq.make_qr(url)
        buf, n = _raster(q, 4)
        res = zx.read_barcodes(memoryview(bytes(buf)).cast("B", (n, n)))
        assert res and res[0].text == url
    # 여백 0 표본: 만들 수는 있지만 검사는 '오류'
    z = pq.make_qr(SHORT_URL, border=0)
    assert z.total == 29
    f = pq.measure_findings(PROMO_FORMATS["a4_p"], modules=z.modules, border=0, side=40)
    assert [x.level for x in f] == ["오류"] and f[0].kind == "QR"


def test_qr_min_side_and_box():
    a4, a3, scr = PROMO_FORMATS["a4_p"], PROMO_FORMATS["a3_p"], PROMO_FORMATS["w16x9"]
    q = pq.make_qr(SHORT_URL)
    assert pq.min_side(a4, q.modules) == 30 and pq.min_side(a3, q.modules) == 35
    assert pq.box_side(a4, q) == pytest.approx(30 * 37 / 29)
    assert pq.box_side_css(a4, q) == "38.28mm"
    lg = pq.make_qr(LONG_URL)
    assert pq.min_side(scr, lg.modules) == 324                          # 짧은 변 30% > 41×6
    assert pq.min_side(scr, lg.modules, PromoSettings(qr_min_module_px=10)) == 410
    assert pq.min_side(pf.get_format("bn_5000x900"), q.modules) == 300
    assert pq.min_side(pf.get_format("bn_600x1800"), q.modules) == 100
    # 화면 판형 모듈 6px: 1080px 30%(324px)면 v6에서 약 7.9px — 두 기준이 맞물린다
    assert pq.min_side(scr, lg.modules) / lg.modules >= 6


def test_qr_findings():
    a4, scr = PROMO_FORMATS["a4_p"], PROMO_FORMATS["w16x9"]
    assert [f.level for f in pq.url_findings("")] == ["정보"]
    assert [f.level for f in pq.url_findings("ftp://example.com")] == ["오류"]
    assert [f.level for f in pq.url_findings(LONG_URL)] == ["정보"]
    assert pq.url_findings(SHORT_URL) == []
    assert pq.measure_findings(a4, modules=29, border=4, side=30) == []
    small = pq.measure_findings(a4, modules=29, border=4, side=26.7)       # d1 사례
    assert [(f.level, f.kind) for f in small] == [("주의", "QR")]
    m = pq.measure_findings(scr, modules=41, border=4, side=330, settings=PromoSettings(qr_min_module_px=9))
    assert [f.level for f in m] == ["주의"] and "모듈" in m[0].message
    assert [f.level for f in pq.measure_findings(a4, modules=29, border=1, side=None)] == ["오류"]


# =============================================================================
# 틀 4종 — 블록 옮기기·슬롯·테마
# =============================================================================

VARIANT = """<!doctype html><html><head><style>
:root{--t-bg:var(--c-primary-deep);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:band}
.ai{color:var(--t-accent);font-size:var(--fs-hero)} .sub{letter-spacing:1px}</style></head><body>
<main data-role="poster" class="wrap">
 <div data-role="deco"><svg viewBox="0 0 4 4"><rect width="4" height="4"/></svg></div>
 <p data-role="eyebrow" class="kick" style="font-size:9mm">교직원 <b>특강</b></p>
 <h1 data-role="title" class="hero" onclick="x()"><span class="ai" data-em>AI</span> 활용 사례<br>공유회</h1>
 <p data-role="subtitle" class="sub">함께 <em>나눠요</em><script>alert(1)</script> <a href="https://example.com">자세히</a></p>
 <div data-role="facts" class="facts"><p class="row">{{일시}} {{시간}}</p><p>{{장소}}</p><p>{{대상}}</p>
   <p>{{신청}}</p></div>
 <div data-role="program">{{식순표}}</div>
 <p data-role="cta">지금 신청하세요</p>
 <div data-slot="qr"></div>
 <footer data-role="host">{{주최}}<div data-slot="logo"></div></footer>
</main></body></html>"""
FACTS = {"행사명": "가상01 공유회", "일시": "2026. 12. 3.(목)", "시간": "14:00~17:00", "장소": "가상관 101호",
         "대상": "교직원", "주최": "가상01처", "신청": "온라인"}


def _count(html: str, needle: str) -> int:
    return html.count(needle)


def test_extract_blocks_and_theme():
    vb = tb.extract(VARIANT)
    assert vb.order == ["eyebrow#0", "title#0", "subtitle#0", "cta#0", "host#0"]
    assert vb.roles >= {"facts", "program", "deco", "title"}
    assert vb.markers == ["일시", "시간", "장소", "대상", "신청", "식순표", "주최"]
    assert vb.moved_markers == {"주최"}
    assert vb.theme == {"bg": "var(--c-primary-deep)", "fg": "var(--c-on-dark)", "accent": "var(--c-accent)",
                        "deco": "band"}


def test_inline_markup_kept_class_css_dropped():
    vb = tb.extract(VARIANT)
    title = tb.inline_html(vb.blocks["title#0"])
    assert title == "<span data-em>AI</span> 활용 사례<br>공유회"
    assert tb.inline_html(vb.blocks["eyebrow#0"]) == "교직원 <strong>특강</strong>"
    sub = tb.inline_html(vb.blocks["subtitle#0"])
    assert sub == "함께 <em>나눠요</em> 자세히" and "script" not in sub and "href" not in sub
    # 현재본(사실 조각이 채워진 것)도 받는다 — 사실 조각은 class·data-fact만 남는다
    cur = '<main data-role="poster"><h1 data-role="title" class="x"><span class="fact big" data-fact="행사명" ' \
          'style="color:red">가상02</span> 모임</h1></main>'
    cvb = tb.extract(cur)
    assert cvb.moved_markers == {"행사명"}
    assert tb.inline_html(cvb.blocks["title#0"]) == '<span class="fact" data-fact="행사명">가상02</span> 모임'
    assert tb.inline_html(cvb.blocks["title#0"], {"행사명": "가상03"}).startswith(
        '<span class="fact" data-fact="행사명">가상03</span>')
    # 블록 태그는 줄바꿈 하나로
    blk = tb.extract('<main><h1 data-role="title"><div>첫 줄</div><div>둘째 줄</div></h1></main>')
    assert tb.inline_html(blk.blocks["title#0"]) == "첫 줄<br>둘째 줄"


def test_assemble_portrait_moves_blocks_and_rebuilds_facts():
    sig = sg.choose("교무처").signature
    q = pq.make_qr(SHORT_URL)
    doc = tpl.assemble(VARIANT, PROMO_FORMATS["a4_p"], signature=sig, qr=q)
    h = doc.main_html
    assert doc.frame == "portrait" and h.startswith('<main data-role="poster" class="ft ft-portrait"')
    assert _count(h, 'data-slot="logo"') == 1 and _count(h, 'data-slot="qr"') == 1
    assert '<h1 class="ft-title" data-role="title"><span data-em>AI</span> 활용 사례<br>공유회</h1>' in h
    assert 'class="hero"' not in h and "onclick" not in h and "font-size:9mm" not in h and "<script" not in h
    # 사실 줄은 표식으로 다시 지어짐(시안에 있던 것 + 필수). 주최는 host 블록에 있으므로 사실 줄에 없음
    lines = re.findall(r'data-line="([^"]+)"', h)
    assert lines == ["행사명", "일시", "장소", "대상", "신청"]
    assert '<span class="ft-val">{{일시}} {{시간}}</span>' in h
    assert '<div class="ft-program" data-role="program">{{식순표}}</div>' in h
    assert '<p class="ft-host" data-role="host">{{주최}}</p>' in h
    # 장식은 옮기지 않고 틀이 그린다
    assert "<svg viewBox=\"0 0 4 4\"" not in h and 'data-deco="band"' in h
    # 테마 이어받기(짙은 초록) → 응용형 시그니처는 흰 바탕 상자
    assert doc.theme["bg"] == "var(--c-primary-deep)" and not doc.theme_replaced
    assert 'data-theme="dark"' in h and 'data-white="box"' in h
    assert doc.logo.orientation == "horizontal" and doc.logo.white == "box"
    assert "--qr-side:38.28mm" in h
    assert set(doc.markers) == {"행사명", "일시", "시간", "장소", "대상", "신청", "식순표", "주최"}
    assert doc.omitted == []
    assert doc.css == tpl.frame_css("portrait")


def test_assemble_fills_facts_and_program():
    doc = tpl.assemble(VARIANT, PROMO_FORMATS["a3_l"], qr=pq.make_qr(SHORT_URL), facts=FACTS,
                       program_html="<table><tr><td>14:00</td><td>개회</td></tr></table>")
    h = doc.main_html
    assert '<span class="fact" data-fact="일시">2026. 12. 3.(목)</span>' in h
    assert '<span class="fact" data-fact="주최">가상01처</span>' in h
    assert "<td>개회</td>" in h and "{{" not in h and doc.markers == []
    assert doc.frame == "landscape"
    # 일시·시간 묶음은 줄바꿈 금지(틀 CSS)
    assert 'main.ft .fact[data-fact="일시"]' in doc.css and "nowrap" in doc.css


def test_strip_defaults_and_declared_omission():
    fmt = pf.get_format("bn_5000x900")
    doc = tpl.assemble(VARIANT, fmt, qr=pq.make_qr(SHORT_URL))
    h = doc.main_html
    assert doc.frame == "strip"
    assert set(doc.omitted) == {"eyebrow", "cta", "대상", "신청", "program", "qr"}
    assert 'data-slot="qr"' not in h and "{{식순표}}" not in h and 'data-line="신청"' not in h
    # 필수는 남는다: 행사명·일시·장소·시그니처
    assert re.findall(r'data-line="([^"]+)"', h) == ["행사명", "일시", "장소"]
    assert _count(h, 'data-slot="logo"') == 1
    # 품목별로 QR 켬
    on = tpl.assemble(VARIANT, fmt, qr=pq.make_qr(SHORT_URL), include={"qr": True})
    assert _count(on.main_html, 'data-slot="qr"') == 1 and "qr" not in on.omitted
    assert "--qr-side:" in on.main_html and on.main_html.count("mm") >= 1
    # 필수 슬롯은 끌 수 없다
    for name in ("일시", "장소", "행사명", "logo"):
        with pytest.raises(tpl.TemplateError):
            tpl.assemble(VARIANT, fmt, include={name: False})
    # 선언하지 않은 생략은 거부(portrait는 신청 줄을 뺄 수 있다고 선언하지 않음)
    with pytest.raises(tpl.TemplateError):
        tpl.assemble(VARIANT, PROMO_FORMATS["a4_p"], include={"신청": False})
    with pytest.raises(tpl.TemplateError):
        tpl.assemble(VARIANT, PROMO_FORMATS["a4_p"], include={"모르는": False})
    # QR·식순은 모든 틀의 생략 가능 슬롯(주소 없음·식순 끔)
    p = tpl.assemble(VARIANT, PROMO_FORMATS["a4_p"], qr=None, include={"program": False})
    assert set(p.omitted) == {"qr", "program"} and 'data-slot="qr"' not in p.main_html
    assert 'data-omitted="program qr"' in p.main_html


def test_overrides_keep_markers():
    fmt = pf.get_format("bn_5000x900")
    cur = VARIANT.replace("공유회</h1>", "공유회 {{행사명}}</h1>")
    ok = tpl.assemble(cur, fmt, overrides={"title#0": "한 줄 제목 {{행사명}}"})
    assert '<h1 class="ft-title" data-role="title">한 줄 제목 {{행사명}}</h1>' in ok.main_html
    assert ok.rejected_overrides == []
    # 표식을 빼거나 바꾸면 덮어쓰지 않는다
    bad = tpl.assemble(cur, fmt, overrides={"title#0": "표식 없는 제목", "host#0": "x", "subtitle#0": "<b>x</b>"})
    assert set(bad.rejected_overrides) == {"title#0", "host#0", "subtitle#0"}
    assert "AI</span> 활용 사례" in bad.main_html
    # 제목에 행사명이 있으면 사실 줄에 행사명 줄을 따로 두지 않는다
    assert 'data-line="행사명"' not in ok.main_html
    # 덮어쓴 글자는 이스케이프된다
    esc = tpl.assemble(VARIANT, fmt, overrides={"subtitle#0": "A & B"})
    assert "A &amp; B" in esc.main_html


def test_theme_pairs_and_replacement():
    assert tpl.theme_pair({"bg": "var(--c-canvas-warm)", "fg": "var(--c-primary)",
                           "accent": "var(--c-primary)"}) == "light"
    assert tpl.theme_pair({"bg": "var(--c-primary)", "fg": "var(--c-on-dark)", "accent": "var(--c-accent)"}) == "green"
    # 허용 짝 밖(노랑 바탕, 회색 바탕, 초록 바탕에 검은 글)
    for bad in ({"bg": "var(--c-accent)", "fg": "var(--c-on-dark)", "accent": "var(--c-primary)"},
                {"bg": "var(--c-gray)", "fg": "var(--c-on-dark)", "accent": "var(--c-accent)"},
                {"bg": "var(--c-primary)", "fg": "var(--c-ink)", "accent": "var(--c-accent)"},
                {"bg": "#006B3C", "fg": "#fff", "accent": "#F2A900"}, {}):
        t, replaced = tpl.normalize_theme(bad)
        assert replaced and t["bg"] == "var(--c-canvas)" and t["fg"] == "var(--c-ink)"
    t, replaced = tpl.normalize_theme({"bg": "var(--c-primary)", "fg": "var(--c-on-dark)",
                                       "accent": "var(--c-accent)", "deco": "fancy;color:red"})
    assert not replaced and t["deco"] == "none"
    doc = tpl.assemble(VARIANT.replace("var(--c-primary-deep)", "var(--c-gray)"), PROMO_FORMATS["a4_p"],
                       signature=sg.choose("교무처").signature)
    assert doc.theme_replaced and 'data-theme="light"' in doc.main_html and doc.logo.white == "none"
    # 학교 기본 시그니처 + 짙은 바탕 → 공식 흰색판, 주의 문구
    d2 = tpl.assemble(VARIANT, PROMO_FORMATS["t9x16"], signature=None)
    assert d2.logo.white == "official" and d2.logo.orientation == "vertical" and d2.warnings


def test_missing_title_and_keepout_and_code_blocks():
    bare = '<style>:root{}</style><main data-role="poster"><p data-role="subtitle">부제</p></main>'
    doc = tpl.assemble(bare, pf.get_format("bn_600x1800"))
    assert '<h1 class="ft-title" data-role="title">{{행사명}}</h1>' in doc.main_html
    assert re.findall(r'data-line="([^"]+)"', doc.main_html) == ["일시", "장소"]
    assert "--keep:60mm" in doc.main_html and doc.frame == "tall"
    cb = tpl.code_blocks(subtitle="<가상>")
    d = tpl.assemble(None, PROMO_FORMATS["w16x9"], blocks=cb, facts=FACTS)
    assert "&lt;가상&gt;" in d.main_html and '<span class="fact" data-fact="행사명">가상01 공유회</span>' in d.main_html
    assert d.theme_replaced                     # 테마 없음 → 학교 기본(밝은 바탕)


def test_frame_css_uses_tokens_only():
    unit = re.compile(r"(?<![\w-])\d*\.?\d+(mm|cm|in|pt|pc|px|Q)\b")
    for fr in tpl.FRAMES:
        css = re.sub(r"/\*.*?\*/", "", tpl.frame_css(fr), flags=re.S)
        assert not unit.findall(css), (fr, unit.findall(css))
        for bad in ("@keyframes", "animation", "transition", "filter", "gradient", "url(", "@import", "@font-face"):
            assert bad not in css
        # 글자 크기는 --fs-* 토큰(또는 그 배수)만
        for decl in re.findall(r"font-size:([^;}]+)", css):
            assert "var(--fs-" in decl, decl


# =============================================================================
# 렌더(Playwright) — 10판형 × 밝은·짙은 바탕, 틀 + 간단한 맞춤 고리
# =============================================================================

def _browser():
    from app.exporter.pdf import find_browser
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    return b


@pytest.mark.parametrize("dark", [False, True])
def test_frames_render_fit_all_formats(dark, tmp_path: Path):
    _browser()
    import promo_frame_support as fs
    rows = fs.render_frames(fs.SAMPLE_VARIANT, fs.FORMAT_IDS, dark=dark)
    assert [r["format_id"] for r in rows] == list(fs.FORMAT_IDS)
    for r in rows:
        assert r["issues"] == [], r
        assert r["steps"] <= 8, r
        assert all(r["req"].values()), r                     # 행사명(제목)·일시·장소·시그니처가 판 안에 보임
        assert r["logo_complete"], r                         # route로 공급한 SVG가 실제로 그려짐
        assert r["logo_h"] >= 0.05 * r["short"] - 1e-6, r    # 로고 높이 ≥ 짧은 변 5%(6-4)
        if r["frame"] == "strip":
            assert r["qr_side"] is None and "qr" in r["omitted"]
        else:
            assert r["qr_side"] >= r["qr_min"] - 0.05, r     # QR 한 변(여백 제외) ≥ 판형 최소
            if r["unit"] == "px":
                assert r["qr_side"] / r["modules"] >= 6       # 화면 판형 모듈 6px
        if dark:
            assert r["logo_white"] == "box"                   # 응용형은 흰 바탕 상자
