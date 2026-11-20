"""현수막 품목 [이 품목만 AI 시안] — 이름 확인 없이 보낸다(2026-11-20 D4: 이름 후보 확인·가림 없음).

옛 판은 학외 공급자면 422 mask_check로 멈추고 가림 사전에 넣은 이름을 표식으로 바꿔 보냈다. 지금은 바로 받고 글을
그대로 보낸다. 프런트 MaskConfirm 판 검사는 프런트에서 그 판을 지우므로 여기서 뺐다.

값은 모두 지어낸 것이다(가상인, 052-000-0000)."""
from __future__ import annotations

from datetime import date

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from promo_poster_support import GOOD, external_settings, fake_checker, install

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "가상 AI 활용 사례 공유회", "kind": "공유회", "purpose": "사례 공유",
    "summary": "교직원이 생성형 AI 활용 사례를 나눈다.",
    "starts_at": "2026-12-10T14:00:00+09:00", "ends_at": "2026-12-10T17:00:00+09:00",
    "venue": {"name": "가상관 1층 대강당", "kind": "강당"}, "audience": {"description": "교직원", "capacity": 120},
    "organizer": {"department": "교무처"},
}
NAME = "가상인"
POSTER_INPUTS = {"brief": f"{NAME} 교수 생성형 AI 업무 활용 특강", "brief_confirmed": True,
                 "contact": "교무처 052-000-0000", "variants": 1}
ITEM = {"id": "b1", "kind": "가로 현수막", "w_mm": 5000, "h_mm": 900, "place": "정문"}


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
    s = external_settings()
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


async def test_banner_item_ai_sends_without_name_gate(client, app, monkeypatch):
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json={"items": [ITEM]})).status_code == 200
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=POSTER_INPUTS)).status_code == 200
    log, _ = install(monkeypatch, [GOOD])
    # 옛 화면이 보내던 names_confirmed는 무시한다
    r = await client.post(f"/api/events/{eid}/promo/banner/items/b1/ai", json={"names_confirmed": False})
    assert r.status_code == 202, r.text
    await manager_for(app).drain(timeout=20)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done
    assert len(log) == 1
    sent = log[0].system + "".join(m.text() for m in log[0].messages)
    assert f"{NAME} 교수 생성형 AI 업무 활용 특강" in sent     # 가림 없이 그대로(D4)
