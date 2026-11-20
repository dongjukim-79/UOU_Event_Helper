"""고정 블록 시험 — 끼우기·보충·중복·경계 주석·벗기기·다시 채우기·표 생성기(docs/stage2-design.md 2-3, 8장).

행사·이름·전화는 모두 지어낸 값이다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.blocks import (
    PAGE_BREAK,
    BlockContext,
    RefillRefused,
    approval_body,
    block_dates,
    budget_document,
    build_blocks,
    check_blocks,
    default_required,
    hangul_number,
    insert_blocks,
    money_text,
    refill,
    required_from_skeleton,
    skeleton_missing,
    strip_boundaries,
)
from app.blocks.fill import parse_boundaries
from app.blocks.generators import (
    attachment_lines,
    budget_table,
    coop_rows,
    letter_head,
    overview_block,
    pick_milestones,
    program_rows,
    talks_table,
)
from app.checks.facts import check_document
from app.contracts import (
    BundleOptions,
    CheckOptions,
    CoopRequest,
    PlannedTask,
    Profile,
)
from app.events.schema import Audience, Budget, BudgetItem, Event, Organizer, ProgramItem, Venue

KST = timezone(timedelta(hours=9))


def make_event(**kw) -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    base = dict(
        id="e_b", title="가상 성과 공유회", kind="공유회", purpose="부서 성과를 나눈다",
        starts_at=datetime(2026, 12, 4, 14, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, tzinfo=KST),
        venue=Venue(name="대학회관 해송홀", kind="해송홀"),
        audience=Audience(description="교직원", capacity=40),
        organizer=Organizer(department="가상센터", co_hosts=["가상학과"]),
        program=[
            ProgramItem(start="14:00", end="14:10", title="개회", owner="가상인", section="1부"),
            ProgramItem(start="14:10", title="발표 1", affiliation="가상학과", topic="업무 자동화", section="1부"),
            ProgramItem(start="15:00", end="15:20", title="휴식", section="휴식"),
            ProgramItem(start="15:20", title="토론", section="2부", note="마이크 2개"),
        ],
        budget=Budget(source="가상 재원", items=[
            BudgetItem(name="다과", unit_price=5000, quantity=40, unit="명", category="회의비"),
            BudgetItem(name="현수막", unit_price=50000, quantity=1, unit="개", category="홍보비", basis="가로 5m"),
            BudgetItem(name="음료", unit_price=2000, quantity=40, unit="명", category="회의비"),
        ]),
        created_at=now, updated_at=now,
    )
    base.update(kw)
    return Event(**base)


PROFILE = Profile(name="김가상", department="가상센터", phone="052-000-0000")

PLAN_DRAFT = """# 가상 성과 공유회 계획(안)
부서 성과를 나누고자 함.

## 1. 행사 개요
〔표:개요〕

## 2. 세부 진행
〔표:진행〕

〔표:발표〕

## 3. 소요 예산
〔표:예산〕

