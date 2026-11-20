"""5단계 검토 결함 회귀 시험(2026-11-18) — 모집 가져오기 쪽(가짜 웹 앱, 지어낸 값만).

- 후보 13: 웹 앱 신청 취소 행이 명단에 '불참' 새 사람으로 들어가지 않고, 대기자의 취소는 대기 목록에서 빠진다.
- 후보 15: 새 접수가 성명·소속만으로 기존 사람과 맞으면(전화·이메일 확인 없음) 확인 전에는 아무것도 바꾸지 않는다.
"""
from __future__ import annotations

from app.attendee import recruit

# 모집 시험의 가짜 웹 앱·메모리 키체인·앱을 그대로 쓴다(시험 함수는 가져오지 않음)
from tests.test_stage5_recruit import (app, client, commit, fake, fixed_expected, make_event,  # noqa: F401
                                       mem_keyring, published, pull, rid)


async def test_waitlisted_person_cancel_leaves_roster_and_waitlist(client, app, fake):
    eid, folder = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상대기", affiliation="가상기관", phone="010-0000-0004", waitlist="1", wl_no="1")
    view = await commit(client, eid, (await pull(client, app, eid))["preview"])
    assert view["attendees"] == [] and len(recruit.read_waitlist(folder).entries) == 1
    fake.add(3, root=2, supersedes=rid(2), name="가상대기", affiliation="", phone="", cancel="1",
             attendance="", consent_collect="", consent_contact="", consent_abroad="1")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["merge"]["added"] == 0
    assert any("명단에 없는 사람의 신청 취소 1건" in f["message"] for f in pv["findings"])
    view = await commit(client, eid, pv)
    assert view["attendees"] == []
    assert recruit.read_waitlist(folder).entries == [], "대기자의 취소는 대기 목록에서 뺀다"


async def test_unknown_name_cancel_is_not_added(client, app, fake):
    eid, _ = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(5, name="가상모름", affiliation="", phone="", cancel="1", attendance="",
             consent_collect="", consent_contact="", consent_abroad="1")
    view = await commit(client, eid, (await pull(client, app, eid))["preview"])
    assert view["attendees"] == []


async def test_known_person_cancel_still_goes_to_cancel_check(client, app, fake):
    eid, _ = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", affiliation="가상대학교", phone="010-0000-0001")
    await commit(client, eid, (await pull(client, app, eid))["preview"])
    fake.add(3, root=2, supersedes=rid(2), name="가상일", affiliation="", phone="", cancel="1", attendance="",
             consent_collect="", consent_contact="", consent_abroad="1")
    pv = (await pull(client, app, eid))["preview"]
    assert pv["cancel_check"] == 1


async def test_same_name_affiliation_new_root_changes_nothing_until_confirmed(client, app, fake):
    eid, _ = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", affiliation="가상대학교", phone="010-0000-0001", email="v1@example.com")
    await commit(client, eid, (await pull(client, app, eid))["preview"])
    fake.add(3, name="가상일", affiliation="가상대학교", position="가상직", phone="", email="",
             consent_contact="미동의")
    pv = (await pull(client, app, eid))["preview"]
    conflicts = [tuple(x) for x in pv["merge"]["conflicts"]]
    assert any(f == "identity" for _, f in conflicts)
    assert any("성명·소속만 같은 새 신청" in f["message"] for f in pv["findings"])
    view = await commit(client, eid, pv)
    a = view["attendees"][0]
    assert len(view["attendees"]) == 1
    assert (a["phone"], a["email"], a["position"]) == ("010-0000-0001", "v1@example.com", "")
    assert a["consent"].get("연락") != "미동의"
    # 다음 가져오기에서 같은 root로 다시 와도 출처 키가 붙지 않았으므로 여전히 확인 필요
    fake.add(4, root=3, supersedes=rid(3), name="가상일", affiliation="가상대학교", position="가상직2", phone="",
             email="", consent_contact="미동의")
    pv2 = (await pull(client, app, eid))["preview"]
    aid = a["id"]
    assert (aid, "identity") in [tuple(x) for x in pv2["merge"]["conflicts"]]
    # 사람이 '신청 값으로'를 고르면 반영
    view = await commit(client, eid, pv2, conflict_choice={f"{aid}:identity": "파일"})
    assert view["attendees"][0]["position"] == "가상직2"


async def test_apply_then_cancel_in_same_pull_has_no_contradicting_notice(client, app, fake):
    """같은 가져오기 안에서 신청하고 취소한 사람: '명단에 넣지 않음' 주의만 내고 '불참으로 바꿨습니다'는 내지 않는다
    (E2E 2026-11-18 — 두 문구가 함께 떠 서로 어긋났다). 명단에 든 사람의 취소는 그대로 '불참' 정보를 낸다."""
    eid, _ = await make_event(client, app)
    await published(client, app, fake, eid)
    fake.add(2, name="가상일", affiliation="가상대학교", phone="010-0000-0001")
    fake.add(3, name="가상이", affiliation="가상대학교", phone="010-0000-0002")
    fake.add(4, root=3, supersedes=rid(3), name="가상이", affiliation="", phone="", cancel="1", attendance="",
             consent_collect="", consent_contact="", consent_abroad="1")
    pv = (await pull(client, app, eid))["preview"]
    msgs = [f["message"] for f in pv["findings"]]
    assert any("명단에 없는 사람의 신청 취소 1건" in m for m in msgs)
    assert not any("신청 취소로 들어온 응답" in m for m in msgs), msgs
    await commit(client, eid, pv)
    fake.add(5, root=2, supersedes=rid(2), name="가상일", affiliation="", phone="", cancel="1", attendance="",
             consent_collect="", consent_contact="", consent_abroad="1")
    pv = (await pull(client, app, eid))["preview"]
    msgs = [f["message"] for f in pv["findings"]]
    assert any("신청 취소로 들어온 응답 1건" in m for m in msgs) and not any("명단에 없는 사람의 신청 취소" in m for m in msgs)
