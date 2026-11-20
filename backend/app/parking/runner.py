"""주차 작업 본문 — 래퍼를 띄워 줄 단위로 읽고 결과를 바로 디스크에 쓴다(docs/stage3-design.md 4-2·4-5·7-4).

취소 순서(작업 관리자는 본문 태스크에 바로 task.cancel()을 보낸다):
  본문이 CancelledError를 잡는다 → shield 안의 정리 코루틴이 stdin에 {"type":"cancel"}을 쓰고 래퍼가 끝날 때까지
  stdout을 계속 읽어 디스크에 쓴다 → 35초 안에 끝나지 않으면 프로세스 트리를 강제로 끝내고 진행 중이던 차량을
  '확인 필요'(check)로 둔다 → CancelledError를 다시 올린다.
2단계 CLI 공급자처럼 CancelledError에서 곧바로 프로세스를 죽이지 않는다(할인 적용 도중일 수 있다).

앱 종료: lifespan이 cancel_all() 뒤 `wait_for_parking()`으로 주차 작업만 최대 40초 기다린다(통합 갈래가 main.py에 넣는다).
"""
from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.contracts import ParkingRunSummary, ParkingStatus, ParkingTarget, Settings
from app.docs.store import artifact_lock
from app.events.store import now_kst
from app.jobs.manager import JobContext
from app.llm.base import ProviderError
from app.parking import engine, records
from app.parking import lock as plock
from app.privacy import PARKING_LOCK

CANCEL_GRACE_S = 35.0        # 취소 뒤 래퍼가 다음 차량 경계에서 끝나기를 기다리는 최대 시간(추정, 4-2)
SHUTDOWN_WAIT_S = 40.0       # 앱 종료 때 주차 작업을 기다리는 최대 시간(4-5)
CANCEL_WAIT_S = 40.0         # 화면 [중지](DELETE /api/jobs/{id})가 주차 작업이면 기다리는 시간(7-4)
STREAM_LIMIT = 1 << 20       # 한 줄 상한(래퍼는 문구를 2,000자로 자른다)
PARKING_JOB_KINDS = frozenset({"parking", "parking_session"})

# 돌고 있는 주차 작업 태스크·실행 id(같은 프로세스). 종료 대기와 저널 맞추기에서 쓴다.
ACTIVE_TASKS: set[asyncio.Task] = set()
ACTIVE_RUNS: set[str] = set()

_FAIL_CODES = ("login_failed", "login_timeout", "session_lost", "browser_missing", "bad_input", "internal")
_PRELOOP_CODES = frozenset({"login_failed", "login_timeout", "browser_missing", "bad_input"})


class ParkingRunError(ProviderError):
    """주차 실행이 끝까지 가지 못했다. 작업 관리자가 메시지를 그대로 작업 오류로 보여 준다."""


def cancel_timeout(kind: str) -> float:
    """DELETE /api/jobs/{id}의 cancel_wait 시간 — 주차 작업이면 40초, 그 밖은 기본 10초."""
    return CANCEL_WAIT_S if kind in PARKING_JOB_KINDS else 10.0


@dataclass
class _Drive:
    """래퍼 한 번 실행의 상태."""
    events: list[dict] = field(default_factory=list)
    exit_code: int | None = None
    spawned: bool = False
    killed: bool = False
    cancelled: bool = False


def live_runs() -> frozenset[str]:
    """저널 맞추기에서 건드리면 안 되는 실행: 이 앱에서 도는 것 + 앞선 앱이 남긴 살아 있는 래퍼의 것(4-4)."""
    out = set(ACTIVE_RUNS)
    try:
        orphan = engine.orphan_running(frozenset(plock.OWN_PIDS))
    except Exception:   # noqa: BLE001
        orphan = None
    if orphan and isinstance(orphan.get("run_id"), str):
        out.add(orphan["run_id"])
    return frozenset(out)


async def _spawn(node: str, env: dict[str, str], payload: dict, run_id: str | None = None
                 ) -> asyncio.subprocess.Process:
    proc = await asyncio.create_subprocess_exec(
        node, str(engine.WRAPPER),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env=env, limit=STREAM_LIMIT, **engine.spawn_kwargs(),
    )
    if proc.pid:
        plock.OWN_PIDS.add(proc.pid)
        engine.mark_running(proc.pid, run_id)
    assert proc.stdin is not None
    # 자격증명은 stdin으로만(4-2). 첫 줄 뒤에도 stdin은 열어 둔다 — 닫히면 래퍼가 취소로 본다.
    proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    await proc.stdin.drain()
    return proc


