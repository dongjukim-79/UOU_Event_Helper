"""5단계 계약 시험(docs/stage5-design.md 1-3 계약 변경 표, 7-1 모델, 8장 일정, 2-9 파기, R19).

- 새 필드는 모두 기본값 — 1~4단계 파일·요청이 그대로 읽힌다. event.json 스키마 판은 그대로(2).
- 5단계 모듈은 IMPLEMENTED_STAGE(1)로는 닫혀 있고 UOU_EVENT_HELPER_MODULES 플래그로만 열린다.
값은 모두 지어낸 것이다(가상NN, example.com).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import keyring
import pytest
from keyring.backend import KeyringBackend
from pydantic import ValidationError

from app import contracts as c
from app import privacy
from app import secrets as secret_store
from app.attendee import esign as attendee_esign
from app.events.schema import SCHEMA_VERSION
from app.jobs.manager import view_kind
from app.modules import registry
from app.modules.manifest import ModuleScreen
from app.privacy import purge as pg
from app.privacy import retention
from app.roster import importer, reader

KST = timezone(timedelta(hours=9))
RID = "A" * 21 + "1"            # 22자 접수 번호 형식
RID2 = "b" * 21 + "2"
PAGE = "pAbc123XYZ"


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


@pytest.fixture
def mem_keyring():
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(prev)


# ---- 단계·등록부 -------------------------------------------------------------------------

def test_implemented_stage_stays_2_and_stage5_closed(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    assert registry.IMPLEMENTED_STAGE == 2
    for mid in registry.ATTENDEE_PAGE_MODULES:
        assert not registry.get(mid).implemented
    assert not registry.attendee_pages_enabled()


@pytest.mark.parametrize("mid", ["recruit_page", "esign", "survey"])
def test_stage5_flag_opens_module_roster_and_settings(monkeypatch, mid):
    monkeypatch.setenv(registry.ENV_MODULES, mid)
    assert registry.get(mid).implemented
    assert registry.roster_enabled()                # 5단계만 열어도 명단·삭제 화면이 열린다(1-3)
    assert registry.attendee_pages_enabled()        # 설정 경로(/api/attendee-pages/*)
    assert registry.require_enabled(mid).id == mid
    assert registry.require_enabled("@roster").id == "roster"


def test_stage5_declarations():
    rp, es, sv = (registry.get(m) for m in ("recruit_page", "esign", "survey"))
    for m in (rp, es, sv):
        assert m.stage == 5 and m.screen == "attendee" and m.handles_personal_data is True
    assert rp.uses_llm is False                                   # 질문 23
    assert es.uses_llm is False                                   # 서명 이미지는 어디에도(2-11) — AI 요청 자체가 없다
    assert sv.uses_llm is True                                    # 주관식 요약(질문 26) — 모든 공급자(D3)
    assert not hasattr(es, "external_model_allowed")              # 학내/학외 구분 칸 없음(D3)
    assert es.roster_fields == ["name", "affiliation", "position", "attendance", "precedence", "checked_in"]
    assert set(registry.ROSTER_MODULES) >= {"recruit_page", "esign", "survey"}
    assert registry.ATTENDEE_PAGE_MODULES == ("recruit_page", "esign", "survey", "event_page")
    # 다른 모듈이 esign을 읽으면 메타만 받는다(산출물 읽기 계약)
    assert "esign" in registry.META_ONLY_ARTIFACTS


def test_literals_extended():
    assert "attendee" in get_args(ModuleScreen)
    assert "attendee_page" in get_args(c.JobKind)
    assert view_kind("attendee_page") == "attendee_page"
    assert "webapp" in get_args(c.RosterSource.model_fields["file_kind"].annotation)
    assert "webapp" in get_args(c.RosterImportPreview.model_fields["file_kind"].annotation)
    # 6단계가 '영수증·증빙'을 더했다(docs/stage6-design.md 1-4) — 5단계 두 값은 그대로
    assert {"서명부", "전자서명부"} <= set(get_args(c.RetainedItem.model_fields["kind"].annotation))
    new_kinds = {"웹 앱", "판", "동의", "국외 보관", "접수 기간", "정원", "시험 제출", "서명 대조", "서명 형식",
                 "서명 재사용", "응답 적음", "응답 형식", "QR 토큰"}
    assert new_kinds <= set(get_args(c.FindingKind))
    assert set(c.ATTENDEE_PAGE_INPUTS) == set(registry.ATTENDEE_PAGE_MODULES)
    # 행사 소개(info)는 응답 없는 종류(docs/event-page-design.md 부록 A)
    assert c.ATTENDEE_PAGE_KIND == {"recruit_page": "apply", "esign": "sign", "survey": "survey", "event_page": "info"}
    assert c.ACCESS_PARAM == {"apply": "a", "sign": "s", "kiosk": "k", "survey": "v", "info": "i"}
    assert c.RESPONSE_PAGE_KINDS == ("apply", "sign", "survey")


# ---- 일정(8장) ---------------------------------------------------------------------------

def _tasks():
    return {t.key: t for m in registry.all_modules() for t in m.schedule}


def test_stage5_schedule_tasks():
    t = _tasks()
    assert len(t) == 38   # 6단계 1개·7단계 2개·행사 소개 1개 포함(stage6·stage7·event-page-design 일정 장)
    s = t["recruit_page_setup"]
    assert s.offset_days == -26 and s.module == "recruit_page" and "포스터 QR" in s.note
    assert "recruit_page_setup" in t["promo"].depends_on                      # 알림만
    assert t["recruit_open"].title == "참석자 모집 시작" and "[접수 열기]" in t["recruit_open"].note
    assert t["recruit_close"].touches("recruit_page") and "구글 쪽 원본 삭제" in t["recruit_close"].note
    e = t["esign_prepare"]
    assert e.offset_days == -3 and e.module == "esign" and "〔서명 링크〕" in e.note
    assert "30분 전" in t["event_day"].note
    assert t["checkin_reflect"].touches("esign") and t["checkin_reflect"].human_only
    assert t["survey"].title == "만족도조사 열기·안내" and t["survey"].offset_days == 1
    sc = t["survey_close"]
    assert sc.offset_days == 8 and sc.module == "survey"
    w = t["webapp_purge_check"]
    assert w.offset_days == 9 and w.human_only and w.module is None
    assert set(w.depends_on) == {"recruit_close", "checkin_reflect", "survey_close"}
    assert w in registry.get("schedule").schedule


# ---- 설정·비밀값 --------------------------------------------------------------------------

def test_old_settings_json_reads_with_default_attendee_pages():
    old = {"events_root": None, "promo": {}}
    s = c.Settings.model_validate(old)
    ap = s.attendee_pages
    assert ap.webapp_url is None and ap.rate_per_min == 60 and ap.purge_trigger is True
    assert ap.esign_evidence_acks == [] and ap.privacy_ack is None
    again = c.Settings.model_validate_json(s.model_dump_json())
    assert again.attendee_pages == ap
    # 관리 열쇠는 설정 파일에 들어가지 않는다
    assert "key" not in json.dumps(s.model_dump(mode="json")["attendee_pages"]).lower()


def test_secret_name_webapp_prefix(mem_keyring):
    name = secret_store.webapp_key()
    assert name == "webapp:default" and secret_store.valid_name(name)
    assert not secret_store.valid_name("webapp:../x") and not secret_store.valid_name("gas:default")
    secret_store.set_secret(name, "k-test-not-real")
    assert secret_store.get_secret(name) == "k-test-not-real"
    secret_store.delete_secret(name)
    assert not secret_store.has_secret(name)
    assert mem_keyring.store == {}          # 가짜 저장소에만 썼다


def test_generic_secret_api_refuses_webapp_key(tmp_path, mem_keyring):
    from fastapi.testclient import TestClient

    from app import settings as settings_mod
    from app.main import HEADER, create_app
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    settings_mod.save(c.Settings(), cfg)
    app = create_app(config_dir=cfg, token="t-0123456789abcdef", port=8765, frontend_dist=cfg / "none")
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={HEADER: "t-0123456789abcdef"})
    r = client.put("/api/secrets/webapp:default", json={"value": "k-test-not-real"})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert mem_keyring.store == {}


# ---- 출석 반영 요청(1-3, R19) ----------------------------------------------------------------

def test_checkin_request_old_shape_reads():
    r = c.CheckinRequest.model_validate({"base_revision": 3, "checked_in": {"a_1": True}, "onsite": []})
    assert r.onsite_source == "paper" and r.onsite_rids == []


def test_checkin_request_esign_rids():
    onsite = [{"id": "a_x1", "name": "가상01"}, {"id": "a_x2", "name": "가상02"}]
    ok = c.CheckinRequest(base_revision=1, onsite=onsite, onsite_source="esign", onsite_rids=[RID, None])
    assert ok.onsite_rids == [RID, None]
    with pytest.raises(ValidationError):   # 길이 다름
        c.CheckinRequest(base_revision=1, onsite=onsite, onsite_source="esign", onsite_rids=[RID])
    with pytest.raises(ValidationError):   # 종이 출처에 접수 번호
        c.CheckinRequest(base_revision=1, onsite=onsite[:1], onsite_rids=[RID])


@pytest.mark.parametrize("bad", ["../" + "a" * 19, "a" * 20 + "/x", "a" * 20 + "\\x", "a" * 20 + ":x",
                                 "a" * 21, "a" * 23, "가" * 22])
def test_r19_rid_format_rejected_everywhere(tmp_path, bad):
    onsite = [{"id": "a_x1", "name": "가상01"}]
    with pytest.raises(ValidationError) as ei:
        c.CheckinRequest(base_revision=1, onsite=onsite, onsite_source="esign", onsite_rids=[bad])
    assert bad not in str(ei.value).split("input_value")[0]   # 메시지 본문에 값을 넣지 않는다
    with pytest.raises(ValidationError):
        _record(rid=bad)
    with pytest.raises(ValueError):
        privacy.esign_sig_path(tmp_path, bad)


def _record(**kw) -> c.EsignRecord:
    rid = kw.pop("rid", RID)
    base = dict(rid=rid, root=rid, access="shared", name="가상01", affiliation="가상기관1",
                signed_at=datetime(2026, 12, 4, 13, 50, tzinfo=KST), png_sha256="0" * 64,
                png_file=f"sig_{rid}.png", match="matched", attendee_id="a_1")
    base.update(kw)
    return c.EsignRecord(**base)


def test_esign_record_file_name_must_follow_rid(tmp_path):
    assert _record().png_file == f"sig_{RID}.png"
    with pytest.raises(ValidationError):
        _record(png_file="sig_other.png")
    with pytest.raises(ValidationError):
        _record(supersedes="../../etc")
    p = privacy.esign_sig_path(tmp_path, RID)
    assert p.parent == privacy.esign_dir(tmp_path) and p.name == f"sig_{RID}.png"


# ---- 모델 기본값·모양 -----------------------------------------------------------------------

def test_page_inputs_defaults_have_no_personal_fields():
    for mid, model in c.ATTENDEE_PAGE_INPUTS.items():
        inp = model()
        assert issubclass(model, c.PageCommon)
        assert inp.status == "draft" and inp.tokens == {} and inp.last_seq == 0 and inp.under14 is False
        dumped = inp.model_dump(mode="json")
        for f in ("name", "phone", "email", "car_plate", "attendees"):
            assert f not in dumped, (mid, f)
        assert model.model_validate_json(inp.model_dump_json()) == inp
    e = c.EsignInputs()
    assert e.shared_qr and not e.personal_links and e.kiosk_idle_sec == 120 and e.time_column
    with pytest.raises(ValidationError):
        c.EsignInputs(kiosk_idle_sec=30)
    with pytest.raises(ValidationError):
        c.RecruitPageInputs(questions=[c.RecruitQuestion(id=f"q{i}", label="가상", kind="short") for i in range(6)])
    assert c.SurveyInputs().groups == ["학생", "교직원", "기업", "기관", "기타"]


def test_view_and_summary_models():
    v = c.AttendeePageView(module="recruit_page", inputs={}, status="draft")
    assert v.links == {} and v.remote_count is None
    s = c.SurveySummary(computed_at=datetime(2026, 12, 12, tzinfo=KST), responses=0)
    assert s.score100_formula == "mean_over_5" and s.free_text_summary == ""
    w = c.WebappCheck(url_kind="none", key_saved=False, expected_version=1, expected_page_version=1)
    assert w.findings == []
    wl = c.WaitlistFile(entries=[c.WaitlistEntry(root=RID, wl_no=1, received_at=datetime(2026, 11, 20, tzinfo=KST),
                                                 values={"name": "가상01"})])
    assert c.WaitlistFile.model_validate_json(wl.model_dump_json()).entries[0].wl_no == 1
    assert privacy.waitlist_path(Path("/x")).as_posix().endswith("private/roster/waitlist.json")


def test_old_roster_and_deletion_records_read():
    src = c.RosterSource.model_validate({"id": "s1", "file_kind": "csv", "imported_at": "2026-11-01T10:00:00+09:00"})
    assert src.page_id is None and src.last_seq is None
    rec = c.DeletionRecord.model_validate({"at": "2026-11-01T10:00:00+09:00", "scopes": ["private/roster"]})
    assert rec.incomplete == [] and rec.remote_trigger is None and rec.remaining == {}
    item = c.RetainedItem.model_validate({"path": "signin/x.pdf", "basis": "b"})
    assert item.kind == "서명부"


def test_event_schema_version_unchanged():
    assert SCHEMA_VERSION == 2


# ---- 개인정보 범위·삭제(2-9) ------------------------------------------------------------------

def _seed_private(folder: Path) -> None:
    (privacy.esign_dir(folder)).mkdir(parents=True)
    recs = c.EsignRecordsFile(page_id=PAGE, records=[_record(), _record(rid=RID2, match="offlist", attendee_id=None)])
    privacy.esign_records_path(folder).write_text(recs.model_dump_json(), encoding="utf-8")
    privacy.esign_sig_path(folder, RID).write_bytes(b"\x89PNG-fake")
    privacy.survey_dir(folder).mkdir(parents=True)
    privacy.survey_responses_path(folder).write_text(json.dumps({"responses": [{"s1": 5}, {"s1": 4}]}),
                                                     encoding="utf-8")


def test_scopes_include_esign_survey_not_remote():
    assert pg.SCOPE_ESIGN in pg.ALL_SCOPES and pg.SCOPE_SURVEY in pg.ALL_SCOPES
    assert pg.SCOPE_REMOTE not in pg.ALL_SCOPES and pg.SCOPE_REMOTE not in pg.EXTRA_SCOPES
    with pytest.raises(pg.UnknownScope):
        pg.normalize_scopes([pg.SCOPE_REMOTE])
    assert pg.is_full(pg.ALL_SCOPES) and not pg.is_full([s for s in pg.ALL_SCOPES if s != pg.SCOPE_ESIGN])
    for s in (pg.SCOPE_ESIGN, pg.SCOPE_SURVEY, pg.SCOPE_REMOTE):
        assert pg.LABELS[s]


def test_items_and_full_purge_cover_esign_survey(tmp_path):
    _seed_private(tmp_path)
    items = {i.scope: i for i in pg.items(tmp_path)}
    assert items[pg.SCOPE_ESIGN].records == 2 and items[pg.SCOPE_ESIGN].files == 2
    assert items[pg.SCOPE_SURVEY].records == 2
    assert pg.SCOPE_OTHER not in items                 # 이름이 뭉개지지 않는다(_OWNED_TOP)
    out = pg.purge(tmp_path, pg.ALL_SCOPES, department="가상지원팀", now=datetime(2026, 12, 20, tzinfo=KST))
    assert out.counts[pg.SCOPE_ESIGN] == 2 and out.counts[pg.SCOPE_SURVEY] == 1
    assert pg.private_leftovers(tmp_path) == []
    rec = pg.read_records(tmp_path)[0]
    assert rec.scopes == pg.ALL_SCOPES and rec.incomplete == []
    assert "가상01" not in privacy.deletions_path(tmp_path).read_text(encoding="utf-8")


def test_purge_records_done_scopes_even_when_a_scope_fails(tmp_path, monkeypatch):
    _seed_private(tmp_path)
    real = pg._purge_one

    def boom(folder, scope, cleared, counts, now):
        if scope == pg.SCOPE_SURVEY:
            raise OSError("가짜 디스크 오류")
        return real(folder, scope, cleared, counts, now)

    monkeypatch.setattr(pg, "_purge_one", boom)
    with pytest.raises(OSError):
        pg.purge(tmp_path, pg.ALL_SCOPES, now=datetime(2026, 12, 20, tzinfo=KST))
    recs = pg.read_records(tmp_path)
    assert len(recs) == 1
    r = recs[0]
    done = pg.ALL_SCOPES[:pg.ALL_SCOPES.index(pg.SCOPE_SURVEY)]
    assert r.scopes == done and r.incomplete == [pg.SCOPE_SURVEY]
    assert not privacy.esign_dir(tmp_path).exists()          # 앞 범위는 실제로 지워졌다
    assert privacy.survey_dir(tmp_path).exists()


def test_purge_writes_nothing_when_failing_before_any_deletion(tmp_path):
    privacy.roster_dir(tmp_path).mkdir(parents=True)
    privacy.roster_path(tmp_path).write_text("{깨짐", encoding="utf-8")
    with pytest.raises(ValueError):
        pg.purge(tmp_path, [pg.SCOPE_CONTACT])
    assert pg.read_records(tmp_path) == []


def test_record_remote_is_separate(tmp_path):
    rec = pg.record_remote(tmp_path, {"apply": 3}, {"apply": 0}, trigger="confirm", department="가상지원팀",
                           now=datetime(2026, 11, 30, tzinfo=KST))
    assert rec.scopes == [pg.SCOPE_REMOTE] and rec.remote_trigger == "confirm" and rec.remaining == {"apply": 0}
    back = pg.read_records(tmp_path)[0]
    assert back == rec
    assert not pg.is_full(back.scopes)


# ---- 보존(질문 17) -----------------------------------------------------------------------

def test_retained_esign_kind_and_completed_on_default(tmp_path):
    base = privacy.retained_esign_dir(tmp_path, PAGE)
    base.mkdir(parents=True)
    (base / "evidence.pdf").write_bytes(b"%PDF-fake")
    sdir = privacy.retained_dir(tmp_path) / "signin"
    sdir.mkdir(parents=True)
    (sdir / "signin_x.pdf").write_bytes(b"%PDF-fake")
    out = tmp_path / "outputs" / "esign"
    out.mkdir(parents=True)
    ev = c.EsignEvidence(funding="가상사업", funding_kind="교비", purpose="evidence", completed_on=date(2027, 1, 10))
    (out / "inputs.json").write_text(c.EsignInputs(page_id=PAGE, evidence=ev).model_dump_json(), encoding="utf-8")
    items = {i.path: i for i in retention.list_retained(tmp_path)}
    e = items[f"esign/{PAGE}/evidence.pdf"]
    assert e.kind == "전자서명부" and e.completed_on == date(2027, 1, 10) and e.retain_until is not None
    s = items["signin/signin_x.pdf"]
    assert s.kind == "서명부" and s.completed_on is None        # 서명부 입력이 없으면 완결일 없음(그대로)
    assert "제53조의2" in retention.BASIS and "후보" in retention.BASIS
    with pytest.raises(ValueError):
        privacy.retained_esign_dir(tmp_path, "../x")


# ---- 산출물 읽기 계약(2-11) -----------------------------------------------------------------

def test_esign_artifact_summary_is_meta_only(tmp_path):
    _seed_private(tmp_path)
    out = tmp_path / "outputs" / "esign"
    out.mkdir(parents=True)
    ev = c.EsignEvidence(funding="가상사업", funding_kind="사업단", purpose="evidence")
    (out / "inputs.json").write_text(c.EsignInputs(page_id=PAGE, evidence=ev).model_dump_json(), encoding="utf-8")
    base = privacy.retained_esign_dir(tmp_path, PAGE)
    base.mkdir(parents=True)
    (base / "sigs.zip").write_bytes(b"PK-fake")
    s = attendee_esign.artifact_summary(tmp_path)
    assert s.page_id == PAGE and s.signed == 2 and s.matched == 1 and s.offlist == 1
    assert s.evidence is True and s.funding_kind == "사업단"
    assert s.files == [f"private/retained/esign/{PAGE}/sigs.zip"]
    assert s.records_sha256 and len(s.records_sha256) == 64
    dumped = s.model_dump_json()
    for leak in ("가상01", "가상기관1", "a_1", "PNG", RID):
        assert leak not in dumped


def test_esign_artifact_summary_empty_folder(tmp_path):
    s = attendee_esign.artifact_summary(tmp_path)
    assert s.signed == 0 and s.records_sha256 is None and s.files == [] and s.evidence is False


# ---- 명단 reader '.webapp.json'(2-7) ----------------------------------------------------------

def _webapp_doc(**kw) -> bytes:
    doc = dict(page_id=PAGE, columns=["성명", "소속", "참석여부"],
               rows=[["가상01", "가상기관1", "참석"], ["가상02", "가상기관2", "불참"]],
               row_ids=[RID, RID2], next_seq=7)
    doc.update(kw)
    return json.dumps(doc, ensure_ascii=False).encode("utf-8")


def test_reader_reads_validated_webapp_json():
    assert reader.file_kind(reader.WEBAPP_EXT) == "webapp"
    wb = reader.read(_webapp_doc(), reader.WEBAPP_EXT)
    assert wb.kind == "webapp" and wb.page_id == PAGE and wb.next_seq == 7 and wb.row_ids == [RID, RID2]
    _, grid = wb.grid(None)
    assert grid[0] == ["성명", "소속", "참석여부"] and grid[1][0] == "가상01"
    assert reader.column_key(0, wb.kind) == "1"


@pytest.mark.parametrize("bad", [
    b"{not json",
    _webapp_doc(page_id="../evil"),
    _webapp_doc(row_ids=["../" + "a" * 19, None]),
    _webapp_doc(rows=[["가상01"]]),
    _webapp_doc(format="other"),
])
def test_reader_rejects_bad_webapp_json_without_values(bad):
    with pytest.raises(reader.ImportFormatError) as ei:
        reader.read(bad, reader.WEBAPP_EXT)
    assert "가상01" not in str(ei.value)


def test_upload_path_refuses_webapp_kind(tmp_path):
    with pytest.raises(reader.ImportFormatError):
        importer.stage(tmp_path, "ev1", _webapp_doc(), reader.WEBAPP_EXT)
    iid = importer.stage(tmp_path, "ev1", _webapp_doc(), reader.WEBAPP_EXT, allow_webapp=True)
    raw, ext = importer.load_staged(tmp_path, "ev1", iid)
    assert ext == reader.WEBAPP_EXT
    parsed = importer.parse(raw, ext, None, None)
    assert parsed.workbook.kind == "webapp"
    assert [r.values.get("name") for r in parsed.rows] == ["가상01", "가상02"]
    # 모집 갈래가 row_ids를 이어 채운다(출처 행 키 w|root, docs/stage5-design.md 2-7)
    assert [r.source_row_id for r in parsed.rows] == [RID, RID2]


def test_roster_api_upload_rejects_webapp_json(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import settings as settings_mod
    from app.main import HEADER, create_app
    from app.roster import api as roster_api
    monkeypatch.setenv(registry.ENV_MODULES, "recruit_page")     # 5단계 모듈만 열어도 명단 API가 열린다
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(c.Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token="t-0123456789abcdef", port=8765, frontend_dist=cfg / "none")
    app.state.roster_staging_dir = tmp_path / "staging"
    app.include_router(roster_api.router)
    spa = [r for r in app.router.routes if getattr(r, "path", "") == "/{path:path}"]
    for r in spa:
        app.router.routes.remove(r)
        app.router.routes.append(r)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={HEADER: "t-0123456789abcdef"})
    ev = {"title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
          "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
          "venue": {"name": "가상관 101호", "kind": "강의실"}, "audience": {"description": "교직원", "capacity": 40}}
    eid = client.post("/api/events", json=ev).json()["event"]["id"]
    r = client.post(f"/api/events/{eid}/roster/imports",
                    files={"file": ("x.webapp.json", _webapp_doc(), "application/json")})
    assert r.status_code == 422 and r.json()["code"] == "import_format"
    # pull 경로(allow_webapp)로 둔 것은 3단계 미리보기·확정이 같은 import id로 돈다
    iid = importer.stage(tmp_path / "staging", eid, _webapp_doc(), reader.WEBAPP_EXT, allow_webapp=True)
    parsed = importer.parse(_webapp_doc(), reader.WEBAPP_EXT, None, None)
    mapping = parsed.mapping.model_dump(mode="json")
    p = client.post(f"/api/events/{eid}/roster/imports/{iid}/preview", json=mapping)
    assert p.status_code == 200, p.text
    assert p.json()["file_kind"] == "webapp" and p.json()["row_count"] == 2
    assert p.json()["contact_changed"] == 0 and p.json()["waitlist"] == 0
    cm = client.post(f"/api/events/{eid}/roster/imports/{iid}/commit",
                     json={"mapping": mapping, "base_revision": 0, "source_label": "모집 페이지"})
    assert cm.status_code == 200, cm.text
    src = cm.json()["sources"][-1]
    assert src["file_kind"] == "webapp" and len(cm.json()["attendees"]) == 2
