"""3단계 참석자 안내(notice) 시험 — 골격·고정 블록·message 프로필 검사·받는 사람 목록·CSV·API·종단 생성.

값은 모두 지어낸 것이다(이름 '가상NN', 전화 010-0000-xxxx, 메일 example.com).
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import privacy
from app.blocks import insert_blocks, strip_boundaries
from app.blocks.markers import spec_of
from app.checks.message import message_findings
from app.checks.module_check import check_module_document
from app.contracts import (
    Attendee, NoticeAudience, NoticeInputs, Profile, RecipientsQuery, RosterFile, RosterSource,
)
from app.events.schema import Event
from app.notice import recipients as rc
from app.notice import service
from app.notice.blocks import contact_line, fact_lines, notice_blocks, parking_lines, seat_lines, sender_line
from app.notice.models import NoticeExportRequest
from app.notice.prompt import build_skeleton, notice_prompt_values
from app.notice.text import common_text, fill_text, parse_sections, section_text, sms_bytes
from app.prompting import assemble, build_values
from app.prompting.template import PromptError

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING


def change_texts(doc: dict) -> list[str]:
    """DocView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in doc["changes"]["items"]]

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 1, 14, 0, tzinfo=KST)


def _event(**kw) -> Event:
    data = {"id": "ev_notice", "schema_version": 2, "revision": 1,
            "created_at": "2026-11-01T09:00:00+09:00", "updated_at": "2026-11-01T09:00:00+09:00", **SHARING}
    data.update(kw)
    return Event.model_validate(data)


def _people() -> list[Attendee]:
    return [
        Attendee(id="a_000000000001", name="가상일", category="참석자", phone="010-0000-0001",
                 email="v01@example.com", attendance="참석", consent={"연락": "동의"}, seat="가-1"),
        Attendee(id="a_000000000002", name="가상이", category="참석자", phone="010-0000-0002",
                 attendance="미정", consent={"연락": "동의"}, seat=""),
        Attendee(id="a_000000000003", name="가상삼", category="참석자", phone="010-0000-0003",
                 attendance="불참", consent={"연락": "동의"}),
        Attendee(id="a_000000000004", name="가상사", category="참석자", attendance="참석",
                 consent={"연락": "미동의"}),
        Attendee(id="a_000000000005", name="가상오", category="참석자", attendance="참석"),          # 연락처 없음
        Attendee(id="a_000000000006", name="가상육", category="참석자", phone="02-000",               # 형식 오류
                 attendance="참석", consent={"연락": "동의"}),
        Attendee(id="a_000000000007", name="가상칠", category="내빈", affiliation="가상기관", position="원장",
                 phone="010-0000-0007", email="v07@example.com", attendance="참석", tags=["오찬"],
                 seat="단상-1"),                                                                   # 동의 모름
        Attendee(id="a_000000000008", name="가상팔", category="스태프", phone="010-0000-0008",
                 attendance="참석", consent={"연락": "동의"}, tags=["오찬"]),
    ]


def _roster(people=None, **kw) -> RosterFile:
    return RosterFile(revision=3, attendees=_people() if people is None else people, **kw)


def _write_roster(folder: Path, roster: RosterFile, salt: bytes | None = b"s" * 32) -> None:
    path = privacy.roster_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(roster.model_dump_json(), encoding="utf-8")
    if salt is not None:
        privacy.roster_salt_path(folder).write_bytes(salt)


SECRETS = ["가상일", "가상이", "가상삼", "가상사", "가상오", "가상육", "가상칠", "가상팔",
           "010-0000-0001", "010-0000-0007", "v01@example.com", "v07@example.com", "가-1", "단상-1"]


# ---- 골격·지침 ----------------------------------------------------------------------

