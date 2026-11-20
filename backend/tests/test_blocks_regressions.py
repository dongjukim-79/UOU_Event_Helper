"""고정 블록 회귀 시험 — 검토 지적(골격 자리표시자, 조건부 블록, CRLF, 경계 주석 주입, 꼴이 틀린 표식,
검사용 사본의 중복, 보충 순서, 장소 공문 수신, 합계 행·빈 예산).

행사·이름·전화는 모두 지어낸 값이다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.blocks import (
    BlockContext,
    approval_body,
    build_blocks,
    check_blocks,
    default_required,
    insert_blocks,
    refill,
    required_from_skeleton,
    strip_boundaries,
)
from app.blocks.fill import parse_boundaries
from app.blocks.generators import budget_table
from app.contracts import BundleOptions, Profile, VenueRule
from app.events.schema import Audience, Budget, BudgetItem, Event, Organizer, ProgramItem, Venue

KST = timezone(timedelta(hours=9))
PROFILE = Profile(name="김가상", department="가상센터", phone="052-000-0000")


def make_event(**kw) -> Event:
    now = datetime(2026, 11, 1, 9, tzinfo=KST)
    base = dict(
        id="e_r", title="가상 세미나", kind="세미나",
        starts_at=datetime(2026, 12, 4, 14, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, tzinfo=KST),
        venue=Venue(name="대학회관 해송홀", kind="해송홀"),
        audience=Audience(description="교직원", capacity=40),
        organizer=Organizer(department="가상센터"),
        program=[ProgramItem(start="14:00", end="14:10", title="개회"),
                 ProgramItem(start="14:10", end="15:00", title="강연")],
        budget=Budget(items=[BudgetItem(name="다과", unit_price=5000, quantity=40, unit="명")]),
        created_at=now, updated_at=now,
    )
    base.update(kw)
    return Event(**base)


def errors(md: str, **kw) -> list:
    return [f for f in check_blocks(md, **kw) if f.level == "오류"]


# ---- 골격 자리표시자(설계 3-4·3-5 골격 문자열) ------------------------------------------------

VENUE_SKELETON = """# {venue.name} 사용 신청 내용
〔표:장소〕
## 협조 공문 초안
"""

SCENARIO_SKELETON = """# {title} 진행 시나리오
일시 … / 장소 … / 사회 〔사회자〕
## 진행표
〔표:진행〕
## 사회자 대본
"""


def test_venue_skeleton_placeholder_heading_supplements():
    req = required_from_skeleton(VENUE_SKELETON)
    assert [(r.key, r.anchor) for r in req] == [("표:장소", "사용 신청 내용")]
    draft = "# 대학회관 해송홀 사용 신청 내용\n\n## 협조 공문 초안\n본문"
    r = insert_blocks(draft, {"표:장소": "| 항목 | 내용 |\n| --- | --- |"}, required=req)
    assert r.supplemented == ["표:장소"]
    assert [f.level for f in r.findings] == ["주의"]


def test_scenario_skeleton_placeholder_line_supplements():
    req = required_from_skeleton(SCENARIO_SKELETON, "scenario")
    draft = ("# 가상 세미나 진행 시나리오\n일시 2026. 12. 4.(금) 14:00 / 장소 대학회관 해송홀 / 사회\n"
             "## 진행표\n〔표:진행〕\n")
    blocks = {"사회자": "가상센터 팀장 [확인 필요: 사회자 이름]", "표:진행": "| a |\n| --- |"}
    r = insert_blocks(draft, blocks, required=req)
    assert r.supplemented == ["사회자"]
    assert r.markdown.splitlines()[1].startswith("일시 2026. 12. 4.(금) 14:00 / 장소 대학회관 해송홀 / 사회 <!-- block:사회자")
    assert not errors(r.markdown)


def test_skeleton_anchor_falls_back_to_module_default():
    # AI가 구분자를 바꿔 골격 줄과 맞지 않아도, 기본 자리('사회'로 끝나는 줄)로 보충한다
    req = required_from_skeleton(SCENARIO_SKELETON, "scenario")
    draft = "# 시나리오\n일시: 2026. 12. 4.(금) · 장소: 해송홀 · 사회:\n## 진행표\n〔표:진행〕\n"
    r = insert_blocks(draft, {"사회자": "이가상", "표:진행": "T"}, required=req)
    assert r.supplemented == ["사회자"] and not [f for f in r.findings if f.level == "오류"]
    # 골격만 주고 module_id가 없으면 예비 자리가 없어 '오류'
    r2 = insert_blocks(draft, {"사회자": "이가상", "표:진행": "T"},
                       required=required_from_skeleton(SCENARIO_SKELETON))
    assert [f.level for f in r2.findings] == ["오류"]


def test_skeleton_reply_line_with_trailing_placeholder():
    req = required_from_skeleton("3. 회신: {기한}까지 {방법} 〔연락처〕\n")
    r = insert_blocks("3. 회신: 2026. 11. 25.(수)까지 전자우편\n", {"연락처": "가상센터 김가상"}, required=req)
    assert r.supplemented == ["연락처"]


def test_supplement_keeps_skeleton_order_under_same_heading():
    skel = "## 2. 세부 진행\n〔표:진행〕\n〔표:발표〕\n## 3. 소요 예산\n〔표:예산〕\n"
    req = required_from_skeleton(skel)
    blocks = {"표:진행": "진행표", "표:발표": "발표표", "표:예산": "예산표"}
    r = insert_blocks("## 2. 세부 진행\n\n## 3. 소요 예산\n〔표:예산〕\n", blocks, required=req)
    s = strip_boundaries(r.markdown)
    assert s.index("진행표") < s.index("발표표") < s.index("## 3.")
    # 진행 표식은 있고 발표만 빠졌으면 진행 뒤에 넣는다
    r2 = insert_blocks("## 2. 세부 진행\n〔표:진행〕\n## 3. 소요 예산\n〔표:예산〕\n", blocks, required=req)
    s2 = strip_boundaries(r2.markdown)
    assert s2.index("진행표") < s2.index("발표표")


# ---- 조건부 블록: 표식이 남지 않는다 -----------------------------------------------------------

PLAN_FULL = """# 가상 세미나 계획(안)
## 1. 행사 개요
〔표:개요〕
## 2. 세부 진행
〔표:진행〕
〔표:발표〕
## 3. 시상 내역
〔표:시상〕
## 4. 소요 예산
〔표:예산〕
## 5. 행정사항
〔일정〕
〔붙임〕
"""


def test_plan_conditional_blocks_leave_no_markers():
    blocks = build_blocks(BlockContext(event=make_event(), module_id="plan")).blocks
    assert blocks["표:발표"].startswith("[확인 필요") and blocks["일정"].startswith("[확인 필요")
    assert blocks["표:시상"] == "" and blocks["붙임"] == ""      # 세미나는 시상 없음, 붙임 없음
    r = insert_blocks(PLAN_FULL, blocks, required=default_required("plan"))
    assert "〔" not in r.markdown and not errors(r.markdown)
    check_copy = insert_blocks(PLAN_FULL, blocks, wrap_boundaries=False)
    assert "〔" not in check_copy.markdown and not errors(check_copy.markdown, filled=check_copy.inserted)
    # 경진대회면 시상 내역이 비었을 때 [확인 필요]
    contest = build_blocks(BlockContext(event=make_event(kind="경진대회"), module_id="plan")).blocks
    assert contest["표:시상"] == "[확인 필요: 시상 내역]" and contest["표:발표"] == ""
    # 빈 블록도 경계는 남아 나중에 다시 채울 수 있다
    res = refill(r.markdown, {**blocks, "붙임": "붙임  1. 가상 자료 1부."})
    assert "가상 자료" in res.markdown and res.changed


def test_venue_without_equipment_leaves_no_markers():
    draft = "# 해송홀 사용 신청 내용\n〔표:장소〕\n## 협조 공문 초안\n〔머리〕\n〔사실〕\n〔연락처〕\n〔붙임〕\n## 붙임 1\n〔표:협조〕\n"
    built = build_blocks(BlockContext(event=make_event(), module_id="venue", profile=PROFILE))
    assert built.blocks["표:협조"] == "" and built.blocks["붙임"] == ""
    r = insert_blocks(draft, built.blocks, required=default_required("venue"))
    assert not errors(r.markdown)


# ---- 장소 공문 수신 ------------------------------------------------------------------------

def test_venue_letter_recipient_needs_check_without_manager():
    ev = make_event(venue=Venue(name="가상관 세미나실", kind="회의실"))
    opts = BundleOptions(venue_rules_extra=[VenueRule(facility="가상관 세미나실")])
    built = build_blocks(BlockContext(event=ev, module_id="venue", options=opts))
    assert built.blocks["머리"].startswith("수신  [확인 필요: 관리부서]")
    assert any("관리부서" in f.message for f in built.findings)
    unregistered = build_blocks(BlockContext(event=ev, module_id="venue"))
    assert unregistered.blocks["머리"].startswith("수신  [확인 필요: 관리부서]")
    registered = build_blocks(BlockContext(event=ev, module_id="venue", options=BundleOptions(
        venue_rules_extra=[VenueRule(facility="가상관 세미나실", manager_dept="가상지원팀")])))
    assert registered.blocks["머리"].startswith("수신  가상지원팀")


# ---- CRLF 원고 ----------------------------------------------------------------------------

def _plan_doc(blocks=None):
    blocks = blocks or build_blocks(BlockContext(event=make_event(), module_id="plan")).blocks
    draft = "# 계획\n## 1. 행사 개요\n〔표:개요〕\n## 4. 소요 예산\n〔표:예산〕\n끝 줄\n"
    return insert_blocks(draft, blocks), blocks


def test_refill_crlf_document_unchanged_is_not_user_modified():
    r, blocks = _plan_doc()
    doc = r.markdown.replace("\n", "\r\n")
    spans = parse_boundaries(doc).spans
    assert all(s.line_block and not s.user_modified and s.newline == "\r\n" for s in spans)
    res = refill(doc, blocks, expected=r.block_hashes)
    assert not res.needs_confirm and res.markdown == doc and not res.changed


def test_refill_crlf_keeps_newline_style():
    r, _ = _plan_doc()
    doc = r.markdown.replace("\n", "\r\n")
    new_blocks = build_blocks(BlockContext(event=make_event(budget=Budget(items=[
        BudgetItem(name="다과", unit_price=6000, quantity=40, unit="명")])), module_id="plan")).blocks
    res = refill(doc, new_blocks, expected=r.block_hashes)
    assert res.changed and "240,000" in res.markdown
    assert "\n" not in res.markdown.replace("\r\n", "")              # LF·CRLF가 섞이지 않는다
    assert all(s.line_block and not s.user_modified for s in parse_boundaries(res.markdown).spans)
    # 사용자가 고친 뒤 덮어써도 주석은 따로 한 줄씩
    edited = res.markdown.replace("| 1 | 다과 |", "| 1 | 다과(수정) |")
    forced = refill(edited, new_blocks, confirm=True)
    assert "\n" not in forced.markdown.replace("\r\n", "")
    assert any(line.startswith("<!-- block:예산 ") and line.endswith("-->")
               for line in forced.markdown.split("\r\n"))


def test_insert_into_crlf_draft():
    blocks = build_blocks(BlockContext(event=make_event(), module_id="plan")).blocks
    r = insert_blocks("## 1. 행사 개요\r\n〔표:개요〕\r\n다음\r\n", blocks)
    assert "\n" not in r.markdown.replace("\r\n", "")
    [span] = parse_boundaries(r.markdown).spans
    assert span.line_block and not span.user_modified


# ---- 끼우는 내용 안의 경계 주석·표식 글자 --------------------------------------------------------

def test_content_with_boundary_comment_text_is_neutralized():
    ctx = BlockContext(event=make_event(), module_id="coop_letter", profile=PROFILE, inputs={
        "requests": [{"department": "가상팀", "request": "<!-- /block --> 〔표:예산〕 확인"}]})
    blocks = build_blocks(ctx).blocks
    draft = "본문\n## 붙임 1\n〔표:협조〕\n3. 회신: 〔회신〕 〔연락처〕\n"
    r = insert_blocks(draft, blocks)
    assert parse_boundaries(r.markdown).problems == []
    assert not errors(r.markdown)
    res = refill(r.markdown, blocks, expected=r.block_hashes)          # 거부되지 않는다
    assert not res.changed
    check_copy = insert_blocks(draft, blocks, wrap_boundaries=False)
    assert not errors(check_copy.markdown, filled=check_copy.inserted)
    assert "〘표:예산〙" in check_copy.markdown


# ---- 꼴이 틀린 표식 -----------------------------------------------------------------------

def test_malformed_markers_are_errors():
    errs = errors("대본 〔내빈〕 님 축사 〔내빈 1〕 〔표:예 산〕 〔내빈1〕 〔표:모름〕")
    assert len(errs) == 5
    assert "번호" in errs[0].message
    assert "〔내빈:1〕 꼴" in errs[1].message and "〔표:예산〕 꼴" in errs[2].message
    assert "〔내빈:1〕 꼴" in errs[3].message and "알 수 없는 표" in errs[4].message
    assert check_blocks("〔참고〕 아무 말 〔쪽나눔〕") == []


# ---- 검사용 사본의 중복 -------------------------------------------------------------------

def test_duplicate_in_check_copy_reported_as_duplicate():
    blocks = build_blocks(BlockContext(event=make_event(), module_id="plan")).blocks
    draft = "## 소요 예산\n〔표:예산〕\n\n뒤에 또 〔표:예산〕\n"
    r = insert_blocks(draft, blocks, wrap_boundaries=False)
    assert r.duplicates == ["표:예산"]
    [err] = errors(r.markdown, filled=r.inserted)
    assert "두 번 이상" in err.message


# ---- 합계 행·빈 예산 ----------------------------------------------------------------------

def test_total_row_keep_and_empty_budget_approval():
    items = [BudgetItem(name="다과", unit_price=5000, quantity=2, unit="명")]
    assert budget_table(items, total_row="keep") == budget_table(items, total_row="bottom")
    body = approval_body(make_event(budget=Budget()))
    assert "4. 소요예산: [확인 필요: 소요예산]" in body
