"""4단계 정적 계약 검사(app/promo/contract_check.py) — 2-5 '재작성을 부르는 위반' 표의 정적 줄 전부, 잘린 응답."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.contracts import PromoIssue
from app.promo.contract_check import (
    check_contract, extract_html, needs_rewrite, outside_text, render_violations, rewrite_request, theme_ok,
    to_findings, uses_frame_for_same_ratio,
)
from app.promo.sanitize import sanitize

FX = Path(__file__).parent / "fixtures" / "promo"

GOOD_STYLE = (":root{--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:band}"
              "main{background:var(--t-bg);color:var(--t-fg);padding:var(--sp-3);border:1px solid var(--c-ink)}"
              "[data-role=title]{font-size:var(--fs-hero);font-family:var(--font);margin:0 0 calc(2 * var(--u))}"
              "[data-role=facts]{font-size:var(--fs-body);width:80%}.em{font-size:1.2em}")
GOOD_BODY = ('<main data-role="poster"><div data-role="eyebrow">함께 배우기</div>'
             '<h1 data-role="title">{{행사명}}</h1><div data-role="facts">{{일시}} {{장소}} {{대상}}</div>'
             '<div data-role="cta">아래 QR로 신청하세요</div><div data-slot="logo"></div><div data-slot="qr"></div>'
             '<div data-role="host">{{주최}}</div></main>')
FACTS = ("2026", "12. 10", "가상관", "052-000-0000", "가상행정팀")


def codes(style: str = GOOD_STYLE, body: str = GOOD_BODY) -> dict[str, object]:
    vs = check_contract(sanitize(f"<style>{style}</style>{body}"))
    return {v.code: v for v in vs}


def test_good_sample_has_no_violations():
    assert codes() == {}


def test_normal_fixture_passes_contract():
    raw = (FX / "normal_a4.html").read_text(encoding="utf-8").replace("{{QR}}", "").replace("{{LOGO}}", "")
    raw = raw.replace("생성형 <span", "{{행사명}} <span")
    assert {v.code for v in check_contract(sanitize(raw))} == set()


def test_markers_missing_unknown_duplicate():
    c = codes(body=GOOD_BODY.replace("{{일시}}", "").replace("{{대상}}", "{{엉뚱}} {{주최}}"))
    assert c["marker_missing"].rewrite and c["marker_missing"].level == "오류" and c["marker_missing"].kind == "표식"
    assert c["marker_unknown"].rewrite
    assert not c["marker_dup"].rewrite and c["marker_dup"].level == "정보"


@pytest.mark.parametrize("change,n", [
    ('<div data-slot="qr"></div>', 0),
    ('<div data-slot="qr"></div><div data-slot="qr"></div>', 2),
])
def test_slot_count_zero_or_two(change, n):
    c = codes(body=GOOD_BODY.replace('<div data-slot="qr"></div>', change.replace('<div data-slot="qr"></div>', "", 1)
                                     if n == 0 else change))
    v = c["slot_count"]
    assert v.where == "slot:qr" and v.value == n and v.rewrite and v.kind == "슬롯"


def test_role_missing_or_no_title():
    c = codes(body=GOOD_BODY.replace('data-role="title"', 'data-role="subtitle"'))
    assert c["role_missing"].rewrite
    c = codes(body='<main>{{행사명}}{{일시}}{{장소}}<div data-slot="logo"></div><div data-slot="qr"></div></main>')
    assert "role_missing" in c


def test_keyframes_animation_and_filter_from_sanitizer_counts():
    c = codes(style=GOOD_STYLE + "@keyframes k{from{opacity:0}}.x{animation:k 1s;transition:all 1s;filter:blur(1px)}")
    assert c["animation"].rewrite and c["animation"].value == 3 and c["animation"].kind == "애니메이션"
    assert c["filter"].rewrite and c["filter"].kind == "금지 요소"


def test_serif_mono_and_named_fonts():
    c = codes(style=GOOD_STYLE + ".a{font-family:Georgia,serif}.b{font-family:monospace}.c{font:700 1em 'Nanum'}")
    assert c["font_token"].value == 3 and c["font_token"].rewrite


def test_font_size_must_be_fs_token():
    c = codes(style=GOOD_STYLE + ".a{font-size:calc(3 * var(--u))}.b{font-size:5vw}.c{font-size:var(--fs-title)}")
    assert c["font_size_token"].value == 2


def test_absolute_units_with_thin_border_exception():
    c = codes(style=GOOD_STYLE + ".a{margin:3mm;padding:12px}.b{border:2px solid var(--c-ink)}"
                                 ".c{border-top-width:1px}.d{border:4px solid var(--c-ink)}.e{width:1in;height:10pt}")
    v = c["abs_unit"]
    assert v.value == 5 and v.rewrite            # 3mm·12px·4px·1in·10pt (1~2px 테두리는 허용)
    assert uses_frame_for_same_ratio(c.values())
    body = GOOD_BODY.replace('<div data-role="cta">', '<div data-role="cta" style="margin-top:5mm">')
    assert codes(body=body)["abs_unit"].value == 1   # style= 속성도 센다


def test_theme_missing_and_pairs():
    c = codes(style=GOOD_STYLE.replace("--t-deco:band", ""))
    assert "theme_missing" in c
    c = codes(style=GOOD_STYLE.replace("--t-fg:var(--c-on-dark)", "--t-fg:var(--c-accent)"))
    assert "theme_pair" in c
    assert theme_ok({"bg": ["canvas-warm"], "fg": ["primary"], "accent": ["primary"], "deco": ["dots"]})
    assert theme_ok({"bg": ["primary-deep"], "fg": ["on-dark"], "accent": ["accent"], "deco": ["x"]})
    assert not theme_ok({"bg": ["gray"], "fg": ["on-dark"], "accent": ["accent"], "deco": ["x"]})
    assert not theme_ok({"bg": ["primary-light"], "fg": ["on-dark"], "accent": ["accent"], "deco": ["x"]})


def test_digits_dates_outside_markers():
    body = GOOD_BODY.replace("함께 배우기", "D-5 마감 · WORKSHOP 2026 · No. 01")
    c = codes(body=body)
    assert c["digits_outside"].rewrite and c["digits_outside"].kind == "표식"
    # 표식·data-fact 조각 안의 숫자는 세지 않는다
    body2 = GOOD_BODY.replace("{{일시}}", '<span class="fact" data-fact="일시">2026. 12. 10.(목)</span>')
    assert "digits_outside" not in codes(body=body2)
    assert "2026" not in outside_text(sanitize(f"<style></style>{body2}").body)


def test_english_org_like_phrases():
    c = codes(body=GOOD_BODY.replace("함께 배우기", "AI WORKSHARE · UOU · STAFF"))
    assert c["org_name"].kind == "교명" and c["org_name"].rewrite
    c = codes(body=GOOD_BODY.replace("함께 배우기", "Ulsan National University"))
    assert "org_name" in c
    assert "org_name" not in codes(body=GOOD_BODY.replace("함께 배우기", "AI 함께 배우기"))


def test_gradient_hex_and_removed_external_are_info_or_warning():
    c = codes(style=GOOD_STYLE + ".g{background:linear-gradient(red,blue)}.h{color:#123456;background:rgb(1,2,3)}"
                                 ".i{background:url(https://example.com/a.png)}")
    assert not c["gradient"].rewrite and c["gradient"].level == "주의"
    assert c["hex_color"].level == "정보" and c["hex_color"].value == 2
    assert c["removed_external"].level == "정보" and c["removed_external"].kind == "외부 자원"


def test_rewrite_request_has_no_event_facts():
    body = (GOOD_BODY.replace("{{일시}}", "2026. 12. 10.(목) 가상관 052-000-0000 가상행정팀")
            .replace('<div data-slot="qr"></div>', ""))
    vs = check_contract(sanitize(f"<style>{GOOD_STYLE}.a{{font-size:12mm}}</style>{body}"))
    req = rewrite_request(vs)
    assert req and "slot:qr" in req and "{{일시}}" in req
    for fact in FACTS:
        assert fact not in req
    assert all(v.rewrite for v in needs_rewrite(vs))


def test_to_findings_levels_after_rewrite():
    vs = check_contract(sanitize(f"<style>{GOOD_STYLE}.x{{animation:k 1s}}</style>{GOOD_BODY}"))
    f_before = to_findings(vs, after_rewrite=False)
    f_after = to_findings(vs, after_rewrite=True)
    assert not f_before
    assert [(f.level, f.kind) for f in f_after] == [("주의", "애니메이션")]


def test_render_violations_from_measure():
    issues = [PromoIssue(check="fit_failed", where="page", value=8), PromoIssue(check="qr_small", where="slot:qr"),
              PromoIssue(check="slot_hidden", where="fact:일시"), PromoIssue(check="contrast_css", where="title")]
    vs = render_violations(issues)
    assert [v.code for v in vs] == ["fit_failed", "qr_small", "slot_hidden"]
    assert all(v.rewrite for v in vs)
    assert render_violations([{"check": "logo_small", "where": "slot:logo", "value": 3}])[0].kind == "로고"


# ---- 잘린 응답 ------------------------------------------------------------------------------------

def test_extract_html_and_truncation():
    full = "설명\n```html\n<style>a{}</style><main>{{행사명}}</main>\n```\n끝"
    html, cut = extract_html(full)
    assert "<main>" in html and not cut
    assert extract_html(full, "length")[1] is True
    assert extract_html("```html\n<style>a{}</style><main>{{행사명}}")[1] is True          # 블록·main 안 닫힘
    assert extract_html("```html\n<style>a{}<main>x</main>\n```")[1] is True              # style 안 닫힘
    assert extract_html("HTML이 없습니다") == (None, False)
    assert extract_html('<main data-role="poster">x</main>')[1] is False                  # 울타리 없이 온 경우
