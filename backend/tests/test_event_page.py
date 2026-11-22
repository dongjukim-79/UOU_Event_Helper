"""행사 소개 페이지 로컬 핵심 시험(docs/event-page-design.md 3·4·6·8·9장, 부록 A-1).

웹 앱·구글에 접속하지 않는다. 소개글 검사기(event_page_intro.check)는 다른 갈래 몫이라 가짜로 대신한다.
값은 모두 지어낸 것이다(가상NN, example.com).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.attendee import config as page_config
from app.attendee import event_page as ep
from app.attendee import pages as att_pages
from app.attendee import recruit, tokens, webapp
from app.attendee import validate as att_validate
from app.contracts import (AttendeePageSettings, BannerInputs, BannerItem, EventPageInputs, EventPageNotice, Finding,
                           PromoExport, PromoInputs, RecruitPageInputs, SlideSpec, SlidesInputs)
from app.events.schema import Event, ProgramItem
from app.promo import qr as pq
from app.promo import store as ps

KST = timezone(timedelta(hours=9))
EXEC = "https://script.google.com/macros/s/AKfycbx" + "B" * 65 + "/exec"
SETTINGS = AttendeePageSettings(webapp_url=EXEC, google_contact="https://example.com/privacy")
NOW = datetime(2026, 11, 21, 10, 0, tzinfo=KST)
START = datetime(2027, 1, 20, 14, 0, tzinfo=KST)


def make_event(**kw) -> Event:
    base = dict(
        id="e_test", title="가상 공유회", kind="공유회", purpose="성과 공유", summary="2027년 1월 20일 가상관에서 성과를 나눕니다. 둘째.",
        starts_at=START, ends_at=START + timedelta(hours=3),
        venue={"name": "가상관 101호", "kind": "강의실", "map_url": "https://example.com/map"},
        audience={"description": "교직원", "capacity": 40},
        organizer={"department": "가상학과", "co_hosts": ["가상연구소"]},
        program=[
            ProgramItem(start="14:00", title="환영사", owner="가상총장"),
            ProgramItem(start="14:10", end="14:40", title="발표 1", owner="가상발표", affiliation="가상대",
                        topic="가상 주제", note="마이크 2개"),
        ],
        created_at=NOW, updated_at=NOW)
    base.update(kw)
    return Event(**base)


@pytest.fixture
def folder(tmp_path) -> Path:
    f = tmp_path / "ev"
    f.mkdir()
    return f


def _poster(folder: Path, **kw) -> None:
    ps.write_inputs(folder, "poster", PromoInputs(**kw))


def _recruit(folder: Path, **kw) -> RecruitPageInputs:
    rin = RecruitPageInputs(page_id="pabcdefghi", tokens={"apply": tokens.new_public_token()}, status="open",
                            deadline=START - timedelta(days=7), **kw)
    recruit.write_inputs(folder, rin)
    return rin


def _published_info(folder: Path, **kw) -> EventPageInputs:
    inp = EventPageInputs(page_id="pinfo12345", tokens={"info": tokens.new_public_token()}, status="test", **kw)
    ep.write_inputs(folder, inp)
    return inp


@pytest.fixture
def fake_check(monkeypatch):
    """소개글 검사 가짜: '2027.'은 날짜(근거 없는 날짜), '가상총장'은 이름, '010-'은 문의처."""
    calls: list[tuple[str, str]] = []

    def check(event, folder, text, *, kind="intro"):
        calls.append((kind, text))
        out = []
        if "2027." in text:     # 식순 이름의 날짜는 검사기가 '주의'로 낸다(4-2)
            out.append(Finding(level="주의" if kind == "program" else "오류", kind="근거 없는 날짜",
                               message="날짜가 섞였습니다."))
        if "가상총장" in text:
            out.append(Finding(level="오류", kind="이름", message="사람 이름이 있습니다."))
        return out

    monkeypatch.setattr(ep, "_intro_check", lambda: check)
    return calls


# ---- 입력(4-1) ----------------------------------------------------------------------------

def test_inputs_https_only_and_server_fields(folder):
    cur = EventPageInputs(page_id="pinfo12345", status="test", intro="확인한 글", intro_confirmed_at=NOW)
    for bad in ("javascript:alert(1)", "data:text/html,x", "http://example.com/form"):
        with pytest.raises(ep.EventPageError):
            ep.merge_user_inputs(cur, {"apply_url": bad}, now=NOW)
    with pytest.raises(ep.EventPageError):
        ep.merge_user_inputs(cur, {"directions": {"links": [{"name": "배치도", "url": "javascript:x"}]}}, now=NOW)
    with pytest.raises(ep.EventPageError):
        ep.merge_user_inputs(cur, {"headline": "가" * 81}, now=NOW)        # 상한(80자)
    new = ep.merge_user_inputs(cur, {"apply_url": " https://example.com/form ", "status": "open", "intro": "바꿈",
                                     "page_id": "pzzzzzzzzz", "test_checked_at": NOW.isoformat(),
                                     "tokens": {"info": "x"}, "intro_draft": "초안"}, now=NOW)
    assert new.apply_url == "https://example.com/form"
    assert (new.status, new.intro, new.page_id, new.test_checked_at, new.tokens) == ("test", "확인한 글", "pinfo12345", None, {})
    assert new.intro_draft == "초안"


def test_speaker_names_need_consent_and_qr_target_needs_verify(folder):
    cur = EventPageInputs()
    with pytest.raises(ep.EventPageError) as e:
        ep.merge_user_inputs(cur, {"show_speaker_names": True}, now=NOW)
    assert e.value.code == "speaker_consent"
    ep.write_inputs(folder, cur)
    on = ep.consent_speakers(folder, "e_test", now=NOW)
    assert on.show_speaker_names and on.speaker_consent_at == NOW
    off = ep.merge_user_inputs(on, {"show_speaker_names": False}, now=NOW)
    assert off.speaker_consent_at is None                                # 다시 켤 때 다시 묻는다
    with pytest.raises(ep.EventPageError):
        ep.merge_user_inputs(cur, {"qr_target": "export", "export_base_url": "https://example.com/ev/"}, now=NOW)
    ok = EventPageInputs(export_base_url="https://example.com/ev/", export_verified_at=NOW)
    assert ep.merge_user_inputs(ok, {"qr_target": "export"}, now=NOW).qr_target == "export"
    moved = ep.merge_user_inputs(ok.model_copy(update={"qr_target": "export"}),
                                 {"export_base_url": "https://example.com/other/"}, now=NOW)
    assert moved.export_verified_at is None and moved.qr_target == "webapp"


# ---- build_info 원천·공개 규칙(3장·8장) ------------------------------------------------------

def test_build_info_sources_and_names_hidden(folder):
    ev = make_event()
    _poster(folder, contact="가상학과 052-000-0000", apply_text="가상 신청 방법")
    inp = EventPageInputs(headline="성과를 나눕니다", intro_draft="확인 전 초안", show_speaker_names=True)  # 동의 없음
    info = ep.build_info(ev, folder, inp, SETTINGS, now=NOW)
    f, i1, i2 = info["facts"], info["i1"], info["i2"]
    assert f == {"title": "가상 공유회", "when": page_config.when_text(ev), "venue": "가상관 101호", "dept": "가상학과",
                 "contact": "가상학과 052-000-0000"}
    assert i1["headline"] == "성과를 나눕니다" and i1["kind_label"] == "공유회" and i1["fee"] == "무료"
    assert i1["co_hosts"] == ["가상연구소"] and i1["audience"] == {"text": "교직원", "capacity": 40}
    assert i1["directions"]["map_url"] == "https://example.com/map"   # 비면 venue.map_url
    assert i1["apply"]["mode"] == "none" and i1["apply"]["text"] == "가상 신청 방법"
    assert i2["intro"] == []                                         # 확인 전 글은 싣지 않는다
    assert all(p["owner"] == "" for p in i2["program"]) and all(t["owner"] == "" for t in i2["talks"])
    dumped = json.dumps(info, ensure_ascii=False)
    assert "가상총장" not in dumped and "가상발표" not in dumped and "마이크" not in dumped   # note·owner 0건
    assert "둘째" not in dumped                                        # summary를 그대로 내보내지 않는다
    assert i2["talks"] == [{"topic": "가상 주제", "affiliation": "가상대", "owner": ""}]


def test_build_info_names_shown_only_talk_rows_and_no_roster_read(folder):
    ev = make_event()
    inp = EventPageInputs(show_speaker_names=True, speaker_consent_at=NOW, intro="첫 문단\n\n둘째 문단",
                          intro_confirmed_at=NOW)
    before = ep.build_info(ev, folder, inp, SETTINGS, now=NOW)
    owners = [p["owner"] for p in before["i2"]["program"]]
    assert owners == ["", "가상발표"]                                   # 내빈(환영사)은 발표 행이 아니라 뺌
    assert before["i2"]["talks"][0]["owner"] == "가상발표"
    assert before["i2"]["intro"] == ["첫 문단", "둘째 문단"]
    # 명단·이름 사전 파일이 있어도 결과가 같다(읽지 않음, 완료 조건 4)
    priv = folder / "private"
    (priv / "roster").mkdir(parents=True)
    (priv / "roster" / "roster.json").write_text('{"attendees": [{"name": "가상참석"}]}', encoding="utf-8")
    (priv / "names.json").write_text('["가상내빈"]', encoding="utf-8")
    after = ep.build_info(ev, folder, inp, SETTINGS, now=NOW)
    assert after == before
    assert "가상참석" not in json.dumps(after, ensure_ascii=False)


def test_apply_modes_webapp_external(folder):
    ev = make_event()
    assert ep.build_info(ev, folder, EventPageInputs(apply_url="https://example.com/f"), SETTINGS)["i1"]["apply"] == {
        "mode": "external", "url": "https://example.com/f", "e": "", "window": {"from": None, "to": None},
        "status": "", "capacity": None, "on_full": "close", "text": ""}
    rin = _recruit(folder, capacity=30, on_full="waitlist")
    a = ep.build_info(ev, folder, EventPageInputs(apply_url="https://example.com/f"), SETTINGS)["i1"]
    assert a["apply"]["mode"] == "webapp" and a["apply"]["e"] == rin.page_id
    assert a["apply"]["url"] == tokens.public_link(EXEC, rin.page_id, "apply", rin.tokens["apply"])
    assert a["apply"]["window"]["to"] == (START - timedelta(days=7)).isoformat()
    assert a["apply"]["status"] == "open" and a["apply"]["on_full"] == "waitlist"
    assert a["audience"]["capacity"] == 30                            # 모집 정원이 있으면 그 값


def test_periods_and_body_shape(folder):
    ev = make_event(ends_at=None)
    inp = _published_info(folder)
    assert ep.visible_until(ev, inp) == START + timedelta(days=30)   # ends_at 없으면 starts_at
    assert ep.purge_by(ev, inp) == START + timedelta(days=90)
    vu = START + timedelta(days=3)
    assert ep.purge_by(ev, inp.model_copy(update={"visible_until": vu})) == vu + timedelta(days=60)
    body = ep.build_body(ev, folder, inp, SETTINGS, "test")
    assert body["page"] == "info" and body["e"] == "pinfo12345" and set(body["info"]) == {"i1", "i2"}
    st = body["settings"]
    assert st["kind"] == "info" and st["tokens"] == {"i": tokens.token_hash(inp.tokens["info"])}
    assert inp.tokens["info"] not in json.dumps(body)                  # 원문 토큰은 싣지 않는다
    assert st["purge_by"] == (START + timedelta(days=90)).isoformat()
    with pytest.raises(ValueError):
        page_config.build_page_config("event_page", ev, inp, SETTINGS, contact="x")


def test_body_size_limit_i2(folder):
    prog = [ProgramItem(start="14:00", title="가" * 60, topic="나" * 60, affiliation="다" * 30) for _ in range(40)]
    ev = make_event(program=prog)
    with pytest.raises(page_config.PageTooLarge) as e:
        ep.build_body(ev, folder, _published_info(folder), SETTINGS, "test")
    assert e.value.prop == "i2" and "소개 페이지" in str(e.value)


# ---- 관문(4-2·3장) ---------------------------------------------------------------------------

def test_gate_contact_mobile_is_error(folder):
    ev = make_event()
    _poster(folder, contact="담당 010-1234-5678")
    fs = ep.gate_findings(ev, folder, EventPageInputs(), SETTINGS, now=NOW)
    assert any(f.level == "오류" and f.kind == "문의처" for f in fs)
    with pytest.raises(page_config.PageGate):
        page_config.ensure_publishable(fs)


def test_gate_with_text_checker(folder, fake_check):
    ev = make_event(program=[ProgramItem(start="14:00", title="환영사 — 가상총장"),
                             ProgramItem(start="15:00", title="2027. 1. 20. 세션")])
    base = EventPageInputs(intro_draft="2027. 1. 20. 초안")          # 확인 전 초안: 막지 않음
    errs = [f for f in ep.gate_findings(ev, folder, base, SETTINGS, now=NOW) if f.level == "오류"]
    assert [f.message for f in errs] == ["식순 순서명 · 사람 이름이 있습니다."]
    shown = base.model_copy(update={"show_speaker_names": True, "speaker_consent_at": NOW})
    assert not [f for f in ep.gate_findings(ev, folder, shown, SETTINGS, now=NOW) if f.level == "오류"]
    warns = [f for f in ep.gate_findings(ev, folder, shown, SETTINGS, now=NOW) if f.level == "주의"]
    assert any(f.message.startswith("식순 순서명 · 날짜") for f in warns)   # 식순 날짜는 주의
    bad = shown.model_copy(update={"headline": "2027. 1. 20. 개최"})
    assert any(f.message.startswith("한 줄 요약") and f.level == "오류"
               for f in ep.gate_findings(ev, folder, bad, SETTINGS, now=NOW))
    conf = shown.model_copy(update={"intro": "2027. 1. 20. 만나요", "intro_confirmed_at": NOW})
    assert any(f.message.startswith("소개글") and f.level == "오류"
               for f in ep.gate_findings(ev, folder, conf, SETTINGS, now=NOW))


def test_gate_skips_text_checks_without_checker(folder, monkeypatch):
    monkeypatch.setattr(ep, "_intro_check", lambda: None)
    ev = make_event()
    fs = ep.gate_findings(ev, folder, EventPageInputs(headline="2027. 1. 20."), SETTINGS, now=NOW)
    assert not [f for f in fs if f.level == "오류"]


def test_confirm_intro(folder, fake_check):
    ev = make_event()
    ep.write_inputs(folder, EventPageInputs(intro_draft="함께 나눕니다.\n\n둘째 문단입니다."))
    with pytest.raises(ep.EventPageError) as e:
        ep.confirm_intro(ev, folder, "2027. 1. 20. 만나요", now=NOW)
    assert e.value.code == "intro_check" and e.value.findings
    with pytest.raises(ep.EventPageError):
        ep.confirm_intro(ev, folder, "가" * 1201, now=NOW)
    new = ep.confirm_intro(ev, folder, None, now=NOW)
    assert new.intro == "함께 나눕니다.\n\n둘째 문단입니다." and new.intro_confirmed_at == NOW
    assert new.intro_source_hash == ep.source_hash(ev) and not ep.intro_stale(ev, new)
    assert ep.intro_stale(make_event(purpose="다른 목적"), new)


# ---- 공간 검사(6-3) ---------------------------------------------------------------------------

def _ping(**kw) -> webapp.PingResult:
    return webapp.PingResult(app="uou-event-helper", script_version=1, tz="Asia/Seoul", **kw)


def test_space_findings():
    new = {"i1": 3000, "i2": 6000}
    assert ep.space_findings(_ping(), new, {}, first=True) == []               # 옛 웹 앱(값 없음)
    assert ep.space_findings(_ping(prop_bytes=100_000, prop_quota=500_000), new, {}, first=True) == []
    full = ep.space_findings(_ping(prop_bytes=100_000, prop_quota=500_000, prop_full=True), new, {}, first=False)
    assert full[0].level == "오류" and "닫아 주세요" in full[0].message
    tight = _ping(prop_bytes=490_000, prop_quota=500_000)                      # 남은 10KB
    assert ep.space_findings(tight, new, {}, first=True)[0].level == "오류"     # 첫 올리기 15KB 미만
    # 다시 올리기는 덮어쓰기분만: 늘어날 바이트 = 9000 − 8000 = 1000 ≤ 10000
    again = ep.space_findings(tight, new, {"i1": 3000, "i2": 5000}, first=False)
    assert [f.level for f in again] == ["주의"] and again[0].message == ep.SPACE_WARN
    assert ep.space_findings(tight, {"i1": 3000, "i2": 20000}, {"i1": 3000, "i2": 5000}, first=False)[0].level == "오류"


# ---- 포스터 QR(6-4) ---------------------------------------------------------------------------

def _info_link(inp: EventPageInputs) -> str:
    return tokens.public_link(EXEC, inp.page_id, "info", inp.tokens["info"])


def test_poster_qr_empty_and_recruit_become_info(folder):
    ev = make_event()
    inp = _published_info(folder)
    _poster(folder)
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "filled"
    assert ep.poster_qr_url(folder) == _info_link(inp)
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "same"
    assert ep.read_meta(folder).poster_qr == "same"
    rin = _recruit(folder)
    _poster(folder, qr_url=tokens.public_link(EXEC, rin.page_id, "apply", rin.tokens["apply"]))
    assert ep.poster_state(folder, ep.poster_qr_url(folder)) == "recruit"
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "filled"
    assert ep.poster_state(folder, ep.poster_qr_url(folder)) == "event_page"


def test_poster_qr_printed_keeps_recruit(folder):
    ev = make_event()
    _published_info(folder)
    rin = _recruit(folder)
    link = tokens.public_link(EXEC, rin.page_id, "apply", rin.tokens["apply"])
    _poster(folder, qr_url=link)
    meta = ps.new_meta("poster")
    meta.promo_exports = [PromoExport(format="pdf", file="a.pdf", from_sha256="x", font_sha256="y", at=NOW)]
    ps.write_meta(folder, meta)
    assert ep.printed(folder)
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "printed"
    assert ep.poster_qr_url(folder) == link
    assert ep.poster_notes("printed")[0].message == ep.PRINTED_NOTE
    assert ep.link_poster_qr(ev, folder, SETTINGS, replace=True) == "filled"   # 사람이 고르면 바꾼다


def test_poster_qr_banner_ordered_counts_as_printed(folder):
    _poster(folder)
    item = dict(id="b1", kind="가로 현수막", w_mm=5000, h_mm=900, show_qr=True)
    ps.write_inputs(folder, "banner", BannerInputs(items=[BannerItem(**item, status="준비")]))
    assert not ep.printed(folder)
    ps.write_inputs(folder, "banner", BannerInputs(items=[BannerItem(**{**item, "show_qr": False}, status="확정")]))
    assert not ep.printed(folder)                                        # QR 없는 품목은 상관없음
    ps.write_inputs(folder, "banner", BannerInputs(items=[BannerItem(**item, status="의뢰")]))
    assert ep.printed(folder)


def test_poster_qr_external_suggest_and_take(folder):
    ev = make_event()
    inp = _published_info(folder)
    _poster(folder, qr_url="https://forms.gle/abc")
    assert ep.poster_state(folder, "https://forms.gle/abc") == "external"
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "external"
    assert ep.poster_qr_url(folder) == "https://forms.gle/abc"          # 덮지 않는다
    assert ep.link_poster_qr(ev, folder, SETTINGS, take_external=True) == "filled"
    assert ep.read_inputs(folder).apply_url == "https://forms.gle/abc"
    assert ep.poster_qr_url(folder) == _info_link(inp)


def test_poster_qr_none_without_link(folder):
    _poster(folder)
    assert ep.link_poster_qr(make_event(), folder, SETTINGS) == "none"


def test_recruit_fill_poster_qr_reports_event_page(folder):
    ev = make_event()
    inp = _published_info(folder)
    rin = _recruit(folder)
    _poster(folder, qr_url=_info_link(inp))
    link = tokens.public_link(EXEC, rin.page_id, "apply", rin.tokens["apply"])
    assert recruit.fill_poster_qr(ev, folder, link, event_page_state=True) == "event_page"
    assert recruit.fill_poster_qr(ev, folder, link) == "other"          # 옛 호출(API 응답 모양) 그대로
    assert ep.poster_qr_url(folder) == _info_link(inp)
    # HTML 판 주소도 소개 주소로 본다
    ep.write_inputs(folder, inp.model_copy(update={"export_base_url": "https://example.com/ev/"}))
    _poster(folder, qr_url="https://example.com/ev/index.html")
    assert recruit.fill_poster_qr(ev, folder, link, event_page_state=True) == "event_page"


def test_saved_slides_qr_suggestion(folder):
    _published_info(folder)
    rin = _recruit(folder)
    link = tokens.public_link(EXEC, rin.page_id, "apply", rin.tokens["apply"])
    ps.write_inputs(folder, "slides", SlidesInputs(slides=[SlideSpec(id="s1", kind="QR", qr_url=link)]))
    fs = ep.qr_findings(folder, SETTINGS, ep.read_inputs(folder))
    assert any("슬라이드" in f.message for f in fs)


def test_promo_qr_accepts_info_url():
    link = tokens.public_link(EXEC, "pinfo12345", "info", tokens.new_public_token())
    assert pq.app_webapp_access(link) == "i"
    pq.check_token_url(link)                                             # R12: 소개 주소는 홍보물 QR에 넣어도 된다
    fs = pq.url_findings(link)
    assert len(fs) == 1 and fs[0].level == "정보" and "이 앱 소개 페이지 주소" in fs[0].message
    rlink = tokens.public_link(EXEC, "pabcdefghi", "apply", tokens.new_public_token())
    assert "이 앱 모집 페이지 주소" in pq.url_findings(rlink)[0].message


# ---- 안내 문안 가져오기(4-1) -------------------------------------------------------------------

def _notice(folder: Path, **kw) -> None:
    p = folder / "outputs" / "notice"
    p.mkdir(parents=True, exist_ok=True)
    (p / "inputs.json").write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")


def test_directions_import_and_differ(folder):
    ev = make_event()
    assert ep.notice_directions(folder) is None
    _notice(folder, address="가상시 가상로 1", parking_note="주차 협소", arrive_by="13:50",
            links=[["배치도", "https://example.com/map.pdf"], ["옛 주소", "http://example.com/x"]])
    d = ep.default_inputs(ev, folder).directions                       # 처음 열 때 한 번 채움(저장 안 함)
    assert (d.address, d.parking, d.arrive_by) == ("가상시 가상로 1", "주차 협소", "13:50까지 도착")
    assert [(lk.name, lk.url) for lk in d.links] == [("배치도", "https://example.com/map.pdf")]   # https만
    ep.write_inputs(folder, EventPageInputs())
    assert ep.directions_differ(folder, ep.read_inputs(folder))
    new = ep.import_directions(ev, folder)
    assert new.directions.address == "가상시 가상로 1" and not ep.directions_differ(folder, new)
    edited = ep.merge_user_inputs(new, {"directions": {**new.directions.model_dump(), "address": "고친 주소"}}, now=NOW)
    assert not ep.directions_differ(folder, edited)                     # 가져온 뒤 사람이 고친 것은 그대로
    _notice(folder, address="바뀐 주소")
    assert ep.directions_differ(folder, edited)                         # 안내 문안이 바뀌면 다시 표시


def test_headline_suggestion_strips_facts():
    s = ep.headline_suggestion(make_event())
    assert "2027" not in s and "가상관" not in s and s


# ---- 바뀜·알림 초안(9장) ------------------------------------------------------------------------

def _meta_published(ev: Event, folder: Path, inp: EventPageInputs, *, copies: bool = True) -> None:
    body = ep.build_body(ev, folder, inp, SETTINGS, inp.status)
    meta = ep.read_meta(folder)
    meta.published_at = NOW
    meta.config_sha256 = ep.webapp_hash(body)
    meta.config_parts = ep.webapp_parts(body)
    meta.published_when, meta.published_where = (ep.when_text(ev), ev.venue.name) if copies else ("", "")
    ep.write_meta(folder, meta)


def test_webapp_changes_ignore_recruit_window_but_export_sees_it(folder):
    ev = make_event()
    rin = _recruit(folder)
    inp = _published_info(folder)
    _meta_published(ev, folder, inp)
    ep.note_exported(ev, folder, SETTINGS, now=NOW, export_dir="행사소개_2027-01-20")
    assert ep.judge_hits(ev, folder, SETTINGS) == []
    recruit.write_inputs(folder, rin.model_copy(update={"status": "closed", "deadline": START - timedelta(days=3)}))
    hits = ep.judge_hits(ev, folder, SETTINGS)
    assert [(h.kind, h.name, h.remedy) for h in hits] == [("내보낸 파일", "HTML 판", "reexport")]   # 모집 창·상태는 HTML 판만
    moved = make_event(starts_at=START + timedelta(days=1), ends_at=START + timedelta(days=1, hours=3))
    names = [(h.kind, h.name) for h in ep.judge_hits(moved, folder, SETTINGS)]
    assert ("올린 페이지", "일시") in names and ("내보낸 파일", "HTML 판") in names
    # 모집 토큰이 바뀌면 웹 앱판도(i1 모집 주소)
    recruit.write_inputs(folder, tokens.rotate_public_token(rin, "apply", now=NOW))
    assert ("올린 페이지", "신청 연결") in [(h.kind, h.name) for h in ep.judge_hits(ev, folder, SETTINGS)]


def test_changes_adapter_and_card(folder):
    from app import changes as ch
    from app.changes import pages as ch_pages
    ev = make_event()
    inp = _published_info(folder)
    assert ch_pages.published(folder, "event_page") is None
    _meta_published(ev, folder, inp)
    assert ch_pages.published(folder, "event_page").published_at == NOW
    moved = make_event(venue={"name": "가상관 202호", "map_url": "https://example.com/map"})
    c = ch.changes(moved, folder, "event_page")
    assert [i.text for i in c.items] == ["올린 페이지 바뀜(장소)"] and c.remedies == ["republish"]
    ep.write_inputs(folder, inp.model_copy(update={"status": "closed"}))
    assert ch.changes(moved, folder, "event_page").items == []         # 닫은 웹 앱판은 띠 없음


def test_notice_suggestions_with_and_without_copies(folder):
    ev = make_event()
    inp = _published_info(folder)
    _meta_published(ev, folder, inp)
    assert ep.notice_suggestions(ev, folder, inp, now=NOW) == []
    moved = make_event(venue={"name": "가상관 202호"}, starts_at=START + timedelta(days=1),
                       ends_at=START + timedelta(days=1, hours=3))
    texts = [n.text for n in ep.notice_suggestions(moved, folder, inp, now=NOW)]
    assert texts == ["장소가 가상관 101호에서 가상관 202호로 바뀌었습니다.",
                     f"일시가 {ep.when_text(ev)}에서 {ep.when_text(moved)}로 바뀌었습니다."]
    assert ep.notice_suggestions(moved, folder, inp, now=NOW)[0].date == NOW.date()
    # 이미 넣은 알림은 다시 제안하지 않는다
    have = inp.model_copy(update={"notices": [EventPageNotice(date=NOW.date(), text=texts[0])]})
    assert [n.text for n in ep.notice_suggestions(moved, folder, have, now=NOW)] == texts[1:]
    # 사본이 없는 옛 meta: 옛 값 없이
    _meta_published(ev, folder, inp, copies=False)
    texts = [n.text for n in ep.notice_suggestions(moved, folder, inp, now=NOW)]
    assert texts == ["장소가 가상관 202호로 바뀌었습니다.", f"일시가 {ep.when_text(moved)}로 바뀌었습니다."]


# ---- 화면 맥락·응답 경로(A-2·6-1) -----------------------------------------------------------------

def test_ctx_full_and_ended(folder):
    ev = make_event()
    inp = _published_info(folder)
    full = ep.build_ctx(ev, folder, inp, SETTINGS, now=NOW)
    assert (full["kind"], full["p"], full["label"]) == ("info", "i", "안내")
    I = full["info"]
    assert I["ended"] is False and I["now"] == NOW.isoformat() and I["apply_state"] is None   # 모집 연결 없음
    assert {"intro", "program", "talks", "apply", "notices", "directions", "v"} <= set(I)
    html = ep.build_ctx(ev, folder, inp, SETTINGS, now=None)["info"]
    assert html["now"] is None and html["apply_state"] is None
    closed = ep.build_ctx(ev, folder, inp.model_copy(update={"status": "closed"}), SETTINGS, now=NOW)["info"]
    assert closed == {"ended": True, "event_status": "정상", "kind_label": "공유회", "ends_at": "2027-01-20T17:00:00+09:00"}
    _recruit(folder)
    assert ep.build_ctx(ev, folder, inp, SETTINGS, now=NOW)["info"]["apply_state"] == "open"


def test_local_apply_state_order(folder):
    ev = make_event()
    assert ep.local_apply_state(ev, folder, now=NOW) == "none"
    rin = _recruit(folder)
    assert ep.local_apply_state(ev, folder, now=NOW) == "open"
    recruit.write_inputs(folder, rin.model_copy(update={"status": "test"}))
    assert ep.local_apply_state(ev, folder, now=NOW) == "before"
    recruit.write_inputs(folder, rin)
    assert ep.local_apply_state(ev, folder, now=START) == "closed"     # 창 뒤
    recruit.write_inputs(folder, rin.model_copy(update={"under14": True}))
    assert ep.local_apply_state(ev, folder, now=NOW) == "closed"
    recruit.write_inputs(folder, rin.model_copy(update={"capacity": 2, "on_full": "waitlist"}))
    m = recruit.read_meta(folder)
    m.remote_valid = 2
    recruit.write_meta(folder, m)
    assert ep.local_apply_state(ev, folder, now=NOW) == "waitlist"


def test_response_paths_skip_info(folder):
    from app.attendee.webapp import ExportPage
    page = ExportPage(ok=True, schema_version=1, columns=["rid"], rows=[], next_seq=0)
    with pytest.raises(att_validate.SchemaError):
        att_validate.validate_export(page, "info")                       # type: ignore[arg-type]
    _published_info(folder)
    ep.write_meta(folder, ep.read_meta(folder).model_copy(update={"config_sha256": "x"}))
    assert "event_page" not in att_pages.remote_summary(folder)
    assert tokens.MODULE_ACCESS["event_page"] == ("info",)


def test_build_ctx_facts_use_webapp_shape(tmp_path):
    """미리보기·시험 ctx의 facts는 웹 앱 ev.facts 모양(organizer)이어야 Page.html 확인 띠에 부서가 나온다."""
    import inspect
    from app.attendee import event_page as ep_mod
    src = inspect.getsource(ep_mod.build_ctx)
    assert '"organizer": f.get("dept"' in src


# ---- 검토 지적 고침(#0·#1·#4·#7·#8·#9) ----------------------------------------------------------

def test_check_url_matches_webapp_rule():
    """#1·#9: 소문자 https://만, 제어 문자·역슬래시·공백·<>"' 없음 — Code.gs·Page.html /^https:\\/\\/[^\\s<>"']+$/ 와 같게."""
    for bad in ("HTTPS://example.com/a", "Https://example.com", "https://exa\x00mple.com", "https://example.com/\x7f",
                "https://example.com\\a", "https://example.com/a b", "https://example.com/<x>", "https://"):
        with pytest.raises(ep.EventPageError):
            ep.check_url(bad, "주소")
        assert ep._safe_url(bad) == ""
        from app.attendee import event_page_export as X
        assert X.safe_url(bad) == ""
    assert ep.check_url("https://example.com/a?b=1", "주소") == "https://example.com/a?b=1"
    cur = EventPageInputs()
    for bad in ("HTTPS://example.com/form", "https://example.com/\x01", "https://example.com\\x"):
        with pytest.raises(ep.EventPageError):
            ep.merge_user_inputs(cur, {"apply_url": bad}, now=NOW)