async def _pump(proc: asyncio.subprocess.Process, handle, st: _Drive) -> None:
    """stdout을 끝까지 읽어 사건마다 handle을 부른다(디스크 쓰기는 handle이 바로 한다)."""
    assert proc.stdout is not None
    while True:
        try:
            line = await proc.stdout.readline()
        except ValueError:          # 너무 긴 줄 — 건너뛴다
            continue
        if not line:
            break
        for ev in engine.parse_lines(line):
            st.events.append(ev)
            try:
                handle(ev)
            except Exception:   # noqa: BLE001 — 기록 하나의 실패로 읽기를 멈추지 않는다(래퍼는 저널에도 썼다)
                pass
    st.exit_code = await proc.wait()
    if proc.pid:
        engine.clear_running(proc.pid)
        plock.OWN_PIDS.discard(proc.pid)


async def _kill(proc: asyncio.subprocess.Process) -> None:
    pid = getattr(proc, "pid", None)
    if sys.platform == "win32":
        await asyncio.to_thread(engine.kill_tree, pid)
    else:
        engine.kill_tree(pid)
    try:
        proc.kill()
    except ProcessLookupError:
        pass


async def _stop(proc: asyncio.subprocess.Process, pump: asyncio.Future, st: _Drive, grace: float) -> None:
    """취소: stdin cancel → 끝날 때까지 읽음 → grace초 안에 안 끝나면 트리 강제 종료."""
    st.cancelled = True
    try:
        assert proc.stdin is not None
        proc.stdin.write(b'{"type":"cancel"}\n')
        await proc.stdin.drain()
    except (ConnectionError, RuntimeError, AssertionError, OSError):
        pass
    done, _ = await asyncio.wait({pump}, timeout=grace)
    if not done:
        st.killed = True
        await _kill(proc)
        await asyncio.wait({pump}, timeout=10.0)


async def _drive(node: str, env: dict[str, str], payload: dict, handle, *, grace: float,
                 st: _Drive | None = None, run_id: str | None = None) -> _Drive:
    """래퍼를 끝까지 돌린다. 취소되면 정리를 마친 뒤 CancelledError를 다시 올린다(st에 상태가 남는다)."""
    st = st if st is not None else _Drive()
    try:
        proc = await _spawn(node, env, payload, run_id)
    except OSError as e:
        raise ParkingRunError(f"주차 래퍼를 실행하지 못했습니다(node 확인 필요): {type(e).__name__}") from None
    st.spawned = True
    pump = asyncio.ensure_future(_pump(proc, handle, st))
    try:
        await asyncio.shield(pump)   # 본문이 취소돼도 읽기는 계속돼야 한다
    except asyncio.CancelledError:
        cleanup = asyncio.ensure_future(_stop(proc, pump, st, grace))
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue             # 두 번째 취소(앱 종료 등)도 정리를 끊지 않는다
        st.cancelled = True
        raise
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:   # noqa: BLE001
                pass
    return st


def _last_error(events: list[dict]) -> dict | None:
    return next((e for e in reversed(events) if e.get("type") == "error"), None)


def _error_text(err: dict | None, fallback: str) -> str:
    if err is None:
        return fallback
    code = str(err.get("code") or "")
    return str(err.get("message") or "") or engine.ERROR_TEXT.get(code, fallback)


# ---- 등록 실행 ---------------------------------------------------------------------

@dataclass
class RunPlan:
    event_id: str
    folder: Path
    run_id: str
    targets: list[ParkingTarget]
    discount: str
    headless: bool
    node: str
    settings: Settings
    credentials: dict[str, str] | None
    lock_owner: str = ""
    grace: float | None = None


