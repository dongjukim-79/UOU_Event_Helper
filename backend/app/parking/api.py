"""주차 API(docs/stage3-design.md 7-2). main.py 등록은 통합 갈래가 한다 — SPA 경로보다 먼저 include_router.

| GET    /api/parking/check                         | ParkingCheck(브라우저를 띄우지 않는 래퍼 check 모드) |
| PUT    /api/parking/account                       | 계정 저장(보안 저장소 nicepark:default, JSON {id,pw}). 값은 돌려주지 않는다 |
| DELETE /api/parking/account                       | 계정 삭제 |
| POST   /api/parking/session                       | 세션 만들기 → 202 JobView(kind parking_session, event_id '@global'). 409 parking_busy |
| DELETE /api/parking/session                       | 세션 지우기(앱 데이터 폴더의 auth.json). 실행 중이면 409 parking_busy |
| GET    /api/events/{id}/parking                   | ParkingView(끝나지 않은 저널이 있으면 먼저 맞춘다) |
| PUT    /api/events/{id}/parking/targets           | ParkingTargets(revision CAS) → ParkingView. 다르면 409 roster_conflict |
| POST   /api/events/{id}/parking/targets/from-roster | 명단에서 대상 제안(저장 안 함) → ParkingView |
| POST   /api/events/{id}/parking/runs              | ParkingRunRequest → 202 JobView(kind parking, 상태 running). 409 parking_busy |

명단 값이 오가는 API는 모두 로컬(127.0.0.1)뿐이고 응답을 앱 로그에 남기지 않는다. 차량번호는 오류 문구에 넣지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Request

from app import secrets as secret_store
from app.api.deps import ApiError, load_settings
from app.contracts import (JobView, ParkingAccount, ParkingCheck, ParkingRunRequest, ParkingTargets, ParkingView,
                           Settings)
from app.docs.store import artifact_lock
from app.events.store import now_kst
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import TERMINAL, JobConflict, JobManager, JobNotFound
from app.modules import registry
from app.parking import engine, records, runner
from app.parking import lock as plock
from app.privacy import GLOBAL_EVENT_ID, PARKING_LOCK

router = APIRouter(tags=["parking"])
MODULE_ID = "parking"


def _busy_error(e: plock.ParkingBusy) -> ApiError:
    return ApiError(409, "parking_busy", str(e))


def _stale_checker(m: JobManager):
    """잠금을 쥔 작업이 이미 끝났는가(본문이 시작되기 전에 취소돼 잠금이 남은 경우)."""
    def is_stale(owner: str) -> bool:
        if owner.startswith("t_"):
            return False
        try:
            v = m.get(owner)
        except JobNotFound:
            return True
        return v.state in TERMINAL and m.running(v.event_id, v.module_id) is None
    return is_stale


def _require_enabled() -> None:
    registry.require_enabled(MODULE_ID, "주차등록 모듈이 아직 열리지 않았습니다.")


def _event_folder(request: Request, event_id: str) -> tuple[Path, Settings]:
    _require_enabled()
    from app.api.events import _store   # 행사 저장소는 events API가 앱에 하나씩 둔다
    store, s = _store(request)
    _, name = store.get(event_id)
    return store.root / name, s


def _mark_task(request: Request, event_id: str, key: str) -> None:
    """일정 업무 하나를 '예정' → '진행 중'(8장). 실패해도 본 동작은 막지 않는다."""
    from app.api.events import _store
    from app.contracts import SchedulePatch, TaskState
    from app.schedule.planner import apply_patch
    try:
        store, _ = _store(request)
        with store.schedule_lock(event_id):
            _, folder = store.get(event_id)
            sf = store.read_schedule(event_id, folder)
            state = sf.tasks.get(key, TaskState())
            if state.removed or state.status != "예정":
                return
            store.write_schedule(event_id, apply_patch(sf, key, SchedulePatch(status="진행 중")))
    except Exception:   # noqa: BLE001 — 일정 표시는 부가 기능
        return


def _view(request: Request, event_id: str, folder: Path, *, targets: ParkingTargets | None = None,
          extra: list | None = None) -> ParkingView:
    saved = records.read_targets(folder)
    t = targets if targets is not None else saved
    runs = records.read_runs(folder)
    roster = records.read_roster(folder)
    registered = records.read_registered(folder)
    reg_ids = [x.id for x in t.targets if records.norm_plate(x.plate) in registered]
    sha = next((r.engine_sha256 for r in reversed(runs) if r.engine_sha256), None)
    findings = list(extra or []) + records.findings_for(t, roster, runs, sha, engine.verified(sha) if sha else None)
    running = get_manager(request).running(event_id, MODULE_ID)
    return ParkingView(targets=t, last_status=records.last_status(runs), registered=reg_ids, runs=runs,
                       findings=findings, roster_changed=records.roster_changed(saved, roster),
                       running_job=running, consent_unknown=records.consent_unknown_count(roster))


# ---- 점검·계정·세션(행사와 무관) -----------------------------------------------------

@router.get("/api/parking/check", response_model=ParkingCheck)
def parking_check(request: Request) -> ParkingCheck:
    _require_enabled()
    # 동기 함수 — 래퍼 check 모드를 하위 프로세스로 돌리므로 FastAPI 스레드풀에서 돈다.
    return engine.run_check(load_settings(request))


@router.put("/api/parking/account")
def save_account(body: ParkingAccount) -> dict:
    _require_enabled()
    value = json.dumps({"id": body.id, "pw": body.pw}, ensure_ascii=False)
    secret_store.set_secret(secret_store.parking_key(), value)
    return {"account_saved": True}


@router.delete("/api/parking/account")
def delete_account() -> dict:
    _require_enabled()
    secret_store.delete_secret(secret_store.parking_key())
    return {"account_saved": False}


@router.post("/api/parking/session", status_code=202, response_model=JobView)
async def start_session(request: Request) -> JobView:
    _require_enabled()
    s = load_settings(request)
    try:
        node = engine.require_runnable(s)
    except engine.EngineMissing as e:
        raise ApiError(422, "engine", str(e)) from e
    creds = engine.credentials()
    if creds is None:
        raise ApiError(422, "invalid", "주차 계정이 저장돼 있지 않습니다. 아이디·비밀번호를 먼저 저장하세요.")
    m = get_manager(request)
    try:
        token = plock.acquire(_stale_checker(m))
    except plock.ParkingBusy as e:
        raise _busy_error(e) from e
    plan = runner.SessionPlan(node=node, settings=s, credentials=creds)

    async def body(ctx):
        return await runner.make_session(ctx, plan)

    try:
        view = m.submit(GLOBAL_EVENT_ID, MODULE_ID, body, kind="parking_session", initial_state="running",
                        step="세션 만들기 준비")
    except JobConflict as e:
        plock.release(token)
        raise conflict_error(e) from e
    except BaseException:
        plock.release(token)
        raise
    plan.lock_owner = plock.transfer(token, view.id)
    return view


@router.delete("/api/parking/session")
def delete_session(request: Request) -> dict:
    _require_enabled()
    m = get_manager(request)
    try:
        token = plock.acquire(_stale_checker(m))
    except plock.ParkingBusy as e:
        raise _busy_error(e) from e
    try:
        engine.session_path().unlink(missing_ok=True)
    finally:
        plock.release(token)
    return {"session": False}


# ---- 행사별 ---------------------------------------------------------------------

@router.get("/api/events/{event_id}/parking", response_model=ParkingView)
def get_parking(event_id: str, request: Request) -> ParkingView:
    folder, _ = _event_folder(request, event_id)
    with artifact_lock(event_id, PARKING_LOCK):
        records.reconcile(folder, active_runs=runner.live_runs())
    return _view(request, event_id, folder)


@router.put("/api/events/{event_id}/parking/targets", response_model=ParkingView)
def save_targets(event_id: str, body: ParkingTargets, request: Request) -> ParkingView:
    folder, _ = _event_folder(request, event_id)
    with artifact_lock(event_id, PARKING_LOCK):
        disk = records.read_targets(folder)
        if body.revision != disk.revision:
            raise ApiError(409, "roster_conflict",
                           "다른 곳에서 주차 대상을 먼저 바꿨습니다. 다시 불러온 뒤 고치세요.")
        new = records.normalize_targets(body, disk).model_copy(
            update={"revision": disk.revision + 1, "confirmed_at": now_kst()})
        records.write_targets(folder, new)
    _mark_task(request, event_id, "parking")      # D-2 '차량번호 확정'(질문 22)
    return _view(request, event_id, folder)


@router.post("/api/events/{event_id}/parking/targets/from-roster", response_model=ParkingView)
def propose_targets(event_id: str, request: Request) -> ParkingView:
    folder, _ = _event_folder(request, event_id)
    current = records.read_targets(folder)
    proposal, notes = records.targets_from_roster(records.read_roster(folder), current)
    return _view(request, event_id, folder, targets=proposal, extra=notes)


@router.post("/api/events/{event_id}/parking/runs", status_code=202, response_model=JobView)
async def start_run(event_id: str, body: ParkingRunRequest, request: Request) -> JobView:
    _require_enabled()
    folder, s = _event_folder(request, event_id)
    try:
        node = engine.require_runnable(s)
    except engine.EngineMissing as e:
        raise ApiError(422, "engine", str(e)) from e
    m = get_manager(request)
    with artifact_lock(event_id, PARKING_LOCK):
        records.reconcile(folder, active_runs=runner.live_runs())
        targets = records.read_targets(folder)
        try:
            picked = records.select(targets, body, records.read_runs(folder), records.read_registered(folder),
                                    records.read_roster(folder))
        except records.NothingToRun as e:
            raise ApiError(422, "invalid", str(e)) from e
    creds = engine.credentials()     # 없어도 세션이 살아 있으면 돈다(만료면 래퍼가 login_* 로 알린다)
    try:
        token = plock.acquire(_stale_checker(m))
    except plock.ParkingBusy as e:
        raise _busy_error(e) from e
    plan = runner.RunPlan(event_id=event_id, folder=folder, run_id=records.new_run_id(), targets=picked,
                          discount=body.discount, headless=body.headless and s.engines.parking_headless,
                          node=node, settings=s, credentials=creds)

    async def job_body(ctx):
        return await runner.run_registration(ctx, plan)

    try:
        view = m.submit(event_id, MODULE_ID, job_body, kind="parking", initial_state="running",
                        step=f"0/{len(picked)}대 대기")
    except JobConflict as e:
        plock.release(token)
        raise conflict_error(e) from e
    except BaseException:
        plock.release(token)
        raise
    plan.lock_owner = plock.transfer(token, view.id)
    _mark_task(request, event_id, "parking_run")
    return view