def test_skeleton_has_section_pair_per_audience_and_channel():
    inp = NoticeInputs(audiences=[
        NoticeAudience(key="general", label="일반 참석자", categories=["참석자"], include_seat=True),
        NoticeAudience(key="vip", label="내빈·발표자", categories=["내빈"], channels=["메일"], include_parking=True),
    ])
    sk = build_skeleton(_event(), inp)
    assert sk.startswith("# 2026 가상 연구성과 공유회 참석자 안내 문안")
    assert "## 문자 — 일반 참석자" in sk and "## 메일 — 일반 참석자" in sk
    assert "## 메일 — 내빈·발표자" in sk and "## 문자 — 내빈·발표자" not in sk
    general = sk.split("## 메일 — 일반 참석자")[0]
    assert "좌석: 〔좌석〕" in general and "〔안내:좌석〕" in general and "〔안내:주차〕" not in general
    vip = sk.split("## 메일 — 내빈·발표자")[1]
    assert "〔안내:주차〕" in vip and "〔좌석〕" not in vip
    assert vip.count("〔안내:발신〕") == 2 and "〔받는분〕 안녕하세요." in vip


def test_skeleton_sanitizes_user_labels():
    inp = NoticeInputs(audiences=[NoticeAudience(key="x", label="〔표:예산〕 오찬\n대상", tags=["오찬"])])
    sk = build_skeleton(_event(title="가상 〔행사〕"), inp)
    assert "〔표:예산〕" not in sk and "〔행사〕" not in sk
    assert "## 문자 — [표:예산] 오찬 대상" in sk


def test_assemble_notice_keeps_code_skeleton_markers_raw():
    ev = _event()
    values = build_values("notice", ev, NoticeInputs())
    p = assemble("notice", "draft", values)
    sk = values["skeleton"]
    assert sk in p.system and "〔안내:사실〕" in sk and "〔받는분〕" in sk and "〔좌석〕" not in sk
    assert "## 문자 — 일반 참석자" in p.system and "## 메일 — 스태프" in p.system
    assert "행사 기본 사실" in p.user and "부탁 사항 요점" in p.user and "안내 대상군" in p.user
    with pytest.raises(PromptError):
        assemble("notice", "draft", values, skeleton="# 덮어쓰기")
    with pytest.raises(PromptError):
        assemble("notice", "review", values)


def test_prompt_values_do_not_contain_roster_or_links():
    inp = NoticeInputs(arrive_by="13:50", address="가상시 가상로 1", parking_note="주차 공간이 협소합니다",
                       links=[("좌석 배치도", "https://example.com/seat")], requests=["신분증 지참"])
    extra, blocks = notice_prompt_values(_event(), inp, [("행사명", "가상")])
    text = extra["skeleton"] + "\n".join(b for _, b in blocks)
    assert "13:50까지" in text and "신분증 지참" in text and "주차 공간이 협소합니다" in text
    assert "https://example.com/seat" not in text


# ---- 고정 블록 ----------------------------------------------------------------------

def test_notice_markers_are_repeatable_blocks():
    for key in ("안내:사실", "안내:좌석", "안내:주차", "안내:문의", "안내:발신"):
        assert spec_of(key) is not None and spec_of(key).repeatable
    assert spec_of("받는분") is None and spec_of("좌석") is None


def test_notice_blocks_contents():
    ev = _event()
    inp = NoticeInputs(arrive_by="13:50", address="가상시 가상로 1", parking_note="대중교통을 이용해 주십시오",
                       links=[("좌석 배치도", "https://example.com/seat"), ("주차 안내", "https://example.com/p"),
                              ("행사 누리집", "https://example.com/home")])
    facts = fact_lines(ev, inp)
    assert facts.splitlines() == [
        "1. 일시: 2026. 12. 4.(금) 14:00~16:30",
        "2. 장소: 가상관 101호 세미나실(가상시 가상로 1)",
        "3. 도착: 13:50까지",
        "4. 행사 누리집: https://example.com/home",
    ]
    assert seat_lines(inp) == "좌석 배치도: https://example.com/seat"
    assert parking_lines(inp) == "대중교통을 이용해 주십시오\n주차 안내: https://example.com/p"
    assert seat_lines(NoticeInputs()) == "" and parking_lines(NoticeInputs()) == ""
    p = Profile(name="김가상", department="가상연구지원팀", phone="052-000-1234")
    assert contact_line(p) == "가상연구지원팀 김가상(052-000-1234)"
    assert sender_line(p) == "가상연구지원팀 김가상"
    assert contact_line(Profile()) == "[확인 필요: 문의처]" and sender_line(Profile()) == "[확인 필요: 보내는 사람]"
    assert set(notice_blocks(ev, inp.model_dump(), p)) == {"안내:사실", "안내:좌석", "안내:주차", "안내:문의", "안내:발신"}


