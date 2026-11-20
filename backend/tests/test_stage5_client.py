"""5단계 웹 앱 클라이언트 갈래 시험(docs/stage5-design.md 2-3·2-4·2-6·4-7·6-1·6-5, 9장 '웹 앱 클라이언트'·'보내는 값'·
'응답 검증'). 실제 구글에 접속하지 않는다 — httpx.MockTransport로 가짜 웹 앱을 세운다. 키체인은 메모리 키체인이고,
사용자 settings.json·행사 폴더는 건드리지 않는다(임시 폴더). 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import struct
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import secrets as secret_store
from app import settings as settings_mod
from app.api import attendee_pages as ap_api
from app.attendee import config as pc
from app.attendee import rows as att_rows
from app.attendee import tokens, validate, webapp
from app.contracts import (PAGE_ID_RE, AttendeePageSettings, Attendee, EsignInputs, PageWindow, RecruitPageInputs,
                           RecruitQuestion, RosterFile, Settings, SurveyInputs, SurveyQuestion)
from app.events.schema import Event
from app.main import HEADER, create_app
from app.modules.registry import ENV_MODULES
from app.privacy import roster_path
from app.roster import columns as roster_columns
from app.roster import reader as roster_reader

KST = timezone(timedelta(hours=9))
DEPLOY = "AKfycbx" + "A" * 65
EXEC = f"https://script.google.com/macros/s/{DEPLOY}/exec"
ECHO = "https://script.googleusercontent.com/macros/echo?user_content_key=abc&lib=def"
KEY = "K" * 21 + "_" + "k" * 21            # 43자 시험 열쇠(지어낸 값)
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
PING_OK = {"ok": True, "app": "uou-event-helper", "script_version": 1, "code_sha": "c" * 64, "page_version": 1,
           "page_sha": "p" * 64, "tz": "Asia/Seoul", "trigger": True}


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
def mem_keyring(monkeypatch):
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    monkeypatch.setenv(ENV_MODULES, "recruit_page,esign,survey")
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def fixed_expected(monkeypatch):
    """gas 원본(다른 갈래)의 판 상수와 무관하게 기대 판을 고정한다."""
    monkeypatch.setattr(webapp, "expected", lambda: webapp.Expected(1, 1, "c" * 64, "p" * 64))


class FakeWebapp:
    """가짜 Apps Script 웹 앱: POST /exec → 302 → GET echo로 JSON. 받은 요청을 모두 적어 둔다."""

    def __init__(self, reply=None, *, first=None, second=None):
        self.requests: list[httpx.Request] = []
        self.bodies: list[bytes] = []
        self.reply = reply if reply is not None else PING_OK
        self.first = first
        self.second = second

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(request.content)
        if request.url.host == "script.google.com":
            if self.first is not None:
                return self.first(request)
            return httpx.Response(302, headers={"Location": ECHO})
        if self.second is not None:
            return self.second(request)
        body = self.reply(request) if callable(self.reply) else self.reply
        return httpx.Response(200, json=body)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def client(fake: FakeWebapp, **kw) -> webapp.WebappClient:
    return webapp.WebappClient(EXEC, KEY, transport=fake.transport, **kw)


def ev(**kw) -> Event:
    base = dict(id="ev_test0001", title="가상 공유회", starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST),
                ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST), venue={"name": "가상관 101호"},
                organizer={"department": "가상학과"}, created_at=datetime(2026, 11, 1, tzinfo=KST),
                updated_at=datetime(2026, 11, 1, tzinfo=KST))
    base.update(kw)
    return Event.model_validate(base)


NOW = datetime(2026, 11, 17, 9, 0, tzinfo=KST)
SETTINGS = AttendeePageSettings(webapp_url=EXEC, google_contact="구글 공식 개인정보 문의 경로(가상)")


# ============================================================================
# 주소 형식(6-1, R14)
# ============================================================================

@pytest.mark.parametrize("url,kind", [
    (EXEC, "exec"),
    (f"https://script.google.com/a/macros/example.com/s/{DEPLOY}/exec", "workspace"),
    (f"https://script.google.com/macros/s/{DEPLOY}/dev", "dev"),
    (f"https://script.google.com/a/macros/example.com/s/{DEPLOY}/dev", "dev"),
    (f"http://script.google.com/macros/s/{DEPLOY}/exec", "other"),
    (f"https://script.google.com.example.com/macros/s/{DEPLOY}/exec", "other"),
    (f"https://script.google.com:8443/macros/s/{DEPLOY}/exec", "other"),
    (f"{EXEC}?key=x", "other"),
    ("https://user" + "@" + f"script.google.com/macros/s/{DEPLOY}/exec", "other"),   # 사용자 정보 붙은 주소
    ("https://example.com/exec", "other"),
    ("", "none"),
    (None, "none"),
])
def test_classify_url(url, kind):
    assert webapp.classify_url(url) == kind


def test_url_findings_levels():
    assert webapp.url_findings(EXEC) == []
    ws = webapp.url_findings(f"https://script.google.com/a/macros/example.com/s/{DEPLOY}/exec")
    assert [f.level for f in ws] == ["주의"] and "시크릿 창" in ws[0].message
    assert webapp.url_findings(f"https://script.google.com/macros/s/{DEPLOY}/dev")[0].level == "오류"


def test_normalize_url_for_save_rejects_dev():
    assert webapp.normalize_url_for_save(f"  {EXEC} ") == EXEC
    assert webapp.normalize_url_for_save("") is None
    with pytest.raises(ValueError, match="/dev"):
        webapp.normalize_url_for_save(f"https://script.google.com/macros/s/{DEPLOY}/dev")
    with pytest.raises(ValueError):
        webapp.normalize_url_for_save("https://example.com/x")


def test_client_refuses_non_exec_first_url():
    with pytest.raises(webapp.WebappError):
        webapp.WebappClient("https://example.com/macros/s/x/exec", KEY)
    with pytest.raises(webapp.WebappError) as e:
        webapp.WebappClient(EXEC, "")
    assert e.value.code == "webapp_key"


def test_hosts_are_constants_not_env():
    """허용 호스트는 설정·환경변수로 열리지 않는다(시험 픽스처만 상수를 바꾼다)."""
    src = Path(webapp.__file__).read_text(encoding="utf-8")
    assert "environ" not in src and "getenv" not in src
    assert webapp.FIRST_HOSTS == frozenset({"script.google.com"})
    assert webapp.REDIRECT_HOSTS == frozenset({"script.googleusercontent.com"})


def test_production_app_has_no_webapp_redirect_seam(tmp_path, monkeypatch):
    """웹 앱 호출을 다른 곳으로 돌리는 자리는 코드로만 넣는 app.state.webapp_transport뿐이다(시험·E2E 실행기 전용).
    운영 앱은 환경변수(프록시 포함)·설정으로 그 자리를 채우거나 허용 호스트를 넓히지 않는다(E2E 2026-11-18 점검)."""
    import re as _re
    for k, v in {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9",
                 "UOU_EVENT_HELPER_WEBAPP_HOSTS": "127.0.0.1", "UOU_EVENT_HELPER_WEBAPP_TRANSPORT": "x"}.items():
        monkeypatch.setenv(k, v)
    cfg = tmp_path / "config"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(tmp_path)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    assert getattr(a.state, "webapp_transport", None) is None
    # 앱 코드는 그 자리를 읽기만 한다(대입 0건)
    app_dir = Path(webapp.__file__).resolve().parents[1]
    assigns = [p for p in app_dir.rglob("*.py")
               if _re.search(r"state\.webapp_transport\s*=(?!=)", p.read_text(encoding="utf-8"))]
    assert assigns == []
    # 환경 프록시를 읽지 않는다(trust_env=False) — HTTPS_PROXY로 관리 열쇠 든 본문을 다른 곳에 보내지 못하게
    c = webapp.WebappClient(EXEC, KEY)
    assert c._client_kw()["trust_env"] is False and c._client_kw()["follow_redirects"] is False


# ============================================================================
# 리디렉션 직접 처리(4-7, 9장)
# ============================================================================

@pytest.mark.parametrize("status", [302, 303])
def test_302_303_follow_with_bodyless_get(status):
    fake = FakeWebapp(first=lambda r: httpx.Response(status, headers={"Location": ECHO}))
    ping = client(fake).ping()
    assert ping.script_version == 1 and ping.tz == "Asia/Seoul"
    assert len(fake.requests) == 2
    first, second = fake.requests
    assert first.method == "POST" and json.loads(fake.bodies[0]) == {"key": KEY, "op": "ping"}
    assert second.method == "GET" and fake.bodies[1] == b""
    assert second.url.host == "script.googleusercontent.com"
    assert "content-type" not in second.headers


def test_key_only_in_first_post_body():
    fake = FakeWebapp()
    client(fake).ping()
    for i, req in enumerate(fake.requests):
        assert KEY not in str(req.url)
        assert all(KEY not in v for v in req.headers.values())
        if i > 0:
            assert KEY.encode() not in fake.bodies[i]
    assert KEY.encode() in fake.bodies[0]


@pytest.mark.parametrize("status", [307, 308])
def test_307_308_fail_before_follow(status):
    fake = FakeWebapp(first=lambda r: httpx.Response(status, headers={"Location": ECHO}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp" and str(status) in e.value.message
    assert len(fake.requests) == 1                     # 두 번째 요청 0건 — 본문 재전송 0


@pytest.mark.parametrize("loc", [
    "https://evil.example.com/macros/echo",
    "http://script.googleusercontent.com/macros/echo",
    "https://script.googleusercontent.com:444/x",
    "https://script.googleusercontent.com.example.com/x",
    "",
])
def test_redirect_to_other_host_refused(loc):
    fake = FakeWebapp(first=lambda r: httpx.Response(302, headers={"Location": loc}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp"
    assert len(fake.requests) == 1


def test_301_refused():
    fake = FakeWebapp(first=lambda r: httpx.Response(301, headers={"Location": ECHO}))
    with pytest.raises(webapp.WebappError):
        client(fake).ping()
    assert len(fake.requests) == 1


def test_redirect_to_accounts_google_is_access_error():
    fake = FakeWebapp(first=lambda r: httpx.Response(302, headers={"Location": "https://accounts.google.com/ServiceLogin?x=1"}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp_access" and e.value.status == 409 and e.value.access == "login_required"
    assert len(fake.requests) == 1


def test_second_redirect_refused():
    fake = FakeWebapp(second=lambda r: httpx.Response(302, headers={"Location": ECHO}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp" and len(fake.requests) == 2


def test_second_redirect_to_login_is_access_error():
    fake = FakeWebapp(second=lambda r: httpx.Response(302, headers={"Location": "https://accounts.google.com/x"}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp_access"


LOGIN_HTML = b'<!DOCTYPE html><html><body><form action="https://accounts.google.com/signin"><input type="password"></form></body></html>'


def test_login_html_is_access_error():
    fake = FakeWebapp(second=lambda r: httpx.Response(200, content=LOGIN_HTML, headers={"Content-Type": "text/html"}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp_access" and e.value.access == "login_required"


def test_login_html_direct_200_and_401():
    fake = FakeWebapp(first=lambda r: httpx.Response(401, content=LOGIN_HTML, headers={"Content-Type": "text/html"}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp_access"


def test_other_html_is_not_json():
    fake = FakeWebapp(second=lambda r: httpx.Response(200, content=b"<html>TypeError: x</html>",
                                                      headers={"Content-Type": "text/html"}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp" and e.value.access == "not_json" and e.value.status == 502


@pytest.mark.parametrize("content", [b"not json", b"[1,2]", b"\xff\xfe"])
def test_non_object_json_rejected(content):
    fake = FakeWebapp(second=lambda r: httpx.Response(200, content=content, headers={"Content-Type": "application/json"}))
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.access == "not_json"


def test_response_size_cap_streaming_and_header():
    big = json.dumps({**PING_OK, "pad": "x" * 5000}).encode()
    fake = FakeWebapp(second=lambda r: httpx.Response(200, content=big))
    with pytest.raises(webapp.WebappError, match="너무 큽니다"):
        client(fake, max_bytes=1000).ping()
    # 스트림(길이 머리 없음)도 세다가 끊는다
    def gen():
        for _ in range(20):
            yield b" " * 100
        yield json.dumps(PING_OK).encode()
    fake2 = FakeWebapp(second=lambda r: httpx.Response(200, content=gen()))
    with pytest.raises(webapp.WebappError, match="너무 큽니다"):
        client(fake2, max_bytes=1000).ping()
    assert webapp.MAX_RESPONSE_BYTES == 20 * 1024 * 1024


def test_timeout_message_has_no_key():
    def boom(r):
        raise httpx.ReadTimeout("timed out", request=r)
    fake = FakeWebapp(first=boom)
    with pytest.raises(webapp.WebappError) as e:
        client(fake, timeout=5).ping()
    assert "5초" in e.value.message and KEY not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_connect_error_message():
    def boom(r):
        raise httpx.ConnectError("dns fail", request=r)
    with pytest.raises(webapp.WebappError, match="닿지 못했습니다"):
        client(FakeWebapp(first=boom)).ping()


@pytest.mark.parametrize("code", ["forbidden", "no_key"])
def test_key_rejected_maps_to_webapp_key(code):
    fake = FakeWebapp({"ok": False, "code": code})
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert e.value.code == "webapp_key" and e.value.status == 409 and e.value.server_code == code


def test_server_error_code_sanitized():
    fake = FakeWebapp({"ok": False, "code": "<script>alert(1)</script>", "message": "secret row value"})
    with pytest.raises(webapp.WebappError) as e:
        client(fake).ping()
    assert "unknown" in e.value.message and "secret" not in e.value.message and "<script>" not in e.value.message


def test_no_body_or_key_in_logs(caplog):
    caplog.set_level(logging.DEBUG)
    fake = FakeWebapp()
    client(fake).ping()
    fake2 = FakeWebapp({"ok": False, "code": "forbidden"})
    with pytest.raises(webapp.WebappError):
        client(fake2).ping()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert KEY not in text and "uou-event-helper" not in text
    assert KEY not in repr(client(fake))


def test_encode_body_refuses_key_override():
    with pytest.raises(ValueError):
        webapp._encode_body(KEY, "ping", {"key": "x"})
    with pytest.raises(ValueError):
        webapp._encode_body(KEY, "drop_all", {})


def test_ping_wrong_app_rejected():
    fake = FakeWebapp({**PING_OK, "app": "parking-launcher"})
    with pytest.raises(webapp.WebappError, match="ping 응답 형식"):
        client(fake).ping()


# ---- 요청별 본문 형식 ---------------------------------------------------------------

def test_op_bodies():
    seen = []
    fake = FakeWebapp(lambda r: {"ok": True, "counts": {"apply": 3}, "valid": 2, "busy": {}, "log": [],
                                 "deleted": 1, "remaining": 2})
    c = client(fake)
    c.count("pabc123def")
    c.close("pabc123def", "apply")
    c.purge_rids("pabc123def", "apply", ["A" * 22])
    c.purge_all("pabc123def")
    c.config({"e": "pabc123def", "page": "apply", "status": "test", "settings": {}, "questions": []})
    for b in fake.bodies[::2]:
        seen.append(json.loads(b))
    assert seen[0] == {"key": KEY, "op": "count", "e": "pabc123def"}
    assert seen[1] == {"key": KEY, "op": "close", "e": "pabc123def", "kind": "apply"}
    assert seen[2] == {"key": KEY, "op": "purge", "e": "pabc123def", "kind": "apply", "rids": ["A" * 22]}
    assert seen[3] == {"key": KEY, "op": "purge", "e": "pabc123def", "all": True, "confirm": "DELETE pabc123def"}
    assert seen[4]["op"] == "config" and seen[4]["page"] == "apply"
    with pytest.raises(ValueError):
        c.purge_rids("pabc123def", "apply", ["../../etc"])


def test_export_args_and_parse():
    page = {"ok": True, "schema_version": 1, "columns": list(validate.SIGN_V1),
            "rows": [], "next_seq": 7}
    fake = FakeWebapp(page)
    got = client(fake).export("pabc123def", "sign", after_seq=3, limit=9999, with_sig=False)
    assert got.next_seq == 7
    assert json.loads(fake.bodies[0]) == {"key": KEY, "op": "export", "e": "pabc123def", "kind": "sign",
                                          "after_seq": 3, "limit": 500, "with_sig": False}


@pytest.mark.parametrize("bad", [
    {"ok": True, "schema_version": 1, "columns": ["a"], "rows": [], "next_seq": 0, "extra": 1},
    {"ok": True, "schema_version": 1, "columns": ["a", "b"], "rows": [["x"]], "next_seq": 0},
    {"ok": True, "schema_version": 1, "columns": ["a"], "rows": [["x"]] * 3, "next_seq": 0},
    {"ok": True, "schema_version": 1, "columns": [], "rows": [], "next_seq": 0},
    {"ok": True, "schema_version": 1, "columns": ["a"], "rows": [[{"x": 1}]], "next_seq": 0},
])
def test_export_shape_rejected(bad):
    with pytest.raises(webapp.WebappError):
        webapp.parse_export(bad, limit=2)


async def test_async_export_follows_redirect():
    page = {"ok": True, "schema_version": 1, "columns": list(validate.APPLY_V1), "rows": [], "next_seq": 0}
    fake = FakeWebapp(page)
    got = await client(fake).aexport("pabc123def", "apply")
    assert got.schema_version == 1 and [r.method for r in fake.requests] == ["POST", "GET"]


async def test_async_307_refused():
    fake = FakeWebapp(first=lambda r: httpx.Response(307, headers={"Location": ECHO}))
    with pytest.raises(webapp.WebappError):
        await client(fake).arequest("ping")
    assert len(fake.requests) == 1


# ============================================================================
# 연결 시험·판(2-4 걸음 6, 4-1, 질문 29)
# ============================================================================

def test_run_check_ok():
    chk = webapp.run_check(SETTINGS, KEY, transport=FakeWebapp().transport)
    assert chk.url_kind == "exec" and chk.key_saved and chk.reachable and chk.access == "ok"
    assert chk.script_version == 1 and chk.page_version == 1 and chk.code_sha_ok and chk.page_sha_ok
    assert chk.timezone_ok and chk.trigger_installed
    assert [f for f in chk.findings if f.level == "오류"] == []


def test_run_check_no_url_no_key():
    chk = webapp.run_check(AttendeePageSettings(), None)
    assert chk.url_kind == "none" and not chk.key_saved and chk.reachable is None
    kinds = {f.kind for f in chk.findings if f.level == "오류"}
    assert {"웹 앱", "국외 보관"} <= kinds


def test_run_check_version_mismatch_and_sha_and_tz():
    fake = FakeWebapp({**PING_OK, "page_version": 0, "tz": "Etc/GMT"})
    chk = webapp.run_check(SETTINGS, KEY, transport=fake.transport)
    msgs = [f.message for f in chk.findings if f.kind == "판" and f.level == "오류"]
    assert any("스크립트 갱신 필요" in m for m in msgs) and any("Asia/Seoul" in m for m in msgs)
    assert chk.timezone_ok is False
    fake2 = FakeWebapp({**PING_OK, "code_sha": "d" * 64})
    chk2 = webapp.run_check(SETTINGS, KEY, transport=fake2.transport)
    assert chk2.code_sha_ok is False
    assert [f.level for f in chk2.findings if f.kind == "판"] == ["주의"]


def test_run_check_trigger_missing_warns():
    chk = webapp.run_check(SETTINGS, KEY, transport=FakeWebapp({**PING_OK, "trigger": False}).transport)
    assert any("트리거" in f.message and f.level == "주의" for f in chk.findings)


def test_run_check_login_and_key_mismatch():
    fake = FakeWebapp(first=lambda r: httpx.Response(302, headers={"Location": "https://accounts.google.com/x"}))
    chk = webapp.run_check(SETTINGS, KEY, transport=fake.transport)
    assert chk.access == "login_required" and chk.reachable is True
    chk2 = webapp.run_check(SETTINGS, KEY, transport=FakeWebapp({"ok": False, "code": "forbidden"}).transport)
    assert chk2.access == "ok" and any("ADMIN_KEY" in f.message for f in chk2.findings)

    def boom(r):
        raise httpx.ConnectError("x", request=r)
    chk3 = webapp.run_check(SETTINGS, KEY, transport=FakeWebapp(first=boom).transport)
    assert chk3.reachable is False and chk3.access == "error"


def test_version_gate_only_for_publish():
    ping = webapp.PingResult.model_validate({**PING_OK, "script_version": 2})
    with pytest.raises(webapp.WebappError) as e:
        webapp.require_same_version(ping)
    assert e.value.code == "webapp_version" and e.value.status == 409
    assert webapp.VERSION_FREE_OPS == {"ping", "count", "export", "purge", "close"}
    webapp.require_same_version(webapp.PingResult.model_validate(PING_OK))


# ============================================================================
# 토큰(2-3, 질문 6)
# ============================================================================

def test_new_tokens_shapes():
    assert tokens.PUBLIC_TOKEN_RE.fullmatch(tokens.new_public_token())
    k = tokens.new_admin_key()
    assert len(k) == 43 and tokens.valid_admin_key(k)
    for _ in range(50):
        pid = tokens.new_page_id()
        assert PAGE_ID_RE.fullmatch(pid)
        assert len(pid) == 10 and pid == pid.lower()       # 웹 앱 doGet e 형식 ^[a-z0-9]{8,12}$
    assert not tokens.valid_admin_key("short")
    assert not tokens.valid_admin_key("x" * 31)
    assert not tokens.valid_admin_key("가" * 40)


def test_ensure_tokens_per_module_and_idempotent():
    inp, changed = tokens.ensure_tokens(EsignInputs(), "esign", now=NOW)
    assert changed and set(inp.tokens) == {"sign", "kiosk"} and inp.tokens["sign"] != inp.tokens["kiosk"]
    again, changed2 = tokens.ensure_tokens(inp, "esign", now=NOW)
    assert not changed2 and again is inp
    r, _ = tokens.ensure_tokens(RecruitPageInputs(), "recruit_page", now=NOW)
    assert set(r.tokens) == {"apply"}
    with pytest.raises(ValueError):
        tokens.ensure_tokens(RecruitPageInputs(), "notice", now=NOW)


def test_rotate_keeps_prev_with_grace_and_expires():
    inp, _ = tokens.ensure_tokens(RecruitPageInputs(), "recruit_page", now=NOW)
    old = inp.tokens["apply"]
    rot = tokens.rotate_public_token(inp, "apply", now=NOW)
    assert rot.tokens["apply"] != old
    assert [(p.kind, p.token, p.until) for p in rot.prev_tokens] == [("apply", old, NOW + timedelta(hours=24))]
    later, changed = tokens.ensure_tokens(rot, "recruit_page", now=NOW + timedelta(hours=25))
    assert changed and later.prev_tokens == []


def test_personal_link_derivation_vector():
    """K_link = HMAC(관리 열쇠, 'link|e|v'), s = base64url(HMAC(K_link, 'e|r|x|v'))[:22] — 웹 앱과 같은 식."""
    exp = datetime(2026, 12, 4, 17, 30, tzinfo=KST)
    x = tokens.encode_expiry(exp)
    assert tokens.decode_expiry(x) == exp.astimezone(timezone.utc)
    k_link = hmac.new(KEY.encode(), b"link|pabc123def|1", hashlib.sha256).digest()
    want = base64.urlsafe_b64encode(hmac.new(k_link, f"pabc123def|a_0123456789ab|{x}|1".encode(),
                                             hashlib.sha256).digest()).decode().rstrip("=")[:22]
    assert tokens.personal_link_sig(KEY, "pabc123def", "a_0123456789ab", x, 1) == want
    link = tokens.personal_link(EXEC, "pabc123def", "a_0123456789ab", exp, 1, KEY)
    assert link.startswith(EXEC + "?") and f"s={want}" in link and "p=s" in link and KEY not in link
    # 판을 올리거나 관리 열쇠를 바꾸면 서명이 달라진다(모든 개인 링크 무효)
    assert tokens.personal_link_sig(KEY, "pabc123def", "a_0123456789ab", x, 2) != want
    assert tokens.personal_link_sig("Z" * 43, "pabc123def", "a_0123456789ab", x, 1) != want
    with pytest.raises(ValueError):
        tokens.personal_link(EXEC, "pabc123def", "../x", exp, 1, KEY)


def test_public_links_no_key():
    inp, _ = tokens.ensure_tokens(EsignInputs(), "esign", now=NOW)
    links = tokens.public_links(EXEC, inp, "esign")
    assert set(links) == {"sign", "kiosk"} and "p=s" in links["sign"] and "p=k" in links["kiosk"]
    assert all("key" not in v for v in links.values())
    assert tokens.public_links(None, inp, "esign") == {}


# ============================================================================
# 페이지 설정 묶기(2-6·2-11·4-2, 질문 28)
# ============================================================================

def _recruit(**kw) -> RecruitPageInputs:
    base = dict(deadline=datetime(2026, 11, 27, 18, 0, tzinfo=KST), capacity=40,
                questions=[RecruitQuestion(id="q1", label="관심 분야", kind="choice", options=["가", "나"])])
    base.update(kw)
    inp, _ = tokens.ensure_tokens(RecruitPageInputs(**base), "recruit_page", now=NOW)
    return inp


def test_build_config_has_no_roster_values_and_no_raw_tokens(tmp_path):
    """명단에 표식 이름을 넣은 행사로도 op=config 본문에 이름·전화·이메일·차량번호·소속 0건(완료 조건 6)."""
    folder = tmp_path / "행사"
    p = roster_path(folder)
    p.parent.mkdir(parents=True)
    p.write_text(RosterFile(attendees=[Attendee(id="a_000000000001", name="표식가상01", affiliation="표식소속",
                                                phone="010-0000-0001", email="mark01@example.com",
                                                car_plate="12가3456")]).model_dump_json(), encoding="utf-8")
    inp = _recruit()
    body = pc.build_page_config("recruit_page", ev(), inp, SETTINGS, contact="가상학과 052-000-0000", roster_count=1)
    text = json.dumps(body, ensure_ascii=False)
    for mark in ("표식가상01", "표식소속", "010-0000-0001", "mark01@example.com", "12가3456"):
        assert mark not in text
    assert inp.tokens["apply"] not in text
    assert body["settings"]["tokens"] == {"a": tokens.token_hash(inp.tokens["apply"])}
    assert set(body) == {"e", "page", "status", "settings", "questions"} and body["page"] == "apply"
    assert body["questions"] == [{"id": "q1", "label": "관심 분야", "kind": "choice", "options": ["가", "나"], "required": False}]
    # 이 모듈은 명단·개인정보 경로를 들여오지 않는다(정적 검사)
    src = Path(pc.__file__).read_text(encoding="utf-8")
    assert "roster" not in src.split('"""', 2)[2].split("def ")[0] and "app.privacy" not in src


