"""지침 조립기(D) 시험 — 자리표시자 엄격 치환, 덧붙임 순서, 가림 뒤 값, 날짜 이스케이프 지시 없음, 6종 조립."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.contracts import (
    Attachment, Award, BundleOptions, CoopLetterInputs, CoopRequest, Guest, McInfo, PlanInputs, PressInputs,
    PressResult, ScenarioInputs, VenueInputs,
)
from app.events.schema import Audience, Budget, BudgetItem, Event, Organizer, ProgramItem, Venue
from app.modules import registry
from app.prompting import (
    STAGES, MissingPlaceholderError, PromptError, assemble, build_values, markers_in, render, required_values,
    select_sections,
)
from app.prompting.template import PROMPTS_DIR, read_prompt, select_sections as pick_sections

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 1, 5, 9, 0, tzinfo=KST)
DOC_MODULES = ["plan", "budget_table", "coop_letter", "venue", "scenario", "press"]
VENUE_EXTRA = {"venue_submit_to": "시설관리팀", "venue_deadline": date(2026, 3, 12), "venue_via": "총무처장"}


def make_event(kind: str = "공유회", **kw) -> Event:
    """지어낸 예시 행사."""
    data = dict(
        id="ev1", title="2026 수업혁신 사례 공유회", kind=kind,
        purpose="교원 간 수업 혁신 사례를 나눔", summary="우수 사례 발표와 토론",
        starts_at=datetime(2026, 3, 19, 14, 0, tzinfo=KST), ends_at=datetime(2026, 3, 19, 16, 30, tzinfo=KST),
        venue=Venue(name="가상관 세미나실", kind="회의실"),
        audience=Audience(description="교내 교원", capacity=40),
        organizer=Organizer(department="가상교육센터", co_hosts=["가상사업단"]),
        program=[
            ProgramItem(start="14:00", end="14:10", title="개회", owner="김가상"),
            ProgramItem(start="14:10", end="15:00", title="사례 발표", affiliation="가상학과", topic="토론 수업"),
        ],
        budget=Budget(source="교내 예산", items=[BudgetItem(name="다과", unit_price=5000, quantity=40, unit="명")]),
        created_at=NOW, updated_at=NOW,
    )
    data.update(kw)
    return Event(**data)


def sample_inputs(module_id: str):
    return {
        "plan": PlanInputs(attachments=[Attachment(name="예산 산출내역서")], extra_sections=["고려사항"],
                           awards=[Award(name="대상", teams=1, prize=300000)]),
        "coop_letter": CoopLetterInputs(approval_ref="가상센터-12(2026. 2. 10.)",
                                        requests=[CoopRequest(department="시설관리팀", request="의자 40개")],
                                        reply_due=date(2026, 3, 5), reply_method="전자우편"),
        "venue": VenueInputs(equipment=[CoopRequest(department="시설관리팀", request="빔프로젝터")]),
        "scenario": ScenarioInputs(national_ceremony="약식", mc=McInfo(affiliation="가상센터", position="팀장"),
                                   guests=[Guest(no=1, affiliation="가상대학교", position="총장",
                                                 group="외부 내빈", rank=1, role="축사")]),
        "press": PressInputs(release_date=date(2026, 3, 16)),
        "budget_table": None,
    }[module_id]


def draft_for(module_id: str, event: Event | None = None, **kw):
    ev = event or make_event()
    inp = sample_inputs(module_id)
    extra = VENUE_EXTRA if module_id == "venue" else None
    stage = "suggest" if module_id == "budget_table" else "draft"
    # 내부 공급자 기준(external=False) — 외부 공급자의 시나리오 소속 표식은 test_scenario_affiliation.py(질문 6)
    values = build_values(module_id, ev, inp, extra=extra, milestones=[(date(2026, 2, 6), "내부결재 상신")],
                          external=False)
    sections = select_sections(module_id, ev, inp)
    return assemble(module_id, stage, values, sections=sections, **kw), values, sections


# ---- 자리표시자 엄격 치환 -------------------------------------------------------

def test_missing_placeholder_raises_not_blank():
    with pytest.raises(MissingPlaceholderError) as ei:
        render("행사 {{title}} / {{venue_name}}", {"title": "가"})
    assert ei.value.names == ["venue_name"]


def test_none_value_counts_as_missing():
    with pytest.raises(MissingPlaceholderError):
        render("{{title}}", {"title": None})


def test_empty_string_is_an_explicit_value():
    assert render("[{{x}}]", {"x": ""}) == "[]"


def test_malformed_braces_raise():
    with pytest.raises(PromptError):
        render("{{ 행사명 }}", {})
    with pytest.raises(PromptError):
        render("{{title}", {"title": "가"})


def test_values_are_not_rendered_twice():
    # 값 안의 {{…}}는 다시 치환하지 않는다(사용자 문자열 보호)
    assert render("{{a}}", {"a": "{{b}}", "b": "X"}) == "{{b}}"


def test_unused_values_are_allowed():
    assert render("{{a}}", {"a": "1", "b": "2"}) == "1"


def test_bad_value_type_raises():
    with pytest.raises(PromptError):
        render("{{a}}", {"a": True})
    with pytest.raises(PromptError):
        render("{{a}}", {"a": ["x"]})


def test_assemble_stops_when_module_value_missing():
    values = build_values("plan", make_event(), sample_inputs("plan"))
    del values["attachment_lines"]
    with pytest.raises(MissingPlaceholderError) as ei:
        assemble("plan", "draft", values, sections={"attachments", "kind:공유회", "no_end_mark"})
    assert "attachment_lines" in ei.value.names


def test_review_requires_draft_value():
    values = build_values("plan", make_event(), sample_inputs("plan"))
    with pytest.raises(MissingPlaceholderError):
        assemble("plan", "review", values)


# ---- 6종 모두 조립 --------------------------------------------------------------

@pytest.mark.parametrize("module_id", DOC_MODULES)
def test_every_module_assembles_draft(module_id):
    p, values, sections = draft_for(module_id)
    assert p.system and p.user
    assert "{{" not in p.system and "{{" not in p.user
    assert "2026 수업혁신 사례 공유회" in p.user
    names = set(required_values(module_id, p.stage, sections))
    assert names <= set(values)


@pytest.mark.parametrize("module_id", ["plan", "coop_letter", "press"])
def test_review_and_rewrite_assemble(module_id):
    _, values, sections = draft_for(module_id)
    draft = "# 원고\n본문"
    r = assemble(module_id, "review", {**values, "draft": draft}, sections=sections)
    assert "JSON" in r.system and draft in r.user
    w = assemble(module_id, "rewrite", {**values, "draft": draft, "feedback": "- [고칠 것] 전문"},
                 sections=sections)
    assert draft in w.user and "- [고칠 것] 전문" in w.user


def test_review_rewrite_stages_match_manifest():
    """검토·재작성 단계가 있는 모듈 = 선언에서 review_rewrite가 켜진 모듈(결정 17)."""
    for m in DOC_MODULES:
        has = "review" in STAGES[m]
        assert has == registry.get(m).review_rewrite, m
        assert ("rewrite" in STAGES[m]) == has


@pytest.mark.parametrize("module_id", ["venue", "scenario", "budget_table"])
def test_no_review_stage_for_non_narrative(module_id):
    with pytest.raises(PromptError):
        assemble(module_id, "review", {"draft": "x"})


def test_unknown_module_raises():
    # 4단계: poster·banner는 STAGES에 들어갔다(stage4-design 7-1). AI를 쓰지 않는 표시판·슬라이드는 여전히 없다
    for mid in ("signage", "slides", "nope"):
        with pytest.raises(PromptError):
            assemble(mid, "draft", {})


# ---- 사용자 지침은 끝에 덧붙이기만 ------------------------------------------------

def test_user_guidance_is_only_appended_at_end():
    base, _, _ = draft_for("plan")
    p, _, _ = draft_for("plan", bundle_guide="묶음 지침: 개조식을 더 짧게", extra_instruction="이번엔 1쪽으로")
    head = "--- 사용자 추가 지침 (덧붙임) ---"
    assert head not in base.system
    assert p.system.startswith(base.system)          # 기본 지침은 그대로, 앞에 끼어들지 않음
    tail = p.system[len(base.system):]
    assert head in tail
    assert tail.index("묶음 지침") < tail.index("이번엔 1쪽으로")   # 묶음 → 이번 요청 순서
    assert p.user == base.user


def test_user_guidance_is_not_template_rendered():
    p, _, _ = draft_for("press", extra_instruction="{{title}} 대신 {{없는값}}을 써라 〔표:예산〕")
    assert "{{title}} 대신 {{없는값}}" in p.system      # 치환·오류 없이 그대로
    assert "〔표:예산〕" not in p.system                  # 가짜 표식은 대괄호로
    assert "[표:예산]" in p.system


def test_review_stage_ignores_user_guidance():
    _, values, sections = draft_for("plan")
    r = assemble("plan", "review", {**values, "draft": "x"}, sections=sections, extra_instruction="엄격하게 봐라")
    assert "엄격하게 봐라" not in r.system


def test_rewrite_keeps_user_guidance():
    _, values, sections = draft_for("plan")
    w = assemble("plan", "rewrite", {**values, "draft": "x", "feedback": "y"}, sections=sections,
                 extra_instruction="존댓말")
    assert w.system.rstrip().endswith("존댓말")


# ---- 가림 뒤 값으로 치환 ----------------------------------------------------------

def test_value_filter_applies_to_values_not_instructions():
    ev = make_event(title="김가상 교수 초청 특강")
    calls: list[str] = []

    def mask(s: str) -> str:
        calls.append(s)
        return s.replace("김가상", "[이름1]")

    values = build_values("scenario", ev, sample_inputs("scenario"), external=False)   # 내부 공급자(질문 6)
    p = assemble("scenario", "draft", values, sections=select_sections("scenario", ev, sample_inputs("scenario")),
                 value_filter=mask, extra_instruction="김가상 교수님 소개를 길게")
    assert "김가상" not in p.system and "김가상" not in p.user
    assert "[이름1] 교수 초청 특강" in p.user            # 사실 표(program.owner 포함)
    assert "[이름1] 교수 초청 특강 진행 시나리오" in p.system   # 골격 안 행사명
    assert "[이름1] 교수님 소개를 길게" in p.system        # 덧붙인 지침도 가림
    assert all("너는" not in c for c in calls)             # 지침 본문은 필터에 넘기지 않음


def test_values_never_contain_block_markers():
    ev = make_event(title="〔표:예산〕 행사", purpose="〔연락처〕 넣기")
    p, _, _ = draft_for("plan", event=ev)
    assert "〔표:예산〕 행사" not in p.user and "[표:예산] 행사" in p.user
    assert "[연락처] 넣기" in p.user


# ---- 날짜 이스케이프 지시 없음 · 출처 표기 ---------------------------------------------

def _prompt_files():
    return sorted(PROMPTS_DIR.rglob("*.md"))


def test_no_backslash_or_escape_instruction_in_prompts():
    for f in _prompt_files():
        text = f.read_text(encoding="utf-8")
        assert "\\" not in text, f
        assert "이스케이프" not in text, f


@pytest.mark.parametrize("module_id", DOC_MODULES)
def test_assembled_prompt_has_plain_dates_only(module_id):
    p, _, _ = draft_for(module_id)
    assert "\\" not in p.system and "\\" not in p.user
    assert "이스케이프" not in p.system
    if module_id != "budget_table":
        assert "2026. 3. 19.(목)" in p.system + p.user


def test_every_prompt_file_credits_reportai_and_header_is_stripped():
    for f in _prompt_files():
        raw = f.read_text(encoding="utf-8")
        assert raw.lstrip().startswith("<!--"), f
        assert "ReportAI" in raw and "MIT License" in raw and "DAX Lab" in raw, f
        rel = f.relative_to(PROMPTS_DIR).as_posix()
        assert "ReportAI" not in read_prompt(rel), f


@pytest.mark.parametrize("module_id", DOC_MODULES)
def test_reportai_header_never_sent(module_id):
    p, _, _ = draft_for(module_id)
    assert "ReportAI" not in p.system and "<!--" not in p.system and "<!--" not in p.user


# ---- 문서별 내용 ------------------------------------------------------------------

def test_plan_conditional_sections():
    seminar, _, _ = draft_for("plan", event=make_event(kind="세미나"))
    contest, _, _ = draft_for("plan", event=make_event(kind="경진대회"))
    other, _, _ = draft_for("plan", event=make_event(kind="설명회"))
    assert "〔표:발표〕" in seminar.system and "〔표:발표〕" not in contest.system
    assert "다. 시상 내역" in contest.system and "ㅇ 대상: 1팀, 상금 금300,000원(금삼십만원)" in contest.system
    assert "〔표:발표〕" not in other.system and "시상 내역" not in other.system
    assert "## 추진 시 고려사항" in other.system and "## 기대 효과" not in other.system
    assert "붙임  예산 산출내역서 1부." in other.system
    assert "〔기안 전문〕" in other.system


def test_plan_end_mark_follows_bundle_option():
    ev = make_event()
    inp = sample_inputs("plan")
    off = select_sections("plan", ev, inp)
    on = select_sections("plan", ev, inp, options=BundleOptions(require_end_mark={"plan": True}))
    assert "no_end_mark" in off and "end_mark" in on
    v_on = build_values("plan", ev, inp, options=BundleOptions(require_end_mark={"plan": True}))
    assert v_on["attachment_lines"].endswith("1부.  끝.")
    assert not build_values("plan", ev, inp)["attachment_lines"].endswith("끝.")


def test_coop_letter_fixed_lines_and_conventions():
    p, values, _ = draft_for("coop_letter")
    s = p.system
    assert "수신  시설관리팀" in s
    assert '1. 관련: 가상센터-12(2026. 2. 10.), "2026 수업혁신 사례 공유회 계획(안)"' in s
    assert "3. 회신: 2026. 3. 5.(목)까지 전자우편 〔연락처〕" in s
    assert "붙임  1. 부서별 업무 협조 요청 내용 1부." in s
    assert s.count("끝.") >= 1 and "계획(안) 1부.  끝." in s
    assert "〔표:협조〕" in s
    # 공문 관행: 상투구 금지, 공동주관을 주최로 바꾸지 않기
    assert "무궁한 발전" in s and "쓰지 않는다" in s
    assert "공동주관을 주최로 바꾸지 않는다" in s
    assert "| 공동주관 | 가상사업단 |" in p.user


def test_coop_letter_reads_venue_equipment_and_flags_missing_ref():
    ev = make_event()
    inp = CoopLetterInputs()
    related = {"venue": VenueInputs(equipment=[CoopRequest(department="시설관리팀", request="마이크 2개")])}
    secs = select_sections("coop_letter", ev, inp, related_inputs=related)
    assert "coop_table" in secs
    v = build_values("coop_letter", ev, inp, related_inputs=related)
    assert "[확인 필요: 관련 내부결재 번호(날짜)]" in v["approval_line"]
    assert "마이크 2개" in v["facts"]
    assert v["recipient"] == "시설관리팀"
    none = select_sections("coop_letter", ev, inp)
    assert "no_coop_table" in none
    v2 = build_values("coop_letter", ev, inp)
    assert v2["attachment_lines"] == "붙임  2026 수업혁신 사례 공유회 계획(안) 1부.  끝."
    assert v2["recipient"] == "[확인 필요: 수신 부서]"


def test_coop_letter_many_recipients():
    v = build_values("coop_letter", make_event(), CoopLetterInputs(recipients=["가팀", "나팀"]))
    assert v["recipient"] == "수신자 참조"


def test_venue_requires_rule_values():
    with pytest.raises(PromptError):
        build_values("venue", make_event(), VenueInputs())
    p, _, _ = draft_for("venue")
    assert "수신  시설관리팀" in p.system
    assert "| 신청 기한 | 2026. 3. 12.(목) |" in p.user
    assert "〔표:장소〕" in p.system and "〔표:협조〕" in p.system


def test_venue_setup_teardown_time():
    v = build_values("venue", make_event(), VenueInputs(setup_from="13:00", teardown_to="17:30"), extra=VENUE_EXTRA)
    assert v["use_datetime_text"] == "2026. 3. 19.(목) 13:00~17:30(설치·철수 포함)"


def test_scenario_sends_guest_positions_not_names():
    p, _, sections = draft_for("scenario")
    assert "ceremony:약식" in sections and "guests" in sections
    assert "| 내빈:1 | 가상대학교 | 총장 | 외부 내빈 | 1 | 축사 |" in p.user
    assert "국민의례(약식)" in p.system and "국민의례(정식)" not in p.system
    assert "〔내빈:번호〕" in p.system and "〔사회자〕" in p.system
    assert "| 시간대 | 오후 |" in p.user
    assert "가상센터 팀장" in p.user


def test_scenario_without_guests_forbids_inventing():
    ev = make_event()
    inp = ScenarioInputs()
    p = assemble("scenario", "draft", build_values("scenario", ev, inp),
                 sections=select_sections("scenario", ev, inp))
    assert "내빈 목록이 없다" in p.system


def test_press_pre_and_post_modes():
    p, _, _ = draft_for("press")
    assert "보도자료  가상교육센터 / 배포일 2026. 3. 16.(월)" in p.system
    assert "사전 예고형이다" in p.system and "사후 결과형이다" not in p.system
    assert "[확인 필요: 인용문]" in p.system
    with pytest.raises(PromptError):
        build_values("press", make_event(), PressInputs(mode="사후"))
    post = PressInputs(mode="사후", actual_attendance=37, results=[PressResult(text="우수 사례 3건 선정")])
    v = build_values("press", make_event(), post)
    assert "| 실제 참석 인원 | 37명 |" in v["facts"] and "우수 사례 3건 선정" in v["facts"]
    assert "mode:사후" in select_sections("press", make_event(), post)


def test_budget_suggest_uses_limits_only_as_facts():
    ev = make_event()
    v = build_values("budget_table", ev, options=BundleOptions(unit_limits={"다과비": 10000}))
    assert "| 다과비 | 10,000원 |" in v["facts"]
    p = assemble("budget_table", "suggest", v)
    assert "새로 만들지 않는다" in p.system and "[확인 필요]" in p.system
    v2 = build_values("budget_table", ev)
    assert "모든 항목의 단가는 0과 [확인 필요]" in v2["facts"]


def test_extra_overrides_and_date_formatting():
    v = build_values("plan", make_event(), extra={"title": "다른 이름", "due": date(2026, 3, 1)})
    assert v["title"] == "다른 이름" and v["due"] == "2026. 3. 1.(일)"


def test_dict_inputs_are_accepted():
    v = build_values("coop_letter", make_event(), {"recipients": ["가팀"]})
    assert v["recipient"] == "가팀"


def test_overnight_and_morning_time_of_day():
    ev = make_event(starts_at=datetime(2026, 3, 19, 10, 0, tzinfo=KST), ends_at=datetime(2026, 3, 19, 13, 0, tzinfo=KST))
    v = build_values("plan", ev)
    assert "| 시간대 | 오전~오후 |" in v["facts"]
    ev2 = make_event(ends_at=datetime(2026, 3, 20, 12, 0, tzinfo=KST))
    assert build_values("plan", ev2)["datetime_text"] == "2026. 3. 19.(목) 14:00 ~ 2026. 3. 20.(금) 12:00"


def test_fact_table_escapes_pipes_and_newlines():
    ev = make_event(purpose="가|나\n다")
    assert "| 목적 | 가/나 다 |" in build_values("plan", ev)["facts"]


def test_draft_markers_come_only_from_skeleton():
    """조립된 초안 지침의 골격 부분 표식 = 기본 골격 표식(값에서 새 표식이 생기지 않음)."""
    p, _, sections = draft_for("plan")
    from app.prompting import required_markers
    for m in required_markers("plan", set(sections)):
        assert m in p.system
    assert set(markers_in(p.user)) == set()


def test_section_selection_or_keys():
    text = "a\n<!-- section: x | y -->\nb\n<!-- section: z -->\nc\n<!-- /section -->\nd"
    assert pick_sections(text, {"y"}) == "a\nb\nd"
    assert pick_sections(text, {"z"}) == "a\nc\nd"
    assert pick_sections(text, set()) == "a\nd"


# ---- 검토·재작성 원고의 표식 보존 ---------------------------------------------------

MARKED_DRAFT = "# 원고\n\n## 1. 행사 개요\n〔표:개요〕\n\n3. 회신: 기한까지 〔연락처〕\n〔내빈:1〕 축사\n"


@pytest.mark.parametrize("module_id", ["plan", "coop_letter", "press"])
@pytest.mark.parametrize("stage", ["review", "rewrite"])
def test_review_rewrite_keep_draft_markers(module_id, stage):
    """원고 속 진짜 표식은 [표:개요]로 바뀌지 않고 그대로 AI에게 간다(재작성본에서 표식이 사라지지 않게)."""
    _, values, sections = draft_for(module_id)
    vals = {**values, "draft": MARKED_DRAFT, "feedback": "- [고칠 것] 〔표:가짜〕 자리"}
    p = assemble(module_id, stage, vals, sections=sections)
    from app.prompting import markers_in
    assert {"〔표:개요〕", "〔연락처〕", "〔내빈:1〕"} <= set(markers_in(p.user))
    assert "[표:개요]" not in p.user
    if stage == "rewrite":
        # 고칠 점(지적 문장)의 괄호는 여전히 바꾼다 — 가짜 표식이 새지 않게
        assert "〔표:가짜〕" not in p.user and "[표:가짜]" in p.user


def test_review_draft_still_filtered():
    _, values, sections = draft_for("plan")
    p = assemble("plan", "review", {**values, "draft": "비밀값 〔표:개요〕"}, sections=sections,
                 value_filter=lambda s: s.replace("비밀값", "[가림]"))
    assert "비밀값" not in p.user and "[가림] 〔표:개요〕" in p.user


# ---- 계획서 행정사항 날짜는 코드가 만든다(3-1) -------------------------------------------

def test_plan_schedule_dates_are_code_lines():
    p, values, _ = draft_for("plan")
    assert values["schedule_lines"] == "ㅇ 2026. 2. 6.(금): <할 일: 내부결재 상신>"
    assert "ㅇ 2026. 2. 6.(금): <할 일: 내부결재 상신>" in p.system
    no_ms = build_values("plan", make_event(), sample_inputs("plan"))
    assert no_ms["schedule_lines"] == "ㅇ [확인 필요: 추진 일정]"