def _filled_doc(inp: NoticeInputs, body_line: str = "참석해 주셔서 감사합니다.") -> str:
    """골격의 <…> 자리를 채우고 블록을 끼운 문서(경계 주석 포함)."""
    import re
    ev = _event()
    sk = build_skeleton(ev, inp)
    draft = re.sub(r"<[^<>\n]+>", body_line, sk)
    blocks = notice_blocks(ev, inp, Profile(name="김가상", department="가상연구지원팀", phone="052-000-1234"))
    return insert_blocks(draft, blocks).markdown


def test_insert_repeats_line_blocks_in_every_section():
    inp = NoticeInputs(audiences=[NoticeAudience(key="general", label="일반 참석자", categories=["참석자"]),
                                  NoticeAudience(key="staff", label="스태프", categories=["스태프"])])
    md = strip_boundaries(_filled_doc(inp))
    assert md.count("1. 일시: 2026. 12. 4.(금) 14:00~16:30") == 4
    assert "〔안내:" not in md
    assert md.count("가상연구지원팀 김가상(052-000-1234)") == 2      # 문자 '문의:' 줄
    assert md.count("가상연구지원팀 김가상 드림.") == 2


# ---- 글 구획·채우기 -----------------------------------------------------------------

def test_parse_sections_and_fill():
    inp = NoticeInputs(audiences=[NoticeAudience(key="general", label="일반 참석자", categories=["참석자"],
                                                 include_seat=True)])
    secs = parse_sections(_filled_doc(inp))
    assert [(s.channel, s.label) for s in secs] == [("문자", "일반 참석자"), ("메일", "일반 참석자")]
    sms, mail = secs
    assert "<!--" not in sms.body and sms.body.startswith("[2026 가상 연구성과 공유회 안내]")
    assert sms.personalized and sms.has_seat
    assert mail.subject == "[2026 가상 연구성과 공유회] 행사 안내"
    assert mail.body.startswith("〔받는분〕 안녕하세요. 울산대학교 가상연구지원팀 김가상입니다.")
    common = common_text(mail)
    assert common.startswith("제목: [2026 가상 연구성과 공유회] 행사 안내\n\n안녕하세요.")
    filled = fill_text(section_text(mail), "가상일", "가-1")
    assert "가상일 님, 안녕하세요." in filled and "좌석: 가-1" in filled and "〔" not in filled
    assert "좌석: [확인 필요: 좌석]" in fill_text(section_text(mail), "가상이", "")
    assert sms_bytes("가a\n") == 4


# ---- message 프로필 검사 --------------------------------------------------------------

def test_message_findings_length_and_marks():
    inp = NoticeInputs(audiences=[NoticeAudience(key="general", label="일반 참석자", categories=["참석자"],
                                                 include_seat=True)])
    md = _filled_doc(inp)
    found = message_findings(md, inp)
    kinds = [(f.level, f.kind) for f in found]
    assert ("주의", "문자 길이") in kinds and not any(k == "끼움 칸" for _, k in kinds)
    long_md = _filled_doc(inp, body_line="가" * 1100)
    assert any("장문 한도" in f.message for f in message_findings(long_md, inp))
    # 좌석 줄을 지운 문안 → 주의, 지어낸 표식 → 오류
    md2 = md.replace("좌석: 〔좌석〕", "").replace("참석해 주셔서 감사합니다.", "〔이름〕님 반갑습니다.", 1)
    found2 = message_findings(md2, inp)
    assert any(f.kind == "끼움 칸" and f.level == "주의" and "좌석 칸" in f.message for f in found2)
    assert any(f.kind == "끼움 칸" and f.level == "오류" and f.excerpt == "〔이름〕" for f in found2)


def test_module_check_allows_yearless_date_in_sms_and_no_end_mark():
    inp = NoticeInputs(audiences=[NoticeAudience(key="general", label="일반 참석자", categories=["참석자"])])
    md = _filled_doc(inp, body_line="12. 4.(금) 행사에 와 주셔서 감사합니다.")
    found = check_module_document("notice", md, _event(), inp.model_dump())
    kinds = {f.kind for f in found}
    assert "필수 사실 누락" not in kinds and "날짜 표기" not in kinds and "끝 표시" not in kinds
    assert "요일" not in kinds and "고정 블록" not in kinds
    assert "문자 길이" in kinds
    wrong = md.replace("12. 4.(금) 행사", "12. 4.(토) 행사", 1)
    assert any(f.kind == "요일" for f in check_module_document("notice", wrong, _event(), inp.model_dump()))