def test_config_defaults_question28():
    e = ev()
    r = pc.build_page_config("recruit_page", e, _recruit(), SETTINGS, contact="c")["settings"]
    assert r["max"] == 80 and r["window"]["to"] == "2026-11-27T18:00:00+09:00"
    assert r["purge_by"] == "2026-12-04T18:00:00+09:00" and r["rate"] == 60
    assert r["consent"]["purge_by_text"] == "2026. 12. 4." and len(r["consent"]["version"]) == 8
    assert r["facts"]["when"] == "2026. 12. 4.(금) 14:00~17:00"
    s_inp, _ = tokens.ensure_tokens(EsignInputs(personal_links=True), "esign", now=NOW)
    s = pc.build_page_config("esign", e, s_inp, SETTINGS, contact="c", roster_count=40)["settings"]
    assert s["window"] == {"from": "2026-12-04T13:30:00+09:00", "to": "2026-12-04T17:30:00+09:00"}
    assert s["max"] == 110 and s["sign"]["link_exp"] == "2026-12-04T17:30:00+09:00"
    assert set(s["tokens"]) == {"s", "k"}
    v_inp, _ = tokens.ensure_tokens(SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="만족")]),
                                    "survey", now=NOW)
    v = pc.build_page_config("survey", e, v_inp, SETTINGS, contact="c")["settings"]
    assert v["window"] == {"from": "2026-12-04T16:30:00+09:00", "to": "2026-12-11T17:00:00+09:00"}
    assert v["max"] == 500 and v["purge_by"] == "2026-12-18T17:00:00+09:00"


