"""질문 6 — 시나리오 내빈 소속을 외부 공급자에 보내지 않는다(docs/stage3-design.md 2-7·10장, decisions.md 5장).

- 외부 공급자: 내빈 표·역할 목록에는 직위만, 소속 자리는 〔소속:n〕 표식으로 받고 코드가 끼운다.
  '소속도 보냄'(Guest.send_affiliation, 명단 연결 내빈은 Attendee.send_affiliation)을 켠 내빈만 소속을 보낸다.
  사회자 줄도 직위만(〔사회자〕 표식이 소속·직위·이름을 채운다).
- 내부 공급자: 지금처럼 소속·직위 모두(골든 원고 그대로 — test_pipeline_golden).
값은 모두 지어낸 것이다(이름 '가상0n', 기관 '가상기관…').
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.blocks import check_blocks, insert_blocks
from app.blocks.generators import BlockContext, build_blocks
from app.checks.guests import check_affiliation_before_marker, marker_findings
from app.contracts import Attendee, GenerateRequest, Guest, McInfo, PrivateNames, RosterFile, ScenarioInputs
from app.events.store import EventStore
from app.pipeline import generate as gen
from app.pipeline.context import load_context
from app.prompting import STAGES, PromptError, assemble, build_values, select_sections
from app.prompting.values import AFFILIATION_SECTION, guest_role_lines, withheld_affiliations
from app.roster.scenario import link

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING, TODAY, auto_draft
from tests.test_prompting import make_event

ALPHA, BETA, GAMMA_MC, OMEGA = "가상기관알파", "가상기관베타", "가상기관감마팀", "가상오메가재단"


def _inputs() -> ScenarioInputs:
    return ScenarioInputs(
        national_ceremony="약식",
        mc=McInfo(affiliation=GAMMA_MC, position="팀원"),
        guests=[
            Guest(no=1, affiliation=ALPHA, position="원장", group="외부", rank=2, role="축사"),
            Guest(no=2, affiliation=BETA, position="처장", group="외부", rank=1, role="인사말씀", send_affiliation=True),
            Guest(no=3, affiliation="", position="교수", group="발표자", rank=1),
        ],
    )


def _prompt(external: bool, inp: ScenarioInputs | None = None):
    ev = make_event()
    inp = inp or _inputs()
    sections = select_sections("scenario", ev, inp)
    if withheld_affiliations(inp, external=external):
        sections = sections | {AFFILIATION_SECTION}
    values = build_values("scenario", ev, inp, external=external)
    return assemble("scenario", "draft", values, sections=sections), values


def _all_text(p) -> str:
    return p.system + "\n".join(m.content for m in p.messages())


# ---- 지침 본문 ----------------------------------------------------------------------

def test_external_prompt_has_positions_but_not_withheld_affiliations():
    p, v = _prompt(external=True)
    text = _all_text(p)
    assert ALPHA not in text                     # '소속도 보냄'을 안 켠 내빈의 소속
    assert GAMMA_MC not in text                  # 사회자 소속
    assert BETA in text                          # '소속도 보냄'을 켠 내빈만 소속이 나간다
    assert "| 내빈:1 | 소속:1 표식 | 원장 | 외부 |" in p.user
    assert "| 내빈:2 | 가상기관베타 | 처장 | 외부 |" in p.user
    assert "| 내빈:3 |  | 교수 | 발표자 |" in p.user   # 소속이 빈 내빈은 표식 안내도 없다
    assert "| 사회자 | 팀원 (소속·이름 자리는 표식) |" in p.user
    assert "- 내빈:1(원장) — 축사" in p.system and "- 내빈:2(가상기관베타 처장) — 인사말씀" in p.system
    # 표식 안내 구획(지침 본문 — 값이 아니라 괄호가 그대로 남는다)
    assert "## 내빈 소속 표식" in p.system and "〔소속:번호〕" in p.system
    assert "〔소속:2〕의 협조에 감사드립니다" in p.system


def test_internal_prompt_is_unchanged_and_sends_everything():
    p, v = _prompt(external=False)
    text = _all_text(p)
    for s in (ALPHA, BETA, GAMMA_MC):
        assert s in text
    assert "| 내빈:1 | 가상기관알파 | 원장 | 외부 |" in p.user
    assert f"| 사회자 | {GAMMA_MC} 팀원 (이름 자리는 표식) |" in p.user
    assert "〔소속:" not in p.system and "소속:1 표식" not in text
    # '소속도 보냄' 값은 내부 공급자 지침을 바꾸지 않는다
    flipped = _inputs()
    for g in flipped.guests:
        g.send_affiliation = not g.send_affiliation
    assert build_values("scenario", make_event(), flipped, external=False) == v


def test_only_guests_with_send_affiliation_go_out():
    inp = _inputs()
    assert withheld_affiliations(inp, external=True) == [1]          # 2는 보냄, 3은 소속이 비었다
    assert withheld_affiliations(inp, external=False) == []
    inp.guests[1].send_affiliation = False
    assert withheld_affiliations(inp, external=True) == [1, 2]
    p, _ = _prompt(external=True, inp=inp)
    assert ALPHA not in _all_text(p) and BETA not in _all_text(p)
    assert guest_role_lines(inp.guests, {1, 2}) == "- 내빈:1(원장) — 축사\n- 내빈:2(처장) — 인사말씀"


def test_default_is_external_safe_side():
    """external을 넘기지 않으면 외부로 본다(소속을 보내지 않는 쪽)."""
    v = build_values("scenario", make_event(), _inputs())
    assert ALPHA not in v["facts"] and GAMMA_MC not in v["facts"]


def test_no_affiliation_section_when_nothing_withheld():
    inp = _inputs()
    for g in inp.guests:
        g.send_affiliation = True
    p, _ = _prompt(external=True, inp=inp)
    assert "## 내빈 소속 표식" not in p.system
    assert ALPHA in p.user and GAMMA_MC not in p.user     # 사회자 소속은 그래도 보내지 않는다


def test_mc_without_position_is_not_leaked():
    inp = _inputs()
    inp.mc = McInfo(affiliation=GAMMA_MC, position="")
    p, _ = _prompt(external=True, inp=inp)
    assert GAMMA_MC not in _all_text(p) and "| 사회자 | 직위 미입력 (소속·이름 자리는 표식) |" in p.user


def test_review_and_rewrite_stages():
    """시나리오는 초안만 있다(검토·재작성 단계 없음). 생기더라도 같은 values(prep.values)를 쓴다 — 아래 파이프라인 시험."""
    assert STAGES["scenario"] == frozenset({"draft"})
    _, v = _prompt(external=True)
    for stage in ("review", "rewrite"):
        with pytest.raises(PromptError):
            assemble("scenario", stage, {**v, "draft": "x", "feedback": "y"})


# ---- 끼움 ---------------------------------------------------------------------------

def _blocks(inp: ScenarioInputs | None = None):
    inp = inp or _inputs()
    ctx = BlockContext(event=make_event(), module_id="scenario", inputs=inp,
                       guest_names={1: "가상01", 2: "가상02", 3: "가상03"}, mc_name="가상04")
    return build_blocks(ctx).blocks


def test_affiliation_markers_are_filled_every_time():
    b = _blocks()
    assert b["소속:1"] == ALPHA and b["소속:2"] == BETA
    assert b["소속:3"] == "[확인 필요: 내빈 3 소속]"                     # 소속이 빈 내빈
    body = ("# 대본\n\n〔소속:1〕 관계자께 감사드립니다. 〔소속:1〕과 함께합니다.\n"
            "〔내빈:1〕님과 〔소속:3〕 여러분\n")
    ins = insert_blocks(body, b, wrap_boundaries=True)
    md = ins.markdown
    assert md.count(f"<!-- block:소속:1 sha=") == 2 and md.count(ALPHA) == 3   # 표식 두 번 + 내빈 블록 안
    assert "[확인 필요: 내빈 3 소속]" in md and "〔소속:" not in md
    assert not [f for f in check_blocks(md, ins.inserted) if f.level == "오류"]
    copy = insert_blocks(body, b, wrap_boundaries=False).markdown
    assert f"{ALPHA} 관계자께" in copy and "〔" not in copy


def test_unknown_or_bare_affiliation_marker_is_an_error():
    b = _blocks()
    body = "# 대본\n\n〔소속:9〕의 협조와 〔소속〕, 〔소속 1〕\n"
    ins = insert_blocks(body, b, wrap_boundaries=True)
    errs = [f for f in check_blocks(ins.markdown, ins.inserted) if f.level == "오류"]
    msgs = " ".join(f.message for f in errs)
    assert len(errs) == 3
    assert "〔소속:9〕이(가) 채워지지 않고 남아" in msgs
    assert "〔소속:n〕 꼴" in msgs and "〔소속:1〕 꼴로 써야" in msgs


def test_affiliation_marker_right_before_guest_marker_is_folded():
    body = "〔소속:1〕 〔내빈:1〕님께서 축사를 해 주시겠습니다. 〔소속:2〕 〔내빈:1〕님"
    assert gen.fold_affiliation_markers("scenario", body) == (
        "〔내빈:1〕님께서 축사를 해 주시겠습니다. 〔소속:2〕 〔내빈:1〕님")
    assert gen.fold_affiliation_markers("plan", body) == body


def test_invented_affiliation_before_guest_marker_is_flagged():
    raw = (f"| 축사 | {OMEGA} 〔내빈:1〕님께서 축사를 해 주시겠습니다. | |\n"
           "| 인사 | 먼저 〔내빈:2〕님께서 인사말씀을 해 주시겠습니다. | |\n"
           "| 소개 | 가상대학교의 〔내빈:3〕님, 본교 〔내빈:2〕님 |\n")
    got = check_affiliation_before_marker(raw)
    assert [(f.level, f.kind, f.excerpt, f.line) for f in got] == [
        ("주의", "내빈", OMEGA, 1), ("주의", "내빈", "가상대학교의", 3)]
    # 최종 원고(경계 주석) 꼴에서도 본다
    final = f"{OMEGA} <!-- block:내빈:1 sha=abcdef -->{ALPHA} 원장 가상01<!-- /block -->님"
    assert len(check_affiliation_before_marker(final)) == 1
    assert any("소속으로 보이는 말" in f.message for f in marker_findings("scenario", raw, _inputs()))
    assert marker_findings("plan", raw, None) == []


# ---- 명단 연결 ------------------------------------------------------------------------

def _att(**kw) -> Attendee:
    base = dict(id="a_000000000001", category="내빈", name="가상05", affiliation=ALPHA, position="원장")
    base.update(kw)
    return Attendee(**base)


def test_link_copies_send_affiliation_from_roster():
    roster = RosterFile(attendees=[_att(send_affiliation=True), _att(id="a_000000000002", name="가상06",
                                                                     affiliation=BETA, position="처장")])
    res = link(roster, ScenarioInputs(), PrivateNames())
    flags = {g.affiliation: g.send_affiliation for g in res.inputs.guests}
    assert flags == {ALPHA: True, BETA: False}


def test_prompt_inputs_follow_roster_for_linked_guests():
    inp = _inputs()                                       # 내빈 2는 시나리오에서 '보냄'을 켰다
    roster = RosterFile(attendees=[_att(guest_no=2, affiliation=BETA, send_affiliation=False),   # 명단은 끔 → 명단이 이긴다
                                   _att(id="a_000000000002", guest_no=1, send_affiliation=True)])
    ctx = SimpleNamespace(module_id="scenario", roster=roster, inputs=inp)
    eff = gen.prompt_inputs(ctx)
    assert {g.no: g.send_affiliation for g in eff.guests} == {1: True, 2: False, 3: False}
    assert withheld_affiliations(eff, external=True) == [2]
    assert inp.guests[1].send_affiliation is True          # 원본은 그대로
    assert gen.prompt_inputs(SimpleNamespace(module_id="scenario", roster=None, inputs=inp)) is inp


# ---- 파이프라인: 가짜 외부 공급자로 router까지 ------------------------------------------------

NAMES = {"guests": {"1": "가상01", "2": "가상02", "3": "가상03"}, "mc": "가상04", "mask": []}


async def _event(env) -> str:
    eid = await env.create_event(SHARING)
    r = await env.client.put(f"/api/events/{eid}/docs/scenario/inputs", json=_inputs().model_dump(mode="json"))
    assert r.status_code == 200, r.text
    r = await env.client.put(f"/api/events/{eid}/private/names", json=NAMES)
    assert r.status_code == 200, r.text
    return eid


def _draft_with_markers(req) -> str:
    return auto_draft(req) + (
        "\n\n〔소속:1〕 관계자 여러분과 〔소속:1〕에 감사드립니다. 〔소속:1〕 〔내빈:1〕님, 〔소속:3〕 여러분.\n")


def _sent(c) -> str:
    req = c[2]
    return req.system + "\n".join(m.content for m in req.messages)


async def test_external_request_body_has_no_withheld_affiliation(env):
    env.settings(default_provider="claude")
    eid = await _event(env)
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/mask-check", json={})
    assert r.status_code == 200 and r.json()["external"] and r.json()["affiliation_markers"] == 1
    env.script[("scenario", "draft")] = _draft_with_markers
    await env.run(eid, "scenario", {"names_confirmed": True})
    calls = env.calls("scenario")
    assert calls and all(c[3] == "claude" for c in calls)
    for c in calls:                                       # 실제로 공급자에 건넨 요청(가림 뒤)
        text = _sent(c)
        assert ALPHA not in text and GAMMA_MC not in text, c[1]
        assert "가상01" not in text and "가상04" not in text
        assert BETA in text and "〔소속:번호〕" in text
    doc = await env.doc(eid, "scenario")
    md = doc["markdown"]
    assert "〔소속:" not in md and "[확인 필요: 내빈 3 소속]" in md
    assert f"{ALPHA} 관계자 여러분과 " not in md          # 경계 주석 안에 들어갔다
    assert md.count(f"<!-- block:소속:1 sha=") == 2       # '〔소속:1〕 〔내빈:1〕'은 내빈 표식 하나로 줄었다
    assert f"{ALPHA} {ALPHA}" not in md and f"{ALPHA}<!-- /block --> <!-- block:내빈:1" not in md
    assert not [f for f in doc["findings"] if f["level"] == "오류"], doc["findings"]
    rec = doc["generations"][-1]
    assert rec["masked_counts"].get("소속") == 1          # 값 없이 건수만


async def test_onprem_request_body_is_unchanged(env):
    eid = await _event(env)
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/mask-check", json={})
    assert r.json()["external"] is False and r.json()["affiliation_markers"] == 0
    await env.run(eid, "scenario")
    for c in env.calls("scenario"):
        text = _sent(c)
        assert ALPHA in text and BETA in text and GAMMA_MC in text and "〔소속:번호〕" not in text
    rec = (await env.doc(eid, "scenario"))["generations"][-1]
    assert "소속" not in rec["masked_counts"]


async def test_review_and_rewrite_requests_reuse_prompt_values(env, monkeypatch):
    """검토·재작성 지침은 prep.values(초안과 같은 사실 묶음)로 조립한다 — 외부면 소속이 빠진 값."""
    s = env.settings(default_provider="claude")
    eid = await _event(env)
    ctx = load_context(EventStore(env.root), s, env.cfg, eid, "scenario", today=TODAY)
    prep = gen.prepare(ctx, GenerateRequest())
    assert prep.withheld_affiliations == [1] and AFFILIATION_SECTION in prep.sections
    seen: list[tuple[str, dict, set]] = []

    def spy(module_id, stage, values, *, sections=(), **kw):
        seen.append((stage, dict(values), set(sections)))
        return SimpleNamespace(system="", messages=lambda: [{"role": "user", "content": "x"}])

    monkeypatch.setattr(gen, "assemble", spy)
    monkeypatch.setattr(gen, "GenRequest", lambda **kw: kw)
    gen.review_request(prep, "〔소속:1〕 원고")
    gen.rewrite_request(prep, "〔소속:1〕 원고", "고칠 점")
    assert [x[0] for x in seen] == ["review", "rewrite"]
    for _, values, sections in seen:
        assert ALPHA not in "".join(str(x) for x in values.values()) and GAMMA_MC not in values["facts"]
        assert AFFILIATION_SECTION in sections


# ---- 적대적 검토 회귀(2026-11-17) --------------------------------------------------------

def test_stale_roster_link_does_not_flip_send_affiliation():
    """명단 연결이 낡았으면(같은 번호를 받은 수동 내빈, 구분이 내빈·발표자가 아님, 불참) 명단 값을 쓰지 않는다."""
    inp = ScenarioInputs(guests=[Guest(no=1, affiliation=OMEGA, position="이사장"),
                                 Guest(no=2, affiliation=BETA, position="처장"),
                                 Guest(no=3, affiliation=ALPHA, position="원장")])
    roster = RosterFile(attendees=[
        _att(guest_no=1, send_affiliation=True),                                          # 소속이 다름 = 다른 사람
        _att(id="a_000000000002", guest_no=2, affiliation=BETA, category="참석자", send_affiliation=True),
        _att(id="a_000000000003", guest_no=3, attendance="불참", send_affiliation=True),
    ])
    eff = gen.prompt_inputs(SimpleNamespace(module_id="scenario", roster=roster, inputs=inp))
    assert {g.no: g.send_affiliation for g in eff.guests} == {1: False, 2: False, 3: False}
    assert withheld_affiliations(eff, external=True) == [1, 2, 3]


def test_program_affiliation_is_masked_for_withheld_guest():
    """진행표 '발표 소속'이 소속을 뺀 내빈의 소속과 같으면 외부 지침의 진행 순서 표에서도 표식 안내로 바꾼다."""
    from app.events.schema import ProgramItem
    ev = make_event(program=[
        ProgramItem(start="14:00", end="14:10", title="개회"),
        ProgramItem(start="14:10", end="15:00", title="발표 1", affiliation=ALPHA, topic="가상 주제"),
        ProgramItem(start="15:00", end="15:30", title="발표 2", affiliation=f"{BETA} 연구팀", topic="가상 주제2"),
    ])
    inp = _inputs()
    inp.guests[1].send_affiliation = False
    v = build_values("scenario", ev, inp, external=True)
    assert ALPHA not in v["facts"] and BETA not in v["facts"]
    assert "| 발표 1 | 소속:1 표식 |" in v["facts"] and "| 발표 2 | 소속:2 표식 연구팀 |" in v["facts"]
    vi = build_values("scenario", ev, inp, external=False)
    assert f"| 발표 1 | {ALPHA} |" in vi["facts"]          # 내부 공급자는 그대로


def _fold_fill(body: str) -> str:
    return insert_blocks(gen.fold_affiliation_markers("scenario", body), _blocks(), wrap_boundaries=False).markdown


@pytest.mark.parametrize("body", [
    "〔소속:1〕 원장 〔내빈:1〕님께 감사드립니다.",
    "〔소속:1〕의 〔내빈:1〕님께 감사드립니다.",
    "〔소속:1〕의 원장 〔내빈:1〕님께 감사드립니다.",
])
def test_affiliation_marker_with_word_or_particle_before_guest_is_folded(body):
    assert _fold_fill(body) == f"{ALPHA} 원장 가상01님께 감사드립니다."


@pytest.mark.parametrize("body", [
    "[소속:1] 관계자께 감사드립니다.",
    "소속:1 표식 관계자께 감사드립니다.",
    "〔소속:1 표식〕 관계자께 감사드립니다.",
])
def test_affiliation_marker_variants_are_normalized(body):
    assert _fold_fill(body) == f"{ALPHA} 관계자께 감사드립니다."


def test_malformed_affiliation_markers_block_export():
    from app.exporter.markdown import ExportPrepError, ensure_no_markers, leftover_markers
    md = "〔소속 1〕의 협조, 〔소속1〕, 〔소속：1〕, 〔소속〕 / [소속:2] / 소속:3 표식 / 〔내빈 1〕님\n"
    assert leftover_markers(md) == ["〔소속 1〕", "〔소속1〕", "〔소속：1〕", "〔소속〕", "〔내빈 1〕", "[소속:2]",
                                    "소속:3 표식"]
    with pytest.raises(ExportPrepError):
        ensure_no_markers("〔소속 1〕의 협조에 감사드립니다.\n")
    ensure_no_markers("〔별표 1〕 소속 기관 명단과 [확인 필요: 소속]\n")    # 표식이 아닌 글은 통과


@pytest.mark.parametrize("body,want", [
    ("〔내빈:1〕 원장님께서 축사를 해 주시겠습니다.", f"{ALPHA} 원장 가상01님께서 축사를 해 주시겠습니다."),
    (f"〔내빈:1〕 {ALPHA} 원장님", f"{ALPHA} 원장 가상01님"),
    ("〔사회자〕 팀원님", f"{GAMMA_MC} 팀원 가상04님"),
    ("〔내빈:1〕 원장단 여러분", f"{ALPHA} 원장 가상01 원장단 여러분"),      # 직위 뒤에 '님'이 아니면 그대로
])
def test_position_repeated_after_guest_marker_is_deduped(body, want):
    assert insert_blocks(body, _blocks(), wrap_boundaries=False).markdown == want
    wrapped = insert_blocks(body, _blocks(), wrap_boundaries=True).markdown
    assert "원장 원장" not in strip_all(wrapped) or "원장단" in body


def strip_all(md: str) -> str:
    from app.blocks import strip_boundaries
    return strip_boundaries(md)


@pytest.mark.parametrize("body", [
    f"{ALPHA} 〔내빈:1〕님께 감사드립니다.",          # 소속만 앞에 씀
    f"{ALPHA}의 〔내빈:1〕님께 감사드립니다.",        # 소속 + '의'
])
def test_affiliation_only_prefix_is_deduped(body):
    assert insert_blocks(body, _blocks(), wrap_boundaries=False).markdown == f"{ALPHA} 원장 가상01님께 감사드립니다."


def test_position_before_marker_is_not_flagged_as_affiliation():
    inp = _inputs()
    inp.guests[2].position = "책임연구원"
    raw = "| 발표 | 책임연구원 〔내빈:3〕님의 발표입니다. 선임연구원 〔내빈:3〕님 |\n"
    assert not [f for f in marker_findings("scenario", raw, inp) if "소속으로 보이는 말" in f.message]
    got = [f for f in marker_findings("scenario", f"{OMEGA} 〔내빈:1〕님\n", inp) if "소속으로 보이는 말" in f.message]
    assert got and "외부 AI에는" not in got[0].message


def test_remaining_affiliation_then_guest_marker_is_flagged():
    """줄이지 못한 '〔소속:n〕 … 〔내빈:n〕'(소속이 두 번 나옴)은 '주의'로 알린다 — 경계 주석 꼴에서도."""
    raw = "〔소속:1〕에서 오신 〔내빈:1〕님께 감사드립니다.\n"
    got = [f for f in marker_findings("scenario", raw, _inputs()) if "두 번" in f.message]
    assert len(got) == 1 and got[0].line == 1
    final = insert_blocks(raw, _blocks(), wrap_boundaries=True).markdown
    assert len([f for f in marker_findings("scenario", final, _inputs()) if "두 번" in f.message]) == 1
    ok = "〔소속:1〕의 협조에 감사드립니다. 〔내빈:2〕님께도 감사드립니다.\n"
    assert not [f for f in marker_findings("scenario", ok, _inputs()) if "두 번" in f.message]


def test_affiliation_section_allows_repeats_and_forbids_position_after_marker():
    p, _ = _prompt(external=True)
    sec = p.system.split("## 내빈 소속 표식", 1)[1]
    assert "여러 번 써도 된다" in sec and '"〔내빈:1〕님"(O)' in sec