## 4. 행정사항
ㅇ 장소 신청을 미리 한다.
"""


def plan_blocks(**ctx_kw) -> dict[str, str]:
    return build_blocks(BlockContext(event=make_event(), module_id="plan", **ctx_kw)).blocks


# ---- 금액 -----------------------------------------------------------------------------

def test_hangul_number():
    assert hangul_number(113560) == "일십일만삼천오백육십"     # 시행규칙 제2조②의 예
    assert hangul_number(0) == "영"
    assert hangul_number(10000) == "일만"
    assert hangul_number(250000) == "이십오만"
    assert hangul_number(100_020_003) == "일억이만삼"
    assert hangul_number(10010) == "일만일십"
    assert money_text(113560, True) == "금113,560원(금일십일만삼천오백육십원)"
    assert money_text(113560) == "113,560원"
    with pytest.raises(ValueError):
        hangul_number(-1)


# ---- 표 생성기 ------------------------------------------------------------------------

def test_budget_table_subtotals_total_bottom_and_times_sign():
    ev = make_event()
    t = budget_table(ev.budget.items)
    lines = t.splitlines()
    assert lines[0] == "| 연번 | 항목 | 산출근거 | 금액(원) | 비고 |"
    assert "5,000원 × 40명" in t and "*" not in t
    assert "50,000원 × 1개, 가로 5m" in t
    assert "| 소계 | 회의비 |  | 280,000 |  |" in lines
    assert "| 소계 | 홍보비 |  | 50,000 |  |" in lines
    assert lines[-1] == "| 합계 |  |  | 330,000 |  |"
    # 비목별로 모으고 연번은 이어진다
    assert lines[2].startswith("| 1 | 다과") and lines[3].startswith("| 2 | 음료")
    # 1단계 사실 대조: 표 합계 오류 없음
    fs = check_document(t, ev, CheckOptions(required_facts=[], check_format_rules=False))
    assert not [f for f in fs if f.kind == "표 합계"]


def test_budget_table_total_top_and_no_category():
    items = [BudgetItem(name="다과", unit_price=5000, quantity=10, unit="명")]
    t = budget_table(items, total_row="top")
    lines = t.splitlines()
    assert lines[2] == "| 합계 |  |  | 50,000 |  |"
    assert "소계" not in t
    assert "(금" not in budget_table(items)                # 표 안 한글 병기 기본 끔
    assert "(금오만원)" in budget_table(items, money_hangul_in_table=True)
    assert budget_table([]).startswith("[확인 필요")


def test_budget_document_is_code_only():
    doc = budget_document(make_event())
    assert doc.startswith("# 가상 성과 공유회 예산표")
    assert "재원: 가상 재원" in doc
    assert "〔" not in doc


def test_overview_table_and_lines():
    ev = make_event()
    t = overview_block(ev)
    assert "| 일시 | 2026. 12. 4.(금) 14:00~17:00 |" in t
    assert "| 소요 예산 | 330,000원(재원: 가상 재원) |" in t      # 표 안: 한글 병기 끔
    assert "| 공동 주최 | 가상학과 |" in t
    lines = overview_block(ev, BundleOptions(overview_style="lines"))
    assert "ㅇ 소요 예산: 금330,000원(금삼십삼만원)(재원: 가상 재원)" in lines   # 계획서 본문: 켬
    off = BundleOptions(overview_style="lines", money_hangul={"plan": False})
    assert "금330,000원" not in overview_block(ev, off)


def test_program_rows_minutes_and_sections():
    rows = program_rows(make_event())
    assert [r.minutes for r in rows] == [10, 50, 20, 100]      # 끝 없음 → 다음 시작·행사 종료
    t = build_blocks(BlockContext(event=make_event(), module_id="scenario")).blocks["표:진행"]
    lines = t.splitlines()
    assert lines[0] == "| 구분 | 시각 | 분 | 순서 | 담당 | 비고 |"
    assert lines[3].startswith("|  | 14:10 | 50 | 발표 1")     # 같은 구획은 첫 행에만
    assert "마이크 2개" in t
    no_section = make_event(program=[ProgramItem(start="14:00", title="개회")])
    assert build_blocks(BlockContext(event=no_section, module_id="scenario")).blocks["표:진행"].startswith(
        "| 시각 | 분 |")


def test_talks_table_only_talk_rows():
    t = talks_table(make_event())
    assert t.splitlines()[2] == "| 1 | 발표 1 | 가상학과 | 업무 자동화 | 50 |"
    assert talks_table(make_event(program=[ProgramItem(start="14:00", title="개회")])) == ""
    # 발표 행이 없어도 key는 넣는다(표식이 남아 '오류'가 되지 않게). 공유회면 [확인 필요]
    no_talks = build_blocks(BlockContext(
        event=make_event(program=[ProgramItem(start="14:00", title="개회")]), module_id="plan")).blocks
    assert no_talks["표:발표"] == "[확인 필요: 발표 정보(소속·주제)]"


def test_cell_escapes_pipe():
    ev = make_event(program=[ProgramItem(start="14:00", title="A|B")])
    assert "A\\|B" in build_blocks(BlockContext(event=ev, module_id="scenario")).blocks["표:진행"]


def test_coop_rows_merge_equipment():
    reqs = [CoopRequest(department="대외홍보팀", request="보도 협조"),
            CoopRequest(department="시설관리팀", request="주차 안내")]
    eq = [CoopRequest(department="", request="의자 40개", due=date(2026, 12, 1)),
          CoopRequest(department="", request="빔프로젝터")]
    rows = coop_rows(reqs, eq)
    fac = next(r for r in rows if r.department == "시설관리팀")
    assert fac.request == "주차 안내; 장비·집기: 의자 40개, 빔프로젝터"
    assert fac.due == date(2026, 12, 1)
    assert len(rows) == 2 and reqs[1].request == "주차 안내"      # 입력은 바꾸지 않는다
    done = coop_rows([], eq, venue_letter_done=True)
    assert done[0].department == "시설관리팀" and done[0].request == "장소 사용 공문에 포함"
    assert done[0].due is None


def test_attachment_lines_and_letter_head():
    from app.contracts import Attachment
    one = attachment_lines([Attachment(name="계획(안)")], end_mark=True)
    assert one == "붙임  1. 계획(안) 1부.  끝."
    two = attachment_lines([Attachment(name="가"), Attachment(name="나", count=2)], end_mark=False)
    assert two == "붙임  1. 가 1부.\n      2. 나 2부."
    assert attachment_lines([], True) == ""
    assert letter_head(["가상팀"], "제목") == "수신  가상팀\n제목  제목"
    assert letter_head([], "제목").startswith("수신  수신자 참조")
    assert letter_head(["가", "나"], "제목").startswith("수신  수신자 참조(가, 나)")


def test_coop_letter_blocks_and_dates():
    ev = make_event()
    ctx = BlockContext(event=ev, module_id="coop_letter", profile=PROFILE,
                       inputs={"approval_ref": "가상센터-123(2026. 11. 2.)", "recipients": ["대외홍보팀"],
                               "requests": [{"department": "대외홍보팀", "request": "보도 협조",
                                             "due": "2026-11-30"}],
                               "reply_due": "2026-11-25", "reply_method": "전자우편"},
                       venue_inputs=None)
    built = build_blocks(ctx)
    b = built.blocks
    assert b["머리"] == "수신  대외홍보팀\n제목  가상 성과 공유회 개최에 따른 업무 협조 요청"
    assert b["관련"] == '가상센터-123(2026. 11. 2.), "가상 성과 공유회 계획(안)"'
    assert "  나. 일시: 2026. 12. 4.(금) 14:00~17:00" in b["사실"]
    assert "  라. 참석 인원: 40명" in b["사실"]
    assert b["회신"] == "2026. 11. 25.(수)까지 전자우편"
    assert b["연락처"] == "가상센터 김가상(052-000-0000)"
    assert b["붙임"].endswith("2. 가상 성과 공유회 계획(안) 1부.  끝.")
    assert not built.findings
    assert block_dates(ctx) == [date(2026, 11, 25), date(2026, 11, 30)]
    empty = build_blocks(BlockContext(event=ev, module_id="coop_letter"))
    assert empty.blocks["관련"] == ""
    assert empty.findings[0].level == "주의"


def test_venue_blocks_use_rule():
    ctx = BlockContext(event=make_event(), module_id="venue", profile=PROFILE,
                       inputs={"applicant_role": "직원", "setup_from": "13:00", "teardown_to": "18:00",
                               "equipment": [{"department": "", "request": "의자 40개"}]},
                       venue_purpose="부서 성과 공유")
    built = build_blocks(ctx)
    t = built.blocks["표:장소"]
    assert "| 사용 일자·시간 | 2026. 12. 4.(금) 13:00~18:00(행사 14:00~17:00) |" in t
    assert "| 신청 기한 | 2026. 11. 27.(금)까지(사용 7일 전, 3-1-16 제4조) |" in t
    assert "경유 총무처장 / 제출 총무처(시설관리팀)" in t
    assert "| 사용 목적 | 부서 성과 공유 |" in t
    assert "| 사용 내용 | [확인 필요] |" in t                    # 개요가 비어 있음
    assert built.blocks["머리"].startswith("수신  총무처(시설관리팀)")
    assert "의자 40개" in built.blocks["표:협조"]
    assert built.blocks["붙임"].endswith("끝.")
    assert block_dates(ctx) == [date(2026, 11, 27)]
    rows = [line.split("|")[1].strip() for line in t.splitlines()[2:]]
    assert rows[0] == "행사명"
    assert rows[1:7] == ["시설", "사용 목적", "사용 내용", "사용 일자·시간", "참석 대상", "인원"]


def test_scenario_names_come_from_private_names():
    ctx = BlockContext(event=make_event(), module_id="scenario",
                       inputs={"mc": {"affiliation": "가상센터", "position": "팀장"},
                               "guests": [{"no": 1, "affiliation": "가상대학교", "position": "총장"},
                                          {"no": 2, "position": "센터장"}]},
                       mc_name="이가상", guest_names={1: "박가상"})
    b = build_blocks(ctx).blocks
    assert b["사회자"] == "가상센터 팀장 이가상"
    assert b["내빈:1"] == "가상대학교 총장 박가상"
    assert b["내빈:2"] == "센터장 [확인 필요: 내빈 2 이름]"


def test_press_blocks():
    ctx = BlockContext(event=make_event(), module_id="press", profile=PROFILE,
                       inputs={"release_date": "2026-12-01"})
    b = build_blocks(ctx).blocks
    assert b["머리"] == "보도자료  가상센터 / 배포일 2026. 12. 1.(화)"
    assert block_dates(ctx) == [date(2026, 12, 1)]
    assert build_blocks(BlockContext(event=make_event(), module_id="press")).blocks["연락처"].startswith(
        "[확인 필요")


def test_plan_milestones_and_awards():
    def task(key, due, status="예정"):
        return PlannedTask(key=key, title=f"{key} 업무", offset_days=0, due=due, nominal=due, shifted=False,
                           manual=False, status=status, module=None, module_name=None, human_only=True,
                           depends_on=[], blocked_by=[], overdue=False, is_today=False, memo="", custom=False)
    tasks = [task("basic_info", date(2026, 10, 20)), task("internal_approval", date(2026, 10, 30)),
             task("coop_letter", date(2026, 11, 6)), task("promo", date(2026, 11, 9), "건너뜀"),
             task("rehearsal", date(2026, 12, 3)), task("survey", date(2026, 12, 7))]
    picked = pick_milestones(tasks, date(2026, 12, 4))
    assert [t.key for t in picked] == ["internal_approval", "coop_letter", "rehearsal"]
    b = plan_blocks(tasks=tasks, inputs={"awards": [{"name": "최우수상", "teams": 2, "prize": 100000}]})
    assert b["일정"].splitlines()[0] == "ㅇ 2026. 10. 30.(금): internal_approval 업무"
    assert "| 합계 |  | 2 |  | 200,000 |" in b["표:시상"]
    assert block_dates(BlockContext(event=make_event(), module_id="plan", tasks=tasks)) == [
        date(2026, 10, 30), date(2026, 11, 6), date(2026, 12, 3)]


def test_approval_body():
    ev = make_event()
    body = approval_body(ev, intro="성과 공유회를 열고자 합니다.")
    assert body.startswith("수신  내부결재\n제목  가상 성과 공유회 계획\n")
    assert "4. 소요예산: 금330,000원(금삼십삼만원)" in body
    assert "2. 대상: 교직원(40명)" in body
    assert "3. 주요내용: 개회, 발표 1, 휴식, 토론" in body
    assert body.rstrip().endswith("붙임  1. 가상 성과 공유회 계획(안) 1부.  끝.")
    off = approval_body(ev, options=BundleOptions(money_hangul={"plan": False}))
    assert "4. 소요예산: 330,000원" in off
    assert "[확인 필요]  - 아 래 -" in off


# ---- 끼우기 ---------------------------------------------------------------------------

def test_insert_replaces_markers_with_boundaries():
    blocks = plan_blocks()
    r = insert_blocks(PLAN_DRAFT, blocks, required=default_required("plan"))
    assert "〔" not in r.markdown
    assert r.findings == []
    assert r.inserted == ["표:개요", "표:진행", "표:발표", "표:예산"]
    assert set(r.block_hashes) == set(r.inserted)
    spans = parse_boundaries(r.markdown).spans
    assert [s.key for s in spans] == r.inserted
    assert all(s.line_block and not s.user_modified for s in spans)
    assert "<!-- block:예산 sha=" in r.markdown
    # 경계 밖 원고 줄은 그대로
    for line in ["# 가상 성과 공유회 계획(안)", "## 3. 소요 예산", "ㅇ 장소 신청을 미리 한다."]:
        assert line in r.markdown.splitlines()
    # 끼운 문서는 사실 대조를 통과한다
    fs = check_document(strip_boundaries(r.markdown), make_event(), CheckOptions(
        required_facts=["title", "date", "time", "venue", "capacity", "budget_total"],
        require_end_mark=False))
    assert [f for f in fs if f.level == "오류"] == []


def test_insert_tables_get_blank_lines_around():
    r = insert_blocks("## 소요 예산\n〔표:예산〕\n다음 줄", {"표:예산": "| a |\n| --- |"})
    lines = r.markdown.splitlines()
    i = lines.index("| a |")
    assert lines[i - 1].startswith("<!-- block:예산 ") and lines[i + 2] == "<!-- /block -->"
    assert lines[i - 2] == "" and lines[i + 3] == ""
    assert lines[-1] == "다음 줄"


def test_marker_with_text_on_same_line_keeps_text():
    r = insert_blocks("앞 글 〔표:예산〕 뒤 글", {"표:예산": "| a |\n| --- |"})
    lines = r.markdown.splitlines()
    assert lines[0] == "앞 글" and lines[-1] == "뒤 글"
    r2 = insert_blocks("- 〔표:예산〕", {"표:예산": "| a |\n| --- |"})
    assert not r2.markdown.startswith("-")                     # 글머리표만 있던 줄은 지운다


def test_insert_without_boundaries_for_check_copy():
    r = insert_blocks(PLAN_DRAFT, plan_blocks(), wrap_boundaries=False)
    assert "<!--" not in r.markdown and "〔" not in r.markdown
    assert r.markdown == strip_boundaries(insert_blocks(PLAN_DRAFT, plan_blocks()).markdown)


def test_missing_marker_is_supplemented_under_heading():
    draft = PLAN_DRAFT.replace("〔표:예산〕\n", "")
    r = insert_blocks(draft, plan_blocks(), required=default_required("plan"))
    assert r.supplemented == ["표:예산"]
    [f] = r.findings
    assert f.level == "주의" and f.kind == "고정 블록" and "보충" in f.message
    lines = r.markdown.splitlines()
    h = lines.index("## 3. 소요 예산")
    assert lines[h + 2].startswith("<!-- block:예산 ")
    assert check_blocks(r.markdown) == []


def test_missing_marker_and_heading_is_error():
    draft = PLAN_DRAFT.replace("## 3. 소요 예산\n〔표:예산〕\n", "")
    r = insert_blocks(draft, plan_blocks(), required=default_required("plan"))
    [f] = r.findings
    assert f.level == "오류" and "소요 예산" in f.message
    assert "block:예산" not in r.markdown


def test_heading_match_ignores_numbering_and_spaces():
    r = insert_blocks("## Ⅲ. 소요예산\n본문", {"표:예산": "T"}, required=default_required("plan")[2:])
    assert r.supplemented == ["표:예산"]


def test_inline_supplement_on_anchor_line():
    r = insert_blocks("# 보도\n※ 추가취재:\n※ 사진설명: 사진1", {"연락처": "가상센터 김가상(052-000-0000)"},
                      required=default_required("press"))
    line = r.markdown.splitlines()[1]
    assert line.startswith("※ 추가취재: <!-- block:연락처 sha=")
    assert line.endswith("가상센터 김가상(052-000-0000)<!-- /block -->")
    assert r.findings[0].level == "주의"


def test_duplicate_marker_first_only_and_error():
    draft = PLAN_DRAFT + "\n〔표:예산〕\n"
    r = insert_blocks(draft, plan_blocks())
    assert r.markdown.count("<!-- block:예산 ") == 1
    assert r.markdown.rstrip().endswith("〔표:예산〕")
    errs = check_blocks(r.markdown)
    assert len(errs) == 1 and errs[0].level == "오류" and "두 번 이상" in errs[0].message
    assert errs[0].line == len(r.markdown.rstrip("\n").splitlines())


def test_guest_and_mc_may_repeat():
    draft = ("# 가상 성과 공유회 진행 시나리오\n일시 2026. 12. 4.(금) / 장소 해송홀 / 사회 〔사회자〕\n"
             "## 진행표\n〔표:진행〕\n## 사회자 대본\n"
             "| 순서 | 멘트 | 지문 |\n| --- | --- | --- |\n"
             "| 1 | 〔내빈:1〕께서 인사말씀을 하시겠습니다. | (박수) |\n"
             "| 2 | 다시 〔내빈:1〕께 감사드립니다. 사회는 〔사회자〕였습니다. | |\n")
    ctx = BlockContext(event=make_event(), module_id="scenario",
                       inputs={"guests": [{"no": 1, "position": "총장"}]}, guest_names={1: "박가상"},
                       mc_name="이가상")
    r = insert_blocks(draft, build_blocks(ctx).blocks, required=default_required("scenario"))
    assert "〔" not in r.markdown
    assert r.markdown.count("총장 박가상<!-- /block -->") == 2
    assert r.markdown.count("<!-- block:사회자 ") == 2
    assert check_blocks(r.markdown) == []
    # 표 행 안의 이름 칸도 같은 줄에 남는다(표가 깨지지 않음)
    row = next(line for line in r.markdown.splitlines() if line.startswith("| 1 |"))
    assert row.endswith("| (박수) |")
    stripped = strip_boundaries(r.markdown)
    assert "| 1 | 총장 박가상께서 인사말씀을 하시겠습니다. | (박수) |" in stripped


def test_unknown_guest_stays_as_error():
    r = insert_blocks("〔내빈:3〕 소개", {"내빈:1": "가"})
    errs = check_blocks(r.markdown)
    assert len(errs) == 1 and "남아 있습니다" in errs[0].message


def test_page_break_is_not_a_block():
    draft = f"## 1. 행사 개요\n〔표:개요〕\n{PAGE_BREAK}\n## 2. 세부 진행\n〔표:진행〕\n"
    r = insert_blocks(draft, plan_blocks())
    assert PAGE_BREAK in r.markdown
    assert check_blocks(r.markdown) == []
    assert PAGE_BREAK in strip_boundaries(r.markdown)


def test_unknown_brackets_are_ignored():
    assert check_blocks("〔참고〕 아무 말") == []
    assert insert_blocks("〔참고〕", {"표:예산": "x"}).markdown == "〔참고〕"


# ---- 벗기기 ---------------------------------------------------------------------------

def test_strip_boundaries_keeps_content():
    r = insert_blocks(PLAN_DRAFT, plan_blocks())
    s = strip_boundaries(r.markdown)
    assert "<!--" not in s and "-->" not in s
    assert "| 합계 |  |  | 330,000 |  |" in s
    assert strip_boundaries("가 <!-- block:연락처 sha=abcdef123456 -->나<!-- /block --> 다") == "가 나 다"


# ---- 다시 채우기 ------------------------------------------------------------------------

def _filled(blocks=None):
    blocks = blocks or plan_blocks()
    r = insert_blocks(PLAN_DRAFT, blocks)
    return r.markdown, r.block_hashes


def _outside(text: str) -> str:
    """경계 밖 글자만."""
    out, pos = [], 0
    for s in parse_boundaries(text).spans:
        out.append(text[pos:s.start])
        pos = s.end
    out.append(text[pos:])
    return "".join(out)


def test_refill_replaces_only_inside_boundaries():
    doc, hashes = _filled()
    # 사용자가 경계 밖을 고침
    doc = doc.replace("부서 성과를 나누고자 함.", "부서 성과를 나누고 교류하고자 함.").replace(
        "ㅇ 장소 신청을 미리 한다.", "ㅇ 장소 신청을 미리 한다.  \n\n\nㅇ 사용자 추가 줄")
    new_event = make_event(budget=Budget(items=[BudgetItem(name="다과", unit_price=6000, quantity=40, unit="명")]))
    new_blocks = build_blocks(BlockContext(event=new_event, module_id="plan")).blocks
    res = refill(doc, new_blocks, expected=hashes)
    assert res.changed and not res.needs_confirm
    assert "240,000" in res.markdown and "330,000" not in res.markdown
    assert _outside(res.markdown) == _outside(doc)                   # 경계 밖은 한 글자도 안 바뀜
    assert set(res.replaced) == {"표:개요", "표:진행", "표:발표", "표:예산"}
    assert res.block_hashes["표:예산"] != hashes["표:예산"]
    assert all(not s.user_modified for s in parse_boundaries(res.markdown).spans)


def test_refill_same_values_is_noop():
    doc, hashes = _filled()
    res = refill(doc, plan_blocks(), expected=hashes)
    assert res.markdown == doc and not res.changed


def test_refill_refused_when_boundary_removed():
    doc, hashes = _filled()
    start = doc.index("<!-- block:예산")
    end = doc.index("<!-- /block -->", start) + len("<!-- /block -->")
    doc2 = doc[:start] + "사용자가 표를 지우고 쓴 글" + doc[end:]
    with pytest.raises(RefillRefused) as e:
        refill(doc2, plan_blocks(), expected=hashes)
    assert any("〔표:예산〕" in r for r in e.value.reasons)


def test_refill_refused_when_boundary_broken():
    doc, hashes = _filled()
    first_close = doc.index("<!-- /block -->")
    doc2 = doc[:first_close] + doc[first_close + len("<!-- /block -->"):]
    with pytest.raises(RefillRefused) as e:
        refill(doc2, plan_blocks())
    assert "닫는 주석" in e.value.reasons[0]
    assert check_blocks(doc2)[0].level == "주의"


def test_refill_asks_confirm_when_user_edited_block():
    doc, hashes = _filled()
    edited = doc.replace("| 1 | 다과 |", "| 1 | 다과(사용자 수정) |")
    res = refill(edited, plan_blocks(), expected=hashes)
    assert not res.changed and res.markdown == edited
    assert res.needs_confirm == ["표:예산"]
    forced = refill(edited, plan_blocks(), expected=hashes, confirm=True)
    assert "사용자 수정" not in forced.markdown and forced.changed
    assert forced.markdown == doc


def test_refill_reports_orphans_and_new_blocks():
    doc, _ = _filled()
    blocks = plan_blocks()
    blocks.pop("표:발표")
    blocks["표:시상"] = "| 상 |\n| --- |"
    res = refill(doc, blocks)
    assert res.orphaned == ["표:발표"] and "표:시상" in res.not_in_document
    assert "block:발표" in res.markdown


def test_refill_inline_blocks():
    doc = "※ 추가취재: <!-- block:연락처 sha=000000000000 -->옛 값<!-- /block --> 끝"
    with pytest.raises(RefillRefused):
        refill(doc, {"연락처": "새 값"}, expected=["연락처", "표:예산"])
    res = refill(doc, {"연락처": "새 값"}, confirm=True)
    assert res.markdown.startswith("※ 추가취재: <!-- block:연락처 sha=")
    assert res.markdown.endswith(">새 값<!-- /block --> 끝")


# ---- 골격 -----------------------------------------------------------------------------

SKELETON = """# {title} 계획(안)
## 1. 개요(부서 양식)
〔표:개요〕
## 2. 진행 계획
〔표:진행〕
## 3. 예산
〔표:예산〕
"""


def test_required_from_skeleton_follows_renamed_headings():
    req = required_from_skeleton(SKELETON)
    assert [(r.key, r.anchor) for r in req] == [
        ("표:개요", "1. 개요(부서 양식)"), ("표:진행", "2. 진행 계획"), ("표:예산", "3. 예산")]
    draft = "# 가상 계획(안)\n## 1. 개요(부서 양식)\n〔표:개요〕\n## 2. 진행 계획\n〔표:진행〕\n## 3. 예산\n"
    r = insert_blocks(draft, plan_blocks(), required=req)
    assert r.supplemented == ["표:예산"]
    press = required_from_skeleton("※ 추가취재: 〔연락처〕\n〔쪽나눔〕\n〔내빈:1〕")
    assert [(r.key, r.anchor_kind) for r in press] == [("연락처", "line")]


def test_skeleton_missing():
    assert skeleton_missing("plan", SKELETON) == []
    msgs = skeleton_missing("plan", SKELETON.replace("〔표:예산〕\n", ""))
    assert msgs == ["필수 표식 〔표:예산〕이(가) 없습니다."]
    no_heading = "〔표:개요〕\n## 진행\n〔표:진행〕\n## 예산\n〔표:예산〕"
    assert skeleton_missing("plan", no_heading) == ["표식 〔표:개요〕이(가) 딸린 제목이(가) 없습니다."]
    assert skeleton_missing("budget_table", "") == []