def test_config_prev_token_hash_sent():
    inp = tokens.rotate_public_token(_recruit(), "apply", now=NOW)
    body = pc.build_page_config("recruit_page", ev(), inp, SETTINGS, contact="c")
    prev = body["settings"]["prev"]
    assert prev == [{"p": "a", "h": tokens.token_hash(inp.prev_tokens[0].token),
                     "until": inp.prev_tokens[0].until.isoformat()}]
    assert inp.prev_tokens[0].token not in json.dumps(body)


def test_config_requires_page_id_and_module():
    with pytest.raises(ValueError):
        pc.build_page_config("recruit_page", ev(), RecruitPageInputs(), SETTINGS, contact="c")
    with pytest.raises(TypeError):
        pc.build_page_config("esign", ev(), _recruit(), SETTINGS, contact="c")


def test_property_size_utf8_bytes_korean_30_questions():
    """한국어 30문항 × 120자 ≈ 10.8KB(UTF-8) > 8,500바이트 — 글자 수(3,600자)로는 안 걸리는 것을 잡는다."""
    qs = [SurveyQuestion(id=f"s{i}", kind="scale5", label="가" * 120) for i in range(1, 31)]
    inp, _ = tokens.ensure_tokens(SurveyInputs(questions=qs), "survey", now=NOW)
    assert len(json.dumps([q.label for q in qs], ensure_ascii=False)) < pc.PROPERTY_LIMIT_BYTES
    with pytest.raises(pc.PageTooLarge) as e:
        pc.build_page_config("survey", ev(), inp, SETTINGS, contact="c")
    assert e.value.prop == "questions" and e.value.size > 10_000
    small, _ = tokens.ensure_tokens(SurveyInputs(questions=qs[:15]), "survey", now=NOW)
    pc.build_page_config("survey", ev(), small, SETTINGS, contact="c")


