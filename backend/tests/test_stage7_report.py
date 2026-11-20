"""7단계 결과보고 갈래 시험(docs/stage7-design.md 3-1, 5-1, 4장 S1~S6, 8장 '사실 묶음'~'스냅샷').

값은 모두 지어낸 것이다(이름은 사전 일치 시험용 가짜 글자, 전화 052-000-0000, example.com).
"""
from __future__ import annotations

import json
import struct
import zlib
from datetime import date, datetime
from pathlib import Path

import pytest

from app.blocks.generators import BlockContext
from app.contracts import (
    AttendanceCounts, Attendee, FactAttendance, FactSpend, PlanFacts, PressResult,
    ReceiptsArtifactSummary, ReportFacts, ReportInputs, ReportPhoto, ReportTarget, RetroArtifactSummary, RosterFile,
    SurveyArtifactSummary, SurveyQuestionRank,
)
from app.docs import store as ds
from app.events.schema import Event
from app.pipeline import ext
from app.report import blocks as rb
from app.report import checks as rc
from app.report import facts as rf
from app.report import photos as rp
from app.report import prompt as rprompt
from app.report import snapshot as rs

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import APPROVED, NOT_APPROVED, SHARING

NOW = datetime.fromisoformat("2026-12-20T10:00:00+09:00")
PLANTED = ["가상실명갑", "가상실명을", "가상실명병", "가상실명정", "052-000-0000", "plant@example.com"]


# ---- 도우미 --------------------------------------------------------------------------------------

def event(**kw) -> Event:
    data = {**SHARING, "id": "e_test", "created_at": NOW, "updated_at": NOW}
    data.update(kw)
    return Event.model_validate(data)


def survey(**kw) -> SurveyArtifactSummary:
    base = dict(responses=16, attendees=26, response_rate=0.615, mean5=4.18, score100=79.5,
                questions=[SurveyQuestionRank(id="q1", label="발표 내용", mean=4.37, group="높음"),
                           SurveyQuestionRank(id="q2", label="진행 시간", mean=3.66, group="낮음"),
                           SurveyQuestionRank(id="q3", label="장소", mean=4.2, group="중간")],
                free_text_summary="토론 시간이 더 필요하다는 요청이 있었음.", summary_sha256="s" * 64)
    base.update(kw)
    return SurveyArtifactSummary(**base)


def retro_summary() -> RetroArtifactSummary:
    return RetroArtifactSummary(finalized_at=NOW,
                                good_for_report=[{"id": "g1", "text": "발표 순서 안내가 매끄러웠음"}],
                                bad_for_report=[{"id": "b1", "text": "사전 신청 대비 불참이 있었음"}],
                                next_items=[{"id": "n1", "area": "참석자", "text": "행사 전날 안내 문자를 보냄"}],
                                summary_sha256="r" * 64)


@pytest.fixture
def metas(monkeypatch):
    """facts._meta를 모듈별 가짜 메타 요약으로 바꾼다(앞 단계 산출물 메타만 읽는다는 계약 — 2-1)."""
    table: dict[str, object] = {}
    monkeypatch.setattr(rf, "_meta", lambda folder, mid: table.get(mid))
    return table


def write_roster(folder: Path, people: list[dict]) -> RosterFile:
    from app.roster import store
    ros = RosterFile(attendees=[Attendee(id=store.new_attendee_id(), **p) for p in people])
    return store.write("e_test", folder, ros, 0)


def roster_people(n_in: int, n_out: int, n_none: int = 0) -> list[dict]:
    out = [{"name": f"가상참석{i:02d}", "attendance": "참석", "checked_in": True} for i in range(n_in)]
    out += [{"name": f"가상불참{i:02d}", "attendance": "참석", "checked_in": False} for i in range(n_out)]
    out += [{"name": f"가상미정{i:02d}", "checked_in": None} for i in range(n_none)]
    return out


def make_facts(**kw) -> rf.Facts:
    base = dict(attendance=FactAttendance(capacity=40, applied=34, checked_in=26, used=26, rate=0.765,
                                          by_role={"참석자": 24, "발표자": 2}),
                survey=survey(), spend=FactSpend(budget_total=360000, receipts_total=340000, receipts_confirmed=2,
                                                 rate=0.944),
                retro=retro_summary(), retro_state="확정")
    base.update(kw)
    f = rf.Facts(**base)
    f._x = rf.Extras()
    return f


def jpeg_with_gps() -> bytes:
    """GPS Exif(APP1)·주석(COM)이 든 작은 JPEG(지어낸 바이트). 메타 제거 시험용."""
    exif = (b"Exif\x00\x00MM\x00\x2a\x00\x00\x00\x08\x00\x01\x88\x25\x00\x04\x00\x00\x00\x01\x00\x00\x00\x1aGPSFAKE")
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    com = b"\xff\xfe" + struct.pack(">H", 2 + 9) + b"FAKE NOTE"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 480, 640, 1) + b"\x01\x11\x00"
    sos = b"\xff\xda" + struct.pack(">HB", 8, 1) + b"\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + app1 + com + sof + sos + b"\x00\x11\x22" + b"\xff\xd9"


def png_with_text() -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"tEXt", b"Comment\x00FAKE-LOC")
            + chunk(b"IDAT", zlib.compress(b"\x00" * 14)) + chunk(b"IEND", b""))


# ---- 사실 묶음(8장 '사실 묶음') ---------------------------------------------------------------------

def test_attendance_unreflected_is_none_not_zero(tmp_path, metas):
    write_roster(tmp_path, roster_people(0, 0, 5))
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert f.attendance.checked_in is None and f.attendance.used is None and f.attendance.applied == 5
    assert "반영(D+1) 전" in f.sources["출석"]


def test_attendance_zero_present_is_zero(tmp_path, metas):
    write_roster(tmp_path, roster_people(0, 3))
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert f.attendance.checked_in == 0 and f.attendance.used == 0


def test_attendance_rate_round_half_up_and_roles(tmp_path, metas):
    people = roster_people(13, 3)
    people[0]["category"] = "발표자"
    write_roster(tmp_path, people)
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert f.attendance.rate == 0.813          # 13/16 = 0.8125 → 사사오입(질문 22)
    assert f.attendance.by_role == {"발표자": 1, "참석자": 12}
    assert f.attendance.source == "roster"


def test_attendance_override_keeps_source_and_note(tmp_path, metas):
    write_roster(tmp_path, roster_people(13, 3))
    inp = ReportInputs(attendance_override=20, attendance_note="명단 밖 현장 참석")
    f = rf.build_facts(event(), tmp_path, inp)
    assert f.attendance.used == 20 and f.attendance.checked_in == 13 and f.attendance.source == "override"
    table = rb.attendance_table(f, inp)
    assert "명단 출석 13명과 다름 — 사람이 고침" in table and "명단 밖 현장 참석" in table


def test_attendance_from_counts_file_after_purge(tmp_path, metas):
    from app.roster import counts
    path = counts.counts_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(AttendanceCounts(applied=30, checked_in=25, computed_at=NOW).model_dump_json(), encoding="utf-8")
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert (f.attendance.checked_in, f.attendance.source, f.x.purged) == (25, "counts_file", True)
    assert "비개인 집계" in f.sources["출석"]