def test_visible_until_naive_is_kst(folder):
    """#7: 시간대 없는 visible_until은 KST로 저장한다(이후 화면 판정이 깨지지 않게)."""
    new = ep.merge_user_inputs(EventPageInputs(), {"visible_until": "2027-02-01T10:00:00"}, now=NOW)
    assert new.visible_until == datetime(2027, 2, 1, 10, 0, tzinfo=KST) and new.visible_until.tzinfo is not None
    ev = make_event()
    assert ep.visible_until(ev, EventPageInputs(visible_until=datetime(2027, 2, 1, 10, 0))).tzinfo is not None
    ep.write_inputs(folder, new)
    ep.build_view(ev, folder, SETTINGS, now=NOW)                         # 500(naive 비교) 없이 지어진다
    assert not ep.ended(ev, EventPageInputs(visible_until=datetime(2027, 2, 1, 10, 0)), now=NOW)


def test_venue_map_url_only_safe_and_short(folder):
    """#8: venue.map_url은 https·300자 이하만 i1에 싣고, 아니면 빼고 '주의'."""
    long_url = "https://example.com/" + "a" * 300
    for bad in (long_url, "HTTPS://example.com/map", "http://example.com/map"):
        ev = make_event(venue={"name": "가상관 101호", "kind": "강의실", "map_url": bad})
        info = ep.build_info(ev, folder, EventPageInputs(), SETTINGS)
        assert info["i1"]["directions"]["map_url"] == ""
        fs = ep.gate_findings(ev, folder, EventPageInputs(), SETTINGS, now=NOW)
        assert any(f.level == "주의" and "지도 주소" in f.message for f in fs)
    ev = make_event()
    assert ep.build_info(ev, folder, EventPageInputs(), SETTINGS)["i1"]["directions"]["map_url"] == "https://example.com/map"
    assert not any("지도 주소" in f.message for f in ep.gate_findings(ev, folder, EventPageInputs(), SETTINGS, now=NOW))


