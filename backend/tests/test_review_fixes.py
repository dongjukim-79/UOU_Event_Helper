"""검토에서 확인된 결함의 재현 시험. 실제 키체인·AI 서버·외부 주소에 닿지 않는다."""
from __future__ import annotations

import json
import shutil
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import secrets as secret_store
from app import settings as settings_mod
from app.api import events as events_api
from app.checks.facts import _MONEY, check_document, money_value
from app.checks.format_rules import find_dates
from app.contracts import CheckOptions, Profile, ScheduleFile, Settings
from app.events import store as store_mod
from app.events.schema import Audience, Budget, BudgetItem, Event, EventInput, Venue
from app.events.store import EventStore
from app.llm import router
from app.llm.base import GenRequest, GenResult, Message, ProviderConfig, ProviderError
from app.llm.cli import CLIProvider, check_cmd_args
from app.llm.masking import Masker, MaskLeak
from app.llm.queue import ProviderQueue
from app.main import COOKIE, HEADER, create_app
from app.schedule.holidays import holidays
from app.schedule.planner import plan

KST = timezone(timedelta(hours=9))
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
EVENT = {
    "title": "시험 공유회",
    "kind": "공유회",
    "starts_at": "2026-12-04T14:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
}


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(prev)


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "events"
    d.mkdir()
    return d


def make_client(cfg: Path, root: Path, *, auth: bool = True, today: date = date(2026, 11, 2)) -> TestClient:
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: today
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN} if auth else {})


# ---- AI 호출 영역 --------------------------------------------------------------

class EchoProvider:
    def __init__(self, config, secret=None, reply=None):
        self.config, self.secret, self.reply, self.seen = config, secret, reply, []

    async def generate(self, r: GenRequest) -> GenResult:
        self.seen.append(r)
        if self.reply is not None:
            return self.reply
        return GenResult(text="ok", model="fake")

    async def check(self):
        raise AssertionError


@pytest.fixture
def made(monkeypatch):
    out: list[EchoProvider] = []

    def _make(config, secret):
        p = EchoProvider(config, secret)
        out.append(p)
        return p

    monkeypatch.setattr(router, "make_provider", _make)
    monkeypatch.setattr(router, "_manifest", lambda mid: None)
    return out


ONPREM = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://10.0.0.5:8000/v1")
EXTERNAL = ProviderConfig(id="ext", kind="api_openai", model="m")


def _settings(default="dgx", *providers) -> Settings:
    return Settings(providers=list(providers) or [ONPREM, EXTERNAL], default_provider=default,
                    profile=Profile(name="김교직"))


def _req(text="안녕", **kw) -> GenRequest:
    return GenRequest(system=kw.pop("system", ""), messages=[Message(role="user", content=text)], **kw)


async def test_default_secret_getter_uses_provider_key(made, mem_keyring):
    # 기본 getter가 맨 id로 조회해 ValueError가 나던 결함
    mem_keyring.store[(secret_store.SERVICE, "provider:dgx")] = "k-test"
    await router.generate(_settings(), None, _req(), queue=ProviderQueue())
    assert made[0].secret == "k-test"


def test_cli_claude_system_and_schema_not_in_argv(tmp_path):
    schema = {"type": "object", "description": "a & b | c > d %PATH%"}
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    r = GenRequest(system="첫 줄\n둘째 줄 & echo 나쁜명령", messages=[Message(role="user", content="질문")],
                   json_schema=schema)
    args, stdin, _ = p.build_args("C:\\npm\\claude.cmd", r, tmp_path)
    assert all("\n" not in a and "&" not in a and "%" not in a for a in args)
    assert "둘째 줄 & echo 나쁜명령" in stdin and "%PATH%" in stdin
    check_cmd_args(args, platform="win32")   # 남은 인자는 안전해야 한다


def test_cmd_args_rejected_on_windows_batch():
    with pytest.raises(ProviderError, match="특수문자"):
        check_cmd_args(["C:\\npm\\claude.CMD", "--model", "a&b"], platform="win32")
    with pytest.raises(ProviderError):
        check_cmd_args(["C:\\npm\\gemini.bat", "-p", "줄1\n줄2"], platform="win32")
    # exe·맥/리눅스는 cmd.exe를 거치지 않는다
    check_cmd_args(["C:\\bin\\claude.exe", "--model", "a&b"], platform="win32")
    check_cmd_args(["/usr/bin/claude.cmd", "a&b"], platform="darwin")