async def run_registration(ctx: JobContext, plan: RunPlan) -> ParkingRunSummary:
    """작업 본문(kind 'parking'). 잠금은 이 본문이 끝날 때 푼다."""
    task = asyncio.current_task()
    if task is not None:
        ACTIVE_TASKS.add(task)
    ACTIVE_RUNS.add(plan.run_id)
    try:
        return await _run(ctx, plan)
    finally:
        ACTIVE_RUNS.discard(plan.run_id)
        if task is not None:
            ACTIVE_TASKS.discard(task)
        if plan.lock_owner:
            plock.release(plan.lock_owner)


async def _run(ctx: JobContext, plan: RunPlan) -> ParkingRunSummary:
    started = now_kst()
    total = len(plan.targets)
    ids = [t.id for t in plan.targets]
    with artifact_lock(plan.event_id, PARKING_LOCK):
        jpath = records.start_journal(plan.folder, plan.run_id, ids, plan.discount, started)
    statuses: dict[str, ParkingStatus] = {}
    info = {"sha": ""}

    def handle(ev: dict) -> None:
        kind = ev.get("type")
        if kind == "hello":
            info["sha"] = str(ev.get("engine_sha256") or "")
        elif kind == "result":
            i = ev.get("index")
            status = ev.get("status")
            if not isinstance(i, int) or not 0 <= i < total or status not in ("success", "notfound", "ambiguous", "fail"):
                return
            tid = ids[i]
            if tid in statuses:
                return                       # 같은 차량 두 번 — 처음 것만
            statuses[tid] = status
            if status == "success":
                with artifact_lock(plan.event_id, PARKING_LOCK):
                    records.add_registered(plan.folder, plan.targets[i].plate, plan.discount)
            ctx.set_step(f"{len(statuses)}/{total}대 처리")
        # log는 앱 로그·작업 step에 쓰지 않는다(래퍼가 가렸어도, 4-2)

    payload = {"mode": "run", "baseUrl": plan.settings.engines.parking_base_url, "headless": plan.headless,
               "discount": plan.discount, "plates": [t.plate for t in plan.targets],
               "credentials": plan.credentials}
    ctx.set_state("running", f"0/{total}대 등록 시작")
    env = engine.wrapper_env(plan.settings, journal=jpath)
    grace = CANCEL_GRACE_S if plan.grace is None else plan.grace
    st = _Drive()
    cancelled = False
    try:
        await _drive(plan.node, env, payload, handle, grace=grace, st=st, run_id=plan.run_id)
    except asyncio.CancelledError:
        cancelled = True
        raise
    finally:
        # 정상·오류·취소 모두 여기서 기록을 마감한다(래퍼 저널이 기준).
        summary = _finish(plan, started, statuses, info["sha"], st, cancelled, jpath)
    err = _last_error(st.events)
    if summary.error_code:
        raise ParkingRunError(_error_text(err, engine.ERROR_TEXT.get(summary.error_code, "주차 등록이 끝나지 않았습니다.")))
    return summary


def _finish(plan: RunPlan, started: datetime, statuses: dict[str, ParkingStatus], sha: str,
            st: _Drive, cancelled: bool, jpath: Path) -> ParkingRunSummary:
    ids = [t.id for t in plan.targets]
    j = records.read_journal(jpath)
    merged: dict[str, ParkingStatus] = dict(j.statuses()) if j is not None else {}
    for k, v in statuses.items():
        merged.setdefault(k, v)
    events = st.events
    err = _last_error(events)
    code = str(err.get("code")) if err else None
    reported = any(e.get("type") == "report" for e in events)
    boundary = bool(err and err.get("boundary") is True) or bool(j is not None and j.end is not None
                                                                 and j.end.get("boundary") is True)
    killed = st.killed
    if st.cancelled:
        cancelled = True
    # 결과 순서(index)로 보아 마지막 결과 다음 차량
    done_idx = [i for i, tid in enumerate(ids) if tid in merged]
    nxt = (max(done_idx) + 1) if done_idx else 0
    if code == "session_lost":
        # 연속 실패 2건은 '확인 필요'. 남은 차량은 결과 없음 = 미실행(다음 실행 대상)
        for i in sorted(done_idx)[-2:]:
            if merged.get(ids[i]) == "fail":
                merged[ids[i]] = "check"
    elif st.spawned and nxt < len(ids) and (
            killed or (not reported and code not in _PRELOOP_CODES and code != "cancelled" and not boundary)):
        # 끝 표시 없이 끝남(강제 종료·잡히지 않은 래퍼 오류·알 수 없는 종료) → 진행 중이던 한 대는 '확인 필요'.
        # 래퍼가 차량 경계에서 끝났다고 알린 오류(boundary: 엔진 불러오기 실패·반복 전 브라우저 오류·재동기화 실패)는
        # 그다음 차량을 시작하지 않았으므로 붙이지 않는다.
        merged[ids[nxt]] = "check"
    error_code = None
    if code in _FAIL_CODES:
        error_code = code
    elif not reported and not cancelled and code != "cancelled":
        error_code = "internal"
    summary = ParkingRunSummary(
        id=plan.run_id, started_at=started, finished_at=now_kst(), discount=plan.discount,
        statuses=merged, counts=records.count(merged), engine_sha256=sha, error_code=error_code,
        cancelled=cancelled or code == "cancelled")
    with artifact_lock(plan.event_id, PARKING_LOCK):
        reg = records.read_registered(plan.folder)
        for t in plan.targets:
            if merged.get(t.id) == "success" and records.norm_plate(t.plate) not in reg:
                records.add_registered(plan.folder, t.plate, plan.discount)
        records.append_run(plan.folder, summary)
    return summary