def test_spend_from_budget_and_confirmed_receipts(tmp_path, metas):
    """집행 = 예산표 합계 + 확정 영수증 합계(2026-11-20). 비목별은 계획만(영수증에 비목 칸이 없다)."""
    metas["receipts"] = ReceiptsArtifactSummary(count=3, confirmed=2, confirmed_total=250000, summary_sha256="r")
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    sp = f.spend
    assert (sp.receipts_total, sp.receipts_confirmed, sp.budget_total) == (250000, 2, 360000)
    assert sp.rate == 0.694                     # 250000/360000 = 0.6944 → 0.694
    assert sp.by_category == {"회의비": 200000, "인쇄비": 160000}
    assert "확정 영수증 2건" in f.sources["집행"]
    table = rb.spend_table(f, ReportInputs(), event())
    assert "집행액(확정 영수증 합계)" in table and "250,000원" in table and "360,000원" in table
    assert "품의" not in table and "결의" not in table


def test_no_sources_survey_receipts_retro(tmp_path, metas):
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert f.survey is None and f.retro is None and f.retro_state == "없음" and f.spend.receipts_confirmed == 0
    assert f.spend.rate is None and "확정한 영수증이 없습니다" in f.sources["집행"]
    keys = rprompt.report_sections(event(), ReportInputs(), facts=f)
    assert {"no_survey", "no_retro", "plain_no_retro"} <= keys


def test_retro_memo_state_and_use_memo(tmp_path, metas):
    from app.contracts import RetroItem, RetroRecord
    rec = RetroRecord(items=[RetroItem(id="n1", section="next", text="안내 문자를 하루 전에 보냄"),
                             RetroItem(id="g1", section="good", text="좌석 안내가 빨랐음", for_report=True)])
    p = tmp_path / "outputs" / "retro" / "retro.json"
    p.parent.mkdir(parents=True)
    p.write_text(rec.model_dump_json(), encoding="utf-8")
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert f.retro_state == "메모" and f.retro is None
    f2 = rf.build_facts(event(), tmp_path, ReportInputs(retro_use_memo=True))
    assert f2.retro is not None and [i["text"] for i in f2.retro.next_items] == ["안내 문자를 하루 전에 보냄"]
    assert "memo_retro" in rprompt.report_sections(event(), ReportInputs(retro_use_memo=True), facts=f2)


def test_plan_changes_with_and_without_plan_facts(tmp_path, metas):
    DocMeta = ds.DocMeta
    ev = event()
    meta = DocMeta(module_id="plan", created_at=NOW, files=[], field_hashes={},
                   plan_facts=PlanFacts(date=date(2026, 12, 3), start="14:00", end="16:30",
                                        venue="가상관 대강당", capacity=40, at=NOW))
    ds._write_meta(tmp_path, meta)
    f = rf.build_facts(ev, tmp_path, ReportInputs())
    assert [c.field for c in f.x.changes] == ["date", "venue"] and f.x.plan_facts_known
    table = rb.changes_table(f, ReportInputs(changes=[{"field": "venue", "reason": "인원 조정"}]))
    assert "가상관 대강당" in table and "인원 조정" in table and "[사유 입력]" in table
    # 옛 계획서(plan_facts 없음): 해시가 다른 칸만, 변경 전 값은 사람이 쓴다
    from app.events.artifacts import hash_fields
    old = hash_fields(event(venue={"name": "옛 장소"}), ["starts_at", "ends_at", "venue.name", "audience.capacity"])
    ds._write_meta(tmp_path, DocMeta(module_id="plan", created_at=NOW, files=[], field_hashes=old))
    f = rf.build_facts(ev, tmp_path, ReportInputs())
    assert [c.field for c in f.x.changes] == ["venue"] and f.x.changes[0].before is None
    assert "[변경 전 값 입력]" in rb.changes_table(f, ReportInputs())


def test_missing_required_innovation_and_signin_files(tmp_path, metas):
    from app.contracts import SigninArtifactSummary
    f = rf.build_facts(event(), tmp_path, ReportInputs(profile="대학혁신"))
    assert f.missing_required == ["참가인원 및 명단", "사진", "참여자 만족도조사"]
    metas["survey"] = survey()
    metas["signin_paper"] = SigninArtifactSummary(files=["private/retained/signin/a.pdf"], summary_sha256="x")
    inp = ReportInputs(profile="대학혁신", roster_attachment=True,
                       photos=[ReportPhoto(id="ph_AAAAAAAA1234")])
    f = rf.build_facts(event(), tmp_path, inp)
    assert f.missing_required == [] and f.signin_files == 1
    assert "참석자 명단(서명부) 1부" in rb.attachment_list(f, inp)


def test_owner_split_positions_kept_names_to_dictionary(tmp_path, metas):
    ds.save_inputs(event(), tmp_path, "scenario", {"guests": [{"no": 1, "position": "연구처장"}]})
    ev = event(program=[{"start": "14:00", "title": "인사말씀", "owner": "연구처장"},
                        {"start": "14:10", "title": "발표", "owner": "가상실명갑"},
                        {"start": "14:40", "title": "진행", "owner": "가상연구지원팀"},
                        {"start": "15:00", "title": "토론", "owner": "사회자"}])
    f = rf.build_facts(ev, tmp_path, ReportInputs())
    assert f.x.allowed_owners == ["연구처장", "가상연구지원팀", "사회자"] and f.x.owner_names == ["가상실명갑"]
    table = rb.program(ev, f)
    assert "가상실명갑" not in table and "| 담당 |" in table and "연구처장" in table


# ---- 블록·골격 ----------------------------------------------------------------------------------

@pytest.mark.parametrize("profile", ["기본", "대학혁신", "사업단", "국가R&D"])
def test_skeleton_markers_per_profile(profile):
    from app.prompting.skeleton import required_markers
    f = make_facts()
    inp = ReportInputs(profile=profile)
    keys = rprompt.report_sections(event(), inp, facts=f) | {"kind:공유회"}
    main = required_markers("report", frozenset(keys))
    summary = required_markers("report_summary", frozenset(keys))
    assert {"〔표:개요〕", "〔표:진행〕", "〔표:참석〕", "〔표:집행〕", "〔표:만족도〕", "〔붙임〕"} <= set(main)
    if profile == "사업단":
        assert {"〔표:예산대비〕", "〔표지서명〕", "〔표:성과요약〕"} <= set(summary)
    else:
        assert "〔표지서명〕" not in summary and {"〔표:개요요약〕", "〔표:성과요약〕"} <= set(summary)
    v = rprompt.HEADINGS[profile]
    assert v["eval_heading"] in {"평가 및 개선 사항", "종합평가 및 발전방향"}


def test_program_table_keeps_rest_row_and_sections():
    t = rb.program(event(), make_facts())
    assert "| 휴식 | 15:10~15:20 | 휴식 |" in t and t.count("담당") >= 1


