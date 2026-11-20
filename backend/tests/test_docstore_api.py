"""문서 API(저장소 부분) 시험. 라우터는 main.py에 아직 등록하지 않았으므로 시험 앱에 직접 붙인다."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import Settings
from app.docs import api as docs_api
from app.docs import store as ds
from app.main import HEADER, create_app

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"

EVENT = {
    "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
}


class MemoryKeyring(KeyringBackend):
    """실제 키체인에 닿지 않게."""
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
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


def _app(cfg: Path):
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 11, 2)
    app.include_router(docs_api.router)
    # 통합 단계처럼 SPA 라우트(모든 GET을 받음)보다 앞에 오게 옮긴다
    spa = [r for r in app.router.routes if getattr(r, "path", "") == "/{path:path}"]
    for r in spa:
        app.router.routes.remove(r)
        app.router.routes.append(r)
    return app


@pytest.fixture
def client(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    return TestClient(_app(cfg), base_url=BASE, headers={HEADER: TOKEN})


@pytest.fixture
def eid(client):
    r = client.post("/api/events", json=EVENT)
    assert r.status_code == 201
    return r.json()["event"]["id"]


def test_get_empty_doc(client, eid):
    r = client.get(f"/api/events/{eid}/docs/plan")
    assert r.status_code == 200
    d = r.json()
    assert d["markdown"] == "" and d["sha256"] == "" and not d["user_edited"]
    assert d["missing_requires"] == [] and d["inputs"]["extra_sections"] == []
    assert d["running_job"] is None and d["generations"] == []


def test_unknown_module_and_part(client, eid):
    assert client.get(f"/api/events/{eid}/docs/schedule").json()["code"] == "not_found"
    assert client.get(f"/api/events/{eid}/docs/nope").status_code == 404
    assert client.get(f"/api/events/{eid}/docs/press?part=approval_body").status_code == 404
    assert client.get("/api/events/e_없음/docs/plan").json()["code"] == "not_found"


def test_put_doc_create_conflict_and_schedule(client, eid):
    r = client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "# 가상 공유회 계획(안)\n", "base_sha256": ""})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["markdown"] == "# 가상 공유회 계획(안)\n" and d["sha256"] and d["user_edited"]
    assert isinstance(d["findings"], list)
    # 처음 만들면 연결 일정 업무가 '진행 중'
    tasks = {t["key"]: t["status"] for t in client.get(f"/api/events/{eid}/schedule").json()["tasks"]}
    assert tasks["plan_draft"] == "진행 중"
    # 옛 해시로 저장 → 409 doc_conflict
    r2 = client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "덮어쓰기", "base_sha256": ""})
    assert r2.status_code == 409 and r2.json()["code"] == "doc_conflict"
    r3 = client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "# 둘째\n", "base_sha256": d["sha256"]})
    assert r3.status_code == 200 and r3.json()["markdown"] == "# 둘째\n"


def test_approval_body_part(client, eid):
    r = client.put(f"/api/events/{eid}/docs/plan?part=approval_body",
                   json={"markdown": "수신  내부결재\n", "base_sha256": ""})
    assert r.status_code == 200 and r.json()["markdown"] == "수신  내부결재\n"
    assert client.get(f"/api/events/{eid}/docs/plan").json()["markdown"] == ""


def test_put_inputs(client, eid):
    r = client.put(f"/api/events/{eid}/docs/press/inputs", json={"mode": "사후", "actual_attendance": 38})
    assert r.status_code == 200 and r.json()["inputs"]["mode"] == "사후"
    bad = client.put(f"/api/events/{eid}/docs/press/inputs", json={"mode": "중간"})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid"


def test_generation_adopt_dismiss(client, eid, tmp_path):
    root = tmp_path / "events"
    folder = next(p for p in root.iterdir() if p.is_dir())
    store = ds.EventStore(root)
    event, _ = store.get(eid)
    g1 = ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 생성 1\n")).generation
    d = client.get(f"/api/events/{eid}/docs/plan").json()
    client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "# 고침\n", "base_sha256": d["sha256"]})
    g2 = ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 생성 2\n")).generation
    d = client.get(f"/api/events/{eid}/docs/plan").json()
    assert d["has_newer_generation"] and d["user_edited"] and d["markdown"] == "# 고침\n"
    assert client.get(f"/api/events/{eid}/docs/plan/generations/{g2.id}").json()["markdown"] == "# 생성 2\n"
    # 버리기
    d2 = client.post(f"/api/events/{eid}/docs/plan/dismiss/{g2.id}").json()
    assert not d2["has_newer_generation"]
    # 채택(해시 충돌 → 409, 맞으면 바뀜)
    bad = client.post(f"/api/events/{eid}/docs/plan/adopt/{g2.id}", json={"base_sha256": "x"})
    assert bad.status_code == 409 and bad.json()["code"] == "doc_conflict"
    ok = client.post(f"/api/events/{eid}/docs/plan/adopt/{g2.id}", json={"base_sha256": d["sha256"]}).json()
    assert ok["markdown"] == "# 생성 2\n" and not ok["user_edited"]
    assert any(g["id"].startswith("u_") for g in ok["generations"])
    assert client.post(f"/api/events/{eid}/docs/plan/adopt/g_없음").status_code == 404
    assert g1.id in {g["id"] for g in ok["generations"]}


def test_running_job_hook(client, eid):
    from app.contracts import JobView
    client.app.state.doc_job_lookup = lambda e, m: JobView(id="j1", event_id=e, module_id=m, state="queued")
    d = client.get(f"/api/events/{eid}/docs/plan").json()
    assert d["running_job"]["id"] == "j1"


def test_files_route_blocks_traversal(client, eid, tmp_path):
    folder = next(p for p in (tmp_path / "events").iterdir() if p.is_dir())
    out = folder / "outputs/plan/exports"
    out.mkdir(parents=True)
    (out / "a.txt").write_text("평문", encoding="utf-8")
    (folder / "event_secret.txt").write_text("밖", encoding="utf-8")
    r = client.get(f"/api/events/{eid}/docs/plan/files/a.txt")
    assert r.status_code == 200 and r.content.decode() == "평문"
    assert client.get(f"/api/events/{eid}/docs/plan/files/..%2F..%2F..%2Fevent_secret.txt").status_code == 404
    assert client.get(f"/api/events/{eid}/docs/plan/files/없음.pdf").status_code == 404


def test_private_names_roundtrip(client, eid, tmp_path):
    assert client.get(f"/api/events/{eid}/private/names").json() == {"guests": {}, "mc": "", "mask": []}
    body = {"guests": {"1": "김가상", "2": "이가상"}, "mc": "박가상", "mask": ["최가상"]}
    r = client.put(f"/api/events/{eid}/private/names", json=body)
    assert r.status_code == 200 and r.json()["guests"]["1"] == "김가상"
    assert client.get(f"/api/events/{eid}/private/names").json() == body
    folder = next(p for p in (tmp_path / "events").iterdir() if p.is_dir())
    assert (folder / "private/names.json").is_file()


def test_artifacts_list_shows_doc(client, eid):
    client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "# 가상\n", "base_sha256": ""})
    arts = client.get(f"/api/events/{eid}/artifacts").json()
    assert arts[0]["module_id"] == "plan" and arts[0]["user_edited"] is True
    assert "finding_counts" in arts[0]


def test_put_doc_succeeds_when_schedule_broken(client, eid, tmp_path):
    """일정 올리기(부수 효과)가 실패해도 저장 응답은 성공이고, 받은 해시로 다음 저장이 된다."""
    folder = next(p for p in (tmp_path / "events").iterdir() if p.is_dir())
    (folder / "schedule.json").write_text("{깨진 파일", encoding="utf-8")
    r = client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "# 첫 저장\n", "base_sha256": ""})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["markdown"] == "# 첫 저장\n" and (folder / "outputs/plan/document.md").is_file()
    r2 = client.put(f"/api/events/{eid}/docs/plan", json={"markdown": "# 둘째\n", "base_sha256": d["sha256"]})
    assert r2.status_code == 200


def test_adopt_base_sha_conflict(client, eid, tmp_path):
    root = tmp_path / "events"
    folder = next(p for p in root.iterdir() if p.is_dir())
    event, _ = ds.EventStore(root).get(eid)
    g1 = ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 생성 1\n")).generation
    stale_sha = client.get(f"/api/events/{eid}/docs/plan").json()["sha256"]
    (folder / "outputs/plan/document.md").write_text("# 다른 PC에서 고침\n", encoding="utf-8")
    bad = client.post(f"/api/events/{eid}/docs/plan/adopt/{g1.id}", json={"base_sha256": stale_sha})
    assert bad.status_code == 409 and bad.json()["code"] == "doc_conflict"
    assert (folder / "outputs/plan/document.md").read_text(encoding="utf-8") == "# 다른 PC에서 고침\n"
