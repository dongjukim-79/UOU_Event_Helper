"""현수막 품목 [이 품목만 AI 시안]의 이름 확인(포스터와 같은 방식).

- 백엔드: 학외 공급자면 이름 후보에서 멈추고(422 mask_check), 가림 사전(private/names.json mask)에 넣은 이름은
  llm router가 표식으로 바꿔 보낸다 — 가짜 공급자가 받은 글에 이름이 없다.
- 프런트: BannerPage의 확인 판이 공용 MaskConfirm(고른 이름을 가림 사전에 넣고 보냄)을 쓴다. '그대로 보내기'만
  있는 판이 남아 있지 않다(프런트에는 시험 도구가 없어 원본 글을 읽어 본다).

값은 모두 지어낸 것이다(가상인, 052-000-0000)."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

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
FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"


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


async def test_banner_item_ai_masks_picked_names_for_external(client, app, monkeypatch):
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    assert (await client.put(f"/api/events/{eid}/promo/banner/items", json={"items": [ITEM]})).status_code == 200
    assert (await client.put(f"/api/events/{eid}/promo/poster/inputs", json=POSTER_INPUTS)).status_code == 200
    log, _ = install(monkeypatch, [GOOD])

    # 학외 공급자: 확인하지 않은 이름 후보에서 멈춘다(아무것도 보내지 않음)
    r = await client.post(f"/api/events/{eid}/promo/banner/items/b1/ai", json={})
    assert r.status_code == 422 and r.json()["code"] == "mask_check", r.text
    assert any(c["name"] == NAME for c in r.json()["detail"])
    assert not log

    # 화면(MaskConfirm)이 하는 일: 고른 이름을 가림 사전에 넣고 names_confirmed로 다시 보낸다
    names = (await client.get(f"/api/events/{eid}/private/names")).json()
    names["mask"] = [*names.get("mask", []), NAME]
    assert (await client.put(f"/api/events/{eid}/private/names", json=names)).status_code == 200
    r = await client.post(f"/api/events/{eid}/promo/banner/items/b1/ai", json={"names_confirmed": True})
    assert r.status_code == 202, r.text
    await manager_for(app).drain(timeout=20)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done

    assert len(log) == 1
    sent = log[0].system + "".join(m.text() for m in log[0].messages)
    assert "생성형 AI 업무 활용 특강" in sent        # 행사 성격은 나갔다
    assert NAME not in sent                           # 이름은 표식으로 바뀌어 나갔다


def test_banner_page_uses_shared_mask_confirm():
    src = (FRONT / "pages" / "stage4" / "BannerPage.tsx").read_text(encoding="utf-8")
    assert re.search(r"import MaskConfirm from '\.\./doc/MaskConfirm'", src), "공용 MaskConfirm을 쓰지 않습니다"
    assert "<MaskConfirm" in src
    # 가림 사전에 넣지 않고 그대로만 보내는 옛 판이 남아 있지 않다
    assert "function NameConfirm" not in src
    assert "그대로 보내기" not in src
