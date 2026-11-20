"""파이프라인 통합 시험 픽스처 — main.create_app(라우터·훅 모두 등록된 앱)을 httpx.AsyncClient +
ASGITransport로 작업과 같은 루프에서 부른다(8장 전제). 공급자는 대본 공급자로 바꾼다."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import Profile, Settings
from app.jobs import JobManager
from app.llm import router as llm_router
from app.llm.base import ProviderConfig
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app

from pipeline_support import INPUTS, NAMES, TODAY, ScriptedProvider

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
COMPAT = ProviderConfig(id="dgx", name="가상 COMPAT", kind="openai_compat", base_url="http://10.0.0.5:8000/v1",
                        model="m", concurrency=2)
CLAUDE_CLI = ProviderConfig(id="claude", name="가상 클라우드", kind="cli_claude")
PROFILE = Profile(name="김가상", department="가상연구지원팀", phone="052-000-1234", email="kim@example.com")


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


async def _no_probe(config):
    return None


@dataclass
class Env:
    app: object
    client: httpx.AsyncClient
    cfg: Path
    root: Path
    script: dict = field(default_factory=dict)
    log: list = field(default_factory=list)
    gates: dict = field(default_factory=dict)

    @property
    def manager(self) -> JobManager:
        return self.app.state.jobs

    def settings(self, **kw) -> Settings:
        base = dict(events_root=str(self.root), providers=[COMPAT, CLAUDE_CLI], default_provider="dgx",
                    profile=PROFILE)
        base.update(kw)
        s = Settings(**base)
        settings_mod.save(s, self.cfg)
        return s

    def calls(self, module: str | None = None, stage: str | None = None) -> list:
        return [c for c in self.log if (module is None or c[0] == module) and (stage is None or c[1] == stage)]

    async def create_event(self, data: dict, kind_key: str | None = None) -> str:
        r = await self.client.post("/api/events", json=data)
        assert r.status_code in (200, 201), r.text
        eid = r.json()["event"]["id"] if "event" in r.json() else r.json()["id"]
        key = kind_key or data["kind"]
        for mid, inp in INPUTS.get(key, {}).items():
            r = await self.client.put(f"/api/events/{eid}/docs/{mid}/inputs", json=inp)
            assert r.status_code == 200, r.text
        if key in NAMES:
            r = await self.client.put(f"/api/events/{eid}/private/names", json=NAMES[key])
            assert r.status_code == 200, r.text
        return eid

    async def generate(self, eid: str, mid: str, body: dict | None = None, *, expect: int = 202) -> dict:
        r = await self.client.post(f"/api/events/{eid}/docs/{mid}/generate", json=body or {})
        assert r.status_code == expect, r.text
        return r.json()

    async def wait(self, job_id: str) -> dict:
        await self.manager.drain(timeout=20)
        r = await self.client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    async def run(self, eid: str, mid: str, body: dict | None = None) -> dict:
        job = await self.generate(eid, mid, body)
        done = await self.wait(job["id"])
        assert done["state"] == "done", done
        return done

    async def doc(self, eid: str, mid: str, part: str = "main") -> dict:
        r = await self.client.get(f"/api/events/{eid}/docs/{mid}", params={"part": part})
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
async def env(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: TODAY
    app.state.jobs = JobManager(queue=ProviderQueue(), server_probe=_no_probe)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        e = Env(app=app, client=c, cfg=cfg, root=root)
        e.settings()

        def _make(config, secret):
            return ScriptedProvider(config, e.script, e.log, e.gates)

        monkeypatch.setattr(llm_router, "make_provider", _make)
        yield e
        try:
            await asyncio.wait_for(e.manager.drain(), 5)
        except Exception:
            pass
