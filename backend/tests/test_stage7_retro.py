"""7단계 회고 갈래 시험(docs/stage7-design.md 3-2·4장 S6·S7·5-2·6-2·8장 '회고 카드·제안'·'회고 저장'·'이어받기').

값은 모두 지어낸 것이다(가상NN, example.com, 052-000-0000). 공급자는 대본 공급자로 바꾸고 실제 AI를 부르지 않는다.
키체인은 메모리 키체인, 행사 폴더·설정은 임시 폴더다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.artifacts_meta import read_artifact_meta
from app.contracts import (
    Attendee, CustomTask, Profile, RetroFactLine, RetroItem, RetroRecord, RetroSave, RetroSuggestion, RosterFile,
    ScheduleFile, Settings, TaskState,
)
from app.events.schema import Event
from app.jobs import JobManager
from app.llm import router as llm_router
from app.llm.base import GenResult, ProviderConfig
from app.llm.queue import ProviderQueue
from app.main import HEADER, create_app
from app.modules import registry
from app.modules.registry import ENV_MODULES
from app.prompting.template import read_prompt
from app.retro import api as retro_api
from app.retro import carry as cy
from app.retro import checks as ck
from app.retro import facts as fx
from app.retro import meta as rmeta
from app.retro import progress as rprog
from app.retro import store as rs
from app.retro import suggest as sg
from app.retro import transfer as tf
from app.roster import counts as roster_counts
from app.roster import store as roster_store
from app.schedule.planner import plan

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=KST)
TODAY = date(2026, 12, 14)           # 행사(12-04 금) D+10
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
COMPAT = ProviderConfig(id="dgx", name="가상 COMPAT", kind="openai_compat", base_url="http://10.0.0.5:8000/v1", model="m")
CLAUDE_CLI = ProviderConfig(id="claude", name="가상 클라우드", kind="cli_claude")
PROFILE = Profile(name="김가상", department="가상연구지원팀", phone="052-000-1234", email="kim@example.com")

EVENT = {
    "title": "2026 가상 AI 실습 공유회", "kind": "공유회", "purpose": "학내 실습 사례 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T16:30:00+09:00",
    "venue": {"name": "가상관 101호"}, "organizer": {"department": "가상연구지원팀"},
    "program": [
        {"start": "14:00", "end": "14:10", "title": "개회", "owner": "가상일"},
        {"start": "14:10", "end": "15:00", "title": "사례 발표", "owner": "가상이"},
    ],
    "budget": {"items": [
        {"name": "다과", "unit_price": 5000, "quantity": 40, "category": "운영비"},
        {"name": "현수막", "unit_price": 100000, "quantity": 1, "category": "홍보비"},
    ]},
    "modules": ["schedule", "retro", "report"],   # 일정표는 이 행사에서 고른 모듈의 업무만 보인다
}


def ev(**kw) -> Event:
    data = {**EVENT, **kw}
    return Event.model_validate({**data, "id": "ev_test0001", "created_at": NOW, "updated_at": NOW})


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
def _env(monkeypatch):
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    monkeypatch.setenv(ENV_MODULES, "retro")
    yield
    keyring.set_keyring(prev)


def item(iid: str, section: str, text: str, **kw) -> RetroItem:
    return RetroItem(id=iid, section=section, text=text, **kw)


# ============================================================================
# 저장 검사 S6·S7
# ============================================================================

@pytest.mark.parametrize("text,kind", [
    ("가상일 담당 진행이 매끄러웠다", "이름"),                  # 이름 사전(program.owner)
    ("문의는 052-000-0000으로 받음", "개인정보 형태"),
    ("현수막 업체 010-0000-1234", "개인정보 형태"),
    ("회신은 vendor@example.com", "개인정보 형태"),
    ("업체 123-45-67890 계산서", "개인정보 형태"),
    ("주차 12가3456 등록 누락", "개인정보 형태"),
])
def test_text_findings_errors(text, kind):
    fs = ck.text_findings(text, ["가상일", "가상이"], "잘된 점 1번째")
    assert any(f.level == "오류" and f.kind == kind for f in fs), fs
    for f in fs:          # 걸린 값은 메시지에 넣지 않는다
        assert "가상일" not in f.message and "0000" not in f.message and "@" not in f.message


@pytest.mark.parametrize("text", ["김 교수 인사말이 길었다", "박팀장님 확인 늦음", "가상오 팀장이 늦게 도착"])
def test_text_findings_honorific_is_warning(text):
    fs = ck.text_findings(text, [], "아쉬운 점 1번째")
    assert fs and all(f.level == "주의" and f.kind == "이름" for f in fs)
    assert ck.ROLE_NOTICE in fs[0].message


def test_text_findings_clean_text():
    assert ck.text_findings("D-1에 준비 상태를 2중 확인한다", ["가상일"], "x") == []
    assert ck.text_findings("각 팀 담당이 접수를 나눠 맡음", [], "x") == []


# ============================================================================
# 저장소 — CAS·검사·붙여 넣은 의견·확정
# ============================================================================

@pytest.fixture
def folder(tmp_path) -> Path:
    f = tmp_path / "ev"
    f.mkdir()
    return f


def test_save_cas_and_revision(folder):
    e = ev()
    rec, _ = rs.save(e, folder, RetroSave(base_revision=0, items=[item("i1", "good", "접수 대기 없음")]), [], now=NOW)
    assert rec.revision == 1 and rs.record_path(folder).is_file() and rs.document_path(folder).is_file()
    with pytest.raises(rs.RetroError) as ei:
        rs.save(e, folder, RetroSave(base_revision=0, items=[]), [], now=NOW)
    assert ei.value.status == 409 and ei.value.code == "conflict"
    rec, _ = rs.save(e, folder, RetroSave(base_revision=1, items=[item("i1", "good", "접수 대기 없음"),
                                                               item("i2", "next", "D-1에 장비 확인")]), [], now=NOW)
    assert rec.revision == 2
    assert [i.for_report for i in rec.items] == [False, True]     # next는 결과보고에 넣기 기본 켬


def test_save_blocks_names_and_writes_nothing(folder):
    e = ev()
    with pytest.raises(rs.RetroError) as ei:
        rs.save(e, folder, RetroSave(base_revision=0, items=[item("i1", "bad", "가상일 발표가 길었다")]),
                ["가상일"], now=NOW)
    assert ei.value.status == 422 and "가상일" not in str(ei.value)
    assert not rs.record_path(folder).exists()
    with pytest.raises(rs.RetroError):
        rs.save(e, folder, RetroSave(base_revision=0, vendor_notes=[{"vendor_kind": "현수막", "text": "회신 빠름",
                                                                      "상호": "가상기획"}]), [], now=NOW)
    with pytest.raises(rs.RetroError):     # S7: 메모 글의 연락처 형태
        rs.save(e, folder, RetroSave(base_revision=0, vendor_notes=[{"vendor_kind": "다과",
                                                                      "text": "담당 052-000-0000"}]), [], now=NOW)
    with pytest.raises(rs.RetroError):     # 아쉬운 점 상세의 이름도 본다
        rs.save(e, folder, RetroSave(base_revision=0, items=[item("i1", "bad", "발표 시간 넘김", detail={
            "situation": "10분 넘김", "cause": "가상이 준비 부족"})]), ["가상이"], now=NOW)
    assert not rs.record_path(folder).exists()


def test_save_warning_kept_and_detail_only_on_bad(folder):
    e = ev()
    rec, fs = rs.save(e, folder, RetroSave(base_revision=0, items=[
        item("i1", "bad", "김 교수 인사말이 길었다", detail={"situation": "15분", "cause": "원고 길이"}),
        item("i2", "good", "다과 충분", detail={"situation": "남음"})]), [], now=NOW)
    assert any(f.level == "주의" for f in fs)
    assert rec.items[0].detail is not None and rec.items[1].detail is None
    md = rs.document_path(folder).read_text(encoding="utf-8")
    assert "원인(추정): 원고 길이 (추정)" in md and "## 아쉬운 점" in md


def test_suggestions_do_not_bump_revision_and_taken_dropped(folder):
    e = ev()
    rs.save(e, folder, RetroSave(base_revision=0, items=[]), [], now=NOW)
    sug = [RetroSuggestion(section="next", area="일정", text="D-32에 협조 공문을 보낸다", sources=["S-coop_letter"]),
           RetroSuggestion(section="good", area="진행", text="접수 대기 없음", sources=["A1"])]
    rec = rs.store_suggestions(e, folder, sug, [RetroFactLine(id="A1", card="attendance", text="출석")], now=NOW)
    assert rec.revision == 1 and len(rec.suggestions) == 2 and rec.facts[0].id == "A1"
    rec, _ = rs.save(e, folder, RetroSave(base_revision=1, items=[
        item("i9", "next", "D-32에 협조 공문을 보낸다", origin="ai", sources=["S-coop_letter"])]), [], now=NOW)
    assert [s.text for s in rec.suggestions] == ["접수 대기 없음"]


def test_pasted_opinions_private_checked_and_cleared_on_finalize(folder):
    e = ev()
    texts, _ = rs.save_pasted(e, folder, ["의자가 부족했다는 의견", "  "], [])
    assert texts == ["의자가 부족했다는 의견"]
    p = rs.pasted_path(folder)
    assert p == folder / "private" / "retro" / "pasted.json" and json.loads(p.read_text(encoding="utf-8")) == texts
    with pytest.raises(rs.RetroError):
        rs.save_pasted(e, folder, ["가상삼 님 말씀으로는 늦었다"], ["가상삼"])
    assert rs.read_pasted(folder) == texts                       # 실패하면 그대로
    rs.save(e, folder, RetroSave(base_revision=0, items=[item("i1", "good", "접수 대기 없음")]), [], now=NOW)
    rec, _ = rs.finalize(e, folder, [], now=NOW, facts=[], clear_pasted_opinions=False)
    assert rec.state == "확정" and p.exists()
    rs.finalize(e, folder, [], now=NOW, facts=[])
    assert not p.exists()


def test_finalize_rechecks_and_cas(folder):
    e = ev()
    with pytest.raises(rs.RetroError):                 # 항목 없음
        rs.finalize(e, folder, [], now=NOW, facts=[])
    rs.save(e, folder, RetroSave(base_revision=0, items=[item("i1", "good", "가상팔 안내가 좋았다")]), [], now=NOW)
    with pytest.raises(rs.RetroError) as ei:           # 그 뒤 명단에 든 이름 → 확정 때 다시 막힘
        rs.finalize(e, folder, ["가상팔"], now=NOW, facts=[])
    assert ei.value.status == 422
    with pytest.raises(rs.RetroError) as ei:
        rs.finalize(e, folder, [], now=NOW, facts=[], base_revision=0)
    assert ei.value.status == 409
    rec, _ = rs.finalize(e, folder, [], now=NOW, facts=[], base_revision=1)
    assert rec.state == "확정" and rec.finalized_at == NOW and rec.revision == 2


# ============================================================================
# 사실 카드
# ============================================================================

HOL: set[date] = set()


def test_schedule_lines_late_early_skipped_moved_overdue():
    e = ev()
    sf = ScheduleFile(tasks={
        "coop_letter": TaskState(status="완료", done_on=date(2026, 11, 10)),          # D-28 = 11-06 → 4일 늦음
        "venue_request": TaskState(status="완료", done_on=date(2026, 11, 4)),         # D-30 = 11-04 → 제때
        "promo": TaskState(status="완료", done_on=date(2026, 10, 16)),                # D-25 = 11-09 → 24일 일찍
        "scenario": TaskState(status="건너뜀", done_on=date(2026, 11, 20)),
        "banner_order": TaskState(status="완료", manual_date=date(2026, 11, 20), done_on=date(2026, 11, 20)),
        "plan_draft": TaskState(status="완료"),                                       # 완료일 기록 없음
        "notice": TaskState(removed=True),
    }, custom=[CustomTask(key="c_extra", title="가상 추가 업무", offset_days=-3)])
    lines = fx.schedule_lines(e, sf, TODAY, HOL)
    by = {ln.id: ln for ln in lines}
    assert by["S-coop_letter"].late_days == 4 and "4일 늦음" in by["S-coop_letter"].text
    assert "D-28" in by["S-coop_letter"].text and by["S-coop_letter"].task_key == "coop_letter"
    assert by["E-promo"].card == "early" and "24일 일찍" in by["E-promo"].text
    assert "건너뜀" in by["S-scenario"].text and by["S-scenario"].late_days is None
    # banner_order D-20 = 11-14(토) → 11-13(금). 옮긴 날 11-20에 끝냄 → 원래 기한 기준 7일 늦음 + 옮긴 표시
    assert by["S-banner_order"].late_days == 7 and "원래 D-20 → 옮긴 D-14" in by["S-banner_order"].text
    # 사용자 업무 미완료(D-3 = 12-01) → 13일 지남
    assert by["S-c_extra"].late_days == 13 and "미완료(13일 지남)" in by["S-c_extra"].text
    assert "S-notice" not in by and "S-venue_request" not in by
    assert "기한 안에 끝낸 업무 1건" in by["S-ontime"].text and "1건" in by["S-norecord"].text
    lates = [ln.late_days for ln in lines if ln.card == "schedule" and ln.late_days]
    assert lates == sorted(lates, reverse=True)                       # 늦은 순


def test_schedule_lines_follow_event_date_and_offset_override():
    sf = ScheduleFile(tasks={"coop_letter": TaskState(status="완료", done_on=date(2026, 11, 10), offset_override=-32)})
    by = {ln.id: ln for ln in fx.schedule_lines(ev(), sf, TODAY, HOL)}
    assert by["S-coop_letter"].late_days == 8 and "D-32" in by["S-coop_letter"].text      # D-32 = 11-02
    moved = ev(starts_at="2026-12-11T14:00:00+09:00", ends_at="2026-12-11T16:30:00+09:00")                                       # 행사일 한 주 뒤로
    by = {ln.id: ln for ln in fx.schedule_lines(moved, sf, TODAY, HOL)}
    assert by["S-coop_letter"].late_days == 1                                               # 11-09 기준


def _roster(folder: Path, eid: str, checked=(True, True, True, False)):
    att = [Attendee(id=f"a_{i:012d}", name=f"가상{10 + i:02d}", phone=f"010-0000-{1000 + i}",
                    email=f"p{i}@example.com", checked_in=c) for i, c in enumerate(checked)]
    roster_store.write(eid, folder, RosterFile(attendees=att), 0)


def test_attendance_lines_roster_counts_file_and_unreflected(folder):
    assert fx.attendance_lines(folder)[0].text == "출석: 명단 기록 없음"
    _roster(folder, "ev_test0001", checked=(None, None, None))
    assert "출석 반영 전" in fx.attendance_lines(folder)[0].text
    roster_store.write("ev_test0001", folder, RosterFile(attendees=[
        Attendee(id=f"a_{i:012d}", name=f"가상{10 + i:02d}", checked_in=c)
        for i, c in enumerate((True, True, True, False))]), 1)
    line = fx.attendance_lines(folder)[0]
    assert line.text == "출석: 신청 4명, 출석 3명, 출석률 75%" and "가상" not in line.text
    # 개인정보 삭제 뒤(명단 파일 없음) — 비개인 집계 파일로 같은 수
    roster_counts.refresh(folder)
    (folder / "private" / "roster" / "roster.json").unlink()
    assert fx.attendance_lines(folder)[0].text == line.text


def test_survey_spend_promo_lines(folder, monkeypatch):
    from app.contracts import ReceiptsArtifactSummary, SurveyArtifactSummary, SurveyQuestionRank
    metas = {
        "survey": SurveyArtifactSummary(responses=13, attendees=16, response_rate=0.813, mean5=4.12, score100=78.0,
                                        target_score=4.0, target_met=True, free_text_summary="좋았던 점\n- 실습 알참",
                                        questions=[SurveyQuestionRank(id="s1", label="시간 배분", mean=3.2),
                                                   SurveyQuestionRank(id="s2", label="내용", mean=4.5),
                                                   SurveyQuestionRank(id="s3", label="장소", mean=3.6)],
                                        warnings=["응답 적음"], summary_sha256="x"),
        "receipts": ReceiptsArtifactSummary(count=3, confirmed=3, confirmed_total=237600),
    }
    monkeypatch.setattr(fx, "_meta", lambda f, mid: metas.get(mid))
    q = {ln.id: ln.text for ln in fx.survey_lines(folder)}
    assert q["Q1"].startswith("만족도: 응답 13건(응답률 81.3%), 5점 평균 4.12, 100점 환산 78, 목표 4점 달성")
    assert "응답이 적음" in q["Q1"]
    assert q["Q2"] == "낮은 문항: '시간 배분' 평균 3.2" and q["Q3"] == "낮은 문항: '장소' 평균 3.6"
    assert q["Q4"] == "주관식 요약(사람 확정): 좋았던 점 - 실습 알참"
    b = {ln.id: ln.text for ln in fx.spend_lines(ev(), folder)}
    assert b["B1"] == "비용: 예산 합계 300,000원, 확정 영수증 3건 합계 237,600원 — 차이 62,400원, 집행률 79.2%"
    assert "B2" not in b and "B3" not in b
    assert b[fx.cat_line_id("운영비")] == "비목 '운영비': 예산 200,000원"
    assert b[fx.cat_line_id("홍보비")] == "비목 '홍보비': 예산 100,000원"
    monkeypatch.setattr(fx, "_meta", lambda f, mid: None)
    assert fx.survey_lines(folder) == [] and fx.spend_lines(ev(), folder)[0].text.endswith("확정한 영수증 없음")


# ============================================================================
# AI 제안 — 거르기·숫자 검사(5-2)
# ============================================================================

FACTS = [
    RetroFactLine(id="S-coop_letter", card="schedule", task_key="coop_letter", late_days=4,
                  text="협조 공문 발송(D-28, 모듈 업무): 기한 2026-11-06, 끝낸 날 2026-11-10 — 4일 늦음"),
    RetroFactLine(id="S-banner_order", card="schedule", task_key="banner_order", late_days=5,
                  text="현수막 발주(D-20, 모듈 업무): 기한 2026-11-13, 끝낸 날 2026-11-18 — 5일 늦음"),
    RetroFactLine(id="E-promo", card="early", task_key="promo", late_days=-24,
                  text="포스터(D-25, 모듈 업무): 기한 2026-11-09, 끝낸 날 2026-10-16 — 기한보다 24일 일찍 끝냄"),
    RetroFactLine(id="A1", card="attendance", text="출석: 신청 40명, 출석 32명, 출석률 80%"),
    RetroFactLine(id="B1", card="spend", text="비용: 예산 합계 300,000원, 확정 영수증 3건 합계 237,600원"),
]
ITEMS = [item("h1", "bad", "공문 결재가 늦었다")]


def _parse(items, names=()):
    _, alias = sg.build_user(FACTS, ITEMS)
    return sg.parse({"items": items}, facts=FACTS, items=ITEMS, alias=alias, names=list(names))


def test_parse_strict_schema_violation_gives_zero():
    for bad in [None, "x", {"items": "x"}, {"items": [], "extra": 1},
                {"items": [{"section": "good", "area": "일정", "text": "x"}]},
                {"items": [{"section": "great", "area": "일정", "text": "x", "sources": ["A1"]}]},
                {"items": [{"section": "good", "area": "무엇", "text": "x", "sources": ["A1"]}]}]:
        p = sg.parse(bad, facts=FACTS, items=ITEMS, alias={}, names=[])
        assert p.unreadable and p.suggestions == [] and sg.outcome_message(p) == sg.UNREADABLE


def test_parse_drops_no_source_unknown_id_names_and_dups_maps_alias():
    p = _parse([
        {"section": "bad", "area": "일정", "text": "협조 공문이 4일 늦었다", "sources": ["S-coop_letter", "M1"]},
        {"section": "good", "area": "참석자", "text": "출석률 80%", "sources": []},
        {"section": "good", "area": "참석자", "text": "참석이 많았다", "sources": ["Z9"]},
        {"section": "good", "area": "진행", "text": "가상일 진행이 좋았다", "sources": ["A1"]},
        {"section": "bad", "area": "일정", "text": "공문 결재가 늦었다", "sources": ["M1"]},
    ], names=["가상일"])
    assert [s.text for s in p.suggestions] == ["협조 공문이 4일 늦었다"]
    assert p.suggestions[0].sources == ["S-coop_letter", "M-h1"]
    assert (p.dropped_sources, p.dropped_names, p.dropped_dup) == (2, 1, 1)
    assert "근거 없는 제안 2건" in sg.outcome_message(p)


def _findings(section, text, sources):
    s = RetroSuggestion(section=section, area="일정", text=text, sources=sources)
    rec = RetroRecord(facts=FACTS, items=ITEMS, suggestions=[s])
    return sg.suggestion_findings(rec)[0]


@pytest.mark.parametrize("section,text,sources", [
    ("good", "포스터를 기한보다 24일 일찍 끝냈다", ["E-promo"]),               # 실측 거짓 양성 꼴 — 그대로 있는 값
    ("good", "포스터를 D-25보다 24일 앞서 끝냈다", ["E-promo"]),
    ("bad", "집행액 약 23만 7천 원으로 예산보다 적게 썼다", ["B1"]),           # 만·천 정규화
    ("bad", "예산과 집행액 차이 62,400원", ["B1"]),                            # 두 수의 차이
    ("next", "D-32에 협조 공문을 보낸다", ["S-coop_letter"]),                  # 기준 D-28 - 4일
    ("next", "현수막 발주를 D-20 대신 D-25로 앞당긴다", ["S-banner_order"]),    # 실측 꼴(D-20 → D-25)
    ("bad", "출석 32명으로 신청보다 8명 적었다", ["A1"]),
])
def test_number_check_passes_measured_false_positives(section, text, sources):
    assert [f for f in _findings(section, text, sources) if f.kind == "근거와 다른 숫자"] == []


@pytest.mark.parametrize("section,text,sources", [
    ("good", "포스터를 기한보다 한 달 이상 앞당겨 끝냈다", ["E-promo"]),        # 낱말 숫자(실제 24일)
    ("next", "현수막 시안을 2곳 이상 받는다", ["S-banner_order"]),              # 제안 수량 — 주의만
    ("next", "D-50에 협조 공문을 보낸다", ["S-coop_letter"]),                  # 상한 밖
    ("bad", "출석 30명", ["A1"]),
])
def test_number_check_warns_but_keeps(section, text, sources):
    fs = _findings(section, text, sources)
    assert any(f.level == "주의" and f.kind == "근거와 다른 숫자" for f in fs), fs


def test_cause_without_guess_mark_is_info():
    fs = _findings("bad", "결재선 확인이 늦었기 때문", ["S-coop_letter"])
    assert any(f.level == "정보" and "(추정)" in f.message for f in fs)
    assert not any(f.level == "정보" for f in _findings("bad", "결재선 확인이 늦었기 때문(추정)", ["S-coop_letter"]))


def test_numbers_in_parsing():
    assert sg.numbers_in("약 23만 7천 원") == [(237000.0, 1000.0)]
    assert sg.numbers_in("237,600원·81.3%") == [(237600.0, 1.0), (81.3, 0.1)]
    assert sg.day_offsets("D-20에서 D+3, D-day") == [-20, 3, 0]
    assert sg.word_numbers("두 차례 일주일") == [("두 차례", 2), ("일주일", 7)]


def test_prompt_file_and_schema():
    text = read_prompt(sg.PROMPT)
    assert "ReportAI" not in text and "{{title}}" in text and "{{stage_note}}" in text
    assert "기간·횟수는 숫자로 쓴다" in text and "예산 잔액(덜 쓴 돈)을 성과로 평가하지 않는다" in text
    props = sg.SUGGEST_SCHEMA["properties"]["items"]["items"]
    assert props["required"] == ["section", "area", "text", "sources"] and props["additionalProperties"] is False
    assert props["properties"]["area"]["enum"] == list(sg.AREAS)


# ============================================================================
# 메타 요약(결과보고가 읽음)
# ============================================================================

def test_meta_only_finalized_and_memo_edit_keeps_hash(folder):
    e = ev()
    assert rmeta.artifact_summary(folder).summary_sha256 is None
    rs.save(e, folder, RetroSave(base_revision=0, items=[
        item("g1", "good", "접수 대기 없음", for_report=True), item("g2", "good", "다과 충분"),
        item("b1", "bad", "시간 넘김", detail={"cause": "원고 길이"}, for_report=True),
        item("n1", "next", "D-1에 장비 확인"), item("n2", "next", "안 넘길 것", for_report=False)],
        venue_notes=[{"venue": "가상관 101호", "text": "뒤쪽 화면 안 보임"}]), [], now=NOW)
    assert read_artifact_meta(folder, "retro").summary_sha256 is None          # 메모 상태 — 결과보고에 없음
    rs.finalize(e, folder, [], now=NOW, facts=[RetroFactLine(id="A1", card="attendance", text="출석")])
    s = read_artifact_meta(folder, "retro")
    assert s.summary_sha256 and s.next_items == [{"id": "n1", "area": "기타", "text": "D-1에 장비 확인"}]
    assert s.good_for_report == [{"id": "g1", "text": "접수 대기 없음"}] and s.bad_for_report == [{"id": "b1", "text": "시간 넘김"}]
    dump = s.model_dump_json()
    for leak in ("원고 길이", "뒤쪽 화면", "출석", "다과 충분"):
        assert leak not in dump
    # 확정본의 결과보고 밖 칸(메모·상세 안 넘김 항목)을 고쳐도 해시 그대로
    rec = rs.read_record(folder)
    rs.save(e, folder, RetroSave(base_revision=rec.revision, items=[*rec.items[:1],
            item("g2", "good", "다과가 넉넉했다"), *rec.items[2:]], venue_notes=[]), [], now=NOW)
    assert read_artifact_meta(folder, "retro").summary_sha256 == s.summary_sha256
    rs.record_path(folder).write_text("{깨짐", encoding="utf-8")
    broken = rmeta.artifact_summary(folder)
    assert broken.summary_sha256 and broken.next_items == []


# ============================================================================
# 이어받기·오프셋 제안·넘기기(단위)
# ============================================================================

def _src(**kw) -> tf.SourceRetro:
    data = dict(id="ev_prev0001", source="event", title="2025 가상 AI 실습 공유회", kind="공유회", venue="가상관 101호",
                date=date(2025, 12, 5), items=[
                    item("b1", "bad", "협조 공문이 늦었다", sources=["S-coop_letter"]),
                    item("n1", "next", "D-32에 협조 공문을 보낸다", sources=["S-coop_letter"]),
                    item("n2", "next", "현수막 시안 2곳 비교", sources=["S-banner_items"]),
                    item("n3", "next", "당일 리허설 시간 늘림", sources=["S-rehearsal"])],
                facts=[
                    RetroFactLine(id="S-coop_letter", card="schedule", task_key="coop_letter", late_days=4, text="x"),
                    RetroFactLine(id="S-banner_items", card="schedule", task_key="banner_items", late_days=20, text="x"),
                    RetroFactLine(id="S-rehearsal", card="schedule", task_key="rehearsal", late_days=2, text="x"),
                    RetroFactLine(id="S-checkin_reflect", card="schedule", task_key="checkin_reflect", late_days=5,
                                  text="x"),
                    RetroFactLine(id="S-old_task", card="schedule", task_key="old_task", late_days=6, text="x")])
    data.update(kw)
    return tf.SourceRetro(**data)


def test_offset_suggestions_rules():
    e = ev()
    v = cy.offset_suggestions(e, ScheduleFile(), _src())
    by = {s.task_key: s for s in v.suggestions}
    # coop_letter: 4일 늦음 + 근거로 달림 → D-28 → D-32. banner_items 20일 → 상한 14 → D-30 → D-44
    assert by["coop_letter"].suggested_offset == -32 and "D-28 대신 D-32" in by["coop_letter"].message
    assert by["banner_items"].suggested_offset == -44 and by["banner_items"].late_days == 20
    assert "rehearsal" not in by            # 2일 — 3일 미만
    assert "checkin_reflect" not in by      # 행사 뒤 업무
    assert "old_task" not in by             # 근거로 달리지 않음
    sf = ScheduleFile(tasks={"coop_letter": TaskState(offset_override=-30)})
    s = {x.task_key: x for x in cy.offset_suggestions(e, sf, _src()).suggestions}["coop_letter"]
    assert s.has_override and s.current_offset == -30 and s.suggested_offset == -32
    sf = ScheduleFile(tasks={"coop_letter": TaskState(offset_override=-32)})
    assert "coop_letter" not in {x.task_key for x in cy.offset_suggestions(e, sf, _src()).suggestions}
    assert cy.offset_suggestions(e, ScheduleFile(), _src(facts=[])).suggestions == []   # 가져온 회고(사실 없음)
    # 같은 종류 최근 3건 중 2건에서 늦은 업무 → 기능 요청 초안 글
    other = _src(id="ev_prev0002", date=date(2024, 12, 6))
    v = cy.offset_suggestions(e, ScheduleFile(), _src(), [other])
    assert any("협조 공문" in d and "2건" in d for d in v.feature_request_drafts)


def test_candidates_order():
    e = ev()
    srcs = [_src(id="a", kind="세미나", title="가상 세미나", venue="", date=date(2026, 6, 1)),
            _src(id="b", title="가상 공유회", venue="다른관", date=date(2025, 1, 1)),
            _src(id="c", title="2025 가상 AI 실습 공유회", date=date(2025, 12, 5)),
            _src(id="d", title="2024 가상 AI 실습 공유회", date=date(2024, 12, 5))]
    assert [c.id for c in cy.candidates(srcs, e)] == ["c", "d", "b", "a"]


def test_export_excludes_detail_sources_and_rechecks(folder, tmp_path):
    e = ev()
    rs.save(e, folder, RetroSave(base_revision=0, items=[
        item("b1", "bad", "시간 넘김", detail={"cause": "원고 길이"}, sources=["S-x"]),
        item("n1", "next", "D-1에 장비 확인")],
        vendor_notes=[{"vendor_kind": "현수막", "text": "회신 빠름"}]), [], now=NOW)
    with pytest.raises(rs.RetroError) as ei:
        tf.build_export(e, rs.read_record(folder), [])
    assert ei.value.status == 409
    rs.save_pasted(e, folder, ["붙여 넣은 원문"], [])
    rs.finalize(e, folder, [], now=NOW, facts=[RetroFactLine(id="A1", card="attendance", text="출석 32명")],
                clear_pasted_opinions=False)
    exp = tf.build_export(e, rs.read_record(folder), [])
    text = tf.dump(exp)
    data = json.loads(text)
    assert data["schema"] == "uouretro1" and data["venue"] == "가상관 101호" and data["date"] == "2026-12-04"
    for leak in ("원고 길이", "S-x", "출석 32명", "붙여 넣은 원문"):
        assert leak not in text
    with pytest.raises(rs.RetroError):            # 이름 검사 다시(그 뒤 명단에 든 이름)
        tf.build_export(e, rs.read_record(folder), ["시간"])
    cfg = tmp_path / "cfg"
    src = tf.import_file(text.encode("utf-8"), cfg)
    assert src.id.startswith("lib:") and (cfg / "retro_library" / tf.file_name(src.id)).is_file()
    assert tf.import_file(text.encode("utf-8"), cfg).id == src.id                # 같은 파일 = 같은 id
    assert [s.id for s in tf.library_sources(cfg)] == [src.id]
    shared = tmp_path / "nas"
    shared.mkdir()
    (shared / "x.uouretro.json").write_text(text, encoding="utf-8")
    (shared / "broken.uouretro.json").write_text("{", encoding="utf-8")
    assert [s.id for s in tf.library_sources(None, [str(shared)])] == [src.id]
    bad = json.loads(text)
    bad["items"][0]["text"] = "업체 052-000-0000"
    with pytest.raises(rs.RetroError):
        tf.import_file(json.dumps(bad, ensure_ascii=False).encode("utf-8"), cfg)
    with pytest.raises(rs.RetroError):
        tf.import_file(b"not json", cfg)
    with pytest.raises(rs.RetroError):
        tf.import_file(b" " * (tf.MAX_BYTES + 1), cfg)


def test_progress_annotate(folder):
    e = ev()
    view = plan(e, ScheduleFile(), TODAY, HOL)
    assert rprog.annotate(view, folder) == view
    rs.save(e, folder, RetroSave(base_revision=0, items=[item("g1", "good", "접수 대기 없음")]), [], now=NOW)
    t = {x.key: x for x in rprog.annotate(view, folder).tasks}
    assert t["retro"].done_hint and t["retro"].progress == "항목 1개" and not t["retro_finalize"].done_hint
    rs.finalize(e, folder, [], now=NOW, facts=[])
    t = {x.key: x for x in rprog.annotate(view, folder).tasks}
    assert t["retro_finalize"].done_hint and t["retro_finalize"].progress == "확정"


# ============================================================================
# API
# ============================================================================

class Recorder:
    def __init__(self, reply):
        self.reply = reply
        self.requests = []

    def make(self, config, secret):
        rec = self

        class P:
            def __init__(self):
                self.config = config

            async def generate(self, req):
                rec.requests.append((config.id, req))
                text = rec.reply if isinstance(rec.reply, str) else json.dumps(rec.reply, ensure_ascii=False)
                try:
                    parsed = json.loads(text)
                except ValueError:
                    parsed = None
                return GenResult(text=text, parsed=parsed, model="scripted")

            async def check(self):
                raise AssertionError
        return P()


async def _no_probe(config):
    return None


@pytest.fixture
async def api(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root), providers=[COMPAT, CLAUDE_CLI], default_provider="dgx",
                               profile=PROFILE), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.jobs = JobManager(queue=ProviderQueue(), server_probe=_no_probe)
    app.state.now = lambda: NOW
    app.state.today = lambda: TODAY
    app.include_router(retro_api.router)
    spa = [r for r in app.router.routes if getattr(r, "path", "") == "/{path:path}"]
    for r in spa:
        app.router.routes.remove(r)
        app.router.routes.append(r)
    rec = Recorder({"items": [
        {"section": "bad", "area": "일정", "text": "협조 공문이 4일 늦었다", "sources": ["S-coop_letter"]},
        {"section": "next", "area": "일정", "text": "D-32에 협조 공문을 보낸다", "sources": ["S-coop_letter", "M1"]},
        {"section": "good", "area": "참석자", "text": "참석이 아주 많았다", "sources": ["Z1"]},
    ]})
    monkeypatch.setattr(llm_router, "make_provider", rec.make)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        r = await c.post("/api/events", json=EVENT)
        assert r.status_code == 201, r.text
        eid = r.json()["event"]["id"]

        class Ctx:
            pass
        x = Ctx()
        x.app, x.client, x.eid, x.folder, x.cfg, x.rec, x.root = app, c, eid, root / r.json()["folder"], cfg, rec, root
        x.url = f"/api/events/{eid}/retro"
        yield x
        try:
            await asyncio.wait_for(app.state.jobs.drain(), 5)
        except Exception:
            pass


async def _patch(api, key, body, eid=None):
    r = await api.client.patch(f"/api/events/{eid or api.eid}/schedule/{key}", json=body)
    assert r.status_code == 200, r.text


async def test_api_disabled_404(api, monkeypatch):
    monkeypatch.setenv(ENV_MODULES, "survey")
    assert (await api.client.get(api.url)).status_code == 404
    r = await api.client.post("/api/retro-library/import", files={"file": ("a.uouretro.json", b"{}")})
    assert r.status_code == 404


async def test_api_get_put_cas_and_schedule_in_progress(api):
    r = await api.client.get(api.url)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    v = r.json()
    assert v["record"]["revision"] == 0 and v["facts_live"] and v["role_notice"] == ck.ROLE_NOTICE
    assert any(f["id"] == "A1" for f in v["facts"])
    body = {"base_revision": 0, "items": [{"id": "i1", "section": "bad", "text": "김 교수 인사말이 길었다"}]}
    r = await api.client.put(api.url, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["record"]["revision"] == 1 and r.json()["findings"][0]["level"] == "주의"
    assert (await api.client.put(api.url, json=body)).json()["code"] == "conflict"
    r = await api.client.put(api.url, json={"base_revision": 1, "items": [
        {"id": "i1", "section": "bad", "text": "가상이 발표가 길었다"}]})       # program.owner
    assert r.status_code == 422 and "가상이" not in r.text
    r = await api.client.put(api.url, json={"base_revision": 1, "items": [
        {"id": "i1", "section": "bad", "text": "김가상 담당 확인 늦음"}]})       # 프로필 이름
    assert r.status_code == 422
    sched = (await api.client.get(f"/api/events/{api.eid}/schedule")).json()
    st = {t["key"]: t["status"] for t in sched["tasks"]}
    assert st["retro"] == "진행 중" and st["retro_finalize"] == "예정"


async def test_api_pasted_and_roster_names(api):
    _roster(api.folder, api.eid)
    r = await api.client.put(api.url + "/pasted", json={"texts": ["가상11 님이 의자가 부족했다고 함"]})
    assert r.status_code == 422 and "가상11" not in r.text
    r = await api.client.put(api.url + "/pasted", json={"texts": ["의자가 부족했다는 의견"]})
    assert r.status_code == 200 and r.json()["pasted"] == ["의자가 부족했다는 의견"]
    assert (await api.client.get(api.url)).json()["pasted"] == ["의자가 부족했다는 의견"]


async def test_api_suggest_flow_sends_only_facts_and_items(api):
    await _patch(api, "coop_letter", {"status": "완료"})
    await _patch(api, "coop_letter", {"done_on": "2026-11-10"})
    _roster(api.folder, api.eid)
    await api.client.put(api.url, json={
        "base_revision": 0, "items": [{"id": "h1", "section": "bad", "text": "공문 결재가 늦었다"}],
        "venue_notes": [{"venue": "가상관 101호", "text": "뒤쪽 화면 안 보임"}],
        "vendor_notes": [{"vendor_kind": "현수막", "text": "회신이 하루 걸림"}]})
    await api.client.put(api.url + "/pasted", json={"texts": ["붙여 넣은 의견 원문 표본"]})
    r = await api.client.post(api.url + "/suggest")
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "retro" and job["module_id"] == "retro"
    await api.app.state.jobs.drain(timeout=10)
    st = (await api.client.get(api.url + f"/suggest/{job['id']}")).json()
    assert st["job"]["state"] == "done", st
    assert st["outcome"]["kept"] == 2 and st["outcome"]["dropped_sources"] == 1
    pid, req = api.rec.requests[0]
    assert pid == "dgx" and req.temperature == 0.2 and req.max_tokens == 2500
    assert req.json_schema == sg.SUGGEST_SCHEMA and req.module_id == "retro"
    body = req.system + "\n" + "\n".join(m.content for m in req.messages)
    assert "S-coop_letter: 협조 공문 발송(D-28" in body and "4일 늦음" in body and "M1: [아쉬운 점·기타] 공문 결재가 늦었다" in body
    for leak in ("붙여 넣은 의견 원문", "뒤쪽 화면", "회신이 하루", "가상10", "010-0000", "ReportAI"):
        assert leak not in body
    v = (await api.client.get(api.url)).json()
    sugs = v["record"]["suggestions"]
    assert [s["text"] for s in sugs] == ["협조 공문이 4일 늦었다", "D-32에 협조 공문을 보낸다"]
    assert sugs[1]["sources"] == ["S-coop_letter", "M-h1"]
    assert v["record"]["revision"] == 1 and v["suggestion_findings"] == [[], []]
    assert v["suggest_outcome"]["message"].startswith("제안 2건")


async def test_api_suggest_cli_provider_no_masking(api):
    settings_mod.save(Settings(events_root=str(api.root), providers=[COMPAT, CLAUDE_CLI], default_provider="claude",
                               profile=PROFILE), api.cfg)
    # D3·D4: 학내/학외 구분·가림이 없다 — 업무 제목이 그대로 간다
    sf = ScheduleFile(custom=[CustomTask(key="c1", title="가상일 위원 섭외", offset_days=-20)])
    (api.folder / "schedule.json").write_text(sf.model_dump_json(), encoding="utf-8")
    r = await api.client.post(api.url + "/suggest")
    assert r.status_code == 202
    await api.app.state.jobs.drain(timeout=10)
    pid, req = api.rec.requests[0]
    body = req.system + "\n".join(m.content for m in req.messages)
    assert pid == "claude" and "가상일 위원 섭외" in body and "[이름1]" not in body


async def test_api_suggest_unreadable_and_no_provider(api):
    api.rec.reply = "이건 JSON이 아님"
    r = await api.client.post(api.url + "/suggest")
    await api.app.state.jobs.drain(timeout=10)
    st = (await api.client.get(api.url + f"/suggest/{r.json()['id']}")).json()
    assert st["outcome"]["unreadable"] and st["outcome"]["message"] == sg.UNREADABLE
    assert (await api.client.get(api.url)).json()["record"]["suggestions"] == []
    settings_mod.save(Settings(events_root=str(api.root), providers=[], profile=PROFILE), api.cfg)
    r = await api.client.post(api.url + "/suggest")
    assert r.status_code == 409 and r.json()["code"] == "provider"


async def test_api_finalize_meta_and_export_import_previous(api):
    await api.client.put(api.url, json={"base_revision": 0, "items": [
        {"id": "n1", "section": "next", "text": "D-32에 협조 공문을 보낸다", "area": "일정"}]})
    await api.client.put(api.url + "/pasted", json={"texts": ["붙여 넣은 의견"]})
    r = await api.client.post(api.url + "/finalize", json={"base_revision": 0})
    assert r.status_code == 409
    r = await api.client.post(api.url + "/finalize", json={"base_revision": 1})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["record"]["state"] == "확정" and not v["facts_live"] and v["pasted"] == []
    assert not rs.pasted_path(api.folder).exists()
    st = {t["key"]: t["status"] for t in (await api.client.get(f"/api/events/{api.eid}/schedule")).json()["tasks"]}
    assert st["retro_finalize"] == "진행 중"
    assert read_artifact_meta(api.folder, "retro").next_items[0]["text"] == "D-32에 협조 공문을 보낸다"
    r = await api.client.get(api.url + "/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    exported = r.content
    # 다른 행사(다음 회차)
    r = await api.client.post("/api/events", json={**EVENT, "title": "2027 가상 AI 실습 공유회",
                                                    "starts_at": "2027-12-03T14:00:00+09:00",
                                                    "ends_at": "2027-12-03T16:30:00+09:00"})
    eid2 = r.json()["event"]["id"]
    url2 = f"/api/events/{eid2}/retro"
    prev = (await api.client.get(url2 + "/previous")).json()
    assert [p["id"] for p in prev] == [api.eid] and prev[0]["same_kind"] and prev[0]["same_venue"]
    # 같은 PC 후보는 자기 자신을 빼고 — 이 행사 쪽 후보는 없음
    assert (await api.client.get(api.url + "/previous")).json() == []
    r = await api.client.post("/api/retro-library/import", files={"file": ("x.uouretro.json", exported)})
    assert r.status_code == 200, r.text
    lib = r.json()
    assert lib["id"].startswith("lib:") and lib["next_count"] == 1
    ids = [p["id"] for p in (await api.client.get(url2 + "/previous")).json()]
    assert set(ids) == {api.eid, lib["id"]}
    r = await api.client.post("/api/retro-library/import", files={"file": ("x.uouretro.json", b"{}")})
    assert r.status_code == 422


async def test_api_carry_flow_and_offsets(api):
    # 지난 행사: 협조 공문 4일 늦음 + 근거로 단 항목 → 확정
    await _patch(api, "coop_letter", {"status": "완료"})
    await _patch(api, "coop_letter", {"done_on": "2026-11-10"})
    await api.client.put(api.url, json={"base_revision": 0, "items": [
        {"id": "b1", "section": "bad", "text": "협조 공문이 늦었다", "sources": ["S-coop_letter"]},
        {"id": "n1", "section": "next", "text": "D-32에 협조 공문을 보낸다", "sources": ["S-coop_letter"]},
        {"id": "n2", "section": "next", "text": "리허설을 30분 늘린다"}],
        "venue_notes": [{"venue": "가상관 101호", "text": "뒤쪽 화면 안 보임"}]})
    assert (await api.client.post(api.url + "/finalize", json={})).status_code == 200
    r = await api.client.post("/api/events", json={**EVENT, "title": "2027 가상 AI 실습 공유회",
                                                    "starts_at": "2027-12-03T14:00:00+09:00",
                                                    "ends_at": "2027-12-03T16:30:00+09:00"})
    eid2 = r.json()["event"]["id"]
    url2 = f"/api/events/{eid2}/retro"
    v = (await api.client.get(url2 + "/carry")).json()
    assert v["from_event_id"] is None and v["items"] == []
    r = await api.client.put(url2 + "/carry", json={"from_event_id": eid2, "items": []})
    assert r.status_code == 422                                             # 같은 행사
    r = await api.client.put(url2 + "/carry", json={"from_event_id": "ev_nothere01", "items": []})
    assert r.status_code == 404
    r = await api.client.put(url2 + "/carry", json={"from_event_id": api.eid, "items": [
        {"from_event_id": api.eid, "item_id": "n2", "state": "해당 없음"}]})
    assert r.status_code == 200, r.text
    v = r.json()
    assert [(i["item_id"], i["state"]) for i in v["items"]] == [("n1", None), ("n2", "해당 없음")]
    assert v["venue_notes"][0]["text"] == "뒤쪽 화면 안 보임" and v["source"]["title"] == EVENT["title"]
    carry_file = json.loads((api.root / next(p.name for p in api.root.iterdir() if p.name.startswith("2027"))
                             / "outputs" / "retro" / "carry.json").read_text(encoding="utf-8"))
    assert "D-32" not in json.dumps(carry_file, ensure_ascii=False)          # 글을 복사하지 않음
    r = await api.client.put(url2 + "/carry", json={"from_event_id": api.eid, "items": [
        {"from_event_id": api.eid, "item_id": "zz", "state": "반영함"}]})
    assert r.status_code == 422
    r = await api.client.post(url2 + "/carry/n1/task", json={"offset_days": -32})
    assert r.status_code == 200, r.text
    n1 = next(i for i in r.json()["items"] if i["item_id"] == "n1")
    assert n1["state"] == "일정 업무로" and n1["task_key"].startswith("retro_carry_")
    sched = (await api.client.get(f"/api/events/{eid2}/schedule")).json()
    task = next(t for t in sched["tasks"] if t["key"] == n1["task_key"])
    assert task["title"] == "D-32에 협조 공문을 보낸다" and task["offset_days"] == -32 and task["custom"]
    await api.client.post(url2 + "/carry/n1/task", json={"offset_days": -32})      # 두 번 눌러도 하나
    sched = (await api.client.get(f"/api/events/{eid2}/schedule")).json()
    assert sum(1 for t in sched["tasks"] if t["key"] == n1["task_key"]) == 1
    offs = (await api.client.get(url2 + "/offset-suggestions")).json()
    s = next(x for x in offs["suggestions"] if x["task_key"] == "coop_letter")
    assert s["late_days"] == 4 and s["suggested_offset"] == -32 and not s["has_override"]
    await _patch(api, "coop_letter", {"offset_override": s["suggested_offset"]}, eid=eid2)
    sched = (await api.client.get(f"/api/events/{eid2}/schedule")).json()
    assert next(t for t in sched["tasks"] if t["key"] == "coop_letter")["offset_days"] == -32
    assert (await api.client.get(url2 + "/offset-suggestions")).json()["suggestions"] == []
    # 이어받은 행사의 회고 사실 카드 C1
    facts = (await api.client.get(url2)).json()["facts"]
    c1 = next(f for f in facts if f["id"] == "C1")
    assert c1["text"] == "지난 회고에서 바꾸기로 한 것 2개: 반영함 0, 일정 업무로 1, 해당 없음 1, 안 봄 0"
    # 출처 회고 폴더가 없어지면 '원본 없음'
    import shutil
    shutil.rmtree(api.folder)
    api.app.state.event_stores = {}
    v = (await api.client.get(url2 + "/carry")).json()
    assert v["missing"] and all(i["missing"] for i in v["items"])


def test_registry_declares_retro():
    m = registry.get("retro")
    assert m.screen == "retro" and m.handles_personal_data and m.uses_llm
    assert [t.key for t in m.schedule] == ["retro", "retro_finalize"]


def test_full_purge_removes_pasted_keeps_retro_and_attendance_card(folder):
    """개인정보 전체 삭제(결정 37): 붙여 넣은 의견(private/retro/)만 지워지고 회고 항목·출석 카드는 그대로(3-2-9·2-3)."""
    from app.privacy import purge
    e = ev()
    _roster(folder, e.id)
    before = fx.attendance_lines(folder)[0].text
    rs.save(e, folder, RetroSave(base_revision=0, items=[item("g1", "good", "접수 대기 없음")]), [], now=NOW)
    rs.save_pasted(e, folder, ["의자가 부족했다는 의견"], [])
    assert any(i.scope == purge.SCOPE_RETRO and i.files >= 1 for i in purge.items(folder))      # 따로 한 줄(6-3)
    assert not any(i.scope == purge.SCOPE_OTHER for i in purge.items(folder))
    purge.purge(folder, list(purge.ALL_SCOPES), now=NOW)
    assert not rs.pasted_path(folder).exists() and rs.record_path(folder).exists()
    assert rs.read_record(folder).items[0].text == "접수 대기 없음"
    assert fx.attendance_lines(folder)[0].text == before


# ============================================================================
# 검토 결함 고침(2026-11-18)
# ============================================================================

def test_offset_suggestion_uses_offset_the_source_actually_used():
    """출처 행사가 D-54로 앞당겨 쓰고도 5일 늦었으면 D-59를 제안한다(등록부 기본 D-40에서 빼지 않는다)."""
    from app.schedule.template import default_tasks
    e = ev()
    task = next(t for t in default_tasks(e) if t.key == "coop_letter")
    used = task.offset_days - 26
    line = RetroFactLine(id="S-coop_letter", card="schedule", task_key="coop_letter", late_days=5,
                         text=f"협조 공문 (D{used}, 가상): 기한 2025-11-01, 끝낸 날 2025-11-06 — 5일 늦음")
    assert fx.offset_of(line) == used
    src = _src(facts=[line])
    s = {x.task_key: x for x in cy.offset_suggestions(e, ScheduleFile(), src).suggestions}["coop_letter"]
    assert s.suggested_offset == used - 5
    sf = ScheduleFile(tasks={"coop_letter": TaskState(offset_override=used)})
    s2 = {x.task_key: x for x in cy.offset_suggestions(e, sf, src).suggestions}["coop_letter"]
    assert s2.suggested_offset == used - 5 and s2.current_offset == used
    sf3 = ScheduleFile(tasks={"coop_letter": TaskState(offset_override=used - 10)})   # 이미 더 앞당김 → 늦추라고 하지 않음
    assert "coop_letter" not in {x.task_key for x in cy.offset_suggestions(e, sf3, src).suggestions}


def _export_text(**kw) -> str:
    data = {"schema": "uouretro1", "kind": "공유회", "title": "2025 가상 공유회", "venue": "가상관 101호",
            "date": "2025-12-05", "items": [{"id": "n1", "section": "next", "text": "D-32에 협조 공문을 보낸다"}]}
    data.update(kw)
    return json.dumps(data, ensure_ascii=False)


@pytest.mark.parametrize("override", [
    {"items": [{"id": "n1", "section": "next", "text": "업체 담당 052-000-0000 미리 연락"}]},
    {"venue_notes": [{"text": "관리실 kim@example.com"}]},
    {"venue": "가상관 052-000-0000"},
    {"kind": "공유회 kim@example.com"},
])
def test_shared_folder_and_import_check_contacts_everywhere(tmp_path, override):
    cfg = tmp_path / "cfg"
    shared = tmp_path / "nas"
    shared.mkdir()
    text = _export_text(**override)
    with pytest.raises(rs.RetroError):
        tf.import_file(text.encode("utf-8"), cfg)
    (shared / "x.uouretro.json").write_text(text, encoding="utf-8")
    assert tf.library_sources(None, [str(shared)]) == []          # 가져오기에서 막히는 파일은 공유 폴더 후보도 아니다
    (shared / "ok.uouretro.json").write_text(_export_text(), encoding="utf-8")
    assert len(tf.library_sources(None, [str(shared)])) == 1


def test_budget_category_line_ids_are_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "_meta", lambda f, mid: None)
    a = {ln.text: ln.id for ln in fx.spend_lines(ev(), tmp_path) if ln.id.startswith("B-cat")}
    budget = {"items": [{"name": "강의", "unit_price": 100000, "quantity": 1, "category": "강사료"},
                        *EVENT["budget"]["items"]]}
    b = {ln.text: ln.id for ln in fx.spend_lines(ev(budget=budget), tmp_path) if ln.id.startswith("B-cat")}
    for text, lid in a.items():
        assert b[text] == lid                                     # 비목이 더해져도 같은 비목은 같은 id
    assert len(set(b.values())) == 3


def test_suggest_after_finalize_uses_snapshot_facts(folder, monkeypatch):
    e = ev()
    rs.save(e, folder, RetroSave(base_revision=0, items=[item("n1", "next", "D-1에 장비 확인")]), [], now=NOW)
    snap = [RetroFactLine(id="A1", card="attendance", text="출석 32명")]
    rs.finalize(e, folder, [], now=NOW, facts=snap)
    monkeypatch.setattr(sg.llm_router, "resolve", lambda settings, mid: COMPAT)
    live = [*snap, RetroFactLine(id="S-privacy_purge", card="schedule", task_key="privacy_purge", text="아직 미완료")]
    prep = sg.prepare(Settings(), e, folder, live, [])
    assert [f.id for f in prep.facts] == ["A1"] and "S-privacy_purge" not in prep.request.messages[0].content


def test_privacy_default_deadline_follows_offset_override():
    from datetime import timedelta as td
    from app.privacy import state as ps
    e = ev()
    base = ps.default_deadline(e, ScheduleFile())
    sf = ScheduleFile(tasks={"privacy_purge": TaskState(offset_override=7)})
    assert ps.default_deadline(e, sf) == e.start_date + td(days=7 + ps.PURGE_DAYS)
    assert base == e.start_date + td(days=ps._purge_task_offset() + ps.PURGE_DAYS)


async def test_api_view_carries_running_suggest_job(api):
    """화면을 떠났다 돌아와도 진행 중인 제안 작업에 붙을 수 있게 보기에 running_job이 온다."""
    gate = asyncio.Event()

    async def body(job):
        await gate.wait()
        return None
    v = api.app.state.jobs.submit(api.eid, "retro", body, provider=None, kind="retro", initial_state="drafting",
                                  step="회고 제안 대기")
    r = await api.client.get(api.url)
    assert r.status_code == 200 and r.json()["running_job"]["id"] == v.id
    gate.set()
    await asyncio.wait_for(api.app.state.jobs.drain(), 5)
    assert (await api.client.get(api.url)).json()["running_job"] is None
