"""개인정보 삭제 API 시험(docs/stage3-design.md 7-2). 라우터는 main.py에 아직 등록하지 않았으므로 시험 앱에 직접 붙인다.

값은 모두 지어낸 것이다(이름 '가상NN'꼴, 전화 010-0000-xxxx, 메일 example.com).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import privacy
from app import settings as settings_mod
from app.contracts import Attendee, PrivateNames, Profile, RosterFile, Settings
from app.main import HEADER, create_app
from app.privacy import api as privacy_api
from app.privacy import purge as pg

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
}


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
def open_modules(monkeypatch):
    # 명단·개인정보 API는 3단계 명단 모듈이 열려야 쓴다(registry.require_enabled('@roster'))
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "roster")


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


class FakeJobs:
    def __init__(self):
        self.active: list = []

    def list_event(self, event_id, include_finished=False):
        return list(self.active)

    def cancel_all(self):
        pass


@pytest.fixture
def ctx(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root), profile=Profile(department="가상지원팀")), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 12, 12)
    app.state.jobs = FakeJobs()
    app.include_router(privacy_api.router)
    spa = [r for r in app.router.routes if getattr(r, "path", "") == "/{path:path}"]
    for r in spa:
        app.router.routes.remove(r)
        app.router.routes.append(r)
    client = TestClient(app, base_url=BASE, headers={HEADER: TOKEN})
    r = client.post("/api/events", json=EVENT)
    assert r.status_code == 201
    eid = r.json()["event"]["id"]
    folder = next(p for p in root.iterdir() if p.is_dir())
    names = PrivateNames(guests={1: "가상일"})
    (folder / "private" / "names.json").write_text(names.model_dump_json(), encoding="utf-8")
    roster = RosterFile(attendees=[Attendee(id="a_1", name="가상일", guest_no=1, phone="010-0000-0001",
                                            email="g1@example.com"),
                                   Attendee(id="a_2", name="가상오", phone="010-0000-0002")])
    privacy.roster_path(folder).parent.mkdir(parents=True, exist_ok=True)
    privacy.roster_path(folder).write_text(roster.model_dump_json(), encoding="utf-8")
    doc = folder / "outputs" / "press" / "document.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("가상일 님과 가 상 오 님이 참석했다.\n", encoding="utf-8")
    scan = privacy.retained_dir(folder) / "signin" / "signin_a.pdf"
    scan.parent.mkdir(parents=True)
    scan.write_bytes(b"%PDF scan")
    return client, app, eid, folder


def test_get_privacy_view_has_no_values(ctx):
    client, _, eid, _ = ctx
    r = client.get(f"/api/events/{eid}/privacy")
    assert r.status_code == 200
    body = r.json()
    assert body["confirm_phrase"] == pg.CONFIRM_PHRASE
    assert body["state"]["contact_deadline"] == "2026-12-09"
    assert body["default_deadline"] == "2026-12-23"
    assert any("차량번호·연락처 파기 기한" in a for a in body["alerts"])      # 12-12 > 12-09
    assert {i["scope"] for i in body["items"]} >= set(pg.ALL_SCOPES) - {pg.SCOPE_OTHER}
    assert body["retained"][0]["path"] == "signin/signin_a.pdf" and body["retained"][0]["retain_until"] is None
    for v in ("가상일", "가상오", "010-0000", "example.com"):
        assert v not in r.text


def test_settled_and_clear(ctx):
    client, _, eid, _ = ctx
    r = client.post(f"/api/events/{eid}/privacy/settled", json={"on": "2026-12-10"})
    assert r.status_code == 200
    assert r.json()["state"]["deadline"] == "2026-12-15"
    sch = client.get(f"/api/events/{eid}/schedule").json()
    task = next(t for t in sch["tasks"] if t["key"] == "privacy_purge")
    assert task["due"] == "2026-12-15" and task["manual"] is True
    r = client.post(f"/api/events/{eid}/privacy/settled")                  # 본문 없으면 오늘
    assert r.json()["state"]["settled_at"] == "2026-12-12"
    r = client.post(f"/api/events/{eid}/privacy/settled", json={"clear": True})
    assert r.json()["state"]["settled_at"] is None and r.json()["state"]["deadline"] is None


def test_purge_confirm_mismatch_is_422(ctx):
    client, _, eid, folder = ctx
    r = client.post(f"/api/events/{eid}/privacy/purge", json={"scopes": pg.ALL_SCOPES, "confirm": "지워"})
    assert r.status_code == 422 and r.json()["code"] == "purge_confirm"
    r = client.post(f"/api/events/{eid}/privacy/purge", json={"scopes": ["x"], "confirm": pg.CONFIRM_PHRASE})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert privacy.roster_path(folder).exists()


def test_purge_blocked_while_job_runs(ctx):
    client, app, eid, folder = ctx
    app.state.jobs.active = [object()]
    r = client.post(f"/api/events/{eid}/privacy/purge", json={"scopes": pg.ALL_SCOPES, "confirm": pg.CONFIRM_PHRASE})
    assert r.status_code == 409 and r.json()["code"] == "job"
    assert privacy.roster_path(folder).exists()


def test_full_purge_via_api(ctx):
    client, _, eid, folder = ctx
    r = client.post(f"/api/events/{eid}/privacy/purge", json={"scopes": pg.ALL_SCOPES, "confirm": pg.CONFIRM_PHRASE})
    assert r.status_code == 200
    rec = r.json()
    assert rec["by_department"] == "가상지원팀" and rec["scopes"] == pg.ALL_SCOPES
    assert pg.private_leftovers(folder) == []
    text = (folder / "outputs" / "press" / "document.md").read_text(encoding="utf-8")
    assert text == "〔내빈:1〕 님과 〔이름〕 님이 참석했다.\n"
    view = client.get(f"/api/events/{eid}/privacy").json()
    assert view["deletions"][0]["scopes"] == pg.ALL_SCOPES
    assert view["state"]["last_purge_at"] is not None
    sch = client.get(f"/api/events/{eid}/schedule").json()
    done = {t["key"]: t["status"] for t in sch["tasks"]}
    assert done["privacy_purge"] == "완료" and done["privacy_contact_purge"] == "완료"


def test_put_retained_completed_on(ctx):
    client, _, eid, _ = ctx
    r = client.put(f"/api/events/{eid}/privacy/retained",
                   json={"path": "signin/signin_a.pdf", "completed_on": "2026-12-28"})
    assert r.status_code == 200
    assert r.json()["retained"][0]["retain_until"] == "2032-03-01"
    r = client.put(f"/api/events/{eid}/privacy/retained", json={"path": "../roster/roster.json"})
    assert r.status_code == 404


def test_alert_hook(ctx):
    client, app, eid, _ = ctx

    class Req:
        pass

    req = Req()
    req.app = app
    out = privacy_api.privacy_alerts(req, eid)
    assert any("2026. 12. 9." in a for a in out)
