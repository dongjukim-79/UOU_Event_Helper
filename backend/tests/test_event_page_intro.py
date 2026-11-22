"""행사 소개 페이지 소개글 검사·AI 초안(docs/event-page-design.md 4-2, E4) 시험.

- 검사: 행사명은 통과, 날짜·요일·시각·장소·금액·인원·전화·메일·이름(사전·발표자)·문의처 형태는 오류, 길이 상한,
  한 줄 요약, 식순(날짜는 주의, 이름은 공개 꺼짐일 때만 오류).
- `find_fact_leaks` 종류 거르개: 거르개 없는 기존 호출 결과는 그대로.
- 초안: 가짜 공급자(router.make_provider 바꿔치기)로 요청 내용(이름·연락처·예산·시각 없음, 계획서 발췌 있음)과
  결과 검사(DraftResult.findings)를 본다. 실제 AI·외부 접속 없음. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.attendee import event_page_intro as I
from app.contracts import EventPageInputs, PrivateNames, Settings
from app.docs import store as ds
from app.events.schema import Event
from app.llm import router
from app.llm.base import GenRequest, GenResult, ProviderConfig
from app.promo import values as pv

KST = timezone(timedelta(hours=9))


def make_event(**kw) -> Event:
    base = dict(id="e_virtual01", title="가상01 업무 활용 사례 공유회", kind="공유회",
                purpose="가상 업무 사례를 나눈다", summary="2026. 12. 10. 가상관에서 사례를 나눕니다. 문의 052-000-0000",
                created_at=datetime(2026, 11, 1, tzinfo=KST), updated_at=datetime(2026, 11, 1, tzinfo=KST),
                starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
                venue={"name": "가상관 101호"}, organizer={"department": "가상지원팀", "co_hosts": ["가상협력단"]},
                audience={"description": "가상 교직원", "capacity": 80},
                budget={"items": [{"name": "다과", "unit_price": 777777, "quantity": 1}]},
                program=[{"start": "14:00", "end": "14:10", "title": "개회", "section": "1부"},
                         {"start": "14:10", "end": "14:40", "title": "사례 발표", "owner": "가상일",
                          "affiliation": "가상학과", "topic": "가상 업무 자동화", "note": "마이크 둘"}])
    base.update(kw)
    return Event.model_validate(base)


def write_names(folder, **kw) -> None:
    ds.names_path(folder).parent.mkdir(parents=True, exist_ok=True)
    ds.names_path(folder).write_text(PrivateNames(**kw).model_dump_json(), encoding="utf-8")


def kinds(findings, level="오류"):
    return {f.kind for f in findings if f.level == level}


# ---- 검사 ----------------------------------------------------------------------------

def test_event_title_passes_and_clean_text_has_no_findings(tmp_path):
    ev = make_event()
    text = ("가상01 업무 활용 사례 공유회는 부서마다 쓰는 업무 도구를 서로 소개하는 자리입니다.\n\n"
            "가상학과의 자동화 사례를 듣고 함께 이야기합니다.")
    assert I.check(ev, tmp_path, text) == []


@pytest.mark.parametrize("line, kind", [
    ("12월 10일에 만납니다.", "날짜 섞임"),
    ("2026. 12. 10.에 엽니다.", "날짜 섞임"),
    ("목요일에 엽니다.", "요일 섞임"),
    ("14:00에 시작합니다.", "시각 섞임"),
    ("오후 2시에 시작합니다.", "시각 섞임"),
    ("가상관 101호에서 열립니다.", "장소 섞임"),
    ("참가비 10,000원입니다.", "금액 섞임"),
    ("참가비는 1만 원입니다.", "금액 섞임"),
    ("80명까지 받습니다.", "인원 섞임"),
    ("선착순으로 받습니다.", "인원 섞임"),
    ("052-000-0000으로 문의하세요.", "연락처 섞임"),
    ("virtual@example.com으로 문의하세요.", "연락처 섞임"),
])
def test_fact_leaks_are_errors(tmp_path, line, kind):
    fs = I.check(make_event(), tmp_path, "첫 줄은 괜찮습니다.\n" + line)
    errs = [f for f in fs if f.level == "오류"]
    assert errs and kind in {f.kind for f in errs}
    assert all(f.line == 2 for f in errs)                     # 걸린 줄을 짚는다


def test_names_from_dictionary_and_owner_are_errors_and_masked(tmp_path):
    ev = make_event()
    write_names(tmp_path, guests={"1": "가상총"}, mc="가상사", mask=["가상비밀"])
    for who in ("가상일", "가상총", "가상사", "가상 비밀"):     # 발표자·내빈·사회자·사전(띄어 쓴 형도)
        fs = I.check(ev, tmp_path, f"이번에는 {who} 님이 이야기합니다.")
        names = [f for f in fs if f.kind == "이름"]
        assert names and names[0].level == "오류"
        assert who.replace(" ", "") not in names[0].excerpt.replace(" ", "") and "○○" in names[0].excerpt
        assert "가상총" not in names[0].message and "가상비밀" not in names[0].message
    # 공동주관은 기관 이름이라 이름 검사에서 뺀다
    assert I.check(ev, tmp_path, "가상협력단과 함께 엽니다.") == []


def test_broken_names_file_warns_and_still_checks_owner(tmp_path):
    ds.names_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    ds.names_path(tmp_path).write_text("{깨짐", encoding="utf-8")
    fs = I.check(make_event(), tmp_path, "가상일 님이 발표합니다.")
    assert any(f.level == "주의" and f.kind == "이름" for f in fs)
    assert any(f.level == "오류" and f.kind == "이름" for f in fs)


def test_contact_forms_raised_to_error(tmp_path):
    fs = I.check(make_event(), tmp_path, "문의는 010-1111-2222 또는 virtual@" + "gmail.com")
    contact = [f for f in fs if f.kind == "문의처"]
    assert len(contact) == 2 and all(f.level == "오류" for f in contact)


def test_leak_kind_names_are_plain_words(tmp_path):
    """검사 판 이름표는 사람이 읽는 말 — '표식'(개발 말)이 아니라 무엇이 섞였는지(날짜·시각·장소·연락처 섞임)."""
    fs = I.check(make_event(), tmp_path, "12월 10일 14:00 가상관 101호, 문의 052-000-0000")
    ks = kinds(fs)
    assert {"날짜 섞임", "시각 섞임", "장소 섞임", "연락처 섞임"} <= ks and "표식" not in ks


def test_every_leak_kind_has_plain_label():
    """사실 섞임 종류 전부(행사명 포함)가 '…섞임' 이름표를 갖고, 그 이름이 FindingKind 안에 있으며 화면(api.ts)과 같다."""
    import typing
    from pathlib import Path
    from app.contracts import FindingKind
    allowed = set(typing.get_args(FindingKind))
    api_ts = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    for k in [*pv.LEAK_KINDS, "금액", "인원"]:
        label = I._FINDING_KIND[k]
        assert label.endswith("섞임") and label in allowed and f"'{label}'" in api_ts
    assert I._FINDING_KIND_OTHER in allowed and I._FINDING_KIND_OTHER != "표식"


def test_length_limits(tmp_path):
    ev = make_event()
    assert "문자 길이" in kinds(I.check(ev, tmp_path, "가" * 1201))
    assert "문자 길이" not in kinds(I.check(ev, tmp_path, "가" * 1200))
    assert "문자 길이" in kinds(I.check(ev, tmp_path, "가" * 81, kind="headline"))
    assert I.check(ev, tmp_path, "가상 업무 도구를 나누는 자리", kind="headline") == []
    assert "날짜 섞임" in kinds(I.check(ev, tmp_path, "12월 10일 사례 공유", kind="headline"))
    with pytest.raises(ValueError):
        I.check(ev, tmp_path, "x", kind="nope")  # type: ignore[arg-type]


def test_program_kind_dates_warn_names_error_only_when_hidden(tmp_path):
    ev = make_event()
    write_names(tmp_path, guests={"1": "가상총"})
    fs = I.check(ev, tmp_path, "12월 10일 개회", kind="program", show_names=False)
    assert kinds(fs) == set() and "날짜 섞임" in kinds(fs, "주의")
    fs = I.check(ev, tmp_path, "환영사 — 가상총 총장", kind="program", show_names=False)
    assert "이름" in kinds(fs)
    fs = I.check(ev, tmp_path, "환영사 — 가상총 총장", kind="program", show_names=True)
    assert "이름" not in kinds(fs) and "이름" in kinds(fs, "주의")
    assert "연락처 섞임" in kinds(I.check(ev, tmp_path, "문의 052-000-0000", kind="program", show_names=True))


def test_program_kind_reads_show_names_from_inputs(tmp_path):
    from app.attendee import pages
    ev = make_event(program=[{"start": "14:00", "title": "축사 가상일", "owner": "가상일"}])
    assert "이름" in kinds(I.program_findings(ev, tmp_path))
    pages.write_inputs(tmp_path, "event_page", EventPageInputs(show_speaker_names=True))      # 동의 없음 → 꺼짐
    assert "이름" in kinds(I.program_findings(ev, tmp_path))
    pages.write_inputs(tmp_path, "event_page", EventPageInputs(show_speaker_names=True,
                                                               speaker_consent_at=datetime(2026, 11, 2, tzinfo=KST)))
    fs = I.program_findings(ev, tmp_path)
    assert "이름" not in kinds(fs) and fs[0].line == 1 and fs[0].message.startswith("식순 1번째 줄")


def test_find_fact_leaks_filter_keeps_default_behaviour():
    ev = make_event()
    texts = [("a", "가상01 업무 활용 사례 공유회 12월 10일 가상관 101호 14:00 052-000-0000 x@example.com 목요일")]
    full = pv.find_fact_leaks(texts, ev)
    assert {k for _, k in full.items} == {"날짜", "요일", "시각", "전화", "메일", "장소", "행사명"}
    assert pv.find_fact_leaks(texts, ev, kinds=None).items == full.items
    only = pv.find_fact_leaks(texts, ev, kinds=I.INTRO_LEAK_KINDS)
    assert "행사명" not in {k for _, k in only.items} and len(only.items) == len(full.items) - 1
    assert pv.find_fact_leaks(texts, ev, kinds=("장소",)).items == [("a", "장소")]


def test_headline_suggestion_and_source_hash():
    ev = make_event(summary="가상 업무 도구를 서로 소개합니다. 둘째 문장.")
    assert I.headline_suggestion(ev) == "가상 업무 도구를 서로 소개합니다"
    h = I.source_hash(ev)
    assert h == I.source_hash(ev.model_copy(update={"starts_at": ev.starts_at + timedelta(days=1)}))
    assert h != I.source_hash(ev.model_copy(update={"purpose": "다른 목적"}))


# ---- 초안 ----------------------------------------------------------------------------

class FakeProvider:
    def __init__(self, config, answer):
        self.config, self.answer, self.seen = config, answer, []

    async def generate(self, r: GenRequest) -> GenResult:
        self.seen.append(r)
        return GenResult(text=self.answer, model="fake")

    async def check(self):
        raise AssertionError


@pytest.fixture
def fake(monkeypatch):
    state: dict = {"answer": "", "made": []}

    def _make(config, secret):
        p = FakeProvider(config, state["answer"])
        state["made"].append(p)
        return p

    monkeypatch.setattr(router, "make_provider", _make)
    return state


SETTINGS = Settings(providers=[ProviderConfig(id="fake", kind="openai_compat", base_url="http://127.0.0.1:9/v1")],
                    default_provider="fake")


def write_plan(folder, text: str) -> None:
    p = ds.part_path(folder, "plan")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


async def test_draft_request_has_facts_without_names_contacts_budget(tmp_path, fake):
    ev = make_event()
    write_names(tmp_path, guests={"1": "가상총"}, mask=["가상비밀"])
    write_plan(tmp_path, "# 계획(안)\n\n## 1. 개요\n- 가상\n\n## 추진 배경 및 목적\n"
                         "- 부서마다 업무 도구가 달라 가상총 처장이 나눔을 제안함\n- 〔표:예산〕\n\n## 기대 효과\n- 비밀효과\n")
    fake["answer"] = "```\n가상01 업무 활용 사례 공유회에 초대합니다.\n\n\n\n함께 나눕니다.\n```"
    res = await I.draft(ev, tmp_path, SETTINGS, secret_getter=lambda pid: None)
    assert isinstance(res, str) and isinstance(res, I.DraftResult)
    assert res == "가상01 업무 활용 사례 공유회에 초대합니다.\n\n함께 나눕니다." and res.text == str(res)
    assert res.findings == [] and res.provider_id == "fake"
    req = fake["made"][0].seen[0]
    assert req.module_id == "event_page" and "참석 예정자" in req.system and "600자" in req.system
    user = req.messages[0].content
    assert "가상01 업무 활용 사례 공유회" in user and "가상 업무 자동화" in user and "가상학과" in user
    assert "부서마다 업무 도구가 달라" in user                  # 계획서 '추진 배경 및 목적' 절
    assert "비밀효과" not in user and "〔표:" not in user          # 다른 절·표식은 빼고
    for secret in ("가상일", "가상총", "052-000-0000", "777777", "마이크", "14:00"):
        assert secret not in user


async def test_draft_findings_flag_leaks(tmp_path, fake):
    fake["answer"] = "12월 10일 가상관 101호에서 가상일 님이 발표합니다. 참가비 5,000원."
    res = await I.draft(make_event(), tmp_path, SETTINGS, secret_getter=lambda pid: None)
    assert I.has_errors(res.findings)
    assert {"날짜 섞임", "장소 섞임", "이름", "금액 섞임"} <= kinds(res.findings)


def test_clean_draft_trims():
    assert I.clean_draft('"## 제목\n본문입니다."') == "본문입니다."
    assert len(I.clean_draft("가" * 5000)) == I.DRAFT_MAX


def test_free_text_findings_fields_and_rules():
    """#0: 공개 자유 글 칸 — 이름은 단순 포함·공개 꺼짐일 때만 오류, 휴대전화·개인 메일은 늘 오류, 사실 섞임은 안 봄."""
    ev = make_event()
    inp = EventPageInputs(fee="2만 원, 문의 010-1111-2222", status_note="가상내빈 사정으로 연기",
                          directions={"transit": "12월 10일 셔틀", "bring": "개인 메일 a@" + "naver.com"})
    fs = I.free_text_findings(ev, None, inp, names=["가상내빈"], show_names=False)
    msgs = [f.message for f in fs]
    assert all(f.level == "오류" for f in fs)
    assert any(m.startswith("비용 · 문의처가 휴대전화") for m in msgs)
    assert any(m.startswith("상태 한 줄 · 이름 사전의 이름") for m in msgs)
    assert any(m.startswith("찾아오는 길 준비물 · 문의처가 개인 메일") for m in msgs)
    assert not any(m.startswith("찾아오는 길 대중교통") for m in msgs)           # 날짜·금액 섞임은 보지 않는다
    on = I.free_text_findings(ev, None, inp, names=["가상내빈"], show_names=True)
    assert not any(f.kind == "이름" for f in on) and any(m.message.startswith("비용 · ") for m in on)
