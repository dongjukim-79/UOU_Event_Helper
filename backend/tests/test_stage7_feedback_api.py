"""7단계 기능 요청 API 시험 — 요청 탭(동료)·요청함(관리자)을 앱 + 가짜 transport + node 요청함 하네스로 왕복
(docs/stage7-design.md 6-2, 2-6·3-3, S8·S9·S12~S16·S19).

실제 구글·GitHub에 접속하지 않는다. 키체인 대신 메모리 keyring. 공급자는 가짜 공급자. 값은 모두 지어낸 것이다.
라우터는 통합 갈래가 main.py에 넣기 전이라 시험이 직접 붙인다(SPA 대체 경로보다 앞에).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import keyring
import pytest

from app import secrets as secret_store
from app import settings as settings_mod
from app.contracts import Profile, Settings
from app.feedback import admin_api, api as fr_api
from app.feedback import gas as frgas
from app.feedback import inbox as ib
from app.jobs import JobManager
from app.llm import router as llm_router
from app.llm.base import GenResult
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app

from test_stage7_feedback import CLAUDE_CLI, COMPAT, FakeProvider, MemoryKeyring, _ok
from test_stage7_gas_fr import ADMIN_KEY, EXEC, NODE, Bridge, InboxTransport

TOKEN = "test-token-0123456789"
needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어 요청함 왕복 시험을 건너뜀")


def mount(app) -> None:
    app.include_router(fr_api.router)
    app.include_router(admin_api.router)
    routes = app.router.routes
    spa = [r for r in routes if getattr(r, "path", "") == "/{path:path}"]
    for r in spa:
        routes.remove(r)
        routes.append(r)


async def _no_probe(config):
    return None


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(prev)


class Env:
    def __init__(self, app, client, cfg, root, log, state, bodies):
        self.app, self.c, self.cfg, self.root, self.log, self.state, self.bodies = app, client, cfg, root, log, state, \
            bodies

    async def j(self, method: str, url: str, expect: int = 200, **kw):
        r = await self.c.request(method, url, **kw)
        self.bodies.append(r.text)
        assert r.status_code == expect, (r.status_code, r.text)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


@pytest.fixture
async def env(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    mount(app)
    app.state.jobs = JobManager(queue=ProviderQueue(), server_probe=_no_probe)
    app.state.downloads_dir = tmp_path / "downloads"
    settings_mod.save(Settings(events_root=str(root), providers=[COMPAT, CLAUDE_CLI], default_provider="dgx",
                               profile=Profile(name="김가상")), cfg)
    log: list = []
    state = {"answer": lambda req: _ok(module="roster", summary="명단 화면의 열 순서를 바꾸는 요청")}
    monkeypatch.setattr(llm_router, "make_provider",
                        lambda config, secret: FakeProvider(config, log, lambda req: state["answer"](req)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
                                 headers={HEADER: TOKEN}) as c:
        yield Env(app, c, cfg, root, log, state, [])
        try:
            await app.state.jobs.drain(timeout=5)
        except Exception:   # noqa: BLE001
            pass


@pytest.fixture
def inbox(env):
    if NODE is None:
        pytest.skip("node 없음")
    b = Bridge(ADMIN_KEY)
    tr = InboxTransport(b)
    env.app.state.feedback_transport = httpx.MockTransport(tr)
    yield b, tr
    b.close()


async def admin_setup(env) -> None:
    await env.j("PUT", "/api/requests/admin/settings", json={"inbox_admin_url": EXEC, "issue_repo": "owner/repo"})
    out = await env.j("POST", "/api/requests/admin/key/import", json={"key": ADMIN_KEY})
    assert out == {"saved": True, "checked": True, "message": ""}


async def connect_colleague(env, name="가상동료") -> str:
    r = await env.c.post("/api/requests/admin/colleagues", json={"name": name})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    code = r.json()["code"]
    assert code.startswith("uoufr1:")
    out = await env.j("PUT", "/api/requests/connection", json={"code": code})
    assert out["connected"] and out["label"] == r.json()["colleague"]["label"]
    return code


# ============================================================================
# 관리자 경계(S15)
# ============================================================================

async def test_admin_routes_need_inbox_key(env):
    chk = await env.j("GET", "/api/requests/admin/check")
    assert chk["key_saved"] is False and chk["consent_state"] == "동의 여부 확인 전 — 미리 알리고 씀"
    # '관리자 화면 보기'를 켜도 경계가 아니다
    await env.j("PUT", "/api/requests/admin/settings", json={"show_admin": True})
    for method, url, body in [("GET", "/api/requests/admin/report", None), ("POST", "/api/requests/admin/pull", None),
                              ("POST", "/api/requests/admin/analyze", {}),
                              ("PATCH", f"/api/requests/admin/items/{'A' * 22}", {"status": "채택"}),
                              ("GET", "/api/requests/admin/colleagues", None),
                              ("GET", "/api/requests/admin/box-export", None),
                              ("POST", "/api/requests/admin/import-file", {"content": "{}", "label": "c01"})]:
        r = await env.c.request(method, url, json=body)
        assert r.status_code == 409 and r.json()["code"] == "inbox_key", (url, r.text)
    script = await env.j("GET", "/api/requests/admin/script")
    assert set(script["files"]) == {"Code.gs", "appsscript.json"} and script["script_version"] == frgas.SCRIPT_VERSION


async def test_new_key_once_and_rotate_needs_confirm(env):
    r = await env.c.post("/api/requests/admin/key", json={})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    key = r.json()["key"]
    assert len(key) == 43 and secret_store.get_secret(secret_store.frinbox_key()) == key
    r2 = await env.c.post("/api/requests/admin/key", json={})
    assert r2.status_code == 409 and r2.json()["code"] == "inbox_key_exists" and key not in r2.text
    chk = await env.j("GET", "/api/requests/admin/check")
    assert key not in json.dumps(chk)


async def test_secrets_api_refuses_feedback_names(env):
    for name in ("frsubmit:default", "frinbox:default"):
        r = await env.c.put(f"/api/secrets/{name}", json={"value": "x" * 40})
        assert r.status_code in (404, 405, 422), r.text
        assert secret_store.get_secret(name) is None


async def test_settings_validation(env):
    r = await env.c.put("/api/requests/admin/settings", json={"inbox_admin_url": EXEC.replace("/exec", "/dev")})
    assert r.status_code == 422
    r = await env.c.put("/api/requests/admin/settings", json={"issue_repo": "owner/repo; rm"})
    assert r.status_code == 422


async def test_feature_request_tab_open_and_bad_code(env):
    v = await env.j("GET", "/api/requests")
    assert v["connection"]["connected"] is False and "요청자 구분 번호와 함께" in v["notice"]
    assert {"roster", "feature_request"} <= {m["id"] for m in v["modules"]}
    assert "feature_inbox" not in {m["id"] for m in v["modules"]}
    r = await env.c.put("/api/requests/connection", json={"code": "uoufr1:not-a-code"})
    assert r.status_code == 422 and "not-a-code" not in r.text


async def test_analyze_needs_provider(env, mem_keyring):
    secret_store.set_secret(secret_store.frinbox_key(), ADMIN_KEY)
    settings_mod.save(Settings(providers=[CLAUDE_CLI], default_provider="nope"), env.cfg)
    r = await env.c.post("/api/requests/admin/analyze", json={})
    assert r.status_code == 409 and r.json()["code"] == "provider" and "코드 표만" in r.json()["error"]
    assert env.log == []
    rep = await env.j("GET", "/api/requests/admin/report")
    assert rep["ai_available"] is False and rep["items"] == []


# ============================================================================
# 왕복: 동료 연결 → 보내기 → 관리자 가져오기 → 분석 → 상태·답 → 동료 상태 보기 → 이슈 초안
# ============================================================================

@needs_node
async def test_round_trip(env, inbox, caplog):
    caplog.set_level(logging.DEBUG)
    bridge, tr = inbox
    await admin_setup(env)
    chk = await env.j("GET", "/api/requests/admin/check")
    assert chk["key_saved"] and chk["reachable"] and chk["version_ok"] and chk["code_sha_ok"]
    code = await connect_colleague(env)
    token = code_mod_token(code)
    assert token not in json.dumps(bridge.call("rows"))

    # 보내기 전 검사: 경칭 꼴은 확인해야 보내고 ○○○로 바뀐다
    draft = {"kind_user": "feature", "module_hint": "roster", "text": "가상사 선생님 명단 화면의 열 순서를 바꾸고 싶습니다.",
             "include_context": True, "route": "/events/e_01KX0000000000000000000000/roster", "module": "roster"}
    chk = await env.j("POST", "/api/requests/check", json=draft)
    assert chk["needs_confirm"] and chk["text"].startswith("○○○ 선생님")
    r = await env.c.post("/api/requests", json=draft)
    assert r.status_code == 409 and r.json()["code"] == "precheck_confirm" and r.json()["check"]["hits"]
    blocked = await env.c.post("/api/requests", json={**draft, "text": "연락처 052-000-0000", "confirm_warnings": True})
    assert blocked.status_code == 422 and blocked.json()["code"] == "precheck"
    assert bridge.call("rows") == []                                   # 막힌 글은 요청함에 가지 않음
    sent = await env.j("POST", "/api/requests", json={**draft, "confirm_warnings": True, "sid": "sid-test-0001"})
    fr_id = sent["fr_id"]
    assert sent["text"] == chk["text"] and len(sent["sent"]) == 1
    again = await env.j("POST", "/api/requests", json={**draft, "confirm_warnings": True, "sid": "sid-test-0001"})
    assert again["fr_id"] == fr_id and again["dup"] and len(again["sent"]) == 1
    row = bridge.call("rows")[0]
    assert row["label"] == "c01" and "가상사" not in row["text"] and "e_01" not in row["context"]

    # 관리자 가져오기 → 로컬 원문, 시트 본문 비움
    pulled = await env.j("POST", "/api/requests/admin/pull")
    assert pulled["imported"] == 1 and pulled["cleared"] == 1 and pulled["clear_pending"] == 0
    assert bridge.call("rows")[0]["text"] == "" and bridge.call("rows")[0]["context"] == ""
    assert (await env.j("POST", "/api/requests/admin/pull"))["imported"] == 0
    store = ib.InboxStore(env.cfg)
    assert store.record(fr_id).text == sent["text"]

    # 분석(작업 feedback, @global)
    job = await env.j("POST", "/api/requests/admin/analyze", expect=202, json={})
    assert job["kind"] == "feedback" and job["event_id"] == "@global"
    await env.app.state.jobs.drain(timeout=10)
    done = await env.j("GET", f"/api/jobs/{job['id']}")
    assert done["state"] == "done", done
    assert "c01" not in env.log[0].messages[0].text()
    rep = await env.j("GET", "/api/requests/admin/report")
    assert rep["items"][0]["summary"] == "명단 화면의 열 순서를 바꾸는 요청" and rep["ai_available"]

    # 상태·답 저장 = 보냄. 답 게이트(다른 라벨)
    other = await env.j("POST", "/api/requests/admin/colleagues", json={"name": "가상동료둘"})
    assert other["colleague"]["label"] == "c02"
    for reply, kind in (("c02 님 요청과 같습니다", "요청자 구분 번호"), ("가상동료둘 님 요청과 같습니다", "동료 이름"),
                        ("자세한 것은 https://evil.example 참고", "주소(URL)")):
        bad = await env.c.patch(f"/api/requests/admin/items/{fr_id}", json={"reply": reply})
        assert bad.status_code == 422 and bad.json()["code"] == "gate"
        assert kind in [h["kind"] for h in bad.json()["hits"]]
    saved = await env.j("PATCH", f"/api/requests/admin/items/{fr_id}",
                        json={"status": "채택", "reply": "다음 판에 넣겠습니다."})
    assert saved["pushed"] and saved["record"]["reply_pushed"]
    v = await env.j("GET", "/api/requests?refresh=1")
    assert v["refreshed"] and v["sent"][0]["status"] == "채택" and v["sent"][0]["reply"] == "다음 판에 넣겠습니다."

    # 이슈 초안(채택한 것만) → 파일 저장 + 고정 문자열 명령
    d = await env.j("GET", f"/api/requests/admin/items/{fr_id}/issue-draft")
    assert not d["blocked"] and d["label"] == "enhancement" and "## 현상·요청(요약, 원문 아님)" in d["body"]
    assert sent["text"] not in d["body"]
    pasted = await env.j("POST", f"/api/requests/admin/issue-draft/{fr_id}/check",
                         json={"target": "item", "body": d["body"] + "\n원문: " + sent["text"]})
    assert pasted["blocked"] and any(h["kind"] == "요청 원문 조각" for h in pasted["hits"])
    files = await env.j("POST", f"/api/requests/admin/issue-draft/{fr_id}/save-files", json={"target": "item"})
    assert Path(files["title_path"]).parent == env.app.state.downloads_dir
    assert d["title"] not in files["commands"]["posix"]
    r = await env.c.post(f"/api/requests/admin/issue-draft/{fr_id}/save-files",
                         json={"target": "item", "title": "제목 $(rm -rf ~)"})
    assert r.status_code == 422 and r.json()["code"] == "gate"
    await env.j("PATCH", f"/api/requests/admin/items/{fr_id}", json={"issue_no": 12})
    assert (await env.j("GET", f"/api/requests/admin/items/{fr_id}/issue-draft"))["issue_no"] == 12
    # 동료에게 이슈 번호는 보이지 않는다(질문 42)
    v = await env.j("GET", "/api/requests?refresh=1")
    assert set(v["sent"][0]) == {"fr_id", "at", "text", "kind_user", "status", "reply", "updated_at"}
    assert "issue" not in json.dumps(bridge.call("rows"))

    # 그 동료만 끊기 → 보내기는 frsubmit_key
    await env.j("DELETE", "/api/requests/admin/colleagues/c01")
    r = await env.c.post("/api/requests", json={**draft, "confirm_warnings": True})
    assert r.status_code == 409 and r.json()["code"] == "frsubmit_key"

    # 열쇠 회전 → 새 열쇠로 ping
    r = await env.c.post("/api/requests/admin/key", json={"rotate": True})
    assert r.status_code == 200 and r.json()["rotated"]
    new_key = r.json()["key"]
    assert new_key != ADMIN_KEY and secret_store.get_secret(secret_store.frinbox_key()) == new_key
    assert (await env.j("GET", "/api/requests/admin/check"))["version_ok"]

    # 관리자 보관함은 설정 폴더 feature_inbox/에만 — 행사 폴더에는 아무것도 없다(S16)
    assert (env.cfg / "feature_inbox" / "requests.jsonl").is_file() and (env.cfg / "feature_inbox" / "colleagues.json").is_file()
    assert list(env.root.rglob("*")) == []
    assert token not in (env.cfg / "settings.json").read_text(encoding="utf-8")
    for f in (env.cfg / "feature_inbox").iterdir():
        assert ADMIN_KEY not in f.read_text(encoding="utf-8") and token not in f.read_text(encoding="utf-8")

    # 비밀값이 응답(한 번 표시 빼고)·로그에 0건(S9)
    for body in env.bodies:
        assert ADMIN_KEY not in body and token not in body
    for rec in caplog.records:
        msg = rec.getMessage()
        assert ADMIN_KEY not in msg and token not in msg and new_key not in msg


def code_mod_token(code: str) -> str:
    from app.feedback import connect as code_mod
    return code_mod.decode(code).token


@needs_node
async def test_pull_rejects_unknown_module_and_purges(env, inbox):
    bridge, tr = inbox
    await admin_setup(env)
    code = await connect_colleague(env)
    col = frgas.colleague_client(EXEC, code_mod_token(code), transport=httpx.MockTransport(tr))
    col.request("submit", {"req": {"kind_user": "bug", "module_hint": "zz_unknown", "text": "가상 위조 힌트"}})
    col.request("submit", {"req": {"kind_user": "bug", "module_hint": "roster", "text": "가상 정상 요청"}})
    out = await env.j("POST", "/api/requests/admin/pull")
    assert out["imported"] == 1 and [x["reason"] for x in out["rejected"]] == ["관련 모듈이 등록부에 없음"]
    assert [r["text"] for r in bridge.call("rows")] == [""]             # 거부한 행은 지움, 가져온 행은 본문 비움


@needs_node
async def test_admin_self_code_connects_without_showing(env, inbox):
    bridge, tr = inbox
    await admin_setup(env)
    r = await env.c.post("/api/requests/admin/colleagues", json={"name": "관리자", "label": "admin",
                                                                  "connect_self": True})
    assert r.status_code == 200 and r.json()["code"] is None and r.json()["connected_self"]
    v = await env.j("GET", "/api/requests")
    assert v["connection"]["connected"] and v["connection"]["label"] == "admin"
    r2 = await env.c.post("/api/requests/admin/colleagues", json={"name": "관리자", "label": "admin"})
    assert r2.status_code == 409 and r2.json()["code"] == "colleague_exists"


async def test_import_file_and_box_api(env, mem_keyring):
    secret_store.set_secret(secret_store.frinbox_key(), ADMIN_KEY)
    store = ib.InboxStore(env.cfg)
    from datetime import datetime, timezone
    store.write_colleagues([ib.Colleague(label="c02", name="가상동료", created_at=datetime.now(timezone.utc))])
    exp = await env.j("POST", "/api/requests/export-file", json={"kind_user": "bug", "text": "가상 파일 요청"})
    assert exp["filename"].endswith("_nolabel.uoufr.json")
    out = await env.j("POST", "/api/requests/admin/import-file", json={"content": exp["content"], "label": "c02"})
    assert out["imported"] == 1 and out["file_label"] == "nolabel" and out["label"] == "c02"
    rep = await env.j("GET", "/api/requests/admin/report")
    fr_id = rep["items"][0]["fr_id"]
    assert rep["items"][0]["source"] == "file"
    saved = await env.j("PATCH", f"/api/requests/admin/items/{fr_id}", json={"status": "답변", "reply": "메일로 답함"})
    assert not saved["pushed"] and "메일" in saved["push_error"]
    r = await env.c.get("/api/requests/admin/box-export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert ADMIN_KEY.encode() not in r.content
    r2 = await env.c.post("/api/requests/admin/box-import", content=r.content)
    assert r2.status_code == 409 and r2.json()["code"] == "box_exists"
    r3 = await env.c.post("/api/requests/admin/box-import?replace=1", content=r.content)
    assert r3.status_code == 200 and r3.json() == {"requests": 1, "colleagues": 1}


async def test_file_only_colleague_without_inbox(env, mem_keyring):
    """대체 경로(3-3-2): 요청함 주소·웹 앱 없이 '코드 없이 등록'한 동료로 .uoufr.json을 가져온다(검토 결함 고침)."""
    secret_store.set_secret(secret_store.frinbox_key(), ADMIN_KEY)       # 요청함 주소(inbox_admin_url)는 넣지 않는다
    r0 = await env.c.post("/api/requests/admin/colleagues", json={"name": "가상동료"})
    assert r0.status_code == 409 and r0.json()["code"] == "inbox_url"     # 코드 만들기는 여전히 요청함이 있어야 한다
    r = await env.c.post("/api/requests/admin/colleagues", json={"name": "가상동료", "file_only": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["code"] is None and body["colleague"]["label"] == "c01" and body["colleague"]["file_only"] is True
    r2 = await env.c.post("/api/requests/admin/colleagues", json={"name": "가상동료", "label": "c01", "file_only": True})
    assert r2.status_code == 409
    r3 = await env.c.post("/api/requests/admin/colleagues", json={"name": "관리자", "label": "admin", "file_only": True,
                                                                   "connect_self": True})
    assert r3.status_code == 422
    exp = await env.j("POST", "/api/requests/export-file", json={"kind_user": "bug", "text": "가상 파일 요청"})
    out = await env.j("POST", "/api/requests/admin/import-file", json={"content": exp["content"], "label": "c01"})
    assert out["imported"] == 1 and out["label"] == "c01"
    cut = await env.j("DELETE", "/api/requests/admin/colleagues/c01")    # 요청함 호출 없이 이 PC 기록만 끊는다
    assert cut["revoked_at"]


def test_consent_state_badge_is_plain_korean():
    """요청 화면 4곳 배지에 그대로 보이는 글 — 행정 용어('고지로 운영')를 쓰지 않는다(decisions.md 41)."""
    from app.feedback import precheck as pc
    assert "고지" not in pc.CONSENT_STATE and "운영" not in pc.CONSENT_STATE
    assert pc.CONSENT_STATE == "동의 여부 확인 전 — 미리 알리고 씀"