def test_gate_findings():
    e = ev()
    blank = AttendeePageSettings(webapp_url=EXEC)
    f = pc.gate_findings("recruit_page", e, _recruit(), blank, now=NOW)
    assert any(x.kind == "국외 보관" and x.level == "오류" for x in f)
    f = pc.gate_findings("recruit_page", e, _recruit(under14=True, status="open"), SETTINGS, now=NOW)
    kinds = {x.kind for x in f if x.level == "오류"}
    assert {"동의", "시험 제출"} <= kinds
    assert not [x for x in pc.gate_findings("survey", e, SurveyInputs(under14=True, questions=[
        SurveyQuestion(id="s1", kind="scale5", label="x")]), SETTINGS, now=NOW) if x.level == "오류"]
    f = pc.gate_findings("recruit_page", e, _recruit(deadline=None), SETTINGS, now=NOW)
    assert any("마감 일시가 없습니다" in x.message for x in f)
    f = pc.gate_findings("recruit_page", e, _recruit(deadline=datetime(2026, 12, 5, tzinfo=KST)), SETTINGS, now=NOW)
    assert any("행사 시작보다 뒤" in x.message for x in f)
    f = pc.gate_findings("recruit_page", e, _recruit(), SETTINGS, now=datetime(2026, 11, 28, tzinfo=KST))
    assert any("이미 지났습니다" in x.message for x in f)
    f = pc.gate_findings("esign", e, EsignInputs(personal_links=True,
                                                link_expires_at=datetime(2026, 12, 4, 16, tzinfo=KST)),
                         SETTINGS, now=NOW, roster_count=0)
    msgs = " ".join(x.message for x in f)
    assert "명단이 비었는데" in msgs and "개인 링크 만료" in msgs
    f = pc.gate_findings("esign", e, EsignInputs(window=PageWindow(opens_at=datetime(2026, 12, 4, 15, tzinfo=KST))),
                         SETTINGS, now=NOW)
    assert any("덮지 않습니다" in x.message for x in f)
    f = pc.gate_findings("survey", e, SurveyInputs(), SETTINGS, now=NOW)
    assert any(x.kind == "응답 형식" and x.level == "오류" for x in f)
    with pytest.raises(pc.PageGate):
        pc.ensure_publishable(pc.gate_findings("survey", e, SurveyInputs(), SETTINGS, now=NOW))
    ok = _recruit(status="open", test_checked_at=NOW)
    pc.ensure_publishable(pc.gate_findings("recruit_page", e, ok, SETTINGS, now=NOW))


