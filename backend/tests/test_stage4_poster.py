"""4단계 포스터(P) — 값 묶음·지침·저장소·생성 작업 시험(docs/stage4-design.md 2-1·2-5·2-6·2-7·9장).

AI는 대본 공급자, 렌더 검사는 가짜를 쓴다(실제 렌더는 test_stage4_poster_render.py). 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import asyncio
import re

import pytest

from app.contracts import PromoInputs, PromoIssue, Settings
from app.promo import convert as cv
from app.promo import generate as gen
from app.promo import store as ps
from app.promo import values as pv
from app.promo.sanitize import sanitize
from app.prompting import assemble
from promo_poster_support import (
    BAD, GOOD, PHONE, TITLE, TRUNCATED, VENUE, FakeJob, external_settings, fake_checker, good_inputs, install,
    make_event, onprem_settings, write_inputs,
)


@pytest.fixture
def ev(tmp_path):
    store, event, folder = make_event(tmp_path / "행사")
    return store, event, folder


# ---- 값 묶음(2-6, 3-1 '코드') ----------------------------------------------------------------------

def test_fact_values_format(ev):
    _, event, _ = ev
    v = pv.fact_values(event, good_inputs())
    assert v["일시"] == "2026. 12. 10.(목) 14:00~17:00"
    assert v["시간"] == "14:00~17:00"
    assert v["장소"] == VENUE and v["행사명"] == TITLE
    assert v["교명"] == "University of Ulsan"
    assert v["대상"] == "교직원(120명)"


def test_program_html_owner_off_by_default(ev):
    _, event, _ = ev
    html = pv.program_html(event, good_inputs())
    assert "14:20" in html and "사례 발표" in html and "가상01" not in html
    assert "가상01" in pv.program_html(event, good_inputs(show_program_owner=True))
    assert pv.program_html(event, good_inputs(show_program=False)) == ""
    assert "—" not in html   # 윤고딕에 없는 줄표를 쓰지 않는다


def test_brief_suggestion_strips_dates_and_places(ev):
    _, event, _ = ev
    s = pv.brief_suggestion(event)
    assert "12월" not in s and "2026" not in s and "가상관" not in s
    assert s.startswith("공유회")


@pytest.mark.parametrize("text,kind", [
    ("12월 10일 행사", "날짜"), ("2026. 12. 10. 열림", "날짜"), ("14:00 시작", "시각"), ("오후 2시 시작", "시각"),
    ("목요일 행사", "요일"), (f"문의 {PHONE}", "전화"), ("a@example.com 으로", "메일"),
    (f"{VENUE}에서", "장소"), (f"{TITLE} 안내", "행사명"),
])
def test_fact_leak_detected(ev, text, kind):
    _, event, _ = ev
    leak = pv.find_fact_leaks([("머리 문구", text)], event)
    assert ("머리 문구", kind) in leak.items
    with pytest.raises(pv.FactLeakError) as e:
        pv.check_fact_leak([("머리 문구", text)], event)
    assert e.value.code == "promo_fact_leak" and text not in str(e.value)


def test_fact_leak_clean_text_passes(ev):
    _, event, _ = ev
    assert pv.find_fact_leaks([("행사 성격 한 줄", "교직원 생성형 AI 업무 활용 사례 공유")], event).items == []


def test_prompt_has_no_facts_or_budget(ev):
    """외부로 나가는 요청에 행사명·장소·일시·문의 전화·발표자·예산이 원문으로 없다(완료 조건 5)."""
    _, event, _ = ev
    inp = good_inputs()
    vals = pv.prompt_values(event, inp, concept=pv.concepts_for(inp, 3)[0])
    p = assemble("poster", "draft", vals)
    text = p.system + "\n" + p.user
    for raw in (TITLE, VENUE, "2026. 12. 10", "14:00", PHONE, "가상01", "교직원(120명)", "교무처"):
        assert raw not in text, raw
    assert "{{행사명}}" in text and "| {{장소}} | 행사 장소 | 10 |" in text
    assert "교직원 생성형 AI 업무 활용 사례 공유" in text
    # 절대 단위 값을 주지 않는다(2-5 실측)
    assert not re.search(r"\d+\s*(mm|cm|pt)\b", text)
    assert "markdown" not in text.lower() and "## 행사 사실" not in text


def test_prompt_unconfirmed_brief_not_sent(ev):
    _, event, _ = ev
    vals = pv.prompt_values(event, good_inputs(brief_confirmed=False, brief="비밀스러운 한 줄"))
    assert vals["brief"] == "없음"


def test_concepts_default_and_user_first():
    assert [c[0] for c in pv.concepts_for(PromoInputs(), 3)] == ["단색 면 강조", "타이포 중심", "띠 구성"]
    assert pv.concepts_for(PromoInputs(concept="가상 지시"), 2)[0] == ("사용자 지시", "가상 지시")
    assert len(pv.concepts_for(PromoInputs(), 4)) == 4


def test_fill_refill_and_back_to_markers(ev):
    _, event, _ = ev
    vals = pv.fact_values(event, good_inputs())
    filled = pv.fill_markers("<p>{{일시}} · {{없는표식}}</p>{{식순표}}", vals, "<table></table>")
    assert '<span class="fact" data-fact="일시">2026. 12. 10.(목) 14:00~17:00</span>' in filled
    assert "{{없는표식}}" in filled and "<table></table>" in filled
    again = pv.refill_spans(filled, {**vals, "일시": "2027. 1. 5.(화) 10:00"})
    assert "2027. 1. 5.(화) 10:00" in again
    assert pv.to_markers(filled).startswith("<p>{{일시}}")


# ---- 저장소(2-1) -------------------------------------------------------------------------------

def _variant(event, folder, html=None, vid=None, **kw):
    res = sanitize(cvt(html or GOOD))
    rec = ps.PromoVariant(id=vid or ps.ds.new_generation_id("v"), created_at=ps.now(), file="", sha256="",
                          concept="가상", **kw)
    return ps.add_variant(event.id, folder, "poster", res.html, rec)


def cvt(text: str) -> str:
    return text.split("```html", 1)[1].rsplit("```", 1)[0] if "```html" in text else text


def test_add_variant_and_prune_keeps_chosen(ev):
    _, event, folder = ev
    first = _variant(event, folder)
    ps.choose(event, folder, "poster", first.id, values=pv.fact_values(event, good_inputs()))
    for _ in range(4):
        ps.add_variant(event.id, folder, "poster", sanitize(cvt(GOOD)).html,
                       ps.PromoVariant(id=ps.ds.new_generation_id("v"), created_at=ps.now(), file="", sha256="",
                                       concept="가상"), keep=2)
    meta = ps.read_meta(folder, "poster")
    ids = [v.id for v in meta.variants]
    assert first.id in ids and len(ids) == 3          # 최근 2개 + 대표
    assert len(list((folder / "outputs/poster/variants").glob("*.html"))) == 3


def test_choose_fills_facts_and_cas(ev):
    store, event, folder = ev
    v = _variant(event, folder)
    vals = pv.fact_values(event, good_inputs())
    meta = ps.choose(event, folder, "poster", v.id, values=vals)
    cur = ps.read_current(folder, "poster")
    assert '<span class="fact" data-fact="장소">' + VENUE in cur
    assert meta.chosen_variant == v.id and meta.generated_sha256 == ps.current_sha(folder, "poster")
    assert "@inputs" in meta.field_hashes
    with pytest.raises(ps.PromoConflict):
        ps.choose(event, folder, "poster", v.id, values=vals, base_sha256="0" * 64)


def test_user_edit_protected_and_preserved(ev):
    _, event, folder = ev
    a, b = _variant(event, folder), _variant(event, folder)
    vals = pv.fact_values(event, good_inputs())
    ps.choose(event, folder, "poster", a.id, values=vals)
    sha = ps.current_sha(folder, "poster")
    edited = ps.read_current(folder, "poster").replace("지금 신청하세요", "가상 문구로 고침")
    ps.save_current(event.id, folder, "poster", edited, sha)
    meta = ps.read_meta(folder, "poster")
    assert ps.user_edited(meta, ps.current_sha(folder, "poster"))
    with pytest.raises(ps.PromoConflict):
        ps.choose(event, folder, "poster", b.id, values=vals)
    ps.choose(event, folder, "poster", b.id, values=vals, replace_current=True)
    kept = folder / "outputs/poster/current.u_1.html"
    assert kept.is_file() and "가상 문구로 고침" in kept.read_text(encoding="utf-8")
    assert not ps.user_edited(ps.read_meta(folder, "poster"), ps.current_sha(folder, "poster"))


def test_save_current_conflict(ev):
    _, event, folder = ev
    v = _variant(event, folder)
    ps.choose(event, folder, "poster", v.id, values=pv.fact_values(event, good_inputs()))
    with pytest.raises(ps.PromoConflict):
        ps.save_current(event.id, folder, "poster", "<main></main>", "0" * 64)


def test_roles_table_keeps_inner_markup_and_locks_facts(ev):
    _, event, folder = ev
    v = _variant(event, folder)
    ps.choose(event, folder, "poster", v.id, values=pv.fact_values(event, good_inputs()))
    cur = ps.read_current(folder, "poster")
    roles = ps.roles_of(cur)
    title = [r for r in roles if r.role == "title"]
    assert [r.text for r in title] == ["AI", " 활용", TITLE]
    assert title[0].locked is False and title[2].locked is True
    facts = [r for r in roles if r.role == "facts"]
    assert any(r.locked and r.text == VENUE for r in facts) and any(not r.locked and "일시" in r.text for r in facts)
    prog = [r for r in roles if r.role == "program"]
    assert prog and prog[0].locked                 # 식순표 표식 조각
    new = ps.apply_roles(cur, [{"role": "title", "index": 0, "part": 1, "text": "활용 이야기"},
                               {"role": "eyebrow", "index": 0, "part": 1, "text": "경험"}])
    assert '<span data-em>AI</span> 활용 이야기<br>' in new and "<strong>경험</strong>" in new
    with pytest.raises(ps.PromoInvalid):
        ps.apply_roles(cur, [{"role": "title", "index": 0, "part": 2, "text": "다른 행사"}])
    with pytest.raises(ps.PromoInvalid):
        ps.apply_roles(cur, [{"role": "title", "index": 3, "part": 0, "text": "없는 칸"}])
    with pytest.raises(ps.PromoInvalid):
        ps.apply_roles(cur, [{"role": "cta", "index": 0, "part": 0, "text": "{{장소}}"}])
    # 스타일 속 '>'(자식 선택자)는 조각으로 읽지 않는다
    assert ps.roles_of("<style>main > p{color:red}</style><main data-role=\"poster\"><p data-role=\"cta\">가</p></main>")[0].text == "가"


def test_overrides_need_same_markers(ev):
    _, event, folder = ev
    v = _variant(event, folder)
    ps.choose(event, folder, "poster", v.id, values=pv.fact_values(event, good_inputs()))
    meta = ps.set_overrides(event.id, folder, "poster", "w16x9", [{"role": "title", "index": 0, "text": "{{행사명}}"}])
    assert meta.overrides["w16x9"] == {"title#0": "{{행사명}}"}
    with pytest.raises(ps.PromoInvalid):
        ps.set_overrides(event.id, folder, "poster", "w16x9", [{"role": "title", "index": 0, "text": "표식 없는 제목"}])
    with pytest.raises(ps.PromoInvalid):
        ps.set_overrides(event.id, folder, "poster", "w16x9", [{"role": "facts", "index": 0, "text": "가"}])
    meta = ps.set_overrides(event.id, folder, "poster", "w16x9", [{"role": "title", "index": 0, "text": ""}])
    assert "w16x9" not in meta.overrides


def test_format_variant_pin(ev):
    _, event, folder = ev
    v = _variant(event, folder)
    assert ps.set_format_variant(event.id, folder, "poster", "w16x9", v.id).format_variants == {"w16x9": v.id}
    with pytest.raises(ps.PromoNotFound):
        ps.set_format_variant(event.id, folder, "poster", "w16x9", "v_없는시안0000")
    assert ps.set_format_variant(event.id, folder, "poster", "w16x9", None).format_variants == {}


def test_export_names_and_path_escape(ev):
    _, _, folder = ev
    d = ps.exports_dir(folder, "poster")
    d.mkdir(parents=True)
    (d / "포스터_A4세로_2026-12-10_01.pdf").write_bytes(b"%PDF")
    assert ps.next_stem(folder, "poster", "포스터_A4세로_2026-12-10", (".pdf", ".png")) == "포스터_A4세로_2026-12-10_02"
    assert ps.resolve_file(folder, "poster", "포스터_A4세로_2026-12-10_01.pdf").name.endswith("_01.pdf")
    for bad in ("../meta.json", "..", ".hidden.pdf", "없는파일.pdf", "a/b.pdf"):
        with pytest.raises(ps.PromoNotFound):
            ps.resolve_file(folder, "poster", bad)


# ---- 생성 작업(2-5·2-7·7-4) -------------------------------------------------------------------

def _prep(event, folder, settings=None, **kw):
    checker = kw.pop("checker", None) or fake_checker()
    p = gen.prepare(event, folder, "poster", settings or onprem_settings(), **kw)
    p.checker = checker
    return p


def test_prepare_requires_confirmed_brief(ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs(brief_confirmed=False))
    with pytest.raises(gen.PromoError) as e:
        gen.prepare(event, folder, "poster", onprem_settings())
    assert "행사 성격" in e.value.message


def test_prepare_fact_leak_422(ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs(headline="12월 10일에 만나요"))
    with pytest.raises(pv.FactLeakError):
        gen.prepare(event, folder, "poster", onprem_settings())


def test_prepare_mask_check_for_external(ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs(concept="가상홍길 교수님 발표를 크게"))
    with pytest.raises(gen.PromoError) as e:
        gen.prepare(event, folder, "poster", external_settings())
    assert e.value.code == "mask_check" and e.value.detail
    p = gen.prepare(event, folder, "poster", external_settings(), names_confirmed=True)
    assert p.provider.locality == "external"


def test_run_three_variants_sequential(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    log, state = install(monkeypatch, [GOOD, GOOD, GOOD])
    prep = _prep(event, folder)
    job = FakeJob()
    out = asyncio.run(gen.run(prep, job, None))
    assert len(out.variant_ids) == 3 and not out.failed
    assert state["max"] == 1                              # 번호표 하나, 순차(질문 7)
    for req in log:
        assert req.thinking is False and req.max_tokens == 9000 and req.temperature == 0.8
        assert TITLE not in req.system + req.messages[0].content
    meta = ps.read_meta(folder, "poster")
    assert [v.concept for v in meta.variants] == ["단색 면 강조", "타이포 중심", "띠 구성"]
    assert all(v.rewrites == 0 and v.origin == "draft" for v in meta.variants)
    for v in meta.variants:
        assert ps.thumb_path(folder, "poster", v.id).is_file()
        assert "{{행사명}}" in ps.read_variant(folder, "poster", v.id)       # 생성본은 표식 그대로
    assert [s for s, _ in job.states].count("drafting") == 3 and job.released == 1
    assert meta.chosen_variant is None                    # 새 시안은 대표를 바꾸지 않는다


def test_contract_violation_rewrites_once_without_facts(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    log, _ = install(monkeypatch, [BAD, GOOD])
    prep = _prep(event, folder, count=1)
    out = asyncio.run(gen.run(prep, FakeJob(), None))
    assert len(log) == 2
    rw = log[1].messages[0].content
    assert "## 고칠 점" in rw and "슬롯" in rw and "토큰" in rw
    fb = rw.split("## 고칠 점", 1)[1]
    for raw in (TITLE, VENUE, PHONE, "2026. 12"):
        assert raw not in fb
    v = ps.read_meta(folder, "poster").variants[0]
    assert v.rewrites == 1 and "slot_count" in v.rewrite_reasons and "abs_unit" in v.rewrite_reasons
    assert out.trace[0]["picked"] == "rewrite"


def test_rewrite_limit_one_and_remaining_findings(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    log, _ = install(monkeypatch, [BAD, BAD])
    asyncio.run(gen.run(_prep(event, folder, count=1), FakeJob(), None))
    assert len(log) == 2                                  # 재작성 상한 1회
    side = ps.read_side(folder, "poster", ps.read_meta(folder, "poster").variants[0].id)
    kinds = {(f.level, f.kind) for f in side.findings}
    assert ("오류", "슬롯") in kinds and ("주의", "토큰") in kinds


def test_truncated_then_truncated_fails_only_that_variant(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    log, _ = install(monkeypatch, [(TRUNCATED, "length"), (TRUNCATED, "stop"), GOOD])
    out = asyncio.run(gen.run(_prep(event, folder, count=2), FakeJob(), None))
    assert len(out.variant_ids) == 1 and len(out.failed) == 1
    assert "잘렸거나" in log[1].system or "잘렸" in log[1].system   # 다시 쓰라는 덧붙임


def test_truncated_finish_reason_length_detected(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    install(monkeypatch, [(GOOD, "length"), GOOD])
    asyncio.run(gen.run(_prep(event, folder, count=1), FakeJob(), None))
    v = ps.read_meta(folder, "poster").variants[0]
    assert v.rewrites == 1 and v.rewrite_reasons == ["truncated"] and v.finish_reason == "stop"


def test_render_violation_triggers_rewrite(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    log, _ = install(monkeypatch, [GOOD, GOOD])
    chk = fake_checker(by_call=[[PromoIssue(check="fit_failed", where="page", value=8, limit=8)], []])
    asyncio.run(gen.run(_prep(event, folder, count=1, checker=chk), FakeJob(), None))
    v = ps.read_meta(folder, "poster").variants[0]
    assert len(log) == 2 and v.rewrite_reasons == ["fit_failed"]


def test_all_failed_raises(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    install(monkeypatch, [("잡담", "stop")] * 4)
    with pytest.raises(Exception) as e:
        asyncio.run(gen.run(_prep(event, folder, count=1), FakeJob(), None))
    assert "하나도" in str(e.value)


def test_revise_makes_new_variant_not_chosen(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    v = _variant(event, folder)
    vals = pv.fact_values(event, good_inputs())
    ps.choose(event, folder, "poster", v.id, values=vals)
    log, _ = install(monkeypatch, [GOOD])
    prep = _prep(event, folder, mode="revise", request="제목 더 크게, 부제 작게")
    asyncio.run(gen.run(prep, FakeJob(), None))
    msg = log[0].messages[0].content
    assert "제목 더 크게" in msg and "{{장소}}" in msg and VENUE not in msg   # 원고는 표식으로 되돌려 보낸다
    meta = ps.read_meta(folder, "poster")
    assert meta.chosen_variant == v.id and meta.variants[-1].origin == "revise"
    assert ps.has_newer_generation(meta)


def test_revise_request_fact_leak(ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    with pytest.raises(pv.FactLeakError):
        gen.prepare(event, folder, "poster", onprem_settings(), mode="revise", request=f"{VENUE}를 크게")


def test_format_ai_pins_format(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    v = _variant(event, folder)
    ps.choose(event, folder, "poster", v.id, values=pv.fact_values(event, good_inputs()))
    log, _ = install(monkeypatch, [GOOD])
    prep = _prep(event, folder, mode="format_ai", format_id="w16x9")
    asyncio.run(gen.run(prep, FakeJob(), None))
    assert "16:9" in log[0].system and "1.78:1" in log[0].system
    meta = ps.read_meta(folder, "poster")
    new = meta.variants[-1]
    assert new.origin == "format_ai" and new.for_format == "w16x9" and meta.format_variants["w16x9"] == new.id
    assert not ps.has_newer_generation(meta)             # 판형 전용 시안은 '새 시안'으로 세지 않는다


def test_format_ai_needs_chosen(ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    with pytest.raises(gen.PromoError) as e:
        gen.prepare(event, folder, "poster", onprem_settings(), mode="format_ai", format_id="w16x9")
    assert e.value.code == "promo_no_variant" and e.value.status == 409


# ---- 판형 변환 문서(2-7) ------------------------------------------------------------------------

def test_build_doc_same_ratio_uses_variant_css_else_template(ev):
    _, event, _ = ev
    s = Settings()
    facts = cv.facts_for(event, cv.ensure_signature(event, good_inputs()))
    html = sanitize(cvt(GOOD)).html
    a3 = cv.build_doc(html, cv.pf.get_format("a3_p"), facts, settings=s)
    assert a3.template is False and "font-size:var(--fs-display)" in a3.doc.content
    assert VENUE in a3.doc.content and 'data-slot="qr"' in a3.doc.content and "<svg" in a3.doc.content
    w = cv.build_doc(html, cv.pf.get_format("w16x9"), facts, settings=s)
    assert w.template is True and 'class="ft ft-landscape"' in w.doc.content
    assert "<strong>사례</strong>" in w.doc.content and "<span data-em>AI</span>" in w.doc.content
    # 절대 단위가 남은 시안은 같은 비율 판형에도 틀(2-7)
    bad = sanitize(cvt(GOOD).replace("padding:var(--safe)", "padding:12mm")).html
    assert cv.build_doc(bad, cv.pf.get_format("a3_p"), facts, settings=s).template is True
    # 판형별 문구 덮어쓰기는 틀로
    o = cv.build_doc(html, cv.pf.get_format("a3_p"), facts, settings=s, overrides={"title#0": "{{행사명}}"})
    assert o.template is True


def test_variant_doc_hides_qr_and_program_when_absent(ev):
    _, event, _ = ev
    facts = cv.facts_for(event, cv.ensure_signature(event, good_inputs(qr_url=None, show_program=False)))
    b = cv.build_variant_doc(sanitize(cvt(GOOD)).html, cv.pf.get_format("a4_p"), facts, settings=Settings())
    assert b.slots == ["logo"] and set(b.optional) == {"qr", "program"}
    assert '[data-slot="qr"]{display:none!important}' in b.doc.extra_css
    assert "{{식순표}}" not in b.doc.content


# ---- 실측(2026-11-17)에서 더한 검사 ---------------------------------------------------------------

NESTED = GOOD.replace('<p data-role="eyebrow">', '<div data-role="deco"><p data-role="eyebrow">') \
    .replace('{{행사명}}</h1>', '{{행사명}}</h1></div>')


def test_nested_role_is_rewrite_reason(monkeypatch, ev):
    """deco 띠 안에 제목·머리말을 넣은 시안(실측 run2) — 판형 틀이 제목을 옮기지 못하므로 재작성."""
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    assert gen.nested_role_violations(sanitize(cvt(NESTED)).body)[0].value == 2
    assert gen.nested_role_violations(sanitize(cvt(GOOD)).body) == []
    log, _ = install(monkeypatch, [NESTED, GOOD])
    asyncio.run(gen.run(_prep(event, folder, count=1), FakeJob(), None))
    v = ps.read_meta(folder, "poster").variants[0]
    assert v.rewrite_reasons == ["role_nested"] and "나란히" in log[1].messages[0].content


def test_rewrite_feedback_lists_overflow_spots_without_facts(monkeypatch, ev):
    _, event, folder = ev
    write_inputs(folder, good_inputs())
    log, _ = install(monkeypatch, [GOOD, GOOD])
    chk = fake_checker(by_call=[[PromoIssue(check="page_overflow", where="page", value=23),
                                 PromoIssue(check="text_spills", where="facts", value=4),
                                 PromoIssue(check="fit_failed", where="page", value=2, limit=8)], []])
    asyncio.run(gen.run(_prep(event, folder, count=1, checker=chk), FakeJob(), None))
    fb = log[1].messages[0].content.split("## 고칠 점", 1)[1]
    assert "넘침·겹침 위치: 판 전체(page_overflow 23), 사실 줄 블록(text_spills 4)" in fb
    assert "고치는 법" in fb and "--fs-display" in fb
    for raw in (TITLE, VENUE, PHONE):
        assert raw not in fb


def test_variant_doc_puts_deco_behind_text(ev):
    _, event, _ = ev
    facts = cv.facts_for(event, cv.ensure_signature(event, good_inputs()))
    b = cv.build_variant_doc(sanitize(cvt(GOOD)).html, cv.pf.get_format("a4_p"), facts, settings=Settings())
    assert '[data-role="deco"]{z-index:-1!important' in b.doc.extra_css and "isolation:isolate" in b.doc.extra_css
