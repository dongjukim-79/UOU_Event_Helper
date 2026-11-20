"""질문 6 — 시나리오 내빈 소속(docs/stage3-design.md 2-7·10장).

2026-11-20 대표 결정 D3·D4: 학내/학외 구분과 가림이 없어 '외부 공급자에 소속을 보내지 않는' 변형(〔소속:n〕 표식으로
알리기, '소속도 보냄' 선택)을 없앴다. 지침은 어느 공급자에도 소속·직위를 모두 싣는다.
코드가 끼우는 〔소속:n〕 표식(옛 원고·AI가 쓴 경우)은 그대로 받으므로 끼움·줄이기·검사 시험은 남긴다.
값은 모두 지어낸 것이다(이름 '가상0n', 기관 '가상기관…').
"""
from __future__ import annotations

import pytest

from app.blocks import check_blocks, insert_blocks
from app.blocks.generators import BlockContext, build_blocks
from app.checks.guests import check_affiliation_before_marker, marker_findings
from app.contracts import Guest, McInfo, ScenarioInputs
from app.pipeline import generate as gen
from app.prompting import STAGES, PromptError, assemble, build_values, select_sections
from app.prompting.values import guest_role_lines

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING, auto_draft
from tests.test_prompting import make_event

ALPHA, BETA, GAMMA_MC, OMEGA = "가상기관알파", "가상기관베타", "가상기관감마팀", "가상오메가재단"


def _inputs() -> ScenarioInputs:
    return ScenarioInputs(
        national_ceremony="약식",
        mc=McInfo(affiliation=GAMMA_MC, position="팀원"),
        guests=[
            Guest(no=1, affiliation=ALPHA, position="원장", group="외부", rank=2, role="축사"),
            Guest(no=2, affiliation=BETA, position="처장", group="외부", rank=1, role="인사말씀"),
            Guest(no=3, affiliation="", position="교수", group="발표자", rank=1),
        ],
    )


def _prompt(inp: ScenarioInputs | None = None):
    ev = make_event()
    inp = inp or _inputs()
    sections = select_sections("scenario", ev, inp)
    values = build_values("scenario", ev, inp)
    return assemble("scenario", "draft", values, sections=sections), values


def _all_text(p) -> str:
    return p.system + "\n".join(m.content for m in p.messages())


# ---- 지침 본문 ----------------------------------------------------------------------

def test_prompt_sends_affiliations_and_positions():
    p, v = _prompt()
    text = _all_text(p)
    for s in (ALPHA, BETA, GAMMA_MC):
        assert s in text
    assert "| 내빈:1 | 가상기관알파 | 원장 | 외부 |" in p.user
    assert f"| 사회자 | {GAMMA_MC} 팀원 (이름 자리는 표식) |" in p.user
    assert "〔소속:" not in p.system and "소속:1 표식" not in text and "## 내빈 소속 표식" not in p.system
    assert "- 내빈:1(가상기관알파 원장) — 축사" in p.system
    assert guest_role_lines(_inputs().guests) == "- 내빈:1(가상기관알파 원장) — 축사\n- 내빈:2(가상기관베타 처장) — 인사말씀"
    # 표식 뒤 직위 금지 규칙은 내빈 구획에 남는다
    assert '"〔내빈:1〕님"(O)' in p.system
    assert "send_affiliation" not in Guest.model_fields


def test_review_and_rewrite_stages():
    """시나리오는 초안만 있다(검토·재작성 단계 없음). 생기더라도 같은 values(prep.values)를 쓴다 — 아래 파이프라인 시험."""
    assert STAGES["scenario"] == frozenset({"draft"})
    _, v = _prompt()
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


# ---- 파이프라인: 가짜 공급자로 router까지 ------------------------------------------------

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


@pytest.mark.parametrize("provider", ["dgx", "claude"])
async def test_request_body_has_affiliations_for_any_provider(env, provider):
    env.settings(default_provider=provider)
    eid = await _event(env)
    env.script[("scenario", "draft")] = _draft_with_markers
    await env.run(eid, "scenario")
    calls = env.calls("scenario")
    assert calls and all(c[3] == provider for c in calls)
    for c in calls:
        text = _sent(c)
        assert ALPHA in text and BETA in text and GAMMA_MC in text and "〔소속:번호〕" not in text
        assert "가상01" not in text and "가상04" not in text      # 이름은 표식 설계로 나가지 않는다
    doc = await env.doc(eid, "scenario")
    md = doc["markdown"]
    # AI가 쓴 〔소속:n〕은 그대로 끼운다(옛 원고·AI 표식)
    assert "〔소속:" not in md and "[확인 필요: 내빈 3 소속]" in md
    assert md.count("<!-- block:소속:1 sha=") == 2
    assert "masked_counts" not in doc["generations"][-1]


# ---- 적대적 검토 회귀(2026-11-17) --------------------------------------------------------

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