def _names(folder: Path, names: list[str]) -> None:
    priv = folder / "private"
    priv.mkdir(exist_ok=True)
    (priv / "names.json").write_text(json.dumps({"mask": names}, ensure_ascii=False), encoding="utf-8")


def test_gate_free_text_names_and_mobile(folder):
    """#0: 공개 자유 글 칸(식순 주제·소속, 대상, 비용·상태 한 줄·알림, 찾아오는 길)의 이름(공개 꺼짐일 때만)·휴대전화는 오류."""
    _names(folder, ["가상내빈"])
    ev = make_event(audience={"description": "가상내빈 교수 연구실 학생", "capacity": 40})
    inp = EventPageInputs(fee="문의 010-1234-5678",
                          notices=[EventPageNotice(date=NOW.date(), text="가상총장 축사 추가")],
                          directions={"parking": "주차는 가상내빈에게 문의", "etc": "개인 메일 gasang@" + "gmail.com"})
    fs = ep.gate_findings(ev, folder, inp, SETTINGS, now=NOW)
    errs = [f for f in fs if f.level == "오류"]
    msgs = " / ".join(f.message for f in errs)
    assert "대상 · 이름" in msgs and "알림 1 · 이름" in msgs and "찾아오는 길 주차 · 이름" in msgs
    assert "비용 · 문의처가 휴대전화" in msgs and "찾아오는 길 기타 · 문의처가 개인 메일" in msgs
    assert all("가상내빈" not in (f.excerpt or "") for f in errs if f.kind == "이름")   # 이름 자리는 지운다
    assert ep.publish_gate(fs, inp.model_copy(update={"status": "test"}))
    # 이름 공개를 켜고 동의하면 이름은 막지 않는다 — 휴대전화는 그래도 막는다
    shown = inp.model_copy(update={"show_speaker_names": True, "speaker_consent_at": NOW})
    fs2 = [f for f in ep.gate_findings(ev, folder, shown, SETTINGS, now=NOW) if f.level == "오류"]
    assert not any(f.kind == "이름" for f in fs2) and any("비용 · 문의처가 휴대전화" in f.message for f in fs2)
    # 식순 주제·소속
    ev2 = make_event(program=[ProgramItem(start="14:00", title="발표", owner="가상발표", affiliation="가상대",
                                          topic="가상발표 교수의 사례")])
    fs3 = ep.gate_findings(ev2, folder, EventPageInputs(), SETTINGS, now=NOW)
    assert any(f.level == "오류" and f.message.startswith("식순 1번째 줄 주제 · ") for f in fs3)