# ============================================================================
# 응답 검증(6-5, R15·R19)
# ============================================================================

def make_png(w: int = 120, h: int = 60, *, extra: list[tuple[bytes, bytes]] | None = None, tail: bytes = b"",
             break_crc: bool = False) -> bytes:
    def chunk(t: bytes, b: bytes) -> bytes:
        crc = zlib.crc32(t + b) & 0xFFFFFFFF
        if break_crc and t == b"IDAT":
            crc ^= 1
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", crc)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes([255] * w) for _ in range(h))
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    for t, b in extra or []:
        out += chunk(t, b)
    out += chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"") + tail
    return out


def data_url(png: bytes) -> str:
    return validate.PNG_PREFIX + base64.b64encode(png).decode()


def test_png_ok_and_strip_ancillary():
    png = make_png()
    s = validate.sanitize_png(data_url(png))
    assert s.data == png and s.sha256 == hashlib.sha256(png).hexdigest() and (s.width, s.height) == (120, 60)
    with_srgb = make_png(extra=[(b"sRGB", b"\x00"), (b"gAMA", struct.pack(">I", 45455))])
    s2 = validate.sanitize_png(data_url(with_srgb))
    assert s2.data == png and b"sRGB" not in s2.data


@pytest.mark.parametrize("bad,reason", [
    (lambda: "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff").decode(), "prefix"),
    (lambda: validate.PNG_PREFIX + "!!!", "base64"),
    (lambda: data_url(b"GIF89a" + b"\x00" * 40), "signature"),
    (lambda: data_url(make_png(extra=[(b"tEXt", b"Comment\x00<script>")])), "chunk"),
    (lambda: data_url(make_png(tail=b"PK\x03\x04zip")), "trailing"),
    (lambda: data_url(make_png(5000, 10)), "dims"),
    (lambda: data_url(make_png(19, 60)), "dims"),
    (lambda: data_url(make_png(break_crc=True)), "crc"),
])
def test_png_rejects(bad, reason):
    with pytest.raises(validate.PngError) as e:
        validate.sanitize_png(bad())
    assert e.value.reason == reason


