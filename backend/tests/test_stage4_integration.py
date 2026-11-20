"""4단계 통합 시험 — main.py 라우터 등록·모듈 플래그·화면 응답 헤더(질문 33)·현수막 품목 AI 시안·갈래 사이 이음매.

값은 모두 지어낸 것이다(052-000-0000, 가상NN). AI는 대본 공급자, 렌더 검사는 가짜를 넣는다."""
from __future__ import annotations

from datetime import date

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import PROMO_FORMATS, BannerInputs, BannerItem, PromoMeta, PromoVariant
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.promo import formats as pf
from app.promo import render as R
from app.promo import store as ps
from promo_poster_support import GOOD, fake_checker, install, compat_settings

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
ALL = "poster,banner,signage,slides"
EVENT = {
    "title": "가상 AI 활용 사례 공유회", "kind": "공유회", "purpose": "사례 공유",
    "summary": "교직원이 생성형 AI 활용 사례를 나눈다.",
    "starts_at": "2026-12-10T14:00:00+09:00", "ends_at": "2026-12-10T17:00:00+09:00",
    "venue": {"name": "가상관 1층 대강당", "kind": "강당"}, "audience": {"description": "교직원", "capacity": 120},
    "organizer": {"department": "교무처"},
    "program": [{"start": "14:00", "title": "개회"}, {"start": "14:20", "title": "사례 발표", "owner": "가상01"}],
}
POSTER_INPUTS = {"brief": "교직원 생성형 AI 업무 활용 사례 공유", "brief_confirmed": True,
                 "contact": "교무처 052-000-0000", "variants": 1}
ITEM = {"id": "b1", "kind": "가로 현수막", "w_mm": 5000, "h_mm": 900, "place": "가상관 정문"}


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def open_modules(monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", ALL)


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    s = compat_settings()
    s.events_root = str(root)
    settings_mod.save(s, cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 20)
    a.state.events_root = root
    a.state.promo_checker = fake_checker()
    return a


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app):
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = next(p for p in app.state.events_root.iterdir() if p.is_dir())
    return eid, folder


# ---- 등록 ------------------------------------------------------------------------------------

EXPECTED = [
    ("GET", "/api/events/{event_id}/promo/poster"),
    ("GET", "/api/events/{event_id}/promo/poster/current"),
    ("POST", "/api/events/{event_id}/promo/poster/variants"),
    ("POST", "/api/events/{event_id}/promo/poster/render"),
    ("GET", "/api/events/{event_id}/promo/poster/files/{name}"),
    ("GET", "/api/promo/signatures"),
    ("GET", "/api/promo/banner/presets"),
    ("GET", "/api/events/{event_id}/promo/banner"),
    ("PUT", "/api/events/{event_id}/promo/banner/items"),
    ("POST", "/api/events/{event_id}/promo/banner/items/render"),
    ("POST", "/api/events/{event_id}/promo/banner/items/{item_id}/ai"),
    ("PUT", "/api/events/{event_id}/promo/banner/items/{item_id}/variant"),
    ("GET", "/api/events/{event_id}/promo/banner/files/{name}"),
    ("GET", "/api/events/{event_id}/promo/banner/thumbs/{vid}.png"),
    ("POST", "/api/events/{event_id}/promo/banner/order/export"),
    ("GET", "/api/events/{event_id}/promo/signage"),
    ("POST", "/api/events/{event_id}/promo/signage/render"),
    ("GET", "/api/events/{event_id}/promo/signage/files/{name}"),
    ("GET", "/api/events/{event_id}/promo/slides/deck"),
    ("POST", "/api/events/{event_id}/promo/slides/deck/render"),
    ("GET", "/api/events/{event_id}/promo/slides/deck/files/{name}"),
]


