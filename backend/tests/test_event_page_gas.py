"""행사 소개 페이지 ↔ 실제 Code.gs(node 하네스) 시험(docs/event-page-design.md 5-1 '키 맞춤', 6-2, 6-6, 부록 A-1·A-2).

로컬 앱이 지은 op=config(page='info') 본문을 실제 Code.gs가 받아들이는지, 공개 주소(p=i)로 연 화면 맥락의 키 집합이
로컬 build_ctx(미리보기·HTML 판이 쓰는 것)와 같은지 본다. 다리·가짜 transport는 test_stage5_integration 것을 쓴다.
node가 없으면 건너뛴다. 실제 구글에 접속하지 않는다. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import keyring
import pytest

from app.attendee import event_page as ep
from app.modules.registry import ENV_MODULES
from tests.test_stage5_integration import (EVENT, NODE, MemoryKeyring, app, bridge, client, gas)  # noqa: F401 — 픽스처

pytestmark = pytest.mark.skipif(NODE is None, reason="node가 없습니다")
KST = timezone(timedelta(hours=9))
# 통합 시험의 8일 뒤 행사는 모집 마감 기본(D-7, 휴일이면 앞 근무일)이 날짜에 따라 지나 버린다 — 40일 뒤로 둔다
START = (datetime.now(KST) + timedelta(days=40)).replace(hour=14, minute=0, second=0, microsecond=0)
EV = {**EVENT, "starts_at": START.isoformat(), "ends_at": (START + timedelta(hours=3)).isoformat()}


@pytest.fixture(autouse=True)
def mem_keyring(monkeypatch):
    prev = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    monkeypatch.setenv(ENV_MODULES, "recruit_page,event_page,poster")
    yield kr
    keyring.set_keyring(prev)


def P(eid: str, tail: str = "") -> str:
    return f"/api/events/{eid}/pages/event_page{tail}"


def _open(bridge, link: str) -> dict:
    q = {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}
    return bridge.call("open", params=q)


async def _event(client, app):
    r = await client.post("/api/events", json=EV)
    assert r.status_code == 201, r.text
    d = r.json()
    return d["event"]["id"], app.state.root / d["folder"]


async def test_info_config_accepted_and_ctx_keys_match(client, app, bridge, gas):
    eid, folder = await _event(client, app)
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200, r.text
    r = await client.post(P(eid, "/publish"))
    assert r.status_code == 200, r.text
    v = r.json()
    body, resp = gas.of("config")[-1]
    assert body["page"] == "info" and resp["ok"] is True, resp
    ctx = _open(bridge, v["link"])
    assert ctx["kind"] == "info" and ctx["p"] == "i" and ctx["test"] is True
    local = ep.build_ctx(app_event(client, folder), folder, ep.read_inputs(folder), _settings(app), now=ep.now_kst())
    assert set(ctx) >= {"kind", "p", "test", "facts", "label", "info"}
    assert set(ctx["info"]) == set(local["info"]), (set(ctx["info"]) ^ set(local["info"]))
    assert ctx["info"]["apply"]["mode"] == "webapp"
    assert ctx["info"]["apply"]["url"] == (await client.get(f"/api/events/{eid}/pages/recruit_page")).json()["links"]["apply"]
    # 휴대폰 확인 → 공개 → 닫기(안내만)
    assert (await client.post(P(eid, "/test-checked"))).status_code == 200
    r = await client.post(P(eid, "/open"))
    assert r.status_code == 200, r.text
    assert _open(bridge, v["link"])["test"] is False
    r = await client.post(P(eid, "/close"))
    assert r.status_code == 200, r.text
    ended = _open(bridge, v["link"])
    assert ended["info"]["ended"] is True
    assert set(ended["info"]) == set(ep.build_ctx(app_event(client, folder), folder, ep.read_inputs(folder),
                                                  _settings(app), now=ep.now_kst())["info"])


async def test_recruit_rotate_updates_info_apply_url(client, app, bridge, gas):
    eid, folder = await _event(client, app)
    assert (await client.post(f"/api/events/{eid}/pages/recruit_page/publish")).status_code == 200
    link = (await client.post(P(eid, "/publish"))).json()["link"]
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/rotate")
    assert r.status_code == 200, r.text
    new_apply = r.json()["links"]["apply"]
    assert _open(bridge, link)["info"]["apply"]["url"] == new_apply


# ---- 도우미 -------------------------------------------------------------------------------

def app_event(client, folder):
    from app.events.store import EventStore
    store = EventStore(folder.parent)
    return next(ev for ev, name in store.list() if store.root / name == folder)


def _settings(app):
    from app import settings as settings_mod
    return settings_mod.load(app.state.config_dir).attendee_pages


# ---- 웹 앱판 .ics·신청 기간 ↔ HTML 판(Python) 같은 문구(검토 #2·#6·#12·#13) ----------------------------------------

_PAGE_JS = r"""
const fs = require('fs'), vm = require('vm');
const page = fs.readFileSync(process.argv[1], 'utf8'), arg = JSON.parse(process.argv[2]);
const a = page.indexOf('function infoDateText'), b = page.indexOf('function infoGcal');
const box = vm.createContext({ F: arg.F });
vm.runInContext(page.slice(a, b), box);
process.stdout.write(JSON.stringify({ ics: box.infoIcs(arg.I), win: arg.W.map((w) => box.infoWindowText(w)),
  con: (arg.C || []).map((c) => box.infoContactParts(c)) }));