def test_survey_table_no_title_no_free_text():
    t = rb.survey_table(survey(target_score=4.0, target_met=True))
    assert "##" not in t and "주관식" not in t and "| 발표 내용 | 4.37 |" in t
    assert "응답 16명(응답률 61.5%)" in t and "목표 4.0점 달성" in t
    assert rb.survey_table(None) == ""


def test_qna_and_sign_block_inserted_verbatim():
    inp = ReportInputs(profile="국가R&D", qna=["장비 공동 활용 절차 문의 → 다음 회의에서 안내"],
                       sign_block={"신청인": "가상연구지원팀", "사업단명": "가상"})
    assert rb.qna_lines(inp) == "ㅇ 장비 공동 활용 절차 문의 → 다음 회의에서 안내"
    s = rb.sign_lines(inp, date(2026, 12, 18))
    assert "상기와 같이 결과보고 합니다." in s and "가상사업단장 귀하" in s and "2026. 12. 18.(금)" in s
    assert "qna" in rprompt.report_sections(event(), inp, facts=make_facts())


def test_bundle_skeleton_without_required_marker_is_rejected():
    from app.prompting.skeleton import default_skeleton, validate_skeleton
    sk = default_skeleton("report").replace("〔표:참석〕\n", "")
    assert any("〔표:참석〕" in p for p in validate_skeleton("report", sk))
    assert validate_skeleton("report", default_skeleton("report")) == []
    assert validate_skeleton("report_summary", default_skeleton("report_summary")) == []


def test_block_dates_and_extra_values(tmp_path, metas):
    metas["receipts"] = ReceiptsArtifactSummary(count=1, confirmed=1, confirmed_total=300000, summary_sha256="r")
    metas["survey"] = survey()
    write_roster(tmp_path, roster_people(13, 3))
    ev = event()
    people = rf.extra_people(ev, tmp_path)
    assert {13, 16, 40} <= set(people)
    assert {300000, 360000, 200000, 160000} <= set(rf.extra_amounts(ev, tmp_path))


# ---- 결과보고 검사(5-1) -----------------------------------------------------------------------------

def _doc(*lines: str) -> str:
    return "\n".join(["# 가상 결과보고", "", "학내 연구성과를 공유한 결과를 보고하고자 함", "", *lines, ""])


def _kinds(found) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in found:
        out[f.kind] = out.get(f.kind, 0) + 1
    return out


def run_checks(*lines: str, inp: ReportInputs | None = None, facts=None, ev=None, options=None):
    return rc.report_findings(ev or event(), None, "main", _doc(*lines), inp or ReportInputs(),
                              facts=facts or make_facts(), options=options)


def test_check_table_number_restated_is_error():
    found = run_checks("## 2. 추진 내용", "□ 주요 내용", "ㅇ 발표 내용 문항이 높게 나타남(4.37점)",
                       "ㅇ 참석자 26명이 참여함")
    hits = [f for f in found if f.kind == "표 숫자 재기재"]
    assert len(hits) == 2 and all(f.level == "오류" for f in hits)


def test_check_number_from_retro_text_is_not_restatement():
    f = make_facts(retro=RetroArtifactSummary(finalized_at=NOW, good_for_report=[{"id": "g", "text": "발표자 2명 증원"}],
                                              summary_sha256="r"))
    found = run_checks("## 4. 성과", "□ 정성 성과", "ㅇ 발표자 2명 증원함", facts=f)
    assert "표 숫자 재기재" not in _kinds(found)


def test_check_outside_fact_values():
    assert "인원" in _kinds(run_checks("## 3. 참석 현황", "ㅇ 불참률은 낮았음"))


def test_check_score_or_ratio_not_in_facts_is_error():
    """7단계 E2E에서 찾음: 서술에 지어낸 점수·비율(표에도 회고에도 목표에도 없음)은 오류."""
    found = run_checks("## 4. 성과", "□ 정성 성과", "ㅇ 만족도 4.9점을 기록함", "ㅇ 참여율 98%를 보임")
    hits = [f for f in found if f.kind == "인원" and "점수·비율" in f.message]
    assert len(hits) == 2 and all(f.level == "오류" for f in hits)


def test_check_score_scale_words_and_targets_are_not_flagged():
    inp = ReportInputs(targets=[ReportTarget(label="만족도", target="4.0점", actual="4.18점")])
    found = run_checks("## 4. 성과", "□ 정량 성과", "ㅇ 5점 척도로 조사하고 100점 환산 값을 함께 적음",
                       "ㅇ 목표 4.0점 대비 실적을 표로 정리함", inp=inp)
    assert not [f for f in found if "점수·비율" in f.message]


def test_check_survey_rank_line_is_grounded():
    """7단계 E2E에서 찾음: 만족도 문항 이름·상대 구분을 쓴 줄은 근거가 있다(문항 이름이 근거)."""
    found = run_checks("## 4. 성과", "□ 만족도", "ㅇ 발표 내용 문항이 상대적으로 높음", "ㅇ 진행 시간 문항이 상대적으로 낮음")
    assert "근거 없는 성과" not in _kinds(found)


def test_check_tense_both_directions():
    found = run_checks("## 2. 추진 내용", "□ 주요 내용", "ㅇ 토론을 진행할 예정임",
                       "## 6. 평가 및 개선 사항", "□ 개선 사항", "ㅇ 행사 전날 안내 문자를 발송함")
    t = [f for f in found if f.kind == "시제"]
    assert len(t) == 2
    ok = run_checks("## 6. 평가 및 개선 사항", "□ 개선 사항", "ㅇ 행사 전날 안내 문자를 보낼 계획임")
    assert "시제" not in _kinds(ok) and "근거 없는 개선" not in _kinds(ok)


def test_check_eval_words_and_bundle_words():
    from app.contracts import BundleOptions
    found = run_checks("## 2. 추진 내용", "□ 주요 내용", "ㅇ 성과 발표가 성공적으로 진행됨")
    assert "평가어" in _kinds(found)
    opts = BundleOptions(report_banned_words=["뜨거운"])
    found = run_checks("## 2. 추진 내용", "□ 주요 내용", "ㅇ 뜨거운 토론을 진행함", options=opts)
    assert "평가어" in _kinds(found)


def test_check_unsupported_improvement_and_achievement():
    found = run_checks("## 6. 평가 및 개선 사항", "□ 개선 사항", "ㅇ 홍보 포스터를 대학 전체에 배부할 계획임")
    assert "근거 없는 개선" in _kinds(found)
    # 실측 3꼴: 효과로 끝남 / 회고에 없는 효과 단정 / 요청을 한 일 + 효과로
    for line in ("ㅇ 참석자의 연구 역량 강화함", "ㅇ 운영 안정화에 기여함", "ㅇ 자료를 사전 배포하여 이해도 제고함"):
        found = run_checks("## 4. 성과", "□ 정성 성과", line)
        assert "근거 없는 성과" in _kinds(found), line
    ok = run_checks("## 4. 성과", "□ 정성 성과", "ㅇ 발표 순서 안내를 매끄럽게 진행함")
    assert "근거 없는 성과" not in _kinds(ok)


