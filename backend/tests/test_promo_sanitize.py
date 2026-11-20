"""4단계 정제기(app/promo/sanitize.py) — docs/stage4-design.md 2-5 '코드가 하는 것', 9장 '정제기'."""
from __future__ import annotations

import pytest

from app.promo.sanitize import (
    PromoHtmlError, parse_stylesheet, sanitize, sanitize_css, sanitize_style_attr, serialize, tokenize,
)

MAIN = '<main data-role="poster"><h1 data-role="title">{{행사명}}</h1>{body}</main>'


def run(body: str = "", css: str = "") -> object:
    raw = (f"<style>{css}</style>" if css else "") + MAIN.replace("{body}", body)
    return sanitize(raw)


# ---- HTML -----------------------------------------------------------------------------------

def test_script_and_event_handlers_removed():
    r = run('<div onclick="alert(1)" onmouseover="x()">글</div><script>alert(1)</script><p>뒤</p>')
    assert "script" not in r.html.lower() and "onclick" not in r.html and "alert" not in r.html
    assert "<p>뒤</p>" in r.html            # 스크립트 뒤 내용은 살아남는다
    assert r.removed["script"] == 3


def test_javascript_and_external_src_href_removed():
    r = run('<a href="javascript:alert(1)">링크</a><img src="https://example.com/a.png">'
            '<link rel="stylesheet" href="https://example.com/x.css"><iframe src="https://example.com">x</iframe>'
            '<embed src="https://example.com/e"><div>끝</div>')
    low = r.html.lower()
    for bad in ("javascript", "<img", "<link", "<iframe", "<embed", "example.com"):
        assert bad not in low
    assert "링크" in r.html and "<div>끝</div>" in r.html
    assert r.removed["external"] >= 4


def test_document_wrappers_stripped_but_head_style_kept():
    raw = ('<!doctype html><html><head><meta charset="utf-8"><title>제목</title>'
           '<style>.a{color:var(--c-ink)}</style></head><body>' + MAIN.replace("{body}", "") + "</body></html>")
    r = sanitize(raw)
    assert r.html.startswith("<style>.a{color:var(--c-ink)}</style><main")
    assert "<html" not in r.html and "<head" not in r.html and "<title" not in r.html and "doctype" not in r.html.lower()


def test_roles_slots_em_and_inline_markup_kept():
    r = run('<div data-role="subtitle"><span class="ai" data-em>AI</span> 활용<br><strong>사례</strong></div>'
            '<div data-slot="logo"></div><div data-slot="qr"></div><span class="fact" data-fact="일시">x</span>')
    assert '<span class="ai" data-em>AI</span>' in r.html
    assert "<br>" in r.html and "<strong>사례</strong>" in r.html
    assert 'data-slot="logo"' in r.html and 'data-slot="qr"' in r.html
    assert r.fact_spans == 1 and r.markers == ["행사명"]


def test_text_is_escaped():
    r = run("<p>&lt;script&gt;alert(1)&lt;/script&gt; &amp; {{일시}}</p>")
    assert "&lt;script&gt;" in r.html and "<script" not in r.html
    assert "{{일시}}" in r.html


# ---- CSS ------------------------------------------------------------------------------------

def test_css_escape_tricks_are_decoded_then_removed():
    css = sanitize_css(r".a{background:\75 rl(https://example.com/x.png);color:var(--c-ink)} @\69mport 'https://example.com/a.css';"
                       r" .b{background:\000075rl(  'https://example.com/y' )}")
    assert "example.com" not in css and "import" not in css.lower()
    assert ".a{color:var(--c-ink)}" in css


def test_image_set_and_quoted_urls_removed():
    removed = {}
    from collections import Counter
    c = Counter()
    css = sanitize_css('.a{background-image:image-set("https://example.com/a.png" 1x);color:var(--c-ink)}'
                       '.b{content:"https://example.com/z"}.c{content:"→"}', c)
    assert "example.com" not in css
    assert '.c{content:"→"}' in css and c["external"] == 2
    del removed


def test_at_rules_only_media_print_survives():
    from collections import Counter
    c = Counter()
    css = sanitize_css("@import url(a.css);@font-face{font-family:x;src:url(a.ttf)}@page{size:A4}"
                       "@keyframes k{from{opacity:0}}@supports (display:grid){.s{display:grid}}"
                       "@media screen{.m{color:red}}@media print{.p{display:none}}.ok{display:block}", c)
    assert css == "@media print{.p{display:none}}.ok{display:block}"
    assert c["external"] == 2 and c["page"] == 1 and c["keyframes"] == 1 and c["at_rule"] == 2