def test_free_text_findings_on_import_and_first_view(folder):
    """#0: 안내 문안에서 가져온 값(처음 화면 default_inputs·[가져오기] 응답)의 걸린 줄이 화면 findings에 보인다."""
    ev = make_event()
    _notice(folder, address="가상시 가상로 1", parking_note="주차 문의 010-1111-2222")
    first = ep.build_view(ev, folder, SETTINGS, now=NOW)                 # 저장 전 — 제안값으로 짓는다
    assert first.inputs.directions.parking and any("찾아오는 길 주차 · " in f.message for f in first.findings)
    ep.write_inputs(folder, EventPageInputs())
    ep.import_directions(ev, folder)
    view = ep.build_view(ev, folder, SETTINGS, now=NOW)
    assert any(f.level == "오류" and "찾아오는 길 주차 · " in f.message for f in view.findings)


def test_publish_gate_shown_before_first_publish(folder):
    """검사 판에 오류가 있으면 준비(draft)·닫힘에서도 [페이지 올리기(시험)] 전에 막는 이유가 보인다(publish가 보는 관문과 같음)."""
    ev = make_event()
    ep.write_inputs(folder, EventPageInputs(headline="12월 10일 사례 공유"))
    view = ep.build_view(ev, folder, SETTINGS, now=NOW)
    assert view.status == "draft" and view.publish_gate and "한 줄 요약" in view.publish_gate
    ep.write_inputs(folder, EventPageInputs(headline="12월 10일 사례 공유", status="closed"))
    assert ep.build_view(ev, folder, SETTINGS, now=NOW).publish_gate
    ep.write_inputs(folder, EventPageInputs(headline="사례를 나누는 자리"))
    assert ep.build_view(ev, folder, SETTINGS, now=NOW).publish_gate is None
    # draft의 관문은 시험(test)으로 올릴 때 것 — 공개 전 휴대폰 확인은 막지 않는다
    assert ep.publish_target(EventPageInputs()) == "test" and ep.publish_target(EventPageInputs(status="open")) == "open"


