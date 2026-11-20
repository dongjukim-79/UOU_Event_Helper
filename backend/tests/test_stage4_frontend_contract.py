"""4단계 프런트 API 층(frontend/src/api.ts·App.tsx·pages/stage4/)이 백엔드 계약·경로와 어긋나지 않는지 본다.

프런트에는 시험 도구가 없어(빌드만) 3단계 test_stage3_frontend_contract.py처럼 원본 글을 읽어 대조한다.
- 계약·응답·요청 모델의 필드 이름이 같은 이름의 TS interface 안에 모두 있는가
- Literal·튜플 값(모듈·틀·현수막 종류·상태·표시판·슬라이드 종류·판형 id 등)이 TS 목록에 모두 있는가
- api.ts의 4단계 호출 함수가 쓰는 (메서드, 경로)가 실제 앱 라우트에 있는가(모듈마다 고정 경로, 슬라이드는 /deck)
- App.tsx에 /events/:id/promo/:module 라우트가 있고, 행사 화면이 screen 'promo'를 홍보물 카드로 보내는가
- AI HTML을 화면에 띄우지 않는가(질문 33): 4단계 화면에 iframe·srcDoc·dangerouslySetInnerHTML이 없다
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest
from pydantic import BaseModel

from app import contracts as c
from app.main import create_app
from app.promo import banner as bn
from app.promo import banner_api, poster_api, signage_api
from app.promo import formats as pf
from app.promo import order as po
from app.promo import slides as sl

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
APP_TSX = (FRONT / "App.tsx").read_text(encoding="utf-8")
STAGE4 = FRONT / "pages" / "stage4"


def ts_interface(name: str) -> str:
    """`export interface Name { … }` 본문. 중괄호 짝을 세어 자른다."""
    m = re.search(rf"export interface {name}\b[^{{]*\{{", API_TS)
    assert m, f"api.ts에 interface {name}이 없습니다"
    depth, i = 1, m.end()
    while depth:
        ch = API_TS[i]
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
    return API_TS[m.end():i - 1]


# (pydantic 모델, TS interface 이름)
MODELS: list[tuple[type[BaseModel], str]] = [
    # 계약(contracts.py)
    (c.PromoSettings, "PromoSettings"), (c.PromoSignature, "PromoSignature"), (c.PromoInputs, "PromoInputs"),
    (c.PromoVariant, "PromoVariant"), (c.PromoIssue, "PromoIssue"), (c.PromoFormatResult, "PromoFormatResult"),
    (c.PromoExport, "PromoExport"), (c.PromoRole, "PromoRole"), (c.PromoView, "PromoView"),
    (c.BannerItem, "BannerItem"), (c.BannerInputs, "BannerInputs"), (c.OrderSheet, "OrderSheet"),
    (c.SignItem, "SignItem"), (c.SignageInputs, "SignageInputs"), (c.SlideSpec, "SlideSpec"),
    (c.SlidesInputs, "SlidesInputs"),
    # 모듈 응답(contracts.py 밖)
    (po.OrderView, "OrderView"), (bn.BannerReview, "BannerReview"), (banner_api.PresetsView, "BannerPresetsView"),
    (sl.SlidePage, "SlidePage"),
    # 포스터 요청·응답
    (poster_api.VariantsRequest, "PromoVariantsRequest"), (poster_api.ReviseRequest, "PromoReviseRequest"),
    (poster_api.ChooseRequest, "PromoChooseRequest"), (poster_api.CurrentSource, "PromoCurrentSource"),
    (poster_api.CurrentRequest, "PromoCurrentRequest"), (poster_api.RoleEdit, "PromoRoleEdit"),
    (poster_api.RolesRequest, "PromoRolesRequest"), (poster_api.OverrideEdit, "PromoOverrideEdit"),
    (poster_api.OverridesRequest, "PromoOverridesRequest"), (poster_api.RenderRequest, "PromoRenderRequest"),
    (poster_api.FormatAiRequest, "PromoFormatAiRequest"), (poster_api.FormatVariantRequest, "PromoFormatVariantRequest"),
    (poster_api.ImportRequest, "PromoImportRequest"), (poster_api.ImportView, "PromoImportView"),
    (poster_api.BriefSuggestion, "BriefSuggestion"), (poster_api.SignatureList, "SignatureList"),
    # 현수막·표시판 요청
    (banner_api.StatusBody, "BannerStatusRequest"), (banner_api.RenderBody, "BannerRenderRequest"),
    (banner_api.ItemAiBody, "BannerItemAiRequest"), (signage_api.SignageRenderRequest, "SignageRenderRequest"),
]


@pytest.mark.parametrize("model,ts_name", MODELS, ids=[t for _, t in MODELS])
def test_ts_interface_has_every_contract_field(model, ts_name):
    body = ts_interface(ts_name)
    missing = [f for f in model.model_fields if not re.search(rf"^\s*{f}\??:", body, re.M)]
    assert not missing, f"{ts_name}에 빠진 필드: {missing}"


def test_slides_view_extends_promo_view_with_its_own_fields():
    """SlidesView는 PromoView를 넓힌다 — TS도 extends PromoView로 두고 더한 필드만 적는다."""
    assert re.search(r"export interface SlidesView extends PromoView<SlidesInputs>", API_TS)
    body = ts_interface("SlidesView")
    own = set(sl.SlidesView.model_fields) - set(c.PromoView.model_fields)
    missing = [f for f in own if not re.search(rf"^\s*{f}\??:", body, re.M)]
    assert own and not missing, missing


def test_settings_carries_promo():
    """설정 화면은 ...draft로 보내므로 promo가 Settings에 있어야 저장 때 지워지지 않는다."""
    assert re.search(r"^\s*promo\?: PromoSettings", ts_interface("Settings"), re.M)


def _ts_list(name: str) -> str:
    m = re.search(rf"(?:export type {name}\s*=|export const {name}(?::[^=]+)?\s*=)([\s\S]*?)(?:\n\n|\nexport )", API_TS)
    assert m, f"api.ts에 {name}가 없습니다"
    return m.group(1)


@pytest.mark.parametrize("values,ts_list", [
    (get_args(c.PromoModule), "PROMO_MODULES"), (c.PROMO_MODULES, "PROMO_MODULES"),
    (get_args(c.PromoFrame), "PROMO_FRAMES"), (tuple(c.PROMO_FORMATS), "PROMO_FORMAT_IDS"),
    (get_args(c.BannerKind), "BANNER_KINDS"), (c.BANNER_DRAFT_KINDS, "BANNER_DRAFT_KINDS"),
    (get_args(c.BannerStatus), "BANNER_STATUSES"), (bn.STATUSES, "BANNER_STATUSES"),
    (bn.MOUNTS, "BANNER_MOUNTS"), (bn.FINISHING, "BANNER_FINISHING"), (bn.STANDS, "BANNER_STANDS"),
    (c.VENDOR_CHECKS, "VENDOR_CHECKS"),
    (get_args(c.SignKind), "SIGN_KINDS"), (get_args(c.Arrow), "ARROWS"),
    (get_args(c.SignItem.model_fields["format_id"].annotation), "SIGN_FORMAT_IDS"),
    (get_args(c.SlideKind), "SLIDE_KINDS"),
    (get_args(c.PromoVariant.model_fields["origin"].annotation), "PROMO_VARIANT_ORIGINS"),
    (get_args(c.PromoSettings.model_fields["vendor_font"].annotation), "PROMO_VENDOR_FONTS"),
])
def test_ts_lists_every_value(values, ts_list):
    body = _ts_list(ts_list)
    missing = [v for v in values if f"'{v}'" not in body]
    assert values and not missing, f"{ts_list}에 빠진 값: {missing}"


def test_label_tables_cover_values():
    for values, table in [(c.PROMO_MODULES, "PROMO_MODULE_LABELS"), (tuple(c.PROMO_FORMATS), "PROMO_FORMAT_LABELS"),
                          (get_args(c.PromoVariant.model_fields["origin"].annotation), "PROMO_VARIANT_ORIGIN_LABELS"),
                          (get_args(c.PromoSettings.model_fields["vendor_font"].annotation), "PROMO_VENDOR_FONT_LABELS")]:
        body = API_TS[API_TS.index(f"export const {table}"):]
        body = body[:body.index("\n}\n")]
        for v in values:
            assert re.search(rf"^\s*'?{re.escape(v)}'?:", body, re.M), (table, v)


def test_format_labels_match_backend_labels():
    body = API_TS[API_TS.index("export const PROMO_FORMAT_LABELS"):]
    body = body[:body.index("\n}\n")]
    for fid, f in c.PROMO_FORMATS.items():
        assert f"{fid}: '{f.label}'" in body, fid


def test_banner_item_format_id_rule_matches_backend():
    """품목 판형 id(item_<품목 id>) 규칙이 promo/formats.item_format_id와 같다 — 결과·고정 시안을 품목에 잇는 열쇠."""
    assert pf._ID_SAFE.pattern == r"[^A-Za-z0-9_-]"
    fn = API_TS[API_TS.index("export function bannerItemFormatId"):]
    fn = fn[:fn.index("\n}\n")]
    assert "/[^A-Za-z0-9_-]/g" in fn and ".slice(0, 40)" in fn and "'item_'" in fn and "'x'" in fn
    item = c.BannerItem(id="bi_ab-12", kind="X배너", w_mm=600, h_mm=1800)
    assert pf.item_format_id(item) == "item_bi_ab-12"


# 4단계 호출 함수 → (메서드, 백엔드 라우트). 함수가 api.ts에 있고 라우트가 앱에 있어야 한다.
P = "/api/events/{event_id}/promo"
CALLS = {
    "promoSignatures": ("GET", "/api/promo/signatures"),
    "getPoster": ("GET", f"{P}/poster"),
    "getPosterInputs": ("GET", f"{P}/poster/inputs"),
    "savePosterInputs": ("PUT", f"{P}/poster/inputs"),
    "posterBriefSuggestion": ("GET", f"{P}/poster/brief-suggestion"),
    "posterVariants": ("POST", f"{P}/poster/variants"),
    "posterRevise": ("POST", f"{P}/poster/revise"),
    "posterFormatAi": ("POST", f"{P}/poster/formats/{{fid}}/ai"),
    "posterChoose": ("POST", f"{P}/poster/choose/{{vid}}"),
    "getPosterCurrent": ("GET", f"{P}/poster/current"),
    "savePosterCurrent": ("PUT", f"{P}/poster/current"),
    "savePosterRoles": ("PUT", f"{P}/poster/roles"),
    "savePosterOverrides": ("PUT", f"{P}/poster/formats/{{fid}}/overrides"),
    "setPosterFormatVariant": ("PUT", f"{P}/poster/formats/{{fid}}/variant"),
    "renderPoster": ("POST", f"{P}/poster/render"),
    "importPoster": ("POST", f"{P}/poster/import"),
    "bannerPresets": ("GET", "/api/promo/banner/presets"),
    "getBanner": ("GET", f"{P}/banner"),
    "saveBannerItems": ("PUT", f"{P}/banner/items"),
    "setBannerItemStatus": ("PUT", f"{P}/banner/items/{{item}}/status"),
    "getBannerReview": ("GET", f"{P}/banner/items/{{item}}/review"),
    "bannerItemAi": ("POST", f"{P}/banner/items/{{item}}/ai"),
    "setBannerItemVariant": ("PUT", f"{P}/banner/items/{{item}}/variant"),
    "renderBannerItems": ("POST", f"{P}/banner/items/render"),
    "getBannerOrder": ("GET", f"{P}/banner/order"),
    "saveBannerOrder": ("PUT", f"{P}/banner/order"),
    "exportBannerOrder": ("POST", f"{P}/banner/order/export"),
    "getSignage": ("GET", f"{P}/signage"),
    "getSignageInputs": ("GET", f"{P}/signage/inputs"),
    "saveSignageInputs": ("PUT", f"{P}/signage/inputs"),
    "signageStarter": ("GET", f"{P}/signage/starter"),
    "renderSignage": ("POST", f"{P}/signage/render"),
    "getSlides": ("GET", f"{P}/slides/deck"),
    "saveSlidesInputs": ("PUT", f"{P}/slides/deck/inputs"),
    "renderSlides": ("POST", f"{P}/slides/deck/render"),
    "getJob": ("GET", "/api/jobs/{job_id}"),
    "cancelJob": ("DELETE", "/api/jobs/{job_id}"),
}

# URL 도우미(GET) — 모듈마다 실제 파일·썸네일·장 PNG 경로가 있어야 한다
URL_ROUTES = [
    f"{P}/poster/files/{{name}}", f"{P}/banner/files/{{name}}", f"{P}/signage/files/{{name}}",
    f"{P}/slides/deck/files/{{name}}", f"{P}/poster/thumbs/{{vid}}.png", f"{P}/banner/thumbs/{{vid}}.png",
    f"{P}/slides/deck/pages/{{n}}.png",
]


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


@pytest.fixture(scope="module")
def routes(tmp_path_factory) -> set[tuple[str, str]]:
    tmp = tmp_path_factory.mktemp("s4front")
    app = create_app(config_dir=tmp, token="t", port=8765, frontend_dist=tmp / "no-dist")
    out = set()
    for r in app.router.routes:
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            for m in getattr(x, "methods", None) or ():
                out.add((m, _norm(x.path)))
    return out


def test_every_stage4_call_hits_a_real_route(routes):
    for fn, (method, path) in CALLS.items():
        assert re.search(rf"^\s*{fn}: ", API_TS, re.M), f"api.ts에 {fn}이 없습니다"
        assert (method, _norm(path)) in routes, f"{fn}: {method} {path} 라우트가 앱에 없습니다"


def test_stage4_calls_use_the_declared_method():
    for fn, (method, _) in CALLS.items():
        m = re.search(rf"^\s*{fn}: [\s\S]*?(?=^\s*(?://|\w+: |\}}))", API_TS, re.M)
        assert m, fn
        assert f"'{method}'" in m.group(0), f"{fn}은 {method}로 불러야 합니다"


def test_url_helpers_hit_real_routes(routes):
    for path in URL_ROUTES:
        assert ("GET", _norm(path)) in routes, path
    for fn in ("promoFileUrl", "promoThumbUrl", "slidesPageUrl"):
        assert f"export function {fn}(" in API_TS, fn
    # 슬라이드만 …/slides/deck 아래다(공용 {module} 경로 없음)
    body = API_TS[API_TS.index("function promoPath("):]
    body = body[:body.index("\n}\n")]
    assert "module === 'slides'" in body and "/deck" in body and "/promo/${module}" in body
    assert "/thumbs/" in API_TS and "/pages/${n}.png" in API_TS


def test_ts_error_codes_match_backend():
    """화면이 가려 읽는 오류 코드(409 conflict·promo_no_variant·job, 422 promo_fact_leak·promo_html)."""
    for code in ("conflict", "promo_no_variant", "promo_fact_leak", "promo_html", "job"):
        assert f"e.code === '{code}'" in API_TS, code
    src = (Path(poster_api.__file__)).read_text(encoding="utf-8")
    for code in ('"conflict"', '"promo_html"', '"promo_fact_leak"'):
        assert code in src, code


# ---- 라우트·화면 --------------------------------------------------------------------------

def test_app_declares_promo_route_before_fallback():
    fallback = APP_TSX.index('path="*" element={<Navigate to="/" replace />}')
    i = APP_TSX.find('path="/events/:id/promo/:module"')
    assert i != -1 and i < fallback
    assert "import PromoPage from './pages/stage4/PromoPage'" in APP_TSX
    # 홍보물 화면도 '행사 목록' 메뉴를 밝힌다
    assert r"\/promo\/[^/]+" in APP_TSX


def test_registry_promo_modules_route_to_promo_screen():
    """등록부의 4단계 모듈은 모두 screen 'promo'이고, moduleScreenPath가 /promo/<모듈>로 보낸다."""
    from app.modules.registry import all_modules
    stage4 = [m for m in all_modules() if m.stage == 4]
    assert {m.id for m in stage4} == set(c.PROMO_MODULES)
    assert all(m.screen == "promo" for m in stage4)
    body = API_TS[API_TS.index("export function moduleScreenPath"):]
    body = body[:body.index("\n}\n")]
    assert "case 'promo'" in body and "/promo/${enc(m.id)}" in body
    # 화면 입구가 모듈 4개를 모두 고른다
    page = (STAGE4 / "PromoPage.tsx").read_text(encoding="utf-8")
    for mid in c.PROMO_MODULES:
        assert f"case '{mid}'" in page, mid


def test_stage4_page_files_exist():
    for name in ("PromoPage", "PosterPage", "BannerPage", "SignagePage", "SlidesPage", "PromoModuleCard", "common"):
        assert (STAGE4 / f"{name}.tsx").is_file(), name


def test_event_page_sends_promo_screen_to_promo_card():
    src = (FRONT / "pages" / "EventPage.tsx").read_text(encoding="utf-8")
    assert "import PromoModuleCard from './stage4/PromoModuleCard'" in src
    i = src.index("m.screen === 'promo' ?")
    # 3단계 카드(m.screen 일반 분기)보다 먼저 고른다
    assert i < src.index("<Stage3ModuleCard")


def test_settings_page_edits_vendor_font_and_post_approval():
    src = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")
    assert "vendor_font" in src and "post_approval" in src
    assert "brand_font_dir" in src   # 윤고딕 경로는 이 설정 하나로만 받는다(저장소에 서체를 넣지 않음)
    # 기본값 표가 백엔드 기본값과 같다
    d = c.PromoSettings()
    assert f"vendor_font: '{d.vendor_font}'" in src
    assert f"variant_keep: {d.variant_keep}" in src


def test_stage4_screens_never_render_ai_html():
    """질문 33 — 4단계 화면은 AI HTML을 앱 출처에 띄우지 않는다. 미리보기는 서버 PNG(<img>)·PDF(새 창)만."""
    banned = re.compile(r"<iframe|srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML\s*=|document\.write")
    for p in sorted(STAGE4.glob("*.tsx")):
        hits = banned.findall(p.read_text(encoding="utf-8"))
        assert not hits, f"{p.name}: {hits}"
    # HTML 파일 주소를 inline으로 만들지 않는다 — promoFileUrl의 inline은 PDF·PNG를 볼 때만
    common = (STAGE4 / "common.tsx").read_text(encoding="utf-8")
    assert "promoFileUrl(eventId, module, file, true)" in common   # PdfOpenLink(PDF만)
