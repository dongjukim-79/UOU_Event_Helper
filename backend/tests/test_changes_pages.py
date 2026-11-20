"""바뀜 항목 — 참석자 페이지(모집·전자서명·만족도)(docs/changes-design.md 11-3 ⑤, 11-6 (b)·(d)).

공개 인터페이스(app.changes.changes·changes_all, 화면 응답, API)만 거친다. 웹 앱은 가짜(test_stage5_recruit.FakeApp).
전자서명 건수 상한 여유 규칙은 test_stage5_review_fixes, 만족도·전자서명 기본 흐름은 test_stage5_pages가 같은 판정을 본다.
값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from app import changes as ch
from app import settings as settings_mod
from app.attendee import recruit
from app.changes import pages as ch_pages
from app.contracts import AttendeePageSettings
from app.events.store import EventStore
from tests.test_stage5_recruit import (EVENT, EXEC, app, client, fake, fixed_expected,  # noqa: F401 — 픽스처
                                       make_event, mem_keyring, published)


async def _edit_event(client, eid: str, **upd) -> None:
    ev = (await client.get(f"/api/events/{eid}")).json()["event"]
    r = await client.put(f"/api/events/{eid}", json={"revision": ev["revision"], "data": {**EVENT, **upd}})
    assert r.status_code == 200, r.text


async def _view(client, eid: str) -> dict:
    r = await client.get(f"/api/events/{eid}/pages/recruit_page")
    assert r.status_code == 200, r.text
    return r.json()


async def _card(client, eid: str) -> dict | None:
    cards = (await client.get(f"/api/events/{eid}/artifacts")).json()
    return next((c["changes"] for c in cards if c["module_id"] == "recruit_page"), None)


def _texts(changes: dict) -> list[str]:
    return [i["text"] for i in changes["items"]]


async def test_open_page_venue_change_then_republish_clears(client, app, fake):
    eid, folder = await make_event(client, app)
    assert await _card(client, eid) is None                                      # 올리기 전에는 카드 항목 없음
    await published(client, app, fake, eid)
    v = await _view(client, eid)
    assert v["status"] == "open" and v["changes"]["items"] == []
    assert await _card(client, eid) == v["changes"]                              # (d) 산출물 목록에 들어감

    await _edit_event(client, eid, venue={"name": "가상관 202호", "kind": "강의실"})
    v = await _view(client, eid)
    assert _texts(v["changes"]) == ["올린 페이지 바뀜(행사 사실)"]
    assert v["changes"]["remedies"] == ["republish"] and v["changes"]["items"][0]["remedy"] == "republish"
    assert v["changes"]["items"][0]["kind"] == "올린 페이지"
    assert await _card(client, eid) == v["changes"]
    assert "stale" not in v                                                    # 옛 칸(문자열 목록)은 없다

    # 띠 처방 [다시 올리기] = POST …/publish(상태 그대로 다시 보냄)
    n = len(fake.ops_of("config"))
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 200, r.text
    assert len(fake.ops_of("config")) == n + 1 and fake.ops_of("config")[-1]["status"] == "open"
    assert (await _view(client, eid))["changes"]["items"] == []
    assert (await _card(client, eid))["items"] == []

    # 부서를 바꾸면 문의처가 사실과 고지 양쪽에 있어 두 이름
    await _edit_event(client, eid, venue={"name": "가상관 202호", "kind": "강의실"},
                      organizer={"department": "가상지원팀"})
    assert _texts((await _view(client, eid))["changes"]) == ["올린 페이지 바뀜(행사 사실, 개인정보 고지)"]

    # 닫은 페이지는 항목 없음([다시 올리기]로 되살리지 않는다)
    r = await client.put(f"/api/events/{eid}/pages/recruit_page/status", json={"status": "closed"})
    assert r.status_code == 200, r.text
    await _edit_event(client, eid, venue={"name": "가상관 303호", "kind": "강의실"})
    assert (await _view(client, eid))["changes"]["items"] == []
    assert (await _card(client, eid))["items"] == []


async def test_republish_blocked_by_page_gate_is_told_on_the_band(client, app, fake):
    """행사 사실을 바꾼 결과 공개 관문에 오류가 생기면 [다시 올리기]가 409로 실패한다 — 항목은 맞으니(올린 페이지는
    옛 내용) 그대로 두고, 화면 응답이 막는 이유를 알려 띠 단추를 막는다(검토 2026-11-19)."""
    from datetime import datetime, timedelta
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    assert (await _view(client, eid))["publish_gate"] is None
    start = datetime.fromisoformat(EVENT["starts_at"]) - timedelta(days=20)
    await _edit_event(client, eid, starts_at=start.isoformat(), ends_at=(start + timedelta(hours=3)).isoformat())
    v = await _view(client, eid)
    assert _texts(v["changes"]) == ["올린 페이지 바뀜(행사 사실)"]
    r = await client.post(f"/api/events/{eid}/pages/recruit_page/publish")
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    assert v["publish_gate"] == r.json()["error"]                                # 띠 단추가 막히는 이유 = 관문 문구
    assert (await _view(client, eid))["changes"] == v["changes"]


async def test_old_meta_without_parts_is_one_plain_line(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    meta = recruit.read_meta(folder)
    recruit.write_meta(folder, meta.model_copy(update={"config_parts": {}}))
    assert (await _view(client, eid))["changes"]["items"] == []
    await _edit_event(client, eid, venue={"name": "가상관 202호", "kind": "강의실"})
    v = await _view(client, eid)
    assert _texts(v["changes"]) == ["올린 페이지 바뀜"] and v["changes"]["remedies"] == ["republish"]
    assert await _card(client, eid) == v["changes"]


async def test_settings_hook_and_without_hook(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    cfg = app.state.config_dir
    s = settings_mod.load(cfg)
    s.attendee_pages = s.attendee_pages.model_copy(update={"google_contact": "https://example.com/other-contact"})
    settings_mod.save(s, cfg)
    v = await _view(client, eid)
    assert _texts(v["changes"]) == ["올린 페이지 바뀜(개인정보 고지)"]
    assert await _card(client, eid) == v["changes"]
    # 훅이 없으면 기본 설정으로 짓는다 — 예외 없이 판정한다
    event, _ = EventStore(app.state.root).get(eid)
    ch_pages.PAGE_SETTINGS = None
    got = ch.changes(event, folder, "recruit_page")
    assert all(i.kind == "올린 페이지" and i.remedy == "republish" for i in got.items)


async def test_broken_inputs_or_meta_give_empty_changes(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    await _edit_event(client, eid, venue={"name": "가상관 202호", "kind": "강의실"})
    assert (await _view(client, eid))["changes"]["items"]
    event, _ = EventStore(app.state.root).get(eid)
    inputs = folder / "outputs" / "recruit_page" / "inputs.json"
    keep = inputs.read_text(encoding="utf-8")
    inputs.write_text("{깨짐", encoding="utf-8")
    assert ch.changes(event, folder, "recruit_page").items == []
    inputs.write_text(keep, encoding="utf-8")
    (folder / "outputs" / "recruit_page" / "meta.json").write_text("[]", encoding="utf-8")
    assert ch.changes(event, folder, "recruit_page").items == []
    assert ch.changes_all(event, folder, ["recruit_page", "esign", "survey"]) == {
        "recruit_page": ch.Changes(), "esign": ch.Changes(), "survey": ch.Changes()}


def test_parts_cover_every_body_field():
    """본문 칸이 늘어도 어느 부분에든 들어가 바뀜을 놓치지 않는다."""
    body = {"e": "pabc123456", "page": "apply", "status": "open", "questions": [],
            "settings": {"fmt": 1, "kind": "apply", "facts": {"title": "가"}, "새칸": 1}}
    a = recruit.config_parts(body)
    b = recruit.config_parts({**body, "settings": {**body["settings"], "새칸": 2}})
    assert set(a) == set(recruit.CONFIG_PARTS)
    assert [n for n in a if a[n] != b[n]] == ["페이지 형식"]
    assert recruit.config_parts({**body, "status": "test"}) == a                  # 상태는 부분이 아니다
    assert AttendeePageSettings().google_contact == ""
    assert EXEC.endswith("/exec")