def test_check_purpose_reused_outside_lead():
    found = run_checks("## 4. 성과", "□ 정성 성과", "ㅇ 학내 연구성과 공유와 협업 과제 발굴을 이룸")
    assert "목적을 성과로" in _kinds(found)
    assert "목적을 성과로" not in _kinds(rc.report_findings(
        event(), None, "main", "# 가상\n\n학내 연구성과 공유와 협업 과제 발굴을 위해 연 행사 결과를 보고하고자 함\n",
        ReportInputs(), facts=make_facts()))


def test_check_length_approx_and_repeat():
    found = run_checks("## 2. 추진 내용", "□ 주요 내용",
                       "ㅇ 분야별 성과 발표와 협업 과제 토론을 차례로 진행하고 발표 순서 안내와 좌석 안내를 함께 매끄럽게 운영함",
                       "ㅇ 약 30명이 참석함", "## 4. 성과", "□ 정성 성과", "ㅇ 발표 순서 안내가 매끄러웠음",
                       "## 6. 평가", "□ 잘된 점", "ㅇ 발표 순서 안내가 매끄러웠음")
    k = _kinds(found)
    assert k.get("항목 기호", 0) >= 1 and "어림 인원" in k and "상투구" in k
    rd = run_checks("ㅇ 약 30명이 참석함", inp=ReportInputs(profile="국가R&D"))
    assert "어림 인원" not in _kinds(rd)


def test_check_names_dictionary_is_error_without_name_in_message(tmp_path, metas):
    write_roster(tmp_path, [{"name": "가상실명갑", "checked_in": True}])
    md = _doc("## 2. 추진 내용", "□ 주요 내용", "ㅇ 가상실명갑 교수가 발표함")
    found = rc.report_findings(event(), tmp_path, "main", md, ReportInputs())
    names = [f for f in found if f.kind == "이름"]
    assert names and names[0].level == "오류" and "가상실명갑" not in names[0].message
    # 진행표 담당 칸 실명(사전 밖)도 사전에 든다
    ev = event(program=[{"start": "14:00", "title": "발표", "owner": "가상실명을"}])
    found = rc.report_findings(ev, tmp_path, "approval_body", "가상실명을 발표", ReportInputs())
    assert [f.kind for f in found] == ["이름"]


def test_check_survey_warnings_and_required_attachments():
    f = make_facts(survey=survey(warnings=["부풀리기 의심", "응답 적음"]), missing_required=["사진"])
    found = run_checks("## 2. 추진 내용", inp=ReportInputs(profile="대학혁신"), facts=f)
    k = _kinds(found)
    assert k.get("만족도 경고") == 2 and k.get("필수 붙임") == 1


def test_extra_people_removes_false_positive_people_warning(tmp_path, metas):
    """인원 대조: 정원만 보던 오탐(상세 6/12)을 허용 인원으로 없앤다."""
    from app.checks.module_check import check_module_document
    write_roster(tmp_path, roster_people(16, 48))
    md = "# 가상 결과보고\n\n## 3. 참석 현황\n\nㅇ 참석 인원 64명, 참석 16명\n"
    ev = event()
    before = check_module_document("report", md, ev, {})
    after = check_module_document("report", md, ev, {}, extra_people=ds.extra_people(ev, tmp_path, "report"))
    assert any(f.kind in ("인원", "어림 인원") for f in before)
    assert not any(f.kind in ("인원", "어림 인원") for f in after)


def test_extra_people_and_dates_cover_code_blocks(tmp_path, metas):
    """7단계 E2E에서 찾음: 〔표:변경〕의 계획서 당시 정원(변경 전 값)과 표지 서명 줄의 보고일(사람 입력·비우면 오늘)은
    사실이다 — '인원'·'근거 없는 날짜' 주의를 내지 않는다."""
    from app.contracts import ReportChange
    ev = event()
    ds.save_inputs(ev, tmp_path, "report", ReportInputs(
        profile="사업단", sign_block={"보고일": "2026. 12. 21."},
        changes=[ReportChange(field="capacity", before="40명", reason="좌석을 더 놓음")]).model_dump(mode="json"))
    assert 40 in rf.extra_people(ev, tmp_path)
    dates = rf.extra_dates(ev, tmp_path)
    assert date(2026, 12, 21) in dates and date.today() in dates


def test_fingerprint_changes_when_receipts_confirmed(tmp_path, metas):
    ev = event()
    fp0 = ds.check_fingerprint(ev, tmp_path, "report")
    metas["receipts"] = ReceiptsArtifactSummary(count=1, confirmed=1, confirmed_total=300000, summary_sha256="r")
    assert ds.check_fingerprint(ev, tmp_path, "report") != fp0
    fp1 = ds.check_fingerprint(ev, tmp_path, "report")
    metas["retro"] = retro_summary()
    assert ds.check_fingerprint(ev, tmp_path, "report") != fp1     # 회고 항목(근거 없는 개선의 근거)도 지문


# ---- S6 저장 검사 ---------------------------------------------------------------------------------

async def test_save_inputs_blocks_names_and_pii(env, monkeypatch):
    mount(env)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "report")
    eid = await env.create_event(SHARING)
    folder = next(env.root.iterdir())
    write_roster(folder, [{"name": "가상실명갑", "checked_in": True}])
    url = f"/api/events/{eid}/docs/report/inputs"
    for bad in ({"results": [{"text": "가상실명갑 팀 최우수상"}]}, {"qna": ["문의 052-000-0000"]},
                {"sign_block": {"신청인": "plant@example.com"}}, {"photos": [{"id": "ph_AAAAAAAA1234", "caption": "12가3456 차량"}]},
                {"changes": [{"field": "venue", "reason": "가상실명갑 요청"}]}):
        r = await env.client.put(url, json=bad)
        assert r.status_code == 422, (bad, r.text)
        assert "가상실명갑" not in r.text
    r = await env.client.put(url, json={"results": [{"text": "최우수상 가상팀"}], "qna": ["김 교수 질의 요지"]})
    assert r.status_code == 200
    r = await env.client.get(f"/api/events/{eid}/report/facts")
    assert r.status_code == 200 and any("성 + 직위" in w for w in r.json()["save_warnings"])


# ---- 생성(글 문서 기계 위) ---------------------------------------------------------------------------

def mount(env) -> None:
    """결과보고 라우터를 SPA 라우트보다 앞에 붙인다(main.py 등록은 통합 갈래)."""
    from app.report.api import router
    if getattr(env.app.state, "_report_mounted", False):
        return
    before = len(env.app.router.routes)
    env.app.include_router(router)
    added = env.app.router.routes[before:]
    del env.app.router.routes[before:]
    env.app.router.routes[0:0] = added
    env.app.state._report_mounted = True


async def _new(env, monkeypatch, **inputs) -> tuple[str, Path]:
    mount(env)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "report")
    eid = await env.create_event(SHARING)
    r = await env.client.put(f"/api/events/{eid}/docs/report/inputs", json=inputs)
    assert r.status_code == 200, r.text
    return eid, next(env.root.iterdir())