def test_view_export_dir_name_only_when_folder_exists(folder):
    """HTML 내보내기 폴더 이름(경로 아님)을 화면에 준다. 폴더가 지워졌으면 비운다."""
    ev = make_event()
    ep.write_inputs(folder, EventPageInputs())
    meta = ep.read_meta(folder)
    meta.export_dir = "행사소개_2026-12-01_0900"
    ep.write_meta(folder, meta)
    assert ep.build_view(ev, folder, SETTINGS, now=NOW).export_dir == ""
    (ep.export_root(folder) / "행사소개_2026-12-01_0900").mkdir(parents=True)
    assert ep.build_view(ev, folder, SETTINGS, now=NOW).export_dir == "행사소개_2026-12-01_0900"


def test_unpublished_qr_warning_on_poster_and_banner(folder):
    """#4: 포스터·현수막 검사 판 — QR이 소개 주소인데 공개 전이면 '주의'."""
    from app.contracts import Settings
    from app.promo import banner as bn
    from app.promo import poster_api
    inp = _published_info(folder)                                       # status=test
    link = _info_link(inp)
    _poster(folder, qr_url=link)
    w = ep.unpublished_qr_warning(folder, link)
    assert w
    pin = ps.read_inputs(folder, "poster")
    fs = poster_api.view_findings(make_event(), folder, "poster", pin, None)
    assert any(f.level == "주의" and f.message == w for f in fs)
    ps.write_inputs(folder, "banner", BannerInputs(items=[BannerItem(id="b1", kind="가로 현수막", w_mm=5000, h_mm=900, show_qr=True)]))
    assert any(f.level == "주의" and f.message == w for f in bn.unpublished_qr_findings(folder))
    bfs = bn.module_findings(make_event(), folder, Settings())
    assert any(f.level == "주의" and f.message == w for f in bfs)
    # 공개하면 경고가 사라진다
    ep.write_inputs(folder, inp.model_copy(update={"status": "open"}))
    assert not any(f.message == w for f in poster_api.view_findings(make_event(), folder, "poster", pin, None))
    assert not bn.unpublished_qr_findings(folder)


