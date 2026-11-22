"""7단계 통합 시험(docs/stage7-design.md 1-2·6-2·6-3·7장·결정 42).

- main.py가 7단계 라우터를 SPA 폴백보다 앞에 등록했는지(6-2 표의 경로가 '없는 API'로 떨어지지 않음)
- scope="app" 모듈(feature_request·feature_inbox)은 IMPLEMENTED_STAGE와 따로 열리고, report·retro는 플래그로만 열림
- 일정 화면이 회고 하위 상태·완료 후보와 '결과보고가 회고 정리보다 앞' 안내를 단다(7장)
- 개인정보 화면의 '회고 붙여 넣은 의견'(private/retro) 줄과 전체 삭제(6-3·3-2-9)
- 완료 조건 6: 전체 삭제 뒤 결과보고·회고의 출석 수와 만족도 메타 해시가 그대로
- 요청함 최종 상태(결정 42 — 채택·보류 포함)와 단계 공개 표의 '열린 버그'(채택·보류는 아직 열림)

값은 모두 지어낸 것이다(가상NN, 052-000-0000, example.com).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import contracts as c
from app import settings as settings_mod
from app.attendee import survey
from app.contracts import Attendee, CheckinRequest, RetroItem, RetroSave, RosterFile, Settings
from app.events.schema import Audience, EventInput, Venue
from app.events.store import EventStore
from app.main import HEADER, create_app
from app.modules import registry
from app.privacy import purge as pg
from app.privacy import service as privacy_service
from app.roster import counts
from app.roster import store as roster_store
from app.roster.api import apply_checkin

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 5, 10, 0, tzinfo=KST)
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
SPA_MISS = "없는 API입니다"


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
    """실제 키체인에 시험 값을 남기지 않는다."""
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(prev)


def make_input(**kw) -> EventInput:
    base = dict(title="가상 연구성과 공유회", kind="공유회", purpose="성과 공유",
                starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST),
                venue=Venue(name="가상관 101호", kind="강의실"), audience=Audience(capacity=60))
    base.update(kw)
    return EventInput(**base)


@pytest.fixture
def cfg(tmp_path):
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def root(tmp_path):
    d = tmp_path / "events"
    d.mkdir()
    return d


def make_client(cfg: Path, root: Path, *, today: date = date(2026, 12, 7)) -> TestClient:
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: today
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


def _event(client: TestClient) -> str:
    r = client.post("/api/events", json={"title": "가상 연구성과 공유회", "kind": "공유회", "purpose": "성과 공유",
                                         "starts_at": "2026-12-04T14:00:00+09:00",
                                         "ends_at": "2026-12-04T17:00:00+09:00",
                                         "venue": {"name": "가상관 101호", "kind": "강의실"},
                                         "modules": ["schedule", "retro", "report"]})
    assert r.status_code in (200, 201), r.text
    return r.json()["event"]["id"]


# =============================================================================
# 라우터 등록(6-2 표) — SPA 폴백보다 앞
# =============================================================================

E = "e_none0000"
FR = "A" * 22
ROUTES_6_2 = [
    ("GET", f"/api/events/{E}/report/facts"),
    ("POST", f"/api/events/{E}/report/retro-finalize"),
    ("GET", f"/api/events/{E}/report/photos"),
    ("POST", f"/api/events/{E}/report/photos"),
    ("POST", f"/api/events/{E}/report/photos/from-receipts"),
    ("GET", f"/api/events/{E}/report/photos/ph_abcdefgh"),
    ("DELETE", f"/api/events/{E}/report/photos/ph_abcdefgh"),
    ("POST", f"/api/events/{E}/report/finalize"),
    ("GET", f"/api/events/{E}/report/snapshot"),
    ("GET", f"/api/events/{E}/report/snapshot.csv"),
    ("GET", f"/api/events/{E}/retro"),
    ("PUT", f"/api/events/{E}/retro"),
    ("PUT", f"/api/events/{E}/retro/pasted"),
    ("POST", f"/api/events/{E}/retro/suggest"),
    ("GET", f"/api/events/{E}/retro/suggest/j_x"),
    ("POST", f"/api/events/{E}/retro/finalize"),
    ("GET", f"/api/events/{E}/retro/previous"),
    ("GET", f"/api/events/{E}/retro/export"),
    ("POST", "/api/retro-library/import"),
    ("GET", f"/api/events/{E}/retro/carry"),
    ("PUT", f"/api/events/{E}/retro/carry"),
    ("POST", f"/api/events/{E}/retro/carry/n1/task"),
    ("GET", f"/api/events/{E}/retro/offset-suggestions"),
    ("GET", "/api/requests"),
    ("POST", "/api/requests/check"),
    ("POST", "/api/requests"),
    ("POST", "/api/requests/export-file"),
    ("PUT", "/api/requests/connection"),
    ("GET", "/api/requests/admin/check"),
    ("GET", "/api/requests/admin/script"),
    ("POST", "/api/requests/admin/key"),
    ("POST", "/api/requests/admin/key/import"),
    ("PUT", "/api/requests/admin/settings"),
    ("GET", "/api/requests/admin/colleagues"),
    ("POST", "/api/requests/admin/colleagues"),
    ("DELETE", "/api/requests/admin/colleagues/c01"),
    ("POST", "/api/requests/admin/pull"),
    ("POST", "/api/requests/admin/import-file"),
    ("POST", "/api/requests/admin/analyze"),
    ("GET", "/api/requests/admin/report"),
    ("PATCH", f"/api/requests/admin/items/{FR}"),
    ("POST", "/api/requests/admin/push-status"),
    ("PATCH", "/api/requests/admin/groups/g1"),
    ("GET", f"/api/requests/admin/items/{FR}/issue-draft"),
    ("GET", "/api/requests/admin/groups/g1/issue-draft"),
    ("POST", "/api/requests/admin/issue-draft/d1/check"),
    ("POST", "/api/requests/admin/issue-draft/d1/save-files"),
    ("GET", "/api/requests/admin/box-export"),
    ("POST", "/api/requests/admin/box-import"),
    # 기존 글 문서 기계 경로(결과보고)
    ("POST", f"/api/events/{E}/docs/report/generate"),
    ("POST", f"/api/events/{E}/docs/report/refill"),
    ("POST", f"/api/events/{E}/docs/report/export"),
]


@pytest.mark.parametrize("method,path", ROUTES_6_2, ids=[f"{m} {p}" for m, p in ROUTES_6_2])
def test_stage7_routes_registered_before_spa(cfg, root, monkeypatch, method, path):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "report,retro")
    client = make_client(cfg, root)
    r = client.request(method, path, json={} if method in ("POST", "PUT", "PATCH") else None)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    assert body.get("error") != SPA_MISS, (method, path)
    assert r.status_code != 405, (method, path)


def test_scope_app_modules_open_without_flag_and_event_modules_closed(cfg, root, monkeypatch):
    """IMPLEMENTED_STAGE=2(2단계 공개): 요청 탭·요청함은 열려 있고(질문 6-1 (a)), 결과보고·회고는 닫혀 있다."""
    monkeypatch.delenv("UOU_EVENT_HELPER_MODULES", raising=False)
    assert registry.IMPLEMENTED_STAGE == 2
    client = make_client(cfg, root)
    eid = _event(client)
    assert client.get("/api/requests").status_code == 200
    chk = client.get("/api/requests/admin/check")
    assert chk.status_code == 200 and chk.json()["key_saved"] is False
    assert client.post("/api/requests/admin/pull").json()["code"] == "inbox_key"         # S15: 열쇠 없으면 409
    for path in (f"/api/events/{eid}/retro", f"/api/events/{eid}/report/facts"):
        r = client.get(path)
        assert r.status_code == 404 and r.json()["error"] != SPA_MISS
    mods = {m["id"]: m for m in client.get("/api/modules").json()}
    assert mods["feature_request"]["scope"] == mods["feature_inbox"]["scope"] == "app"
    assert mods["report"]["scope"] == mods["retro"]["scope"] == "event"


def test_stage7_router_modules_match_registry():
    """각 라우터가 거르는 모듈 id가 등록부에 있고 stage 7이다."""
    from app.feedback import admin_api, api as fr_api
    from app.report import api as report_api
    from app.retro import MODULE as RETRO
    for mid in (fr_api.MODULE, admin_api.MODULE, report_api.MODULE, RETRO):
        m = registry.get(mid)
        assert m.stage == 7
    assert registry.get("feature_inbox").uses_llm   # 학내/학외 제한 없음(D3)
    assert registry.get("retro").screen == "retro" and registry.get("report").doc_kind == "report"
    keys = {t.key for m in registry.all_modules() for t in m.schedule}
    assert {"retro", "retro_finalize", "result_report", "result_report_submit"} <= keys


# =============================================================================
# 일정 화면 연결(7장)
# =============================================================================

def _tasks(r) -> dict[str, dict]:
    assert r.status_code == 200, r.text
    return {t["key"]: t for t in r.json()["tasks"]}


def test_schedule_shows_retro_progress_and_report_order_hint(cfg, root, monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "retro,report")
    client = make_client(cfg, root)
    eid = _event(client)
    t = _tasks(client.get(f"/api/events/{eid}/schedule"))
    assert t["retro"]["progress"] is None and t["result_report"]["progress"] is None
    body = RetroSave(base_revision=0, items=[RetroItem(id="g1", section="good", text="접수 대기 없음")])
    r = client.put(f"/api/events/{eid}/retro", json=body.model_dump(mode="json"))
    assert r.status_code == 200, r.text
    t = _tasks(client.get(f"/api/events/{eid}/schedule"))
    assert t["retro"]["progress"] == "항목 1개" and t["retro"]["done_hint"] is True
    # 결과보고를 회고 정리보다 앞으로 옮기면 안내(상태는 그대로)
    rf_due = t["retro_finalize"]["due"]
    early = (date.fromisoformat(rf_due) - timedelta(days=2)).isoformat()
    t = _tasks(client.patch(f"/api/events/{eid}/schedule/result_report", json={"manual_date": early}))
    t = _tasks(client.get(f"/api/events/{eid}/schedule"))
    assert "회고를 함께 확정" in (t["result_report"]["progress"] or "") and t["result_report"]["status"] == "예정"
    # 회고 정리를 끝내면 안내는 사라진다
    client.patch(f"/api/events/{eid}/schedule/retro_finalize", json={"status": "완료"})
    t = _tasks(client.get(f"/api/events/{eid}/schedule"))
    assert t["result_report"]["progress"] is None


def test_schedule_without_retro_module_has_no_retro_annotations(cfg, root, monkeypatch):
    monkeypatch.delenv("UOU_EVENT_HELPER_MODULES", raising=False)
    client = make_client(cfg, root)
    eid = _event(client)
    r = client.get(f"/api/events/{eid}/schedule")
    t = _tasks(r)
    # 공개 전 모듈의 업무는 골라 두었어도 일정표에서 숨긴다(제목만 hidden으로 알림)
    assert "retro" not in t and "result_report" not in t
    assert {"retro", "result_report"} <= {h["key"] for h in r.json()["hidden"]}


# =============================================================================
# 개인정보: 회고 붙여 넣은 의견 줄(6-3)과 완료 조건 6
# =============================================================================

def _people() -> list[Attendee]:
    return [Attendee(id=f"a_00000000000{i}", name=f"가상0{i}", category="참석자", attendance="참석")
            for i in range(1, 6)]


@pytest.fixture
def ev(tmp_path):
    store = EventStore(tmp_path / "행사")
    event, name = store.create(make_input())
    return store, event, store.root / name


def test_retro_pasted_is_own_privacy_row_and_in_full_purge(ev):
    from app.retro import store as rstore
    store, event, folder = ev
    rstore.save_pasted(event, folder, ["의자가 부족했다는 의견"], [])
    items = {i.scope: i for i in pg.items(folder)}
    assert items[pg.SCOPE_RETRO].files == 1 and pg.SCOPE_OTHER not in items
    assert pg.SCOPE_RETRO in pg.ALL_SCOPES and pg.LABELS[pg.SCOPE_RETRO]
    out = privacy_service.run_purge(event, folder, [pg.SCOPE_RETRO], pg.CONFIRM_PHRASE, store=store, now=NOW)
    assert out.scopes == [pg.SCOPE_RETRO] and not rstore.pasted_path(folder).exists()


def test_completion_6_counts_and_meta_hashes_survive_full_purge(ev, monkeypatch):
    """전체 삭제 뒤에도 결과보고 사실·회고 출석 카드·만족도/회고 메타 해시가 그대로다(1-2 완료 조건 6, 2-3)."""
    from app import artifacts_meta
    from app.report import facts as rf
    from app.retro import facts as rfx
    from app.retro import store as rstore
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "report,retro")
    store, event, folder = ev
    r = roster_store.write(event.id, folder, RosterFile(attendees=_people()), base_revision=0)
    req = CheckinRequest(base_revision=r.revision,
                         checked_in={a.id: (i < 4) for i, a in enumerate(r.attendees)})
    roster_store.update(event.id, folder, r.revision, lambda cur, salt: apply_checkin(cur, req))
    s = survey.compute_summary(c.SurveyInputs(), [], now=NOW, attendees=4).model_copy(update={"responses": 3})
    survey.write_summary(folder, s)
    rstore.save(event, folder, RetroSave(base_revision=0, items=[RetroItem(id="n1", section="next",
                                                                           text="접수대를 두 곳으로")]), [], now=NOW)
    rstore.finalize(event, folder, [], now=NOW, facts=[])

    def snap():
        f = rf.build_facts(event, folder, c.ReportInputs())
        return (f.attendance.checked_in, f.attendance.applied, artifacts_meta.summary_sha(folder, "survey"),
                artifacts_meta.summary_sha(folder, "retro"), rfx.attendance_lines(folder)[0].text,
                survey.current_summary(folder).response_rate)

    before = snap()
    assert before[0] == 4 and before[2] and before[3]
    privacy_service.run_purge(event, folder, list(pg.ALL_SCOPES), pg.CONFIRM_PHRASE, store=store, now=NOW)
    assert not (folder / "private" / "roster").exists() and counts.read(folder).checked_in == 4
    assert snap() == before


# =============================================================================
# 요청함 최종 상태(결정 42)
# =============================================================================

def test_final_statuses_follow_decision_42():
    assert c.FR_FINAL_STATUSES == {"채택", "보류", "범위 밖", "답변", "중복", "반영됨"}
    assert c.FR_CLOSED_STATUSES == {"범위 밖", "답변", "중복", "반영됨"}
    assert c.FR_CLOSED_STATUSES < c.FR_FINAL_STATUSES


def _rec(n: int, **kw) -> c.FRInboxRecord:
    base = dict(fr_id=f"{n:022d}", seq=n, at=NOW + timedelta(minutes=n), label="c01", source="webapp",
                kind_user="bug", module_hint="retro", text="가상 요청 글입니다.", reply_pushed=True)
    base.update(kw)
    return c.FRInboxRecord(**base)


def test_adopted_raw_text_expires_after_one_year_but_stays_open_bug(tmp_path):
    from app.feedback import inbox as ib
    from app.feedback import report as frr
    store = ib.InboxStore(tmp_path)
    adopted = ib.set_status(_rec(1), "채택", None, NOW - timedelta(days=366))
    assert adopted.final_at == NOW - timedelta(days=366)              # 채택도 최종(보관 기한 시작)
    held = ib.set_status(_rec(2), "보류", None, NOW)
    done = ib.set_status(_rec(3), "반영됨", None, NOW)
    store.write_records([adopted, held, done])
    recs = {r.fr_id: r for r in store.records(now=NOW)}
    assert recs[adopted.fr_id].text == "" and recs[held.fr_id].text        # 1년 지난 채택 원문은 비움
    view = frr.build(store, ai_available=False, module_stage={"retro": 7})
    # 단계 공개 표: 채택·보류 버그는 아직 열린 일, 반영됨은 닫힘
    assert [(s.stage, s.open_bugs) for s in view.stages] == [(7, 2)]
