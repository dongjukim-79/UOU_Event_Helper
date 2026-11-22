"""모델 고르기 목록(피드백 1.2)·위쪽 막대 AI 상태 — 실제 CLI·서버는 부르지 않는다(run_command·which·transport 가짜)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import secrets as secret_store
from app import settings as settings_mod
from app.contracts import Settings
from app.llm import models
from app.llm import router as llm_router
from app.llm.base import ProviderConfig, ProviderStatus
from app.main import HEADER, create_app

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"

CLAUDE_HELP = """Usage: claude [options] [command] [prompt]

Options:
  --mcp-config <configs...>   Load MCP servers
  --model <model>             Model for the current session. Provide an alias for the latest model (e.g. 'fable',
                              'opus' or 'sonnet') or a model's full name (e.g. 'claude-fable-5').
  --strict-mcp-config         Only use MCP servers from --mcp-config
"""

CODEX_JSON = json.dumps({"models": [
    {"slug": "gpt-b", "display_name": "GPT-B", "visibility": "list", "priority": 2},
    {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide", "priority": 0},
    {"slug": "gpt-a", "display_name": "GPT-A", "visibility": "list", "priority": 1},
]})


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
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def _clean_cache():
    models.clear_cache()
    yield
    models.clear_cache()


class FakeRun:
    def __init__(self, out: str | None):
        self.out = out
        self.calls: list[list[str]] = []

    def __call__(self, argv, *, timeout):
        self.calls.append(list(argv))
        return self.out


@pytest.fixture
def fake_exe(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "fakecli"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(models, "which", lambda name: str(exe))
    return exe


# ---- 순수 읽기 ---------------------------------------------------------------------------

def test_parse_claude_help_reads_aliases_not_full_names():
    assert models.parse_claude_help(CLAUDE_HELP) == ["fable", "opus", "sonnet"]
    assert models.parse_claude_help("Usage: claude\n  --print  Print\n") == []
    opts = models.claude_options(["sonnet", "fable", "newone"])
    assert [o.id for o in opts] == ["fable", "sonnet", "newone"]   # 아는 것은 품질 순, 모르는 것은 끝
    assert opts[0].hint.startswith("최고 품질") and opts[1].hint.startswith("균형") and opts[2].hint == ""
    assert opts[2].label == "Newone"


def test_parse_codex_models_only_listed_in_priority_order():
    opts = models.parse_codex_models("경고 한 줄\n" + CODEX_JSON)
    assert [(o.id, o.label) for o in opts] == [("gpt-a", "GPT-A"), ("gpt-b", "GPT-B")]
    assert models.parse_codex_models("not json") == []
    assert models.parse_codex_models('{"models": "x"}') == []


# ---- CLI(가짜 실행) ------------------------------------------------------------------------

def test_claude_models_from_help_and_cached(monkeypatch, fake_exe):
    run = FakeRun(CLAUDE_HELP)
    monkeypatch.setattr(models, "run_command", run)
    r = models.cli_models("cli_claude")
    assert r.source == "cli" and [o.id for o in r.models] == ["fable", "opus", "sonnet"] and r.note == ""
    assert run.calls == [[str(fake_exe), "--help"]]
    models.cli_models("cli_claude")
    assert len(run.calls) == 1            # 두 번째는 캐시 — 프로세스를 다시 띄우지 않는다
    models.cli_models("cli_claude", refresh=True)
    assert len(run.calls) == 2


def test_claude_help_failure_falls_back_to_builtin(monkeypatch, fake_exe):
    monkeypatch.setattr(models, "run_command", FakeRun(None))
    r = models.cli_models("cli_claude")
    assert r.source == "builtin" and [o.id for o in r.models] == models.CLAUDE_BUILTIN
    assert r.note == models.NOTE_BUILTIN


def test_codex_models_bundled_and_fallback(monkeypatch, fake_exe):
    run = FakeRun(CODEX_JSON)
    monkeypatch.setattr(models, "run_command", run)
    r = models.cli_models("cli_codex")
    assert r.source == "cli" and [o.id for o in r.models] == ["gpt-a", "gpt-b"]
    assert run.calls == [[str(fake_exe), "debug", "models", "--bundled"]]   # 앱에 든 목록만(네트워크 없음)
    models.clear_cache()
    monkeypatch.setattr(models, "run_command", FakeRun("garbage"))
    r = models.cli_models("cli_codex")
    assert r.source == "builtin" and r.models


def test_missing_cli_and_gemini_use_builtin(monkeypatch):
    monkeypatch.setattr(models, "which", lambda name: None)
    called = FakeRun("x")
    monkeypatch.setattr(models, "run_command", called)
    assert models.cli_models("cli_claude").source == "builtin"
    g = models.cli_models("cli_gemini")
    assert g.source == "builtin" and g.models and g.note == ""
    assert called.calls == []


# ---- API(가짜 서버) ------------------------------------------------------------------------

def _transport(payload, status=200, seen=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        return httpx.Response(status, json=payload)
    return httpx.MockTransport(handler)


def test_api_models_need_key_or_url():
    r = asyncio.run(models.api_models(ProviderConfig(id="a", kind="api_openai"), None))
    assert r.source == "none" and r.note == models.NOTE_NO_KEY
    r = asyncio.run(models.api_models(ProviderConfig(id="c", kind="openai_compat"), None))
    assert r.note == models.NOTE_NO_URL


def test_api_models_parse_each_kind_and_cache():
    seen: list[httpx.Request] = []
    t = _transport({"data": [{"id": "gpt-x"}, {"id": "text-embedding-3"}, {"id": "whisper-1"}]}, seen=seen)
    cfg = ProviderConfig(id="o", kind="api_openai")
    r = asyncio.run(models.api_models(cfg, "sk-test", transport=t))
    assert r.source == "api" and [o.id for o in r.models] == ["gpt-x"]
    asyncio.run(models.api_models(cfg, "sk-test", transport=t))
    assert len(seen) == 1                                     # 성공은 캐시
    asyncio.run(models.api_models(cfg, "sk-other", transport=t))
    assert len(seen) == 2                                     # 키가 바뀌면 다시 받는다

    t = _transport({"data": [{"id": "claude-x-1", "display_name": "Claude X"}]}, seen=seen)
    r = asyncio.run(models.api_models(ProviderConfig(id="an", kind="api_anthropic"), "k", transport=t))
    assert [(o.id, o.label) for o in r.models] == [("claude-x-1", "Claude X")]
    assert "limit=1000" in str(seen[-1].url)

    t = _transport({"models": [
        {"name": "models/gemini-x", "displayName": "Gemini X", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/embed-x", "supportedGenerationMethods": ["embedContent"]},
    ]})
    r = asyncio.run(models.api_models(ProviderConfig(id="g", kind="api_gemini"), "k", transport=t))
    assert [o.id for o in r.models] == ["gemini-x"]

    t = _transport({"data": [{"id": "local-model"}]})
    r = asyncio.run(models.api_models(ProviderConfig(id="c", kind="openai_compat", base_url="http://127.0.0.1:9/v1"),
                                      None, transport=t))
    assert [o.id for o in r.models] == ["local-model"]


def test_api_models_failure_is_plain_note():
    r = asyncio.run(models.api_models(ProviderConfig(id="o", kind="api_openai"), "k",
                                      transport=_transport({"error": "x"}, status=401)))
    assert r.source == "none" and r.note == models.NOTE_API_FAIL and not r.models

    def boom(req):
        raise httpx.ConnectError("no")
    r = asyncio.run(models.api_models(ProviderConfig(id="o2", kind="api_openai"), "k",
                                      transport=httpx.MockTransport(boom)))
    assert r.note == models.NOTE_API_FAIL


# ---- API 경로 ---------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


def _client(cfg: Path) -> TestClient:
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


def _save(cfg: Path, tmp_path: Path, **kw) -> None:
    root = tmp_path / "events"
    root.mkdir(exist_ok=True)
    s = Settings(events_root=str(root), **kw)
    settings_mod.save(s, cfg)


def test_models_route_saved_and_unsaved(cfg, tmp_path, monkeypatch, fake_exe):
    _save(cfg, tmp_path)
    monkeypatch.setattr(models, "run_command", FakeRun(CLAUDE_HELP))
    with _client(cfg) as c:
        r = c.get("/api/providers/claude/models")
        assert r.status_code == 200 and r.json()["source"] == "cli"
        assert [m["id"] for m in r.json()["models"]] == ["fable", "opus", "sonnet"]
        # 저장 전 공급자는 kind로
        r = c.get("/api/providers/new1/models", params={"kind": "cli_gemini"})
        assert r.status_code == 200 and r.json()["kind"] == "cli_gemini"
        # 종류를 바꾸는 중이면 저장된 종류가 아니라 고른 종류로
        assert c.get("/api/providers/claude/models", params={"kind": "cli_gemini"}).json()["kind"] == "cli_gemini"
        assert c.get("/api/providers/nope/models").status_code == 404
        assert c.get("/api/providers/x/models", params={"kind": "bad"}).status_code == 422
        r = c.get("/api/providers/new2/models", params={"kind": "api_openai"})
        assert r.json()["note"] == models.NOTE_NO_KEY


def test_ai_status_from_saved_check_only(cfg, tmp_path, monkeypatch):
    _save(cfg, tmp_path)
    calls = []

    async def fake_check(config, secret):
        calls.append(config.id)
        return ProviderStatus(ok=True, detail="연결됨", kind=config.kind)
    monkeypatch.setattr(llm_router, "check_provider", fake_check)
    with _client(cfg) as c:
        st = c.get("/api/ai/status").json()
        assert st["state"] == "check" and st["detail"] == "아직 연결 시험을 하지 않았습니다." and st["active_jobs"] == 0
        assert calls == []                                         # 상태 조회는 CLI를 부르지 않는다
        assert c.post("/api/providers/claude/check").json()["ok"] is True
        st = c.get("/api/ai/status").json()
        assert st["state"] == "ready" and st["provider_name"] == "클로드" and st["last_check_at"]
        # 모델을 바꾸면 옛 시험 결과를 믿지 않는다
        s = settings_mod.load(cfg)
        s.providers[0].model = "opus"
        settings_mod.save(s, cfg)
        assert c.get("/api/ai/status").json()["state"] == "check"


def test_ai_status_failed_check_and_unsaved_check_recorded(cfg, tmp_path, monkeypatch):
    _save(cfg, tmp_path)

    async def fake_check(config, secret):
        return ProviderStatus(ok=False, detail="실패", kind=config.kind)
    monkeypatch.setattr(llm_router, "check_provider", fake_check)
    with _client(cfg) as c:
        body = ProviderConfig(id="claude", name="클로드", kind="cli_claude", timeout_s=300).model_dump()
        assert c.post("/api/providers/check", json=body).json()["ok"] is False
        st = c.get("/api/ai/status").json()
        assert st["state"] == "check" and st["detail"] == "마지막 연결 시험이 실패했습니다."


def test_ai_status_no_provider_and_api_without_key(cfg, tmp_path):
    _save(cfg, tmp_path, providers=[], default_provider=None)
    with _client(cfg) as c:
        assert c.get("/api/ai/status").json()["detail"] == "사용할 AI가 정해지지 않았습니다."
    _save(cfg, tmp_path, providers=[ProviderConfig(id="o", kind="api_openai", model="gpt-x")], default_provider="o")
    with _client(cfg) as c:
        assert c.get("/api/ai/status").json()["detail"] == "API 키가 저장돼 있지 않습니다."
    keyring.get_keyring().set_password(secret_store.SERVICE, secret_store.provider_key("o"), "sk-test")
    with _client(cfg) as c:
        assert c.get("/api/ai/status").json()["detail"] == "아직 연결 시험을 하지 않았습니다."


def test_ai_status_counts_active_jobs(cfg, tmp_path):
    _save(cfg, tmp_path)

    class J:
        def __init__(self, active):
            self.active = active
    with _client(cfg) as c:
        from app.jobs.api import manager_for
        m = manager_for(c.app)
        m._jobs.update({"a": J(True), "b": J(False), "c": J(True)})
        try:
            assert c.get("/api/ai/status").json()["active_jobs"] == 2
        finally:
            m._jobs.clear()
