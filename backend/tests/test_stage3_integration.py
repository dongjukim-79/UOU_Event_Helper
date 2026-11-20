"""3단계 통합 시험 — main.py 라우터 등록·수명주기 훅·모듈 열림·갈래 사이 공용 함수(docs/stage3-design.md 7-2·7-4).

값은 모두 지어낸 것이다(가상NN, 010-0000-xxxx, example.com, 자리표시 번호판).
"""
from __future__ import annotations

import os
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import privacy
from app import settings as settings_mod
from app.contracts import Attendee, ParkingTargets, RosterFile, Settings
from app.main import HEADER, create_app
from app.modules import registry
from app.privacy import patterns

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
}

# 설계 7-2 표 + 갈래가 더한 경로(구현 차이). 프런트 갈래가 쓰는 최종 목록과 같다.
STAGE3_ROUTES = [
    ("GET", "/api/events/{event_id}/roster"),
    ("PUT", "/api/events/{event_id}/roster"),
    ("POST", "/api/events/{event_id}/roster/imports"),
    ("POST", "/api/events/{event_id}/roster/imports/{import_id}/preview"),
    ("POST", "/api/events/{event_id}/roster/imports/{import_id}/commit"),
    ("DELETE", "/api/events/{event_id}/roster/imports/{import_id}"),
    ("POST", "/api/events/{event_id}/roster/to-scenario"),
    ("POST", "/api/events/{event_id}/roster/checkin"),
    ("GET", "/api/events/{event_id}/print/{module_id}/inputs"),
    ("PUT", "/api/events/{event_id}/print/{module_id}/inputs"),
    ("POST", "/api/events/{event_id}/print/{module_id}"),
    ("GET", "/api/events/{event_id}/print/{module_id}"),
    ("GET", "/api/events/{event_id}/print/{module_id}/files/{name}"),
    ("POST", "/api/events/{event_id}/print/signin_paper/evidence"),
    ("GET", "/api/events/{event_id}/seating"),
    ("PUT", "/api/events/{event_id}/seating"),
    ("POST", "/api/events/{event_id}/seating/template"),
    ("POST", "/api/events/{event_id}/seating/suggest"),
    ("POST", "/api/events/{event_id}/seating/confirm"),
    ("GET", "/api/events/{event_id}/seating/svg"),
    ("GET", "/api/events/{event_id}/seating/findings"),
    ("GET", "/api/parking/check"),
    ("PUT", "/api/parking/account"),
    ("DELETE", "/api/parking/account"),
    ("POST", "/api/parking/session"),
    ("DELETE", "/api/parking/session"),
    ("GET", "/api/events/{event_id}/parking"),
    ("PUT", "/api/events/{event_id}/parking/targets"),
    ("POST", "/api/events/{event_id}/parking/targets/from-roster"),
    ("POST", "/api/events/{event_id}/parking/runs"),
    ("GET", "/api/events/{event_id}/notice"),
    ("POST", "/api/events/{event_id}/notice/recipients"),
    ("POST", "/api/events/{event_id}/notice/export"),
    ("GET", "/api/events/{event_id}/notice/files/{name}"),
    ("GET", "/api/events/{event_id}/privacy"),
    ("GET", "/api/events/{event_id}/privacy/alerts"),
    ("POST", "/api/events/{event_id}/privacy/settled"),
    ("POST", "/api/events/{event_id}/privacy/purge"),
    ("PUT", "/api/events/{event_id}/privacy/retained"),
]


def _app(tmp_path: Path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 12, 12)
    return app, root


@pytest.fixture
def ctx(tmp_path):
    app, root = _app(tmp_path)
    client = TestClient(app, base_url=BASE, headers={HEADER: TOKEN})
    r = client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = root / client.get(f"/api/events/{eid}").json()["folder"]
    return app, client, eid, folder


def _write_roster(folder: Path, people: list[Attendee]) -> None:
    from app.printing import rosterdata
    rosterdata.write_roster(folder, RosterFile(revision=1, attendees=people,
                                               updated_at=datetime(2026, 11, 16, tzinfo=timezone.utc)))


# ---- main.py 등록 -----------------------------------------------------------------------