@pytest.mark.parametrize("url,loc", [
    ("https://api.openai.com/v1", "external"),
    ("https://openrouter.ai/api/v1", "external"),
    ("http://8.8.8.8:8000/v1", "external"),
    ("not a url", "external"),
    (None, "external"),
    ("http://10.1.2.3:8000/v1", "onprem"),
    ("http://192.168.0.10/v1", "onprem"),
    ("http://172.20.0.1/v1", "onprem"),
    ("http://100.101.102.103:8000/v1", "onprem"),   # tailnet
    ("http://127.0.0.1:8000/v1", "onprem"),
    ("http://localhost:8000/v1", "onprem"),
    ("http://dgx.tail1234.ts.net:8000/v1", "onprem"),
    ("https://llm.ulsan.ac.kr/v1", "onprem"),
    ("https://ulsan.ac.kr.evil.example/v1", "external"),
])
def test_openai_compat_locality_by_host(url, loc):
    assert ProviderConfig(id="x", kind="openai_compat", base_url=url).locality == loc


async def test_openai_compat_public_url_is_masked_and_blocked(made, monkeypatch):
    public = ProviderConfig(id="pub", kind="openai_compat", base_url="https://api.openai.com/v1")
    s = _settings("pub", public)
    await router.generate(s, None, _req("홍길동 052-259-0000", system="담당 홍길동"), names=["홍길동"],
                          secret_getter=lambda pid: None, queue=ProviderQueue())
    sent = made[0].seen[0]
    assert "홍길동" not in sent.system + sent.messages[0].content
    assert "052-259-0000" not in sent.messages[0].content

    from app.modules.manifest import ModuleManifest
    monkeypatch.setattr(router, "_manifest",
                        lambda mid: ModuleManifest(id="budget", name="예산표", stage=2, external_model_allowed=False))
    with pytest.raises(ProviderError, match="외부 AI 모델 사용이 허용되지 않습니다"):
        router.resolve(s, "budget")


async def test_json_schema_is_masked_before_sending(made):
    schema = {"type": "object", "description": "담당자 홍길동 010-0000-0000",
              "properties": {"who": {"type": "string", "enum": ["홍길동", "김철수"]}}}
    await router.generate(_settings("ext"), None, _req("명단 정리"), names=["홍길동", "김철수"],
                          secret_getter=lambda pid: None, queue=ProviderQueue())
    await router.generate(_settings("ext"), None, _req("명단 정리", json_schema=schema), names=["홍길동", "김철수"],
                          secret_getter=lambda pid: None, queue=ProviderQueue())
    sent = json.dumps(made[1].seen[0].json_schema, ensure_ascii=False)
    for raw in ("홍길동", "김철수", "010-0000-0000"):
        assert raw not in sent
    assert set(made[1].seen[0].json_schema["properties"]) == {"who"}   # 키는 그대로


async def test_json_schema_key_leak_refused(made):
    schema = {"type": "object", "properties": {"홍길동": {"type": "string"}}}
    with pytest.raises(MaskLeak):
        await router.generate(_settings("ext"), None, _req("x", json_schema=schema), names=["홍길동"],
                              secret_getter=lambda pid: None, queue=ProviderQueue())
    assert made[0].seen == []


def test_bracketed_phone_is_masked():
    m = Masker([])
    out = m.mask("연락처 [전화01012345678] 입니다")
    assert "01012345678" not in out
    m.assert_clean(out)
    with pytest.raises(MaskLeak):
        Masker([]).assert_clean("연락처 [전화01012345678] 입니다")


async def test_parsed_dict_keys_unmasked(monkeypatch):
    def _make(config, secret):
        p = EchoProvider(config)
        p.reply = GenResult(text="{}", parsed={"[이름1]": "사회", "목록": [{"[이름2]": "[이름1]"}]})
        return p

    monkeypatch.setattr(router, "make_provider", _make)
    monkeypatch.setattr(router, "_manifest", lambda mid: None)
    out = await router.generate(_settings("ext"), None, _req("홍길동 김철수"), names=["홍길동", "김철수"],
                                secret_getter=lambda pid: None, queue=ProviderQueue())
    assert out.parsed == {"홍길동": "사회", "목록": [{"김철수": "홍길동"}]}


# ---- 인증 (CSRF) --------------------------------------------------------------------

