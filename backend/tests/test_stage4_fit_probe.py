"""4단계 실측 갈래 — 틀(자산 S)과 엔진(R) 연결, 토큰 바닥 배율(docs/stage4-design.md 2-2·2-5·2-7·11-1).

- 토큰: --fs-* = max(k·u·s, r·바닥·s, 바닥). A4·A3는 값이 그대로, 현수막·16:9는 바닥에 뭉치던 단계가 위계를 지킨다.
- 틀 머리 묶음 `justify-content: safe center`: 넘치면 아래로(맞춤 고리가 겹침으로 잡음), 위쪽 안전 여백 침범 없음.
- 껍데기 nowrap은 일시·시간만(2-5): 긴 행사명은 줄을 바꾼다.
- 틀로 옮긴 문서를 엔진 render_format에 그대로 넣으면 10판형 모두 맞춤 고리를 통과한다(지어낸 행사).

렌더 시험은 브라우저·글꼴이 없으면 건너뛴다(3단계 렌더 시험과 같은 규칙).
"""
from __future__ import annotations

import pytest

from app.contracts import Settings
from app.exporter.pdf import find_browser
from app.promo import formats as pf
from app.promo import qr as pq
from app.promo import render as R
from app.promo import signature as sg
from app.promo import templates as tpl

FORMAT_IDS = ("a4_p", "a4_l", "a3_p", "a3_l", "w16x9", "t9x16",
              "bn_5000x900", "bn_600x1800", "bn_700x1500", "bn_3600x1800")
ORDER = ("hero", "display", "title", "lead", "body", "caption", "min")

FACTS = {
    "행사명": "가상01 업무 활용 우수 사례 공유회와 교직원 실무 워크숍",
    "부제": "교직원이 직접 써 본 업무 도구 이야기",
    "일시": "2026년 12월 10일(목) 14:00~17:00",
    "장소": "가상01관 2층 대회의실",
    "주최": "가상02처",
    "대상": "교직원·대학원생 (선착순 120명)",
    "신청": "QR 코드로 사전 신청 (12월 5일(금)까지)",
    "문의": "가상02처 행정실 052-000-0000",
}
PROGRAM = ("<table><tbody>" + "".join(f"<tr><td>{t}</td><td>{x}</td></tr>" for t, x in (
    ("14:00", "개회 및 인사말"), ("14:20", "사례 발표 1 - 문서 초안 작성"), ("15:00", "사례 발표 2 - 자료 제작"),
    ("15:40", "휴식"), ("16:00", "패널 토론 및 질의응답"), ("16:50", "폐회"))) + "</tbody></table>")
# AI 시안 꼴(중첩 마크업·꾸밈 class·머리 문구 여러 개) — 실측 갈래 ai-probe d 계열을 본뜬 지어낸 표본
VARIANT = """<style>.kicker{letter-spacing:.2em}</style>
<main data-role="poster" class="poster">
 <div class="deco" data-role="deco"><svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg></div>
 <header class="masthead"><div class="slot-logo" data-slot="logo"></div>
  <div class="right" data-role="eyebrow"><div class="kicker">GENERATIVE AI · WORK LAB</div><div>교직원 디지털 역량 강화 프로그램</div></div></header>
 <section class="hero"><span class="top" data-role="eyebrow">AI AT WORK</span>
  <h1 class="title" data-role="title">{{행사명}}</h1>
  <p class="subtitle" data-role="subtitle">{{부제}}</p>
  <p class="lede" data-role="subtitle">실제 업무 현장에서 검증된 <b>활용 사례</b>를 함께 나누며, 교직원 여러분의 일하는 방식에 바로 적용할 수 있는 실무 이야기를 전합니다.</p></section>
 <section class="body"><div class="info" data-role="facts"><div><span>일시</span><strong>{{일시}}</strong></div>
  <div><span>장소</span>{{장소}}</div><div><span>대상</span>{{대상}}</div><div><span>주최</span>{{주최}}</div></div>
  <div class="sec" data-role="program"><span>식순</span>{{식순표}}</div></section>
 <section class="register" data-role="cta"><div>신청 및 안내</div><div>지금 바로 신청하세요</div><div>{{신청}}</div></section>
 <div class="slot-qr" data-slot="qr"></div>
 <footer class="foot" data-role="host"><div>{{주최}}</div><div>문의</div><strong>{{문의}}</strong></footer>
</main>"""


# ---- 토큰(브라우저 없이) ---------------------------------------------------------------------

def _lim(fid: str):
    fmt = pf.get_format(fid)
    return fmt, R.limits_for(fmt, Settings())


@pytest.mark.parametrize("fid", ["a4_p", "a4_l", "a3_p", "a3_l"])
def test_paper_tokens_unchanged_by_floor_ratio(fid):
    """A4·A3는 u 배수가 늘 바닥 배율보다 커서 값이 바뀌지 않는다(조정 근거: probe-impl.md)."""
    fmt, lim = _lim(fid)
    u = min(fmt.w, fmt.h) / 100 * R.unit_px(fmt)
    for n, k in R.FS_STEPS.items():
        assert R.fs_px(fmt, lim, n) == pytest.approx(k * u)