def test_all_stage3_routes_registered_before_spa(tmp_path):
    app, _ = _app(tmp_path)
    # FastAPI 0.16x는 include_router한 라우터를 묶음(_IncludedRouter) 하나로 둔다 — 안의 경로를 펼친다
    have: dict = {}
    spa_at = None
    for i, r in enumerate(app.router.routes):
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            if getattr(x, "path", None) == "/{path:path}":
                spa_at = i
            if isinstance(x, APIRoute):
                for m in x.methods:
                    have.setdefault((m, x.path), i)
    assert spa_at is not None
    missing = [x for x in STAGE3_ROUTES if x not in have]
    assert not missing, missing
    late = [x for x in STAGE3_ROUTES if have[x] > spa_at]
    assert not late, late


def test_routes_answer_through_create_app_without_manual_mount(ctx, monkeypatch):
    """시험이 라우터를 따로 붙이지 않아도 create_app만으로 3단계 API가 응답한다(SPA 폴백에 먹히지 않음)."""
    _, client, eid, _ = ctx
    monkeypatch.setenv(registry.ENV_MODULES, "roster,nameplate,signin_paper,seating,parking,notice")
    for path in (f"/api/events/{eid}/roster", f"/api/events/{eid}/print/nameplate", f"/api/events/{eid}/seating",
                 f"/api/events/{eid}/parking", f"/api/events/{eid}/notice", f"/api/events/{eid}/privacy",
                 f"/api/events/{eid}/privacy/alerts"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.text)


# ---- 모듈 열림(IMPLEMENTED_STAGE·UOU_EVENT_HELPER_MODULES) ----------------------------------

def test_stage3_closed_by_default(ctx, monkeypatch):
    _, client, eid, _ = ctx
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    assert registry.IMPLEMENTED_STAGE == 1
    for path in (f"/api/events/{eid}/roster", f"/api/events/{eid}/privacy", f"/api/events/{eid}/privacy/alerts",
                 f"/api/events/{eid}/print/nameplate", f"/api/events/{eid}/seating", f"/api/events/{eid}/parking",
                 f"/api/events/{eid}/notice", "/api/parking/check"):
        r = client.get(path)
        assert r.status_code == 404 and r.json()["code"] == "not_found", path
    assert client.put("/api/parking/account", json={"id": "가상", "pw": "가상"}).status_code == 404
    assert client.delete("/api/parking/session").status_code == 404


def test_roster_and_privacy_open_with_any_roster_module(ctx, monkeypatch):
    """명패만 열어도 명단을 채울 수 있어야 한다 — 명단·개인정보 API는 명단을 쓰는 모듈 하나만 열려도 열린다."""
    _, client, eid, _ = ctx
    for mid in registry.ROSTER_MODULES:
        monkeypatch.setenv(registry.ENV_MODULES, mid)
        assert registry.roster_enabled()
        assert client.get(f"/api/events/{eid}/roster").status_code == 200, mid
        assert client.get(f"/api/events/{eid}/privacy").status_code == 200, mid
    # 2단계 모듈만 열면(시나리오는 roster_fields가 있어도) 명단 API는 닫힌 채다
    monkeypatch.setenv(registry.ENV_MODULES, "scenario,plan")
    assert not registry.roster_enabled()
    assert client.get(f"/api/events/{eid}/roster").status_code == 404


def test_registry_ids_match_routers():
    """등록부 모듈 id·화면 종류와 각 갈래 라우터가 쓰는 id가 같다."""
    from app.notice import service as notice_service
    from app.parking import api as parking_api
    from app.printing import store as pst
    want = {"roster": "roster", "nameplate": "print", "signin_paper": "print", "seating": "seating",
            "parking": "parking", "notice": "doc"}
    for mid, screen in want.items():
        m = registry.get(mid)
        assert m is not None and m.stage == 3 and m.screen == screen, mid
    assert registry.get("notice").doc_kind == "message"
    assert notice_service.MODULE == "notice" and parking_api.MODULE_ID == "parking"
    for mid in ("nameplate", "signin_paper", "seating"):
        pst.check_module(mid)          # 인쇄 라우터가 받는 모듈
    with pytest.raises(pst.PrintNotFound):
        pst.check_module("plan")
    # 5단계 모집·전자서명·만족도만 열어도 명단·삭제 화면이 열린다(docs/stage5-design.md 1-3)
    assert set(registry.ROSTER_MODULES) == set(want) | {"recruit_page", "esign", "survey"}