"""


def _page_js(F: dict, I: dict, W: list, C: list | None = None) -> dict:
    import json
    import subprocess
    from pathlib import Path
    page = Path(ep.__file__).parent / "gas" / "Page.html"
    out = subprocess.run([NODE, "-e", _PAGE_JS, str(page), json.dumps({"F": F, "I": I, "W": W, "C": C or []}, ensure_ascii=False)],
                         capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def _vevent(ics: str, key: str) -> list[str]:
    """접힌 한 속성(key:로 시작하는 줄과 이어지는 공백 줄)을 CRLF 단위로 돌려준다."""
    lines = ics.split("\r\n")
    i = next(n for n, x in enumerate(lines) if x.startswith(key + ":"))
    j = i + 1
    while j < len(lines) and lines[j].startswith(" "):
        j += 1
    return lines[i:j]


def test_webapp_ics_and_window_text_match_html_edition():
    from app.attendee import event_page_export as ex
    title = "가상 세미나; 2부, 연구\\성과 " + "공유" * 30          # 세미콜론·쉼표·역슬래시 + 75옥텟 넘는 한글
    venue = "가상관; 101호, " + "강당" * 30
    s, e = "2026-12-10T14:00:00+09:00", "2026-12-10T17:00:00+09:00"
    wa, wb = "2026-11-20T09:00:00+09:00", "2026-12-05T18:00:00+09:00"
    W = [{"from": wa, "to": wb}, {"from": None, "to": wb}, {"from": wa, "to": None}, {"from": None, "to": None}]
    js = _page_js({"title": title, "venue": venue}, {"starts_at": s, "ends_at": e, "now": "2026-11-21T00:00:00Z"}, W)
    py = ex.build_ics(title=title, starts_at=s, ends_at=e, location=venue, uid="x@y", now=datetime(2026, 11, 21, tzinfo=timezone.utc))
    assert js["ics"].endswith("\r\n") and all(len(x.encode()) <= 75 for x in js["ics"].split("\r\n"))
    for key in ("SUMMARY", "LOCATION", "DTSTART", "DTEND"):
        assert _vevent(js["ics"], key) == _vevent(py, key), key
    assert len(_vevent(py, "SUMMARY")) > 1, "접기 사례가 실제로 접혀야 함"
    assert js["win"] == [ex.window_text(w) for w in W]
    assert js["win"][1].endswith("까지") and js["win"][2].endswith("부터") and js["win"][3] == ""


def test_webapp_contact_links_and_ics_place_match_html_edition():
    """문의처 tel:·mailto: 조각이 두 판에서 같고, 웹 앱판 .ics는 장소+주소·문의처를 넣는다."""
    from app.attendee import event_page_export as ex
    mail = "x@" + "gmail.com"
    C = ["가상학과 052-000-0000", f"가상학과 010-1111-2222, {mail} (평일)", "내선 1234", "2026-000-00001", "",
         "02-123-4567/031-111-2222", f"메일{mail}"]
    s, e = "2026-12-10T14:00:00+09:00", "2026-12-10T17:00:00+09:00"
    js = _page_js({"title": "가상 공유회", "venue": "가상관 101호", "contact": "가상학과 052-000-0000"},
                  {"starts_at": s, "ends_at": e, "now": "2026-11-21T00:00:00Z", "directions": {"address": "가상시 가상로 1"}}, [], C)
    assert js["con"] == [[{"text": t, "href": h} for t, h in ex.contact_parts(c)] for c in C]
    assert [x["href"] for x in js["con"][0]] == [None, "tel:052-000-0000"]
    assert [x["href"] for x in js["con"][5]] == ["tel:02-123-4567", None, "tel:031-111-2222"]
    unfolded = js["ics"].replace("\r\n ", "")
    assert "LOCATION:가상관 101호\\, 가상시 가상로 1\r\n" in unfolded
    assert "DESCRIPTION:문의: 가상학과 052-000-0000\r\n" in unfolded
