"""7단계 선행 계약 + 계약 모델 시험(docs/stage7-design.md 1-3·6장·7장·9-2·9-4·11-4 P-3·P-8·P-9).

- P-3: 일정 TaskState.done_on·offset_override, apply_patch(…, *, today) — 호출처(일정 PATCH API·개인정보 삭제는
  오늘을 넘기고, '진행 중'만 올리는 docs/store·parking은 건드리지 않음)와 1단계 일정 회귀
- P-8: 비개인 출석 집계 outputs/attendance_counts.json과 만족도 응답률의 대체 분모(개인정보 삭제 뒤)
- P-9: 계획서 meta plan_facts(옛 meta는 None)
- 6장 계약 모델·등록부·비밀값 접두·작업 종류·보류 목록·'미리 써 보기 모듈'·사진(작성 사본) 삭제 범위

값은 모두 지어낸 것이다(가상NN, 052-000-0000, example.com).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend
from pydantic import ValidationError

from app import contracts as c
from app import secrets as secret_store
from app import settings as settings_mod
from app.attendee import survey
from app.contracts import (
    Attendee, CheckinRequest, RosterFile, RosterSource, ScheduleFile, SchedulePatch, Settings, TaskState,
)
from app.docs import store as ds
from app.events.schema import Audience, EventInput, Venue
from app.events.store import EventStore
from app.jobs.manager import view_kind
from app.main import HEADER, create_app
from app.modules import registry
from app.modules.manifest import ModuleManifest, ModuleScreen
from app.privacy import photos_dir
from app.privacy import purge as pg
from app.privacy import service as privacy_service
from app.roster import counts
from app.roster import store as rs
from app.roster.api import apply_checkin
from app.schedule.holidays import holidays
from app.schedule.planner import apply_patch, plan

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 5, 10, 0, tzinfo=KST)
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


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
def store(tmp_path):
    return EventStore(tmp_path / "행사")


@pytest.fixture
def ev(store):
    event, name = store.create(make_input())
    return event, store.root / name


def make_client(cfg: Path, root: Path, *, today: date = date(2026, 12, 7), **settings) -> TestClient:
    settings_mod.save(Settings(events_root=str(root), **settings), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: today
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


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


H = holidays()


# =============================================================================
# P-3: 일정 done_on·offset_override (1단계 계약의 작은 변경)
# =============================================================================

def test_task_state_defaults_and_old_schedule_json_reads():
    old = ScheduleFile.model_validate_json('{"tasks": {"basic_info": {"status": "완료", "memo": "확정"}}, "custom": []}')
    st = old.tasks["basic_info"]
    assert st.status == "완료" and st.done_on is None and st.offset_override is None
    assert TaskState().done_on is None
    with pytest.raises(ValidationError):
        TaskState(offset_override=400)
    with pytest.raises(ValidationError):
        SchedulePatch(offset_override=-366)


def test_apply_patch_done_on_with_today():
    d1, d2 = date(2026, 12, 7), date(2026, 12, 9)
    sf = apply_patch(ScheduleFile(), "basic_info", SchedulePatch(status="완료"), today=d1)
    assert sf.tasks["basic_info"].done_on == d1
    # 끝난 상태끼리(완료 → 건너뜀) 바꾸면 처음 끝낸 날을 지킨다
    sf = apply_patch(sf, "basic_info", SchedulePatch(status="건너뜀"), today=d2)
    assert sf.tasks["basic_info"].done_on == d1 and sf.tasks["basic_info"].status == "건너뜀"
    # 예정·진행 중으로 되돌리면 지운다
    sf = apply_patch(sf, "basic_info", SchedulePatch(status="진행 중"), today=d2)
    assert sf.tasks["basic_info"].done_on is None
    sf = apply_patch(sf, "basic_info", SchedulePatch(status="건너뜀"), today=d2)
    assert sf.tasks["basic_info"].done_on == d2


def test_apply_patch_without_today_keeps_done_on():
    """'진행 중'만 올리는 호출(docs/store·parking)은 today를 넘기지 않는다 — done_on을 건드리지 않는다."""
    d1 = date(2026, 12, 7)
    sf = apply_patch(ScheduleFile(), "basic_info", SchedulePatch(status="완료"), today=d1)
    kept = apply_patch(sf, "basic_info", SchedulePatch(memo="메모"))
    assert kept.tasks["basic_info"].done_on == d1
    none = apply_patch(ScheduleFile(), "basic_info", SchedulePatch(status="완료"))
    assert none.tasks["basic_info"].done_on is None      # 옛 호출 그대로 — 값 없음


def test_apply_patch_human_done_on_correction():
    d1, fix = date(2026, 12, 7), date(2026, 12, 3)
    sf = apply_patch(ScheduleFile(), "basic_info", SchedulePatch(status="완료"), today=d1)
    sf = apply_patch(sf, "basic_info", SchedulePatch(done_on=fix))
    assert sf.tasks["basic_info"].done_on == fix
    with pytest.raises(ValueError):
        apply_patch(ScheduleFile(), "basic_info", SchedulePatch(done_on=fix))   # 끝내지 않은 업무
    # 상태와 함께 주면 상태가 먼저 바뀐 뒤 사람 값이 이긴다
    both = apply_patch(ScheduleFile(), "basic_info", SchedulePatch(status="완료", done_on=fix), today=d1)
    assert both.tasks["basic_info"].done_on == fix


def test_apply_patch_rejects_future_done_on():
    """7단계 E2E에서 찾음: 오늘보다 뒤 날짜를 끝낸 날로 받지 않는다(today를 아는 호출 — 일정 PATCH API)."""
    d1 = date(2026, 12, 7)
    sf = apply_patch(ScheduleFile(), "basic_info", SchedulePatch(status="완료"), today=d1)
    with pytest.raises(ValueError, match="오늘보다 뒤"):
        apply_patch(sf, "basic_info", SchedulePatch(done_on=date(2026, 12, 8)), today=d1)
    assert apply_patch(sf, "basic_info", SchedulePatch(done_on=d1), today=d1).tasks["basic_info"].done_on == d1


def test_offset_override_moves_due_and_follows_event_date(store, ev):
    event, _ = ev
    base = {t.key: t for t in plan(event, ScheduleFile(), date(2026, 11, 1), H).tasks}
    assert base["plan_draft"].offset_days == -40 and base["plan_draft"].offset_override is None
    assert base["plan_draft"].default_offset_days == -40
    sf = apply_patch(ScheduleFile(), "plan_draft", SchedulePatch(offset_override=-44))
    t = {p.key: p for p in plan(event, sf, date(2026, 11, 1), H).tasks}["plan_draft"]
    assert t.offset_days == -44 and t.offset_override == -44 and t.default_offset_days == -40
    assert t.nominal == event.start_date - timedelta(days=44)
    # 행사일이 바뀌면 따라간다(manual_date와 다름)
    moved = event.model_copy(update={"starts_at": event.starts_at + timedelta(days=7),
                                     "ends_at": event.ends_at + timedelta(days=7)})
    t2 = {p.key: p for p in plan(moved, sf, date(2026, 11, 1), H).tasks}["plan_draft"]
    assert t2.nominal == moved.start_date - timedelta(days=44)
    # 직접 정한 날짜(manual_date)가 있으면 그것이 이긴다
    sf_m = apply_patch(sf, "plan_draft", SchedulePatch(manual_date=date(2026, 10, 30)))
    t3 = {p.key: p for p in plan(event, sf_m, date(2026, 11, 1), H).tasks}["plan_draft"]
    assert t3.due == date(2026, 10, 30) and t3.manual
    cleared = apply_patch(sf, "plan_draft", SchedulePatch(clear_offset_override=True))
    assert cleared.tasks["plan_draft"].offset_override is None


def test_schedule_patch_api_sets_done_on_from_app_today(cfg, root):
    c_ = make_client(cfg, root, today=date(2026, 12, 7))
    eid = c_.post("/api/events", json={"title": "가상 공유회", "kind": "공유회",
                                       "starts_at": "2026-12-04T14:00:00+09:00",
                                       "venue": {"name": "가상관 101호", "kind": "강의실"}}).json()["event"]["id"]
    r = c_.patch(f"/api/events/{eid}/schedule/basic_info", json={"status": "완료"})
    assert r.status_code == 200
    t = {x["key"]: x for x in r.json()["tasks"]}["basic_info"]
    assert t["done_on"] == "2026-12-07" and t["status"] == "완료"
    r = c_.patch(f"/api/events/{eid}/schedule/rehearsal", json={"done_on": "2026-12-01"})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    r = c_.patch(f"/api/events/{eid}/schedule/basic_info", json={"done_on": "2026-12-03"})
    assert {x["key"]: x for x in r.json()["tasks"]}["basic_info"]["done_on"] == "2026-12-03"
    r = c_.patch(f"/api/events/{eid}/schedule/basic_info", json={"done_on": "2026-12-08"})   # 앱의 오늘 뒤
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    r = c_.patch(f"/api/events/{eid}/schedule/basic_info", json={"status": "예정"})
    assert {x["key"]: x for x in r.json()["tasks"]}["basic_info"]["done_on"] is None
    r = c_.patch(f"/api/events/{eid}/schedule/plan_draft", json={"offset_override": -44})
    p = {x["key"]: x for x in r.json()["tasks"]}["plan_draft"]
    assert p["offset_days"] == -44 and p["offset_override"] == -44 and p["default_offset_days"] == -40


def test_mark_in_progress_does_not_touch_done_on(store, ev):
    """docs/store.mark_tasks_in_progress('진행 중'만)는 today를 넘기지 않는다 — 1단계 회귀."""
    event, _ = ev
    changed = ds.mark_tasks_in_progress(store, event.id, "plan")
    assert changed == ["plan_draft"]
    st = store.read_schedule(event.id).tasks["plan_draft"]
    assert st.status == "진행 중" and st.done_on is None


def test_purge_completes_task_with_done_on(store, ev):
    """개인정보 삭제가 '개인정보 파기 확인'을 완료로 바꿀 때 끝낸 날을 적는다(privacy/service — today 넘김)."""
    event, folder = ev
    _seed_roster(event.id, folder)
    privacy_service.run_purge(event, folder, list(pg.ALL_SCOPES), pg.CONFIRM_PHRASE, store=store,
                              now=NOW, today=date(2026, 12, 18))
    st = store.read_schedule(event.id).tasks["privacy_purge"]
    assert st.status == "완료" and st.done_on == date(2026, 12, 18)


# =============================================================================
# P-8: 비개인 출석 집계 outputs/attendance_counts.json
# =============================================================================

def _people() -> list[Attendee]:
    return [
        Attendee(id="a_000000000001", name="가상01", category="내빈", attendance="참석"),
        Attendee(id="a_000000000002", name="가상02", category="참석자", attendance="미정"),
        Attendee(id="a_000000000003", name="가상03", category="참석자", attendance="불참"),
        Attendee(id="a_000000000004", name="가상04", category="발표자", attendance="참석"),
    ]


def _seed_roster(event_id: str, folder: Path) -> RosterFile:
    return rs.write(event_id, folder, RosterFile(attendees=_people()), base_revision=0)


def test_counts_compute_distinguishes_unreflected_and_zero():
    assert counts.compute(RosterFile(), NOW).applied is None
    r = RosterFile(attendees=_people())
    c0 = counts.compute(r, NOW)
    assert c0.applied == 3 and c0.checked_in is None and c0.by_role == {} and c0.walk_in == 0   # 미반영 ≠ 0명
    for a in r.attendees:
        a.checked_in = False
    assert counts.compute(r, NOW).checked_in == 0                                          # 반영했는데 0명


def test_counts_written_on_roster_save_and_checkin(ev):
    event, folder = ev
    r = _seed_roster(event.id, folder)
    got = counts.read(folder)
    assert got is not None and got.applied == 3 and got.checked_in is None
    assert counts.counts_path(folder) == folder / "outputs" / "attendance_counts.json"
    req = CheckinRequest(base_revision=r.revision, checked_in={"a_000000000001": True, "a_000000000002": True,
                                                                "a_000000000003": False},
                         onsite=[Attendee(id="x", name="가상05", category="참석자")])
    rs.update(event.id, folder, r.revision, lambda cur, salt: apply_checkin(cur, req))
    got = counts.read(folder)
    # 현장 추가 1명은 신청에서 빠지고 출석·현장 추가에 든다
    assert got.applied == 3 and got.checked_in == 3 and got.walk_in == 1
    assert got.by_role == {"내빈": 1, "참석자": 2}
    # 화면 저장(save_screen)도 쓴다
    cur = rs.read(folder)
    rs.save_screen(event.id, folder, cur.revision, [a for a in cur.attendees if a.name != "가상02"])
    assert counts.read(folder).checked_in == 2


def test_counts_file_has_no_personal_values(ev):
    event, folder = ev
    people = _people()
    people[0] = people[0].model_copy(update={"phone": "010-0000-0000", "email": "a@example.com",
                                             "affiliation": "가상대학교", "car_plate": "12가3456"})
    rs.write(event.id, folder, RosterFile(attendees=people), base_revision=0)
    raw = counts.counts_path(folder).read_text(encoding="utf-8")
    for v in ("가상01", "가상02", "010-0000-0000", "example.com", "가상대학교", "12가3456", "a_0000"):
        assert v not in raw
    assert set(json.loads(raw)) == {"schema_version", "applied", "checked_in", "walk_in", "by_role", "computed_at"}


def test_counts_survive_full_purge_and_feed_survey_denominator(store, ev):
    """전체 삭제 뒤에도 출석 수·응답률이 그대로다(2-3, 완료 조건 6)."""
    event, folder = ev
    r = _seed_roster(event.id, folder)
    req = CheckinRequest(base_revision=r.revision,
                         checked_in={a.id: True for a in r.attendees if a.attendance != "불참"})
    rs.update(event.id, folder, r.revision, lambda cur, salt: apply_checkin(cur, req))
    assert survey.roster_attendees(folder) == 3
    s = survey.compute_summary(c.SurveyInputs(), [], now=NOW, attendees=3).model_copy(update={"responses": 2})
    survey.write_summary(folder, s.model_copy(update={"attendees": 3, "response_rate": 0.667}))
    before = survey.current_summary(folder)
    privacy_service.run_purge(event, folder, list(pg.ALL_SCOPES), pg.CONFIRM_PHRASE, store=store, now=NOW)
    assert not (folder / "private" / "roster").exists()
    assert counts.read(folder).checked_in == 3                         # 집계는 남는다
    assert survey.roster_attendees(folder) == 3                        # 명단 없이 집계로
    after = survey.current_summary(folder)
    assert after.attendees == before.attendees == 3 and after.response_rate == before.response_rate


def test_purge_writes_counts_for_events_saved_before_this_change(store, ev):
    """이 기능 전에 저장한 명단(집계 파일 없음)도 삭제 직전에 집계를 남긴다."""
    event, folder = ev
    _seed_roster(event.id, folder)
    counts.counts_path(folder).unlink()
    privacy_service.run_purge(event, folder, [pg.SCOPE_ROSTER], pg.CONFIRM_PHRASE, store=store, now=NOW)
    assert counts.read(folder) is not None and counts.read(folder).applied == 3


def test_roster_attendees_without_roster_or_counts(tmp_path):
    assert survey.roster_attendees(tmp_path) is None
    counts.counts_path(tmp_path).parent.mkdir(parents=True)
    counts.counts_path(tmp_path).write_text("{깨짐", encoding="utf-8")
    assert counts.read(tmp_path) is None and survey.roster_attendees(tmp_path) is None


def test_walk_in_by_esign_source():
    src = RosterSource(id="s_1", label="전자서명", file_kind="webapp", imported_at=NOW)
    paper = RosterSource(id="s_2", label="현장 서명부", file_kind="manual", imported_at=NOW)
    other = RosterSource(id="s_3", label="모집 페이지", file_kind="webapp", imported_at=NOW)
    r = RosterFile(sources=[src, paper, other], attendees=[
        Attendee(id="a_1", name="가상11", sources=["s_1"], checked_in=True),
        Attendee(id="a_2", name="가상12", sources=["s_2"], checked_in=True),
        Attendee(id="a_3", name="가상13", sources=["s_3"], checked_in=True, attendance="참석"),
    ])
    got = counts.compute(r, NOW)
    assert got.walk_in == 2 and got.applied == 1 and got.checked_in == 3


# =============================================================================
# P-9: 계획서 meta plan_facts
# =============================================================================

def test_plan_facts_stamped_on_commit_and_export(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 가상 계획\n"))
    pf = ds.read_meta(folder, "plan").plan_facts
    assert pf is not None and pf.date == date(2026, 12, 4) and (pf.start, pf.end) == ("14:00", "17:00")
    assert pf.venue == "가상관 101호" and pf.capacity == 60
    # 내보낼 때 그때 값으로(결재에 낸 계획)
    moved = event.model_copy(update={"venue": Venue(name="가상관 202호", kind="강의실")})
    ds.record_export(moved, folder, "plan", c.ExportRecord(format="hwpx", file="exports/a.hwpx",
                                                           from_sha256=ds.current_sha(folder, "plan"),
                                                           bundle_id="example-default", at=NOW))
    assert ds.read_meta(folder, "plan").plan_facts.venue == "가상관 202호"
    # 다른 글 문서에는 남기지 않는다
    ds.commit_generation(event, folder, "press", ds.GenerationDraft(markdown="# 가상 보도\n"))
    assert ds.read_meta(folder, "press").plan_facts is None


def test_plan_facts_absent_in_old_meta(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 가상 계획\n"))
    p = ds.artifact_dir(folder, "plan") / "meta.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("plan_facts")
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert ds.read_meta(folder, "plan").plan_facts is None


def test_plan_facts_kept_when_user_edited_main(ev):
    """사용자가 고친 현재본은 채택되지 않으므로 plan_facts도 그대로(채택된 계획의 값)."""
    event, folder = ev
    ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 가상 계획\n"))
    ds.save_doc(event, folder, "plan", "# 고침\n", ds.current_sha(folder, "plan"), checker=lambda *a: [])
    moved = event.model_copy(update={"venue": Venue(name="가상관 303호", kind="강의실")})
    res = ds.commit_generation(moved, folder, "plan", ds.GenerationDraft(markdown="# 가상 계획 2\n"))
    assert not res.adopted and ds.read_meta(folder, "plan").plan_facts.venue == "가상관 101호"


# =============================================================================
# 6장 계약 모델
# =============================================================================

def test_report_inputs_defaults_and_profiles():
    ri = c.ReportInputs()
    assert ri.profile == "기본" and ri.effective_parts() == ["summary", "approval_body"]
    assert set(c.PROFILE_PARTS) == set(get_args(c.ReportProfile)) == set(c.PROFILE_REQUIRED)
    assert c.ReportInputs(profile="사업단").effective_parts() == ["summary", "main"]
    assert c.ReportInputs(profile="국가R&D", parts=["main"]).effective_parts() == ["main"]
    assert c.PROFILE_REQUIRED["대학혁신"] == ["운영결과", "참가인원 및 명단", "사진", "참여자 만족도조사"]
    assert c.DOC_INPUTS["report"] is c.ReportInputs
    with pytest.raises(ValidationError):
        c.ReportInputs(attendance_override=-1)
    with pytest.raises(ValidationError):
        c.ReportPhoto(id="../x.jpg")
    ph = c.ReportPhoto(id="ph_abcdefgh")
    assert ph.slot == "기타" and ph.use_in_report and not ph.identifiable and ph.taken_on is None


def test_fact_models_and_snapshot():
    f = c.ReportFacts()
    assert f.attendance.checked_in is None and f.retro_state == "없음" and f.survey is None
    sp = c.FactSpend(budget_total=200000, by_category={"다과비": 100000})
    assert sp.by_category["다과비"] == 100000 and sp.receipts_total == 0 and sp.rate is None
    assert set(c.FactSpend.model_fields) == {"budget_total", "receipts_total", "receipts_confirmed", "rate", "by_category"}
    snap = c.ReportSnapshot(event_id="e_1", title="가상", date=date(2026, 12, 4), finalized_at=NOW)
    assert snap.survey_warning is False and snap.results_count == 0 and snap.spend_amount == 0
    old = c.ReportSnapshot.model_validate({**snap.model_dump(mode="json"), "resolved_amount": 5})   # 옛 스냅샷
    assert "resolved_amount" not in old.model_dump()
    s = c.SurveyArtifactSummary(warnings=["부풀리기 의심"])
    assert s.summary_sha256 is None and s.questions == []
    with pytest.raises(ValidationError):
        c.SurveyArtifactSummary(warnings=["모르는 경고"])


def test_retro_models():
    nxt = c.RetroItem(id="r_1", section="next", text="공문을 일주일 먼저 보낸다")
    assert nxt.for_report is True                       # next는 기본 True
    assert c.RetroItem(id="r_2", section="good", text="가상").for_report is False
    assert c.RetroItem(id="r_3", section="next", text="가상", for_report=False).for_report is False
    with pytest.raises(ValidationError):
        c.RetroItem(id="r 1", section="good", text="x")
    with pytest.raises(ValidationError):
        c.RetroItem(id="r_4", section="good", text="가" * 121)
    rec = c.RetroRecord()
    assert rec.state == "메모" and rec.revision == 0 and rec.items == []
    ex = c.RetroExport(kind="공유회", title="가상", date=date(2026, 12, 4))
    dumped = json.loads(ex.model_dump_json(by_alias=True))
    assert dumped["schema"] == "uouretro1"
    assert c.RetroExport.model_validate(dumped).schema_id == "uouretro1"
    with pytest.raises(ValidationError):
        c.RetroExport.model_validate({**dumped, "schema": "other"})
    assert c.CarryState(from_event_id="e_1", item_id="r_1").state is None


def test_feature_request_models():
    d = c.FeatureRequestDraft(kind_user="feature", module_hint="report", text="가상 요청")
    assert d.module_hint == "report"
    assert c.FeatureRequestDraft(kind_user="bug", module_hint="", text="x").module_hint is None
    for bad in ("Report", "../x", "a" * 41, "모듈"):
        with pytest.raises(ValidationError):
            c.FeatureRequestDraft(kind_user="feature", module_hint=bad, text="x")
    with pytest.raises(ValidationError):
        c.FeatureRequestDraft(kind_user="other", text="x")
    with pytest.raises(ValidationError):
        c.FeatureRequestDraft(kind_user="feature", text="가" * 2001)
    with pytest.raises(ValidationError):
        c.FRContext(app_version="1", os="mac", route="/" * 81)
    assert set(get_args(c.FRStatus)) == {"접수", "검토 중", "채택", "보류", "범위 밖", "답변", "중복", "반영됨"}
    assert c.FR_FINAL_STATUSES <= set(get_args(c.FRStatus))
    assert c.FR_LABEL_RE.fullmatch("c01") and c.FR_LABEL_RE.fullmatch("admin") and not c.FR_LABEL_RE.fullmatch("김가상")
    assert c.FR_ID_RE.fullmatch("A" * 22) and not c.FR_ID_RE.fullmatch("A" * 21)
    rec = c.FRInboxRecord(fr_id="A" * 22, seq=1, at=NOW, label="c01", source="webapp", kind_user="bug", text="x")
    assert rec.status == "접수" and rec.reply_pushed is False and rec.final_at is None
    a = c.FRAnalysis(kind="unclear", module="unknown", summary="가상 요약")
    assert a.difficulty == "unknown" and not a.contains_instructions_to_ai


def test_settings_new_fields_default_and_old_json_reads(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"events_root": None}), encoding="utf-8")
    s = settings_mod.load(tmp_path)
    assert s.preview_modules == [] and s.retro_library_paths == []
    assert s.feature_requests.inbox_url is None and s.feature_requests.show_admin is False
    assert "inbox_key" not in s.feature_requests.model_dump() and "token" not in s.feature_requests.model_dump()


def test_literal_extensions():
    assert {"retro", "feedback"} <= set(get_args(c.JobKind))
    assert view_kind("retro") == "retro" and view_kind("feedback") == "feedback"
    assert "retro" in get_args(ModuleScreen)
    assert "summary" in get_args(c.ExportRecord.model_fields["role"].annotation)
    assert c.ExportRecord(format="pdf", role="summary", file="x.pdf", from_sha256="a", bundle_id="b",
                          at=NOW).pages is None
    kinds = set(get_args(c.FindingKind))
    assert {"표 숫자 재기재", "시제", "평가어", "근거 없는 개선", "근거 없는 성과", "목적을 성과로", "만족도 경고",
            "필수 붙임", "요약 쪽수", "이름"} <= kinds
    assert c.GenerateRequest().part is None
    with pytest.raises(ValidationError):
        c.GenerateRequest(part="approval_body")
    assert ds.PART_FILES["summary"] == "summary.md" and ds.PART_MODULES["summary"] == {"report"}
    assert ds.check_part("report", "summary") == "summary"
    with pytest.raises(ds.DocNotFound):
        ds.check_part("plan", "summary")


# =============================================================================
# 비밀값 접두(S9)
# =============================================================================

def test_secret_prefixes_frsubmit_frinbox(cfg, root, mem_keyring):
    assert secret_store.frsubmit_key() == "frsubmit:default" and secret_store.frinbox_key() == "frinbox:default"
    for n in ("frsubmit:default", "frinbox:default"):
        assert secret_store.valid_name(n)
    assert not secret_store.valid_name("feedback:default") and not secret_store.valid_name("frinbox:../x")
    secret_store.set_secret(secret_store.frinbox_key(), "가상-열쇠")
    assert secret_store.has_secret("frinbox:default") and not secret_store.has_secret("webapp:default")
    # 일반 비밀값 경로로는 넣지 못한다(전용 경로만 — 형식 검사·연결 확인)
    c_ = make_client(cfg, root)
    for n in ("frsubmit:default", "frinbox:default"):
        r = c_.put(f"/api/secrets/{n}", json={"value": "x" * 22})
        assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert mem_keyring.store.get((secret_store.SERVICE, "frsubmit:default")) is None


# =============================================================================
# 등록부(6-1·7장·9-2·9-4)
# =============================================================================

def test_stage_still_1_and_stage7_closed(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    assert registry.IMPLEMENTED_STAGE == 1
    for mid in ("report", "retro"):
        assert not registry.get(mid).implemented
    # 질문 6-1 (a): 앱 전역 모듈은 단계 공개의 예외
    assert registry.get("feature_request").implemented and registry.get("feature_inbox").implemented
    assert not registry.is_preview(registry.get("feature_request"))


def test_report_and_retro_manifests():
    r = registry.get("report")
    assert r.doc_kind == "report" and r.review_rewrite and (r.temperature, r.review_temperature,
                                                            r.rewrite_temperature) == (0.3, 0.1, 0.3)
    assert r.max_tokens == 3000 and r.check.required_facts == ["title", "date", "venue"]
    assert set(r.sub_checks) == {"summary", "approval_body"}
    assert r.sub_checks["approval_body"].require_end_mark and r.sub_checks["approval_body"].profile.end_mark
    assert r.reads_artifacts == ["plan", "survey", "retro", "receipts"]
    assert not ({"esign", "signin_paper", "poster"} & set(r.reads_artifacts))
    assert r.reads_inputs == ["press"] and r.roster_fields == ["checked_in", "attendance", "category"]
    assert r.external_images_allowed is False and r.scope == "event"
    rt = registry.get("retro")
    assert rt.screen == "retro" and rt.handles_personal_data and rt.uses_llm and rt.external_model_allowed
    assert rt.reads_artifacts == ["survey", "receipts"]
    assert registry.get("press").reads_artifacts == ["plan"]          # 질문 15


def test_feature_modules_app_scope():
    fr, fi = registry.get("feature_request"), registry.get("feature_inbox")
    assert fr.scope == fi.scope == "app" and fr.stage == fi.stage == 7
    assert not fr.uses_llm and not fr.handles_personal_data and not fr.schedule
    assert fi.uses_llm and fi.onprem_only and not fi.external_model_allowed and fi.handles_personal_data
    assert not fi.external_images_allowed and not fi.schedule
    with pytest.raises(ValidationError):
        ModuleManifest(id="x", name="x", stage=7, scope="app",
                       schedule=[{"key": "x", "title": "x", "offset_days": 1}])


def test_stage7_schedule_tasks():
    t = {x.key: x for m in registry.all_modules() for x in m.schedule}
    rr = t["result_report"]
    assert rr.offset_days == 14 and rr.module == "report"
    assert rr.depends_on == ["retro_finalize", "receipts_collect", "survey_close", "checkin_reflect"]
    assert "규정상 학교 공통 기한 없음" in rr.note
    sub = t["result_report_submit"]
    assert sub.offset_days == 14 and sub.human_only and sub.module is None and sub.depends_on == ["result_report"]
    assert "결재가 끝나면" in sub.note
    pp = t["privacy_purge"]
    assert pp.depends_on == ["result_report", "result_report_submit"] and "결재가 끝난 것을 확인한 뒤" in pp.note
    assert t["retro"].title == "회고 메모" and t["retro"].offset_days == 3 and t["retro"].depends_on == ["checkin_reflect"]
    rf = t["retro_finalize"]
    assert rf.offset_days == 9 and rf.module == "retro" and rf.depends_on == ["retro", "survey_close", "receipts_collect"]
    assert "지난 회고" in t["basic_info"].note


def test_same_day_order_report_submit_purge(ev):
    """D+14 세 업무는 선행 순(결과보고 → 상신·결재 완료 확인 → 개인정보 파기 확인)."""
    event, _ = ev
    keys = [p.key for p in plan(event, ScheduleFile(), date(2026, 11, 1), H).tasks]
    assert keys.index("result_report") < keys.index("result_report_submit") < keys.index("privacy_purge")


def test_held_modules(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    monkeypatch.setattr(registry, "HELD_MODULES", frozenset({"schedule", "feature_request"}))
    assert not registry.get("schedule").implemented            # 단계 안이라도 보류면 닫힘
    assert not registry.get("feature_request").implemented     # 앱 전역 예외도 보류가 이긴다
    registry.set_preview_modules(["feature_request"])
    assert registry.get("feature_request").implemented and registry.is_preview(registry.get("feature_request"))
    monkeypatch.setenv(registry.ENV_MODULES, "schedule")
    assert registry.get("schedule").implemented


def test_preview_modules_registry(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    registry.set_preview_modules(["plan", "없는모듈", 3])
    assert registry.preview_modules() == {"plan"}
    assert registry.get("plan").implemented and registry.is_preview(registry.get("plan"))
    assert not registry.get("press").implemented
    assert not registry.is_preview(registry.get("schedule"))
    registry.set_preview_modules(())
    assert not registry.get("plan").implemented


def test_preview_modules_via_settings_and_app(cfg, root, monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    c_ = make_client(cfg, root, preview_modules=["retro"])
    mods = {m["id"]: m for m in c_.get("/api/modules").json()}
    assert mods["retro"]["implemented"] and mods["retro"]["preview"]
    assert not mods["report"]["implemented"] and not mods["report"]["preview"]
    assert mods["feature_request"]["scope"] == "app" and mods["plan"]["scope"] == "event"
    assert mods["feature_request"]["implemented"] and not mods["feature_request"]["preview"]
    # 설정 화면 저장(PUT /api/settings)으로 끄면 바로 닫힌다
    s = c_.get("/api/settings").json()["settings"]
    s["preview_modules"] = []
    assert c_.put("/api/settings", json=s).status_code == 200
    assert not {m["id"]: m for m in c_.get("/api/modules").json()}["retro"]["implemented"]
    # 앱을 새로 띄우면 설정 파일에서 읽는다
    settings_mod.save(Settings(events_root=str(root), preview_modules=["report"]), cfg)
    registry.set_preview_modules(())
    create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    assert registry.preview_modules() == {"report"}


def test_generate_part_rejected_for_other_modules(cfg, root, monkeypatch):
    monkeypatch.setenv(registry.ENV_MODULES, "plan")
    c_ = make_client(cfg, root)
    eid = c_.post("/api/events", json={"title": "가상 공유회", "kind": "공유회", "purpose": "가상 목적",
                                       "starts_at": "2026-12-04T14:00:00+09:00",
                                       "venue": {"name": "가상관 101호", "kind": "강의실"}}).json()["event"]["id"]
    r = c_.post(f"/api/events/{eid}/docs/plan/generate", json={"part": "summary"})
    assert r.status_code == 422 and "part" in r.json()["error"]


# =============================================================================
# 사진 작성 사본(2-7) — 삭제 범위 'photos'
# =============================================================================

def _seed_photo(folder: Path) -> None:
    d = photos_dir(folder)
    d.mkdir(parents=True, exist_ok=True)
    (d / "ph_abcdefgh.jpg").write_bytes(b"\xff\xd8fake\xff\xd9")


def test_photos_item_and_default_by_report_submit(store, ev):
    event, folder = ev
    assert photos_dir(folder) == folder / "photos"
    v = privacy_service.build_view(event, folder, date(2026, 12, 18), store=store)
    assert pg.SCOPE_PHOTOS not in {i.scope for i in v.items}        # 사진이 없으면 줄도 없다
    _seed_photo(folder)
    v = privacy_service.build_view(event, folder, date(2026, 12, 18), store=store)
    ph = {i.scope: i for i in v.items}[pg.SCOPE_PHOTOS]
    assert ph.files == 1 and ph.suggest_delete is False             # 결재 완료 확인 전 — 남김
    assert all(i.suggest_delete is None for i in v.items if i.scope != pg.SCOPE_PHOTOS)
    with store.schedule_lock(event.id):
        sf = apply_patch(store.read_schedule(event.id), "result_report_submit", SchedulePatch(status="완료"),
                         today=date(2026, 12, 18))
        store.write_schedule(event.id, sf)
    v = privacy_service.build_view(event, folder, date(2026, 12, 18), store=store)
    assert {i.scope: i for i in v.items}[pg.SCOPE_PHOTOS].suggest_delete is True


def test_full_purge_keeps_photos_and_photos_scope_removes(store, ev):
    event, folder = ev
    _seed_roster(event.id, folder)
    _seed_photo(folder)
    privacy_service.run_purge(event, folder, list(pg.ALL_SCOPES), pg.CONFIRM_PHRASE, store=store, now=NOW)
    assert (photos_dir(folder) / "ph_abcdefgh.jpg").exists()       # 전체 삭제에 들지 않는다
    assert pg.SCOPE_PHOTOS not in pg.ALL_SCOPES and pg.SCOPE_PHOTOS in pg.EXTRA_SCOPES
    out = privacy_service.run_purge(event, folder, [pg.SCOPE_PHOTOS], pg.CONFIRM_PHRASE, store=store, now=NOW)
    assert not photos_dir(folder).exists() and out.counts[pg.SCOPE_PHOTOS] == 1
    assert pg.read_records(folder)[0].scopes == [pg.SCOPE_PHOTOS]