def test_functions_allow_list():
    from collections import Counter
    c = Counter()
    css = sanitize_css(".a{width:calc(var(--u) * 3);height:min(10%, max(1em, clamp(1em, 2em, 3em)))}"
                       ".b{grid-template-columns:repeat(2, minmax(0, 1fr));transform:rotate(-8deg) translateX(1em)}"
                       ".c{background:linear-gradient(red, blue)}.d{width:attr(data-w)}.e{fill:url(#grad)}"
                       ".f{fill:url('#g2')}.g{mask:url(https://example.com/m.svg#x)}", c)
    assert ".a{" in css and ".b{" in css and ".e{fill:url(#grad)}" in css and ".f{fill:url(\"#g2\")}" in css
    assert ".c{" not in css and ".d{" not in css and ".g{" not in css
    assert c["gradient"] == 1 and c["function"] == 1 and c["external"] == 1


def test_animation_transition_filter_declarations_removed_and_counted():
    from collections import Counter
    c = Counter()
    css = sanitize_css(".a{animation:k 1s;-webkit-animation-name:k;transition:all .3s;filter:blur(2px);"
                       "backdrop-filter:blur(1px);color:var(--c-ink)}", c)
    assert css == ".a{color:var(--c-ink)}"
    assert c["animation"] == 3 and c["filter"] == 2


def test_style_attribute_gets_same_sanitizer():
    r = run('<div style="background:url(https://example.com/a.png);color:var(--t-fg);animation:x 1s;'
            'background-image:\\75 rl(//example.com/b.png)">글</div>')
    assert 'style="color:var(--t-fg)"' in r.html
    assert "example.com" not in r.html
    assert sanitize_style_attr("width:var(--u);height:url(x)") == "width:var(--u)"


def test_closing_style_tag_cannot_be_injected_through_css_strings():
    css = sanitize_css('.a{content:"</style><script>alert(1)</script>"}')
    assert "</style" not in css.lower() and "<script" not in css.lower()


def test_tokenizer_roundtrip_keeps_custom_properties_and_important():
    css = sanitize_css(":root{--t-bg:var(--c-primary);--t-deco:band}.x{color:var(--t-fg) !important}")
    assert ":root{--t-bg:var(--c-primary);--t-deco:band}" in css
    assert ".x{color:var(--t-fg) !important}" in css
    assert serialize(tokenize("a > b:not(.c)")) == "a > b:not(.c)"
    rules = parse_stylesheet("@media print{.p{display:none}}")
    assert rules[0].at == "media" and rules[0].rules[0].selector == ".p"


# ---- SVG ------------------------------------------------------------------------------------

def test_svg_allow_list_rebuild():
    r = run('<svg viewBox="0 0 10 10" onload="x()"><image href="https://example.com/a.png"/>'
            '<use href="#a"/><use xlink:href="https://example.com/s.svg#b"/><text x="0">글</text>'
            '<foreignObject><div>fo</div></foreignObject><rect width="10" height="10" fill="url(https://example.com/x)"/>'
            '<circle cx="5" cy="5" r="2" fill="url(#g)"/><path d="M0 0L1 1" stroke="#000"/>'
            '<linearGradient id="g"><stop offset="0"/></linearGradient><polygon points="0,0 1,1 1,0"/></svg>')
    h = r.html
    assert 'viewBox="0 0 10 10"' in h                 # 대소문자 보존
    assert '<use href="#a" />' in h
    assert "example.com" not in h and "<image" not in h and "<text" not in h and "foreignObject" not in h
    assert "fo" not in h.replace("foreign", "")
    assert '<circle cx="5" cy="5" r="2" fill="url(#g)" />' in h
    assert "<path" in h and "<polygon" in h
    assert "linearGradient" not in h                  # 질문 8: 그라디언트 쓰지 않음
    assert r.removed["gradient"] >= 1


def test_unclosed_svg_image_does_not_swallow_rest():
    r = run('<svg viewBox="0 0 1 1"><image href="https://example.com/a.png"><rect width="1" height="1"/></svg>'
            '<div data-slot="qr">뒤</div>')
    assert 'data-slot="qr"' in r.html and "<rect" in r.html


# ---- 422 promo_html ----------------------------------------------------------------------------

def test_no_main_after_sanitize_is_promo_html_error():
    with pytest.raises(PromoHtmlError) as e:
        sanitize("<div>{{행사명}}</div><script><main></main></script>")
    assert e.value.code == "promo_html" and e.value.status == 422


def test_no_markers_is_promo_html_error():
    with pytest.raises(PromoHtmlError):
        sanitize('<main data-role="poster"><h1 data-role="title">표식 없음</h1></main>')
    # data-fact 조각만 있어도 된다(사용자 원문·현재본)
    sanitize('<main data-role="poster"><span class="fact" data-fact="행사명">x</span></main>')
    # 검사 없이 쓰는 경우
    assert sanitize("<div>x</div>", require=False).main_count == 0
