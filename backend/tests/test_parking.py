"""주차 백엔드 시험(docs/stage3-design.md 9장 '주차 백엔드', 3-4, 4-4·4-5, 6-5).

기록·대상 고르기·검사는 단위로, 실행·취소·종료 대기·API는 가짜 엔진(Node)으로 돈다. 실제 nicepark에 접속하지 않고,
사용자 키체인·앱 데이터 폴더에도 닿지 않는다(메모리 키체인, 세션 폴더는 임시 폴더). 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import secrets as secret_store
from app import settings as settings_mod
from app.contracts import (Attendee, EngineSettings, ExporterSettings, ParkingRunRequest, ParkingRunSummary,
                           ParkingTarget, ParkingTargets, RosterFile, Settings)
from app.jobs.api import router as jobs_router
from app.jobs.manager import JobManager
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app
from app.modules.registry import ENV_MODULES
from app.parking import api as parking_api
from app.parking import engine, records, runner
from app.parking import lock as plock
from app.privacy import GLOBAL_EVENT_ID, parking_registered_path, parking_runs_path, roster_path

from test_parking_wrapper import NODE, PLATE_SHAPES, fake_chromium, make_engine

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "modules": ["schedule", "roster", "parking"],   # 일정표는 이 행사에서 고른 모듈의 업무만 보인다
}
needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어 주차 실행 시험을 건너뜀")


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
def isolated(monkeypatch, tmp_path):
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    monkeypatch.setenv(engine.ENV_DATA_DIR, str(tmp_path / "앱 데이터" / "parking"))
    monkeypatch.setenv(ENV_MODULES, "parking")
    plock.reset()
    yield
    plock.reset()
    keyring.set_keyring(prev)


def att(i: int, plate: str, *, consent: str | None = "동의", attendance: str = "참석") -> Attendee:
    return Attendee(id=f"a_{i:012d}", name=f"가상{i:02d}", car_plate=plate, attendance=attendance,
                    consent={"주차업체": consent} if consent else {})


def tg(tid: str, plate: str, **kw) -> ParkingTarget:
    return ParkingTarget(id=tid, plate=plate, **kw)


def write_roster(folder: Path, people: list[Attendee]) -> None:
    p = roster_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(RosterFile(attendees=people).model_dump_json(), encoding="utf-8")


# ---- 기록·고르기(단위) -------------------------------------------------------------

def test_select_scopes():
    t = ParkingTargets(targets=[tg("p_aaaa", "12가3456"), tg("p_bbbb", "34나0000"), tg("p_cccc", "56다1111"),
                                tg("p_dddd", "7라2222"), tg("p_eeee", "88가3333"), tg("p_ffff", "99가4444")])
    runs = [ParkingRunSummary(id="r_000001", started_at=datetime.now(timezone.utc), discount="d",
                              statuses={"p_aaaa": "success", "p_bbbb": "notfound", "p_cccc": "ambiguous",
                                        "p_dddd": "fail", "p_eeee": "check"})]
    reg = {"12가3456": {"plate": "12가3456"}}
    pick = lambda **kw: [x.id for x in records.select(t, ParkingRunRequest(discount="d", **kw), runs, reg)]  # noqa: E731
    assert pick() == ["p_ffff"]                                   # 결과 없음만
    assert pick(scope="retry") == ["p_bbbb"]                      # notfound만 — fail·ambiguous·check는 빠짐
    assert pick(scope="selected", target_ids=["p_dddd", "p_cccc", "p_aaaa"]) == ["p_cccc", "p_dddd"]  # 성공은 빠짐
    assert pick(scope="selected", target_ids=["p_aaaa"], reregister=True) == ["p_aaaa"]
    with pytest.raises(records.NothingToRun):
        records.select(t, ParkingRunRequest(discount="d", scope="selected", target_ids=["p_zzzz"]), runs, reg)


def test_active_targets_dedupe_format_excluded():
    t = ParkingTargets(targets=[tg("p_aaaa", "12가3456"), tg("p_bbbb", "12가3456"), tg("p_cccc", "없음"),
                                tg("p_dddd", "34가0000", excluded=True), tg("p_eeee", "7가1111")])
    assert [x.id for x in records.active_targets(t)] == ["p_aaaa", "p_eeee"]
    kinds = [f.kind for f in records.findings_for(t, None, [], None, None)]
    assert kinds == ["차량번호 형식", "중복 후보"]


def test_normalize_targets():
    t = records.normalize_targets(ParkingTargets(targets=[
        tg("", "서울 12가-3456"), tg("p_aaaa", "34 나 0000"), tg("p_aaaa", "56다1111"), tg("../x", "7라 2222")]))
    plates = [x.plate for x in t.targets]
    ids = [x.id for x in t.targets]
    assert plates == ["12가3456", "34나0000", "56다1111", "7라2222"]
    assert ids[1] == "p_aaaa" and len(set(ids)) == 4 and all(i.startswith("p_") for i in ids)


def test_targets_from_roster_consent_and_attendance():
    roster = RosterFile(attendees=[
        att(1, "12가3456"),                              # 동의 → 대상
        att(2, "서울34나0000"),                          # 지역명 → 정규화해 대상
        att(3, "56다1111", consent=None),                # 모름 → 빠짐, '동의 확인 안 됨'
        att(4, "7라2222", consent="미동의"),            # 미동의 → 빠짐
        att(5, "88가3333", attendance="불참"),           # 불참 → 빠짐
        att(6, "차 없어요"),                             # 형식 아님 → 빠짐 + 주의
        att(7, ""),                                      # 차량 없음
    ])
    current = ParkingTargets(revision=3, targets=[
        tg("p_keep", "12가3456", attendee_id="a_000000000001", note="메모"),
        tg("p_man1", "99가4444"),                                     # 수동 추가는 유지
        tg("p_user", "56다1111", attendee_id="a_000000000003", note="동의 확인: 사용자"),
        tg("p_gone", "11가1111", attendee_id="a_000000000005"),      # 불참이 된 사람은 빠짐
    ])
    prop, notes = records.targets_from_roster(roster, current)
    got = {(x.id, x.plate, x.attendee_id) for x in prop.targets}
    assert ("p_keep", "12가3456", "a_000000000001") in got
    assert ("p_man1", "99가4444", None) in got
    assert ("p_user", "56다1111", "a_000000000003") in got
    assert any(x.plate == "34나0000" and x.attendee_id == "a_000000000002" for x in prop.targets)
    assert not any(x.attendee_id in ("a_000000000004", "a_000000000005", "a_000000000006") for x in prop.targets)
    assert prop.revision == 3
    msgs = " ".join(f.message for f in notes)
    assert "동의 확인 안 됨 1명" in msgs and "미동의 1명" in msgs
    assert [f.kind for f in notes] == ["동의", "동의", "차량번호 형식"]
    # 사람이 넣은 '모름' 대상은 6-5 '동의 없음' 주의
    f = records.findings_for(prop, roster, [], None, None)
    assert any(x.kind == "동의" and "동의 없음 1명" in x.message for x in f)


def test_roster_changed():
    roster = RosterFile(attendees=[att(1, "12가3456"), att(2, "34나0000", consent="미동의")])
    t = ParkingTargets(confirmed_at=datetime.now(timezone.utc),
                       targets=[tg("p_aaaa", "12가3456", attendee_id="a_000000000001")])
    assert not records.roster_changed(t, roster)
    roster.attendees[0].car_plate = "12가9999"
    assert records.roster_changed(t, roster)
    roster.attendees[0].car_plate = "12가3456"
    roster.attendees.append(att(3, "56다1111"))           # 새로 대상이 될 사람
    assert records.roster_changed(t, roster)
    assert not records.roster_changed(t.model_copy(update={"confirmed_at": None}), roster)


def test_findings_field_check_and_engine_hash():
    t = ParkingTargets(targets=[tg("p_aaaa", "12가3456"), tg("p_bbbb", "34나0000"), tg("p_cccc", "56다1111")])
    runs = [ParkingRunSummary(id="r_000001", started_at=datetime.now(timezone.utc), discount="d",
                              statuses={"p_aaaa": "fail", "p_bbbb": "ambiguous", "p_cccc": "check"})]
    f = records.findings_for(t, None, runs, "ffff0000", False)
    assert [x.kind for x in f] == ["현장 확인", "현장 확인", "엔진 판"]
    assert "실패 1대" in f[0].message and "확인 필요 2대" in f[1].message
    text = json.dumps([x.model_dump() for x in f], ensure_ascii=False)
    assert "12가3456" not in text and "34나0000" not in text


def test_reconcile_unfinished_journal(tmp_path):
    folder = tmp_path / "행사"
    records.write_targets(folder, ParkingTargets(targets=[tg("p_aaaa", "12가3456"), tg("p_bbbb", "34가0000"),
                                                          tg("p_cccc", "56가1111")]))
    started = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
    j = records.start_journal(folder, "r_unfinished1", ["p_aaaa", "p_bbbb", "p_cccc"], "1시간 무료", started)
    with open(j, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "result", "index": 0, "total": 3, "status": "success", "reason": ""}) + "\n")
        f.write('{"type":"result","index":1,')        # 끊긴 반쪽 줄
    assert records.reconcile(folder, active_runs={"r_unfinished1"}) == []    # 이 앱에서 도는 실행은 건드리지 않음
    assert records.reconcile(folder) == ["r_unfinished1"]
    run = records.read_runs(folder)[-1]
    assert run.unfinished and run.statuses == {"p_aaaa": "success", "p_bbbb": "check"}    # 진행 중이던 한 대
    assert "12가3456" in records.read_registered(folder)
    assert records.reconcile(folder) == []                                        # 두 번 맞추지 않음
    assert "12가3456" not in parking_runs_path(folder).read_text(encoding="utf-8")


def test_registered_shape_like_launcher(tmp_path):
    records.add_registered(tmp_path, "12가3456", "1시간 무료")
    records.add_registered(tmp_path, "12가3456", "10시간 유료")     # 이미 있으면 그대로
    data = json.loads(parking_registered_path(tmp_path).read_text(encoding="utf-8"))
    assert list(data) == ["12가3456"] and set(data["12가3456"]) == {"plate", "discount", "time"}
    assert data["12가3456"]["discount"] == "1시간 무료"


def test_global_lock():
    t1 = plock.acquire()
    with pytest.raises(plock.ParkingBusy):
        plock.acquire()
    plock.transfer(t1, "j_owner")
    with pytest.raises(plock.ParkingBusy):
        plock.acquire(lambda owner: False)
    t2 = plock.acquire(lambda owner: owner == "j_owner")     # 이미 끝난 작업의 잠금은 넘겨받는다
    plock.release("j_owner")                                  # 옛 주인이 풀어도 새 주인 것은 그대로
    assert plock.holder() == t2
    plock.release(t2)
    assert plock.holder() is None


def test_credentials_from_keyring():
    assert engine.credentials() is None
    secret_store.set_secret("nicepark:default", "not json")
    assert engine.credentials() is None
    secret_store.set_secret("nicepark:default", json.dumps({"id": "tester"}))
    assert engine.credentials() is None
    secret_store.set_secret("nicepark:default", json.dumps({"id": "tester", "pw": "x"}))
    assert engine.credentials() == {"id": "tester", "pw": "x"}


def test_wrapper_env_electron_and_no_secrets(tmp_path):
    root = make_engine(tmp_path, electron=True)
    s = Settings(engines=EngineSettings(parking_engine_dir=str(root)))
    assert engine.electron_browsers(root) is None                 # pw-browsers가 없으면 넘기지 않음
    (tmp_path / "resources" / "pw-browsers").mkdir()
    env = engine.wrapper_env(s, journal=tmp_path / "j.jsonl")
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "resources" / "pw-browsers")
    assert env["PARKING_ENGINE"] == str(root / "automation" / "nicepark.js")
    assert env["PARKING_DATA_DIR"] == str(engine.data_dir()) and env["PARKING_JOURNAL"].endswith("j.jsonl")
    secret_store.set_secret("nicepark:default", json.dumps({"id": "tester", "pw": "x-secret-pw"}))
    assert "x-secret-pw" not in json.dumps(engine.wrapper_env(s))
    src = make_engine(tmp_path / "src")                  # 소스 설치: 동봉 브라우저 경로를 넘기지 않는다
    assert engine.electron_browsers(src) is None


def test_verified_hash_prefix():
    assert engine.verified("656aaa147c62a244" + "0" * 48)
    assert not engine.verified("0" * 64) and not engine.verified(None)


@needs_node
def test_run_check_electron_layout(tmp_path):
    root = make_engine(tmp_path, electron=True)
    fake_chromium(tmp_path / "resources" / "pw-browsers")
    s = Settings(engines=EngineSettings(parking_engine_dir=str(root)), exporter=ExporterSettings(node_path=NODE))
    c = engine.run_check(s)
    assert c.engine_found and c.chromium and c.playwright == "9.9.9-fake"
    assert c.discounts == ["1시간 무료", "10시간 유료"] and not c.engine_verified
    assert not c.session and not c.account_saved
    assert any("검증 목록" in p for p in c.problems) and any("세션" in p for p in c.problems)


def test_run_check_without_engine(tmp_path):
    c = engine.run_check(Settings())
    assert not c.engine_found and any("엔진 폴더" in p for p in c.problems)


# ---- 실행(가짜 엔진, 작업 관리자 직접) ---------------------------------------------

def _plan(tmp_path: Path, plates: list[str], *, user="tester", grace=None, delay=None, monkeypatch=None):
    root = make_engine(tmp_path)
    folder = tmp_path / "events" / "행사 폴더"
    folder.mkdir(parents=True)
    targets = [tg(f"p_{i:04d}", p) for i, p in enumerate(plates)]
    records.write_targets(folder, ParkingTargets(targets=targets))
    s = Settings(engines=EngineSettings(parking_engine_dir=str(root)), exporter=ExporterSettings(node_path=NODE))
    if monkeypatch is not None and delay is not None:
        monkeypatch.setenv("FAKE_PARKING_DELAY_MS", str(delay))
    plan = runner.RunPlan(event_id="e_test", folder=folder, run_id=records.new_run_id(), targets=targets,
                          discount="1시간 무료", headless=True, node=NODE or "node", settings=s,
                          credentials={"id": user, "pw": "x"}, grace=grace)
    return plan, root


def _manager() -> JobManager:
    return JobManager(queue=ProviderQueue(), dependency_resolver=lambda mid: [])


@needs_node
async def test_run_writes_records(tmp_path):
    plan, root = _plan(tmp_path, ["12가3456", "34나0000", "56다1111", "7라2222"])
    m = _manager()
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    assert view.kind == "parking"
    await m.drain(timeout=30)
    v = m.get(view.id)
    assert v.state == "done" and v.kind == "parking"
    summary = records.read_runs(plan.folder)[-1]
    assert summary.statuses == {"p_0000": "success", "p_0001": "notfound", "p_0002": "ambiguous", "p_0003": "fail"}
    assert summary.engine_sha256 and not summary.cancelled and summary.error_code is None
    assert list(records.read_registered(plan.folder)) == ["12가3456"]
    # 실행 기록·저널에 번호판이 없다. 런처 data/registered.json은 그대로
    for p in (parking_runs_path(plan.folder), records.journal_path(plan.folder, plan.run_id)):
        assert not PLATE_SHAPES.search(p.read_text(encoding="utf-8"))
    assert (root / "data" / "registered.json").read_text(encoding="utf-8") == "{}\n"
    assert m.result(view.id).id == plan.run_id


@needs_node
async def test_cancel_drains_until_boundary(tmp_path, monkeypatch):
    plan, _ = _plan(tmp_path, ["12바3456", "34바0000", "56바1111", "78바2222", "90바3333"],
                    delay=400, monkeypatch=monkeypatch)
    m = _manager()
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    jpath = records.journal_path(plan.folder, plan.run_id)
    for _ in range(100):                       # 첫 결과가 저널과 registered.json에 쓰일 때까지
        await asyncio.sleep(0.05)
        if jpath.is_file() and len(jpath.read_text(encoding="utf-8").splitlines()) >= 2 \
                and records.read_registered(plan.folder):
            break
    # 실행이 끝나기 전에 성공분이 이미 디스크에 있다(작업 관리자는 메모리에만 있으므로)
    assert records.read_registered(plan.folder) and m.get(view.id).state == "running"
    assert "/5대" in m.get(view.id).step
    m.cancel(view.id)                          # 본문 태스크에 바로 task.cancel()
    await m.drain(timeout=30)
    assert m.get(view.id).state == "cancelled"
    summary = records.read_runs(plan.folder)[-1]
    assert summary.cancelled
    done = [k for k, v in summary.statuses.items() if v == "success"]
    assert 1 <= len(done) < 5                                       # 취소 뒤 다음 경계까지의 성공분이 남음
    assert "check" not in summary.statuses.values()                 # 경계에서 끝났으니 확인 필요 없음
    assert len(records.read_registered(plan.folder)) == len(done)
    assert not runner.ACTIVE_TASKS and not plock.busy()


@needs_node
async def test_cancel_force_kill_marks_check(tmp_path):
    plan, _ = _plan(tmp_path, ["12가3456", "34자0000", "56가1111"], grace=0.5)
    m = _manager()
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    jpath = records.journal_path(plan.folder, plan.run_id)
    for _ in range(100):
        await asyncio.sleep(0.05)
        if jpath.is_file() and len(jpath.read_text(encoding="utf-8").splitlines()) >= 2:
            break
    m.cancel(view.id)
    await m.drain(timeout=30)
    assert m.get(view.id).state == "cancelled"
    summary = records.read_runs(plan.folder)[-1]
    # 끝나지 않는 차량(취소에도 반응 없음) → 강제 종료, 진행 중이던 한 대는 '확인 필요', 나머지는 미실행
    assert summary.statuses == {"p_0000": "success", "p_0001": "check"} and summary.cancelled


@needs_node
async def test_session_lost_fails_job_and_marks_check(tmp_path):
    plan, _ = _plan(tmp_path, ["12가3456", "34마0000", "56마1111", "78가2222"])
    m = _manager()
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    await m.drain(timeout=30)
    v = m.get(view.id)
    assert v.state == "failed" and "세션" in (v.error or "")
    summary = records.read_runs(plan.folder)[-1]
    assert summary.error_code == "session_lost"
    assert summary.statuses == {"p_0000": "success", "p_0001": "check", "p_0002": "check"}   # p_0003은 미실행
    t = records.read_targets(plan.folder)
    assert [x.id for x in records.select(t, ParkingRunRequest(discount="d"), records.read_runs(plan.folder),
                                         records.read_registered(plan.folder))] == ["p_0003"]


@needs_node
@pytest.mark.parametrize("user,code", [("timeout", "login_timeout"), ("noform", "login_failed"),
                                       ("nobrowser", "browser_missing")])
async def test_login_errors_fail_job_without_check(tmp_path, user, code):
    plan, _ = _plan(tmp_path, ["12가3456", "34가0000"], user=user)
    m = _manager()
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    await m.drain(timeout=30)
    assert m.get(view.id).state == "failed"
    summary = records.read_runs(plan.folder)[-1]
    assert summary.error_code == code and summary.statuses == {}


@needs_node
async def test_shutdown_waits_for_parking_only(tmp_path, monkeypatch):
    plan, _ = _plan(tmp_path, ["12바3456", "34바0000", "56바1111"], delay=300, monkeypatch=monkeypatch)
    m = _manager()
    other_done = asyncio.Event()

    async def other(ctx):
        try:
            await asyncio.sleep(60)
        finally:
            other_done.set()

    m.submit("e_test", "plan", other)
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    await asyncio.sleep(0.6)
    m.cancel_all()                                       # lifespan과 같은 순서
    await runner.wait_for_parking(timeout=30)
    assert not runner.ACTIVE_TASKS
    assert records.read_runs(plan.folder)[-1].cancelled      # 래퍼가 경계에서 끝나고 기록을 마감함
    await asyncio.sleep(0)
    assert m.get(view.id).state == "cancelled"


def test_cancel_timeout_for_parking_jobs():
    assert runner.cancel_timeout("parking") == 40 and runner.cancel_timeout("parking_session") == 40
    assert runner.cancel_timeout("doc") == 10


def test_on_startup_reconciles(tmp_path):
    root = tmp_path / "events"
    folder = root / "2026-12-04_가상 공유회"
    records.write_targets(folder, ParkingTargets(targets=[tg("p_aaaa", "12가3456")]))
    records.start_journal(folder, "r_startup01", ["p_aaaa"], "1시간 무료", datetime.now(timezone.utc))
    cfg = tmp_path / "config"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    assert runner.on_startup(cfg) == 1
    assert records.read_runs(folder)[-1].statuses == {"p_aaaa": "check"}
    assert runner.on_startup(tmp_path / "없는 설정") == 0


# ---- API ------------------------------------------------------------------------

@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    eng = make_engine(tmp_path)
    settings_mod.save(Settings(events_root=str(root), engines=EngineSettings(parking_engine_dir=str(eng)),
                               exporter=ExporterSettings(node_path=NODE)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    before = list(a.router.routes)
    a.include_router(parking_api.router)
    a.include_router(jobs_router)
    added = a.router.routes[len(before):]
    a.router.routes[:] = added + before            # SPA 경로보다 먼저(통합 갈래가 main.py에서 할 일)
    a.state.jobs = _manager()
    a.state.engine_root = eng
    return a


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client) -> tuple[str, str]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201
    body = r.json()
    return body["event"]["id"], body["folder"]


async def _folder(app, client, eid: str) -> Path:
    s = settings_mod.load(app.state.config_dir)
    r = await client.get(f"/api/events/{eid}")
    return Path(s.events_root) / r.json()["folder"]


async def test_api_targets_cas_and_from_roster(app, client):
    eid, _ = await _event(client)
    folder = await _folder(app, client, eid)
    write_roster(folder, [att(1, "12가3456"), att(2, "34나0000", consent=None), att(3, "없음")])
    r = await client.post(f"/api/events/{eid}/parking/targets/from-roster")
    assert r.status_code == 200
    prop = r.json()
    assert [x["plate"] for x in prop["targets"]["targets"]] == ["12가3456"]
    assert any("동의 확인 안 됨 1명" in f["message"] for f in prop["findings"])
    assert not (folder / "private" / "parking" / "targets.json").exists()     # 제안은 저장하지 않음

    body = prop["targets"] | {"targets": prop["targets"]["targets"] + [{"id": "", "plate": "서울 56다 1111"}]}
    r = await client.put(f"/api/events/{eid}/parking/targets", json=body)
    assert r.status_code == 200
    v = r.json()
    assert v["targets"]["revision"] == 1 and v["targets"]["confirmed_at"]
    assert [x["plate"] for x in v["targets"]["targets"]] == ["12가3456", "56다1111"]
    r = await client.put(f"/api/events/{eid}/parking/targets", json=body)       # 옛 revision
    assert r.status_code == 409 and r.json()["code"] == "roster_conflict"
    assert "12가3456" not in r.text
    # 일정: D-2 '차량번호 확정'만 진행 중(D-day '등록 실행'은 그대로)
    tasks = {t["key"]: t for t in (await client.get(f"/api/events/{eid}/schedule")).json()["tasks"]}
    assert tasks["parking"]["status"] == "진행 중" and tasks["parking_run"]["status"] == "예정"


async def test_api_account_never_returns_value(client):
    r = await client.put("/api/parking/account", json={"id": "tester", "pw": "x-secret-pw"})
    assert r.status_code == 200 and r.json() == {"account_saved": True}
    assert json.loads(secret_store.get_secret("nicepark:default")) == {"id": "tester", "pw": "x-secret-pw"}
    r = await client.get("/api/parking/check")
    assert r.status_code == 200 and "x-secret-pw" not in r.text and r.json()["account_saved"] is True
    r = await client.delete("/api/parking/account")
    assert r.json() == {"account_saved": False} and secret_store.get_secret("nicepark:default") is None
    assert (await client.put("/api/parking/account", json={"id": "", "pw": ""})).status_code == 422


@needs_node
async def test_api_run_busy_and_view(app, client, monkeypatch):
    monkeypatch.setenv("FAKE_PARKING_DELAY_MS", "300")
    secret_store.set_secret("nicepark:default", json.dumps({"id": "tester", "pw": "x"}))
    eid, _ = await _event(client)
    folder = await _folder(app, client, eid)
    r = await client.put(f"/api/events/{eid}/parking/targets",
                         json={"revision": 0, "targets": [{"id": "", "plate": "12바3456"},
                                                          {"id": "", "plate": "34바0000"}]})
    assert r.status_code == 200
    r = await client.post(f"/api/events/{eid}/parking/runs", json={"discount": "1시간 무료"})
    assert r.status_code == 202
    job = r.json()
    assert job["kind"] == "parking" and job["state"] in ("queued", "running")
    # 다른 행사·세션 만들기는 PC 전역 잠금으로 409
    eid2, _ = await _event(client)
    await client.put(f"/api/events/{eid2}/parking/targets", json={"revision": 0, "targets": [{"plate": "56가1111", "id": ""}]})
    r2 = await client.post(f"/api/events/{eid2}/parking/runs", json={"discount": "1시간 무료"})
    assert r2.status_code == 409 and r2.json()["code"] == "parking_busy"
    assert (await client.post("/api/parking/session")).json()["code"] == "parking_busy"
    assert (await client.delete("/api/parking/session")).status_code == 409
    v = (await client.get(f"/api/events/{eid}/parking")).json()
    assert v["running_job"]["id"] == job["id"]
    await app.state.jobs.drain(timeout=30)
    v = (await client.get(f"/api/events/{eid}/parking")).json()
    assert sorted(v["last_status"].values()) == ["success", "success"] and len(v["registered"]) == 2
    assert v["runs"][-1]["counts"] == {"success": 2}
    # 이미 성공한 차량은 기본 제외 → 할 일 없음
    r = await client.post(f"/api/events/{eid}/parking/runs", json={"discount": "1시간 무료"})
    assert r.status_code == 422
    assert not plock.busy()
    assert folder.is_dir()


@needs_node
async def test_api_session_job_global(app, client):
    secret_store.set_secret("nicepark:default", json.dumps({"id": "tester", "pw": "x"}))
    r = await client.post("/api/parking/session")
    assert r.status_code == 202
    job = r.json()
    assert job["event_id"] == GLOBAL_EVENT_ID and job["kind"] == "parking_session"
    await app.state.jobs.drain(timeout=30)
    r = await client.get(f"/api/jobs/{job['id']}")
    assert r.json()["state"] == "done"
    assert engine.session_path().is_file()
    assert (await client.get(f"/api/events/{GLOBAL_EVENT_ID}/jobs")).json() == []   # 행사 목록에는 없음
    r = await client.delete("/api/parking/session")
    assert r.status_code == 200 and not engine.session_path().exists()


async def test_api_requires_module_flag_and_account(app, client, monkeypatch):
    monkeypatch.setenv(ENV_MODULES, "")
    r = await client.post("/api/parking/session")
    assert r.status_code == 404
    monkeypatch.setenv(ENV_MODULES, "parking")
    if NODE is not None:
        r = await client.post("/api/parking/session")
        assert r.status_code == 422 and "계정" in r.json()["error"]


async def test_api_engine_missing(app, client):
    s = settings_mod.load(app.state.config_dir)
    settings_mod.save(s.model_copy(update={"engines": EngineSettings()}), app.state.config_dir)
    eid, _ = await _event(client)
    r = await client.post(f"/api/events/{eid}/parking/runs", json={"discount": "1시간 무료"})
    assert r.status_code == 422 and r.json()["code"] == "engine"


async def test_api_view_reconciles_journal(app, client):
    eid, _ = await _event(client)
    folder = await _folder(app, client, eid)
    records.write_targets(folder, ParkingTargets(targets=[tg("p_aaaa", "12가3456"), tg("p_bbbb", "34가0000")]))
    j = records.start_journal(folder, "r_crashed01", ["p_aaaa", "p_bbbb"], "1시간 무료", datetime.now(timezone.utc))
    with open(j, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "result", "index": 0, "total": 2, "status": "success", "reason": ""}) + "\n")
    v = (await client.get(f"/api/events/{eid}/parking")).json()
    assert v["last_status"] == {"p_aaaa": "success", "p_bbbb": "check"}
    assert v["runs"][-1]["unfinished"] is True and v["registered"] == ["p_aaaa"]
    assert any(f["kind"] == "현장 확인" for f in v["findings"])


def test_no_engine_code_in_repo():
    """엔진 코드를 저장소에 복사하지 않는다(결정 30) — 래퍼만 있다."""
    pkg = Path(engine.__file__).resolve().parent
    assert sorted(p.name for p in pkg.iterdir() if p.suffix in (".js", ".mjs", ".cjs")) == ["parking-run.mjs"]
    assert "from 'playwright'" not in engine.WRAPPER.read_text(encoding="utf-8")