def _js_state(h: str, now: datetime) -> dict:
    """미리보기 HTML의 부트스트랩 I를 실제 Page.html 판정(infoState)에 넣어 본다(node)."""
    import shutil
    import subprocess
    from app.attendee import event_page_export as X
    node = shutil.which("node")
    if node is None:
        pytest.skip("node가 없습니다")
    m = re.search(r"var I=(\{.*?\});var now=", h, re.S)
    assert m
    js = X.page_fragments().js + f"\nprocess.stdout.write(JSON.stringify(infoState({m.group(1)}, {int(now.timestamp() * 1000)})));"
    return json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True, timeout=20).stdout)


def test_preview_uses_local_full_and_closed_state(folder):
    """#3·#10: 미리보기는 로컬이 아는 신청 상태(정원 포함)와 닫힘으로 그린다."""
    from app.attendee import event_page_export as X
    ev = make_event()
    rin = _recruit(folder, capacity=30, on_full="close")
    m = recruit.read_meta(folder)
    m.remote_valid = 30
    recruit.write_meta(folder, m)
    inp = _published_info(folder)
    h = X.render_preview(ev, folder, SETTINGS, now=NOW)
    assert '"apply_state":"full"' in h
    st = _js_state(h, NOW)
    assert st["view"] == "full" and st["badge"]["text"] == "정원 마감"
    assert rin.capacity == 30
    ep.write_inputs(folder, inp.model_copy(update={"status": "closed"}))
    h2 = X.render_preview(ev, folder, SETTINGS, now=NOW)
    assert '"ended":true' in h2 and 'id="info-full"' not in h2
    assert re.search(r'id="info-ended"(?! hidden)', h2) and 'id="info-ended" hidden' not in h2
    assert _js_state(h2, NOW)["view"] == "ended"



