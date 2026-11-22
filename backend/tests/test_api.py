"""API·설정·인증 시험. 실제 키체인·AI 서버에 닿지 않는다."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from app import secrets as secret_store
from app import settings as settings_mod
from app.contracts import Settings
from app.main import COOKIE, HEADER, create_app

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise PasswordDeleteError("없음")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "events"
    d.mkdir()
    return d


def make_client(cfg: Path, *, port: int | None = 8765, dist: Path | None = None,
                today: date | None = None, auth: bool = True) -> TestClient:
    app = create_app(config_dir=cfg, token=TOKEN, port=port,
                     frontend_dist=dist or (cfg / "no-dist"))
    if today:
        app.state.today = lambda: today
    headers = {HEADER: TOKEN} if auth else {}
    return TestClient(app, base_url=BASE, headers=headers)


@pytest.fixture
def client(cfg: Path, root: Path) -> TestClient:
    settings_mod.save(Settings(events_root=str(root)), cfg)
    return make_client(cfg, today=date(2026, 11, 2))


EVENT = {
    "title": "시험 공유회",
    "kind": "공유회",
    "starts_at": "2026-12-04T14:00:00+09:00",
    "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "budget": {"source": "가상사업비", "items": [
        {"name": "다과비", "unit_price": 5000, "quantity": 40, "unit": "명"},
    ]},
}


# ---- 인증·Host ---------------------------------------------------------------

def test_no_token_forbidden(cfg):
    c = make_client(cfg, auth=False)
    r = c.get("/api/settings")
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


def test_wrong_token_forbidden(cfg):
    c = make_client(cfg, auth=False)
    r = c.get("/api/settings", headers={HEADER: "wrong"})
    assert r.status_code == 403
    c.cookies.set(COOKIE, "wrong")
    r = c.get("/api/settings")
    assert r.status_code == 403


def test_header_token_ok(cfg):
    assert make_client(cfg).get("/api/settings").status_code == 200


@pytest.mark.parametrize("host", ["evil.example:8765", "127.0.0.1:9999", "127.0.0.1", "localhost.evil:8765"])
def test_bad_host_forbidden(cfg, host):
    c = make_client(cfg)
    r = c.get("/api/settings", headers={"host": host})
    assert r.status_code == 403
    # 화면·인증 경로도 막는다
    assert c.get("/", headers={"host": host}).status_code == 403


def test_localhost_host_ok(cfg):
    c = make_client(cfg)
    assert c.get("/api/settings", headers={"host": "localhost:8765"}).status_code == 200


def test_auth_sets_cookie(cfg):
    c = make_client(cfg, auth=False)
    bad = c.get("/auth", params={"t": "wrong"}, follow_redirects=False)
    assert bad.status_code == 403
    r = c.get("/auth", params={"t": TOKEN}, follow_redirects=False)
    assert r.status_code in (302, 303, 307)
    assert r.headers["location"] == "/"
    sc = r.headers["set-cookie"]
    assert f"{COOKIE}={TOKEN}" in sc
    assert "httponly" in sc.lower()
    assert "samesite=strict" in sc.lower()
    # 쿠키만으로 API 사용
    c.cookies.set(COOKIE, TOKEN)
    assert c.get("/api/settings").status_code == 200


# ---- 화면 ----------------------------------------------------------------------

def test_root_without_build(cfg):
    r = make_client(cfg).get("/")
    assert r.status_code == 200
    assert "화면이 빌드되지 않았습니다" in r.text


def test_spa_fallback(cfg, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>INDEX</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    c = make_client(cfg, dist=dist)
    assert "INDEX" in c.get("/").text
    assert "INDEX" in c.get("/events/abc").text
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/api/nothing").status_code == 404


# ---- 설정·비밀값 ---------------------------------------------------------------

def test_needs_setup_and_412(cfg):
    c = make_client(cfg)
    r = c.get("/api/settings")
    assert r.status_code == 200
    assert r.json()["needs_setup"] is True
    r = c.get("/api/events")
    assert r.status_code == 412
    assert r.json()["code"] == "needs_setup"
    assert c.post("/api/events", json=EVENT).status_code == 412


def test_settings_roundtrip_without_secret(cfg, root, mem_keyring):
    c = make_client(cfg)
    body = Settings(events_root=str(root)).model_dump(mode="json")
    body["profile"] = {"name": "홍길동", "department": "가상센터", "phone": "010-0000-0000", "email": ""}
    body["providers"] = [{"id": "local", "kind": "openai_compat", "base_url": "http://example.invalid/v1", "model": "m"}]
    body["default_provider"] = "local"
    r = c.put("/api/settings", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["secrets_present"] == {"local": False}

    assert c.put("/api/secrets/provider:local", json={"value": "sk-test-secret"}).status_code == 204
    assert mem_keyring.store[(secret_store.SERVICE, "provider:local")] == "sk-test-secret"

    r = c.get("/api/settings")
    data = r.json()
    assert data["needs_setup"] is False
    assert data["secrets_present"] == {"local": True}
    assert data["settings"]["profile"]["name"] == "홍길동"
    assert "sk-test-secret" not in r.text
    # 설정 파일에도 비밀값이 없다
    raw = (cfg / "settings.json").read_text(encoding="utf-8")
    assert "sk-test-secret" not in raw
    assert json.loads(raw)["default_provider"] == "local"

    assert c.delete("/api/secrets/provider:local").status_code == 204
    assert c.get("/api/settings").json()["secrets_present"] == {"local": False}
    # 없는 것을 지워도 괜찮다
    assert c.delete("/api/secrets/provider:local").status_code == 204


def test_secret_name_restricted(cfg):
    c = make_client(cfg)
    r = c.put("/api/secrets/something-else", json={"value": "x"})
    assert r.status_code == 422
    assert r.json()["code"] == "invalid"


def test_settings_reject_missing_root(cfg, tmp_path):
    c = make_client(cfg)
    missing = tmp_path / "없는폴더"
    r = c.put("/api/settings", json={"events_root": str(missing)})
    assert r.status_code == 422
    assert r.json()["code"] == "folder_missing"
    assert not missing.exists()
    assert not (cfg / "settings.json").exists()


def test_settings_reject_unknown_provider(cfg):
    c = make_client(cfg)
    r = c.put("/api/settings", json={"default_provider": "ghost"})
    assert r.status_code == 422


def test_setup_events_root(cfg, tmp_path):
    c = make_client(cfg)
    target = tmp_path / "새 행사 폴더"
    r = c.post("/api/setup/events-root", json={"path": str(target), "create": False})
    assert r.status_code == 422
    assert r.json()["code"] == "folder_missing"
    r = c.post("/api/setup/events-root", json={"path": str(target), "create": True})
    assert r.status_code == 200
    assert target.is_dir()
    assert r.json()["needs_setup"] is False
    assert settings_mod.load(cfg).events_root == str(target)


def test_setup_defaults_document_folder(cfg, tmp_path, monkeypatch):
    """처음 실행 칸을 미리 채울 기본 행사 루트 = 이 PC의 문서 폴더/행사도우미(README와 같은 값). 만들지는 않는다."""
    from app.api import system as system_api
    docs = tmp_path / "문서"
    monkeypatch.setattr(system_api.platformdirs, "user_documents_dir", lambda: str(docs))
    r = make_client(cfg).get("/api/setup/defaults")
    assert r.status_code == 200
    body = r.json()
    assert body["documents_dir"] == str(docs)
    assert body["events_root"] == str(docs / "행사도우미")
    assert body["sep"] in ("/", "\\")
    assert not (docs / "행사도우미").exists()


def test_relative_root_error_shows_full_path_example(cfg, tmp_path, monkeypatch):
    from app.api import system as system_api
    docs = tmp_path / "문서"
    monkeypatch.setattr(system_api.platformdirs, "user_documents_dir", lambda: str(docs))
    r = make_client(cfg).post("/api/setup/events-root", json={"path": "문서/행사도우미", "create": True})
    assert r.status_code == 422
    msg = r.json()["error"]
    assert "전체 경로" in msg and str(docs / "행사도우미") in msg


def test_settings_create_root_on_save(cfg, tmp_path):
    """설정 화면의 [폴더 만들고 저장]: create_root=true면 없는 행사 폴더를 만들고 저장한다."""
    c = make_client(cfg)
    target = tmp_path / "옮길 행사 폴더"
    r = c.put("/api/settings", json={"events_root": str(target)})
    assert r.json()["code"] == "folder_missing" and not target.exists()
    r = c.put("/api/settings", params={"create_root": "true"}, json={"events_root": str(target)})
    assert r.status_code == 200, r.text
    assert target.is_dir()
    assert settings_mod.load(cfg).events_root == str(target)


def test_settings_create_root_not_made_when_other_field_invalid(cfg, tmp_path):
    """다른 칸 때문에 저장이 거절되면 폴더도 만들지 않는다."""
    c = make_client(cfg)
    target = tmp_path / "만들면 안 됨"
    r = c.put("/api/settings", params={"create_root": "true"},
              json={"events_root": str(target), "default_provider": "ghost"})
    assert r.status_code == 422
    assert not target.exists()


def test_auth_cookie_survives_browser_restart(cfg):
    """브라우저를 닫았다 열어도 앱이 켜져 있는 동안은 접속이 이어지게 쿠키에 수명을 준다."""
    from app.main import COOKIE_MAX_AGE_S
    c = make_client(cfg, auth=False)
    sc = c.get("/auth", params={"t": TOKEN}, follow_redirects=False).headers["set-cookie"].lower()
    assert f"max-age={COOKIE_MAX_AGE_S}" in sc
    assert "httponly" in sc and "samesite=strict" in sc


def test_session_403_marked(cfg):
    r = make_client(cfg, auth=False).get("/api/settings")
    assert r.status_code == 403 and r.json().get("reason") == "session"


def test_config_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv(settings_mod.ENV_CONFIG_DIR, str(tmp_path / "x"))
    assert settings_mod.config_dir() == tmp_path / "x"
    monkeypatch.delenv(settings_mod.ENV_CONFIG_DIR)
    assert settings_mod.config_dir().name == "UOU_Event_Helper"


def test_settings_load_default_and_broken(cfg):
    assert settings_mod.load(cfg) == Settings()
    (cfg / "settings.json").write_text("{깨짐", encoding="utf-8")
    with pytest.raises(settings_mod.SettingsError):
        settings_mod.load(cfg)


# ---- 행사·일정 ---------------------------------------------------------------

def test_event_crud_and_conflict(client, root):
    r = client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    detail = r.json()
    eid = detail["event"]["id"]
    rev = detail["event"]["revision"]
    assert (root / detail["folder"] / "event.json").is_file()
    assert detail["derived"]["budget_total"] == 200000

    r = client.get("/api/events")
    assert r.status_code == 200
    assert r.json()["skipped"] == []
    items = r.json()["events"]
    assert len(items) == 1
    assert items[0]["id"] == eid
    assert items[0]["d_day"] == 32
    assert items[0]["next_task"]

    r = client.get(f"/api/events/{eid}")
    assert r.json()["event"]["title"] == "시험 공유회"

    changed = dict(EVENT, title="바뀐 공유회")
    r = client.put(f"/api/events/{eid}", json={"revision": rev, "data": changed})
    assert r.status_code == 200, r.text
    assert r.json()["event"]["title"] == "바뀐 공유회"
    assert r.json()["event"]["revision"] == rev + 1

    # 옛 revision으로 저장하면 충돌
    r = client.put(f"/api/events/{eid}", json={"revision": rev, "data": EVENT})
    assert r.status_code == 409
    assert r.json()["code"] == "revision_conflict"


def test_event_not_found_and_invalid(client):
    r = client.get("/api/events/e_NOPE")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"
    r = client.post("/api/events", json={"title": "", "starts_at": "x"})
    assert r.status_code == 422
    assert r.json()["code"] == "invalid"


def test_schedule_get_and_patch(client):
    eid = client.post("/api/events", json=EVENT).json()["event"]["id"]
    r = client.get(f"/api/events/{eid}/schedule")
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["event_id"] == eid
    assert view["d_day"] == 32
    assert view["tasks"]
    key = view["tasks"][0]["key"]

    r = client.patch(f"/api/events/{eid}/schedule/{key}", json={"status": "완료", "memo": "끝냄"})
    assert r.status_code == 200, r.text
    task = next(t for t in r.json()["tasks"] if t["key"] == key)
    assert task["status"] == "완료"
    assert task["memo"] == "끝냄"
    # 저장됐는지 다시 읽어 확인
    again = client.get(f"/api/events/{eid}/schedule").json()
    assert next(t for t in again["tasks"] if t["key"] == key)["status"] == "완료"

    r = client.patch(f"/api/events/{eid}/schedule/{key}", json={"status": "엉뚱함"})
    assert r.status_code == 422


def test_artifacts_empty(client):
    eid = client.post("/api/events", json=EVENT).json()["event"]["id"]
    r = client.get(f"/api/events/{eid}/artifacts")
    assert r.status_code == 200
    assert r.json() == []


# ---- 모듈·공급자 -----------------------------------------------------------------

def test_modules_list(client):
    r = client.get("/api/modules")
    assert r.status_code == 200
    mods = r.json()
    assert any(m["id"] == "schedule" for m in mods)
    # 설정 파일이 없으면 기본 공급자 '클로드' CLI(D1·D9) — AI를 쓰는 모듈은 claude, 안 쓰는 모듈은 None
    assert all(m["provider_id"] == ("claude" if m["uses_llm"] else None) for m in mods)
    assert all("external_model_allowed" not in m for m in mods)   # 학내/학외 구분 없음(D3)


def test_provider_check_unknown(client):
    r = client.post("/api/providers/ghost/check")
    assert r.status_code == 404


def test_provider_check_uses_router(client, cfg, root, monkeypatch, mem_keyring):
    from app.llm import router as llm_router
    from app.llm.base import ProviderStatus

    s = Settings(events_root=str(root), providers=[
        {"id": "local", "kind": "openai_compat", "base_url": "http://example.invalid/v1", "model": "m"}])
    settings_mod.save(s, cfg)
    mem_keyring.store[(secret_store.SERVICE, "provider:local")] = "k-test"
    seen = {}

    async def fake_check(config, secret):
        seen["id"], seen["secret"] = config.id, secret
        return ProviderStatus(ok=True, detail="가짜", model="m")

    monkeypatch.setattr(llm_router, "check_provider", fake_check)
    r = client.post("/api/providers/local/check")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert seen == {"id": "local", "secret": "k-test"}


def test_unsaved_provider_check(client, monkeypatch, mem_keyring):
    """처음 실행 화면·공급자 추가 중: 저장하지 않은 설정을 점검한다(D7)."""
    from app.llm import router as llm_router
    from app.llm.base import ProviderStatus

    seen = {}

    async def fake_check(config, secret):
        seen["kind"], seen["secret"], seen["timeout"] = config.kind, secret, config.timeout_s
        return ProviderStatus(ok=False, detail="로그인이 필요합니다", kind=config.kind, installed=True,
                              version="0.155.0", logged_in=False, guide=["로그인: codex login"],
                              alternatives=["다른 구독 CLI"])

    monkeypatch.setattr(llm_router, "check_provider", fake_check)
    r = client.post("/api/providers/check", json={"id": "cx", "kind": "cli_codex"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert seen == {"kind": "cli_codex", "secret": None, "timeout": 300.0}
    assert body["installed"] is True and body["logged_in"] is False and body["version"] == "0.155.0"
    assert body["guide"] == ["로그인: codex login"] and body["alternatives"] == ["다른 구독 CLI"]
    assert client.post("/api/providers/check", json={"id": "x", "kind": "없는종류"}).status_code == 422


def test_schedule_unknown_task(client):
    eid = client.post("/api/events", json=EVENT).json()["event"]["id"]
    r = client.patch(f"/api/events/{eid}/schedule/없는업무", json={"status": "완료"})
    assert r.status_code == 404


def test_modules_provider_resolved(client, cfg, root):
    s = Settings(events_root=str(root), default_provider="local", providers=[
        {"id": "local", "kind": "openai_compat", "base_url": "http://example.invalid/v1", "model": "m"}])
    settings_mod.save(s, cfg)
    mods = client.get("/api/modules").json()
    llm = [m for m in mods if m["uses_llm"]]
    # 학내/학외 구분이 없으므로(D3) survey·receipts·feature_inbox를 포함해 모든 AI 모듈이 전역 기본 공급자를 쓴다
    assert {"survey", "receipts", "feature_inbox"} <= {m["id"] for m in llm}
    assert llm and all(m["provider_id"] == "local" for m in llm)


# ---- 실행 보조 -------------------------------------------------------------------

def test_bind_skips_busy_port():
    import socket

    from app.main import _bind

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    start = busy.getsockname()[1]
    try:
        sock, port = _bind(start)
        sock.close()
        assert start < port < start + 10
    finally:
        busy.close()


def test_session_file(tmp_path):
    import os
    import sys

    from app.main import _remove_session, _write_session

    path = tmp_path / "session.json"
    _write_session(path, 8765, "tok")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"port": 8765, "token": "tok", "pid": os.getpid()}
    if sys.platform != "win32":
        assert (path.stat().st_mode & 0o777) == 0o600
    _remove_session(path)
    assert not path.exists()
