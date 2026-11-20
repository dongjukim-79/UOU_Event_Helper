"""작업 API 시험 — 8장 전제대로 httpx.AsyncClient + ASGITransport로 작업과 같은 루프에서 돈다.

main.py 등록은 통합 단계 몫이라, 여기서는 create_app이 만든 앱에 라우터를 SPA 경로보다 앞에 끼워 넣는다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app.jobs import JobConflict, JobManager
from app.jobs.api import conflict_error, manager_for, router as jobs_router
from app.llm.base import ProviderConfig
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app

TOKEN = "test-token-0123456789"
ONE = ProviderConfig(id="one", kind="openai_compat", base_url="http://10.0.0.6:8000/v1", model="m", concurrency=1)


async def probe(config):
    return 2


@pytest.fixture
def app(tmp_path: Path):
    a = create_app(config_dir=tmp_path, token=TOKEN, port=8765, frontend_dist=tmp_path / "no-dist")
    before = list(a.router.routes)
    a.include_router(jobs_router)
    added = a.router.routes[len(before):]
    a.router.routes[:] = added + before          # SPA 잡이 경로보다 먼저
    a.state.jobs = JobManager(queue=ProviderQueue(), server_probe=probe,
                              dependency_resolver=lambda mid: [])
    return a


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765",
                                 headers={HEADER: TOKEN}) as c:
        yield c


def gate():
    ev = asyncio.Event()
    started = asyncio.Event()

    async def body(ctx):
        started.set()
        await ev.wait()
        return "결과"
    return body, ev, started


async def test_get_list_cancel(app, client):
    m: JobManager = manager_for(app)
    b1, go1, st1 = gate()
    b2, go2, _ = gate()
    j1 = m.submit("ev1", "plan", b1, provider=ONE)
    j2 = m.submit("ev1", "press", b2, provider=ONE)
    await st1.wait()

    r = await client.get(f"/api/jobs/{j1.id}")
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "drafting" and body["server_waiting"] == 2 and body["provider_id"] == "one"

    r = await client.get(f"/api/jobs/{j2.id}")
    assert r.json()["state"] == "queued" and r.json()["queue_position"] == 1

    r = await client.get("/api/events/ev1/jobs")
    assert [j["id"] for j in r.json()] == [j1.id, j2.id]
    assert (await client.get("/api/events/other/jobs")).json() == []

    r = await client.delete(f"/api/jobs/{j2.id}")
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    go1.set()
    await m.drain()
    r = await client.get(f"/api/jobs/{j1.id}")
    assert r.json()["state"] == "done" and r.json()["server_waiting"] is None
    assert (await client.get("/api/events/ev1/jobs")).json() == []


async def test_not_found_and_auth(app, client):
    r = await client.get("/api/jobs/j_none")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    r = await client.delete("/api/jobs/j_none")
    assert r.status_code == 404
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as anon:
        assert (await anon.get("/api/jobs/j_none")).status_code == 403


async def test_conflict_error_shape(app):
    m = manager_for(app)
    b, go, _ = gate()
    m.submit("ev", "plan", b)
    with pytest.raises(JobConflict) as e:
        m.submit("ev", "plan", b)
    err = conflict_error(e.value)
    assert (err.status, err.code) == (409, "job") and "작업 중" in err.message
    go.set()
    await m.drain()


def test_manager_for_creates_once(tmp_path):
    a = create_app(config_dir=tmp_path, token=TOKEN, port=8765)
    assert manager_for(a) is manager_for(a)


async def test_delete_running_waits_until_stopped(app, client):
    m: JobManager = manager_for(app)
    started = asyncio.Event()
    cleaned = []

    async def body(ctx):
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            await asyncio.shield(asyncio.sleep(0.05))
            cleaned.append(True)

    j = m.submit("ev1", "plan", body, provider=ONE)
    await started.wait()
    r = await client.delete(f"/api/jobs/{j.id}")
    assert r.status_code == 200 and r.json()["state"] == "cancelled" and cleaned