def test_png_size_cap():
    import os
    noisy = make_png(1200, 600)
    # 압축이 안 되는 IDAT로 60KB를 넘긴다
    big = noisy[:33] + struct.pack(">I", 70_000) + b"IDAT" + os.urandom(70_000)
    big += struct.pack(">I", zlib.crc32(b"IDAT" + big[41:]) & 0xFFFFFFFF)
    with pytest.raises(validate.PngError) as e:
        validate.sanitize_png(data_url(big))
    assert e.value.reason in ("size", "base64")


def _apply_row(**kw) -> list:
    base = {c: "" for c in validate.APPLY_V1}
    base.update(rid="R" * 22, seq=1, root="R" * 22, at="2026-11-20T10:00:00+09:00", name="가상01",
                affiliation="가상기관", attendance="참석", consent_collect="동의", consent_contact="동의",
                consent_abroad="동의", age14="1", consent_version="abcd1234")
    base.update(kw)
    return [base[c] for c in validate.APPLY_V1]


def _export(kind, cols, rows, sv=1, next_seq=9):
    return webapp.ExportPage(ok=True, schema_version=sv, columns=list(cols), rows=rows, next_seq=next_seq)


@pytest.mark.parametrize("bad", ["../" + "a" * 19, "a/" + "b" * 20, "a\\" + "b" * 20, "C:" + "b" * 20, "short"])
def test_r19_bad_rid_quarantined(bad):
    v = validate.validate_export(_export("apply", validate.APPLY_V1, [_apply_row(rid=bad)]), "apply")
    assert v.rows == [] and v.quarantined[0].field == "rid" and v.quarantined[0].reason == "형식 오류"
    v2 = validate.validate_export(_export("apply", validate.APPLY_V1, [_apply_row(root=bad)]), "apply")
    assert v2.rows == [] and v2.quarantined[0].field == "root"