# ---- 세션 만들기 -------------------------------------------------------------------

@dataclass
class SessionPlan:
    node: str
    settings: Settings
    credentials: dict[str, str]
    lock_owner: str = ""
    grace: float | None = None


async def make_session(ctx: JobContext, plan: SessionPlan) -> dict:
    """작업 본문(kind 'parking_session', event_id '@global'). 화면을 띄워(headed) 로그인한다(4-3)."""
    task = asyncio.current_task()
    if task is not None:
        ACTIVE_TASKS.add(task)
    try:
        ctx.set_state("running", "주차 사이트에 로그인하는 중")
        payload = {"mode": "login", "baseUrl": plan.settings.engines.parking_base_url, "headless": False,
                   "credentials": plan.credentials}
        grace = CANCEL_GRACE_S if plan.grace is None else plan.grace
        st = await _drive(plan.node, engine.wrapper_env(plan.settings), payload, lambda ev: None, grace=grace)
        report = next((e for e in st.events if e.get("type") == "report"), None)
        if report is not None and report.get("ok") and st.exit_code == 0:
            return {"ok": True}
        raise ParkingRunError(_error_text(_last_error(st.events), "주차 세션을 만들지 못했습니다."))
    finally:
        if task is not None:
            ACTIVE_TASKS.discard(task)
        if plan.lock_owner:
            plock.release(plan.lock_owner)


# ---- 앱 수명주기 훅(통합 갈래가 main.py lifespan에 연결) ----------------------------

async def wait_for_parking(timeout: float = SHUTDOWN_WAIT_S) -> None:
    """앱 종료 때: cancel_all() 뒤에 불러 주차 작업 태스크만 최대 timeout초 기다린다. 다른 작업은 기다리지 않는다."""
    loop = asyncio.get_running_loop()
    tasks = {t for t in ACTIVE_TASKS if not t.done() and t.get_loop() is loop}
    if tasks:
        await asyncio.wait(tasks, timeout=timeout)


def reconcile_all(root: Path) -> int:
    """앱 시작 때: 행사 루트 아래 끝 기록 없는 주차 저널을 모두 맞춘다(4-4). 맞춘 실행 수."""
    n = 0
    try:
        folders = [p for p in Path(root).iterdir() if p.is_dir()]
    except OSError:
        return 0
    for folder in folders:
        if not records.runs_dir(folder).is_dir():
            continue
        try:
            n += len(records.reconcile(folder, active_runs=live_runs()))
        except (OSError, ValueError):
            continue
    return n


def on_startup(config_dir: Path) -> int:
    """lifespan 시작 훅: 설정의 행사 루트가 있으면 reconcile_all. 설정이 없거나 깨졌으면 아무것도 안 한다."""
    from app import settings as settings_mod
    try:
        s = settings_mod.load(config_dir)
    except settings_mod.SettingsError:
        return 0
    if not s.events_root or not Path(s.events_root).is_dir():
        return 0
    return reconcile_all(Path(s.events_root))
