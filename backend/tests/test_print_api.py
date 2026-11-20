"""인쇄·자리배치 API 시험(docs/stage3-design.md 7-2). 라우터는 main.py에 아직 등록하지 않았으므로 시험 앱에 붙인다.

작업은 httpx.AsyncClient + ASGITransport로 같은 루프에서 돌고 JobManager.drain()으로 기다린다.
실제 PDF는 test_print.py가 보므로 여기서는 run_print를 가짜로 바꾼 경우와, 브라우저가 있을 때 한 번만 실제로 돈다.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import Settings
from app.exporter.pdf import find_browser
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.printing import api as print_api
from app.printing import fonts
from app.printing import store as pst
from app.printing.service import PrintOutcome
from app.seating import api as seating_api
from print_support import EVENT, sample_people, write_roster


def texts(view: dict) -> list[str]:
    """PrintView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in view["changes"]["items"]]

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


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
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def open_modules(monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "nameplate,signin_paper,seating")


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 20)
    before = list(a.router.routes)
    a.include_router(print_api.router)
    a.include_router(seating_api.router)
    added = a.router.routes[len(before):]
    a.router.routes[:] = added + before
    a.state.events_root = root
    return a


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app) -> tuple[str, Path]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = next(p for p in app.state.events_root.iterdir() if p.is_dir())
    write_roster(folder, sample_people(), revision=2)
    return eid, folder


async def test_module_flag_closes_routes(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    r = await client.get(f"/api/events/{eid}/print/nameplate")
    assert r.status_code == 404
    assert (await client.get(f"/api/events/{eid}/seating")).status_code == 404
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "nameplate,signin_paper,seating")
    assert (await client.get(f"/api/events/{eid}/print/plan")).status_code == 404     # 인쇄 모듈 아님


async def test_inputs_get_put_keeps_app_fields(client, app):
    eid, folder = await _event(client, app)
    r = await client.get(f"/api/events/{eid}/print/nameplate/inputs")
    assert r.status_code == 200 and r.json()["layout"] == "a4_tri_portrait" and r.json()["blanks"] == 2
    pst.write_inputs(folder, "nameplate", pst.read_inputs(folder, "nameplate").model_copy(update={"font_sha256": "f" * 64}))
    r = await client.put(f"/api/events/{eid}/print/nameplate/inputs",
                         json={"layout": "a4_tent", "blanks": 4, "font_sha256": None})
    assert r.status_code == 200 and r.json()["font_sha256"] == "f" * 64 and r.json()["layout"] == "a4_tent"
    r = await client.put(f"/api/events/{eid}/print/nameplate/inputs?reset_font=1", json={"layout": "a4_tent"})
    assert r.json()["font_sha256"] is None
    r = await client.put(f"/api/events/{eid}/print/nameplate/inputs", json={"blanks": 99})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert (await client.get(f"/api/events/{eid}/print/seating/inputs")).status_code == 404