# ---- 받는 사람 ------------------------------------------------------------------------

def test_select_audience_and_exclusions():
    roster = _roster()
    inp = NoticeInputs()
    general = rc.select(roster, RecipientsQuery(audience="general"), inp)
    assert [a.name for a in general] == ["가상일", "가상이", "가상삼", "가상사", "가상오", "가상육"]
    v = rc.view("general", general, personalized=False)
    assert v.phones == ["010-0000-0001", "010-0000-0002"] and v.emails == ["v01@example.com"]
    assert v.excluded == {"불참": 1, "연락 미동의": 1, "연락처 없음": 1, "형식 오류": 1}
    assert v.consent_unknown == 0
    vip = rc.view("vip", rc.select(roster, RecipientsQuery(audience="vip"), inp), personalized=True)
    assert vip.phones == ["010-0000-0007"] and vip.consent_unknown == 1 and vip.personalized
    # 기본 넷째 대상군(표지 없음)은 아무도 없다. 표지를 적으면 구분과 무관하게 맞는 사람
    assert rc.select(roster, RecipientsQuery(audience="tagged"), inp) == []
    tagged = NoticeInputs(audiences=[NoticeAudience(key="lunch", label="오찬", tags=["오찬"])])
    assert [a.name for a in rc.select(roster, RecipientsQuery(audience="lunch"), tagged)] == ["가상칠", "가상팔"]
    both = NoticeInputs(audiences=[NoticeAudience(key="x", label="내빈 오찬", categories=["내빈"], tags=["오찬"])])
    assert [a.name for a in rc.select(roster, RecipientsQuery(audience="x"), both)] == ["가상칠"]
    with pytest.raises(rc.UnknownAudience):
        rc.select(roster, RecipientsQuery(audience="nope"), inp)


def test_split_by_channel():
    people = _people()
    sms = rc.split(people, "문자")
    assert [a.name for a in sms.included] == ["가상일", "가상이", "가상칠", "가상팔"]
    mail = rc.split(people, "메일")
    assert [a.name for a in mail.included] == ["가상일", "가상칠"]
    assert mail.excluded == {"불참": 1, "연락 미동의": 1, "연락처 없음": 4}     # 메일은 이메일만 본다
    assert sms.excluded == {"불참": 1, "연락 미동의": 1, "연락처 없음": 1, "형식 오류": 1}


def test_select_filters():
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=KST)
    people = _people()
    people[0] = people[0].model_copy(update={"seat_changed_at": t0 + timedelta(hours=2)})
    people[1] = people[1].model_copy(update={"seat_changed_at": t0 - timedelta(hours=2), "sources": ["s_on"]})
    roster = _roster(people, sources=[
        RosterSource(id="s_on", label="현장 서명부", file_kind="manual", imported_at=t0)])
    inp = NoticeInputs()
    q = RecipientsQuery(filter="seat_changed_since", since=t0)
    assert [a.name for a in rc.select(roster, q, inp)] == ["가상일"]
    assert [a.name for a in rc.select(roster, RecipientsQuery(filter="seat_changed_since"), inp,
                                      last_export_at=None)] == ["가상일", "가상이"]
    assert [a.name for a in rc.select(roster, RecipientsQuery(filter="onsite_added"), inp)] == ["가상이"]
    sent = {"a_000000000001", "a_000000000007"}
    left = rc.select(roster, RecipientsQuery(audience="general", filter="not_sent"), inp, sent_ids=sent)
    assert "가상일" not in [a.name for a in left] and "가상이" in [a.name for a in left]
    picked = rc.select(roster, RecipientsQuery(attendee_ids=["a_000000000008", "a_none"]), inp)
    assert [a.name for a in picked] == ["가상팔"]