def test_cookie_only_post_from_other_port_refused(cfg, root):
    c = make_client(cfg, root, auth=False)
    c.cookies.set(COOKIE, TOKEN)
    r = c.post("/api/providers/x/check",
               headers={"origin": "http://127.0.0.1:9999", "sec-fetch-site": "same-site"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    r = c.post("/api/providers/x/check", headers={"origin": "http://127.0.0.1:9999"})
    assert r.status_code == 403
    r = c.post("/api/providers/x/check")   # 출처 정보가 없는 쿠키 요청
    assert r.status_code == 403
    # 같은 화면에서 보낸 요청은 통과(없는 공급자라 404)
    r = c.post("/api/providers/x/check",
               headers={"origin": "http://127.0.0.1:8765", "sec-fetch-site": "same-origin"})
    assert r.status_code == 404
    # 읽기는 쿠키만으로 된다
    assert c.get("/api/settings").status_code == 200


def test_header_token_post_needs_no_origin(cfg, root):
    c = make_client(cfg, root)
    assert c.post("/api/providers/x/check").status_code == 404


# ---- 일정 -------------------------------------------------------------------------

def _event(start: date, **kw) -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    return Event(id="e_t", title="가상 행사", kind=kw.pop("kind", "워크숍"),
                 starts_at=datetime(start.year, start.month, start.day, 10, tzinfo=KST),
                 created_at=now, updated_at=now, **kw)


def test_post_event_tasks_not_pulled_before_event():
    ev = _event(date(2026, 12, 5))   # 토요일
    v = plan(ev, ScheduleFile(), date(2026, 12, 4), holidays())
    t = {x.key: x for x in v.tasks}
    assert t["event_day"].due == date(2026, 12, 5) and not t["event_day"].shifted
    assert t["survey"].due == date(2026, 12, 7)          # D+1 일요일 → 다음 평일
    for x in v.tasks:
        if x.offset_days >= 0:
            assert x.due >= ev.start_date, x.key
        else:
            assert x.due < ev.start_date, x.key
    assert "event_day" not in v.focus and "survey" not in v.focus
    # 금요일 행사의 D+1도 행사 당일로 당겨지지 않는다
    v2 = plan(_event(date(2026, 12, 4)), ScheduleFile(), date(2026, 12, 4), holidays())
    assert {x.key: x for x in v2.tasks}["survey"].due == date(2026, 12, 7)


def test_uncovered_holiday_years_reported():
    assert plan(_event(date(2026, 12, 4)), ScheduleFile(), date(2026, 11, 2), holidays()).uncovered_years == []
    v = plan(_event(date(2028, 1, 28)), ScheduleFile(), date(2027, 11, 2), holidays())
    assert v.uncovered_years == [2028]


def test_removed_tasks_listed_and_restorable(cfg, root):
    c = make_client(cfg, root)
    eid = c.post("/api/events", json=EVENT).json()["event"]["id"]
    v = c.patch(f"/api/events/{eid}/schedule/survey", json={"removed": True}).json()
    assert "survey" not in [t["key"] for t in v["tasks"]]
    assert [r["key"] for r in v["removed"]] == ["survey"] and v["removed"][0]["title"]
    v = c.patch(f"/api/events/{eid}/schedule/survey", json={"removed": False}).json()
    assert "survey" in [t["key"] for t in v["tasks"]] and v["removed"] == []


# ---- 행사 저장소·API ------------------------------------------------------------------

def test_broken_schedule_does_not_break_list(cfg, root):
    c = make_client(cfg, root)
    a = c.post("/api/events", json=EVENT).json()
    c.post("/api/events", json={**EVENT, "title": "다른 행사"})
    (root / a["folder"] / "schedule.json").write_text("{broken", encoding="utf-8")
    r = c.get("/api/events")
    assert r.status_code == 200
    rows = {e["id"]: e for e in r.json()["events"]}
    assert len(rows) == 2 and rows[a["event"]["id"]]["next_task"] is None
    assert rows[a["event"]["id"]]["d_day"] == 32
    for resp in (c.get(f"/api/events/{a['event']['id']}/schedule"),
                 c.patch(f"/api/events/{a['event']['id']}/schedule/survey", json={"status": "완료"})):
        assert resp.status_code == 422
        assert resp.json()["code"] == "invalid" and "schedule.json" in resp.json()["error"]


def test_copied_folder_gets_new_id(root):
    s = EventStore(root)
    ev, name = s.create(EventInput.model_validate({**EVENT, "title": "가 행사"}))
    shutil.copytree(root / name, root / f"{name} - 복사본")
    for store in (EventStore(root), EventStore(root)):   # 디렉터리 순서·캐시 상태와 무관해야 한다
        rows = store.list()
        assert len({e.id for e, _ in rows}) == 2
        assert dict((e.id, n) for e, n in rows)[ev.id] == name   # 원본이 id를 지킨다
    s2 = EventStore(root)
    s2.update(ev.id, EventInput.model_validate({**EVENT, "title": "가 행사 수정"}), 1)
    assert json.loads((root / name / "event.json").read_text(encoding="utf-8"))["title"] == "가 행사 수정"
    copy = json.loads((root / f"{name} - 복사본" / "event.json").read_text(encoding="utf-8"))
    assert copy["id"] != ev.id and copy["title"] == "가 행사"


def test_concurrent_schedule_patches_all_saved(cfg, root, monkeypatch):
    c = make_client(cfg, root)
    eid = c.post("/api/events", json=EVENT).json()["event"]["id"]
    real = events_api.apply_patch

    def slow(sf, key, patch, **kw):
        time.sleep(0.2)   # 읽기와 쓰기 사이를 벌려 경합을 드러낸다
        return real(sf, key, patch, **kw)

    monkeypatch.setattr(events_api, "apply_patch", slow)
    keys = ["basic_info", "rehearsal"]
    codes: list[int] = []
    threads = [threading.Thread(target=lambda k=k: codes.append(
        c.patch(f"/api/events/{eid}/schedule/{k}", json={"status": "완료"}).status_code)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200, 200]
    tasks = {t["key"]: t for t in c.get(f"/api/events/{eid}/schedule").json()["tasks"]}
    assert all(tasks[k]["status"] == "완료" for k in keys)


def test_store_reused_across_requests(cfg, root, monkeypatch):
    c = make_client(cfg, root)
    ids = [c.post("/api/events", json={**EVENT, "title": f"행사 {i}"}).json()["event"]["id"] for i in range(5)]
    c.get("/api/events")
    calls = {"n": 0}
    real = EventStore._read_event

    def counting(self, folder):
        calls["n"] += 1
        return real(self, folder)

    monkeypatch.setattr(EventStore, "_read_event", counting)
    c.get(f"/api/events/{ids[0]}")
    c.get(f"/api/events/{ids[0]}/schedule")
    c.get(f"/api/events/{ids[0]}/artifacts")
    assert calls["n"] <= 3   # 요청마다 하나씩만 읽는다(전체 훑기 없음)
    calls["n"] = 0
    c.get("/api/events")
    assert calls["n"] == 5   # 목록은 행사마다 한 번


def test_starts_at_normalized_to_kst(root):
    s = EventStore(root)
    ev, name = s.create(EventInput.model_validate({**EVENT, "starts_at": "2026-12-03T23:00:00Z"}))
    assert ev.start_date == date(2026, 12, 4) and ev.starts_at.utcoffset() == timedelta(hours=9)
    assert name.startswith("2026-12-04_")
    # 손으로 고친 event.json의 UTC 값도 읽을 때 KST로 본다
    raw = json.loads((root / name / "event.json").read_text(encoding="utf-8"))
    raw["starts_at"] = "2026-12-03T23:30:00Z"
    (root / name / "event.json").write_text(json.dumps(raw), encoding="utf-8")
    got, _ = EventStore(root).get(ev.id)
    assert got.start_date == date(2026, 12, 4) and got.starts_at.hour == 8


# ---- 사실 대조 ----------------------------------------------------------------------

@pytest.mark.parametrize("text,value", [
    ("5천만 원", 50_000_000), ("1억 5천만 원", 150_000_000), ("1억 2천만 원", 120_000_000),
    ("3천5백만 원", 35_000_000), ("5백만 원", 5_000_000), ("1.5만 원", 15_000),
    ("1만 5천 원", 15_000), ("20만 원", 200_000), ("280,000원", 280_000),
])
def test_money_korean_units(text, value):
    [m] = list(_MONEY.finditer(text))
    assert money_value(m.group(1)) == value


def _budget_event(total_unit: int) -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    return Event(id="e_m", title="예산 행사", kind="워크숍",
                 starts_at=datetime(2026, 12, 4, 14, tzinfo=KST), created_at=now, updated_at=now,
                 venue=Venue(name="가상관", kind="강의실"), audience=Audience(capacity=50),
                 budget=Budget(source="가상", items=[BudgetItem(name="운영", unit_price=total_unit, quantity=1)]))


def test_budget_total_in_cheonman_form():
    ev = _budget_event(50_000_000)
    opts = CheckOptions(required_facts=["budget_total"], check_format_rules=False)
    assert check_document("총 예산 5천만 원", ev, opts) == []
    fs = check_document("총 예산 3천만 원", ev, opts)
    assert {f.kind for f in fs} == {"필수 사실 누락", "금액"}


def test_numbered_list_not_read_as_date():
    ev = _event(date(2026, 12, 4))
    for line in ("1. 2. 3. 단계로 진행", "표 3. 4. 참조", "제 3. 15. 항"):
        assert find_dates(line) == []
        assert check_document(line, ev, CheckOptions(required_facts=[], check_format_rules=False)) == []
    # 요일 괄호·연도 있는 날짜와 함께 쓴 범위는 여전히 날짜다
    assert [(d.month, d.day) for d in find_dates("2026. 12. 4.(금) ~ 12. 5.")] == [(12, 4), (12, 5)]
    assert [(d.month, d.day) for d in find_dates("12. 4.(금)")] == [(12, 4)]


def test_people_response_count_not_compared_to_capacity():
    ev = _budget_event(1000)
    opts = CheckOptions(required_facts=[], check_format_rules=False)
    assert check_document("참석 대상 50명 중 30명 응답", ev, opts) == []
    assert [f.kind for f in check_document("참석 대상 40명", ev, opts)] == ["인원"]
