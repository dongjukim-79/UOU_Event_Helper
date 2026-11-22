"""1단계 사용자 관점 검토(2차) 반영 시험 — 일정표 모듈 거르기, 만들기 전에 지난 업무, 한꺼번에 처리, 행사 지우기·되돌리기."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_mod
from app.contracts import ScheduleFile, Settings, TaskState
from app.events.schema import Event
from app.events.store import TRASH_DIR
from app.main import HEADER, create_app
from app.modules import registry
from app.schedule.holidays import holidays
from app.schedule.planner import plan

KST = timezone(timedelta(hours=9))
H = holidays()
TOKEN = "t" * 32
BASE = "http://127.0.0.1:8812"


def ev(modules: list[str], created: date = date(2026, 1, 5), start: date = date(2026, 12, 4)) -> Event:
    now = datetime(created.year, created.month, created.day, 9, tzinfo=KST)
    return Event(id="e_ux2", title="가상 행사", kind="공유회", modules=modules,
                 starts_at=datetime(start.year, start.month, start.day, 14, tzinfo=KST),
                 created_at=now, updated_at=now)


def keys(view) -> set[str]:
    return {t.key for t in view.tasks}


@pytest.fixture(autouse=True)
def _closed(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    registry.set_preview_modules(())
    yield
    registry.set_preview_modules(())


# ---- 일정표: 이 행사에서 고른 열린 모듈만 ----------------------------------------------------

def test_schedule_only_has_selected_open_modules():
    v = plan(ev(["schedule"]), ScheduleFile(), date(2026, 11, 2), H, for_event_screen=True)
    k = keys(v)
    # 어느 행사에나 있는 사람 업무
    assert {"basic_info", "internal_approval", "rehearsal"} <= k
    # 고르지 않은 2단계 문서 업무, 공개 전 모듈 업무·그 모듈에만 이어진 사람 업무는 숨김
    for hidden in ("plan_draft", "venue_request", "coop_letter", "scenario", "promo", "parking", "recruit_open",
                   "event_page_setup", "receipts_collect", "retro", "notice_send", "banner_install",
                   "privacy_contact_purge", "privacy_purge", "result_report_submit", "webapp_purge_check"):
        assert hidden not in k, hidden
    assert {"plan_draft", "promo", "privacy_purge"} <= {h.key for h in v.hidden}
    # 기본값(문서 사실 대조·회고)은 예전처럼 전부
    assert "promo" in keys(plan(ev(["schedule"]), ScheduleFile(), date(2026, 11, 2), H))


def test_selected_public_doc_modules_show():
    v = plan(ev(["schedule", "plan", "venue"]), ScheduleFile(), date(2026, 11, 2), H, for_event_screen=True)
    assert {"plan_draft", "venue_request", "venue_deadline"} <= keys(v)
    assert "coop_letter" not in keys(v)


def test_unreleased_module_selected_stays_hidden_until_preview():
    e = ev(["schedule", "notice", "roster"])
    assert "notice" not in keys(plan(e, ScheduleFile(), date(2026, 11, 2), H, for_event_screen=True))
    registry.set_preview_modules(["notice", "roster"])
    k = keys(plan(e, ScheduleFile(), date(2026, 11, 2), H, for_event_screen=True))
    assert {"notice", "notice_send", "notice_dayof", "recruit_close", "privacy_contact_purge", "privacy_purge"} <= k
    # 미리 써 보기로 열었어도 이 행사에서 고르지 않은 모듈의 사람 업무는 숨김
    k2 = keys(plan(ev(["schedule"]), ScheduleFile(), date(2026, 11, 2), H, for_event_screen=True))
    assert "notice_send" not in k2


def test_hidden_task_state_kept_and_touched_task_shows():
    # 고르지 않은 공개 모듈이라도 이미 손댄 업무(메모·상태)는 보인다. 저장된 상태는 그대로 읽힌다
    sf = ScheduleFile(tasks={"coop_letter": TaskState(memo="담당자 확인"), "scenario": TaskState(status="완료")})
    t = {p.key: p for p in plan(ev(["schedule"]), sf, date(2026, 11, 2), H, for_event_screen=True).tasks}
    assert t["coop_letter"].memo == "담당자 확인" and t["scenario"].status == "완료"
    # 공개 전 모듈은 손댔어도 숨긴다(상태는 schedule.json에 남는다)
    sf2 = ScheduleFile(tasks={"promo": TaskState(memo="시안 둘")})
    v = plan(ev(["schedule"]), sf2, date(2026, 11, 2), H, for_event_screen=True)
    assert "promo" not in keys(v) and "promo" in {h.key for h in v.hidden}


# ---- 만들기 전에 지난 업무 -------------------------------------------------------------------

def test_tasks_due_before_creation_are_not_overdue():
    # D-19에 만든 행사: D-45 기본정보 확정·D-40 계획(안)·D-35 내부결재는 '만들기 전에 지난 업무'
    e = ev(["schedule", "plan"], created=date(2026, 11, 15))
    v = plan(e, ScheduleFile(), date(2026, 11, 16), H, for_event_screen=True)
    t = {p.key: p for p in v.tasks}
    for k in ("basic_info", "plan_draft", "internal_approval"):
        assert t[k].before_created and not t[k].overdue, k
        assert k not in v.focus
    # 만든 뒤에 기한이 지나면 예전처럼 '기한 지남'
    e2 = ev(["schedule", "venue"], created=date(2026, 11, 15))
    t3 = {p.key: p for p in plan(e2, ScheduleFile(), date(2026, 12, 1), H, for_event_screen=True).tasks}
    assert t3["venue_deadline"].overdue and not t3["venue_deadline"].before_created
    # 끝낸 업무·직접 날짜를 정한 업무는 before_created가 아니다
    sf = ScheduleFile(tasks={"basic_info": TaskState(status="완료"),
                             "plan_draft": TaskState(manual_date=date(2026, 11, 10))})
    t4 = {p.key: p for p in plan(e, sf, date(2026, 11, 16), H, for_event_screen=True).tasks}
    assert not t4["basic_info"].before_created
    assert not t4["plan_draft"].before_created and t4["plan_draft"].overdue


# ---- API: 한꺼번에 처리·지우기·되돌리기 ------------------------------------------------------

EVENT = {"title": "가상 공유회", "kind": "공유회", "starts_at": "2026-12-04T14:00:00+09:00",
         "venue": {"name": "가상관 101호"}, "modules": ["schedule", "plan"]}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    cfg, root = tmp_path / "cfg", tmp_path / "events"
    cfg.mkdir()
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8812, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 12, 1)
    c = TestClient(app, base_url=BASE, headers={HEADER: TOKEN})
    c.root = root   # type: ignore[attr-defined]
    return c


def test_bulk_patch_marks_many_tasks(client):
    eid = client.post("/api/events", json=EVENT).json()["event"]["id"]
    r = client.post(f"/api/events/{eid}/schedule/bulk", json={"keys": ["basic_info", "plan_draft"], "status": "완료"})
    assert r.status_code == 200, r.text
    t = {x["key"]: x for x in r.json()["tasks"]}
    assert t["basic_info"]["status"] == "완료" and t["plan_draft"]["status"] == "완료"
    assert t["basic_info"]["done_on"] == "2026-12-01"
    r = client.post(f"/api/events/{eid}/schedule/bulk", json={"keys": ["rehearsal", "없는업무"], "status": "건너뜀"})
    assert r.status_code == 404
    t = {x["key"]: x for x in client.get(f"/api/events/{eid}/schedule").json()["tasks"]}
    assert t["rehearsal"]["status"] == "예정"     # 하나라도 없으면 아무것도 바꾸지 않는다
    assert client.post(f"/api/events/{eid}/schedule/bulk", json={"keys": [], "status": "완료"}).status_code == 422


def test_schedule_view_lists_hidden(client):
    eid = client.post("/api/events", json=EVENT).json()["event"]["id"]
    v = client.get(f"/api/events/{eid}/schedule").json()
    assert "plan_draft" in {t["key"] for t in v["tasks"]}
    assert "promo" in {h["key"] for h in v["hidden"]} and "promo" not in {t["key"] for t in v["tasks"]}


def test_trash_and_restore(client):
    r = client.post("/api/events", json=EVENT).json()
    eid, folder = r["event"]["id"], r["folder"]
    root: Path = client.root   # type: ignore[attr-defined]
    r = client.delete(f"/api/events/{eid}")
    assert r.status_code == 200, r.text
    moved = r.json()["folder"]
    assert not (root / folder).exists() and (root / TRASH_DIR / moved / "event.json").is_file()
    assert client.get("/api/events").json()["events"] == []
    assert client.get(f"/api/events/{eid}").status_code == 404
    trash = client.get("/api/events/trash").json()
    assert trash == [{"folder": moved, "title": "가상 공유회", "starts_at": "2026-12-04T14:00:00+09:00"}]
    r = client.post(f"/api/events/trash/{moved}/restore")
    assert r.status_code == 200 and r.json()["event_id"] == eid
    assert [e["id"] for e in client.get("/api/events").json()["events"]] == [eid]
    assert client.get("/api/events/trash").json() == []
    assert client.post("/api/events/trash/없는폴더/restore").status_code == 404
    assert client.post("/api/events/trash/../restore").status_code in (404, 405)


def test_trash_blocked_while_job_runs(client):
    eid = client.post("/api/events", json=EVENT).json()["event"]["id"]
    from app.jobs.api import manager_for
    m = manager_for(client.app)
    m.list_event = lambda event_id, **kw: [object()]   # type: ignore[method-assign]
    r = client.delete(f"/api/events/{eid}")
    assert r.status_code == 409 and r.json()["code"] == "busy"


def test_list_next_task_skips_before_created(client):
    # 오늘 만든 행사(앱 시계): 만들기 전에 지난 업무는 다음 할 일로 내세우지 않는다
    eid = client.post("/api/events", json={**EVENT, "starts_at": "2026-12-04T14:00:00+09:00"}).json()["event"]["id"]
    rows = client.get("/api/events").json()["events"]
    sched = client.get(f"/api/events/{eid}/schedule").json()
    first_open = next(t for t in sched["tasks"] if t["status"] not in ("완료", "건너뜀") and not t["before_created"])
    assert rows[0]["next_task"] == first_open["title"]