async def test_generate_default_profile_summary_and_approval(env, monkeypatch, metas):
    metas["survey"] = survey()
    metas["retro"] = retro_summary()
    eid, folder = await _new(env, monkeypatch, profile="기본")
    write_roster(folder, roster_people(26, 8))
    env.script[("report", "review")] = APPROVED
    await env.run(eid, "report")
    assert {c[2].system.count("결과보고 1장 요약") > 0 for c in env.calls("report", "draft")} == {True}
    assert ds.current_sha(folder, "report") is None                       # 상세는 꺼져 있다(질문 7)
    summary = (await env.doc(eid, "report", "summary"))["markdown"]
    assert "block:개요요약" in summary and "block:성과요약" in summary and "26명" in summary
    approval = (await env.doc(eid, "report", "approval_body"))["markdown"]
    assert "제목  2026 가상 연구성과 공유회 결과보고" in approval and "4. 참석: 26명(신청 34명)" in approval
    assert "결과보고서(요약) 1부" in approval and approval.rstrip().endswith("끝.")


async def test_generate_business_profile_main_then_summary_and_s1(env, monkeypatch, metas):
    """S1: 결과보고 요청에 사람 입력 칸(qna·sign_block·책임자·캡션·변경 사유·고침 사유)·명단 이름·문항 평균 숫자 0건."""
    metas["survey"] = survey()
    metas["retro"] = retro_summary()
    eid, folder = await _new(env, monkeypatch, profile="사업단", qna=["가상실명병 질의"],
                             sign_block={"신청인": "가상실명정", "책임자": "가상실명정"},
                             changes=[{"field": "venue", "reason": "가상실명을 요청"}],
                             attendance_override=27, attendance_note="가상실명을 추가",
                             photos=[{"id": "ph_AAAAAAAA1234", "caption": "가상실명병 발표"}])
    write_roster(folder, roster_people(26, 8) + [{"name": "가상실명갑", "checked_in": True}])
    env.script[("report", "review")] = [NOT_APPROVED, APPROVED, NOT_APPROVED, APPROVED]
    await env.run(eid, "report")
    calls = env.calls("report")
    drafts = env.calls("report", "draft")
    assert [("1장 요약" in c[2].system) for c in drafts] == [False, True]     # main → summary 차례
    for c in calls:
        text = c[2].system + "\n".join(m.content for m in c[2].messages)
        for p in PLANTED:
            assert p not in text, (c[1], p)
        assert "4.37" not in text and "3.66" not in text                  # 문항 평균 숫자 0(질문 9 (a))
    rewrites = env.calls("report", "rewrite")
    assert rewrites and all("표에 코드가 넣는 수" not in c[2].messages[-1].content for c in rewrites)
    main = (await env.doc(eid, "report"))["markdown"]
    assert "block:개요" in main and "총 27명" in main and "가상실명갑" not in main
    summary = (await env.doc(eid, "report", "summary"))["markdown"]
    assert "block:표지서명" in summary and "가상실명정" in summary   # 사람 칸은 코드가 그대로 끼움(AI 밖)


async def test_rewrite_with_more_errors_keeps_draft(env, monkeypatch, metas):
    metas["survey"] = survey()
    metas["retro"] = retro_summary()
    eid, folder = await _new(env, monkeypatch, profile="국가R&D", parts=["main"])
    write_roster(folder, roster_people(26, 8))
    good = None

    def draft(req):
        nonlocal good
        from pipeline_support import auto_draft
        good = auto_draft(req)
        return good

    env.script[("report", "draft")] = draft
    env.script[("report", "review")] = NOT_APPROVED
    env.script[("report", "rewrite")] = lambda req: good.replace("행사 사실에 따라 운영함",
                                                                 "참석자 26명이 참여하여 역량 강화함", 1)
    job = await env.run(eid, "report")
    d = await env.doc(eid, "report")
    assert "참석자 26명이 참여하여" not in d["markdown"]
    assert job["state"] == "done"
    assert any(g["rejected_rewrite"] for g in d["generations"])          # 재작성본은 [재작성본 보기]로 남는다


# ---- 사진(S3·S5) --------------------------------------------------------------------------------

def test_photo_strip_jpeg_gps_and_png_text(tmp_path):
    p = rp.save(tmp_path, jpeg_with_gps(), slot="행사장", taken_on=date(2026, 12, 4))
    f = rp.photo_file(tmp_path, p.id)
    data = f.read_bytes()
    assert f.name == f"{p.id}.jpg" and b"\xff\xe1" not in data and b"GPSFAKE" not in data and b"FAKE NOTE" not in data
    assert p.taken_on == date(2026, 12, 4) and p.taken_on_source == "exif"
    q = rp.save(tmp_path, png_with_text())
    assert b"FAKE-LOC" not in rp.photo_file(tmp_path, q.id).read_bytes()
    nodate = rp.save(tmp_path, jpeg_with_gps())
    assert nodate.taken_on is None                 # 행사일로 자동 채우지 않는다


def test_photo_rejects_format_size_and_under14_default(tmp_path):
    with pytest.raises(rp.PhotoError):
        rp.save(tmp_path, b"GIF89a....")
    with pytest.raises(rp.PhotoError):
        rp.save(tmp_path, b"\xff\xd8\xff" + b"0" * (rp.MAX_BYTES + 1))
    big = jpeg_with_gps().replace(struct.pack(">HH", 480, 640), struct.pack(">HH", 3000, 4000))
    with pytest.raises(rp.PhotoError):
        rp.save(tmp_path, big)
    p = rp.save(tmp_path, jpeg_with_gps(), identifiable=True, under14=True)
    assert p.use_in_report is False
    assert rp.photo_file(tmp_path, "../event") is None


def test_photo_from_receipts_copies_without_touching_original(tmp_path):
    from app.accounting import paths
    from app.contracts import ReceiptRecord, ReceiptRecordsFile
    src = tmp_path / "receipts" / "rc_abc123.jpg"
    src.parent.mkdir(parents=True)
    raw = jpeg_with_gps()
    src.write_bytes(raw)
    recs = ReceiptRecordsFile(records=[ReceiptRecord(id="rc_abc123", file="receipts/rc_abc123.jpg", kind="photo",
                                                     uploaded_at=NOW)])
    paths.receipts_records_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    paths.receipts_records_path(tmp_path).write_text(recs.model_dump_json(), encoding="utf-8")
    assert [r["id"] for r in rp.receipt_photos(tmp_path)] == ["rc_abc123"]
    p = rp.from_receipt(tmp_path, "rc_abc123", slot="운영")
    assert src.read_bytes() == raw and p.source == "receipts"
    assert b"GPSFAKE" not in rp.photo_file(tmp_path, p.id).read_bytes()


