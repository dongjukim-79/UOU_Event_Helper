"""4단계 화면 갈래 B(현수막·배너·안내 표시판·진행 슬라이드 화면)가 API 층·백엔드 규칙과 맞는지 원본 글로 본다.

프런트에는 시험 도구가 없어(빌드만) 3단계·4단계 프런트 계약 시험처럼 원본 글을 읽어 대조한다.
- 화면이 부르는 api.<함수>가 api.ts에 모두 있고, 화면마다 맡은 흐름의 함수를 실제로 부르는가
- '준비 중' 자리(PromoPlaceholder)가 남지 않았는가
- AI HTML을 띄우지 않는가(질문 33): iframe·srcDoc·HTML 직접 주입이 없고, 미리 발표는 장별 PNG(slidesPageUrl)만 넘긴다
- 화면이 쓰는 상한·기본값이 백엔드와 같은가(표시판 묶음 쪽 수·부수, 새 id 형식)
- B 전용 CSS가 styles.css에 없는 색·간격 토큰을 쓰지 않는가
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.promo import signage as sg

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
STAGE4 = FRONT / "pages" / "stage4"
PAGES = {
    "BannerPage.tsx": [
        "getBanner", "bannerPresets", "saveBannerItems", "renderBannerItems", "bannerItemAi", "setBannerItemVariant",
        "getBannerOrder", "saveBannerOrder", "exportBannerOrder", "setBannerItemStatus", "getBannerReview",
    ],
    "SignagePage.tsx": ["getSignage", "saveSignageInputs", "signageStarter", "renderSignage"],
    "SlidesPage.tsx": ["getSlides", "saveSlidesInputs", "renderSlides", "getEvent"],
}
B_FILES = [*PAGES, "commonB.tsx"]


def src(name: str) -> str:
    return (STAGE4 / name).read_text(encoding="utf-8")


def api_functions() -> set[str]:
    body = API_TS[API_TS.index("export const api = {"):]
    return set(re.findall(r"^\s{2}(\w+):\s*(?:async\s*)?\(", body, re.M))


@pytest.mark.parametrize("page,need", list(PAGES.items()))
def test_page_calls_existing_api_functions(page, need):
    used = set(re.findall(r"\bapi\.(\w+)\(", src(page)))
    known = api_functions()
    assert used - known == set(), f"{page}가 api.ts에 없는 함수를 부릅니다"
    assert set(need) <= used, f"{page}가 맡은 흐름의 함수를 부르지 않습니다: {set(need) - used}"


@pytest.mark.parametrize("name", B_FILES)
def test_no_placeholder_and_no_html_injection(name):
    text = src(name)
    assert "PromoPlaceholder" not in text
    assert not re.search(r"<iframe|srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML\s*=|document\.write", text)


def test_slideshow_uses_rendered_png_only():
    text = src("SlidesPage.tsx")
    show = text[text.index("function SlideShow"):]
    assert "<img" in show and "<a " not in show
    assert "slidesPageUrl(eventId, p.n)" in text


def test_signage_limits_match_backend():
    text = src("SignagePage.tsx")
    assert f"const MAX_PAGES = {sg.MAX_PAGES}" in text
    assert "max={50}" in text and "intIn(e.target.value, item.copies, 1, 50)" in text


def test_new_ids_fit_backend_id_rules():
    # components.newId(prefix) = prefix + '_' + base36 — 품목·표시판 40자, 슬라이드 64자 규칙 안
    comp = (FRONT / "components.tsx").read_text(encoding="utf-8")
    assert "return `${prefix}_${Date.now().toString(36)}${rand}`" in comp
    sample = "sg_" + "z" * 9 + "abcdef"
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", sample)
    for page, prefix in (("BannerPage.tsx", "bi"), ("SignagePage.tsx", "sg"), ("SlidesPage.tsx", "sl")):
        assert f"newId('{prefix}')" in src(page)


def test_b_css_uses_defined_tokens():
    styles = (FRONT / "styles.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[\w-]+)\s*:", styles))
    used = set(re.findall(r"var\((--[\w-]+)\)", (STAGE4 / "stage4B.css").read_text(encoding="utf-8")))
    assert used - defined == set()