def test_require_enabled(monkeypatch):
    from app.api.deps import ApiError
    monkeypatch.setenv(registry.ENV_MODULES, "")
    with pytest.raises(ApiError) as e:
        registry.require_enabled("nameplate")
    assert e.value.status == 404 and e.value.code == "not_found"
    with pytest.raises(ApiError):
        registry.require_enabled("없는모듈")
    monkeypatch.setenv(registry.ENV_MODULES, "nameplate")
    assert registry.require_enabled("nameplate").id == "nameplate"
    assert registry.require_enabled("@roster").id == "roster"


# ---- 수명주기 훅(2-2·4-4·7-4) ----------------------------------------------------------

def test_lifespan_runs_stage3_hooks(tmp_path, monkeypatch):
    from app.parking import runner
    calls: list[str] = []
    monkeypatch.setattr(runner, "on_startup", lambda cfg: calls.append(f"start:{Path(cfg).name}") or 0)

    async def fake_wait(timeout=40.0):
        calls.append(f"wait:{timeout:g}")
    monkeypatch.setattr(runner, "wait_for_parking", fake_wait)

    # 24시간 지난 명단 원본 사본은 시작 때 지워지고, 새 것은 남는다(conftest가 캐시를 tmp로 돌림)
    staging = Path(os.environ["UOU_EVENT_HELPER_CACHE_DIR"]) / "roster_staging"
    staging.mkdir(parents=True)
    old = staging / "i_0000000000000001.bin"
    new = staging / "i_0000000000000002.bin"
    old.write_bytes(b"x")
    new.write_bytes(b"y")
    past = time.time() - 25 * 3600
    os.utime(old, (past, past))

    app, _ = _app(tmp_path)
    with TestClient(app, base_url=BASE, headers={HEADER: TOKEN}) as c:
        assert c.get("/api/health").status_code in (200, 404)
        assert calls == ["start:config"]
        assert not old.exists() and new.exists()
    assert calls == ["start:config", "wait:40"]


def test_lifespan_reconciles_parking_journal(tmp_path, monkeypatch):
    """앱이 갑자기 끝나 끝 기록이 없는 주차 저널은 다음 시작 때 맞춰진다(진행 중 차량은 '확인 필요')."""
    from app.contracts import ParkingTarget
    from app.parking import records
    app, root = _app(tmp_path)
    folder = root / "2026-12-04_가상"
    folder.mkdir()
    records.write_targets(folder, ParkingTargets(targets=[ParkingTarget(id="p_aaaa", plate="12가3456"),
                                                          ParkingTarget(id="p_bbbb", plate="34가0000")]))
    records.start_journal(folder, "r_crashed01", ["p_aaaa", "p_bbbb"], "1시간 무료", datetime.now(timezone.utc))
    with TestClient(app, base_url=BASE, headers={HEADER: TOKEN}):
        pass
    runs = records.read_runs(folder)
    assert [r.id for r in runs] == ["r_crashed01"]
    assert records.last_status(runs).get("p_aaaa") == "check"


def test_cancel_job_waits_longer_for_parking(ctx, monkeypatch):
    """화면 [중지](DELETE /api/jobs/{id})는 주차 작업이면 40초, 그 밖은 10초 기다린다(7-4)."""
    import asyncio

    from app.jobs.api import manager_for
    app, client, eid, _ = ctx
    m = manager_for(app)
    seen: dict[str, float] = {}
    orig = m.cancel_wait

    async def spy(job_id, timeout=10.0):
        seen[job_id] = timeout
        return await orig(job_id, timeout=0.01)
    monkeypatch.setattr(m, "cancel_wait", spy)

    async def body(ctx):
        await asyncio.sleep(30)

    async def submit():
        a = m.submit(eid, "parking", body, kind="parking", initial_state="running")
        b = m.submit(eid, "nameplate", body, kind="print", initial_state="exporting")
        return a, b
    # 작업은 TestClient의 이벤트 루프에서 돌아야 하므로 요청 처리 중에 낸다
    holder: dict = {}

    @app.get("/api/_test_submit")
    async def _submit():
        a, b = await submit()
        holder["a"], holder["b"] = a.id, b.id
        return {}
    app.router.routes.insert(0, app.router.routes.pop())
    with TestClient(app, base_url=BASE, headers={HEADER: TOKEN}) as c:
        assert c.get("/api/_test_submit").status_code == 200
        assert c.delete(f"/api/jobs/{holder['a']}").status_code == 200
        assert c.delete(f"/api/jobs/{holder['b']}").status_code == 200
    assert seen[holder["a"]] == 40.0 and seen[holder["b"]] == 10.0


