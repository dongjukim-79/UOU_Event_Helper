"""종단 확인(2026-11-16) 품질 문제 지침·값 개선 시험. 값은 모두 지어낸 것이다."""
from __future__ import annotations

from datetime import date, datetime

from app.contracts import Guest, PlanInputs, PressInputs, ScenarioInputs
from app.prompting import assemble, build_values, markers_in, required_values, select_sections
from app.prompting.assembler import keep_markers_text
from app.prompting.skeleton import default_skeleton, required_markers, validate_skeleton
from app.prompting.template import select_sections as pick
from app.prompting.values import clock_ko, guest_role_lines, plan_milestones, press_time_text
from tests.test_prompting import KST, draft_for, make_event, sample_inputs


# ---- 1. 시나리오 내빈 역할·높임·'본교' ---------------------------------------------------------

def test_scenario_lists_role_guests_without_names_or_markers():
    inp = ScenarioInputs(guests=[
        Guest(no=1, affiliation="가상대학교", position="총장", role="인사말씀"),
        Guest(no=2, affiliation="가상시청", position="국장", role="축사"),
        Guest(no=3, affiliation="가상기업", position="대표"),
    ])
    ev = make_event()
    v = build_values("scenario", ev, inp, external=False)   # 내부 공급자 — 소속·직위 모두(질문 6)
    assert v["guest_roles"] == "- 내빈:1(가상대학교 총장) — 인사말씀\n- 내빈:2(가상시청 국장) — 축사"
    assert "〔" not in v["guest_roles"]
    p = assemble("scenario", "draft", v, sections=select_sections("scenario", ev, inp))
    assert "- 내빈:2(가상시청 국장) — 축사" in p.system
    assert "내빈 소개 행 바로 다음" in p.system           # 진행 순서에 없을 때 자리
    assert "님께서" in p.system and "'님'을 빼지 않는다" in p.system
    assert "본교 울산대학교" in p.system                    # 겹침 금지 예시


def test_scenario_guest_table_gives_intro_order_not_raw_rank():
    """rank(클수록 먼저)를 숫자 그대로 주면 모델이 '1위 = 최고'로 읽어 거꾸로 소개했다(3단계 E2E 실측).
    표에는 그룹 안 소개 순서(1 = 먼저)를 주고, 지침도 그 칸을 가리킨다."""
    from app.prompting.values import guest_intro_order
    gs = [Guest(no=1, group="외부", rank=4), Guest(no=2, group="외부", rank=3), Guest(no=3, group="외부", rank=1),
          Guest(no=4, group="발표자", rank=1), Guest(no=5, group="발표자", rank=2), Guest(no=6, group="외부", rank=3)]
    assert guest_intro_order(gs) == {1: 1, 2: 2, 6: 3, 3: 4, 5: 1, 4: 2}
    ev = make_event()
    inp = ScenarioInputs(guests=gs)
    p = assemble("scenario", "draft", build_values("scenario", ev, inp), sections=select_sections("scenario", ev, inp))
    text = p.system + p.user
    assert "그룹 안 소개 순서" in text and "| 순위 |" not in text
    assert "| 내빈:3 |  |  | 외부 | 4 |" in text or "| 내빈:3 | | | 외부 | 4 |" in text
    assert "숫자가 작은 사람부터(1이 맨 먼저)" in p.system


def test_scenario_guest_roles_when_none_have_role():
    assert guest_role_lines([Guest(no=1)]) == "- 없음(역할이 있는 내빈이 없다)"
    assert guest_role_lines([]) == "- 없음(역할이 있는 내빈이 없다)"


def test_scenario_skeleton_has_role_row_slot_only_with_guests():
    sk = default_skeleton("scenario")
    assert "내빈 소개 행 바로 다음" in pick(sk, {"guests"})
    assert "내빈 소개 행 바로 다음" not in pick(sk, {"no_guests"})
    # 자리 안내 줄에 가짜 표식이 생기지 않는다(필수 표식은 그대로)
    assert required_markers("scenario", {"guests"}) == required_markers("scenario", set())
    assert validate_skeleton("scenario", sk) == []


def test_scenario_no_guests_does_not_need_role_list():
    ev = make_event()
    inp = ScenarioInputs()
    names = required_values("scenario", "draft", select_sections("scenario", ev, inp))
    assert "guest_roles" not in names


# ---- 2. 보도자료 시각·사진설명 -----------------------------------------------------------------

def test_clock_ko_and_press_time_text():
    assert clock_ko("14:10") == "오후 2시 10분"
    assert clock_ko("12:00") == "오후 12시"
    assert clock_ko("09:30") == "오전 9시 30분"
    assert clock_ko("00:05") == "오전 12시 5분"
    assert press_time_text(make_event()) == "오후 2시~오후 4시 30분"
    overnight = make_event(ends_at=datetime(2026, 3, 20, 10, 0, tzinfo=KST))
    assert press_time_text(overnight) == "오후 2시"


def test_press_prompt_unifies_time_style():
    p, v, _ = draft_for("press")
    assert "| 기사체 시각 | 오후 2시~오후 4시 30분 |" in v["facts"]
    assert "'14시 10분'" in p.system and "분간" in p.system
    assert "'오후 2시'처럼 써도 된다" not in p.system