async def test_print_job_fake_and_view(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    calls = []

    def fake(event, folder_, module_id, req, settings, **kw):
        calls.append((module_id, req.only_ids))
        d = pst.files_dir(folder_, module_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "명패_2026-12-04_01.pdf").write_bytes(b"%PDF-1.4 fake")
        return PrintOutcome(module_id, files=["명패_2026-12-04_01.pdf"])
    monkeypatch.setattr(print_api, "run_print", fake)
    r = await client.post(f"/api/events/{eid}/print/nameplate", json={})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "print" and job["state"] in ("queued", "exporting")
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done" and done["kind"] == "print"
    assert calls == [("nameplate", None)]
    view = (await client.get(f"/api/events/{eid}/print/nameplate")).json()
    assert view["files"] == ["명패_2026-12-04_01.pdf"] and view["running_job"] is None
    assert any(f["kind"] == "명패 누락" for f in view["findings"])          # 출력 기록이 없으므로
    # 일정 '명패·자리배치·서명부 출력'이 진행 중
    tasks = {t["key"]: t["status"] for t in (await client.get(f"/api/events/{eid}/schedule")).json()["tasks"]}
    assert tasks["print_materials"] == "진행 중"
    # 파일 받기: inline PDF, 경로 탈출 차단
    r = await client.get(f"/api/events/{eid}/print/nameplate/files/명패_2026-12-04_01.pdf?inline=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")
    r = await client.get(f"/api/events/{eid}/print/nameplate/files/..%2F..%2Froster%2Froster.json")
    assert r.status_code == 404
    # 한 장 다시 뽑기는 명패만
    r = await client.post(f"/api/events/{eid}/print/signin_paper", json={"only_ids": ["a_test00000001"]})
    assert r.status_code == 422


async def test_print_job_failure_message(client, app, monkeypatch):
    eid, _ = await _event(client, app)

    def fail(*a, **k):
        from app.printing.html_pdf import PrintError
        raise PrintError("글꼴을 불러오지 못했습니다: 시험")
    monkeypatch.setattr(print_api, "run_print", fail)
    job = (await client.post(f"/api/events/{eid}/print/signin_paper", json={})).json()
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "failed" and "글꼴" in done["error"]


async def test_evidence_upload_scan_only(client, app):
    eid, folder = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/print/signin_paper/evidence", data={"funding": ""})
    assert r.status_code == 422
    r = await client.post(f"/api/events/{eid}/print/signin_paper/evidence",
                          data={"funding": "가상 사업"})
    assert r.status_code == 200
    assert any(f["kind"] == "증빙" for f in r.json()["findings"])                # 스캔본 없음
    r = await client.post(f"/api/events/{eid}/print/signin_paper/evidence",
                          data={"funding": "가상 사업", "completed_on": "2026-12-20"},
                          files={"file": ("가상01_서명.pdf", b"%PDF-1.4 scan", "application/pdf")})
    assert r.status_code == 200, r.text
    assert not any(f["kind"] == "증빙" for f in r.json()["findings"])
    inputs = pst.read_inputs(folder, "signin_paper")
    ev = inputs.evidence
    assert len(ev.scan_files) == 1 and ev.retain_until == date(2032, 3, 1)
    kept = [p.name for p in (folder / "private" / "retained" / "signin").iterdir()]
    assert kept == [ev.scan_files[0].split("/", 1)[1]] and kept[0].endswith(".pdf")
    assert "가상" not in kept[0]                                                # 원래 파일 이름(사람 이름) 안 씀
    r = await client.post(f"/api/events/{eid}/print/signin_paper/evidence",
                          data={"funding": "가상 사업"}, files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 422
    # 입력 PUT은 증빙을 지우지 못한다
    r = await client.put(f"/api/events/{eid}/print/signin_paper/inputs", json={"blank_rows": 3, "evidence": None})
    assert r.json()["evidence"]["scan_files"] == ev.scan_files


async def test_seating_api_flow(client, app):
    eid, folder = await _event(client, app)
    plan = (await client.get(f"/api/events/{eid}/seating")).json()
    assert plan["revision"] == 0 and plan["seats"] == []
    r = await client.post(f"/api/events/{eid}/seating/template", json={"kind": "theater"})
    assert r.status_code == 422
    tmpl = (await client.post(f"/api/events/{eid}/seating/template", json={"kind": "stage", "per_row": 7})).json()
    saved = (await client.put(f"/api/events/{eid}/seating", json=tmpl)).json()
    assert saved["revision"] == 1 and len(saved["seats"]) == 7
    r = await client.put(f"/api/events/{eid}/seating", json=tmpl)              # 옛 revision
    assert r.status_code == 409 and r.json()["code"] == "roster_conflict"
    sug = (await client.post(f"/api/events/{eid}/seating/suggest", json={"mode": "keep_pinned"})).json()
    assert len(sug["assignments"]) == 6
    assert (await client.get(f"/api/events/{eid}/seating")).json()["assignments"] == {}   # 제안은 저장 안 함
    saved = (await client.put(f"/api/events/{eid}/seating", json=sug)).json()
    svg = await client.get(f"/api/events/{eid}/seating/svg?names=0")
    assert svg.headers["content-type"].startswith("image/svg+xml") and "가상01" not in svg.text
    view = (await client.get(f"/api/events/{eid}/print/seating")).json()
    assert not any(f["kind"] in ("좌석 부족", "좌석 미배정") for f in view["findings"])
    r = await client.post(f"/api/events/{eid}/seating/confirm",
                          json={"base_revision": saved["revision"], "roster_revision": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["changed_seats"])[:2] == ["단상-1", "단상-2"] and body["roster"]["revision"] == 3
    seats = {a["id"]: a["seat"] for a in body["roster"]["attendees"]}
    assert seats["a_test00000001"] == "단상-1"
    r = await client.post(f"/api/events/{eid}/seating/confirm", json={"base_revision": saved["revision"]})
    assert r.status_code == 409                                                # 확정이 revision을 올림


async def test_real_print_through_api(client, app):
    b = find_browser()
    if not b.ok:
        pytest.skip("PDF 인쇄 브라우저 없음")
    try:
        fonts.resolve(Settings())
    except fonts.FontNotFound as e:
        pytest.skip(str(e))
    app.state.print_browser = b
    eid, folder = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/print/nameplate", json={"blanks": 0})
    await manager_for(app).drain(timeout=60)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done
    view = (await client.get(f"/api/events/{eid}/print/nameplate")).json()
    assert set(view["files"]) == {"명패_2026-12-04_01.pdf", "명패_대조표.pdf"}
    assert view["roster_revision"] == 2 and view["last_export"]
    assert not any(f["kind"] == "명패 누락" for f in view["findings"])
    assert texts(view) == []
    # 연락처만 바뀌면 명패는 그대로, 직위가 바뀌면 '명단 바뀜(1명 직위)'
    people = sample_people()
    people[0].phone = "010-0000-0001"
    write_roster(folder, people, revision=3)
    assert texts((await client.get(f"/api/events/{eid}/print/nameplate")).json()) == []
    people[0].position = "명예총장"
    write_roster(folder, people, revision=4)
    view = (await client.get(f"/api/events/{eid}/print/nameplate")).json()
    assert texts(view) == ["명단 바뀜(1명 직위)"]
    # 행사명이 바뀌면 기본정보 바뀜
    ev = (await client.get(f"/api/events/{eid}")).json()["event"]
    upd = {**EVENT, "title": "가상 연구성과 공유회(변경)"}
    r = await client.put(f"/api/events/{eid}", json={"data": upd, "revision": ev["revision"]})
    assert r.status_code == 200, r.text
    view = (await client.get(f"/api/events/{eid}/print/nameplate")).json()
    assert any(s.startswith("기본정보 바뀜(행사명") for s in texts(view))
