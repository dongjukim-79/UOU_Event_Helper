"""5단계 통합 시험 — 실제 Code.gs(node 하네스)를 웹 앱 자리에 두고 로컬 앱 API를 끝까지 돌린다(docs/stage5-design.md
1-2 완료 조건 1·2·3·6·7·8, 4-7, 7-2, 9장).

- 웹 앱: tests/gas/bridge.js가 Code.gs를 node vm에 한 번 띄워 둔다. httpx 가짜 transport가 POST /exec 본문 원문을 그대로
  doPost에 넘기고, 실제 Apps Script처럼 302 → script.googleusercontent.com GET으로 응답을 돌려준다. 참석자 화면 열기·
  제출도 같은 다리로 한다(앱이 지은 공개 주소의 e·p·t를 그대로 씀).
- 로컬: main.create_app이 등록한 5단계 라우터 그대로(시험이 라우터를 따로 넣지 않는다). 메모리 키체인, 임시 폴더.
- op별 요청 인자·응답 키를 한 표(OP_TABLE)로 두고, webapp.py가 보내는 본문과 Code.gs가 돌려준 응답을 그 표로 대조한다.

실제 구글·clasp·gmail에 접속하지 않는다. 값은 모두 지어낸 것이다(가상NN, example.com, 010-0000-xxxx).
node가 없으면 건너뛴다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import secrets as secret_store
from app import settings as settings_mod
from app.attendee import esign, pages, webapp
from app.attendee import survey as sv
from app.contracts import AttendeePageSettings, Settings
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.modules.registry import ENV_MODULES
from app.privacy import purge as pg
from app.roster import store as rs

GAS_TESTS = Path(__file__).parent / "gas"
KST = timezone(timedelta(hours=9))
DEPLOY = "AKfycbx" + "I" * 65
EXEC = f"https://script.google.com/macros/s/{DEPLOY}/exec"
ECHO = "https://script.googleusercontent.com/macros/echo?user_content_key=int&lib=gas"
KEY = "I" * 21 + "_" + "i" * 21            # 43자 시험 열쇠(지어낸 값, 메모리 키체인에만)
TOKEN = "test-token-integration-01"
BASE = "http://127.0.0.1:8765"
# 행사: 30일 뒤 14:00~17:00(8일이면 모집 마감 기본이 업무일 계산으로 이미 지나는 날이 있었다). 모집 마감 기본(D-7 18:00)이 지금보다 뒤라 모집을 먼저 돌리고, 웹 앱 시계를 행사 날로 옮겨 서명·만족도
START = (datetime.now(KST) + timedelta(days=30)).replace(hour=14, minute=0, second=0, microsecond=0)


def _node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "node"
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


NODE = _node()
pytestmark = pytest.mark.skipif(NODE is None, reason="node가 없어 Apps Script 통합 시험을 건너뜀")

# ---- op별 계약 표: Code.gs(doPost) ↔ webapp.py ------------------------------------------------
# req: webapp.py가 보내는 본문 키(key·op 제외) — 이 밖의 키를 보내면 안 된다
# resp: Code.gs 응답에 반드시 있어야 하는 키(webapp.py 모델이 읽는 칸 전부). exact면 키 집합이 정확히 같아야 한다
OP_TABLE: dict[str, dict] = {
    "ping": {"req": set(), "resp": {"ok", "app", "script_version", "code_sha", "page_version", "page_sha", "tz", "trigger",
                      "prop_bytes", "prop_quota", "prop_full"}},
    "config": {"req": {"e", "page", "status", "settings", "questions"}, "resp": {"ok", "e", "page", "status"}},
    "close": {"req": {"e", "kind"}, "resp": {"ok", "e", "kind", "status"}},
    "count": {"req": {"e", "ack_log"}, "resp": {"ok", "counts", "valid", "busy", "log", "log_at", "log_acked"}},
    "export": {"req": {"e", "kind", "after_seq", "limit", "with_sig"},
               "resp": {"ok", "schema_version", "columns", "rows", "next_seq"}, "exact": True},
    "purge": {"req": {"e", "kind", "rids", "all", "confirm"}, "resp": {"ok", "deleted", "remaining"}},
    "rotate": {"req": {"e", "access", "token_sha", "prev_sha", "prev_until"}, "resp": {"ok", "e", "access"}},
}
# config.settings 공통 칸(build_page_config) — Code.gs가 받는 칸과 같아야 한다(4-2)
SETTINGS_KEYS = {"fmt", "kind", "facts", "window", "max", "rate", "purge_by", "under14", "tokens", "prev", "consent"}
KIND_SETTINGS = {"apply": "apply", "sign": "sign", "survey": "survey"}


def test_op_table_matches_client_models():
    """표의 응답 키가 webapp.py 응답 모델의 칸과 같다(모델을 고치면 표도 고쳐야 시험이 지남)."""
    assert OP_TABLE["ping"]["resp"] - {"ok"} == set(webapp.PingResult.model_fields)
    assert OP_TABLE["count"]["resp"] - {"ok"} == set(webapp.CountResult.model_fields)
    assert OP_TABLE["export"]["resp"] == set(webapp.ExportPage.model_fields)
    assert OP_TABLE["purge"]["resp"] - {"ok"} == set(webapp.PurgeResult.model_fields)
    assert set(OP_TABLE) == set(webapp.OPS)


# ---- 다리 -------------------------------------------------------------------------------

class Bridge:
    """Code.gs 하네스 프로세스 하나. 한 줄 요청 → 한 줄 응답(잠금으로 차례 지킴 — 앱은 스레드에서 부른다)."""

    def __init__(self, admin: str):
        self.p = subprocess.Popen([NODE, str(GAS_TESTS / "bridge.js")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding="utf-8", cwd=str(GAS_TESTS))
        self.lock = threading.Lock()
        self.call("init", admin=admin)

    def call(self, cmd: str, **kw):
        with self.lock:
            assert self.p.stdin and self.p.stdout
            self.p.stdin.write(json.dumps({"cmd": cmd, **kw}, ensure_ascii=False) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("다리가 끝났습니다: " + (self.p.stderr.read() if self.p.stderr else ""))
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

    # 참석자 쪽
    def submit(self, link: str, body: dict, **extra) -> dict:
        q = {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}
        return self.call("submit", params={**q, **extra}, body=body)

    def advance(self, ms: int) -> None:
        self.call("advance", ms=ms)


class GasTransport:
    """POST /exec(본문 = 관리 요청 원문) → Code.gs doPost → 302 → GET echo로 JSON. 오간 본문·응답을 남긴다(대조용)."""

    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self.log: list[tuple[dict, dict]] = []
        self._pending: dict | None = None
        self._lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.host == "script.google.com":
            raw = request.content.decode("utf-8")
            resp = self.bridge.call("post", body=raw)
            with self._lock:
                self._pending = resp
                self.log.append((json.loads(raw), resp))
            return httpx.Response(302, headers={"Location": ECHO})
        if request.method == "GET" and request.url.host == "script.googleusercontent.com":
            assert not request.content       # 본문 없는 GET(4-7)
            with self._lock:
                return httpx.Response(200, json=self._pending,
                                      headers={"content-type": "application/json; charset=utf-8"})
        return httpx.Response(404)

    def of(self, op: str) -> list[tuple[dict, dict]]:
        return [(b, r) for b, r in self.log if b.get("op") == op]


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


@pytest.fixture
def bridge():
    b = Bridge(KEY)
    yield b
    b.close()


@pytest.fixture
def gas(bridge):
    return GasTransport(bridge)


@pytest.fixture
def app(tmp_path, gas):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root), attendee_pages=AttendeePageSettings(
        webapp_url=EXEC, google_contact="https://example.com/privacy-contact", rate_per_min=600)), cfg)
    secret_store.set_secret(secret_store.webapp_key(), KEY)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.webapp_transport = httpx.MockTransport(gas)
    a.state.roster_staging_dir = tmp_path / "cache" / "roster_staging"
    a.state.root = root
    return a


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


EVENT = {
    "title": "가상 통합 공유회", "kind": "공유회", "purpose": "성과 공유", "summary": "가상 성과를 나눕니다.",
    "starts_at": START.isoformat(), "ends_at": (START + timedelta(hours=3)).isoformat(),
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "가상학과"},
}
CONSENT = {"collect": True, "contact": True, "parking": False, "abroad": True, "age14": True}


async def _job(client, app, r) -> dict:
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "attendee_page"
    await manager_for(app).drain(timeout=20)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done", done
    return job


async def _put(client, eid, module, inputs: dict) -> dict:
    cur = (await client.get(f"/api/events/{eid}/pages/{module}/inputs")).json()
    r = await client.put(f"/api/events/{eid}/pages/{module}/inputs", json={"inputs": inputs, "base_sha256": cur["sha256"]})
    assert r.status_code == 200, r.text
    return r.json()


def _apply(name: str, phone: str, subs: list[str]) -> dict:
    return {"fields": {"name": name, "affiliation": "가상기관", "position": "", "phone": phone, "email": "",
                       "car_plate": "", "attendance": "", "sub_events": subs, "q": {"q1": "가상A"}},
            "consent": CONSENT}


def _sign(bridge: Bridge, name: str) -> dict:
    return {"fields": {"name": name, "affiliation": "가상기관", "position": ""},
            "signature": bridge.call("png", w=240, h=90), "consent": {"abroad": True, "age14": True}}


def _check_wire(gas: GasTransport) -> None:
    """오간 모든 관리 요청·응답을 OP_TABLE로 대조한다."""
    seen = set()
    for body, resp in gas.log:
        op = body["op"]
        seen.add(op)
        spec = OP_TABLE[op]
        args = set(body) - {"key", "op"}
        assert args <= spec["req"], (op, args - spec["req"])
        assert resp.get("ok") is True, (op, resp)
        keys = set(resp)
        if spec.get("exact"):
            assert keys == spec["resp"], (op, keys ^ spec["resp"])
        else:
            assert spec["resp"] <= keys, (op, spec["resp"] - keys)
        if op == "config":
            st = body["settings"]
            assert SETTINGS_KEYS <= set(st) and KIND_SETTINGS[body["page"]] in st
            # 완료 조건 6: 보낸 페이지 설정에 명단 값(이름·전화) 0건
            raw = json.dumps({k: v for k, v in body.items() if k != "key"}, ensure_ascii=False)
            for v in ("가상01", "가상02", "010-0000-0101", "010-0000-0102", KEY):
                assert v not in raw, "config 본문에 명단 값·열쇠(key 칸 밖)"
    assert {"ping", "config", "close", "count", "export", "purge"} <= seen


def _check_wire_ops(gas: GasTransport) -> None:
    for body, resp in gas.log:
        assert set(body) - {"key", "op"} <= OP_TABLE[body["op"]]["req"]
        assert OP_TABLE[body["op"]]["resp"] <= set(resp)


# ---- 끝까지 한 번 --------------------------------------------------------------------------

async def test_full_flow_against_real_code_gs(client, app, bridge, gas):
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = app.state.root / r.json()["folder"]

    # ---- 연결 시험(2-4 걸음 6): 실제 Code.gs ping이 앱이 기대하는 판·sha·시간대와 같다 ----
    chk = (await client.get("/api/attendee-pages/check")).json()
    assert chk["reachable"] is True and chk["access"] == "ok", chk
    assert chk["script_version"] == chk["expected_version"] and chk["code_sha_ok"] is True and chk["timezone_ok"] is True
    assert [f for f in chk["findings"] if f["level"] == "오류"] == []

    # ---- 모집: 올리기(test) → 시험 신청 → 가져오기 → 접수 열기 → 실제 신청 2건 → 가져오기 → 확정 ----
    await _put(client, eid, "recruit_page", {"capacity": 10, "sub_events": ["오찬"],
                                            "questions": [{"id": "q1", "label": "관심 분야", "kind": "choice",
                                                           "options": ["가상A", "가상B"]}]})
    v = (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).json()
    assert v["status"] == "test", v
    link = v["links"]["apply"]
    assert bridge.submit(link, _apply("가상시험", "010-0000-0100", []))["code"] == "ok"
    job = await _job(client, app, await client.post(f"/api/events/{eid}/pages/recruit_page/pull"))
    res = (await client.get(f"/api/events/{eid}/pages/recruit_page/pull/{job['id']}")).json()
    assert res["test_checked"] is True and res["import_id"] is None
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/status", json={"status": "open"})
    assert r.status_code == 200, r.text
    assert bridge.submit(link, _apply("가상01", "010-0000-0101", ["오찬"]))["code"] == "ok"
    assert bridge.submit(link, _apply("가상02", "010-0000-0102", []))["code"] == "ok"
    job = await _job(client, app, await client.post(f"/api/events/{eid}/pages/recruit_page/pull"))
    res = (await client.get(f"/api/events/{eid}/pages/recruit_page/pull/{job['id']}")).json()
    pv = res["preview"]
    assert res["import_id"] and pv["file_kind"] == "webapp"
    rev = (await client.get(f"/api/events/{eid}/roster")).json()["revision"]
    r = await client.post(f"/api/events/{eid}/roster/imports/{res['import_id']}/commit",
                          json={"mapping": pv["mapping"], "base_revision": rev})
    assert r.status_code == 200, r.text
    roster = rs.read(folder)
    people = {a.name: a for a in roster.attendees}
    assert set(people) == {"가상01", "가상02"}
    # Code.gs는 부대행사·여럿 고르기 답을 JSON 배열 글로 낸다 → 대상군이 '오찬'(괄호·따옴표 없이)
    assert people["가상01"].tags[:1] == ["오찬"] and "가상A" in people["가상01"].tags
    assert people["가상01"].consent.get("수집") == "동의" and people["가상01"].consent.get("연락") == "동의"
    src = next(s for s in roster.sources if s.file_kind == "webapp")
    assert src.page_id and src.last_seq and src.last_seq >= 3
    # 확정 뒤 구글 쪽 원본 삭제(완료 조건 7): op=count 0, 삭제 기록 remote:webapp(confirm)
    v = (await client.get(f"/api/events/{eid}/pages/recruit_page/count")).json()
    assert v["remote_count"] == 0, v
    recs = pg.read_records(folder)
    assert any(x.remote_trigger == "confirm" and x.counts.get("apply") for x in recs)

    # ---- 전자서명: 올리기(test) → 웹 앱 시계를 행사 날 14:10으로 → 시험 서명 → 가져오기 → 열기 → 서명 2건 ----
    await _put(client, eid, "esign", {"shared_qr": True, "kiosk": True})
    v = (await client.post(f"/api/events/{eid}/pages/esign/publish")).json()
    assert v["status"] == "test" and set(v["links"]) == {"sign", "kiosk"}, v
    now = datetime.now(KST)
    bridge.advance(int(((START + timedelta(minutes=10)) - now).total_seconds() * 1000))
    sign_link = v["links"]["sign"]
    assert bridge.submit(sign_link, _sign(bridge, "가상시험"))["code"] == "ok"
    await _job(client, app, await client.post(f"/api/events/{eid}/pages/esign/pull", json={}))
    assert esign.read_inputs(folder).test_checked_at is not None
    r = await client.put(f"/api/events/{eid}/pages/esign/status", json={"status": "open"})
    assert r.status_code == 200, r.text
    assert bridge.submit(sign_link, _sign(bridge, "가상01"))["code"] == "ok"
    assert bridge.submit(v["links"]["kiosk"], _sign(bridge, "외부01"))["code"] == "ok"
    await _job(client, app, await client.post(f"/api/events/{eid}/pages/esign/pull", json={}))
    recs_view = (await client.get(f"/api/events/{eid}/pages/esign/records")).json()
    assert recs_view["counts"]["matched"] == 1 and recs_view["counts"]["offlist"] == 1, recs_view["counts"]
    matched = next(x for x in recs_view["records"] if x["match"] == "matched")
    assert matched["attendee_id"] == people["가상01"].id and matched["access"] == "shared"
    png = await client.get(f"/api/events/{eid}/pages/esign/sig/{matched['rid']}.png")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    assert (await client.get(f"/api/events/{eid}/pages/esign/count")).json()["remote_count"] == 0
    svg = await client.get(f"/api/events/{eid}/pages/esign/qr/sign.svg")
    assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg")

    # ---- 만족도: 기본 7문항 → 올리기(test) → 시험 응답 → 가져오기 → 열기 → 응답 2건 → 가져오기 → 집계 ----
    tmpl = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    assert tmpl["saved"] is False and len(tmpl["inputs"]["questions"]) == 8
    qs = tmpl["inputs"]["questions"]
    scales = [q["id"] for q in qs if q["kind"] == "scale5"]
    await _put(client, eid, "survey", {"questions": qs, "window": {"opens_at": (START - timedelta(hours=1)).isoformat()}})
    v = (await client.post(f"/api/events/{eid}/pages/survey/publish")).json()
    assert v["status"] == "test", v
    s_link = v["links"]["survey"]
    ans = lambda n: {"fields": {"group": "학생", "answers": {**{s: n for s in scales}, "t1": "가상 의견"}}}  # noqa: E731
    assert bridge.submit(s_link, ans(3))["code"] == "ok"
    job = await _job(client, app, await client.post(f"/api/events/{eid}/pages/survey/pull", json={}))
    res = (await client.get(f"/api/events/{eid}/pages/survey/pull/{job['id']}")).json()
    assert res["test_checked"] is True and res["summary"]["responses"] == 0
    assert (await client.put(f"/api/events/{eid}/pages/survey/status", json={"status": "open"})).status_code == 200
    assert bridge.submit(s_link, ans(5))["code"] == "ok"
    assert bridge.submit(s_link, ans(4))["code"] == "ok"
    job = await _job(client, app, await client.post(f"/api/events/{eid}/pages/survey/pull", json={}))
    res = (await client.get(f"/api/events/{eid}/pages/survey/pull/{job['id']}")).json()
    assert res["summary"]["responses"] == 2 and res["summary"]["mean5"] == 4.5 and res["remaining"] == 0
    summary = (await client.get(f"/api/events/{eid}/pages/survey/summary")).json()
    assert summary["responses"] == 2 and summary["score100"] == 90.0
    assert sv.read_summary(folder) is not None

    # ---- 닫기(판 무관 op=close), 개인정보 화면의 구글 쪽 남은 응답 ----
    for module in ("recruit_page", "esign", "survey"):
        r = await client.put(f"/api/events/{eid}/pages/{module}/status", json={"status": "closed"})
        assert r.status_code == 200 and r.json()["status"] == "closed", (module, r.text)
    priv = (await client.get(f"/api/events/{eid}/privacy")).json()
    assert priv["remote_counts"] == {"recruit_page": 0, "esign": 0, "survey": 0}

    _check_wire(gas)


async def test_expired_log_is_recorded_once_and_acked(client, app, bridge, gas):
    """웹 앱이 기한 만료로 스스로 지운 기록(log:<e>)을 [새로 보기]가 삭제 기록(expired)으로 옮기고 ack한다(2-9, 질문 9)."""
    r = await client.post("/api/events", json=EVENT)
    eid = r.json()["event"]["id"]
    folder = app.state.root / r.json()["folder"]
    tmpl = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    qs = tmpl["inputs"]["questions"]
    await _put(client, eid, "survey", {"questions": qs, "window": {"opens_at": (START - timedelta(days=9)).isoformat()}})
    v = (await client.post(f"/api/events/{eid}/pages/survey/publish")).json()
    scales = [q["id"] for q in qs if q["kind"] == "scale5"]
    assert bridge.submit(v["links"]["survey"], {"fields": {"group": "학생", "answers": {s: 4 for s in scales}}})["code"] == "ok"
    # 삭제 기한(종료 + 7일 + 7일)을 넘김 — 다음 관리 요청에서 게으른 만료가 지운다
    bridge.advance(int(((START + timedelta(days=16)) - datetime.now(KST)).total_seconds() * 1000))
    v1 = (await client.get(f"/api/events/{eid}/pages/survey/count")).json()
    assert v1["remote_count"] == 0
    expired = [x for x in pg.read_records(folder) if x.remote_trigger == "expired"]
    assert len(expired) == 1 and expired[0].counts == {"survey": 1}
    assert any(b.get("ack_log") for b, _ in gas.of("count"))
    await client.get(f"/api/events/{eid}/pages/survey/count")
    assert len([x for x in pg.read_records(folder) if x.remote_trigger == "expired"]) == 1   # 두 번 옮기지 않음
    _, last = gas.of("count")[-1]
    assert last["log"] == []                                                                   # 웹 앱 쪽 기록 지워짐


async def test_rotate_keeps_old_token_for_grace_then_new_link_works(client, app, bridge, gas):
    """공개 토큰 교체(공통 rotate) → 옛 주소는 유예 동안 열리고 새 주소도 열린다(Code.gs prev 해시)."""
    r = await client.post("/api/events", json=EVENT)
    eid = r.json()["event"]["id"]
    tmpl = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    await _put(client, eid, "survey", {"questions": tmpl["inputs"]["questions"],
                                       "window": {"opens_at": (START - timedelta(days=9)).isoformat()}})
    old = (await client.post(f"/api/events/{eid}/pages/survey/publish")).json()["links"]["survey"]
    new = (await client.post(f"/api/events/{eid}/pages/survey/rotate", json={"access": "survey"})).json()["links"]["survey"]
    assert old != new
    q = lambda u: {k: v[0] for k, v in parse_qs(urlsplit(u).query).items()}  # noqa: E731
    assert bridge.call("open", params=q(new)) is not None
    assert bridge.call("open", params=q(old)) is not None                      # 24시간 유예
    bridge.advance(25 * 3600 * 1000)
    assert bridge.call("open", params=q(old)) is None                          # 유예 끝
    configs = [b for b, _ in gas.of("config")]
    assert configs[-1]["settings"]["prev"], "회전 뒤 다시 보낸 설정에 prev 해시"
    _check_wire_ops(gas)


async def test_version_mismatch_blocks_publish_not_close(client, app, bridge, gas, monkeypatch):
    """앱이 기대하는 판과 Code.gs 판이 다르면 올리기만 409 webapp_version, 닫기는 된다(4-1, 질문 29)."""
    r = await client.post("/api/events", json=EVENT)
    eid = r.json()["event"]["id"]
    tmpl = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    await _put(client, eid, "survey", {"questions": tmpl["inputs"]["questions"]})
    assert (await client.post(f"/api/events/{eid}/pages/survey/publish")).status_code == 200
    real = webapp.expected()
    monkeypatch.setattr(webapp, "expected", lambda: webapp.Expected(real.script_version + 1, real.page_version,
                                                                    real.code_sha, real.page_sha))
    r = await client.post(f"/api/events/{eid}/pages/survey/publish")
    assert r.status_code == 409 and r.json()["code"] == "webapp_version"
    r = await client.put(f"/api/events/{eid}/pages/survey/status", json={"status": "closed"})
    assert r.status_code == 200 and r.json()["status"] == "closed"


async def test_cancelled_pull_writes_nothing(client, app, bridge, gas):
    """가져오기 작업을 취소하면 받은 쪽을 버리고 아무것도 쓰지 않는다(7-4) — 응답 원본·커서·구글 쪽 원본 그대로."""
    from app.attendee.recruit import PullCancelled
    from app.events.store import EventStore

    r = await client.post("/api/events", json=EVENT)
    eid = r.json()["event"]["id"]
    folder = app.state.root / r.json()["folder"]
    tmpl = (await client.get(f"/api/events/{eid}/pages/survey/inputs")).json()
    qs = tmpl["inputs"]["questions"]
    await _put(client, eid, "survey", {"questions": qs, "window": {"opens_at": (START - timedelta(days=9)).isoformat()}})
    v = (await client.post(f"/api/events/{eid}/pages/survey/publish")).json()
    scales = [q["id"] for q in qs if q["kind"] == "scale5"]
    assert bridge.submit(v["links"]["survey"], {"fields": {"group": "학생", "answers": {s: 4 for s in scales}}})["code"] == "ok"
    event, _ = EventStore(app.state.root).get(eid)
    client_wa = pages.make_client(settings_mod.load(app.state.config_dir).attendee_pages, transport=app.state.webapp_transport)
    with pytest.raises(PullCancelled):
        pages.survey_pull(event, folder, client_wa, cancelled=lambda: True)
    assert not sv.read_responses(folder).responses
    assert pages.read_inputs(folder, "survey").last_seq == 0
    assert not [b for b, _ in gas.of("purge")]
    assert (await client.get(f"/api/events/{eid}/pages/survey/count")).json()["remote_count"] == 1
