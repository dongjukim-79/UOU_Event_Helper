"""4단계 포스터 실제 렌더 시험(docs/stage4-design.md 9장 '판형 변환'·'묶음 라이선스'·'글꼴별 검사').

헤드리스 브라우저(find_browser)와 글꼴(fonts.resolve)이 있어야 돈다 — 없으면 건너뛴다(3단계 렌더 시험과 같다).
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import threading
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from app.contracts import Settings
from app.exporter.pdf import find_browser
from app.printing import fonts as pfonts
from app.promo import convert as cv
from app.promo import generate as gen
from app.promo import render as R
from app.promo import store as ps
from app.promo import values as pv
from app.promo.sanitize import sanitize
from promo_poster_support import GOOD, TITLE, VENUE, good_inputs, make_event


@pytest.fixture(scope="module")
def browser():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    try:
        pfonts.resolve(Settings())
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")
    return b


def _chosen(tmp_path):
    _, event, folder = make_event(tmp_path / "행사")
    inputs = cv.ensure_signature(event, good_inputs())
    ps.write_inputs(folder, "poster", inputs)
    html = sanitize(GOOD.split("```html", 1)[1].rsplit("```", 1)[0]).html
    rec = ps.PromoVariant(id=ps.ds.new_generation_id("v"), created_at=ps.now(), file="", sha256="", concept="가상")
    v = ps.add_variant(event.id, folder, "poster", html, rec)
    ps.choose(event, folder, "poster", v.id, values=pv.fact_values(event, inputs))
    return event, folder, inputs


def test_default_checker_thumb_and_fit(browser, tmp_path):
    event, folder, inputs = _chosen(tmp_path)
    facts = cv.facts_for(event, inputs)
    built = cv.build_variant_doc(ps.read_current(folder, "poster"), cv.PROMO_FORMATS["a4_p"], facts,
                                 settings=Settings())
    run = gen.default_checker(built, Settings(), threading.Event(), browser=browser)
    assert run.error is None and run.result is not None
    assert run.thumb and run.thumb[:8] == b"\x89PNG\r\n\x1a\n"
    w = int.from_bytes(run.thumb[16:20], "big")
    h = int.from_bytes(run.thumb[20:24], "big")
    assert max(w, h) == cv.THUMB_LONG
    errs = [f for f in cv.render_findings(built, run.result, event, facts) if f.level == "오류"]
    assert errs == [], [f.message for f in errs]


def test_render_plans_formats_pdf_png_bundle(browser, tmp_path):
    event, folder, inputs = _chosen(tmp_path)
    s = Settings()
    plans = cv.plan_formats(event, folder, "poster", ["a4_p", "a3_p", "w16x9", "t9x16"], settings=s, inputs=inputs)
    assert [p.built.template for p in plans] == [False, False, True, True]   # 같은 비율은 시안 CSS
    out = tmp_path / "tmp"
    out.mkdir()
    facts = cv.facts_for(event, inputs)
    res = cv.render_plans(plans, out, settings=s, outputs=("pdf", "png", "html"), event=event, facts=facts,
                          cancel=threading.Event(), browser=browser)
    assert {r.format_id for r in res.results} == {"a4_p", "a3_p", "w16x9", "t9x16"}
    for r in res.results:
        assert r.fit_steps <= 8 and r.blocked_requests == 0
    errs = [f.message for f in res.findings if f.level == "오류"]
    assert errs == []
    kinds = sorted(k for k, *_ in res.files.values())
    assert kinds.count("pdf") == 4 and kinds.count("png") == 4 and kinds.count("zip") == 4
    for p, (kind, fid, _, _) in res.files.items():
        data = p.read_bytes()
        if kind == "pdf":
            assert data.startswith(b"%PDF") and data.count(b"/Type /Page\n") + data.count(b"/Type/Page") <= 2
        if kind == "zip":
            with zipfile.ZipFile(BytesIO(data)) as z:
                names = z.namelist()
                page = z.read("index.html").decode("utf-8")
            assert any(n.startswith("fonts/") and n.endswith((".ttf", ".otf")) for n in names)
            assert any(n.startswith("assets/logo/") for n in names)
            assert "<script" not in page.lower() and "file://" not in page and str(Path.home()) not in page
            assert VENUE in page and TITLE in page          # 사실은 지금 값으로 끼워진 채 나간다
            font = R.fonts_for_outputs(s)[0]
            if font.kind == "pretendard":
                assert "fonts/LICENSE" in names              # OFL 2항
    names = cv.export_names(folder, "poster", event, res)
    assert sorted(n.rsplit(".", 1)[0] for n in names.values())[0] == "포스터_16x9화면_2026-12-10_01"


def test_bundle_license_when_pretendard(browser, tmp_path):
    """글꼴 파일이 든 zip에 fonts/LICENSE(동봉 Pretendard면). 윤고딕이 있는 PC에서도 pretendard 설정으로 확인한다."""
    event, folder, inputs = _chosen(tmp_path)
    s = Settings()
    s.promo.vendor_font = "pretendard"
    plan = cv.plan_formats(event, folder, "poster", ["a4_p"], settings=s, inputs=inputs)[0]
    font = R.RenderFont.of(pfonts.resolve_vendor(s))
    data = cv.html_bundle(plan.built, font, settings=s)
    with zipfile.ZipFile(BytesIO(data)) as z:
        names = z.namelist()
    if font.kind == "pretendard":
        assert "fonts/LICENSE" in names
    else:   # 동봉 Pretendard가 없고 시스템 글꼴로 대신한 PC
        pytest.skip("앱 동봉 Pretendard가 아님")


def test_pinned_format_variant_used(browser, tmp_path):
    event, folder, inputs = _chosen(tmp_path)
    html = sanitize(GOOD.split("```html", 1)[1].rsplit("```", 1)[0].replace("지금 신청하세요", "화면용 문구")).html
    rec = ps.PromoVariant(id=ps.ds.new_generation_id("v"), created_at=ps.now(), file="", sha256="", concept="가상",
                          origin="format_ai", for_format="w16x9")
    v = ps.add_variant(event.id, folder, "poster", html, rec)
    ps.set_format_variant(event.id, folder, "poster", "w16x9", v.id)
    plan = cv.plan_formats(event, folder, "poster", ["w16x9"], settings=Settings(), inputs=inputs)[0]
    assert plan.variant_id == v.id and plan.built.template is False and "화면용 문구" in plan.built.doc.content


def test_full_page_deco_overlay_not_occluding(browser, tmp_path):
    """판 전체를 덮는 투명 장식 상자를 글자 뒤에 둔다(실측 run5: 가림 오류 14건 → 0)."""
    event, folder, inputs = _chosen(tmp_path)
    src = GOOD.split("```html", 1)[1].rsplit("```", 1)[0].replace(
        "</main>", '<div data-role="deco" aria-hidden="true" class="ov"></div></main>').replace(
        "</style>", ".ov{position:absolute;top:0;left:0;width:var(--page-w);height:var(--page-h)}"
                    ".ov::after{content:'';position:absolute;left:0;bottom:0;width:100%;height:calc(1.2 * var(--u));"
                    "background:var(--c-primary)}</style>")
    facts = cv.facts_for(event, inputs)
    built = cv.build_variant_doc(sanitize(src).html, cv.PROMO_FORMATS["a4_p"], facts, settings=Settings())
    run = gen.default_checker(built, Settings(), threading.Event(), browser=browser)
    kinds = {(f.level, f.kind) for f in cv.render_findings(built, run.result, event, facts)}
    assert ("오류", "겹침") not in kinds


def test_qr_box_border_keeps_min_side(browser, tmp_path):
    """시안이 QR 상자에 1px 테두리를 둘러도 QR 한 변이 판형 하한 아래로 내려가지 않는다(실측 run7)."""
    event, folder, inputs = _chosen(tmp_path)
    src = GOOD.split("```html", 1)[1].rsplit("```", 1)[0].replace(
        '[data-slot="qr"]{width:var(--qr-side);height:var(--qr-side)}',
        '*{box-sizing:border-box}[data-slot="qr"]{width:var(--qr-side);height:var(--qr-side);'
        'border:1px solid var(--c-primary)}')
    facts = cv.facts_for(event, inputs)
    built = cv.build_variant_doc(sanitize(src).html, cv.PROMO_FORMATS["a4_p"], facts, settings=Settings())
    run = gen.default_checker(built, Settings(), threading.Event(), browser=browser)
    assert not [i for i in run.result.issues if i.check in ("qr_small", "qr_module")]
