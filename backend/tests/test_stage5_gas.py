"""5단계 Apps Script 원본(app/attendee/gas/) 시험 — docs/stage5-design.md 4장·5장 R1~R19·9장.

- node 하네스 시험(backend/tests/gas/test_*.js)을 시험마다 하나씩 보인다. node가 없으면 건너뛴다.
- 정적 검사: 판·code_sha·크기 상수가 파이썬 원천(app/attendee/gas/__init__.py)과 같음, `<?!= ?>`는 ctxJson 한 곳,
  ALLOWALL 없음, 공개 함수 목록, 매니페스트, 계약 정규식(RID_RE·PAGE_ID_RE)과 같은 형식, 열 스키마(schemas.py).
- 교차 검사: 수식 무력화(neutral_ ↔ textsafe.neutralize_formula), 공개 토큰 해시, 유도 열쇠, 파이썬이 지은 개인
  서명 링크를 웹 앱이 받는지.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import pytest

from app import contracts as c
from app import textsafe
from app.attendee import gas
from app.attendee.gas import schemas
from app.roster.store import new_attendee_id

GAS_TESTS = Path(__file__).parent / "gas"


def _node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "node"
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


NODE = _node()
needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어 Apps Script 하네스 시험을 건너뜀")


def _list_node_tests() -> list[str]:
    if NODE is None:
        return ["(node 없음)"]
    out = subprocess.run([NODE, str(GAS_TESTS / "run.js"), "--list"], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def node_results() -> dict[str, dict]:
    if NODE is None:
        pytest.skip("node 없음")
    p = subprocess.run([NODE, str(GAS_TESTS / "run.js"), "--json"], capture_output=True, text=True, timeout=300)
    data = json.loads(p.stdout)
    return {r["name"]: r for r in data["results"]}


@needs_node
@pytest.mark.parametrize("name", _list_node_tests())
def test_gas_harness(node_results, name):
    r = node_results[name]
    assert r["ok"], r.get("error")


@needs_node
def test_gas_harness_covers_every_rule():
    """보안 규칙마다(웹 앱 쪽 R1~R11·R13·R19) node 시험이 하나 이상 있다."""
    names = " ".join(_list_node_tests())
    for rule in ("R1 ", "R2 ", "R3 ", "R4 ", "R5 ", "R6 ", "R7 ", "R8 ", "R9 ", "R10 ", "R11 ", "R13 ", "R19 "):
        assert rule in names, rule
    assert len(_list_node_tests()) >= 90


def _eval(req: dict) -> dict:
    p = subprocess.run([NODE, str(GAS_TESTS / "eval.js")], input=json.dumps(req), capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout)


# ---- 판·상수 ---------------------------------------------------------------------------------------

def test_version_lines_match_constants():
    assert gas.file_version("Code.gs") == gas.SCRIPT_VERSION
    assert gas.file_version("Page.html") == gas.PAGE_VERSION
    assert gas.read_file("Code.gs").split("\n", 1)[0] == f"// uou-event-helper script_version: {gas.SCRIPT_VERSION}"
    assert gas.read_file("Page.html").split("\n", 1)[0] == f"<!-- uou-event-helper page_version: {gas.PAGE_VERSION} -->"
    assert f"var SCRIPT_VERSION = {gas.SCRIPT_VERSION};" in gas.read_file("Code.gs")


def test_code_sha_is_stamped():
    """Code.gs를 고치고 `python -m app.attendee.gas --stamp`를 잊으면 여기서 걸린다."""
    assert gas.embedded_code_sha() == gas.code_sha()
    # 다른 글자 하나만 바뀌어도 해시가 달라진다
    src = gas.read_file("Code.gs")
    assert gas.code_sha(src.replace("var APP = ", "var APP  = ", 1)) != gas.code_sha()


def test_page_sha_matches_file_bytes():
    import hashlib
    assert gas.page_sha() == hashlib.sha256((gas.GAS_DIR / "Page.html").read_bytes()).hexdigest()


@needs_node
def test_code_constants_equal_python_constants():
    k = _eval({"consts": True})["consts"]
    assert k["SCRIPT_VERSION"] == gas.SCRIPT_VERSION and k["SCHEMA_VERSION"] == gas.SCHEMA_VERSION
    assert k["APP"] == gas.APP_NAME and k["CODE_SHA"] == gas.code_sha() == gas.CODE_SHA
    assert k["CONFIG_FMT"] == gas.CONFIG_FMT
    assert k["SIG"] == {
        "exportW": gas.SIG_EXPORT_W, "exportH": gas.SIG_EXPORT_H, "padMinW": gas.SIG_PAD_MIN_W, "padMinH": gas.SIG_PAD_MIN_H,
        "minW": gas.SIG_MIN_W, "minH": gas.SIG_MIN_H, "maxW": gas.SIG_MAX_W, "maxH": gas.SIG_MAX_H, "maxChars": gas.SIG_MAX_CHARS,
    }
    assert k["LIMITS"] == gas.LIMITS
    assert k["PROP_MAX_BYTES"] == gas.PROP_MAX_BYTES
    assert (k["RENDER_MIN_MS"], k["RENDER_MAX_MS"]) == (gas.RENDER_MIN_SEC * 1000, gas.RENDER_MAX_SEC * 1000)
    assert k["RESIGN_MAX"] == gas.RESIGN_MAX
    assert (k["EXPORT_DEFAULT"], k["EXPORT_MAX"], k["PURGE_RIDS_MAX"]) == (gas.EXPORT_PAGE_DEFAULT, gas.EXPORT_PAGE_MAX, gas.PURGE_RIDS_MAX)
    assert (k["PREV_GRACE_H"], k["PREV_GRACE_MAX_H"]) == (gas.PREV_GRACE_HOURS, gas.PREV_GRACE_MAX_HOURS)
    assert (k["LOCK_MS"], k["DEFAULT_MAX"]) == (gas.LOCK_MS, gas.DEFAULT_MAX_RESPONSES)
    assert k["ACCESS"] == gas.ACCESS_TO_KIND and k["TAB"] == gas.TAB_PREFIX
    assert tuple(k["PAGE_KINDS"]) == gas.PAGE_KINDS == tuple(get_args(c.PageKind))
    assert set(k["TAB"]) == set(c.RESPONSE_PAGE_KINDS), "시트 탭은 응답을 받는 종류만(info 없음)"
    assert k["KIND_LABEL"]["info"] == "안내"


@needs_node
def test_info_limits_equal_contract_models():
    """웹 앱 소개 내용 검사(부록 A-1) 글자·개수 상한이 contracts.EventPage* 모델과 같다(행사 사실 칸은 웹 앱 쪽 상한)."""
    k = _eval({"consts": True})["consts"]
    L, M = k["INFO_LIMITS"], k["INFO_MAX"]

    def ml(model, name):
        return next(m.max_length for m in model.model_fields[name].metadata if hasattr(m, "max_length"))
    assert L["headline"] == ml(c.EventPageInputs, "headline") and L["fee"] == ml(c.EventPageInputs, "fee")
    assert L["status_note"] == ml(c.EventPageInputs, "status_note") and L["intro"] == ml(c.EventPageInputs, "intro")
    assert M["notices"] == ml(c.EventPageInputs, "notices") and L["notice"] == ml(c.EventPageNotice, "text")
    for name in ("address", "parking", "transit", "arrive_by", "bring", "etc"):
        assert L[name] == ml(c.EventPageDirections, name), name
    assert L["url"] == ml(c.EventPageDirections, "map_url") == ml(c.EventPageLink, "url")
    assert M["links"] == ml(c.EventPageDirections, "links") and L["link_name"] == ml(c.EventPageLink, "name")
    assert L["apply_url"] >= ml(c.EventPageInputs, "apply_url"), "외부 주소·모집 공개 주소가 모두 들어가야 함"
    assert tuple(k["EVENT_STATUSES"]) == get_args(c.EventStatus)


def test_page_fragments_cut_cleanly():
    """로컬 HTML 판이 잘라 쓰는 Page.html 조각(부록 A-3): 표식 하나씩, :root 한 줄, info-js에 두 함수."""
    page = gas.read_file("Page.html")
    for a, b in gas.PAGE_MARKERS.values():
        assert page.count(a) == 1 and page.count(b) == 1 and page.index(a) < page.index(b)
    root = gas.page_fragment("root")
    assert root.startswith(":root{") and root.endswith("}") and "--acc:#006B3C" in root
    css = gas.page_fragment("info_css")
    assert ".ip-hero" in css and "http" not in css
    js = gas.page_fragment("info_js")
    assert "function infoState(I, nowMs)" in js and "function applyInfoState(doc, I, nowMs)" in js
    assert "CTX" not in js and "el(" not in js.replace("Del(", ""), "바깥 맥락·함수에 기대지 않음"


@needs_node
def test_code_columns_equal_export_schema():
    k = _eval({"consts": True})["consts"]
    for kind in ("apply", "sign", "survey"):
        assert tuple(k["COLS"][kind]) == schemas.columns(gas.SCHEMA_VERSION, kind)
    assert schemas.matches(1, "sign", list(schemas.columns(1, "sign", with_sig=False)), with_sig=False)
    assert not schemas.matches(2, "apply", list(schemas.columns(1, "apply")))
    assert not schemas.matches(True, "apply", list(schemas.columns(1, "apply")))
    assert not schemas.matches(1, "apply", list(schemas.columns(1, "apply"))[:-1])
    surv = list(schemas.survey_export_columns(1, ["s1", "s2", "t1"], {"s1"}))
    assert surv == ["rid", "seq", "sid", "at", "test", "group", "s1", "why_s1", "s2", "t1", "consent_version"]
    assert schemas.matches(1, "survey", surv)
    assert not schemas.matches(1, "survey", surv[:6] + ["c1"] + surv[-1:])
    assert not schemas.matches(1, "survey", surv[:6] + ["s1", "s1"] + surv[-1:])


@needs_node
def test_code_formats_equal_contract_formats():
    """웹 앱의 e·rid·ref 형식이 로컬 계약(R19)과 같다."""
    k = _eval({"consts": True})["consts"]
    assert k["E_RE"] == c.PAGE_ID_RE.pattern
    assert k["RID_RE"] == c.RID_RE.pattern
    ref = re.compile(k["REF_RE"])
    assert all(ref.fullmatch(new_attendee_id()) for _ in range(50))
    assert c.ACCESS_PARAM == {"apply": "a", "sign": "s", "kiosk": "k", "survey": "v", "info": "i"}
    assert {v: gas.ACCESS_TO_KIND[v] for v in c.ACCESS_PARAM.values()} == {"a": "apply", "s": "sign", "k": "sign", "v": "survey", "i": "info"}
    assert set(gas.ACCESS_TO_KIND.values()) == set(gas.PAGE_KINDS)


# ---- 화면 원본 정적 검사(4-4·4-6) -------------------------------------------------------------------

def test_page_template_only_ctxjson_scriptlet():
    page = gas.read_file("Page.html")
    assert page.count("<?") == 1, "템플릿 구문은 <?!= ctxJson ?> 한 곳뿐"
    assert re.search(r"<script id=\"ctx\" type=\"application/json\"><\?!= ctxJson \?></script>", page)
    assert "innerHTML = '" not in page.replace("innerHTML = ''", ""), "innerHTML에 값을 넣지 않는다(textContent만)"


def test_page_has_no_external_resources_and_uses_ctx_sig():
    page = gas.read_file("Page.html")
    # CDN·웹 글꼴·이미지 없음(4-6). 바깥 주소는 소개 화면 '구글 캘린더에 추가' 링크 하나뿐(자원이 아니라 사람이 누르는 링크, 5-4)
    assert "http://" not in page
    assert page.replace("https://calendar.google.com/calendar/render?", "").count("https://") == 0
    assert "<base target=\"_top\">" in page
    for literal in ("45000", "1200", "padMinW: 1", "exportW: 6"):
        assert literal not in page, f"서명 크기 상수를 박지 않는다: {literal}"
    for key in ("SIGC.exportW", "SIGC.exportH", "SIGC.padMinW", "SIGC.padMinH", "SIGC.maxChars"):
        assert key in page
    assert "touch-action:none" in page and "setPointerCapture" in page
    # 동의 상자는 미리 체크하지 않는다(2-8)
    assert not re.search(r"type: 'checkbox'[^)]*checked", page)


def test_code_security_static():
    code = gas.read_file("Code.gs")
    assert "@OnlyCurrentDoc" in code.split("*/", 1)[0]
    assert "ALLOWALL" not in code, "setXFrameOptionsMode(ALLOWALL) 금지(4-6)"
    assert ".setValue(" not in code and ".appendRow(" not in code, "R5: setValues만"
    assert "Logger.log" not in code and "console." not in code, "실행 기록에 값을 남기지 않는다"
    assert "getDocumentLock" not in code, "웹 앱에서는 getScriptLock(4-5)"
    assert "DriveApp" not in code and "UrlFetchApp" not in code and "MailApp" not in code and "GmailApp" not in code
    public = sorted(set(re.findall(r"^function ([A-Za-z0-9]+)\(", code, re.M)))
    assert public == ["doGet", "doPost", "installTrigger", "purgeExpired", "submit"], public
    assert "tryLock(LOCK_MS)) {" in code or "!lock.tryLock(LOCK_MS)" in code


def test_manifest():
    m = json.loads(gas.read_file("appsscript.json"))
    assert m["timeZone"] == gas.TIMEZONE == "Asia/Seoul"
    assert m["runtimeVersion"] == "V8"
    assert m["webapp"] == {"executeAs": "USER_DEPLOYING", "access": "ANYONE_ANONYMOUS"}
    assert "oauthScopes" not in m, "범위는 @OnlyCurrentDoc로 좁힌다(4-1)"
    assert m.get("exceptionLogging") == "NONE"


def test_script_files_have_no_secrets():
    files = gas.script_files()
    assert set(files) == set(gas.FILES)
    blob = "\n".join(files.values())
    assert "ADMIN_KEY'" in blob                 # 속성 이름만
    assert not re.search(r"ADMIN_KEY['\"]?\s*[:=]\s*['\"][A-Za-z0-9_-]{20,}", blob)
    with pytest.raises(ValueError):
        gas.read_file("../contracts.py")


# ---- 교차 검사 ---------------------------------------------------------------------------------------

NEUTRAL_CORPUS = [
    "=1+1", "+1", "-1", "@SUM(1)", "＝1+1", "＋1", "－1", "＠1", " =1+1", "\t=1", "\r=1", "\n=1", "\n가상", "'=1", " 가상01",
    "가상=1", "", "가상01", " =1", "　+1", "  　 -1", "=HYPERLINK(\"https://evil.example.com\")", "010-0000-0001",
]


@needs_node
def test_neutral_matches_textsafe():
    """R5(웹 앱)와 R18(로컬 CSV·XLSX)이 같은 규칙이다."""
    got = _eval({"neutral": NEUTRAL_CORPUS})["neutral"]
    assert got == [textsafe.neutralize_formula(s) for s in NEUTRAL_CORPUS]


@needs_node
def test_token_hash_matches():
    toks = [gas.new_public_token() for _ in range(5)] + ["가상토큰"]
    r = _eval({"sha256": toks})
    assert r["sha256"] == [gas.token_hash(t) for t in toks] == r["sha256_harness"]
    assert all(len(gas.new_public_token()) == 22 for _ in range(20))


@needs_node
@pytest.mark.parametrize("purpose,v", [("link", 3), ("dedupe", None), ("render", None)])
def test_derive_key_matches(purpose, v):
    admin = "A" * 43
    r = _eval({"derive": {"admin": admin, "purpose": purpose, "e": "pTest00001", "v": v}})
    assert r["derive"] == gas.derive_key(admin, purpose, "pTest00001", v).hex()


@needs_node
def test_python_personal_link_opens_webapp_page():
    """로컬이 지은 개인 서명 링크(gas.personal_link_params)를 웹 앱이 받고, ref를 바꾸면 거부한다."""
    admin = gas.new_public_token() + gas.new_public_token()      # 44자(시험용, 키체인에 넣지 않음)
    params = gas.personal_link_params(admin, "pTest00001", "a_0123456789ab", datetime.now(timezone.utc) + timedelta(hours=2), 1)
    r = _eval({"link": {"admin": admin, "e": "pTest00001", "v": 1, "params": params, "tamper": True}})
    assert r["link_ok"] is True
    assert r["link_tamper_ok"] is False
    assert params["p"] == "s" and len(params["s"]) == 22


def test_personal_link_helpers():
    with pytest.raises(ValueError):
        gas.exp_minutes(datetime(2026, 12, 4, 14, 0))
    at = datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc)
    assert int(gas.exp_minutes(at), 36) == int(at.timestamp() // 60)
    with pytest.raises(ValueError):
        gas.derive_key("x" * 43, "admin", "pTest00001")
    a = gas.personal_link_sig("x" * 43, "pTest00001", "a_0123456789ab", "abc", 1)
    assert a != gas.personal_link_sig("x" * 43, "pTest00001", "a_0123456789ab", "abc", 2)
    assert a != gas.personal_link_sig("y" * 43, "pTest00001", "a_0123456789ab", "abc", 1)


# ---- 통합 대조: client 갈래 코드(app/attendee/config·webapp·validate)와 웹 앱 원본이 같은 형식을 쓰는가 -------------

@needs_node
def test_roundtrip_with_local_config_client_parsers_and_validator():
    """로컬 build_page_config 본문을 웹 앱이 그대로 받고, 웹 앱 응답을 로컬 parse_*·validate_export가 그대로 읽는다."""
    from app.attendee import config as pc
    from app.attendee import tokens as tk
    from app.attendee import validate as vd
    from app.attendee import webapp as wa
    from app.contracts import AttendeePageSettings, EsignInputs, RecruitPageInputs, RecruitQuestion, SurveyInputs, SurveyQuestion
    from app.events.schema import Event

    kst = timezone(timedelta(hours=9))
    now = datetime.now(kst)
    event = Event.model_validate(dict(
        id="ev_test0001", title="가상 공유회", starts_at=now + timedelta(days=10), ends_at=now + timedelta(days=10, hours=3),
        venue={"name": "가상관 101호"}, organizer={"department": "가상학과"}, created_at=now, updated_at=now))
    settings = AttendeePageSettings(google_contact="가상 개인정보 문의 경로")
    rec, _ = tk.ensure_tokens(RecruitPageInputs(deadline=now + timedelta(days=5), capacity=40, questions=[
        RecruitQuestion(id="q1", label="관심 분야", kind="choice", options=["가", "나"])]), "recruit_page", now=now)
    page_id = rec.page_id
    sig, _ = tk.ensure_tokens(EsignInputs(page_id=page_id, kiosk=True, personal_links=True), "esign", now=now)
    sur, _ = tk.ensure_tokens(SurveyInputs(page_id=page_id, questions=[
        SurveyQuestion(id="s1", kind="scale5", label="만족", low_reason=True), SurveyQuestion(id="t1", kind="text", label="의견")]),
        "survey", now=now)
    bodies = [
        pc.build_page_config("recruit_page", event, rec, settings, contact="가상학과 052-000-0000", status="test"),
        pc.build_page_config("esign", event, sig, settings, contact="가상학과 052-000-0000", roster_count=10, status="test"),
        pc.build_page_config("survey", event, sur, settings, contact="가상학과 052-000-0000", status="test"),
    ]
    rotated = tk.rotate_public_token(rec, "apply", now=now)
    rot_prev = rotated.prev_tokens[0]
    admin = tk.new_admin_key()                    # 시험용(키체인에 넣지 않음)
    r = _eval({"roundtrip": {
        "admin": admin, "e": page_id, "configs": bodies,
        "tokens": {"a": rec.tokens["apply"], "s": sig.tokens["sign"], "k": sig.tokens["kiosk"], "v": sur.tokens["survey"]},
        "posts_after": [
            {"op": "rotate", "e": page_id, "access": "a", "token_sha": tk.token_hash(rotated.tokens["apply"]),
             "prev_sha": tk.token_hash(rot_prev.token), "prev_until": rot_prev.until.isoformat()},
            {"op": "close", "e": page_id, "kind": "survey"},
        ],
    }})
    assert all(c["ok"] for c in r["configs"]), r["configs"]
    assert [x["code"] for x in r["submits"]] == ["ok", "ok", "ok", "ok"], r["submits"]
    ping = wa.parse_ping(r["ping"])
    assert wa.same_version(ping, wa.expected()) and ping.trigger is False
    assert [f for f in wa.version_findings(ping, wa.expected()) if f.level == "오류"] == []
    assert not wa.version_findings(ping, wa.expected()), "code_sha·page_sha·tz까지 같음"
    cnt = wa.parse_count(r["count"])
    assert cnt.counts == {"apply": 1, "sign": 2, "survey": 1} and cnt.valid == 0      # 시험 행은 유효 신청에 들지 않음
    for kind, n in (("apply", 1), ("sign", 2), ("survey", 1)):
        page = wa.parse_export(r["exports"][kind], limit=100)
        v = vd.validate_export(page, kind)
        assert (len(v.rows), v.quarantined) == (n, []), (kind, v.quarantined)
        assert all(row.test for row in v.rows)
        if kind == "sign":
            assert all(row.sig is not None for row in v.rows)
            assert sorted(row.values["access"] for row in v.rows) == ["kiosk", "shared"]
    assert r["exports"]["survey"]["columns"][6:9] == ["s1", "why_s1", "t1"]
    assert [a["ok"] for a in r["after"]] == [True, True]
    wa.parse_purge({"ok": True, "e": page_id, "kind": "apply", "deleted": 1, "remaining": 0})