def test_r19_bad_ref_quarantined():
    base = {c: "" for c in validate.SIGN_V1}
    base.update(rid="S" * 22, seq=1, root="S" * 22, at="2026-12-04T14:00:00+09:00", access="p",
                ref="../a_0123456789ab", name="가상01", sig_png=data_url(make_png()))
    v = validate.validate_export(_export("sign", validate.SIGN_V1, [[base[c] for c in validate.SIGN_V1]]), "sign")
    assert v.rows == [] and v.quarantined[0].field == "ref"
    base["ref"] = "a_0123456789ab"
    v = validate.validate_export(_export("sign", validate.SIGN_V1, [[base[c] for c in validate.SIGN_V1]]), "sign")
    assert v.rows[0].ref == "a_0123456789ab" and v.rows[0].sig is not None and v.rows[0].values["sig_png"] == ""


def test_sig_failure_quarantined_as_sig():
    base = {c: "" for c in validate.SIGN_V1}
    base.update(rid="S" * 22, seq=1, root="S" * 22, at="2026-12-04T14:00:00+09:00", access="s", name="가상01",
                sig_png=data_url(make_png(tail=b"x")))
    v = validate.validate_export(_export("sign", validate.SIGN_V1, [[base[c] for c in validate.SIGN_V1]]), "sign")
    assert v.quarantined[0].field == "sig" and v.quarantined[0].detail == "trailing"
    assert any(f.kind == "서명 형식" for f in v.findings())


def test_text_cleaning_and_flags():
    rows = [_apply_row(name="가상‮01\u0007", affiliation="가기관"),   # 양방향·제어 제거, NFC
            _apply_row(rid="B" * 22, root="B" * 22, name="<b>가상02</b>"),
            _apply_row(rid="C" * 22, root="C" * 22, affiliation="'=HYPERLINK(\"x\")")]
    v = validate.validate_export(_export("apply", validate.APPLY_V1, rows), "apply")
    a, b, c = v.rows
    assert a.values["name"] == "가상01" and a.values["affiliation"] == "가기관"
    assert b.flags == ["name"]                                   # 버리지 않고 '확인 필요'
    assert c.values["affiliation"].startswith("'=")            # 웹 앱이 붙인 ' 유지
    assert any(f.kind == "확인 필요" for f in v.findings())


def test_length_and_time_and_seq_quarantine():
    rows = [_apply_row(name="가" * 41), _apply_row(rid="B" * 22, at="어제"), _apply_row(rid="C" * 22, seq=0),
            _apply_row(rid="D" * 22, at="2026-11-20T10:00:00")]      # 시간대 없는 시각도 형식 오류
    v = validate.validate_export(_export("apply", validate.APPLY_V1, rows), "apply")
    assert v.rows == [] and [q.field for q in v.quarantined] == ["name", "at", "seq", "at"]


def test_dedupe_same_rid():
    row = _apply_row()
    v = validate.validate_export(_export("apply", validate.APPLY_V1, [row, list(row),
                                                                      _apply_row(name="가상99")]), "apply")
    assert len(v.rows) == 1 and v.duplicates_removed == 1 and v.quarantined[0].field == "rid 중복"


def test_window_flag():
    v = validate.validate_export(_export("apply", validate.APPLY_V1, [_apply_row()]), "apply",
                                 window=(datetime(2026, 11, 21, tzinfo=KST), None))
    assert v.rows[0].flags == ["at"]


def test_schema_checks():
    with pytest.raises(validate.SchemaError):
        validate.validate_export(_export("apply", validate.APPLY_V1, [], sv=2), "apply")
    with pytest.raises(validate.SchemaError):
        validate.validate_export(_export("apply", list(validate.APPLY_V1)[:-1] + ["evil"], []), "apply")
    with pytest.raises(validate.SchemaError):
        validate.validate_export(_export("apply", validate.APPLY_V1, [_apply_row()] * 3), "apply", max_rows=2)
    cols = list(validate.SURVEY_V1_HEAD) + ["s1", "s2", "t1", "why_s1"] + list(validate.SURVEY_V1_TAIL)
    row = ["V" * 22, 1, "x", "2026-12-04T17:00:00+09:00", "", "학생", 5, 6, "좋았다", "", "v1"]
    v = validate.validate_export(_export("survey", cols, [row]), "survey")
    assert v.quarantined[0].field == "s2"
    with pytest.raises(validate.SchemaError):
        validate.validate_export(_export("survey", cols[:-1] + ["phone", "consent_version"], []), "survey")


# ============================================================================
# 신청 응답 → 명단 가져오기 격자(2-7)
# ============================================================================

def test_webapp_to_import_and_reader_mapping():
    rows = [
        _apply_row(sub_events="오찬|만찬", q1="가", q2="자유 의견"),
        _apply_row(rid="T" * 22, root="T" * 22, seq=2, test="1", name="시험"),
        _apply_row(rid="X" * 22, root="X" * 22, seq=3, cancel="1", name="가상03"),
        _apply_row(rid="W" * 22, root="W" * 22, seq=4, waitlist="1", wl_no="1", name="가상04"),
        _apply_row(rid="N" * 22, root="R" * 22, supersedes="R" * 22, seq=5, name="가상01", phone="010-0000-0009"),
    ]
    v = validate.validate_export(_export("apply", validate.APPLY_V1, rows, next_seq=6), "apply")
    qs = [RecruitQuestion(id="q1", label="분야", kind="choice", options=["가", "나"]),
          RecruitQuestion(id="q2", label="의견", kind="short")]
    conv = att_rows.webapp_to_import([v], page_id="pabc123def", questions=qs, sub_events=["오찬"])
    f = conv.import_file
    assert f.columns[:3] == ["제출일시", "성명", "소속"] and "개인정보 수집·이용 동의" in f.columns
    assert conv.test_rows == 1 and conv.superseded == 1 and conv.cancelled == 1
    assert f.row_ids == ["X" * 22, "R" * 22] and f.next_seq == 6
    rec = dict(zip(f.columns, f.rows[1]))
    assert rec["휴대전화"] == "010-0000-0009"                     # 마지막 재제출
    assert dict(zip(f.columns, f.rows[0]))["참석여부"] == "불참"
    assert [w.root for w in conv.waitlist] == ["W" * 22] and conv.waitlist[0].wl_no == 1
    assert f.meta == {"cancel_check": 1, "waitlist": 1, "test_rows": 1}
    # 처음 가져오기에서 3단계 열 대응이 동의 3목적·참석값·대상군을 맞춘다
    wb = roster_reader.read_webapp(f.model_dump_json().encode())
    labels = wb.grids[roster_reader.WEBAPP_SHEET][0]
    mapping = roster_columns.guess_mapping(labels, "webapp")
    fields = set(mapping.values())
    assert {"name", "affiliation", "attendance", "tags", "consent_collect", "consent_contact", "consent_parking",
            "phone", "email", "car_plate", "position"} <= fields
    assert att_rows.FIXED_MAPPING["대상군"] == "tags" and att_rows.FIXED_MAPPING["제출일시"] == "timestamp"


