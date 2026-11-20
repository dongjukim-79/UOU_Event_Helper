"""7단계 공용 웹 앱 클라이언트(app/attendee/gas_client.py)와 요청함 Apps Script(app/feedback/gas/) 시험
— docs/stage7-design.md 3-3-2·3-3-7·3-3-9·P-4, 4장 S9·S13·S14·S19, 질문 33·36·37·42.

- 공용 낮은 층: 첫 주소 /exec만, 302·303만 본문 없는 GET으로 한 번, 허용 호스트 상수, 20MB 상한, 비밀은 본문에만,
  로그인 HTML 분류, op 목록 밖 거부 — 요청함 두 설정(관리 열쇠 `key`·제출 토큰 `t`)에서 규칙마다 본다.
  5단계 회귀는 tests/test_stage5_client.py 등이 그대로 지킨다.
- 요청함 node 하네스(tests/gas_fr/test_*.js)를 시험마다 하나씩 보인다. node가 없으면 건너뛴다.
- 정적 검사: 판·code_sha·상한·열이 파이썬 원천(app/feedback/gas/__init__.py)·계약(contracts.FR_*)과 같음, @OnlyCurrentDoc,
  매니페스트, 쓰지 않는 서비스(드라이브·메일·외부 호출) 0건.
- 왕복: 파이썬 클라이언트 → httpx 가짜 transport → node 다리(tests/gas_fr/bridge.js) → Code.gs.
실제 구글에 접속하지 않는다. 키체인을 쓰지 않는다. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import typing
from pathlib import Path

import httpx
import pytest

from app import contracts as c
from app import textsafe
from app.attendee import gas_client as gc
from app.attendee import webapp
from app.feedback import gas as frgas

GAS_FR_TESTS = Path(__file__).parent / "gas_fr"
DEPLOY = "AKfycbx" + "B" * 65
EXEC = f"https://script.google.com/macros/s/{DEPLOY}/exec"
ECHO = "https://script.googleusercontent.com/macros/echo?user_content_key=abc&lib=def"
ADMIN_KEY = "F" * 21 + "_" + "f" * 21          # 43자 시험 관리 열쇠(지어낸 값)
SUBMIT_TOKEN = "T" * 11 + "-" + "t" * 10       # 22자 시험 제출 토큰(지어낸 값)


def _node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "node"
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


NODE = _node()
needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어 요청함 하네스 시험을 건너뜀")


# ============================================================================
# 공용 낮은 층(gas_client)
# ============================================================================

class FakeGas:
    """가짜 Apps Script 웹 앱: POST /exec → 302 → GET echo로 JSON. 받은 요청을 모두 적어 둔다."""

    def __init__(self, reply=None, *, first=None, second=None):
        self.requests: list[httpx.Request] = []
        self.bodies: list[bytes] = []
        self.reply = reply if reply is not None else {"ok": True}
        self.first = first
        self.second = second

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(request.content)
        if request.url.host == "script.google.com":
            return self.first(request) if self.first else httpx.Response(302, headers={"Location": ECHO})
        if self.second is not None:
            return self.second(request)
        return httpx.Response(200, json=self.reply)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def admin(fake: FakeGas, **kw) -> gc.GasClient:
    return frgas.admin_client(EXEC, ADMIN_KEY, transport=fake.transport, **kw)


def colleague(fake: FakeGas, **kw) -> gc.GasClient:
    return frgas.colleague_client(EXEC, SUBMIT_TOKEN, transport=fake.transport, **kw)


def test_hosts_are_constants_not_env():
    src = Path(gc.__file__).read_text(encoding="utf-8")
    assert "environ" not in src and "getenv" not in src
    assert gc.FIRST_HOSTS == frozenset({"script.google.com"})
    assert gc.REDIRECT_HOSTS == frozenset({"script.googleusercontent.com"})
    assert gc.MAX_RESPONSE_BYTES == 20 * 1024 * 1024 and gc.TIMEOUT_S == 60.0
    # 5단계 이름은 공용 층의 같은 상수를 가리킨다(한 곳만 고치면 둘 다 바뀜)
    assert webapp.FIRST_HOSTS is gc.FIRST_HOSTS and webapp.REDIRECT_HOSTS is gc.REDIRECT_HOSTS
    assert webapp.classify_url is gc.classify_url
    c1 = admin(FakeGas())
    assert c1._client_kw()["trust_env"] is False and c1._client_kw()["follow_redirects"] is False


def test_webapp_uses_shared_layer():
    """P-4: 5단계 클라이언트는 낮은 층을 다시 짓지 않고 gas_client를 쓴다."""
    assert issubclass(webapp.WebappClient, gc.GasClient)
    assert issubclass(webapp.WebappError, gc.GasError)
    src = Path(webapp.__file__).read_text(encoding="utf-8")
    assert "follow_redirects" not in src and "iter_bytes" not in src and "build_request" not in src


@pytest.mark.parametrize("url", [
    f"https://script.google.com/macros/s/{DEPLOY}/dev",
    "https://script.google.com.example.com/macros/s/x/exec",
    f"http://script.google.com/macros/s/{DEPLOY}/exec",
    f"{EXEC}?t=x",
    "",
])
def test_first_url_exec_only(url):
    for make in (frgas.admin_client, frgas.colleague_client):
        with pytest.raises(gc.GasError) as e:
            make(url, "x" * 22)
        assert e.value.code in ("frinbox", "frsubmit") and e.value.status == 502


def test_normalize_exec_url():
    assert gc.normalize_exec_url(EXEC + "/") == EXEC
    assert gc.normalize_exec_url("  ") is None
    with pytest.raises(ValueError, match="/dev"):
        gc.normalize_exec_url(EXEC[:-4] + "dev")
    with pytest.raises(ValueError):
        gc.normalize_exec_url("https://example.com/exec")


def test_missing_secret_is_key_error():
    with pytest.raises(gc.GasError) as e:
        frgas.colleague_client(EXEC, "")
    assert e.value.code == "frsubmit_key" and e.value.status == 409
    with pytest.raises(gc.GasError) as e2:
        frgas.admin_client(EXEC, "")
    assert e2.value.code == "frinbox_key"


def test_ops_outside_profile_refused_before_network():
    fake = FakeGas()
    with pytest.raises(ValueError):
        colleague(fake).request("export")            # 동료 토큰으로 관리 op
    with pytest.raises(ValueError):
        admin(fake).request("submit")                # 관리 열쇠로 동료 op(두 층을 섞지 않음)
    with pytest.raises(ValueError):
        admin(fake).request("config")                # 5단계 op는 요청함에 없다
    with pytest.raises(ValueError):
        webapp.WebappClient(EXEC, ADMIN_KEY, transport=fake.transport).request("tokens")   # 요청함 op는 5단계에 없다
    assert fake.requests == []
    assert frgas.COLLEAGUE_OPS == {"submit", "status"}
    assert frgas.ADMIN_OPS == {"ping", "export", "clear", "reply", "purge", "tokens", "rotate"}


@pytest.mark.parametrize("bad", [{"t": "x"}, {"key": "x"}, {"op": "ping"}])
def test_args_cannot_override_secret_or_op(bad):
    fake = FakeGas()
    with pytest.raises(ValueError):
        colleague(fake).request("status", bad)
    with pytest.raises(ValueError):
        admin(fake).request("ping", bad)
    assert fake.requests == []


def test_secret_only_in_first_post_body_under_its_field():
    fake = FakeGas({"ok": True, "items": []})
    colleague(fake).request("status", {"fr_ids": []})
    first = json.loads(fake.bodies[0])
    assert first == {"t": SUBMIT_TOKEN, "op": "status", "fr_ids": []} and "key" not in first
    assert fake.requests[1].method == "GET" and fake.bodies[1] == b""
    for req in fake.requests:
        assert SUBMIT_TOKEN not in str(req.url) and all(SUBMIT_TOKEN not in v for v in req.headers.values())
    fake2 = FakeGas()
    admin(fake2).request("ping")
    assert json.loads(fake2.bodies[0]) == {"key": ADMIN_KEY, "op": "ping"}


@pytest.mark.parametrize("status", [302, 303])
def test_302_303_followed_once(status):
    fake = FakeGas(first=lambda r: httpx.Response(status, headers={"Location": ECHO}))
    assert colleague(fake).request("status") == {"ok": True}
    assert [r.method for r in fake.requests] == ["POST", "GET"]


@pytest.mark.parametrize("status", [301, 307, 308])
def test_other_redirects_refused_before_follow(status):
    fake = FakeGas(first=lambda r: httpx.Response(status, headers={"Location": ECHO}))
    with pytest.raises(gc.GasError) as e:
        colleague(fake).request("submit", {"req": {}})
    assert e.value.code == "frsubmit" and len(fake.requests) == 1
    if status in (307, 308):
        assert "제출 토큰은 다른 곳으로 보내지 않습니다" in e.value.message


@pytest.mark.parametrize("loc", ["https://evil.example.com/x", "http://script.googleusercontent.com/x",
                                 "https://script.googleusercontent.com:444/x", ""])
def test_redirect_other_host_refused(loc):
    fake = FakeGas(first=lambda r: httpx.Response(302, headers={"Location": loc}))
    with pytest.raises(gc.GasError) as e:
        admin(fake).request("ping")
    assert e.value.code == "frinbox" and len(fake.requests) == 1


def test_second_redirect_refused_and_login_classified():
    fake = FakeGas(second=lambda r: httpx.Response(302, headers={"Location": ECHO}))
    with pytest.raises(gc.GasError) as e:
        admin(fake).request("ping")
    assert e.value.code == "frinbox" and len(fake.requests) == 2
    fake2 = FakeGas(first=lambda r: httpx.Response(302, headers={"Location": "https://accounts.google.com/x"}))
    with pytest.raises(gc.GasError) as e2:
        colleague(fake2).request("status")
    assert e2.value.code == "frsubmit_access" and e2.value.access == "login_required" and e2.value.status == 409


def test_login_html_and_other_html():
    html = b'<html><form action="https://accounts.google.com/signin"><input type="password"></form></html>'
    fake = FakeGas(second=lambda r: httpx.Response(200, content=html, headers={"Content-Type": "text/html"}))
    with pytest.raises(gc.GasError) as e:
        colleague(fake).request("status")
    assert e.value.code == "frsubmit_access"
    fake2 = FakeGas(second=lambda r: httpx.Response(200, content=b"<html>TypeError</html>",
                                                    headers={"Content-Type": "text/html"}))
    with pytest.raises(gc.GasError) as e2:
        admin(fake2).request("ping")
    assert e2.value.access == "not_json" and e2.value.status == 502
    fake3 = FakeGas(second=lambda r: httpx.Response(200, content=b"[1]", headers={"Content-Type": "application/json"}))
    with pytest.raises(gc.GasError):
        admin(fake3).request("ping")


def test_response_size_cap():
    big = json.dumps({"ok": True, "pad": "x" * 5000}).encode()
    fake = FakeGas(second=lambda r: httpx.Response(200, content=big))
    with pytest.raises(gc.GasError, match="너무 큽니다"):
        admin(fake, max_bytes=1000).request("export")

    def gen():
        for _ in range(20):
            yield b" " * 100
        yield b'{"ok":true}'
    fake2 = FakeGas(second=lambda r: httpx.Response(200, content=gen()))
    with pytest.raises(gc.GasError, match="너무 큽니다"):
        colleague(fake2, max_bytes=1000).request("status")


@pytest.mark.parametrize("profile,code,want", [
    ("colleague", "forbidden", "frsubmit_key"), ("colleague", "rate", "frsubmit_rate"),
    ("colleague", "busy", "frsubmit_busy"), ("colleague", "bad_request", "frsubmit"),
    ("admin", "forbidden", "frinbox_key"), ("admin", "busy", "frinbox_busy"), ("admin", "bad_op", "frinbox"),
    ("admin", "<b>x</b>", "frinbox"),
])
def test_server_codes_mapped(profile, code, want):
    fake = FakeGas({"ok": False, "code": code, "message": "가상 행 값"})
    make = colleague if profile == "colleague" else admin
    with pytest.raises(gc.GasError) as e:
        make(fake).request("status" if profile == "colleague" else "ping")
    assert e.value.code == want
    assert "가상 행 값" not in e.value.message and "<b>" not in e.value.message
    if want.endswith(("_key", "_rate", "_busy")):
        assert e.value.status == 409


def test_timeout_and_logs_have_no_secret(caplog):
    caplog.set_level(logging.DEBUG)

    def boom(r):
        raise httpx.ReadTimeout("timed out", request=r)
    with pytest.raises(gc.GasError) as e:
        colleague(FakeGas(first=boom), timeout=5).request("status")
    assert "5초" in e.value.message and SUBMIT_TOKEN not in str(e.value) and e.value.__suppress_context__
    admin(FakeGas()).request("ping")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert SUBMIT_TOKEN not in text and ADMIN_KEY not in text
    assert SUBMIT_TOKEN not in repr(colleague(FakeGas())) and ADMIN_KEY not in repr(admin(FakeGas()))


async def test_async_request_same_rules():
    fake = FakeGas({"ok": True, "rows": []})
    out = await admin(fake).arequest("export", {"after_seq": 0})
    assert out == {"ok": True, "rows": []} and [r.method for r in fake.requests] == ["POST", "GET"]
    fake2 = FakeGas(first=lambda r: httpx.Response(307, headers={"Location": ECHO}))
    with pytest.raises(gc.GasError):
        await colleague(fake2).arequest("status")
    assert len(fake2.requests) == 1


def test_profile_validation():
    with pytest.raises(ValueError):
        gc.GasProfile(prefix="x", name="웹 앱", ops=frozenset({"ping"}), secret_field="op")
    with pytest.raises(ValueError):
        gc.GasProfile(prefix="x", name="웹 앱", ops=frozenset())
    with pytest.raises(ValueError):
        gc.GasProfile(prefix="x", name="웹 앱", ops=frozenset({"Ping!"}))


# ============================================================================
# 요청함 원본 정적 검사
# ============================================================================

CODE = frgas.read_file("Code.gs")


def _js_const(name: str) -> str:
    m = re.search(rf"^var {name} = ([\s\S]+?);[ \t]*(?://[^\n]*)?$", CODE, re.M)
    assert m, name
    return re.sub(r"\s*\n\s*", " ", m.group(1))


def _js_regex(name: str) -> str:
    v = _js_const(name)
    assert v.startswith("/") and v.endswith("/"), v
    return v[1:-1]


def test_version_and_code_sha():
    assert frgas.file_version() == frgas.SCRIPT_VERSION
    assert int(_js_const("SCRIPT_VERSION")) == frgas.SCRIPT_VERSION
    assert int(_js_const("SCHEMA_VERSION")) == frgas.SCHEMA_VERSION
    assert json.loads(_js_const("APP").replace("'", '"')) == frgas.APP_NAME
    assert frgas.embedded_code_sha() == frgas.code_sha(), "Code.gs를 고쳤으면 python -m app.feedback.gas --stamp"
    assert frgas.CODE_SHA == frgas.code_sha()
    # 5단계 판과 따로 센다(이름이 달라 주소를 바꿔 넣으면 ping에서 잡힌다)
    assert frgas.APP_NAME != webapp.APP_NAME
    assert CODE.split("\n", 1)[0] == f"// uou-event-helper-inbox script_version: {frgas.SCRIPT_VERSION}"


def test_only_current_doc_and_manifest():
    assert "@OnlyCurrentDoc" in CODE.split("*/", 1)[0]
    man = json.loads(frgas.read_file("appsscript.json"))
    assert man["timeZone"] == "Asia/Seoul" == frgas.TIMEZONE
    assert man["webapp"] == {"executeAs": "USER_DEPLOYING", "access": "ANYONE_ANONYMOUS"}
    assert "oauthScopes" not in man and man["exceptionLogging"] == "NONE"
    # 시트 하나만: 드라이브·메일·외부 호출·HTML 화면을 쓰지 않는다
    for svc in ("DriveApp", "UrlFetchApp", "MailApp", "GmailApp", "HtmlService", "openById", "openByUrl", "Logger.log",
                "console."):
        assert svc not in CODE, svc
    assert set(frgas.script_files()) == {"Code.gs", "appsscript.json"}


def test_no_secret_values_in_sources():
    for name, text in frgas.script_files().items():
        assert not re.search(r"[A-Za-z0-9_-]{40,}", text.replace(frgas.CODE_SHA or "", "")), name


def test_constants_match_python_and_contracts():
    assert _js_regex("LABEL_RE") == c.FR_LABEL_RE.pattern
    assert _js_regex("HINT_RE") == c.FR_MODULE_HINT_RE.pattern
    assert _js_regex("FRID_RE") == c.FR_ID_RE.pattern
    js_list = lambda n: json.loads(_js_const(n).replace("'", '"'))   # noqa: E731
    assert js_list("KINDS") == list(typing.get_args(c.FRKind))
    assert js_list("STATUSES") == list(typing.get_args(c.FRStatus))
    assert set(js_list("FINAL")) == set(c.FR_FINAL_STATUSES)
    assert js_list("COLS") == list(frgas.COLUMNS)
    assert js_list("TOKEN_COLS") == list(frgas.TOKEN_COLUMNS)
    assert set(js_list("COLLEAGUE_OPS")) == frgas.COLLEAGUE_OPS and set(js_list("ADMIN_OPS")) == frgas.ADMIN_OPS
    limits = json.loads(re.sub(r"(\w+):", r'"\1":', _js_const("LIMITS")))
    assert limits == frgas.LIMITS
    for k, py in (("PER_DAY", frgas.PER_DAY), ("PER_MIN", frgas.PER_MIN), ("KEEP_DAYS", frgas.KEEP_DAYS),
                  ("EXPORT_DEFAULT", frgas.EXPORT_PAGE_DEFAULT), ("EXPORT_MAX", frgas.EXPORT_PAGE_MAX),
                  ("IDS_MAX", frgas.IDS_MAX), ("STATUS_MAX", frgas.STATUS_MAX), ("LOCK_MS", frgas.LOCK_MS),
                  ("POST_MAX", frgas.POST_MAX), ("PROP_MAX_BYTES", frgas.PROP_MAX_BYTES)):
        assert eval(_js_const(k)) == py, k   # noqa: S307 — 숫자 식만(시험 원본)
    # 계약 모델의 길이 상한과 같은 값
    assert c.FeatureRequestDraft.model_fields["text"].metadata[0].max_length == frgas.LIMITS["text"]
    for k in ("app_version", "os", "route", "module", "last_error_code"):
        assert c.FRContext.model_fields[k].metadata[0].max_length == frgas.LIMITS[k], k
    assert set(c.FRContext.model_fields) == set(json.loads(_js_const("CONTEXT_KEYS").replace("'", '"')))


def test_python_token_helpers():
    t = frgas.new_submit_token()
    assert len(t) == 22 and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", t)
    k = frgas.new_admin_key()
    assert len(k) == 43 and re.fullmatch(_js_regex("KEY_RE"), k)
    assert re.fullmatch(r"[0-9a-f]{64}", frgas.token_hash(t))
    assert frgas.new_submit_token() != t


# ============================================================================
# node 하네스
# ============================================================================

def _list_node_tests() -> list[str]:
    if NODE is None:
        return ["(node 없음)"]
    out = subprocess.run([NODE, str(GAS_FR_TESTS / "run.js"), "--list"], capture_output=True, text=True, timeout=60,
                         check=True)
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def node_results() -> dict[str, dict]:
    if NODE is None:
        pytest.skip("node 없음")
    p = subprocess.run([NODE, str(GAS_FR_TESTS / "run.js"), "--json"], capture_output=True, text=True, timeout=300)
    return {r["name"]: r for r in json.loads(p.stdout)["results"]}


@needs_node
@pytest.mark.parametrize("name", _list_node_tests())
def test_inbox_harness(node_results, name):
    r = node_results[name]
    assert r["ok"], r.get("error")


NEUTRAL_CORPUS = ["", "가상 요청", "=1", "+1", "-1", "@x", "＝1", "＋1", "－1", "＠1", "  =1", "\t가", "\r가", "\n가",
                  "'=1", "a=1", " 가", "1-2"]


@needs_node
def test_neutral_matches_textsafe():
    script = ("const {create}=require(process.argv[1]);const H=create();"
              "process.stdout.write(JSON.stringify(JSON.parse(process.argv[2]).map(s=>H.ctx.neutral_(s))));")
    out = subprocess.run([NODE, "-e", script, str(GAS_FR_TESTS / "harness.js"), json.dumps(NEUTRAL_CORPUS)],
                         capture_output=True, text=True, timeout=60, check=True)
    assert json.loads(out.stdout) == [textsafe.neutralize_formula(s) for s in NEUTRAL_CORPUS]


# ============================================================================
# 왕복: 파이썬 클라이언트 → 가짜 transport → node 다리 → Code.gs
# ============================================================================

class Bridge:
    def __init__(self, admin_key: str):
        self.p = subprocess.Popen([NODE, str(GAS_FR_TESTS / "bridge.js")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding="utf-8", cwd=str(GAS_FR_TESTS))
        self.lock = threading.Lock()
        self.call("init", admin=admin_key)

    def call(self, cmd: str, **kw):
        with self.lock:
            assert self.p.stdin and self.p.stdout
            self.p.stdin.write(json.dumps({"cmd": cmd, **kw}, ensure_ascii=False) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("다리가 끝났습니다")
        out = json.loads(line)
        if not out["ok"]:
            raise RuntimeError(out["error"])
        return out["value"]

    def close(self) -> None:
        try:
            self.call("quit")
        except Exception:   # noqa: BLE001
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()      # 이 시험이 띄운 프로세스만(Popen 손잡이)


class InboxTransport:
    """POST /exec(본문 원문) → Code.gs doPost → 302 → GET echo로 JSON. 오간 본문을 남긴다."""

    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self.bodies: list[str] = []
        self._pending = ""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.host == "script.google.com":
            raw = request.content.decode("utf-8")
            self.bodies.append(raw)
            self._pending = self.bridge.call("post", body=raw)
            return httpx.Response(302, headers={"Location": ECHO})
        if request.method == "GET" and request.url.host == "script.googleusercontent.com":
            assert not request.content
            return httpx.Response(200, content=self._pending.encode("utf-8"),
                                  headers={"content-type": "application/json; charset=utf-8"})
        return httpx.Response(404)


@pytest.fixture
def inbox():
    if NODE is None:
        pytest.skip("node 없음")
    b = Bridge(ADMIN_KEY)
    yield b, InboxTransport(b)
    b.close()


@needs_node
def test_round_trip_python_clients(inbox):
    bridge, tr = inbox
    adm = frgas.admin_client(EXEC, ADMIN_KEY, transport=httpx.MockTransport(tr))
    ping = adm.request("ping")
    assert ping["app"] == frgas.APP_NAME and ping["script_version"] == frgas.SCRIPT_VERSION
    assert ping["code_sha"] == frgas.CODE_SHA and ping["tz"] == frgas.TIMEZONE
    # 관리자가 동료 c01 토큰을 등록(해시만 보냄)
    tok = frgas.new_submit_token()
    assert adm.request("tokens", {"action": "add", "label": "c01", "token_sha": frgas.token_hash(tok)})["ok"]
    assert tok not in tr.bodies[-1]
    col = frgas.colleague_client(EXEC, tok, transport=httpx.MockTransport(tr))
    draft = c.FeatureRequestDraft(kind_user="bug", module_hint="roster", text="명단 가져오기에서 가상 오류가 납니다.",
                                  context=c.FRContext(app_version="g0000001", os="macOS 15", route="/events/:id/roster",
                                                      module="roster", last_error_code="roster_read"))
    sent = col.request("submit", {"sid": "sid-round-0001", "req": draft.model_dump(mode="json")})
    assert c.FR_ID_RE.fullmatch(sent["fr_id"])
    assert ADMIN_KEY not in tr.bodies[-1] and json.loads(tr.bodies[-1])["t"] == tok
    # 관리자 가져오기 → 계약 모델로 읽힘
    page = adm.request("export", {"after_seq": 0, "limit": 100})
    assert page["columns"] == list(frgas.EXPORT_COLUMNS)
    row = dict(zip(page["columns"], page["rows"][0]))
    rec = c.FRInboxRecord(fr_id=row["fr_id"], seq=int(row["seq"]), at=row["at"], label=row["label"], source="webapp",
                          kind_user=row["kind_user"], module_hint=row["module_hint"] or None, text=row["text"],
                          context=c.FRContext.model_validate_json(row["context"]) if row["context"] else None)
    assert rec.label == "c01" and rec.context and rec.context.route == "/events/:id/roster"
    assert page["next_seq"] == 1
    # 가져온 뒤 본문 비움 → 상태·답 보내기 → 동료는 자기 상태·답만
    assert adm.request("clear", {"fr_ids": [rec.fr_id]})["cleared"] == 1
    assert adm.request("reply", {"items": [{"fr_id": rec.fr_id, "status": "채택", "reply": "다음 판에 넣겠습니다."}]})["updated"] == 1
    st = col.request("status")
    assert [(x["fr_id"], x["status"], x["reply"]) for x in st["items"]] == [(rec.fr_id, "채택", "다음 판에 넣겠습니다.")]
    assert set(st["items"][0]) == {"fr_id", "at", "status", "reply", "updated_at"}
    for it in st["items"]:
        c.SentRequest(fr_id=it["fr_id"], at=it["at"], text="(사본)", kind_user="bug", status=it["status"],
                      reply=it["reply"], updated_at=it["updated_at"])
    assert bridge.call("rows")[0]["text"] == ""
    # 폐기하면 그 동료만 끊김(균일 응답 → frsubmit_key)
    adm.request("tokens", {"action": "revoke", "label": "c01"})
    with pytest.raises(gc.GasError) as e:
        col.request("status")
    assert e.value.code == "frsubmit_key"
    # 열쇠 바꾸기 → 옛 열쇠는 frinbox_key
    new_key = frgas.new_admin_key()
    assert adm.request("rotate", {"new_key": new_key}) == {"ok": True, "rotated": True}
    with pytest.raises(gc.GasError) as e2:
        adm.request("ping")
    assert e2.value.code == "frinbox_key"
    assert frgas.admin_client(EXEC, new_key, transport=httpx.MockTransport(tr)).request("ping")["ok"]


@needs_node
def test_round_trip_lock_busy_and_rate_codes(inbox):
    bridge, tr = inbox
    adm = frgas.admin_client(EXEC, ADMIN_KEY, transport=httpx.MockTransport(tr))
    tok = frgas.new_submit_token()
    adm.request("tokens", {"action": "add", "label": "c02", "token_sha": frgas.token_hash(tok)})
    col = frgas.colleague_client(EXEC, tok, transport=httpx.MockTransport(tr))
    bridge.call("advance", ms=2 * 3600_000)
    col.request("status")                              # 게으른 만료를 먼저 돌려 둔다
    bridge.call("lockfail", n=1)
    with pytest.raises(gc.GasError) as e:
        col.request("submit", {"req": {"kind_user": "feature", "text": "가상 요청"}})
    assert e.value.code == "frsubmit_busy"
    with pytest.raises(gc.GasError) as e2:
        col.request("submit", {"req": {"kind_user": "nope", "text": "가상 요청"}})
    assert e2.value.code == "frsubmit" and e2.value.server_code == "bad_request"
    assert bridge.call("rows") == []
