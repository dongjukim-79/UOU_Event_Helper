"""현수막·배너 API 시험(docs/stage4-design.md 7-2 현수막 몫). 라우터는 main.py에 아직 등록하지 않았으므로 시험 앱에 붙인다.

렌더·지시서 PDF는 가짜로 바꾼 경우와, 브라우저가 있을 때 한 번만 실제로 돈다. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import Settings
from app.exporter.pdf import find_browser
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.promo import banner as bn
from app.promo import banner_api
from app.promo import store as ps

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "가상 연구성과 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "가상지원팀"},
    "modules": ["schedule", "poster", "banner"],   # 일정표는 이 행사에서 고른 모듈의 업무만 보인다
}
ITEMS = {"items": [
    {"id": "s", "kind": "가로 현수막", "w_mm": 5000, "h_mm": 900, "place": "가상관 정문", "finishing": ["열재단", "아일렛"]},
    {"id": "p", "kind": "포토존", "w_mm": 2400, "h_mm": 2400, "place": "로비"},
]}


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
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "poster,banner")


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 1)
    # 4단계 라우터는 main.create_app이 SPA 폴백보다 먼저 등록한다(통합).
    a.state.events_root = root
    return a


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app) -> tuple[str, Path]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = next(p for p in app.state.events_root.iterdir() if p.is_dir())
    return eid, folder


async def _tasks(client, eid) -> dict:
    return {t["key"]: t["status"] for t in (await client.get(f"/api/events/{eid}/schedule")).json()["tasks"]}


async def test_closed_module_is_404(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "poster")
    for path in (f"/api/events/{eid}/promo/banner", f"/api/events/{eid}/promo/banner/order", "/api/promo/banner/presets"):
        assert (await client.get(path)).status_code == 404


async def test_items_status_review_flow(client, app):
    eid, folder = await _event(client, app)
    pre = (await client.get("/api/promo/banner/presets")).json()
    assert len(pre["presets"]) == 11 and pre["vendor_checks"] == ["오탈자", "날짜요일", "수량", "사이즈"]
    r = await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["module"] == "banner" and [i["status"] for i in v["inputs"]["items"]] == ["준비", "준비"]
    assert any("시안 파일" in f["message"] for f in v["findings"])
    tasks = await _tasks(client, eid)
    assert tasks["banner_items"] == "진행 중" and tasks["promo"] == "예정" and tasks["banner_order"] == "예정"
    # 상태: 확인 4항목 없이 확정 → 저장하되 주의
    r = await client.put(f"/api/events/{eid}/promo/banner/items/s/status",
                         json={"status": "확정", "vendor_checks": {"오탈자": True}})
    assert r.status_code == 200
    assert any(f["kind"] == "지시서 빈칸" and "업체 시안 확인" in f["message"] for f in r.json()["findings"])
    # 품목표 다시 저장해도 상태·확인 칸은 디스크 값
    r = await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)
    s = r.json()["inputs"]["items"][0]
    assert s["status"] == "확정" and s["vendor_checks"]["오탈자"] is True
    bad = await client.put(f"/api/events/{eid}/promo/banner/items/s/status", json={"status": "끝"})
    assert bad.status_code == 422
    assert (await client.put(f"/api/events/{eid}/promo/banner/items/zz/status",
                             json={"status": "의뢰"})).status_code == 404
    rv = (await client.get(f"/api/events/{eid}/promo/banner/items/s/review")).json()
    assert rv["size"] == "5000×900mm" and rv["checks"]["오탈자"] is True
    assert any("가상 연구성과 공유회" in x for x in rv["manuscript"])
    bad = await client.put(f"/api/events/{eid}/promo/banner/items",
                           json={"items": [{"id": "a/b", "kind": "X배너", "w_mm": 600, "h_mm": 1800}]})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid"


async def test_order_get_put_and_checks(client, app):
    eid, _ = await _event(client, app)
    await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)
    v = (await client.get(f"/api/events/{eid}/promo/banner/order")).json()
    assert v["order"]["draft_due"] is None and v["mail_text"].startswith("제목:")
    assert v["notices"] == ["교내 게시 장소·승인: [확인 필요]"]
    r = await client.put(f"/api/events/{eid}/promo/banner/order",
                         json={"draft_due": "2026-11-20", "install_on": "2026-11-13", "contact_line": "가상 010-0000-0000",
                               "post_from": "2026-11-01", "post_to": "2026-12-31"})
    kinds = {f["kind"] for f in r.json()["findings"]}
    assert {"지시서 일정", "문의처", "게시 기간"} <= kinds
    assert (await client.put(f"/api/events/{eid}/promo/banner/order", json={"draft_due": "어제"})).status_code == 422


async def test_order_export_fake_pdf(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)
    import app.printing.html_pdf as hp
    monkeypatch.setattr(hp, "html_to_pdf", lambda html, out, **k: Path(out).write_bytes(b"%PDF-1.4 fake"))
    r = await client.post(f"/api/events/{eid}/promo/banner/order/export")
    assert r.status_code == 200, r.text
    v = r.json()
    assert sorted(v["changed_items"]) == ["p", "s"]
    assert [f["format"] for f in v["files"]] == ["pdf", "txt", "zip"]
    assert {i.status for i in ps.read_inputs(folder, "banner").items} == {"의뢰"}
    assert (await _tasks(client, eid))["banner_order"] == "진행 중"
    assert (ps.exports_dir(folder, "banner") / "발주지시서_2026-12-04_붙임.zip").is_file()
    # 다시 내보내도 '의뢰'인 품목은 그대로, 파일은 새 이름
    v2 = (await client.post(f"/api/events/{eid}/promo/banner/order/export")).json()
    assert v2["changed_items"] == [] and v2["files"][0]["file"] == "발주지시서_2026-12-04_02.pdf"


async def test_render_job_fake(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)
    assert (await client.post(f"/api/events/{eid}/promo/banner/items/render",
                              json={"items": ["p"]})).status_code == 422          # 포토존은 시안 없음
    calls = []

    def fake(event, folder_, settings, targets, tmp, **kw):
        calls.append([n for n, _ in targets])
        return []
    monkeypatch.setattr(bn, "render_items", fake)
    from app.printing import fonts
    monkeypatch.setattr(fonts, "resolve_vendor",
                        lambda s: fonts.FontChoice(label="가짜", faces=[], sha256="a" * 64, kind="pretendard"))
    r = await client.post(f"/api/events/{eid}/promo/banner/items/render", json={})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "promo" and job["module_id"] == "banner"
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done", done
    assert calls == [[1]]
    meta = ps.read_meta(folder, "banner")
    assert meta is not None and "@inputs" in meta.field_hashes


async def test_render_and_export_real(client, app):
    if not find_browser().ok:
        pytest.skip("렌더 브라우저 없음")
    eid, folder = await _event(client, app)
    await client.put(f"/api/events/{eid}/promo/banner/items", json=ITEMS)
    job = (await client.post(f"/api/events/{eid}/promo/banner/items/render", json={})).json()
    await manager_for(app).drain(timeout=120)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done", done
    view = (await client.get(f"/api/events/{eid}/promo/banner")).json()
    assert [f["format_id"] for f in view["formats"]] == ["item_s"]
    assert {f["file"] for f in view["files"]} == {"현수막_01_5000x900_1-10.pdf", "현수막_01_5000x900.png",
                                                 "현수막_01_5000x900_문구.txt"}
    assert not any("시안 파일" in f["message"] for f in view["findings"])
    v = (await client.post(f"/api/events/{eid}/promo/banner/order/export")).json()
    assert "현수막_01_5000x900_1-10.pdf" in v["mail_text"]
    assert not [f for f in v["findings"] if f["level"] == "오류" and f["kind"] in ("필수 사실 누락", "요일")]
