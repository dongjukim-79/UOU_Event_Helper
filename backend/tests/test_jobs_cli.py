"""CLI 공급자 실행 중 취소 → 자식 프로세스 종료 확인(stage2-design 7-4). 실제 claude 등은 부르지 않고
파이썬 자신을 오래 자는 자식 프로세스로 띄운다."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from app.jobs import JobManager
from app.llm.base import ProviderConfig
from app.llm.cli import CLIProvider
from app.llm.queue import ProviderQueue

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="os.kill(pid, 0) 확인은 POSIX 전용")

SLEEPER = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def wait_pid(path: Path) -> int:
    for _ in range(400):
        if path.exists() and path.read_text():
            return int(path.read_text())
        await asyncio.sleep(0.01)
    raise AssertionError("자식 프로세스가 시작되지 않음")


async def test_cancel_kills_child(tmp_path):
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    pidfile = tmp_path / "pid"
    task = asyncio.create_task(p._run([sys.executable, "-c", SLEEPER, str(pidfile)], "", tmp_path, 60))
    pid = await wait_pid(pidfile)
    assert alive(pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not alive(pid)


async def test_job_cancel_kills_cli_child(tmp_path):
    m = JobManager(queue=ProviderQueue(), server_probe=lambda c: None, dependency_resolver=lambda mid: [])
    cfg = ProviderConfig(id="cc", kind="cli_claude")
    pidfile = tmp_path / "pid"

    async def body(ctx):
        await CLIProvider(cfg)._run([sys.executable, "-c", SLEEPER, str(pidfile)], "", tmp_path, 60)

    v = m.submit("ev", "plan", body, provider=cfg)
    pid = await wait_pid(pidfile)
    assert (await m.cancel_wait(v.id)).state == "cancelled"
    await asyncio.wait_for(m.drain(), 5)
    assert not alive(pid)
    assert m.get(v.id).state == "cancelled"


async def test_timeout_still_kills(tmp_path):
    from app.llm.base import ProviderError
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    pidfile = tmp_path / "pid"
    with pytest.raises(ProviderError, match="초과"):
        await p._run([sys.executable, "-c", SLEEPER, str(pidfile)], "", tmp_path, 2.0)
    assert not alive(int(pidfile.read_text()))


# 부모가 표준 입출력을 물려주지 않은 손자를 띄우고 자기는 잔다(node 재실행·.cmd 심 흉내).
SPAWNER = (
    "import subprocess, sys, time\n"
    "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],\n"
    "                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
    "open(sys.argv[1], 'w').write(str(g.pid))\n"
    "time.sleep(60)\n"
)


async def gone(pid: int, timeout: float = 3.0) -> bool:
    # 고아가 된 손자는 init/launchd가 거둘 때까지 잠깐 좀비로 보일 수 있다
    for _ in range(int(timeout / 0.02)):
        if not alive(pid):
            return True
        await asyncio.sleep(0.02)
    return False


async def test_cancel_kills_grandchild(tmp_path):
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    pidfile = tmp_path / "gpid"
    task = asyncio.create_task(p._run([sys.executable, "-c", SPAWNER, str(pidfile)], "", tmp_path, 60))
    gpid = await wait_pid(pidfile)
    assert alive(gpid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await gone(gpid), "손자 프로세스가 살아 남음"


async def test_timeout_kills_grandchild(tmp_path):
    from app.llm.base import ProviderError
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    pidfile = tmp_path / "gpid"
    with pytest.raises(ProviderError, match="초과"):
        await p._run([sys.executable, "-c", SPAWNER, str(pidfile)], "", tmp_path, 2.0)
    assert await gone(int(pidfile.read_text()))


async def test_kill_does_not_swallow_cancel(tmp_path):
    """거두는 중에 들어온 취소를 삼키지 않는다 — 다 거둔 뒤 CancelledError를 다시 낸다."""
    from app.llm.cli import _kill
    real = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)",
                                                start_new_session=True)
    reaped = []

    class SlowProc:
        pid = real.pid

        def kill(self):
            real.kill()

        async def wait(self):
            await asyncio.sleep(0.2)
            rc = await real.wait()
            reaped.append(rc)
            return rc

    task = asyncio.create_task(_kill(SlowProc()))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert reaped and not alive(real.pid)