def test_webapp_to_import_tags_and_extras():
    v = validate.validate_export(_export("apply", validate.APPLY_V1,
                                         [_apply_row(sub_events="오찬|모르는행사", q1="가|다", q2="짧은 글")]), "apply")
    qs = [RecruitQuestion(id="q1", label="분야", kind="multi", options=["가", "나"]),
          RecruitQuestion(id="q2", label="의견", kind="short")]
    conv = att_rows.webapp_to_import([v], page_id="pabc123def", questions=qs, sub_events=["오찬"])
    rec = dict(zip(conv.import_file.columns, conv.import_file.rows[0]))
    assert rec["대상군"] == "오찬, 가"
    assert conv.extras == {"R" * 22: {"q2": "짧은 글"}}
    assert conv.consent_meta["R" * 22] == {"consent_abroad": "동의", "age14": "1", "consent_version": "abcd1234"}


# ============================================================================
# 설정·열쇠 API(7-2)
# ============================================================================

@pytest.fixture
def api_app(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    before = list(a.router.routes)
    a.include_router(ap_api.router)
    added = a.router.routes[len(before):]
    a.router.routes[:] = added + before
    a.state.webapp_transport = FakeWebapp().transport
    return a


@pytest.fixture
async def api(api_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def test_api_closed_when_modules_off(api, monkeypatch):
    monkeypatch.setenv(ENV_MODULES, "")
    r = await api.get("/api/attendee-pages/check")
    assert r.status_code == 404


async def test_api_key_create_once_and_rotate(api, mem_keyring, caplog):
    caplog.set_level(logging.DEBUG)
    r = await api.get("/api/attendee-pages/key")
    assert r.json() == {"saved": False, "live_personal_events": 0, "open_pages": 0}
    r = await api.post("/api/attendee-pages/key", json={})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    key = r.json()["key"]
    assert len(key) == 43 and mem_keyring.store[("UOU_Event_Helper", "webapp:default")] == key
    r2 = await api.get("/api/attendee-pages/key")
    assert r2.json()["saved"] is True and key not in r2.text
    r3 = await api.post("/api/attendee-pages/key", json={})
    assert r3.status_code == 409 and r3.json()["code"] == "webapp_key" and key not in r3.text
    r4 = await api.post("/api/attendee-pages/key", json={"rotate": True})
    assert r4.status_code == 200 and r4.json()["rotated"] is True and r4.json()["key"] != key
    assert "개인 서명 링크" in r4.json()["message"]
    assert all(key not in rec.getMessage() for rec in caplog.records)


async def test_api_key_import_no_echo(api, api_app, mem_keyring):
    s = settings_mod.load(api_app.state.config_dir)
    settings_mod.save(s.model_copy(update={"attendee_pages": SETTINGS}), api_app.state.config_dir)
    bad = await api.post("/api/attendee-pages/key/import", json={"key": "짧은열쇠"})
    assert bad.status_code == 422 and "짧은열쇠" not in bad.text
    r = await api.post("/api/attendee-pages/key/import", json={"key": KEY})
    assert r.status_code == 200 and KEY not in r.text
    body = r.json()
    assert body["saved"] is True and body["check"]["access"] == "ok"
    assert mem_keyring.store[("UOU_Event_Helper", "webapp:default")] == KEY


async def test_api_generic_secret_put_blocked(api):
    r = await api.put("/api/secrets/webapp:default", json={"value": KEY})
    assert r.status_code == 422


async def test_api_settings_and_check(api, api_app):
    r = await api.put("/api/attendee-pages/settings", json={"webapp_url": f"https://script.google.com/macros/s/{DEPLOY}/dev"})
    assert r.status_code == 422 and "/dev" in r.json()["error"]
    r = await api.put("/api/attendee-pages/settings", json=SETTINGS.model_dump(mode="json"))
    assert r.status_code == 200 and r.json()["webapp_url"] == EXEC
    assert settings_mod.load(api_app.state.config_dir).attendee_pages.webapp_url == EXEC
    # 일반 설정 저장 경로도 /dev를 받지 않는다(R14)
    s = settings_mod.load(api_app.state.config_dir).model_dump(mode="json")
    s["attendee_pages"]["webapp_url"] = f"https://script.google.com/macros/s/{DEPLOY}/dev"
    assert (await api.put("/api/settings", json=s)).status_code == 422
    # 열쇠 없음 → ping하지 않음
    chk = (await api.get("/api/attendee-pages/check")).json()
    assert chk["key_saved"] is False and chk["reachable"] is None
    secret_store.set_secret(secret_store.webapp_key(), KEY)
    chk = (await api.get("/api/attendee-pages/check")).json()
    assert chk["key_saved"] and chk["access"] == "ok" and chk["script_version"] == 1
    assert KEY not in json.dumps(chk)


async def test_api_key_impact_counts(api, api_app):
    r = await api.post("/api/events", json={"title": "가상 공유회", "kind": "공유회", "purpose": "성과",
                                            "starts_at": "2099-12-04T14:00:00+09:00",
                                            "ends_at": "2099-12-04T17:00:00+09:00",
                                            "venue": {"name": "가상관"}, "audience": {"description": "교직원"}})
    assert r.status_code == 201
    folder = Path(settings_mod.load(api_app.state.config_dir).events_root) / r.json()["folder"]
    out = folder / "outputs"
    (out / "esign").mkdir(parents=True)
    (out / "esign" / "inputs.json").write_text(EsignInputs(personal_links=True, status="open").model_dump_json(),
                                               encoding="utf-8")
    (out / "survey").mkdir()
    (out / "survey" / "inputs.json").write_text(SurveyInputs(status="test").model_dump_json(), encoding="utf-8")
    st = (await api.get("/api/attendee-pages/key")).json()
    assert st == {"saved": False, "live_personal_events": 1, "open_pages": 2}