# ---- 갈래 사이 공용 함수 ----------------------------------------------------------------

def test_one_roster_reader_for_all_branches(tmp_path):
    """인쇄·안내·주차가 명단(B)의 roster.store 하나로 읽는다: 없으면 빈 명단, 깨지면 같은 예외."""
    from app.notice import recipients
    from app.parking import records
    from app.printing import rosterdata
    from app.roster import store as rs
    folder = tmp_path / "ev"
    folder.mkdir()
    assert rosterdata.load_roster(folder).attendees == [] and recipients.load_roster(folder).revision == 0
    assert records.read_roster(folder) is None
    privacy.roster_path(folder).parent.mkdir(parents=True)
    privacy.roster_path(folder).write_text("{", encoding="utf-8")
    assert rosterdata.RosterReadError is rs.RosterInvalid and recipients.RosterUnreadable is rs.RosterInvalid
    for fn in (rosterdata.load_roster, recipients.load_roster, rs.read):
        with pytest.raises(rs.RosterInvalid) as e:
            fn(folder)
        assert "명단" in str(e.value)
    assert records.read_roster(folder) is None        # 주차 화면은 명단 손상으로 멈추지 않는다


def test_one_salt_for_roster_and_printing(tmp_path):
    from app.printing import rosterdata
    from app.roster import store as rs
    folder = tmp_path / "ev"
    folder.mkdir()
    assert rosterdata.salt(folder, create=False) is None
    s = rosterdata.salt(folder)
    assert len(s) == 32 and rs.read_salt(folder) == s and rs.ensure_salt(folder) == s


def test_plate_format_same_in_roster_and_parking():
    from app.parking import records
    from app.roster import normalize as nz
    for plate, ok in (("12가3456", True), ("1가1111", True), ("123가4567", True), ("12가345", False),
                      ("가3456", False), ("1234가5678", False), ("", False)):
        assert patterns.plate_ok(plate) is ok and nz.plate_ok(plate) is ok and records.plate_ok(plate) is ok, plate


def test_parking_view_counts_consent_unknown(ctx, monkeypatch):
    """주차 화면 '동의 확인 안 됨 n명'(7-3 6번) — 값 없이 수만."""
    _, client, eid, folder = ctx
    monkeypatch.setenv(registry.ENV_MODULES, "parking")
    _write_roster(folder, [
        Attendee(id="a_000000000001", name="가상01", car_plate="12가3456", consent={"주차업체": "동의"}),
        Attendee(id="a_000000000002", name="가상02", car_plate="1가1111"),                     # 모름
        Attendee(id="a_000000000003", name="가상03", car_plate="123가4567", attendance="불참"),  # 불참은 세지 않음
        Attendee(id="a_000000000004", name="가상04", car_plate="34가0000", consent={"주차업체": "미동의"}),
        Attendee(id="a_000000000005", name="가상05"),                                           # 차 없음
    ])
    r = client.get(f"/api/events/{eid}/parking")
    assert r.status_code == 200 and r.json()["consent_unknown"] == 1
    assert "가상02" not in r.text and "1가1111" not in r.text


def test_notice_has_fact_dates():
    from app.checks.module_check import fact_dates
    from app.events.schema import Event
    now = datetime(2026, 11, 16, tzinfo=timezone.utc)
    ev = Event.model_validate({**EVENT, "id": "ev_00000001", "schema_version": 2, "created_at": now, "updated_at": now})
    assert "notice" in registry.FACT_DATES
    assert date(2026, 12, 4) in fact_dates("notice", ev, {})


def test_privacy_alerts_route(ctx, monkeypatch):
    _, client, eid, folder = ctx
    monkeypatch.setenv(registry.ENV_MODULES, "roster")
    _write_roster(folder, [Attendee(id="a_000000000001", name="가상01", phone="010-0000-0001",
                                    car_plate="12가3456")])
    r = client.get(f"/api/events/{eid}/privacy/alerts")   # 오늘 2026-12-12 > 행사 종료 + 5일(12-09)
    assert r.status_code == 200
    alerts = r.json()
    assert any("차량번호·연락처 파기 기한" in a for a in alerts)
    assert "가상01" not in r.text and "010-0000-0001" not in r.text
