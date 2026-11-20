"""5단계 통합 갈래 — 공통 라우터(app/attendee/api.py)·등록 순서·작업 취소·형식 정리 시험(docs/stage5-design.md 7-2·7-4).

실제 Code.gs 왕복은 test_stage5_integration.py(node 필요). 여기는 node 없이 도는 것: 가짜 웹 앱(MockTransport 302 → echo),
메모리 키체인, 임시 폴더. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import secrets as secret_store
from app import settings as settings_mod
from app.attendee import pages, rows, validate, webapp
from app.attendee.gas import schemas
from app.contracts import AttendeePageSettings, Settings
from app.jobs.manager import JobManager
from app.main import HEADER, create_app
from app.modules.registry import ENV_MODULES

KST = timezone(timedelta(hours=9))
EXEC = "https://script.google.com/macros/s/AKfycbx" + "P" * 65 + "/exec"
ECHO = "https://script.googleusercontent.com/macros/echo?user_content_key=p&lib=q"
KEY = "P" * 21 + "_" + "p" * 21
TOKEN = "test-token-pages-0001"
BASE = "http://127.0.0.1:8765"
START = (datetime.now(KST) + timedelta(days=20)).replace(hour=14, minute=0, second=0, microsecond=0)
EVENT = {
    "title": "가상 공통 시험", "kind": "공유회", "purpose": "성과 공유", "summary": "가상 성과를 나눕니다.",
    "starts_at": START.isoformat(), "ends_at": (START + timedelta(hours=2)).isoformat(),
    "venue": {"name": "가상관 101호", "kind": "강의실"}, "organizer": {"department": "가상학과"},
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


class Fake:
    def __init__(self):
        self.bodies: list[dict] = []
        self._pending: dict | None = None

    def handle(self, b: dict) -> dict:
        self.bodies.append(b)
        op = b["op"]
        if op == "ping":
            exp = webapp.expected()
            return {"ok": True, "app": "uou-event-helper", "script_version": exp.script_version, "code_sha": "",
                    "page_version": exp.page_version, "page_sha": "", "tz": "Asia/Seoul", "trigger": True}
        if op == "config":
            return {"ok": True, "e": b["e"], "page": b["page"], "status": b["status"]}
        if op == "close":
            return {"ok": True, "e": b["e"], "kind": b["kind"], "status": "closed"}
        if op == "count":
            return {"ok": True, "counts": {"survey": 2, "sign": 1}, "valid": 0, "busy": {}, "log": [], "log_at": None}
        if op == "purge":
            if b.get("all"):
                return {"ok": True, "deleted": {"survey": 2}, "remaining": 0}
            return {"ok": True, "deleted": len(b["rids"]), "remaining": 0}
        return {"ok": False, "code": "bad_op"}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "script.google.com":
            self._pending = self.handle(json.loads(request.content))
            return httpx.Response(302, headers={"Location": ECHO})
        return httpx.Response(200, json=self._pending)

    def ops(self) -> list[str]:
        return [b["op"] for b in self.bodies]


@pytest.fixture(autouse=True)
def mem_keyring(monkeypatch):
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    monkeypatch.setenv(ENV_MODULES, "esign,survey")
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture
def app(tmp_path, fake):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root), attendee_pages=AttendeePageSettings(
        webapp_url=EXEC, google_contact="https://example.com/privacy-contact")), cfg)
    secret_store.set_secret(secret_store.webapp_key(), KEY)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.webapp_transport = httpx.MockTransport(fake)
    a.state.root = root
    return a


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app):
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    return r.json()["event"]["id"], app.state.root / r.json()["folder"]


async def _put(client, eid, module, inputs):
    cur = (await client.get(f"/api/events/{eid}/pages/{module}/inputs")).json()
    return await client.put(f"/api/events/{eid}/pages/{module}/inputs", json={"inputs": inputs, "base_sha256": cur["sha256"]})


# ---- 등록·열림 ------------------------------------------------------------------------------

async def test_unknown_module_and_closed_module_404(client, app, monkeypatch):
    eid, _ = await _event(client, app)
    assert (await client.get(f"/api/events/{eid}/pages/nameplate")).status_code == 404
    assert (await client.get(f"/api/events/{eid}/pages/recruit_page")).status_code == 404     # 모집은 닫힘
    monkeypatch.setenv(ENV_MODULES, "survey")
    assert (await client.get(f"/api/events/{eid}/pages/esign")).status_code == 404
    assert (await client.get(f"/api/events/{eid}/pages/survey")).status_code == 200


async def test_fixed_routes_win_over_common(client, app):
    """…/pages/esign/pull은 esign_api(대조까지 하는 가져오기)가 받는다 — 공통 라우터보다 먼저 등록."""
    eid, _ = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/esign/pull", json={})
    assert r.status_code == 409 and "전자서명 페이지" in r.json()["error"]
    r = await client.get(f"/api/events/{eid}/pages/survey/bank")                   # survey_api 고정 경로
    assert r.status_code == 200 and r.json()


async def test_settings_routes_registered(client, app):
    r = await client.get("/api/attendee-pages/key")
    assert r.status_code == 200 and r.json()["saved"] is True and "key" not in r.json()


# ---- 입력 ----------------------------------------------------------------------------------

async def test_survey_inputs_suggest_default_then_save(client, app):
    eid, folder = await _event(client, app)
    v = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    assert v["saved"] is False and v["sha256"] == "" and len(v["inputs"]["questions"]) == 8
    r = await _put(client, eid, "survey", {"questions": v["inputs"]["questions"]})
    assert r.status_code == 200 and r.json()["saved"] is True
    assert pages.inputs_path(folder, "survey").is_file()


async def test_put_inputs_keeps_server_fields_and_evidence(client, app):
    eid, folder = await _event(client, app)
    r = await _put(client, eid, "esign", {"kiosk": True, "page_id": "pevil00001", "status": "open",
                                          "tokens": {"sign": "x" * 22}, "last_seq": 99,
                                          "evidence": {"funding": "가상사업", "funding_kind": "교비",
                                                       "purpose": "evidence"}})
    assert r.status_code == 200, r.text
    got = pages.read_inputs(folder, "esign")
    assert got.kiosk is True and got.page_id == "" and got.status == "draft" and got.tokens == {} and got.last_seq == 0
    assert got.evidence is None                         # 증빙 표시는 …/esign/evidence로만


async def test_put_inputs_cas_conflict(client, app):
    eid, _ = await _event(client, app)
    assert (await _put(client, eid, "esign", {"kiosk": True})).status_code == 200
    r = await client.put(f"/api/events/{eid}/pages/esign/inputs", json={"inputs": {"kiosk": False}, "base_sha256": "0" * 64})
    assert r.status_code == 409 and r.json()["code"] == "conflict"


async def test_put_inputs_invalid_422(client, app):
    eid, _ = await _event(client, app)
    r = await _put(client, eid, "esign", {"kiosk_idle_sec": 5})
    assert r.status_code == 422


# ---- 올리기·상태·토큰 -----------------------------------------------------------------------

async def test_survey_publish_without_questions_is_gate(client, app, fake):
    eid, _ = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/survey/publish")
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert fake.bodies == []


async def test_esign_under14_blocked_before_network(client, app, fake):
    eid, _ = await _event(client, app)
    await _put(client, eid, "esign", {"under14": True})
    r = await client.post(f"/api/events/{eid}/pages/esign/publish")
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert fake.bodies == []


async def test_publish_without_key_is_webapp_key(client, app, mem_keyring):
    eid, _ = await _event(client, app)
    mem_keyring.store.clear()
    r = await client.post(f"/api/events/{eid}/pages/esign/publish")
    assert r.status_code == 409 and r.json()["code"] == "webapp_key"


async def test_esign_publish_test_then_open_needs_test_check(client, app, fake):
    eid, folder = await _event(client, app)
    v = (await client.post(f"/api/events/{eid}/pages/esign/publish")).json()
    assert v["status"] == "test" and set(v["links"]) == {"sign"}         # 현장 모드는 꺼 둠 → 주소 없음
    assert fake.ops() == ["ping", "config"]
    cfg = fake.bodies[-1]
    assert cfg["page"] == "sign" and cfg["status"] == "test" and cfg["settings"]["sign"]["shared"] is True
    r = await client.put(f"/api/events/{eid}/pages/esign/status", json={"status": "open"})
    assert r.status_code == 409 and r.json()["code"] == "page_gate"     # 시험 제출 확인 전(질문 22)
    r = await client.put(f"/api/events/{eid}/pages/esign/status", json={"status": "closed"})
    assert r.status_code == 200 and fake.ops()[-1] == "close"


async def test_rotate_public_token_and_link_version(client, app, fake):
    eid, folder = await _event(client, app)
    v1 = (await client.post(f"/api/events/{eid}/pages/esign/publish")).json()
    v2 = (await client.post(f"/api/events/{eid}/pages/esign/rotate", json={"access": "sign"})).json()
    assert v1["links"]["sign"] != v2["links"]["sign"]
    assert fake.bodies[-1]["op"] == "config" and fake.bodies[-1]["settings"]["prev"][0]["p"] == "s"
    before = pages.read_inputs(folder, "esign").link_version
    await client.post(f"/api/events/{eid}/pages/esign/rotate", json={"link_version": True})
    assert pages.read_inputs(folder, "esign").link_version == before + 1
    r = await client.post(f"/api/events/{eid}/pages/esign/rotate", json={"access": "survey"})
    assert r.status_code == 422


async def test_put_after_link_version_rotate_keeps_new_version(client, app, fake):
    """[개인 링크 판 올리기] 뒤 옛 draft(link_version 옛 값)로 [저장]해도 판이 되돌아가지 않는다 — 무효로 한 옛 개인 링크가
    다시 살아나면 안 된다(tokens.personal_link_sig가 link_version에 묶임)."""
    eid, folder = await _event(client, app)
    old = (await client.get(f"/api/events/{eid}/pages/esign/inputs")).json()["inputs"]
    assert (await _put(client, eid, "esign", {**old, "personal_links": True})).status_code == 200
    stale = (await client.get(f"/api/events/{eid}/pages/esign/inputs")).json()["inputs"]
    r = await client.post(f"/api/events/{eid}/pages/esign/rotate", json={"link_version": True})
    assert r.status_code == 200, r.text
    bumped = pages.read_inputs(folder, "esign").link_version
    assert bumped == stale["link_version"] + 1
    r = await _put(client, eid, "esign", {**stale, "kiosk": True})
    assert r.status_code == 200, r.text
    got = pages.read_inputs(folder, "esign")
    assert got.kiosk is True and got.link_version == bumped


async def test_stale_after_event_change(client, app, fake):
    eid, _ = await _event(client, app)
    await client.post(f"/api/events/{eid}/pages/esign/publish")
    assert (await client.get(f"/api/events/{eid}/pages/esign")).json()["changes"]["items"] == []
    ev = (await client.get(f"/api/events/{eid}")).json()
    r = await client.put(f"/api/events/{eid}", json={"data": {**EVENT, "title": "가상 공통 시험 고침"},
                                                     "revision": ev["event"]["revision"]})
    assert r.status_code == 200, r.text
    ch = (await client.get(f"/api/events/{eid}/pages/esign")).json()["changes"]
    assert [i["text"] for i in ch["items"]] == ["올린 페이지 바뀜(행사 사실)"] and ch["remedies"] == ["republish"]
    r = await client.post(f"/api/events/{eid}/pages/esign/publish")          # [다시 올리기]
    assert r.status_code == 200, r.text
    assert (await client.get(f"/api/events/{eid}/pages/esign")).json()["changes"]["items"] == []


async def test_count_and_purge_remote(client, app, fake):
    eid, folder = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/survey/purge-remote", json={"all": True, "confirm": "x"})
    assert r.status_code == 200 and r.json()["applicable"] is False            # 올린 적 없음 → 해당 없음
    tmpl = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    await _put(client, eid, "survey", {"questions": tmpl["inputs"]["questions"]})
    v = (await client.post(f"/api/events/{eid}/pages/survey/publish")).json()
    v = (await client.get(f"/api/events/{eid}/pages/survey/count")).json()
    assert v["remote_count"] == 2
    page_id = v["inputs"]["page_id"]
    r = await client.post(f"/api/events/{eid}/pages/survey/purge-remote", json={"all": True, "confirm": "DELETE x"})
    assert r.status_code == 422 and r.json()["code"] == "purge_confirm"
    r = await client.post(f"/api/events/{eid}/pages/survey/purge-remote", json={"rids": ["../../etc"]})
    assert r.status_code == 422                                                    # R19
    r = await client.post(f"/api/events/{eid}/pages/survey/purge-remote", json={"all": True, "confirm": f"DELETE {page_id}"})
    assert r.status_code == 200 and r.json() == {"applicable": True, "deleted": 2, "remaining": 0}
    from app.privacy import purge as pg
    rec = pg.read_records(folder)[0]
    assert rec.scopes == [pg.SCOPE_REMOTE] and rec.remote_trigger == "manual" and rec.counts == {"survey": 2}
    priv = (await client.get(f"/api/events/{eid}/privacy")).json()
    assert priv["remote_counts"] == {"survey": 0}


async def test_survey_pull_before_publish_409(client, app):
    eid, _ = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/survey/pull", json={})
    assert r.status_code == 409 and r.json()["code"] == "page_gate"


async def test_qr_routes(client, app, fake):
    eid, _ = await _event(client, app)
    assert (await client.get(f"/api/events/{eid}/pages/esign/qr/sign.svg")).status_code == 404   # 올리기 전
    await client.post(f"/api/events/{eid}/pages/esign/publish")
    r = await client.get(f"/api/events/{eid}/pages/esign/qr/sign.png")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    assert (await client.get(f"/api/events/{eid}/pages/esign/qr/kiosk.svg")).status_code == 404  # 꺼 둔 현장 모드
    assert (await client.get(f"/api/events/{eid}/pages/esign/qr/apply.svg")).status_code == 404
    assert (await client.get(f"/api/events/{eid}/pages/survey/qr/survey.pdf")).status_code == 404


# ---- 형식 정리·작업 취소 -----------------------------------------------------------------------

def test_export_schema_has_one_source():
    assert validate.APPLY_V1 is schemas.COLUMNS[1]["apply"]
    assert validate.SIGN_V1 is schemas.COLUMNS[1]["sign"]
    assert validate.SURVEY_V1_HEAD == schemas.SURVEY_HEAD[1] and validate.SURVEY_V1_TAIL == schemas.SURVEY_TAIL[1]
    assert set(validate.KNOWN_SCHEMAS) == {"apply", "sign", "survey"}


@pytest.mark.parametrize("raw,want", [
    ('["오찬","만찬"]', ["오찬", "만찬"]),       # Code.gs(JSON 배열 글)
    ("오찬|만찬", ["오찬", "만찬"]),
    ("오찬, 만찬", ["오찬", "만찬"]),
    ("", []),
    ("[깨진", ["[깨진"]),
])
def test_multi_values_from_webapp(raw, want):
    assert rows._parts(raw) == want


async def test_job_context_cancel_requested():
    import asyncio
    m = JobManager()
    seen: list[bool] = []
    gate = asyncio.Event()

    async def body(job):
        seen.append(job.cancel_requested)
        gate.set()
        await asyncio.sleep(5)

    v = m.submit("ev_x", "survey", body, kind="attendee_page", initial_state="running", depends_on=[])
    await gate.wait()
    m.cancel(v.id)
    await m.drain(timeout=5)
    assert seen == [False] and m.get(v.id).state == "cancelled"


async def test_publish_after_close_does_not_reopen_as_test(client, app, fake):
    """닫은 전자서명을 상태 지정 없이 [올리기](POST publish)해도 시험 중(test)으로 다시 열리지 않는다 — 모집과 같은 규칙."""
    eid, folder = await _event(client, app)
    assert (await client.post(f"/api/events/{eid}/pages/esign/publish")).status_code == 200
    r = await client.put(f"/api/events/{eid}/pages/esign/status", json={"status": "closed"})
    assert r.status_code == 200 and pages.read_inputs(folder, "esign").status == "closed"
    n = len(fake.bodies)
    r = await client.post(f"/api/events/{eid}/pages/esign/publish")
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert pages.read_inputs(folder, "esign").status == "closed"
    assert len(fake.bodies) == n
