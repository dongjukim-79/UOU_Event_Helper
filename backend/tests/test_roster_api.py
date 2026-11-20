"""명단 API 통합 시험(docs/stage3-design.md 7-2 명단 부분, 2-2 최소 저장, 2-7, 2-10).

라우터는 main.py에 아직 등록하지 않았으므로(통합 갈래) 시험 앱에 직접 붙인다. 앱 캐시(staging)는 tmp 안.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import os
import time
from datetime import date
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import privacy
from app import settings as settings_mod
from app.contracts import Settings
from app.main import HEADER, create_app
from app.roster import api as roster_api
from app.roster import importer

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
FIX = Path(__file__).parent / "fixtures" / "roster"

EVENT = {
    "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
}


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
def open_modules(monkeypatch):
    # 명단·개인정보 API는 3단계 명단 모듈이 열려야 쓴다(registry.require_enabled('@roster'))
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "roster")


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


class Ctx:
    def __init__(self, client: TestClient, root: Path, staging: Path, cfg: Path):
        self.client, self.root, self.staging, self.cfg = client, root, staging, cfg

    def folder(self, eid: str) -> Path:
        name = self.client.get(f"/api/events/{eid}").json()["folder"]
        return self.root / name

    def upload(self, eid: str, name: str, data: bytes | None = None):
        f = FIX / name
        return self.client.post(f"/api/events/{eid}/roster/imports",
                                files={"file": (name, data if data is not None else f.read_bytes(),
                                                "application/octet-stream")})


@pytest.fixture
def ctx(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    staging = tmp_path / "cache" / "roster_staging"
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 11, 2)
    app.state.roster_staging_dir = staging
    app.include_router(roster_api.router)
    spa = [r for r in app.router.routes if getattr(r, "path", "") == "/{path:path}"]
    for r in spa:
        app.router.routes.remove(r)
        app.router.routes.append(r)
    return Ctx(TestClient(app, base_url=BASE, headers={HEADER: TOKEN}), root, staging, cfg)


@pytest.fixture
def eid(ctx):
    r = ctx.client.post("/api/events", json=EVENT)
    assert r.status_code == 201
    return r.json()["event"]["id"]


def _files_under(p: Path) -> list[Path]:
    return [x for x in p.rglob("*") if x.is_file()] if p.exists() else []


def _import(ctx, eid, name="googleform.xlsx", **commit):
    pv = ctx.upload(eid, name)
    assert pv.status_code == 200, pv.text
    pv = pv.json()
    body = {"mapping": pv["mapping"], "base_revision": ctx.client.get(f"/api/events/{eid}/roster").json()["revision"],
            **commit}
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit", json=body)
    assert r.status_code == 200, r.text
    return pv, r.json()


# ---- 비어 있는 명단 --------------------------------------------------------------------

def test_empty_roster(ctx, eid):
    r = ctx.client.get(f"/api/events/{eid}/roster")
    assert r.status_code == 200
    d = r.json()
    assert d["revision"] == 0 and d["attendees"] == [] and d["counts"] == {"전체": 0}
    assert d["shared_folder_warning"] is False
    assert not privacy.roster_path(ctx.folder(eid)).exists()


# ---- 가져오기 흐름 ---------------------------------------------------------------------

def test_upload_preview_commit_flow_and_minimal_storage(ctx, eid):
    folder = ctx.folder(eid)
    before = set(_files_under(folder))
    pv = ctx.upload(eid, "googleform.xlsx")
    assert pv.status_code == 200, pv.text
    pv = pv.json()
    assert pv["file_kind"] == "xlsx" and pv["row_count"] == 8 and pv["merge"]["added"] == 8
    assert pv["merge"]["duplicate_groups"] == 1
    # 원본 사본은 행사 폴더 밖 앱 캐시에만 — 행사 폴더에는 원본 꼴 파일이 생기지 않는다
    staged = _files_under(ctx.staging)
    assert any(p.suffix == ".bin" for p in staged)
    new_in_event = set(_files_under(folder)) - before
    assert all(p.suffix not in (".xlsx", ".csv", ".bin") for p in new_in_event)
    side = next(p for p in staged if p.suffix == ".json").read_text(encoding="utf-8")
    assert "googleform" not in side                                       # 파일 이름을 남기지 않는다

    body = {"mapping": pv["mapping"], "base_revision": 0, "source_label": "가상 구글폼", "purpose": "명패"}
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit", json=body)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["revision"] == 1 and len(view["attendees"]) == 8
    assert view["counts"]["전체"] == 8 and view["counts"]["참석자"] == 8
    assert _files_under(ctx.staging) == []                               # 확정하면 사본을 지운다
    saved = privacy.roster_path(folder).read_text(encoding="utf-8")
    assert "googleform" not in saved and "user05@example.com" not in saved   # 연락 미동의 값 없음
    assert view["sources"][0]["label"] == "가상 구글폼"
    # 대응을 기억(값 없음)
    mem = (ctx.cfg / "roster_mappings.json").read_text(encoding="utf-8")
    assert "가상0" not in mem and "010-" not in mem
    # 일정 '모집 마감·명단 정리'가 진행 중
    tasks = {t["key"]: t["status"] for t in ctx.client.get(f"/api/events/{eid}/schedule").json()["tasks"]}
    assert tasks["recruit_close"] == "진행 중"
    # 다시 올리면 기억한 대응
    pv2 = ctx.upload(eid, "gf_cp949.csv").json()
    assert pv2["mapping_remembered"] is True and pv2["merge"]["added"] == 0 and pv2["merge"]["unchanged"] == 8


def test_sensitive_columns_not_saved_even_if_mapped(ctx, eid):
    pv = ctx.upload(eid, "sensitive.xlsx").json()
    keys = {c["label"]: c["key"] for c in pv["columns"]}
    assert {c["label"]: c["value_drop"] for c in pv["columns"]}["식별번호"] == "주민등록번호 형태"
    mapping = pv["mapping"]
    mapping["columns"][keys["식별번호"]] = "note"
    mapping["columns"][keys["ID"]] = "note"
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit",
                        json={"mapping": mapping, "base_revision": 0})
    assert r.status_code == 200, r.text
    saved = privacy.roster_path(ctx.folder(eid)).read_text(encoding="utf-8")
    assert "900101-1234567" not in saved and "123-456-789012" not in saved


def test_preview_with_changed_mapping_and_header_row(ctx, eid):
    pv = ctx.upload(eid, "manual.xlsx").json()
    assert pv["mapping"]["header_row"] == 4 and pv["mapping"]["header_rows"] == 2
    m = dict(pv["mapping"], columns={}, header_row=4, header_rows=1)       # 머리 1줄로 바꿔 다시 추정
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/preview", json=m)
    assert r.status_code == 200
    labels = [c["label"] for c in r.json()["columns"]]
    assert "성 명" in labels and "인적사항 성 명" not in labels
    m2 = dict(pv["mapping"], default_category="내빈")
    r2 = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/preview", json=m2).json()
    assert r2["mapping"]["default_category"] == "내빈" and r2["merge"]["added"] == 6


def test_upload_errors(ctx, eid):
    r = ctx.upload(eid, "old.xls", data=b"\xd0\xcf\x11\xe0junk")
    assert r.status_code == 422 and r.json()["code"] == "import_format" and ".xlsx" in r.json()["error"]
    r = ctx.upload(eid, "broken.xlsx", data=b"not a zip")
    assert r.status_code == 422 and r.json()["code"] == "import_format"
    assert _files_under(ctx.staging) == []                                # 읽지 못한 파일은 남지 않는다
    big = b"a" * (10 * 1024 * 1024 + 1)
    r = ctx.upload(eid, "big.csv", data=big)
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/i_0000000000000000/preview",
                        json={"fingerprint": ""})
    assert r.status_code == 404
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/i_..x/preview", json={"fingerprint": ""})
    assert r.status_code == 404


def test_cancel_import_removes_copy_and_other_event_cannot_use_it(ctx, eid):
    other = ctx.client.post("/api/events", json={**EVENT, "title": "가상 다른 행사"}).json()["event"]["id"]
    pv = ctx.upload(eid, "googleform.xlsx").json()
    r = ctx.client.post(f"/api/events/{other}/roster/imports/{pv['import_id']}/preview", json=pv["mapping"])
    assert r.status_code == 404
    assert ctx.client.delete(f"/api/events/{other}/roster/imports/{pv['import_id']}").status_code == 404
    assert ctx.client.delete(f"/api/events/{eid}/roster/imports/{pv['import_id']}").status_code == 204
    assert _files_under(ctx.staging) == []


def test_staging_older_than_24h_removed_on_startup(ctx, eid):
    pv = ctx.upload(eid, "googleform.xlsx").json()
    old = time.time() - 25 * 3600
    for p in _files_under(ctx.staging):
        os.utime(p, (old, old))
    fresh = ctx.upload(eid, "manual.xlsx").json()                         # 올릴 때도 지난 것을 지운다
    names = {p.stem for p in _files_under(ctx.staging)}
    assert pv["import_id"] not in names and fresh["import_id"] in names
    for p in _files_under(ctx.staging):
        os.utime(p, (old, old))
    app = ctx.client.app
    assert roster_api.startup_cleanup(app) == 1 and _files_under(ctx.staging) == []
    assert importer.staging_root(None).name == "roster_staging"


def test_commit_conflict_and_validation(ctx, eid):
    _import(ctx, eid)
    pv = ctx.upload(eid, "manual.xlsx").json()
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit",
                        json={"mapping": pv["mapping"], "base_revision": 0})
    assert r.status_code == 409 and r.json()["code"] == "roster_conflict"
    no_name = dict(pv["mapping"], columns={k: ("버림" if v == "name" else v) for k, v in pv["mapping"]["columns"].items()})
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit",
                        json={"mapping": no_name, "base_revision": 1})
    assert r.status_code == 422
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit",
                        json={"mapping": pv["mapping"], "base_revision": 1, "keep_unconsented": True})
    assert r.status_code == 422 and "근거" in r.json()["error"]


# ---- 화면 저장 -------------------------------------------------------------------------

def test_put_roster_edits_tombstone_and_conflict(ctx, eid):
    _, view = _import(ctx, eid)
    people = view["attendees"]
    people[0]["position"] = "가상 직위"
    gone = people.pop(1)
    people.append({"id": "", "name": "가 상 99", "phone": "01000000099"})
    r = ctx.client.put(f"/api/events/{eid}/roster", json={"base_revision": 1, "attendees": people})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["revision"] == 2
    assert "position" in d["attendees"][0]["edited"]
    assert any(a["name"] == "가상99" and a["phone"] == "010-0000-0099" for a in d["attendees"])
    saved = privacy.roster_path(ctx.folder(eid)).read_text(encoding="utf-8")
    assert gone["name"] not in saved                                      # 묘비에는 값이 없다
    r = ctx.client.put(f"/api/events/{eid}/roster", json={"base_revision": 1, "attendees": people})
    assert r.status_code == 409 and r.json()["code"] == "roster_conflict"
    # 지운 사람은 다시 가져와도 기본 제외
    pv = ctx.upload(eid, "googleform.xlsx").json()
    assert len(pv["merge"]["removed_again"]) == 1 and pv["merge"]["added"] == 0


def test_view_findings_have_no_values(ctx, eid):
    _, view = _import(ctx, eid)
    kinds = {f["kind"] for f in view["findings"]}
    assert "중복 후보" in kinds                                            # 가상04·가상08 같은 차량번호
    for f in view["findings"]:
        assert "가상0" not in f["message"] and "12가3456" not in f["message"]


# ---- 시나리오 내빈(2-7) ---------------------------------------------------------------

def test_to_scenario_fills_inputs_and_names_keeps_numbers(ctx, eid):
    pv = ctx.upload(eid, "googleform.xlsx").json()
    pv["mapping"]["default_category"] = "내빈"
    r = ctx.client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit",
                        json={"mapping": pv["mapping"], "base_revision": 0})
    assert r.status_code == 200
    r = ctx.client.post(f"/api/events/{eid}/roster/to-scenario")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["module_id"] == "scenario"
    guests = doc["inputs"]["guests"]
    assert len(guests) == 8 and {g["group"] for g in guests} == {"본교", "외부"}
    names = ctx.client.get(f"/api/events/{eid}/private/names").json()
    assert sorted(names["guests"].values()) == sorted(f"가상0{i}" for i in range(1, 9))
    assert all("가상0" not in str(g) for g in guests)                      # 입력에는 이름이 없다
    roster = ctx.client.get(f"/api/events/{eid}/roster").json()
    nos = {a["name"]: a["guest_no"] for a in roster["attendees"]}
    assert all(nos.values())
    # role을 정하고 다시 보내도 번호·role 유지
    inputs = doc["inputs"]
    inputs["guests"][0]["role"] = "축사"
    assert ctx.client.put(f"/api/events/{eid}/docs/scenario/inputs", json=inputs).status_code == 200
    doc2 = ctx.client.post(f"/api/events/{eid}/roster/to-scenario").json()
    assert doc2["inputs"]["guests"][0]["role"] == "축사"
    nos2 = {a["name"]: a["guest_no"] for a in ctx.client.get(f"/api/events/{eid}/roster").json()["attendees"]}
    assert nos2 == nos


# ---- 당일 출석 반영(2-10) -------------------------------------------------------------

def test_checkin_and_onsite_and_press_attendance(ctx, eid):
    _, view = _import(ctx, eid)
    ids = [a["id"] for a in view["attendees"]]
    body = {"base_revision": view["revision"], "checked_in": {ids[0]: True, ids[1]: True, ids[2]: False},
            "onsite": [{"id": "", "name": "가상 50", "affiliation": "현장 기관"}]}
    r = ctx.client.post(f"/api/events/{eid}/roster/checkin", json=body)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["counts"]["출석"] == 3 and d["counts"]["당일 불참"] == 1
    onsite = next(a for a in d["attendees"] if a["name"] == "가상50")
    assert onsite["checked_in"] is True and onsite["category"] == "참석자"
    src = next(s for s in d["sources"] if s["id"] == onsite["sources"][0])
    assert src["label"] == "현장 서명부" and src["file_kind"] == "manual"
    press = ctx.client.get(f"/api/events/{eid}/docs/press").json()["inputs"]
    assert press["actual_attendance"] == 3
    # 이미 적힌 값은 덮지 않는다
    body2 = {"base_revision": d["revision"], "checked_in": {ids[3]: True}}
    ctx.client.post(f"/api/events/{eid}/roster/checkin", json=body2)
    assert ctx.client.get(f"/api/events/{eid}/docs/press").json()["inputs"]["actual_attendance"] == 3
    # 모르는 id·옛 revision
    r = ctx.client.post(f"/api/events/{eid}/roster/checkin", json={"base_revision": d["revision"] + 1,
                                                                  "checked_in": {"a_none": True}})
    assert r.status_code == 422
    r = ctx.client.post(f"/api/events/{eid}/roster/checkin", json={"base_revision": 0, "checked_in": {}})
    assert r.status_code == 409