def test_press_pre_mode_photo_caption_is_file_photo():
    p, _, _ = draft_for("press")
    assert "(자료 사진)" in p.system and "행사 현장 장면" not in p.system
    post = PressInputs(mode="사후", actual_attendance=30, results=[{"text": "사례 3건 공유"}])
    ev = make_event()
    p2 = assemble("press", "draft", build_values("press", ev, post), sections=select_sections("press", ev, post))
    assert "행사 현장 장면" in p2.system and "<자료 사진" not in p2.system
    assert validate_skeleton("press", default_skeleton("press")) == []


# ---- 3. 계획서·장소 확보 항목 줄 길이·선택 절 ---------------------------------------------------

def test_report_style_item_length_and_optional_sections_not_overlap():
    ev = make_event()
    inp = PlanInputs(extra_sections=["배경·목적", "기대효과"])
    p = assemble("plan", "draft", build_values("plan", ev, inp), sections=select_sections("plan", ev, inp))
    assert "약 40자 이내" in p.system
    assert "전문과 겹치지 않게" in p.system
    assert "바꿔 말하지 말고" in p.system
    vp, _, _ = draft_for("venue")
    assert "약 40자 이내" in vp.system


# ---- 4. 협조 공문 표 표식·재작성 유지 표식 목록 ---------------------------------------------------

def test_coop_letter_table_marker_not_drawn():
    p, _, _ = draft_for("coop_letter")
    assert "〔표:협조〕는 표식 한 줄 그대로" in p.system and "직접 그리지 않는다" in p.system


def test_rewrite_lists_markers_to_keep():
    _, values, sections = draft_for("coop_letter")
    draft = "수신  시설관리팀\n3. 회신: 기한까지 〔연락처〕\n| 부서 | 요청 |\n〔확인 필요: 기한〕"   # 〔표:협조〕가 빠진 원고
    p = assemble("coop_letter", "rewrite", {**values, "draft": draft, "feedback": "- 고칠 점"}, sections=sections)
    assert "반드시 유지할 표식" in p.system
    keep = p.system.split("반드시 유지할 표식")[1].split("- '검사")[0]
    assert "- 〔표:협조〕" in keep and "- 〔연락처〕" in keep     # 골격 표식은 원고에서 빠져도 넣는다
    assert "확인 필요" not in keep                               # 표식 정의에 없는 꼴은 넣지 않는다
    assert "〔표:협조〕" in markers_in(p.system)


def test_keep_markers_text_rules():
    assert keep_markers_text("plan", "본문\n〔기안 전문〕 결재 바람", {"kind:공유회"}).endswith("- 〔기안 전문〕")
    t = keep_markers_text("scenario", "〔내빈:2〕님 〔내빈:2〕님 〔쪽나눔〕")
    assert t.count("〔내빈:2〕") == 1 and "〔쪽나눔〕" in t
    assert keep_markers_text("budget_table", "") == "- 없음"


def test_rewrite_keep_markers_not_required_from_caller():
    _, values, sections = draft_for("press")
    assert "keep_markers" not in required_values("press", "rewrite", sections)
    p = assemble("press", "rewrite", {**values, "draft": "본문", "feedback": "- x"}, sections=sections)
    assert "- 〔연락처〕" in p.system


# ---- 5. 계획서 행정사항의 지난 날짜 ---------------------------------------------------------------

def test_plan_milestones_done_and_past():
    ms = [(date(2026, 2, 2), "기본정보 확정", "완료"), (date(2026, 2, 6), "내부결재 상신", "예정"),
          (date(2026, 3, 1), "홍보", "예정"), (date(2026, 2, 3), "장소 확보 신청")]
    assert plan_milestones(ms, date(2026, 2, 10)) == [
        (date(2026, 2, 2), "기본정보 확정", True), (date(2026, 3, 1), "홍보", False)]
    # today가 없으면 날짜로 거르지 않는다(완료 표시만)
    assert [d for d, _, _ in plan_milestones(ms)] == [d for d, *_ in ms]


def test_plan_schedule_lines_mark_done_and_drop_past():
    ms = [(date(2026, 2, 2), "기본정보 확정", "완료"), (date(2026, 2, 6), "내부결재 상신", "진행 중"),
          (date(2026, 3, 1), "홍보", "예정")]
    v = build_values("plan", make_event(), sample_inputs("plan"), milestones=ms, today=date(2026, 2, 10))
    assert v["schedule_lines"] == ("ㅇ 2026. 2. 2.(월): <할 일: 기본정보 확정> (완료)\n"
                                   "ㅇ 2026. 3. 1.(일): <할 일: 홍보>")
    assert "| 2026. 2. 2.(월) | 기본정보 확정 | 완료 |" in v["facts"]
    assert "내부결재 상신" not in v["schedule_lines"]
    p = assemble("plan", "draft", v, sections=select_sections("plan", make_event(), sample_inputs("plan")))
    assert "' (완료)'는 이미 끝난 일" in p.system


def test_plan_schedule_all_past_falls_back_to_confirm():
    v = build_values("plan", make_event(), sample_inputs("plan"),
                     milestones=[(date(2026, 2, 6), "내부결재 상신")], today=date(2026, 3, 1))
    assert v["schedule_lines"] == "ㅇ [확인 필요: 추진 일정]"
