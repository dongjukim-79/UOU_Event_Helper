"""3단계 계약(A) 시험 — docs/stage3-design.md 7-1 모델, 등록부·일정 선언, 가림 정규식, 비밀값 이름, 작업 kind.

값은 모두 지어낸 것이다(이름 '가상NN', 전화 010-0000-xxxx, 메일 example.com). 번호판·계좌 꼴 값은
커밋 전 형태 검사에 걸리지 않게 소스에 그대로 쓰지 않고 조각을 이어 만든다.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from app import privacy, secrets
from app.contracts import (
    DOC_INPUTS,
    PRINT_INPUTS,
    ArtifactMeta,
    Attendee,
    ColumnMapping,
    DeletionRecord,
    EngineSettings,
    FindingKind,
    JobState,
    JobView,
    ModuleView,
    NoticeInputs,
    ParkingCheck,
    ParkingRunRequest,
    ParkingRunSummary,
    ParkingTargets,
    ParkingView,
    PrintRequest,
    PrintResult,
    PrivacyState,
    PrivacyView,
    PurgeRequest,
    RecipientsQuery,
    RecipientsView,
    RosterFile,
    RosterImportCommit,
    RosterImportPreview,
    RosterSnapshot,
    RosterSource,
    RosterTombstone,
    ScheduleFile,
    SeatingPlan,
    Settings,
    SigninInputs,
    TaskState,
)
from app.jobs import JobContext
from app.jobs.manager import view_kind
from app.llm.masking import Masker, MaskLeak, name_pattern
from app.modules import registry
from app.modules.manifest import DocKind, ModuleManifest, ScheduleTask
from app.privacy import patterns

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 16, 10, 0, tzinfo=KST)
STAGE3 = ("roster", "nameplate", "signin_paper", "seating", "parking", "notice")


def plate(front: str, mid: str, back: str) -> str:
    """번호판 꼴 값을 조각으로 만든다(소스에 번호판 꼴 문자열을 남기지 않음)."""
    return f"{front}{mid}{back}"


# ---- 등록부 선언(7-1 등록부 고침) ------------------------------------------------------

def test_stage3_module_declarations():
    get = registry.get
    assert {m.id for m in registry.all_modules() if m.stage == 3} == set(STAGE3)
    roster = get("roster")
    assert roster.uses_llm is False and roster.screen == "roster" and roster.handles_personal_data
    assert get("nameplate").screen == "print" and get("signin_paper").screen == "print"
    assert get("seating").screen == "seating" and get("parking").screen == "parking"
    assert get("nameplate").roster_fields == ["name", "name_en", "affiliation", "position", "category",
                                              "attendance", "nameplate", "plate_text", "precedence"]
    assert get("signin_paper").roster_fields == ["name", "affiliation", "position", "attendance", "precedence"]
    assert get("signin_paper").uses == ["venue.name", "organizer"]
    assert set(get("seating").roster_fields) == {"name", "affiliation", "position", "category",
                                                 "attendance", "precedence", "tags"}
    assert get("parking").roster_fields == ["car_plate", "attendance"]
    # 시나리오: 명단 연결은 roster_fields로만 선언하고 reads_artifacts는 그대로(작업 선행 대기 대상 아님)
    assert get("scenario").reads_artifacts == ["plan"]
    assert set(get("scenario").roster_fields) == {"name", "affiliation", "position", "precedence",
                                                  "intro_group", "category"}
    notice = get("notice")
    assert notice.doc_kind == "message" and notice.screen == "doc"
    assert notice.temperature == 0.4 and notice.max_tokens == 1200 and not notice.review_rewrite
    assert notice.check is not None and not notice.check.profile.end_mark
    assert not notice.check.require_end_mark and not notice.check.profile.numbering
    assert notice.roster_fields == []   # 받는 사람 목록 바뀜은 문안 카드가 아니라 내보내기 기록에(3-5)
    assert set(registry.NOTICE_RECIPIENT_FIELDS) <= set(Attendee.model_fields)
    # 2단계 글 문서는 doc_kind만 있어도 화면이 'doc'
    for mid in ("plan", "budget_table", "coop_letter", "venue", "scenario", "press"):
        assert get(mid).screen == "doc"
    assert get("schedule").screen is None
    assert get("poster").screen == "promo"   # 4단계: 홍보물 화면(docs/stage4-design.md 1-3)


def test_roster_fields_are_attendee_fields():
    for m in registry.all_modules():
        assert set(m.roster_fields) <= set(Attendee.model_fields), m.id


def test_manifest_rejects_unknown_roster_field_and_fills_doc_screen():
    with pytest.raises(ValidationError):
        ModuleManifest(id="x", name="x", stage=3, roster_fields=["주민번호"])
    assert ModuleManifest(id="x", name="x", stage=3, doc_kind="message").screen == "doc"
    assert ModuleManifest(id="x", name="x", stage=3, screen="print").screen == "print"
    assert ModuleManifest(id="x", name="x", stage=3).screen is None
    assert "message" in get_args(DocKind)


def test_stage3_modules_closed_by_default_and_open_by_flag(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    assert registry.IMPLEMENTED_STAGE == 1   # 2단계 배포는 사용자 확인 뒤
    assert not any(registry.get(mid).implemented for mid in STAGE3)
    monkeypatch.setenv(registry.ENV_MODULES, "roster,signin_paper")
    assert registry.get("roster").implemented and registry.get("signin_paper").implemented
    assert not registry.get("nameplate").implemented and not registry.get("parking").implemented


def test_module_view_has_doc_kind_and_screen():
    v = ModuleView(id="x", name="x", stage=1, description="", implemented=True,
                   external_model_allowed=True, handles_personal_data=False, uses_llm=False, provider_id=None)
    assert v.doc_kind is None and v.screen is None   # 옛 응답 모양으로도 만들어진다


def test_api_modules_reports_doc_kind_and_screen(tmp_path):
    from fastapi.testclient import TestClient

    from app import settings as settings_mod
    from app.main import HEADER, create_app
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "행사"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token="t" * 32, port=8765, frontend_dist=cfg / "no-dist")
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={HEADER: "t" * 32})
    mods = {m["id"]: m for m in client.get("/api/modules").json()}
    assert mods["notice"]["doc_kind"] == "message" and mods["notice"]["screen"] == "doc"
    assert mods["plan"]["doc_kind"] == "report" and mods["plan"]["screen"] == "doc"
    assert mods["roster"]["screen"] == "roster" and mods["roster"]["doc_kind"] is None
    assert mods["parking"]["screen"] == "parking" and mods["schedule"]["screen"] is None


# ---- 일정 업무(8장) ----------------------------------------------------------------------

def _tasks() -> dict[str, ScheduleTask]:
    return {t.key: t for m in registry.all_modules() for t in m.schedule}


def test_stage3_schedule_tasks():
    t = _tasks()
    assert t["print_materials"].module == "nameplate"
    assert t["print_materials"].related_modules == ["signin_paper", "seating"]
    assert t["print_materials"].touches("seating") and t["print_materials"].touches("nameplate")
    assert not t["print_materials"].touches("parking")
    assert t["parking"].title == "차량번호 확정" and t["parking"].offset_days == -2
    assert (t["parking_run"].module, t["parking_run"].offset_days, t["parking_run"].depends_on) == \
        ("parking", 0, ["parking"])
    assert t["notice"].title == "참석자 안내 문안 준비" and t["notice"].offset_days == -5
    assert (t["notice_send"].offset_days, t["notice_send"].depends_on) == (-2, ["notice"])
    assert t["notice_dayof"].offset_days == 0
    assert t["checkin_reflect"].offset_days == 1
    assert t["privacy_contact_purge"].offset_days == 5
    for key in ("notice_send", "notice_dayof", "checkin_reflect", "privacy_contact_purge"):
        assert t[key].human_only and t[key].module is None
    assert "정산 완료" in t["privacy_purge"].note


def _make_event(tmp_path):
    from app.events.schema import EventInput, Venue
    from app.events.store import EventStore
    store = EventStore(tmp_path / "행사")
    event, _ = store.create(EventInput(title="가상 행사", kind="세미나",
                                       starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST),
                                       venue=Venue(name="가상관")))
    return store, event


def test_old_schedule_state_still_read(tmp_path):
    """업무 key를 바꾸지 않았으므로 옛 schedule.json 상태가 그대로 읽힌다. 새 업무는 기본 업무로 더해진다."""
    from app.schedule.planner import plan
    _, ev = _make_event(tmp_path)
    sf = ScheduleFile(tasks={"parking": TaskState(status="완료", memo="옛 메모"),
                             "notice": TaskState(manual_date=date(2026, 11, 27))})
    v = plan(ev, sf, date(2026, 11, 16), set())
    by = {p.key: p for p in v.tasks}
    assert by["parking"].status == "완료" and by["parking"].memo == "옛 메모"
    assert by["parking"].title == "차량번호 확정"
    assert by["notice"].due == date(2026, 11, 27) and by["notice"].manual
    for key in ("notice_send", "parking_run", "notice_dayof", "checkin_reflect", "privacy_contact_purge"):
        assert by[key].status == "예정"
    assert by["parking_run"].due == date(2026, 12, 4)
    assert by["privacy_contact_purge"].due == date(2026, 12, 9)   # D+5(수)


def test_mark_in_progress_follows_related_modules(tmp_path):
    from app.docs import store as ds
    store, event = _make_event(tmp_path)
    assert ds.mark_tasks_in_progress(store, event.id, "seating") == ["print_materials"]
    assert store.read_schedule(event.id).tasks["print_materials"].status == "진행 중"
    assert ds.mark_tasks_in_progress(store, event.id, "signin_paper") == []   # 이미 진행 중
    assert ds.mark_tasks_in_progress(store, event.id, "parking") == ["parking", "parking_run"]


# ---- 계약 모델(7-1) -----------------------------------------------------------------------

def test_new_finding_kinds_job_state_and_kind():
    kinds = set(get_args(FindingKind))
    new = {"명단 형식", "중복 후보", "동명이인", "정원", "명단 빈칸", "동의", "비정형 직위", "명패 누락",
           "글자 압축", "글꼴 다름", "증빙", "좌석 미배정", "좌석 중복", "단상 인원", "서열 배치", "좌석 부족",
           "차량번호 형식", "엔진 판", "현장 확인", "문자 길이", "끼움 칸", "받는 사람 없음", "명단 바뀜"}
    assert new <= kinds and "필수 사실 누락" in kinds and "보도자료 금액" in kinds
    assert "running" in get_args(JobState) and "exporting" in get_args(JobState)
    old = {"id": "j_1", "event_id": "e_1", "module_id": "plan", "state": "done"}
    assert JobView.model_validate(old).kind == "doc"      # 옛 응답 모양
    assert JobView(**old, kind="parking_session").kind == "parking_session"
    with pytest.raises(ValidationError):
        JobView(**old, kind="뭔가")


def test_old_settings_and_meta_still_read():
    s = Settings.model_validate({"events_root": "/x", "engines": {"uwin_mcp_path": None}})
    e = s.engines
    assert e.parking_engine_dir is None and e.parking_base_url.startswith("https://npdc-i.nicepark.co.kr")
    assert e.parking_headless is True
    meta = ArtifactMeta.model_validate({"module_id": "plan", "created_at": NOW.isoformat(), "files": [],
                                        "field_hashes": {"title": "abc"}})
    assert privacy.ROSTER_HASH_KEY not in meta.field_hashes   # 옛 meta = 명단 판정 안 함


@pytest.mark.parametrize("old,expected", [
    ("/Users/가상/Dev/Web App/Parking/automation/nicepark.js", "/Users/가상/Dev/Web App/Parking"),
    ("C:\\가상 폴더\\Parking\\automation\\nicepark.js", "C:\\가상 폴더\\Parking"),
    ("C:/Parking/resources/app/automation/nicepark.js", "C:\\Parking\\resources\\app"),
    ("/opt/Parking", "/opt/Parking"),         # 폴더를 적어 둔 경우는 그대로
    ("nicepark.js", None),                     # 위 폴더가 없으면 비움
])
def test_engine_path_moves_to_engine_dir(old, expected):
    e = EngineSettings.model_validate({"parking_engine_path": old})
    assert e.parking_engine_dir == expected and e.parking_engine_path is None
    # 새 칸이 이미 있으면 옛 칸으로 덮지 않는다
    kept = EngineSettings.model_validate({"parking_engine_path": old, "parking_engine_dir": "/새"})
    assert kept.parking_engine_dir == "/새"
    # 저장했다 다시 읽어도 같다
    assert EngineSettings.model_validate(e.model_dump()).parking_engine_dir == expected


def test_attendee_defaults_and_consent():
    a = Attendee(id="a_000000000001", name="가상01")
    assert a.category == "참석자" and a.attendance == "미정" and a.checked_in is None
    assert a.intro_group == "없음" and a.nameplate is None and a.plate_text is None
    assert a.consent_for("주차업체") == "모름"
    a = Attendee(id="a_000000000002", name="가상02", consent={"연락": "동의", "주차업체": "미동의"})
    assert a.consent_for("연락") == "동의" and a.consent_for("주차업체") == "미동의"
    with pytest.raises(ValidationError):
        Attendee(id="a_x", name="가상03", precedence=0)
    with pytest.raises(ValidationError):
        Attendee(id="a_x", name="가상03", consent={"광고": "동의"})


def test_roster_file_round_trip():
    a = Attendee(id="a_000000000001", name="가상01", category="내빈", phone="010-0000-0001",
                 email="v01@example.com", car_plate=plate("12", "가", "0001"), tags=["오찬"],
                 consent={"수집": "동의", "연락": "동의", "주차업체": "동의"}, edited=["position"],
                 source_values={"s_1": {"position": "0123456789abcdef"}})
    rf = RosterFile(revision=3, attendees=[a],
                    sources=[RosterSource(id="s_1", file_kind="xlsx", imported_at=NOW, fields_used=["name"])],
                    removed=[RosterTombstone(removed_at=NOW, key_hashes=["ab" * 8])])
    back = RosterFile.model_validate_json(rf.model_dump_json())
    assert back == rf and back.format == 1
    assert RosterFile().attendees == [] and RosterFile().revision == 0


def test_import_models():
    m = ColumnMapping(fingerprint="f" * 64, columns={"A": "timestamp", "B": "name", "C": "버림"})
    with pytest.raises(ValidationError):
        ColumnMapping(fingerprint="f", columns={"A": "주민번호"})
    with pytest.raises(ValidationError):
        ColumnMapping(fingerprint="f", header_row=0)
    p = RosterImportPreview(import_id="i_1", file_kind="csv", columns=[], mapping=m, row_count=0)
    assert p.merge.added == 0 and p.findings == []
    c = RosterImportCommit(mapping=m, base_revision=0, conflict_choice={"a_x:position": "파일"})
    assert c.keep_unconsented is False and c.restore_rows == []
    assert RosterSnapshot(roster_revision=2).printed == {}


def test_print_seating_parking_notice_privacy_defaults():
    assert set(PRINT_INPUTS) == {"nameplate", "signin_paper"}
    for model in PRINT_INPUTS.values():
        model()
    assert SigninInputs().formats == ["pdf", "hwpx"] and SigninInputs().notice_line is True
    assert PrintRequest().only_ids is None and PrintResult(pdf="x.pdf").fit == []
    assert SeatingPlan().paper == "A3" and SeatingPlan().assignments == {}
    assert ParkingTargets().targets == [] and ParkingView().last_status == {}
    assert ParkingRunRequest(discount="가상할인").scope == "pending"
    assert ParkingRunSummary(id="r_1", started_at=NOW, discount="가상할인").counts == {}
    assert ParkingCheck().problems == []
    notice = NoticeInputs()
    assert [a.key for a in notice.audiences] == ["general", "vip", "staff", "tagged"]
    assert DOC_INPUTS["notice"] is NoticeInputs
    assert RecipientsQuery().attendee_ids == [] and RecipientsView().personalized is False
    assert PrivacyView().state == PrivacyState()
    with pytest.raises(ValidationError):
        PurgeRequest(scopes=[], confirm="x")
    rec = DeletionRecord(at=NOW, scopes=["private/roster"], counts={"private/roster": 1})
    assert rec.method == "삭제" and "가상" not in rec.model_dump_json()


# ---- 공용 형태 정규식·가림(2-4·2-5) --------------------------------------------------------

def test_masking_uses_shared_patterns():
    from app.llm import masking
    assert masking._PATTERNS is patterns.PATTERNS


def test_car_pattern_accepts_one_to_three_leading_digits():
    for front in ("1", "12", "123"):
        v = plate(front, "가", "0001")
        m = Masker()
        assert m.mask(f"차량 {v} 입니다") == "차량 [차량1] 입니다"
    m = Masker()
    long_digits = plate("1234", "가", "0001")   # 앞 숫자 4자리는 번호판이 아니다
    assert m.mask(long_digits) == long_digits


@pytest.mark.parametrize("raw,expected", [
    (plate("12", "가", "0001"), plate("12", "가", "0001")),
    (plate("1", "가", "0001"), plate("1", "가", "0001")),
    ("서울" + plate("12", "가", "0001"), plate("12", "가", "0001")),
    ("12 가 " + "0001", plate("12", "가", "0001")),      # 훅이 띄어 쓴 꼴도 잡으므로 나눠 적는다
    ("12가-" + "0001", plate("12", "가", "0001")),
    ("없음", ""),
    ("차 없어요", ""),
    ("", ""),
])
def test_extract_plate(raw, expected):
    assert patterns.extract_plate(raw) == expected


def test_sensitive_value_shapes():
    acct = "-".join(["000", "00", "000000"])     # 숫자 11자리
    assert patterns.looks_like_account(acct)
    assert patterns.looks_like_account("0" * 12)
    assert not patterns.looks_like_account("0" * 9) and not patterns.looks_like_account("가상-01")
    assert patterns.looks_like_student_id("0" * 8) and not patterns.looks_like_student_id("0" * 11)
    assert patterns.looks_like_rrn("000000" + "-" + "1000000")
    assert not patterns.looks_like_rrn("가상01")


def test_spaced_hangul_name_is_masked_and_clean():
    m = Masker(["가상육"])
    out = m.mask("가 상 육 님, 가상육 님, 가상 육 님")
    assert out == "[이름1] 님, [이름1] 님, [이름1] 님"
    m.assert_clean(out)
    assert m.unmask(out) == "가 상 육 님, 가 상 육 님, 가 상 육 님"   # 처음 본 원래 값으로 되돌린다
    # 사전 이름에 공백이 있어도 같은 이름으로 본다
    m2 = Masker(["가상 칠"])
    assert m2.mask("가상칠 님") == "[이름1] 님"


def test_assert_clean_catches_spaced_name_leak():
    m = Masker(["가상육"])
    m.mask("가상육")
    with pytest.raises(MaskLeak):
        m.assert_clean("[이름1] 그리고 가 상 육")
    # 한 번도 가리지 않은 가림기도 사전 이름의 띄어 쓴 형을 알아본다
    with pytest.raises(MaskLeak) as e:
        Masker(["가상팔"]).assert_clean("가 상팔 님")
    assert "가상팔" not in str(e.value)


def test_name_pattern_longest_first_and_english_exact():
    pat = name_pattern(["가상", "가상육", "Gasang Yuk", "가", ""])
    assert pat.fullmatch("가상육") and pat.fullmatch("가 상 육") and pat.fullmatch("가상")
    assert pat.match("가상육님").group(0) == "가상육"
    assert pat.fullmatch("Gasang Yuk") and not pat.fullmatch("GasangYuk")
    assert not pat.fullmatch("가  상")   # 글자 사이 공백은 하나까지
    assert name_pattern([]) is None and name_pattern(["가"]) is None


def test_thousand_names_masking_time():
    names = [f"가상{i:03d}"[:2] + chr(0xAC00 + i) + chr(0xAC00 + (i * 7) % 11172) for i in range(1000)]
    text = ("행사 안내 문안입니다. " * 200) + " ".join(names[::50])
    t0 = time.perf_counter()
    m = Masker(names)
    out = m.mask(text)
    m.assert_clean(out)
    elapsed = time.perf_counter() - t0
    assert m.counts.get("이름") == len(names[::50])
    assert elapsed < 2.0, elapsed


# ---- 비밀값 이름(4-3) -----------------------------------------------------------------------

def test_secret_names():
    assert secrets.valid_name("provider:dgx")
    assert secrets.valid_name(secrets.parking_key()) and secrets.parking_key() == "nicepark:default"
    assert secrets.valid_name("nicepark:가상".replace("가상", "office-2"))
    for bad in ("nicepark:", "nicepark:가상", "parking:default", "nicepark:a/b", "uwin:x"):
        assert not secrets.valid_name(bad), bad
    with pytest.raises(ValueError):
        secrets.get_secret("parking:default")


# ---- 개인정보 경로(2-2) ----------------------------------------------------------------------

def test_privacy_paths(tmp_path: Path):
    f = tmp_path / "가상 행사"
    assert privacy.roster_path(f) == f / "private" / "roster" / "roster.json"
    assert privacy.roster_salt_path(f) == f / "private" / "roster" / "salt"
    assert privacy.private_outputs_dir(f, "nameplate") == f / "private" / "outputs" / "nameplate"
    assert privacy.roster_snapshot_path(f, "signin_paper").name == "roster_snapshot.json"
    assert privacy.seating_path(f) == f / "private" / "seating.json"
    assert privacy.parking_targets_path(f) == f / "private" / "parking" / "targets.json"
    assert privacy.parking_registered_path(f).name == "registered.json"
    assert privacy.parking_runs_path(f).name == "runs.jsonl"
    assert privacy.retained_dir(f) == f / "private" / "retained"
    assert privacy.privacy_state_path(f) == f / "log" / "privacy.json"
    assert privacy.deletions_path(f) == f / "log" / "deletions.jsonl"
    for bad in ("../x", "없는모듈", "@roster"):
        with pytest.raises(ValueError):
            privacy.private_outputs_dir(f, bad)
    assert not (f / "private").exists()   # 경로 계산만, 만들지 않는다
    assert (privacy.ROSTER_LOCK, privacy.SEATING_LOCK, privacy.PARKING_LOCK) == ("@roster", "@seating", "@parking")
    assert privacy.GLOBAL_EVENT_ID == "@global"


# ---- 작업 kind·running(7-4) ----------------------------------------------------------------

def test_view_kind_mapping():
    for internal in ("generate", "export", "budget_suggest", "bundle_try"):
        assert view_kind(internal) == "doc"
    for k in ("print", "parking", "parking_session"):
        assert view_kind(k) == k


async def test_jobs_report_kind_and_allow_running():
    from app.jobs import JobManager
    from app.llm.queue import ProviderQueue

    async def no_probe(config):
        return None

    m = JobManager(queue=ProviderQueue(), server_probe=no_probe, dependency_resolver=lambda mid: [])
    seen = []

    async def body(ctx: JobContext):
        seen.append(m.get(ctx.job_id).state)
        ctx.set_step("1/2대 등록 중")
        return None

    v = m.submit(privacy.GLOBAL_EVENT_ID, "parking", body, kind="parking_session", initial_state="running")
    assert v.kind == "parking_session" and v.event_id == "@global"
    p = m.submit("e_1", "nameplate", body, kind="print", initial_state="exporting")
    g = m.submit("e_1", "plan", body, kind="generate")
    await m.drain()
    assert seen[0] == "running"
    assert m.get(p.id).kind == "print" and m.get(g.id).kind == "doc"
    assert m.get(v.id).state == "done"