# ---- 사용자 관점 검토 반영(C1·C2·문구) ------------------------------------------------------------

def test_poster_state_stale_for_old_token_and_other_version(folder):
    """C2: 이 행사 소개 주소지만 지금 QR이 가리킬 주소와 다르면 'stale'. 정확히 같을 때만 'event_page'."""
    ev = make_event()
    inp = _published_info(folder)
    _poster(folder)
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "filled"
    old = ep.poster_qr_url(folder)
    assert ep.poster_state(folder, old, settings=SETTINGS) == "event_page"
    assert ep.poster_state(folder, old) == "event_page"                    # 설정 없이도(판·토큰으로)
    ep.write_inputs(folder, tokens.rotate_public_token(ep.read_inputs(folder), "info", now=NOW))
    assert ep.poster_state(folder, old, settings=SETTINGS) == "stale"
    assert ep.poster_state(folder, old) == "stale"
    fs = ep.qr_findings(folder, SETTINGS, ep.read_inputs(folder))
    assert any(f.level == "주의" and "바꾸기 전 주소" in f.message and "토큰" not in f.message for f in fs)
    assert "24시간" in (ep.unpublished_qr_warning(folder, old) or "")
    # 인쇄 기록 없음 → 자동으로 새 주소로
    notes = ep.relink_stale_poster(ev, folder, SETTINGS)
    assert notes and notes[0].level == "정보"
    assert ep.poster_qr_url(folder) == ep.qr_link(folder, SETTINGS) != old
    # HTML 판을 확인하고 qr_target=export로 두면 웹 앱판 QR은 '다른 판' = stale
    cur = ep.read_inputs(folder)
    ep.write_inputs(folder, cur.model_copy(update={"export_base_url": "https://example.com/ev/",
                                                   "export_verified_at": NOW, "qr_target": "export"}))
    assert ep.poster_state(folder, ep.poster_qr_url(folder), settings=SETTINGS) == "stale"
    fs = ep.qr_findings(folder, SETTINGS, ep.read_inputs(folder))
    assert any(f.level == "정보" and "다른 판" in f.message for f in fs)
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "filled"           # 인쇄 기록 없으면 바꾼다
    assert ep.poster_qr_url(folder) == "https://example.com/ev/"
    assert inp.page_id