async def test_photo_api_no_ai_and_export_confirm(env, monkeypatch, metas):
    eid, folder = await _new(env, monkeypatch, profile="기본")
    files = {"file": ("가상실명갑_원본.jpg", jpeg_with_gps(), "image/jpeg")}
    r = await env.client.post(f"/api/events/{eid}/report/photos", files=files,
                              data={"slot": "단체", "identifiable": "1", "taken_on": "2026-12-04"})
    assert r.status_code == 200, r.text
    ph = r.json()["photos"][0]
    assert ph["id"].startswith("ph_") and "가상실명갑" not in json.dumps(r.json(), ensure_ascii=False)
    assert env.log == []                            # 사진 경로는 AI 요청을 만들지 않는다(S3)
    g = await env.client.get(f"/api/events/{eid}/report/photos/{ph['id']}")
    assert g.status_code == 200 and b"GPSFAKE" not in g.content
    from app.contracts import ExportRequest
    from app.pipeline.context import load_context
    from app.pipeline.export import prepare_export
    from app.pipeline.generate import PipelineError
    from app.api.events import _store  # noqa: F401
    ds.save_doc(event(), folder, "report", "# 가상 결과보고(요약)\n\nㅇ 진행함\n", None, "summary")
    store = env.app.state.event_stores[str(env.root)]
    ctx = load_context(store, env.settings(), env.cfg, eid, "report")
    with pytest.raises(PipelineError) as e:
        prepare_export(ctx, ExportRequest())
    assert e.value.code == "confirm" and e.value.status == 409
    prepare_export(ctx, ExportRequest(confirmed=["identifiable_photos"]))
    d = await env.client.delete(f"/api/events/{eid}/report/photos/{ph['id']}")
    assert d.status_code == 200 and d.json()["photos"] == [] and rp.photo_file(folder, ph["id"]) is None


async def test_export_blocked_when_name_in_report(env, monkeypatch, metas):
    from app.contracts import ExportRequest
    from app.pipeline.context import load_context
    from app.pipeline.export import prepare_export
    from app.pipeline.generate import PipelineError
    eid, folder = await _new(env, monkeypatch, profile="기본")
    write_roster(folder, [{"name": "가상실명갑", "checked_in": True}])
    ds.save_doc(event(), folder, "report", "# 가상 결과보고(요약)\n\nㅇ 가상실명갑 발표\n", None, "summary")
    store = env.app.state.event_stores[str(env.root)]
    ctx = load_context(store, env.settings(), env.cfg, eid, "report")
    with pytest.raises(PipelineError) as e:
        prepare_export(ctx, ExportRequest())
    assert "이름" in e.value.message


def test_photo_lines_one_per_paragraph_and_missing_skipped(tmp_path):
    p = rp.save(tmp_path, jpeg_with_gps(), slot="행사장")
    inp = ReportInputs(photos=[p.model_copy(update={"caption": "개회 장면", "taken_on": date(2026, 12, 4)}),
                               ReportPhoto(id="ph_MISSING12345")])
    lines = rb.photo_lines(inp, tmp_path)
    assert f"![사진 1]({p.id}.jpg)" in lines and "사진 1. 행사장 — 개회 장면 (촬영일 2026. 12. 4.(금))" in lines
    assert "MISSING" not in lines and "현장 사진 1매" in rb.attachment_list(make_facts(), inp, tmp_path)


# ---- 개인정보 삭제 뒤(2-3·3-1-10) ---------------------------------------------------------------------

def test_roster_purge_is_not_roster_change(tmp_path, metas):
    DocMeta = ds.DocMeta
    from app.docs.stale import _roster_stale
    from app.privacy import roster_path
    write_roster(tmp_path, roster_people(10, 2))
    meta = DocMeta(module_id="report", created_at=NOW, files=[], field_hashes={"@roster": "x" * 16})
    assert _roster_stale(tmp_path, meta) is not None           # 명단이 있으면 바뀜 판정
    roster_path(tmp_path).unlink()
    assert _roster_stale(tmp_path, meta) is None               # 삭제로 지워진 것은 바뀜이 아니다
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert f.attendance.checked_in == 10 and f.attendance.source == "counts_file"


# ---- 스냅샷(3-1-9) ----------------------------------------------------------------------------------

def test_snapshot_finalize_history_csv_and_previous(tmp_path, metas):
    metas["survey"] = survey(warnings=["응답 적음"])
    root = tmp_path / "events"
    cur = root / "2026-12-04_가상"
    prev = root / "2025-12-04_가상"
    for d, eid in ((cur, "e_test"), (prev, "e_prev")):
        d.mkdir(parents=True)
        (d / "event.json").write_text(json.dumps({"id": eid}), encoding="utf-8")
    ev = event(title="=가상 결과보고")
    inp = ReportInputs(targets=[ReportTarget(label="참여 인원", target="30명 이상")], org_count=3, press_count=1,
                       results=[PressResult(text="과제 후보 3건")])
    s1 = rs.finalize(ev, cur, inp)
    s2 = rs.finalize(ev, cur, inp)
    assert len(rs.history(cur)) == 1 and s2.survey_warning and s2.results_count == 1 and s2.org_count == 3
    csv = rs.csv_line(s2)
    assert csv.splitlines()[0].startswith("행사 id,행사명") and ",'=가상 결과보고," in csv
    assert s1.targets[0].label == "참여 인원"
    rs.finalize(event(id="e_prev"), prev, ReportInputs())
    found = rs.previous_snapshot(ReportInputs(previous_event_id="e_prev"), cur)
    assert found is not None and found.event_id == "e_prev"
    assert rs.previous_snapshot(ReportInputs(previous_event_id="e_none"), cur) is None
    t = rb.results_table(make_facts(), ReportInputs(profile="대학혁신", targets=inp.targets), found)
    assert "| 항목 | 목표 | 실적 | 전년 |" in t


async def test_report_api_facts_finalize_csv(env, monkeypatch, metas):
    metas["survey"] = survey(warnings=["부풀리기 의심"])
    eid, folder = await _new(env, monkeypatch, profile="대학혁신")
    r = await env.client.get(f"/api/events/{eid}/report/facts")
    body = r.json()
    assert r.status_code == 200 and body["roster_suggest"] is True
    assert any("부풀리기" in c for c in body["needs_confirm"]) and any("출석" in c for c in body["needs_confirm"])
    r = await env.client.post(f"/api/events/{eid}/report/finalize")
    assert r.status_code == 200 and r.json()["snapshot"]["profile"] == "대학혁신"
    c = await env.client.get(f"/api/events/{eid}/report/snapshot.csv")
    assert c.status_code == 200 and c.content.startswith("﻿".encode())


async def test_report_api_closed_without_flag(env, monkeypatch):
    mount(env)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "")
    eid = await env.create_event(SHARING)
    r = await env.client.get(f"/api/events/{eid}/report/facts")
    assert r.status_code == 404


def test_ext_registration():
    ext.load_package("report")
    for table in (ext.FACTS, ext.FACT_PROSE, ext.VALUES, ext.SECTIONS, ext.BLOCKS, ext.BLOCK_DATES, ext.EXTRA_PEOPLE,
                  ext.EXTRA_AMOUNTS, ext.EXTRA_DATES, ext.CHECKS, ext.CHECK_FP, ext.SAVE_CHECK):
        assert "report" in table
    assert ("report", "approval_body") in ext.CODE_PARTS
    assert ext.ARTIFACT_FACT_KEYS["report"]["@roster"] == "@fact:attendance"