def test_load_roster_missing_and_broken(tmp_path):
    assert rc.load_roster(tmp_path).attendees == []
    path = privacy.roster_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{깨짐", encoding="utf-8")
    with pytest.raises(rc.RosterUnreadable):
        rc.load_roster(tmp_path)


# ---- 서비스: 화면·CSV ---------------------------------------------------------------

def _folder_with_doc(tmp_path: Path, inp: NoticeInputs) -> Path:
    from app.docs import store as ds
    folder = tmp_path / "ev"
    (folder / "outputs" / "notice").mkdir(parents=True)
    (folder / "outputs" / "notice" / "inputs.json").write_text(inp.model_dump_json(), encoding="utf-8")
    ds.part_path(folder, "notice").write_text(_filled_doc(inp), encoding="utf-8")
    _write_roster(folder, _roster())
    return folder


def _inp_seat() -> NoticeInputs:
    return NoticeInputs(audiences=[
        NoticeAudience(key="general", label="일반 참석자", categories=["참석자"], include_seat=True),
        NoticeAudience(key="vip", label="내빈·발표자", categories=["내빈", "발표자"]),
        NoticeAudience(key="tagged", label="표지 대상군"),
        NoticeAudience(key="nobody", label="발표자만", categories=["발표자"]),
    ])


def test_notice_view_counts_texts_and_findings(tmp_path):
    folder = _folder_with_doc(tmp_path, _inp_seat())
    v = service.notice_view(_event(), folder, NOW)
    assert v.has_document and v.roster_revision == 3 and not v.night
    general = v.audiences[0]
    assert general.recipients == 2 and general.seat_missing == 1
    assert {t.channel for t in general.texts} == {"문자", "메일"}
    sms = next(t for t in general.texts if t.channel == "문자")
    assert sms.personalized and sms.bytes and sms.bytes > 90
    mail = next(t for t in general.texts if t.channel == "메일")
    assert mail.subject and "〔받는분〕" not in mail.text
    kinds = [(f.kind, f.message) for f in v.findings]
    assert any(k == "받는 사람 없음" and "발표자만" in m for k, m in kinds)
    assert not any("표지 대상군" in m for _, m in kinds)          # 조건 없는 대상군은 알리지 않음
    assert any(k == "끼움 칸" and "1명" in m for k, m in kinds)
    dump = v.model_dump_json()
    assert "010-0000" not in dump and "example.com" not in dump and "가상일" not in dump
    assert service.notice_view(_event(), folder, NOW.replace(hour=22)).night
    assert service.notice_view(_event(), folder, NOW.replace(hour=7)).night


def test_export_csv_fills_each_recipient_and_logs(tmp_path):
    folder = _folder_with_doc(tmp_path, _inp_seat())
    req = NoticeExportRequest(query=RecipientsQuery(audience="general"), channel="메일")
    res = service.export_csv(_event(), folder, req, Profile(), NOW)
    assert res.count == 1 and res.personalized
    assert res.excluded == {"불참": 1, "연락 미동의": 1, "연락처 없음": 3}
    path = privacy.private_outputs_dir(folder, "notice") / res.file
    assert res.file == "안내_메일_2026-12-01_01.csv" and path.read_bytes().startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    assert rows[0] == ["구분", "성명", "휴대전화", "이메일", "제목", "완성 문안"]
    assert rows[1][:5] == ["참석자", "가상일", "010-0000-0001", "v01@example.com",
                           "[2026 가상 연구성과 공유회] 행사 안내"]
    assert rows[1][5].startswith("가상일 님, 안녕하세요.") and "좌석: 가-1" in rows[1][5]
    # 문자: 좌석 없는 사람은 확인 필요 + 오류
    res2 = service.export_csv(_event(), folder, NoticeExportRequest(query=RecipientsQuery(audience="general")),
                              Profile(), NOW)
    assert res2.file == "안내_문자_2026-12-01_01.csv" and res2.count == 2
    assert any(f.kind == "끼움 칸" and f.level == "오류" for f in res2.findings)
    assert any(f.kind == "문자 길이" for f in res2.findings)
    log = service.read_log(folder)
    assert [e.file for e in log] == [res.file, res2.file]
    assert log[1].attendee_ids == ["a_000000000001", "a_000000000002"] and len(log[1].roster_hash) == 16
    raw = service.log_path(folder).read_text(encoding="utf-8")
    assert "가상일" not in raw and "010-0000" not in raw
    # 내보낸 뒤 not_sent 거르개
    left = service.recipients_view(_event(), folder, RecipientsQuery(audience="general", filter="not_sent"))
    assert left.phones == []
    # 명단이 바뀌면 기록에 '명단 바뀜'
    roster = _roster()
    roster.attendees[1].phone = "010-0000-0022"
    privacy.roster_path(folder).write_text(roster.model_dump_json(), encoding="utf-8")
    v = service.notice_view(_event(), folder, NOW)
    assert [e.change is not None for e in v.exports] == [False, True]


def test_export_custom_line_and_errors(tmp_path):
    folder = _folder_with_doc(tmp_path, _inp_seat())
    p = Profile(name="김가상", department="가상연구지원팀", phone="052-000-1234")
    req = NoticeExportRequest(query=RecipientsQuery(attendee_ids=["a_000000000008"]),
                              custom_line="=장소가 바뀌었습니다")
    res = service.export_csv(_event(), folder, req, p, NOW)
    rows = list(csv.reader(io.StringIO((privacy.private_outputs_dir(folder, "notice") / res.file)
                                       .read_text(encoding="utf-8-sig"))))
    assert rows[1][1] == "가상팔"
    assert rows[1][4] == "[2026 가상 연구성과 공유회 안내]\n=장소가 바뀌었습니다\n문의: 가상연구지원팀 김가상(052-000-1234)"
    assert not res.personalized and service.read_log(folder)[-1].selected
    # 수식처럼 시작하는 칸은 작은따옴표
    assert service._cell("=1+1") == "'=1+1" and service._cell("010-0000-0001") == "010-0000-0001"
    with pytest.raises(service.NoticeError):
        service.export_csv(_event(), folder, NoticeExportRequest(query=RecipientsQuery(attendee_ids=["x"])),
                           p, NOW)
    with pytest.raises(service.NoticeError):
        service.export_csv(_event(), folder, NoticeExportRequest(query=RecipientsQuery(audience="nobody")), p, NOW)
    with pytest.raises(service.NoticeError):    # 받는 사람 0명
        service.export_csv(_event(), folder,
                           NoticeExportRequest(query=RecipientsQuery(audience="nobody"), text_audience="general"),
                           p, NOW)


def test_resolve_file_blocks_escape(tmp_path):
    folder = _folder_with_doc(tmp_path, _inp_seat())
    res = service.export_csv(_event(), folder, NoticeExportRequest(query=RecipientsQuery(audience="general")),
                             Profile(), NOW)
    assert service.resolve_file(folder, res.file).is_file()
    for bad in ("../../outputs/notice/inputs.json", "exports.jsonl", "../roster/roster.json", "없음.csv"):
        with pytest.raises(FileNotFoundError):
            service.resolve_file(folder, bad)


# ---- API·종단(대본 공급자) -------------------------------------------------------------

@pytest.fixture
def notice_on(monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "notice")


def _mount(env) -> None:
    from app.notice.api import router
    # 통합 갈래가 main.py에서 SPA 폴백보다 먼저 등록한다. 시험은 붙인 뒤 폴백 앞으로 옮긴다
    routes = env.app.router.routes
    if not any(getattr(r, "path", "") == "/api/events/{event_id}/notice" for r in routes):
        n = len(routes)
        env.app.include_router(router)
        added = routes[n:]
        del routes[n:]
        at = next(i for i, r in enumerate(routes) if getattr(r, "path", "") == "/{path:path}")
        routes[at:at] = added
    env.app.state.now = lambda: NOW


async def _setup(env, inp: NoticeInputs) -> tuple[str, Path]:
    _mount(env)
    eid = await env.create_event(SHARING)
    r = await env.client.put(f"/api/events/{eid}/docs/notice/inputs", json=inp.model_dump(mode="json"))
    assert r.status_code == 200, r.text
    folder = next(p for p in env.root.iterdir() if p.is_dir())
    _write_roster(folder, _roster())
    return eid, folder


async def test_generate_notice_end_to_end_without_roster_values(env, notice_on):
    inp = _inp_seat()
    inp.arrive_by = "13:50"
    eid, folder = await _setup(env, inp)
    env.settings(default_provider="claude")       # 구독 CLI — 가림이 없어도(D4) 명단 값은 구조상 요청에 없다
    done = await env.run(eid, "notice")
    assert done["state"] == "done"
    calls = env.calls("notice")
    assert [c[1] for c in calls] == ["draft"]      # 검토·재작성 없음
    req = calls[0][2]
    sent = "\n".join([req.system, *(m.content for m in req.messages)])
    import re
    for s in SECRETS:
        # '가상사'는 행사 재원 '가상사업비'(행사 사실)와 겹치므로 낱말 경계로 본다
        assert not re.search(re.escape(s) + r"(?![가-힣])", sent), s
    assert req.temperature == 0.4 and req.max_tokens == 1200
    doc = await env.doc(eid, "notice")
    md = doc["markdown"]
    assert "1. 일시: 2026. 12. 4.(금) 14:00~16:30" in md and "3. 도착: 13:50까지" in md
    assert "〔받는분〕" in md and "〔좌석〕" in md and "〔안내:" not in md
    kinds = {f["kind"] for f in doc["findings"]}
    assert "필수 사실 누락" not in kinds and "고정 블록" not in kinds and "끝 표시" not in kinds
    # 화면 묶음·받는 사람 목록·CSV
    r = await env.client.get(f"/api/events/{eid}/notice")
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["has_document"] and view["audiences"][0]["recipients"] == 2
    r = await env.client.post(f"/api/events/{eid}/notice/recipients", json={"audience": "general"})
    assert r.status_code == 200 and r.json()["phones"] == ["010-0000-0001", "010-0000-0002"]
    assert r.json()["personalized"] is True
    r = await env.client.post(f"/api/events/{eid}/notice/export",
                              json={"query": {"audience": "general"}, "channel": "문자"})
    assert r.status_code == 200, r.text
    name = r.json()["file"]
    r = await env.client.get(f"/api/events/{eid}/notice/files/{name}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "가상일" in r.content.decode("utf-8-sig")
    r = await env.client.get(f"/api/events/{eid}/notice/files/..%2Fexports.jsonl")
    assert r.status_code == 404
    r = await env.client.post(f"/api/events/{eid}/notice/recipients", json={"audience": "nope"})
    assert r.status_code == 422 and r.json()["code"] == "invalid"


async def test_notice_refill_updates_repeated_fact_blocks(env, notice_on):
    eid, folder = await _setup(env, _inp_seat())
    await env.run(eid, "notice")
    inp = _inp_seat()
    inp.arrive_by = "13:40"
    r = await env.client.put(f"/api/events/{eid}/docs/notice/inputs", json=inp.model_dump(mode="json"))
    assert r.status_code == 200
    r = await env.client.post(f"/api/events/{eid}/docs/notice/refill", json={})
    assert r.status_code == 200, r.text
    assert "안내:사실" in r.json()["replaced"]
    md = r.json()["doc"]["markdown"]
    assert md.count("3. 도착: 13:40까지") == 8 and "13:50" not in md


async def test_notice_api_hidden_until_module_enabled(env, monkeypatch):
    monkeypatch.delenv("UOU_EVENT_HELPER_MODULES", raising=False)
    _mount(env)
    eid = await env.create_event(SHARING)
    r = await env.client.get(f"/api/events/{eid}/notice")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


async def test_notice_api_broken_roster_is_422(env, notice_on):
    eid, folder = await _setup(env, _inp_seat())
    privacy.roster_path(folder).write_text("{", encoding="utf-8")
    r = await env.client.get(f"/api/events/{eid}/notice")
    assert r.status_code == 422 and "명단" in r.json()["error"]
    json.dumps(r.json())


async def test_notice_block_hasher_marks_stale_blocks(env, notice_on):
    from app.changes import doc as ch_doc
    assert "notice" in ch_doc.BLOCK_HASHERS
    eid, folder = await _setup(env, _inp_seat())
    await env.run(eid, "notice")
    doc = await env.doc(eid, "notice")
    assert not any("고정" in s for s in change_texts(doc))
    env.settings(profile=Profile(name="박가상", department="가상연구지원팀", phone="052-000-9999"))
    doc = await env.doc(eid, "notice")
    assert any("안내 문의" in s for s in change_texts(doc)), change_texts(doc)