def _flat(routes):
    """등록 순서대로 펼친다(FastAPI가 include_router를 묶음 객체로 둘 때는 그 안을 연다)."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            yield from _flat(inner.routes)
        else:
            yield r


def test_stage4_routes_registered_before_spa(app):
    order = []
    for r in _flat(app.router.routes):
        for m in getattr(r, "methods", None) or ():
            order.append((m, r.path))
    spa = order.index(("GET", "/{path:path}"))
    for key in EXPECTED:
        assert key in order, key
        assert order.index(key) < spa, key
    # 같은 메서드·경로가 두 번 등록되지 않는다(갈래 라우터 사이 충돌 없음)
    promo = [k for k in order if "/promo" in k[1]]
    assert len(promo) == len(set(promo))


async def test_all_closed_modules_404(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    for path in ("poster", "banner", "signage", "slides/deck"):
        r = await client.get(f"/api/events/{eid}/promo/{path}")
        assert r.status_code == 404, path
        assert r.json()["code"] == "not_found"
    assert (await client.get("/api/promo/banner/presets")).status_code == 404
    assert (await client.get("/api/promo/signatures?q=교무처")).status_code == 404


async def test_all_open_views_and_module_cards(client, app):
    eid, _ = await _event(client, app)
    for path, module in (("poster", "poster"), ("banner", "banner"), ("signage", "signage"), ("slides/deck", "slides")):
        r = await client.get(f"/api/events/{eid}/promo/{path}")
        assert r.status_code == 200, (path, r.text)
        assert r.json()["module"] == module
    ev = (await client.get(f"/api/events/{eid}")).json()
    cards = {m["id"]: m for m in ev.get("modules", [])}
    for m in ("poster", "banner", "signage", "slides"):
        if m in cards:
            assert cards[m]["screen"] == "promo"


# ---- 화면 응답 헤더(질문 33, 9장 '화면 응답') ------------------------------------------------------

@pytest.mark.parametrize("module,route,names", [
    ("poster", "poster", ["포스터_A4세로_01.pdf", "포스터_A4세로_01.html", "포스터_A4세로_01.zip"]),
    ("banner", "banner", ["현수막_01_5000x900_1-10.pdf", "현수막_발주_붙임_01.zip"]),
    ("slides", "slides/deck", ["진행슬라이드_01.pdf", "진행슬라이드_발표보기_01.zip"]),
    ("signage", "signage", ["표시판_A4가로_01.pdf", "표시판_A4가로_01.png"]),
])
async def test_file_responses_inline_only_pdf_png(client, app, module, route, names):
    eid, folder = await _event(client, app)
    d = ps.exports_dir(folder, module)
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_bytes(b"<html><script>alert(1)</script></html>" if n.endswith(".html") else b"x")
    for n in names:
        ext = n.rsplit(".", 1)[1]
        r = await client.get(f"/api/events/{eid}/promo/{route}/files/{n}?inline=1")
        assert r.status_code == 200, (n, r.text)
        assert r.headers["x-content-type-options"] == "nosniff"
        if ext in ("pdf", "png"):
            assert r.headers["content-disposition"].startswith("inline")
            assert r.headers["content-type"] in ("application/pdf", "image/png")
        else:
            assert r.headers["content-disposition"].startswith("attachment")
            assert r.headers["content-security-policy"].startswith("sandbox")
            assert "text/html" not in r.headers["content-type"]
        # inline을 빼면 모두 첨부 + sandbox
        r2 = await client.get(f"/api/events/{eid}/promo/{route}/files/{n}")
        assert r2.headers["content-disposition"].startswith("attachment")
        assert r2.headers["content-security-policy"].startswith("sandbox")
    bad = await client.get(f"/api/events/{eid}/promo/{route}/files/..%2Fmeta.json")
    assert bad.status_code == 404


async def test_no_promo_route_serves_text_html(app):
    """AI HTML을 앱 출처에서 문서로 띄우는 경로가 없다: 홍보물 경로의 응답 모델에 HTMLResponse가 없다."""
    from fastapi.responses import HTMLResponse
    for r in _flat(app.router.routes):
        if "/promo" in (getattr(r, "path", "") or ""):
            assert getattr(r, "response_class", None) is not HTMLResponse, r.path


# ---- 포스터: HTML 고치기 원문은 JSON으로만 ----------------------------------------------------------

async def test_get_current_source_is_json(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    assert (await client.get(f"/api/events/{eid}/promo/poster/current")).status_code == 404
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=POSTER_INPUTS)).status_code == 200
    install(monkeypatch, [GOOD])
    r = await client.post(f"/api/events/{eid}/promo/poster/variants", json={})
    assert r.status_code == 202, r.text
    await manager_for(app).drain(timeout=20)
    view = (await client.get(f"/api/events/{eid}/promo/poster")).json()
    vid = view["variants"][0]["id"]
    assert (await client.post(f"/api/events/{eid}/promo/poster/choose/{vid}", json={})).status_code == 200
    r = await client.get(f"/api/events/{eid}/promo/poster/current")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"].startswith("sandbox")
    body = r.json()
    assert "<main" in body["html"] and body["sha256"] == ps.current_sha(folder, "poster")
    # 받은 원문을 그대로 저장하면 CAS가 맞는다
    r = await client.put(f"/api/events/{eid}/promo/poster/current",
                         json={"base_sha256": body["sha256"], "html": body["html"]})
    assert r.status_code == 200, r.text


# ---- 현수막 품목 AI 시안(1-1 4번 '포스터가 없으면 띠 골격에 AI가 따로 쓴다', 질문 4·9) ------------------------

async def test_banner_item_ai_drafts_on_item_format_and_pins(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json={"items": [ITEM]})).status_code == 200
    # 행사 성격 한 줄을 확인하지 않았으면 보내지 않는다
    r = await client.post(f"/api/events/{eid}/promo/banner/items/b1/ai", json={})
    assert r.status_code == 422
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=POSTER_INPUTS)).status_code == 200
    log, _ = install(monkeypatch, [GOOD])
    r = await client.post(f"/api/events/{eid}/promo/banner/items/b1/ai", json={})
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "promo"
    await manager_for(app).drain(timeout=20)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done
    # 현수막 지침(banner/writer.md)으로 품목 치수 판형에서 썼다
    assert len(log) == 1 and "현수막·배너 시안 한 장" in log[0].system
    assert "가상관" not in log[0].system + log[0].messages[0].content   # 장소 원문은 나가지 않는다
    v = (await client.get(f"/api/events/{eid}/promo/banner")).json()
    assert len(v["variants"]) == 1 and v["variants"][0]["for_format"] == "item_b1"
    item = v["inputs"]["items"][0]
    assert item["variant_source"] == "own" and item["variant_id"] == v["variants"][0]["id"]
    thumb = await client.get(f"/api/events/{eid}/promo/banner/thumbs/{item['variant_id']}.png")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/png"
    # 고정 풀기·없는 시안 고정
    r = await client.put(f"/api/events/{eid}/promo/banner/items/b1/variant", json={"vid": None})
    assert r.status_code == 200 and r.json()["inputs"]["items"][0]["variant_source"] == "poster"
    r = await client.put(f"/api/events/{eid}/promo/banner/items/b1/variant", json={"vid": "v_없음"})
    assert r.status_code == 404
    # 시안을 만들지 않는 품목은 422
    items = {"items": [ITEM, {"id": "p1", "kind": "포토존", "w_mm": 2400, "h_mm": 1800}]}
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json=items)).status_code == 200
    assert (await client.post(f"/api/events/{eid}/promo/banner/items/p1/ai", json={})).status_code == 422
    assert (await client.post(f"/api/events/{eid}/promo/banner/items/zz/ai", json={})).status_code == 404


def test_prune_keeps_banner_item_pins(tmp_path):
    from datetime import datetime, timedelta, timezone
    folder = tmp_path
    t0 = datetime(2026, 11, 1, tzinfo=timezone(timedelta(hours=9)))
    vs = [PromoVariant(id=f"v{i}", created_at=t0 + timedelta(minutes=i), file="", sha256="", concept="")
          for i in range(5)]
    ps.write_inputs(folder, "banner", BannerInputs(items=[BannerItem(id="b1", kind="가로 현수막", w_mm=5000, h_mm=900,
                                                                     variant_source="own", variant_id="v0")]))
    meta = PromoMeta(module_id="banner", created_at=t0, files=[], field_hashes={}, variants=vs)
    dropped = ps.prune(folder, meta, keep=2)
    assert "v0" not in dropped and set(dropped) == {"v1", "v2"}


# ---- 판형 토큰: 엔진 껍데기와 자산 틀이 같은 값 ------------------------------------------------------

def _num(v: str) -> float:
    return float(v.rstrip("mptx"))


@pytest.mark.parametrize("fid", list(PROMO_FORMATS) + ["bn_5000x900", "bn_600x1800", "bn_700x1500", "bn_3600x1800"])
def test_engine_and_template_page_tokens_agree(fid):
    fmt = pf.get_format(fid)
    css = R.tokens_css(fmt, R.limits_for(fmt))
    shell = dict(p.split(":", 1) for p in css[len(":root{"):-1].split(";") if p.startswith("--"))
    for k, v in pf.format_vars(fmt).items():
        assert abs(_num(shell[k]) - _num(v)) < 1e-3, (fid, k, shell[k], v)