def test_fact_prose_ignores_table_only_values():
    a = make_facts()
    b = make_facts(attendance=a.attendance.model_copy(update={"by_role": {"참석자": 1}}))
    assert rf.fact_prose(a, "main") == rf.fact_prose(b, "main")        # 역할별 수는 표에만
    c = make_facts(attendance=a.attendance.model_copy(update={"used": 30}))
    assert rf.fact_prose(a, "main")["@fact:attendance"] != rf.fact_prose(c, "main")["@fact:attendance"]
    s = make_facts(survey=survey(questions=[SurveyQuestionRank(id="q1", label="발표 내용", mean=4.0, group="높음"),
                                            SurveyQuestionRank(id="q2", label="진행 시간", mean=3.0, group="낮음"),
                                            SurveyQuestionRank(id="q3", label="장소", mean=4.2, group="중간")]))
    assert rf.fact_prose(a, "main")["@fact:survey"] == rf.fact_prose(s, "main")["@fact:survey"]   # 평균 숫자는 표에만


def test_block_context_without_facts_does_not_crash():
    b, notes = rb.report_blocks(BlockContext(event=event(), module_id="report", inputs=ReportInputs()))
    assert "표:개요" in b and "표:성과요약" in b


def test_approval_text_no_attachment_ends_with_end_mark():
    f = make_facts(survey=None)
    t = __import__("app.report.approval", fromlist=["approval_text"]).approval_text(
        event(), ReportInputs(parts=["approval_body"]), f)
    assert "  끝." in t and "붙임" not in t
    assert isinstance(f, ReportFacts)


@pytest.mark.exporter
def test_export_embeds_stripped_photo_with_image_dir(tmp_path):
    """P-1 결과대로 결과보고 내보내기가 --image-dir로 사진을 넣는다(메타를 걷은 사본 바이트 그대로)."""
    import zipfile
    from app.exporter import ExportOptions, export_document
    from app.exporter import kordoc as kd
    from app.privacy import photos_dir
    try:
        kd.Kordoc.locate()
    except kd.ExporterError as e:
        pytest.skip(f"내보내기 도구 없음(Node·kordoc): {e}")
    w, h = 64, 48
    raw = b"".join(b"\x00" + bytes((200, 80, 60)) * w for _ in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"tEXt", b"Comment\x00FAKE-LOC") + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    p = rp.save(tmp_path, png, slot="단체")
    md = "# 가상 결과보고\n\n## 현장 사진\n\n" + rb.photo_lines(ReportInputs(photos=[p]), tmp_path) + "\n"
    out = tmp_path / "exports"
    res = export_document(md, out, ExportOptions(module_id="report", stem="report_1", doc_kind="report",
                                                 formats=["hwpx"], image_dir=photos_dir(tmp_path)))
    hwpx = next(f.path for f in res.files if f.format == "hwpx")
    with zipfile.ZipFile(hwpx) as z:
        data = z.read(f"BinData/{p.id}.png")
    assert data == rp.photo_file(tmp_path, p.id).read_bytes() and b"FAKE-LOC" not in data


# ---- 검토 결함 고침(2026-11-18) ------------------------------------------------------------------------

def test_owner_split_exact_only_names_with_role_or_org_suffix_become_owner(tmp_path, metas):
    """담당 칸은 직위·부서·역할 낱말과 **완전 일치**만 그대로 — '교학팀'으로 끝나거나 역할 낱말을 품은 실명꼴은 '담당'."""
    ev = event(organizer={"department": "가상교학팀"},
               program=[{"start": "14:00", "title": "개회", "owner": "가상지원"},
                        {"start": "14:10", "title": "발표", "owner": "가상서원"},
                        {"start": "14:20", "title": "사회", "owner": "사회 가상김"},
                        {"start": "14:30", "title": "특강", "owner": "가상이 강사"},
                        {"start": "14:40", "title": "안내", "owner": "가상교학팀"},
                        {"start": "14:50", "title": "토론", "owner": "사회자"}])
    f = rf.build_facts(ev, tmp_path, ReportInputs())
    assert f.x.allowed_owners == ["가상교학팀", "사회자"]
    assert f.x.owner_names == ["가상지원", "가상서원", "사회 가상김", "가상이 강사"]
    table = rb.program(ev, f)
    for n in f.x.owner_names:
        assert n not in table
    found = rc.report_findings(ev, tmp_path, "main", _doc("## 2. 추진 내용", "ㅇ 사회 가상김 진행으로 운영함"),
                               ReportInputs(), facts=f)
    assert any(x.kind == "이름" for x in found)


def test_owner_position_word_is_role_not_name_and_sign_line_passes(tmp_path, metas):
    """7단계 E2E에서 찾음: 담당 칸이 직위만('사업단장')이면 이름 사전에 넣지 않는다 — 코드가 짓는 표지 서명 줄
    '○○사업단장 귀하'가 '이름' 오류로 내보내기를 막지 않게. 직위에 이름이 붙은 값은 여전히 '담당'."""
    ev = event(program=[{"start": "14:00", "title": "인사말씀", "owner": "사업단장"},
                        {"start": "14:10", "title": "축사", "owner": "가상실명갑 원장"}])
    f = rf.build_facts(ev, tmp_path, ReportInputs(profile="사업단"))
    assert f.x.allowed_owners == ["사업단장"] and f.x.owner_names == ["가상실명갑 원장"]
    sign = rb.sign_lines(ReportInputs(profile="사업단"), date(2026, 12, 18))
    found = rc.report_findings(ev, tmp_path, "summary", "# 가상 결과보고(요약)\n\n" + sign + "\n",
                               ReportInputs(profile="사업단"), facts=f)
    assert not [x for x in found if x.kind == "이름"]
    assert "| 사업단장 |" in rb.program(ev, f)


def test_owner_split_same_before_and_after_roster_purge(tmp_path, metas):
    """판정이 명단 사전에 기대지 않는다 — 명단을 지워도 담당 칸·블록이 그대로(실명이 [표 다시 채우기]로 돌아오지 않음)."""
    from app.privacy import roster_path
    from app.roster import counts
    write_roster(tmp_path, [{"name": "가상지원", "checked_in": True}])
    ev = event(program=[{"start": "14:00", "title": "발표", "owner": "가상지원"}])
    before = rb.program(ev, rf.build_facts(ev, tmp_path, ReportInputs()))
    path = counts.counts_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(AttendanceCounts(applied=1, checked_in=1, computed_at=NOW).model_dump_json(), encoding="utf-8")
    roster_path(tmp_path).unlink()
    after_f = rf.build_facts(ev, tmp_path, ReportInputs())
    after = rb.program(ev, after_f)
    assert before == after and "가상지원" not in after and after_f.x.owner_names == ["가상지원"]