def test_strip_banner_keeps_hierarchy_above_floor():
    """현수막 5000×900: 조정 전에는 title·lead·body·caption·min 다섯 단계가 120pt 바닥 한 값이었다."""
    fmt, lim = _lim("bn_5000x900")
    floor = R.min_font_px(fmt, lim)
    sizes = [R.fs_px(fmt, lim, n) for n in ORDER]
    assert sizes[:5] == sorted(sizes[:5], reverse=True) and len(set(round(s, 2) for s in sizes[:5])) == 5
    assert sum(1 for s in sizes if s <= floor + 0.01) == 2          # caption·min만 바닥
    assert R.fs_px(fmt, lim, "body") == pytest.approx(1.15 * floor)
    # 맞춤 고리가 줄이면 바닥 배율 항도 함께 줄되 바닥 아래로는 내려가지 않는다
    assert R.fs_px(fmt, lim, "body", scale=0.5) == pytest.approx(floor)


def test_screen_body_above_caption_floor():
    fmt, lim = _lim("w16x9")
    assert R.fs_px(fmt, lim, "body") > R.fs_px(fmt, lim, "caption") == pytest.approx(24.0)


def test_tokens_css_uses_floor_ratio_term():
    fmt, lim = _lim("bn_5000x900")
    css = R.tokens_css(fmt, lim)
    assert "--fs-body:max(calc(2.4 * var(--u) * var(--fs-scale)), calc(1.15 * var(--fs-floor) * var(--fs-scale)), var(--fs-floor))" in css
    assert "--fs-min:max(calc(1.6 * var(--u) * var(--fs-scale)), var(--fs-floor))" in css   # r=1이면 가운데 항 없음


def test_shell_nowrap_only_dates():
    fmt, lim = _lim("a4_p")
    font = R.RenderFont(faces=[], sha256="x")
    html = R.build_html(R.PromoDoc(content="<main></main>"), fmt, font)
    assert '[data-fact="일시"],[data-fact="시간"]{white-space:nowrap}' in html
    assert "[data-fact]{white-space:nowrap}" not in html


def test_frame_head_uses_safe_center():
    assert "justify-content:safe center" in tpl.frame_css("landscape")


# ---- 렌더(브라우저·글꼴 있을 때) -----------------------------------------------------------------

@pytest.fixture(scope="module")
def font() -> R.RenderFont:
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    from app.printing import fonts as pfonts
    try:
        return R.RenderFont.of(pfonts.resolve(Settings()))
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")


@pytest.fixture(scope="module")
def renderer(font):
    with R.Renderer(settings=Settings()) as r:
        yield r


def framed(fid: str, facts: dict[str, str] = FACTS):
    fmt = pf.get_format(fid)
    doc = tpl.assemble(VARIANT, fmt, signature=sg.choose("교무처").signature,
                       qr=pq.make_qr("https://forms.gle/AbCdEfGh1234567"), facts=facts, program_html=PROGRAM)
    files = {doc.logo.src: sg.asset_path(doc.logo.asset_id)} if doc.logo else {}
    pdoc = R.PromoDoc(content=doc.main_html, extra_css=doc.css, files={k: v for k, v in files.items() if v})
    slots = ["logo"] + (["qr"] if doc.qr is not None else [])
    return fmt, doc, pdoc, slots


@pytest.mark.parametrize("fid", FORMAT_IDS)
def test_framed_variant_passes_fit_loop_all_formats(renderer, font, tmp_path, fid):
    """틀로 옮긴 AI 시안 꼴이 엔진 맞춤 고리를 통과하고, 넘침·겹침·안전 여백·글자 크기 건이 남지 않는다."""
    fmt, doc, pdoc, slots = framed(fid)
    fr = renderer.render_format(pdoc, fmt, font, tmp_path, outputs=(), pixel=False, slots=slots,
                                optional_slots=doc.omitted)
    assert fr.fit is not None and fr.fit.ok, (fid, fr.fit and fr.fit.reason, fr.result.issues)
    assert fr.fit.steps <= R.FIT_MAX_STEPS
    left = {i.check for i in fr.result.issues}
    assert not left & (R.FIT_CHECKS | {"safe_area", "font_small", "slot_missing", "slot_hidden", "blocked_requests"}), left


def test_long_title_wraps_in_tall_frame(renderer, font):
    """긴 행사명은 사실 조각이어도 줄을 바꾼다(일시는 nowrap 유지)."""
    fmt, doc, pdoc, slots = framed("bn_600x1800")
    op = renderer.open(pdoc, fmt, font)
    try:
        ws = op.page.evaluate("""() => ({
          title: getComputedStyle(document.querySelector('[data-fact="행사명"]')).whiteSpace,
          date: getComputedStyle(document.querySelector('[data-fact="일시"]')).whiteSpace,
          lines: (() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('[data-fact="행사명"]'));
                          return new Set([...r.getClientRects()].map(q => Math.round(q.top))).size; })()})""")
    finally:
        op.close()
    assert ws["title"] != "nowrap" and ws["date"] == "nowrap" and ws["lines"] >= 2


def test_overflowing_head_does_not_climb_into_top_safe_area(renderer, font, tmp_path):
    """머리 묶음이 칸보다 커도 위쪽 안전 여백으로 올라가지 않는다(조정 전 a4_l·a3_l·16:9에서 '안전 여백' 주의)."""
    fmt, doc, pdoc, slots = framed("a4_l")
    op = renderer.open(pdoc, fmt, font)
    try:
        raw = renderer.check(op, R.check_opts(fmt, Settings(), slots=slots, optional_slots=doc.omitted))
        top = op.page.evaluate("() => document.querySelector('.ft-head').firstElementChild.getBoundingClientRect().top")
    finally:
        op.close()
    safe_px = fmt.safe * R.unit_px(fmt)
    assert top >= safe_px - 0.5
    assert not [i for i in raw["issues"] if i["check"] == "safe_area" and i["where"].startswith("eyebrow")]