def test_rotate_relinks_or_warns_by_printed(folder):
    """C2: rotate — 인쇄 기록이 없으면 포스터 QR 자동 재연결, 있으면 경고만(PRINTED_STALE_NOTE)."""
    ev = make_event()
    ep.write_inputs(folder, _published_info(folder).model_copy(update={"status": "draft"}))   # 웹 앱 호출 없이
    _poster(folder)
    ep.link_poster_qr(ev, folder, SETTINGS)
    old = ep.poster_qr_url(folder)
    _, notes = ep.rotate(ev, folder, SETTINGS, None, now=NOW)
    assert ep.poster_qr_url(folder) != old and ep.poster_qr_url(folder) == ep.qr_link(folder, SETTINGS)
    assert any("지금 소개 주소로 바꿨습니다" in f.message for f in notes)
    meta = ps.new_meta("poster")
    meta.promo_exports = [PromoExport(format="pdf", file="a.pdf", from_sha256="x", font_sha256="y", at=NOW)]
    ps.write_meta(folder, meta)
    printed_qr = ep.poster_qr_url(folder)
    _, notes = ep.rotate(ev, folder, SETTINGS, None, now=NOW)
    assert ep.poster_qr_url(folder) == printed_qr
    assert any(f.message == ep.PRINTED_STALE_NOTE for f in notes)
    assert ep.link_poster_qr(ev, folder, SETTINGS) == "printed"
    assert ep.poster_notes("printed", "stale")[0].message == ep.PRINTED_STALE_NOTE


def test_unpublished_qr_warning_only_test_webapp_and_closed_text(folder):
    """'아직 공개 전'은 test이고 웹 앱판 주소일 때만. 닫은 페이지는 닫힘 문구, HTML 판 주소는 띠 경고 없음."""
    inp = _published_info(folder, export_base_url="https://example.com/ev/", export_verified_at=NOW)
    link = _info_link(inp)
    assert "시험 중" in (ep.unpublished_qr_warning(folder, link) or "")
    assert ep.unpublished_qr_warning(folder, "https://example.com/ev/") is None
    ep.write_inputs(folder, inp.model_copy(update={"status": "closed"}))
    w = ep.unpublished_qr_warning(folder, link) or ""
    assert "닫은" in w and "시험 중" not in w and "[다시 올리기(시험)]" in w
    ep.write_inputs(folder, inp.model_copy(update={"status": "open"}))
    assert ep.unpublished_qr_warning(folder, link) is None


def test_user_facing_texts_have_no_internal_words(folder):
    ev = make_event()
    inp = _published_info(folder, show_speaker_names=True, visible_until=NOW - timedelta(days=1))
    msgs = [f.message for f in ep.gate_findings(ev, folder, inp, SETTINGS, now=NOW)]
    assert any("[공개 범위] 탭에서 '발표자 이름을 공개합니다'" in m for m in msgs)
    assert any("'전체 내용을 보여 줄 마지막 시각'이 이미 지났습니다" in m for m in msgs)
    with pytest.raises(ep.EventPageError) as e:
        ep.merge_user_inputs(EventPageInputs(), {"show_speaker_names": True}, now=NOW)
    assert "[공개 범위] 탭" in str(e.value)
    every = msgs + [str(e.value), ep.EXTERNAL_NOTE, ep.PRINTED_NOTE, ep.PRINTED_STALE_NOTE,
                    *[f.message for r in ("other", "printed", "external") for f in ep.poster_notes(r)]]
    for m in every:
        for bad in ("visible_until", "토큰", "[발표자 공개 동의 확인]", "[소개 주소로 바꾸기]", "inputs.json", "바꿀까요?"):
            assert bad not in m, (bad, m)
    assert "[올리기] 탭의 [포스터 QR을 소개 주소로]" in ep.EXTERNAL_NOTE


def test_event_status_counts_as_page_change(folder):
    """상태(연기·취소) 바뀜은 웹 앱판·HTML 판 바뀜 판정에 든다."""
    ev = make_event()
    inp = _published_info(folder)
    a = ep.export_fingerprint(ev, folder, inp, SETTINGS)[0]
    b = ep.export_fingerprint(ev, folder, inp.model_copy(update={"event_status": "연기"}), SETTINGS)[0]
    assert a != b
    body = ep.build_body(ev, folder, inp, SETTINGS)
    body2 = ep.build_body(ev, folder, inp.model_copy(update={"event_status": "취소"}), SETTINGS)
    assert ep.webapp_parts(body)["소개 내용"] != ep.webapp_parts(body2)["소개 내용"]