def test_name_dictionary_includes_english_roster_names(tmp_path, metas):
    write_roster(tmp_path, [{"name": "가상실명갑", "name_en": "Gasang Gap", "checked_in": True}])
    f = rf.build_facts(event(), tmp_path, ReportInputs())
    assert "Gasang Gap" in rc.name_dictionary(event(), tmp_path, f)
    found = rc.report_findings(event(), tmp_path, "main", _doc("## 2. 추진 내용", "ㅇ 발표: Gasang Gap"),
                               ReportInputs(), facts=f)
    assert any(x.kind == "이름" for x in found)


def test_strip_jpeg_drops_trailing_second_jpeg_exif():
    """EOI 뒤에 붙은 두 번째 JPEG(MPF 보조 그림)의 Exif GPS도 사본에 남지 않는다."""
    from app import images as g
    one = jpeg_with_gps()
    out, _ = g.strip_jpeg(one + one)
    assert b"GPSFAKE" not in out and out.endswith(b"\xff\xd9") and out.count(b"\xff\xd8") == 1
    data, ext = rp.clean(one + one)
    assert b"GPSFAKE" not in data and ext == "jpg"
    # 엔트로피 자료 안의 채움 바이트(FF 00)·재시작 표식(FF D0)은 그대로 둔다
    body = b"\x00\xff\x00\x11\xff\xd0\x22"
    j = one.replace(b"\x00\x11\x22\xff\xd9", body + b"\xff\xd9")
    assert body in g.strip_jpeg(j)[0]


def test_heic_photo_is_downscaled_not_rejected(tmp_path, monkeypatch):
    from app import images as g
    big = jpeg_with_gps().replace(struct.pack(">HH", 480, 640), struct.pack(">HH", 3024, 4032))
    small = jpeg_with_gps().replace(struct.pack(">HH", 480, 640), struct.pack(">HH", 1500, 2000))
    seen = {}

    def fake(data, max_side=None):
        seen["max_side"] = max_side
        return small if max_side else big
    monkeypatch.setattr(g, "sniff", lambda data: "heic" if data.startswith(b"HEIC") else "jpeg")
    monkeypatch.setattr(g, "heic_to_jpeg", fake)
    out, ext = rp.clean(b"HEIC" + b"\x00" * 64)
    assert ext == "jpg" and seen["max_side"] == rp.MAX_SIDE and b"GPSFAKE" not in out
    monkeypatch.setattr(g, "heic_to_jpeg", lambda data, max_side=None: big)   # 줄이지 못한 변환은 여전히 막는다
    with pytest.raises(rp.PhotoError):
        rp.clean(b"HEIC" + b"\x00" * 64)


@pytest.mark.parametrize("label,target,want_auto", [
    ("참여기관 수", "5개 기관", False), ("참여 학과 수", "3개", False), ("참석 인원", "60명", True),
    ("참여자 수", "50명", True), ("참여 인원", "", True), ("참여 만족도", "4.0점", False),
])
def test_target_actual_only_people_targets_use_attendance(label, target, want_auto):
    f = make_facts(attendance=FactAttendance(capacity=80, applied=70, checked_in=64, used=64, rate=0.914))
    inp = ReportInputs(targets=[ReportTarget(label=label, target=target)], org_count=3)
    table = rb.results_table(f, inp, None)
    assert ("64명" in table) is want_auto, table


def test_attendance_rate_label_names_capacity_basis(tmp_path, metas):
    f = rf.build_facts(event(audience={"capacity": 100}), tmp_path, ReportInputs(attendance_override=50))
    assert f.attendance.rate == 0.5 and rf.rate_basis(f.attendance) == "정원"
    t = rb.attendance_table(f, ReportInputs(attendance_override=50))
    assert "출석률(출석 ÷ 정원)" in t and "출석 ÷ 신청" not in t
    assert "정원 대비" in rb.results_summary(f)
    write_roster(tmp_path, roster_people(13, 3))
    f2 = rf.build_facts(event(), tmp_path, ReportInputs())
    assert "출석률(출석 ÷ 신청)" in rb.attendance_table(f2, ReportInputs())


def test_unbulleted_effect_sentence_is_checked_like_item():
    found = run_checks("## 4. 성과 및 향후 효과", "□ 정성 성과", "참석자의 실무 역량이 크게 향상되었음")
    k = _kinds(found)
    assert k.get("근거 없는 성과", 0) >= 1 and k.get("항목 기호", 0) >= 1
    ok = run_checks("## 4. 성과 및 향후 효과", "□ 정성 성과", "ㅇ 발표 순서 안내가 매끄러웠음")
    assert _kinds(ok).get("항목 기호", 0) == 0


def test_external_prompt_program_has_titles_and_times_only():
    ev = event(program=[{"start": "14:00", "end": "14:30", "title": "연구 발표", "affiliation": "가상대학교 가상연구실",
                         "topic": "가상 주제 비공개", "owner": "가상실명갑"}])
    f = make_facts()
    _, ext_blocks = rprompt.report_values(ev, ReportInputs(), [], facts=f, external=True)
    text = "\n".join(b for _, b in ext_blocks)
    assert "연구 발표" in text and "14:00~14:30" in text
    assert "가상연구실" not in text and "가상 주제 비공개" not in text and "가상실명갑" not in text
    _, on_blocks = rprompt.report_values(ev, ReportInputs(), [], facts=f, external=False)
    assert "가상연구실" in "\n".join(b for _, b in on_blocks)


def test_retro_skip_turns_off_memo_confirm(tmp_path, metas):
    from app.contracts import RetroItem, RetroRecord
    rec = RetroRecord(items=[RetroItem(id="n1", section="next", text="안내 문자를 하루 전에 보냄")])
    p = tmp_path / "outputs" / "retro" / "retro.json"
    p.parent.mkdir(parents=True)
    p.write_text(rec.model_dump_json(), encoding="utf-8")
    f = rf.build_facts(event(), tmp_path, ReportInputs(retro_skip=True, retro_use_memo=True))
    assert f.retro_state == "메모" and f.retro is None
    import inspect
    from app.report import api as rapi
    assert "not inp.retro_skip" in inspect.getsource(rapi.get_facts)


async def test_export_blocked_when_name_in_approval_body(env, monkeypatch, metas):
    """같은 내보내기가 내는 기안 본문 평문(approval_body)도 이름 문을 지난다."""
    from app.contracts import ExportRequest
    from app.pipeline.context import load_context
    from app.pipeline.export import prepare_export
    from app.pipeline.generate import PipelineError
    eid, folder = await _new(env, monkeypatch, profile="기본")
    write_roster(folder, [{"name": "가상실명갑", "checked_in": True}])
    ds.save_doc(event(), folder, "report", "# 가상 결과보고(요약)\n\nㅇ 진행함\n", None, "summary")
    store = env.app.state.event_stores[str(env.root)]
    ctx = load_context(store, env.settings(), env.cfg, eid, "report")
    prepare_export(ctx, ExportRequest())                      # 기안 본문이 없으면 통과
    ds.save_doc(event(), folder, "report", "참석: 가상실명갑 외 20명\n", None, "approval_body")
    with pytest.raises(PipelineError) as e:
        prepare_export(load_context(store, env.settings(), env.cfg, eid, "report"), ExportRequest())
    assert "이름" in e.value.message
