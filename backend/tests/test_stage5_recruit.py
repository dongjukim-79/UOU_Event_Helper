"""5단계 모집 페이지(recruit) 갈래 시험(docs/stage5-design.md 3-1·2-6·2-7·2-9·6-2·6-6, 9장 '명단 병합'·'QR·링크'·
'보내는 값', 질문 4·5·10·19·20·21·22·23·30).

실제 구글에 접속하지 않는다 — httpx.MockTransport로 상태를 가진 가짜 웹 앱(op=ping·config·close·count·export·purge)을
세운다. 키체인은 메모리 키체인, 행사 폴더·설정·앱 캐시는 임시 폴더다. 값은 모두 지어낸 것이다(가상NN, example.com).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import privacy
from app import secrets as secret_store
from app import settings as settings_mod
from app.attendee import recruit, recruit_api, tokens, webapp
from app.attendee import rows as att_rows
from app.attendee import validate as att_validate
from app.attendee.validate import APPLY_V1
from app.contracts import (AttendeePageSettings, RecruitPageInputs, RecruitQuestion, Settings)
from app.events.schema import Event
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.modules.registry import ENV_MODULES
from app.privacy import purge as pg
from app.promo import qr as pq
from app.promo import store as ps
from app.roster import columns as roster_columns
from app.roster import importer, reader

KST = timezone(timedelta(hours=9))
DEPLOY = "AKfycbx" + "B" * 65
EXEC = f"https://script.google.com/macros/s/{DEPLOY}/exec"
ECHO = "https://script.googleusercontent.com/macros/echo?user_content_key=abc&lib=def"
KEY = "R" * 21 + "_" + "r" * 21            # 43자 시험 열쇠(지어낸 값)
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
PING_OK = {"ok": True, "app": "uou-event-helper", "script_version": 1, "code_sha": "c" * 64, "page_version": 1,
           "page_sha": "p" * 64, "tz": "Asia/Seoul", "trigger": True}
START = (datetime.now(KST) + timedelta(days=60)).replace(hour=14, minute=0, second=0, microsecond=0)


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
    monkeypatch.setenv(ENV_MODULES, "recruit_page,poster")
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture(autouse=True)
def fixed_expected(monkeypatch):
    monkeypatch.setattr(webapp, "expected", lambda: webapp.Expected(1, 1, "c" * 64, "p" * 64))


# ---- 가짜 웹 앱 -------------------------------------------------------------------------

def rid(n: int) -> str:
    return f"Rid{n:019d}"        # 22자 접수 번호(R19 형식, 지어낸 값)


class FakeApp:
    """op별로 답하는 상태 있는 가짜 웹 앱. POST /exec → 302 → GET echo로 JSON."""

    def __init__(self):
        self.rows: list[dict] = []
        self.seq = 0
        self.ops: list[str] = []
        self.bodies: list[dict] = []
        self.ping = dict(PING_OK)
        self.purged: list[str] = []
        self._pending: dict | None = None

    def add(self, n: int, **kw) -> dict:
        self.seq += 1
        row = {c: "" for c in APPLY_V1}
        row.update(rid=rid(n), seq=str(self.seq), root=rid(kw.pop("root", n)), sid=f"sid{n}",
                   at=(START - timedelta(days=20)).isoformat(), test="0", cancel="0", waitlist="0",
                   dedupe="d" * 16, attendance="참석", consent_collect="동의", consent_contact="동의",
                   consent_parking="", consent_abroad="동의", age14="1", consent_version="abcd1234")
        row.update({k: str(v) for k, v in kw.items()})
        self.rows.append(row)
        return row

    def handle(self, body: dict) -> dict:
        op = body.get("op")
        self.ops.append(op)
        self.bodies.append(body)
        if body.get("key") != KEY:
            return {"ok": False, "code": "forbidden"}
        if op == "ping":
            return self.ping
        if op == "config":
            if self.ping["script_version"] != 1:
                return {"ok": False, "code": "version"}
            return {"ok": True, "e": body["e"], "page": body["page"], "status": body["status"], "bytes": {"ev": 1, "q": 1}}
        if op == "close":
            return {"ok": True, "e": body["e"], "kind": body["kind"], "status": "closed"}
        if op == "count":
            return {"ok": True, "counts": {"apply": len(self.rows)}, "valid": len(self.rows), "busy": {}, "log": []}
        if op == "export":
            after, lim = body["after_seq"], body["limit"]
            sel = [r for r in self.rows if int(r["seq"]) > after][:lim]
            nxt = int(sel[-1]["seq"]) if sel else after
            return {"ok": True, "schema_version": 1, "columns": list(APPLY_V1),
                    "rows": [[r[c] for c in APPLY_V1] for r in sel], "next_seq": nxt}
        if op == "purge":
            if body.get("all"):
                n = len(self.rows)
                self.rows = []
                return {"ok": True, "deleted": {"apply": n}, "remaining": 0}
            want = set(body["rids"])
            self.purged += [r for r in body["rids"]]
            before = len(self.rows)
            self.rows = [r for r in self.rows if r["rid"] not in want]
            return {"ok": True, "deleted": before - len(self.rows), "remaining": len(self.rows)}
        return {"ok": False, "code": "bad_op"}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "script.google.com":
            self._pending = self.handle(json.loads(request.content))
            return httpx.Response(302, headers={"Location": ECHO})
        return httpx.Response(200, json=self._pending)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def ops_of(self, op: str) -> list[dict]:
        return [b for b in self.bodies if b.get("op") == op]


# ---- 앱 ---------------------------------------------------------------------------------

EVENT = {
    "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유", "summary": "가상 성과를 나눕니다. 둘째 문장.",
    "starts_at": START.isoformat(), "ends_at": (START + timedelta(hours=3)).isoformat(),
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "가상학과"},
}


@pytest.fixture
def fake():
    return FakeApp()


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
    before = list(a.router.routes)
    a.include_router(recruit_api.router)
    added = a.router.routes[len(before):]
    a.router.routes[:] = added + before
    a.state.webapp_transport = fake.transport
    a.state.roster_staging_dir = tmp_path / "cache" / "roster_staging"
    a.state.root = root
    return a


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                                 headers={HEADER: TOKEN}) as c:
        yield c


async def make_event(client, app, **extra) -> tuple[str, Path]:
    r = await client.post("/api/events", json={**EVENT, **extra})
    assert r.status_code == 201, r.text
    d = r.json()
    return d["event"]["id"], app.state.root / d["folder"]


Q_CHOICE = {"id": "q1", "label": "관심 분야", "kind": "choice", "options": ["가상A", "가상B"]}
Q_SHORT = {"id": "q2", "label": "하고 싶은 말", "kind": "short"}


async def put_inputs(client, eid, **inputs) -> dict:
    cur = (await client.get(f"/api/events/{eid}/pages/recruit_page/inputs")).json()
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/inputs",
                         json={"inputs": inputs, "base_sha256": cur["sha256"]})
    assert r.status_code == 200, r.text
    return r.json()


async def pull(client, app, eid) -> dict:
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/pull")
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "attendee_page"
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert done["state"] == "done", done
    res = await client.get(f"/api/events/{eid}/pages/recruit_page/pull/{job['id']}")
    assert res.status_code == 200, res.text
    return res.json()


async def published(client, app, fake, eid) -> None:
    """올리기(test) → 시험 신청 1건 가져오기 → 접수 열기까지."""
    await put_inputs(client, eid, capacity=3, on_full="waitlist", sub_events=["오찬"], questions=[Q_CHOICE, Q_SHORT])
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200, r.text
    fake.add(1, test="1", name="가상시험", affiliation="가상과")
    res = await pull(client, app, eid)
    assert res["test_checked"] is True and res["import_id"] is None
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/status", json={"status": "open"})
    assert r.status_code == 200, r.text


async def commit(client, eid, pv: dict, **extra):
    rev = (await client.get(f"/api/events/{eid}/roster")).json()["revision"]
    r = await client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/commit",
                          json={"mapping": pv["mapping"], "base_revision": rev, **extra})
    assert r.status_code == 200, r.text
    return r.json()


# ---- 변환·첫 가져오기(2-7, 9장 '명단 병합') -------------------------------------------------

def _validated(fake: FakeApp) -> att_validate.ValidatedExport:
    page = webapp.parse_export(fake.handle({"key": KEY, "op": "export", "after_seq": 0, "limit": 100}), limit=100)
    return att_validate.validate_export(page, "apply")


def test_first_import_maps_consent_attendance_and_tags(tmp_path):
    """기억한 대응이 없는 첫 가져오기에서 동의 3목적·참석값·부대행사 tags가 대응된다."""
    fake = FakeApp()
    fake.add(1, name="가상일", affiliation="가상대학교", phone="010-0000-0001", email="v1@example.com",
             attendance="불참", sub_events="오찬", q1="가상A", consent_contact="미동의")
    fake.add(2, name="가상이", affiliation="가상기관", phone="010-0000-0002", consent_parking="동의",
             car_plate="12가3456")
    qs = [RecruitQuestion(**Q_CHOICE), RecruitQuestion(**Q_SHORT)]
    conv = att_rows.webapp_to_import([_validated(fake)], page_id="pabc123456", questions=qs, sub_events=["오찬"])
    raw = conv.import_file.model_dump_json().encode()
    parsed = importer.parse(raw, reader.WEBAPP_EXT, None, tmp_path)
    fields = set(parsed.mapping.columns.values())
    assert {"consent_collect", "consent_contact", "consent_parking", "attendance", "tags", "name", "phone"} <= fields
    assert parsed.remembered is False
    r1, r2 = parsed.rows
    assert r1.values["attendance"] == "불참" and r1.values["tags"] == ["오찬", "가상A"]
    assert r1.consent == {"수집": "동의", "연락": "미동의"}
    assert r2.consent.get("주차업체") == "동의" and r2.values["attendance"] == "참석"
    assert r1.source_row_id == rid(1) and r2.source_row_id == rid(2)


def test_conversion_drops_test_cancels_splits_short_and_waitlist():
    fake = FakeApp()
    fake.add(1, test="1", name="가상시험")
    fake.add(2, name="가상일", phone="010-0000-0001", cancel="1", q2="가상 메모")
    fake.add(3, name="가상삼", phone="010-0000-0003", waitlist="1", wl_no="1")
    fake.add(4, root=2, supersedes=rid(2), name="가상일", phone="010-0000-0001", cancel="1")
    qs = [RecruitQuestion(**Q_CHOICE), RecruitQuestion(**Q_SHORT)]
    conv = att_rows.webapp_to_import([_validated(fake)], page_id="pabc123456", questions=qs)
    imp = conv.import_file
    assert conv.test_rows == 1 and conv.superseded == 1
    assert len(imp.rows) == 1 and imp.row_ids == [rid(2)]                 # 같은 root는 마지막 접수만
    att_col = imp.columns.index("참석여부")
    assert imp.rows[0][att_col] == "불참"
    assert "가상 메모" not in json.dumps(imp.rows, ensure_ascii=False)   # 짧은 글은 격자 밖
    assert len(conv.waitlist) == 1 and conv.waitlist[0].root == rid(3) and conv.waitlist[0].wl_no == 1


def test_fixed_mapping_injected_only_for_webapp_kind():
    labels = ["성명", "안내 연락 동의", "참석여부"]
    assert roster_columns.guess_mapping(labels, "webapp") == {"1": "name", "2": "consent_contact", "3": "attendance"}
    # 파일 종류는 3단계 추정 그대로
    assert roster_columns.guess_mapping(labels, "csv")["1"] == "name"


def test_upload_route_rejects_webapp_json(tmp_path):
    with pytest.raises(reader.ImportFormatError):
        importer.stage(tmp_path, "ev_x", b"{}", reader.WEBAPP_EXT)
    # pull만 허용 — 곁 자료(.extra)도 원본과 같이 지워진다
    iid = importer.stage(tmp_path, "ev_x", b"{}", reader.WEBAPP_EXT, allow_webapp=True)
    importer.stage_extra(tmp_path, iid, b"{}")
    assert importer.load_extra(tmp_path, "ev_x", iid) == b"{}"
    importer.discard(tmp_path, iid)
    assert not list(importer.staging_root(tmp_path).glob(f"{iid}*"))


async def test_upload_api_rejects_webapp_json(client, app):
    eid, _ = await make_event(client, app)
    r = await client.post(f"/api/events/{eid}/roster/imports",
                          files={"file": ("응답.webapp.json", b"{}", "application/octet-stream")})
    assert r.status_code == 422


# ---- 입력·관문(질문 19·5·22) ------------------------------------------------------------------

@pytest.mark.parametrize("label", ["주민등록번호 앞자리", "생년월일", "집 주소", "환급 계좌", "학번"])
async def test_sensitive_question_rejected(client, app, label):
    eid, _ = await make_event(client, app)
    cur = (await client.get(f"/api/events/{eid}/pages/recruit_page/inputs")).json()
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/inputs", json={
        "inputs": {"questions": [{"id": "q1", "label": label, "kind": "short"}]}, "base_sha256": cur["sha256"]})
    assert r.status_code == 422 and "민감" in r.json()["error"]


async def test_inputs_cas_and_server_fields(client, app):
    eid, folder = await make_event(client, app)
    cur = (await client.get(f"/api/events/{eid}/pages/recruit_page/inputs")).json()
    assert cur["suggestions"]["intro"] == "가상 성과를 나눕니다."
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/inputs",
                         json={"inputs": {"intro": "가상", "status": "open", "page_id": "pzzzzzzzzz",
                                          "test_checked_at": "2026-01-01T00:00:00+09:00"},
                               "base_sha256": cur["sha256"]})
    assert r.status_code == 200
    saved = recruit.read_inputs(folder)
    assert saved.intro == "가상" and saved.status == "draft" and saved.page_id == "" and saved.test_checked_at is None
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/inputs",
                         json={"inputs": {"intro": "다른"}, "base_sha256": cur["sha256"]})
    assert r.status_code == 409


async def test_default_deadline_is_recruit_close_1800(client, app, fake):
    eid, folder = await make_event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200, r.text
    dl = recruit.read_inputs(folder).deadline
    assert dl is not None and (dl.hour, dl.minute) == (18, 0)
    assert dl.date() <= (START - timedelta(days=7)).date() and dl.weekday() < 5
    cfg = fake.ops_of("config")[-1]
    assert cfg["status"] == "test" and cfg["settings"]["window"]["to"] == dl.isoformat()


async def test_open_requires_test_submission(client, app, fake):
    eid, _ = await make_event(client, app)
    assert (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).status_code == 200
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/status", json={"status": "open"})
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert "시험" in r.json()["error"]


async def test_under14_blocks_publish(client, app, fake):
    eid, folder = await make_event(client, app)
    inp = recruit.read_inputs(folder).model_copy(update={"under14": True})
    recruit.write_inputs(folder, inp)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert fake.ops_of("config") == []


async def test_version_mismatch_blocks_publish_but_close_works(client, app, fake):
    eid, _ = await make_event(client, app)
    assert (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).status_code == 200
    fake.ping["script_version"] = 2
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 409 and r.json()["code"] == "webapp_version"
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/status", json={"status": "closed"})
    assert r.status_code == 200 and r.json()["status"] == "closed"
    assert fake.ops[-1] == "close"


async def test_config_body_has_no_roster_values(client, app, fake):
    """완료 조건 6: op=config 본문에 명단 값(이름·전화·이메일·차량번호·소속) 0건."""
    eid, folder = await make_event(client, app)
    p = privacy.roster_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"format": 1, "revision": 1, "attendees": [
        {"id": "a_000000000001", "name": "가상표식이름", "affiliation": "가상표식소속", "phone": "010-0000-9991",
         "email": "marker@example.com", "car_plate": "12가3456"}]}, ensure_ascii=False), encoding="utf-8")
    await put_inputs(client, eid, questions=[Q_CHOICE])
    assert (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).status_code == 200
    body = json.dumps(fake.ops_of("config")[-1], ensure_ascii=False)
    for v in ("가상표식이름", "가상표식소속", "010-0000-9991", "marker@example.com", "12가3456"):
        assert v not in body
    assert recruit.read_inputs(folder).tokens["apply"] not in body          # 공개 토큰 원문도 해시로만
    assert KEY not in json.dumps(fake.ops_of("config")[-1]["settings"])


# ---- 끝까지(pull → 미리보기 → 확정, 2-7) ------------------------------------------------------

async def test_pull_preview_commit_end_to_end(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    assert fake.purged == [rid(1)]                                             # 시험 행은 바로 지움
    assert recruit.read_inputs(folder).test_checked_at is not None
    fake.add(2, name="가상일", affiliation="가상대학교", phone="010-0000-0001", email="v1@example.com",
             sub_events="오찬", q1="가상B", q2="가상 하고 싶은 말")
    fake.add(3, name="가상이", affiliation="가상기관", phone="010-0000-0002", consent_contact="미동의")
    fake.add(4, name="가상삼", affiliation="가상기관", phone="010-0000-0003", waitlist="1", wl_no="1")
    res = await pull(client, app, eid)
    pv = res["preview"]
    assert res["import_id"] and pv["import_id"] == res["import_id"] and pv["file_kind"] == "webapp"
    assert pv["waitlist"] == 1 and pv["row_count"] == 2 and pv["merge"]["added"] == 2
    # 같은 import id로 3단계 미리보기(대응 바꾸기) → 확정
    m = dict(pv["mapping"])
    cols = dict(m["columns"])
    pos_key = next(k for k, v in cols.items() if v == "position")
    cols[pos_key] = "버림"
    r = await client.post(f"/api/events/{eid}/roster/imports/{pv['import_id']}/preview", json={**m, "columns": cols})
    assert r.status_code == 200 and r.json()["import_id"] == pv["import_id"]
    view = await commit(client, eid, r.json())
    people = {a["name"]: a for a in view["attendees"]}
    assert set(people) == {"가상일", "가상이"}                                  # 대기자는 명단 밖
    assert people["가상일"]["tags"] == ["오찬", "가상B"]
    assert people["가상이"]["phone"] == "" and people["가상이"]["consent"]["연락"] == "미동의"
    src = view["sources"][-1]
    assert src["file_kind"] == "webapp" and src["label"] == "모집 페이지" and src["page_id"] == recruit.read_inputs(folder).page_id
    assert src["last_seq"] == 4 and recruit.read_inputs(folder).last_seq == 4
    # 짧은 글·동의 메타는 extra.json, 대기자는 waitlist.json
    extra = json.loads(recruit.extra_path(folder).read_text(encoding="utf-8"))
    assert list(extra["answers"].values()) == [{"q2": "가상 하고 싶은 말"}]
    assert all(v["consent_abroad"] == "동의" and v["age14"] == "1" for v in extra["consent"].values())
    wl = recruit.read_waitlist(folder)
    assert [e.root for e in wl.entries] == [rid(4)]
    # 확정 직후 가져온 접수 번호를 구글 쪽에서 지움 + remote:webapp 기록(값 없음)
    assert set(fake.purged) >= {rid(2), rid(3), rid(4)} and fake.rows == []
    recs = [json.loads(x) for x in (folder / "log" / "deletions.jsonl").read_text(encoding="utf-8").splitlines()]
    remote = [x for x in recs if x["scopes"] == [pg.SCOPE_REMOTE]]
    assert remote and remote[-1]["remote_trigger"] == "confirm" and remote[-1]["remaining"] == {"apply": 0}
    dumped = json.dumps(remote, ensure_ascii=False)
    assert "가상일" not in dumped and "010-" not in dumped and rid(2) not in dumped
    # staging 원본·곁 자료가 지워졌다
    assert not any(app.state.roster_staging_dir.glob(f"{pv['import_id']}*"))


async def test_purge_then_export_uses_cursor(client, app, fake):
    """확정 직후 삭제 뒤에도 after_seq 커서로 새 행만 받는다."""
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", affiliation="가상대학교", phone="010-0000-0001")
    await commit(client, eid, (await pull(client, app, eid))["preview"])
    fake.add(3, name="가상이", affiliation="가상기관", phone="010-0000-0002")
    res = await pull(client, app, eid)
    assert fake.ops_of("export")[-1]["after_seq"] == 2
    assert res["preview"]["row_count"] == 1 and res["preview"]["merge"]["added"] == 1


async def test_cancelled_pull_does_not_move_cursor(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", phone="010-0000-0001")
    res = await pull(client, app, eid)
    r = await client.delete(f"/api/events/{eid}/roster/imports/{res['import_id']}")
    assert r.status_code == 204
    assert recruit.read_inputs(folder).last_seq == 1 and rid(2) not in fake.purged


async def test_resubmission_after_purge_updates_same_person(client, app, fake):
    """앞 행이 구글에서 지워진 재제출도 출처 키 w|root로 같은 사람(supersedes·root)."""
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", affiliation="가상대학교", phone="010-0000-0001")
    view = await commit(client, eid, (await pull(client, app, eid))["preview"])
    aid = view["attendees"][0]["id"]
    fake.add(3, root=2, supersedes=rid(2), name="가상일", affiliation="가상대학교(새 소속)", phone="010-0000-0001")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["merge"]["added"] == 0 and pv["merge"]["updated"] == 1
    view = await commit(client, eid, pv)
    assert [a["id"] for a in view["attendees"]] == [aid]
    assert view["attendees"][0]["affiliation"] == "가상대학교(새 소속)"


async def test_contact_change_quarantined_until_chosen(client, app, fake):
    """연락처가 바뀐 재제출 → '연락처 변경 — 확인 필요' 격리, 자동 갱신 없음(질문 21)."""
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", phone="010-0000-0001", email="v1@example.com")
    view = await commit(client, eid, (await pull(client, app, eid))["preview"])
    aid = view["attendees"][0]["id"]
    fake.add(3, root=2, supersedes=rid(2), name="가상일", phone="010-0000-0009", email="v1@example.com")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["contact_changed"] == 1 and [aid, "phone"] in pv["merge"]["conflicts"]
    assert any("연락처 변경" in f["message"] for f in pv["findings"])
    view = await commit(client, eid, pv)
    assert view["attendees"][0]["phone"] == "010-0000-0001"                 # 그대로
    # 사람이 '파일'을 고르면 바꾼다
    fake.add(4, root=2, supersedes=rid(3), name="가상일", phone="010-0000-0009", email="v1@example.com")
    pv = (await pull(client, app, eid))["preview"]
    view = await commit(client, eid, pv, conflict_choice={f"{aid}:phone": "파일"})
    assert view["attendees"][0]["phone"] == "010-0000-0009"


async def test_cancel_resubmission_is_check_needed(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", phone="010-0000-0001")
    view = await commit(client, eid, (await pull(client, app, eid))["preview"])
    aid = view["attendees"][0]["id"]
    fake.add(3, root=2, supersedes=rid(2), name="가상일", phone="010-0000-0001", cancel="1")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["cancel_check"] == 1 and [aid, "attendance"] in pv["merge"]["conflicts"]
    view = await commit(client, eid, pv)
    assert view["attendees"][0]["attendance"] == "참석"
    fake.add(4, root=2, supersedes=rid(3), name="가상일", phone="010-0000-0001", cancel="1")
    pv = (await pull(client, app, eid))["preview"]
    view = await commit(client, eid, pv, conflict_choice={f"{aid}:attendance": "파일"})
    assert view["attendees"][0]["attendance"] == "불참"


async def test_name_typo_resubmission_is_new_person_with_duplicate_hint(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", phone="010-0000-0001")
    await commit(client, eid, (await pull(client, app, eid))["preview"])
    fake.add(3, name="가상하나", phone="010-0000-0001")                      # 다른 root(웹 앱이 다른 사람으로 봄)
    pv = (await pull(client, app, eid))["preview"]
    assert pv["merge"]["added"] == 1
    assert any(f["kind"] == "중복 후보" for f in pv["findings"])


# ---- 대기 목록(질문 20) ------------------------------------------------------------------------

async def test_waitlist_promote(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상대기", affiliation="가상기관", phone="010-0000-0004", waitlist="1", wl_no="1",
             consent_contact="미동의", sub_events="오찬")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["row_count"] == 0 and pv["waitlist"] == 1
    view = await commit(client, eid, pv)
    assert view["attendees"] == []
    wl = (await client.get(f"/api/events/{eid}/roster/waitlist")).json()
    assert len(wl["entries"]) == 1 and "phone" not in wl["entries"][0]["values"]        # 연락 미동의 값 없음
    r = await client.post(f"/api/events/{eid}/roster/waitlist/{rid(2)}/promote", json={"base_revision": view["revision"]})
    assert r.status_code == 200, r.text
    people = r.json()["attendees"]
    assert [a["name"] for a in people] == ["가상대기"] and people[0]["tags"] == ["오찬"]
    assert people[0]["attendance"] == "참석" and people[0]["phone"] == ""
    assert recruit.read_waitlist(folder).entries[0].promoted_at is not None
    r = await client.post(f"/api/events/{eid}/roster/waitlist/{rid(2)}/promote",
                          json={"base_revision": r.json()["revision"]})
    assert r.status_code == 409
    r = await client.post(f"/api/events/{eid}/roster/waitlist/not-a-rid/promote", json={"base_revision": 0})
    assert r.status_code == 422
    # 올린 사람의 다음 재제출은 같은 사람(w|root)
    fake.add(3, root=2, supersedes=rid(2), name="가상대기", affiliation="가상기관(새)", phone="010-0000-0004",
             consent_contact="미동의")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["merge"]["added"] == 0 and pv["merge"]["updated"] == 1


# ---- 구글 쪽 삭제·건수(2-9) ---------------------------------------------------------------------

async def test_purge_remote_all_requires_confirm_and_records(client, app, fake):
    eid, folder = await make_event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/purge-remote", json={"all": True})
    assert r.status_code == 200 and r.json() == {"applicable": False, "deleted": 0, "remaining": None}
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", phone="010-0000-0001")
    page_id = recruit.read_inputs(folder).page_id
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/purge-remote", json={"all": True, "confirm": "DELETE x"})
    assert r.status_code == 422
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/purge-remote",
                          json={"all": True, "confirm": f"DELETE {page_id}"})
    assert r.status_code == 200 and r.json()["deleted"] == 1 and fake.rows == []
    rec = json.loads((folder / "log" / "deletions.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["remote_trigger"] == "manual" and rec["scopes"] == ["remote:webapp"]
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/purge-remote", json={"rids": ["../x"]})
    assert r.status_code == 422


async def test_count_refresh(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일")
    r = await client.get(f"/api/events/{eid}/pages/recruit_page/count")
    assert r.status_code == 200 and r.json()["remote_count"] == 1


# ---- QR·링크(질문 30, 6-6) -----------------------------------------------------------------------

async def test_publish_fills_empty_poster_qr_only(client, app, fake):
    eid, folder = await make_event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200
    link = r.json()["links"]["apply"]
    assert link.startswith(EXEC + "?") and "p=a" in link and KEY not in link
    assert ps.read_inputs(folder, "poster").qr_url == link
    assert any("포스터 QR" in f["message"] for f in r.json()["findings"])
    # 다른 주소가 있으면 덮지 않는다 → [바꾸기]
    eid2, folder2 = await make_event(client, app)
    ps.write_inputs(folder2, "poster", ps.read_inputs(folder2, "poster").model_copy(update={"qr_url": "https://example.com/form"}))
    await client.post(f"/api/events/{eid2}/pages/recruit_page/publish")
    assert ps.read_inputs(folder2, "poster").qr_url == "https://example.com/form"
    r = await client.post(f"/api/events/{eid2}/pages/recruit_page/poster-qr", json={"replace": True})
    assert r.json()["result"] == "filled" and "p=a" in ps.read_inputs(folder2, "poster").qr_url
    svg = await client.get(f"/api/events/{eid2}/pages/recruit_page/qr/apply.svg")
    png = await client.get(f"/api/events/{eid2}/pages/recruit_page/qr/apply.png")
    assert svg.status_code == 200 and svg.text.startswith("<svg") and png.content[:8] == b"\x89PNG\r\n\x1a\n"


def _link(p: str, **extra) -> str:
    q = "&".join([f"e=pabc123456", f"p={p}", "t=" + "T" * 22] + [f"{k}={v}" for k, v in extra.items()])
    return f"{EXEC}?{q}"


@pytest.mark.parametrize("url", [_link("s"), _link("k"), _link("a", key="x"), f"{EXEC}?e=pabc123456&p=s&r=a_000000000001&x=1&v=1&s=" + "S" * 22])
def test_token_urls_rejected_for_promo_qr(url):
    with pytest.raises(pq.QrTokenError):
        pq.check_token_url(url)
    f = pq.url_findings(url)
    assert f[0].level == "오류" and f[0].kind == "QR 토큰" and "T" * 22 not in f[0].excerpt


def test_app_url_gets_module_size_floor_not_short_url_hint():
    from app.promo import formats as pf
    link = _link("a")
    assert pq.app_webapp_access(link) == "a" and pq.app_webapp_access("https://example.com/x") is None
    pq.check_token_url(link)                                   # 모집 주소는 통과
    f = pq.url_findings(link)
    assert len(f) == 1 and "모듈" in f[0].message and "단축" not in f[0].message
    long_other = "https://example.com/" + "x" * 120
    assert "단축" in pq.url_findings(long_other)[0].message      # 다른 긴 주소는 4단계 그대로
    a4 = pf.get_format("a4_p")
    qr = pq.make_qr(link)
    assert qr.modules > 41
    assert pq.min_side(a4, qr.modules, url=link) == pytest.approx(qr.modules * a4.qr_min / 41)
    assert pq.min_side(a4, qr.modules) == a4.qr_min                # 주소 없이 부르면 4단계 그대로
    assert pq.min_side(a4, qr.modules, url=long_other) == a4.qr_min
    assert pq.box_side(a4, qr) > pq.box_side(a4, pq.make_qr(long_other)) * 0.99


async def test_poster_inputs_put_rejects_sign_token(client, app):
    from app.promo import poster_api
    before = list(app.router.routes)
    app.include_router(poster_api.router)
    added = app.router.routes[len(before):]
    app.router.routes[:] = added + before
    eid, _ = await make_event(client, app)
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs", json={"qr_url": _link("s")})
    assert r.status_code == 422 and r.json()["code"] == "qr_token"
    r = await client.put(f"/api/events/{eid}/promo/poster/inputs", json={"qr_url": _link("a")})
    assert r.status_code == 200


async def test_rotate_resends_config_with_prev(client, app, fake):
    eid, folder = await make_event(client, app)
    assert (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).status_code == 200
    old = recruit.read_inputs(folder).tokens["apply"]
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/rotate")
    assert r.status_code == 200
    new = recruit.read_inputs(folder)
    assert new.tokens["apply"] != old and new.prev_tokens[0].token == old
    cfg = fake.ops_of("config")[-1]
    assert cfg["settings"]["prev"][0]["h"] == tokens.token_hash(old)
    assert any(f["kind"] == "QR" and "옛 모집 주소" in f["message"] for f in r.json()["findings"])


# ---- 검사·화면(6-2) -------------------------------------------------------------------------------

async def test_view_findings_and_module_closed(client, app, fake, monkeypatch):
    eid, folder = await make_event(client, app, modules=["schedule", "parking"])
    await put_inputs(client, eid, ask_car=False)
    v = (await client.get(f"/api/events/{eid}/pages/recruit_page")).json()
    msgs = [f["message"] for f in v["findings"]]
    assert any("차량번호 칸을 껐습니다" in m for m in msgs)
    assert any("담당 부서 확인 기록" in m for m in msgs)
    late = (START - timedelta(days=2)).isoformat()
    await put_inputs(client, eid, deadline=late)
    v = (await client.get(f"/api/events/{eid}/pages/recruit_page")).json()
    assert any(f["kind"] == "접수 기간" and f["level"] == "주의" for f in v["findings"])
    monkeypatch.setenv(ENV_MODULES, "")
    assert (await client.get(f"/api/events/{eid}/pages/recruit_page")).status_code == 404


def test_recruit_does_not_use_llm_or_external_models():
    from app.modules import registry
    m = registry.get("recruit_page")
    assert m.uses_llm is False and m.screen == "attendee"


async def test_purge_failure_after_commit_keeps_commit_and_warns(client, app, fake):
    """확정 뒤 구글 쪽 삭제가 실패해도 확정은 그대로이고, 화면에 다시 지우라는 주의를 띄운다(기한 삭제는 웹 앱이 지킴)."""
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", phone="010-0000-0001")
    pv = (await pull(client, app, eid))["preview"]
    orig = fake.handle
    fake.handle = lambda body: {"ok": False, "code": "busy"} if body.get("op") == "purge" else orig(body)
    view = await commit(client, eid, pv)
    assert [a["name"] for a in view["attendees"]] == ["가상일"]
    assert recruit.read_meta(folder).last_purge_error == "webapp"
    v = (await client.get(f"/api/events/{eid}/pages/recruit_page")).json()
    assert any("지우지 못했습니다" in f["message"] for f in v["findings"])
    fake.handle = orig
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/purge-remote", json={"rids": [rid(2)]})
    assert r.status_code == 200 and r.json()["deleted"] == 1 and recruit.read_meta(folder).last_purge_error == ""


async def test_pull_before_publish_fails_without_staging(client, app, fake):
    eid, folder = await make_event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/pull")
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert fake.ops_of("export") == []
    staging = app.state.roster_staging_dir
    assert not staging.exists() or not any(staging.iterdir())


async def test_publish_after_close_does_not_reopen_as_test(client, app, fake):
    """닫은 뒤 안내 글을 고치고 [다시 올리기]를 눌러도 닫힌 페이지가 시험 중(test)으로 다시 열리지 않는다."""
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/status", json={"status": "closed"})
    assert r.status_code == 200 and r.json()["status"] == "closed"
    await put_inputs(client, eid, intro="닫은 뒤 고친 가상 안내")
    v = (await client.get(f"/api/events/{eid}/pages/recruit_page")).json()
    assert v["changes"]["items"] == []
    n_config = len(fake.ops_of("config"))
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 409
    assert recruit.read_inputs(folder).status == "closed"
    assert len(fake.ops_of("config")) == n_config
