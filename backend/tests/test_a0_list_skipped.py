"""A0(1단계 패치) 시험 — 읽지 못한 행사 폴더를 목록 skipped로 알리고, 더 새 스키마 행사는 '앱 업데이트 필요'.

스키마 버전과 무관하게 돌도록 SCHEMA_VERSION을 기준으로 쓴다(A0 패치만 적용한 1단계 트리에서도 같은 시험이 돈다).
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import Settings
from app.events.errors import NewerSchema
from app.events.schema import SCHEMA_VERSION, EventInput
from app.events.store import EventStore, migrate
from app.main import HEADER, create_app

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
NEWER = SCHEMA_VERSION + 1

EVENT = {
    "title": "가상 공유회",
    "kind": "공유회",
    "starts_at": "2026-12-04T14:00:00+09:00",
    "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
}


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        self.data.pop((service, username), None)


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "events"
    d.mkdir()
    return d


@pytest.fixture
def client(tmp_path: Path, root: Path) -> TestClient:
    cfg = tmp_path / "config"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 11, 2)
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


def event_json(eid: str, version: int) -> dict:
    return {
        "schema_version": version, "id": eid, "revision": 3, "title": "다른 앱 행사", "kind": "세미나",
        "starts_at": "2026-12-10T10:00:00+09:00",
        "created_at": "2026-11-01T09:00:00+09:00", "updated_at": "2026-11-01T09:00:00+09:00",
    }


def write_folder(root: Path, name: str, content: str) -> None:
    (root / name).mkdir()
    (root / name / "event.json").write_text(content, encoding="utf-8")


def test_migrate_newer_raises_newer_schema():
    with pytest.raises(NewerSchema) as ei:
        migrate({"schema_version": NEWER})
    assert ei.value.version == NEWER and isinstance(ei.value, ValueError)   # 1단계 except ValueError도 잡는다
    for bad in (0, "2", True):
        with pytest.raises(ValueError):
            migrate({"schema_version": bad})


def test_store_lists_skipped_with_reasons(root):
    store = EventStore(root)
    ok, _ = store.create(EventInput.model_validate(EVENT))
    write_folder(root, "b_새 버전", json.dumps(event_json("e_NEW", 9 + SCHEMA_VERSION)))
    write_folder(root, "a_깨진 파일", "{broken")
    write_folder(root, "c_내용 틀림", json.dumps({"schema_version": SCHEMA_VERSION, "id": "e_bad"}))
    (root / "d_행사 아님").mkdir()                       # event.json 없음 — 행사가 아니라 알리지 않는다

    rows, skipped = store.list_with_skipped()
    assert [e.id for e, _ in rows] == [ok.id]
    assert [s.folder for s in skipped] == ["a_깨진 파일", "b_새 버전", "c_내용 틀림"]
    by = {s.folder: s for s in skipped}
    assert by["b_새 버전"].needs_update and "앱 업데이트 필요" in by["b_새 버전"].reason
    assert str(9 + SCHEMA_VERSION) in by["b_새 버전"].reason
    assert not by["a_깨진 파일"].needs_update and "손상" in by["a_깨진 파일"].reason
    assert not by["c_내용 틀림"].needs_update and "올바르지 않습니다" in by["c_내용 틀림"].reason
    assert [e.id for e, _ in store.list()] == [ok.id]      # 1단계 list()는 그대로


def test_store_skips_copy_that_cannot_be_reidentified(root, monkeypatch):
    store = EventStore(root)
    _, name = store.create(EventInput.model_validate(EVENT))
    shutil.copytree(root / name, root / f"{name} - 복사본")

    def fail(self, folder, event):
        raise PermissionError("읽기 전용")

    monkeypatch.setattr(EventStore, "_write_event", fail)
    rows, skipped = store.list_with_skipped()
    assert [n for _, n in rows] == [name]
    assert [s.folder for s in skipped] == [f"{name} - 복사본"]
    assert "새 id" in skipped[0].reason and not skipped[0].needs_update


def test_api_list_returns_skipped(client, root):
    r = client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    write_folder(root, "2027-01-01_새 앱 행사", json.dumps(event_json("e_N", NEWER)))
    body = client.get("/api/events").json()
    assert [e["title"] for e in body["events"]] == ["가상 공유회"]
    assert body["skipped"] == [{
        "folder": "2027-01-01_새 앱 행사",
        "reason": body["skipped"][0]["reason"],
        "needs_update": True,
    }]
    assert body["skipped"][0]["reason"].startswith("앱 업데이트 필요")


def test_open_newer_event_by_id_says_needs_update(client, root):
    write_folder(root, "2027-01-01_새 앱 행사", json.dumps(event_json("e_NEWER", NEWER)))
    path = root / "2027-01-01_새 앱 행사" / "event.json"
    before = path.read_text(encoding="utf-8")
    r = client.get("/api/events/e_NEWER")
    assert r.status_code == 409 and r.json()["code"] == "needs_update"
    assert r.json()["error"].startswith("앱 업데이트 필요")
    r = client.put("/api/events/e_NEWER", json={"revision": 3, "data": EVENT})
    assert r.status_code == 409 and r.json()["code"] == "needs_update"
    assert client.get("/api/events/e_NEWER/schedule").json()["code"] == "needs_update"
    assert path.read_text(encoding="utf-8") == before      # 파일은 건드리지 않는다
    assert client.get("/api/events/e_없음").status_code == 404
