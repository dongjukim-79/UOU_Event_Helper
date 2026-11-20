"""4단계 검토 결함 회귀 시험(2026-11-17 검토 27건 중 고친 것). 값은 모두 지어낸 것이다(052-000-0000, example.com, 가상NN).

브라우저가 필요한 렌더 시험은 기존 렌더 시험처럼 브라우저·글꼴이 없으면 건너뛴다.
"""
from __future__ import annotations

import asyncio
import io
import random
import re
import threading
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import changes as ch
from app import settings as settings_mod
from app.checks import promo as cp
from app.contracts import (
    PROMO_FORMATS, BannerInputs, BannerItem, OrderSheet, PromoExport, PromoFormatResult, PromoSignature, Settings,
)
from app.events.schema import ProgramItem
from app.exporter.pdf import find_browser
from app.main import HEADER, create_app
from app.promo import banner as bn
from app.promo import contract_check as cc
from app.promo import convert as cv
from app.promo import formats as pf
from app.promo import generate as gen
from app.promo import order as po
from app.promo import poster_api
from app.promo import render as R
from app.promo import signature as sg
from app.promo import slides as S
from app.promo import store as ps
from app.promo import values as pv
from app.promo.sanitize import sanitize, sanitize_css, sanitize_style_attr, tokenize

from promo_poster_support import (   # noqa: E402 — tests/ 경로(conftest)
    GOOD, PHONE, TRUNCATED, VENUE, FakeJob, external_settings, fake_checker, good_inputs, install, make_event,
    onprem_settings, write_inputs,
)

EVIL = "evil.example.com"


def _chosen(tmp_path, monkeypatch, reply: str = GOOD):
    """지어낸 행사 + 시안 하나를 만들어 대표로 고른다."""
    _, event, folder = make_event(tmp_path)
    write_inputs(folder, good_inputs())
    install(monkeypatch, [reply])
    p = gen.prepare(event, folder, "poster", onprem_settings(), mode="draft", count=1)
    p.checker = fake_checker()
    out = asyncio.run(gen.run(p, FakeJob(), None))
    ps.choose(event, folder, "poster", out.variant_ids[0], values=pv.fact_values(event, good_inputs()))
    return event, folder, out.variant_ids[0]


def _edit_current(event, folder, old: str, new: str) -> None:
    cur = ps.read_current(folder, "poster")
    assert old in cur
    res = sanitize(cur.replace(old, new))
    ps.save_current(event.id, folder, "poster", res.html, ps.current_sha(folder, "poster"),
                    findings=cc.to_findings(gen.static_violations(res)))


# ---- 1·8 말로 고치기: 현재본 글자도 사실 원문 검사·이름 후보 확인 ------------------------------------------

def test_revise_checks_current_text_for_fact_leak(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)
    _edit_current(event, folder, "지금 신청하세요", f"{VENUE}에서 만나요")
    log, _ = install(monkeypatch, [GOOD])
    with pytest.raises(pv.FactLeakError) as ei:
        gen.prepare(event, folder, "poster", external_settings(), mode="revise", request="제목을 더 크게",
                    names_confirmed=True)
    assert ("대표 시안 문구", "장소") in ei.value.leak.items
    assert not log        # 아무것도 보내지 않았다


def test_revise_checks_current_text_for_dates(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)
    _edit_current(event, folder, "지금 신청하세요", "12월 10일에 만나요")
    with pytest.raises(pv.FactLeakError) as ei:
        gen.prepare(event, folder, "poster", onprem_settings(), mode="revise", request="제목을 더 크게")
    assert any(k == "날짜" for _, k in ei.value.leak.items)


def test_revise_name_gate_sees_current_text(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)
    _edit_current(event, folder, "지금 신청하세요", "가상인 교수 특강")
    with pytest.raises(gen.PromoError) as ei:
        gen.prepare(event, folder, "poster", external_settings(), mode="revise", request="제목을 더 크게")
    assert ei.value.code == "mask_check" and "가상인" in ei.value.message
    # 확인하면 보낸다(온프레미스는 묻지 않는다)
    gen.prepare(event, folder, "poster", external_settings(), mode="revise", request="제목을 더 크게",
                names_confirmed=True)
    gen.prepare(event, folder, "poster", onprem_settings(), mode="revise", request="제목을 더 크게")


def test_html_outgoing_texts_skip_css_and_markers():
    got = pv.html_outgoing_texts('<style>.t{line-height:1.2}</style><main><h1 aria-label="가상 머리">{{행사명}}</h1>'
                                 '<p>함께 나눠요</p></main>')
    assert len(got) == 1 and "1.2" not in got[0][1] and "{{" not in got[0][1]
    assert "함께 나눠요" in got[0][1] and "가상 머리" in got[0][1]
    assert pv.html_outgoing_texts("") == []


# ---- 2·3 정제기: SVG 표현 속성 이스케이프·주석으로 이어 붙이기 --------------------------------------------------

@pytest.mark.parametrize("value", [
    "\\75 rl(https://evil.example.com/f.svg#a)", "u\\rl(https://evil.example.com/f.svg#a)",
    "\\55 RL(//evil.example.com/f)", "url( 'https://evil.example.com/x' )",
])
def test_svg_presentation_attr_url_escape_removed(value):
    r = sanitize(f'<main>{{{{행사명}}}}<svg><rect fill="{value}" stroke="{value}"/></svg></main>')
    assert EVIL not in r.html and r.removed.get("external") == 2


def test_svg_presentation_attr_local_ref_kept():
    r = sanitize('<main>{{행사명}}<svg><rect fill="url(#g)" stroke="#000"/></svg></main>')
    assert 'fill="url(#g)"' in r.html and 'stroke="#000"' in r.html


SPLICE = [
    "main{background-image:url/" + "/**/" + "*X*" + "/**/" + "/(https://evil.example.com/bg.png)}",
    "main{background:url/**/(//evil.example.com/c)}",
    "@/**/import 'https://evil.example.com/i.css';main{color:red}",
    "main{background:u/**/rl(https://evil.example.com/a)}",
    "main{background:\\75/**/rl(https://evil.example.com/a)}",
    "main{width:1/**/e3px;background:url/**//**/(https://evil.example.com/a)}",
]


def _external_left(css: str) -> bool:
    for t in tokenize(css):
        if t.kind == "url" and not t.value.strip().startswith("#"):
            return True
        if t.kind == "func" and t.value.lower() == "url":
            return True
    from app.promo.sanitize import parse_stylesheet
    if any(r.kind == "at" and r.at != "media" for r in parse_stylesheet(css)):    # 최상위 at-rule(@import 등)
        return True
    return EVIL in css and "url(" in css.replace(" ", "").lower()


@pytest.mark.parametrize("css", SPLICE)
def test_comment_splice_does_not_rebuild_url(css):
    first = sanitize_css(css)
    second = sanitize_css(first)
    third = sanitize_css(second)
    for out in (first, second, third):
        assert not _external_left(out), out
    assert first == second == third        # 정제는 멱등이다


def test_style_attr_comment_splice():
    out = sanitize_style_attr("background:url/**/(//evil.example.com/c);color:var(--t-fg)")
    assert not _external_left(out) and "color:var(--t-fg)" in out
    assert sanitize_style_attr(out) == out


def test_sanitize_fuzz_idempotent_no_external():
    rnd = random.Random(20261117)
    parts = ["url", "/", "*", "/**/", "(", ")", "https://evil.example.com/a", "@", "import", "\\75 ", "u", "rl",
             "'", " ", ":", ";", "{", "}", "main", "background", "e3", "1", "-", "#", "x", "%"]
    for _ in range(600):
        body = "".join(rnd.choice(parts) for _ in range(rnd.randint(3, 18)))
        css = "main{background:" + body + "}"
        a = sanitize_css(css)
        b = sanitize_css(a)
        assert b == sanitize_css(b), css
        assert not _external_left(b), (css, b)


def test_bundle_html_has_resource_csp_and_fs_scale(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)
    s = onprem_settings()
    plans = cv.plan_formats(event, folder, "poster", ["a4_p"], settings=s, inputs=good_inputs())
    font = R.fonts_for_outputs(s)[0]
    page = zipfile.ZipFile(io.BytesIO(cv.html_bundle(plans[0].built, font, settings=s, fs_scale=0.78))) \
        .read("index.html").decode()
    assert "--fs-scale:0.78" in page and "img-src 'self' file: data:" in page and "default-src 'none'" in page
    assert R.SHELL_CSP not in page


# ---- 4·7 출력 뒤에도 정적 검사·덮어쓰기 검사가 남는다 -----------------------------------------------------------

def test_static_findings_survive_render_record(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)
    _edit_current(event, folder, "지금 신청하세요", "제3회 2025 WORKSHOP · AI · LAB")
    inputs = cv.ensure_signature(event, good_inputs())
    meta = ps.read_meta(folder, "poster")
    before = poster_api.view_findings(event, folder, "poster", inputs, meta)
    assert any(f.kind == "표식" for f in before) and any(f.kind == "교명" for f in before)
    plans = cv.plan_formats(event, folder, "poster", ["a4_p"], settings=onprem_settings(), inputs=inputs)
    assert any(f.kind == "표식" for f in plans[0].static)
    # 렌더 결과만으로 meta.findings를 바꿔도(옛 기록 포함) 화면에는 정적 위반이 남는다
    ps.record_render(event, folder, "poster", results=[], exports=[], findings=[], moves={})
    after = poster_api.view_findings(event, folder, "poster", inputs, ps.read_meta(folder, "poster"))
    assert any(f.kind == "표식" for f in after) and any(f.kind == "교명" for f in after)


def test_override_digits_are_reported(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)
    ps.set_overrides(event.id, folder, "poster", "a4_l", [{"role": "title", "index": 0, "text": "제3회 {{행사명}}"}])
    inputs = cv.ensure_signature(event, good_inputs())
    view = poster_api.view_findings(event, folder, "poster", inputs, ps.read_meta(folder, "poster"))
    hit = [f for f in view if "문구 덮어쓰기" in f.message]
    assert hit and hit[0].kind == "표식" and "A4 가로" in hit[0].message
    plans = cv.plan_formats(event, folder, "poster", ["a4_l"], settings=onprem_settings(), inputs=inputs)
    assert any("문구 덮어쓰기" in f.message for f in plans[0].static)
    assert cc.override_findings({"cta#0": "{{신청}} 지금 신청"}, "A4 가로") == []


def test_fact_mismatch_time_and_venue(tmp_path):
    _, event, _ = make_event(tmp_path)
    vals = pv.fact_values(event, good_inputs())
    ok = f"{vals['행사명']} {vals['일시']} {vals['장소']} 14:20 사례 발표 {vals['문의']}"
    assert not [f for f in cp.visible_text_findings(ok, event, values=vals) if f.kind in ("근거 없는 시각", "확인 필요")]
    bad = ok + " 15:00 개막 · 가상관 2층 소강당"
    got = cp.visible_text_findings(bad, event, values=vals)
    t = [f for f in got if f.kind == "근거 없는 시각"]
    v = [f for f in got if f.kind == "확인 필요"]
    assert t and t[0].level == "오류" and "15:00" in t[0].message
    assert v and v[0].level == "주의"


# ---- 5·6 표식 밖 글자: 아무 data-fact·CSS content ----------------------------------------------------------

def test_any_data_fact_does_not_hide_digits():
    body = GOOD.split("```html\n")[1].split("```")[0]
    sneaky = body.replace("지금 신청하세요", '<span data-fact="회차">제3회 · 2025 · D-5 · ULSAN NATIONAL UNIVERSITY '
                                         'OFFICE</span> 지금 신청하세요')
    codes = {v.code for v in gen.static_violations(sanitize(sneaky))}
    assert {"digits_outside", "org_name"} <= codes
    # 정해진 표식 이름 + class="fact" 조각(출력 때 지금 값으로 다시 채움)은 표식으로 본다
    real = body.replace("{{장소}}", f'<span class="fact" data-fact="장소">가상관 101호</span>')
    assert "digits_outside" not in {v.code for v in gen.static_violations(sanitize(real))}


def test_css_content_text_removed():
    css = '[data-role="eyebrow"]::before{content:"제3회 · 2025 · ULSAN NATIONAL UNIVERSITY "}.a::after{content:""}' \
          '.b::before{content:"·"}'
    body = GOOD.split("```html\n")[1].split("```")[0].replace("</style>", css + "</style>")
    res = sanitize(body)
    assert "2025" not in res.css and 'content:""' in res.css and "content:\"·\"" in res.css
    v = [x for x in gen.static_violations(res) if x.code == "content_text"]
    assert v and v[0].rewrite and v[0].value == 1


# ---- 9 지시서 붙임: 지금 사실과 다른 품목 파일 ----------------------------------------------------------------

BEVENT = {
    "title": "가상 연구성과 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "가상지원팀"},
}


def _bevent(root: Path):
    from app.events.schema import EventInput
    from app.events.store import EventStore
    store = EventStore(root)
    event, name = store.create(EventInput.model_validate(BEVENT))
    return store, event, root / name


def test_order_skips_items_rendered_with_old_facts(tmp_path):
    _, event, folder = _bevent(tmp_path)
    it = BannerItem(id="b1", kind="가로 현수막", w_mm=5000, h_mm=900, place="가상관 정문")
    ps.write_inputs(folder, "banner", BannerInputs(items=[it]))
    s = Settings()
    b = bn.build_item(event, folder, 1, it, s)
    exp = ps.exports_dir(folder, "banner")
    exp.mkdir(parents=True)
    (exp / "a.pdf").write_bytes(b"%PDF")
    (exp / "a.txt").write_text(bn.manuscript_text(b), encoding="utf-8")
    meta = bn.empty_meta()
    meta.promo_exports = [PromoExport(format=k, format_id="item_b1", file=f, from_sha256=b.source.sha256,
                                      font_sha256="f", at=bn.ps_now()) for k, f in (("pdf", "a.pdf"), ("txt", "a.txt"))]
    ps.write_meta(folder, meta)
    assert bn.stale_items(folder, BannerInputs(items=[it]), meta, event=event, settings=s) == {}
    assert {p.name for p in po.prepare(event, folder, s).attachments} == {"a.pdf", "a.txt"}
    moved = event.model_copy(update={"starts_at": event.starts_at + timedelta(days=7),
                                     "ends_at": event.ends_at + timedelta(days=7)})
    assert bn.stale_items(folder, BannerInputs(items=[it]), meta, event=moved, settings=s) == {"b1": "text"}
    ob = po.prepare(moved, folder, s)
    assert ob.attachments == [] and any("행사 사실" in f.message for f in ob.stale)
    assert any("행사 사실" in f.message for f in bn.module_findings(moved, folder, s))
    assert any("행사 사실" in f.message for f in po.view(moved, folder, s).findings)


# ---- 10 현수막 바뀜 근거: 식순·대상·포스터 입력 ------------------------------------------------------------------

def test_banner_stale_tracks_program_audience_and_poster_inputs(tmp_path):
    _, event, folder = _bevent(tmp_path)
    # 시안 품목이 있어야 판정한다(시안 품목 0개면 다시 낼 파일이 없어 항목 없음 — changes-design 11-9)
    ps.write_inputs(folder, "banner", BannerInputs(items=[BannerItem(id="a", kind="X배너", w_mm=600, h_mm=1800,
                                                                     place="가상관 입구")]))
    ps.write_inputs(folder, "poster", good_inputs())
    snap = ps.take_snapshot(event, folder, "banner")
    assert "program" in snap.field_hashes and "audience" in snap.field_hashes and "@inputs:poster" in snap.field_hashes
    meta = bn.empty_meta(snap)
    ps.write_meta(folder, meta)
    assert ch.changes(event, folder, "banner").items == []
    ps.write_inputs(folder, "poster", good_inputs(qr_url="https://forms.gle/Zz9Yy8Xx7"))
    assert [i.text for i in ch.changes(event, folder, "banner").items] == ["문서별 입력 바뀜(포스터)"]
    ev2 = event.model_copy(update={"program": [ProgramItem(start="15:00", title="개회")]})
    assert "기본정보 바뀜(프로그램" in ch.changes(ev2, folder, "banner").items[0].text


# ---- 11 슬라이드 시나리오 대조 ---------------------------------------------------------------------------

def _scenario(folder: Path, text: str) -> None:
    sd = folder / "outputs" / "scenario"
    sd.mkdir(parents=True, exist_ok=True)
    (sd / "document.md").write_text(text, encoding="utf-8")


def _prog_event(tmp_path):
    prog = [ProgramItem(start="14:00", title="개회"), ProgramItem(start="14:10", title="축사"),
            ProgramItem(start="14:20", title="사례 발표"), ProgramItem(start="16:50", title="폐회")]
    _, event, folder = make_event(tmp_path, program=prog)
    return event, folder


@pytest.mark.parametrize("text, want", [
    ("14:00 폐회\n15:00 사례 발표\n15:30 축사\n16:00 개회\n", ("순서", "시각")),
    ("# 진행\n개회 → 축사 → 시상 → 사례 발표 → 기념 촬영 → 폐회\n", ("시나리오에만",)),
    ("14:00 개회\n14:10 축사자 소개\n14:20 사례 발표\n16:50 폐회\n", ("보이지 않습니다",)),
])
def test_scenario_order_time_extra(tmp_path, text, want):
    event, folder = _prog_event(tmp_path)
    _scenario(folder, text)
    msgs = " ".join(f.message for f in S.scenario_findings(event, folder))
    for w in want:
        assert w in msgs, msgs


def test_scenario_matching_is_quiet(tmp_path):
    event, folder = _prog_event(tmp_path)
    _scenario(folder, "14:00 개회\n14:10 축사를 듣는다\n14:20 사례 발표\n16:50 폐회\n")
    assert S.scenario_findings(event, folder) == []


# ---- 12 지시서 일정 ---------------------------------------------------------------------------------

def test_order_post_period_order():
    d = date(2026, 12, 1)
    bad1 = OrderSheet(post_from=d + timedelta(days=11), post_to=d, remove_on=d + timedelta(days=12), remove_by="교무처")
    bad2 = OrderSheet(post_from=d, post_to=d + timedelta(days=9), remove_on=d - timedelta(days=6), remove_by="교무처")
    good = OrderSheet(post_from=d, post_to=d + timedelta(days=9), remove_on=d + timedelta(days=10), remove_by="교무처")
    m1 = [f.message for f in cp.order_findings(bad1, [], None, post_approval="x")]
    m2 = [f.message for f in cp.order_findings(bad2, [], None, post_approval="x")]
    assert any("게시 시작일" in m for m in m1)
    assert any("철거일" in m for m in m2)
    assert not [f for f in cp.order_findings(good, [], None, post_approval="x") if f.kind == "지시서 일정"]


# ---- 18 시그니처: 자동으로 고른 것은 지금 부서로 다시 고른다 ---------------------------------------------------

def test_signature_follows_department():
    base = sg.choose("").signature
    assert base.matched == "fallback"
    now = sg.effective(base, "교무처")
    assert now.matched == "exact" and now.file != base.file
    other = sg.effective(now, "산학협력단")
    assert other.file != now.file and other.matched == "exact"
    user = PromoSignature(file=base.file, section="기본", matched="user")
    assert sg.effective(user, "교무처") is user
    assert sg.effective(now, "교무처") is now


def test_ensure_signature_and_banner_use_effective(tmp_path):
    _, event, folder = make_event(tmp_path, organizer={"department": ""})
    inp = cv.ensure_signature(event, good_inputs())
    assert inp.signature.matched == "fallback"
    ev2 = event.model_copy(update={"organizer": event.organizer.model_copy(update={"department": "교무처"})})
    assert cv.ensure_signature(ev2, inp).signature.matched == "exact"
    assert bn._signature(ev2, BannerInputs(), inp).matched == "exact"


# ---- 19·20 판형 고정 표·판형 결과 순서 -----------------------------------------------------------------------

def test_view_carries_format_variants_and_overrides(tmp_path, monkeypatch):
    event, folder, vid = _chosen(tmp_path, monkeypatch)
    ps.set_format_variant(event.id, folder, "poster", "a3_p", vid)
    ps.set_overrides(event.id, folder, "poster", "a4_l", [{"role": "cta", "index": 0, "text": "지금 바로 신청"}])
    v = poster_api.build_view(None, event, folder, "poster")
    assert v.format_variants == {"a3_p": vid} and v.overrides == {"a4_l": {"cta#0": "지금 바로 신청"}}


def test_format_results_latest_is_last(tmp_path, monkeypatch):
    event, folder, _ = _chosen(tmp_path, monkeypatch)

    def rec(font):
        r = PromoFormatResult(format_id="a4_p", frame="portrait", font_sha256=font * 64, source_sha256="",
                              fit_steps=0, fs_scale=1.0)
        ps.record_render(event, folder, "poster", results=[r], exports=[], findings=[], moves={})
    for f in ("a", "b", "a"):
        rec(f)
    meta = ps.read_meta(folder, "poster")
    assert meta.format_results[-1].startswith("a4_p.aaaaaaaa")
    assert ps.read_results(folder, "poster", meta)[-1].font_sha256 == "a" * 64


# ---- 21 취소 중 커밋 ------------------------------------------------------------------------------------

def test_commit_in_thread_finishes_before_cancel(tmp_path):
    done = threading.Event()
    seen: dict = {}

    def commit():
        time.sleep(0.3)
        seen["exists"] = (tmp_path / "x").exists()
        done.set()
        return 1

    async def body():
        (tmp_path / "x").mkdir()
        try:
            return await R.commit_in_thread(commit)
        finally:
            (tmp_path / "x").rmdir()       # 임시 폴더 정리(취소되면 커밋이 끝난 뒤에야 온다)

    async def main():
        t = asyncio.ensure_future(body())
        await asyncio.sleep(0.05)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    asyncio.run(main())
    assert done.is_set() and seen["exists"] is True


# ---- 22 슬롯 끼우기 ---------------------------------------------------------------------------------------

def test_inject_keeps_nested_markup():
    src = '<div class="row"><div data-slot="qr"><div class="ph">QR</div></div><p>신청</p></div>'
    out = cv._inject(src, "qr", "<svg></svg>")
    assert out == '<div class="row"><div data-slot="qr"><svg></svg></div><p>신청</p></div>'
    assert cv._inject('<p data-slot="logo"></p><p>x</p>', "logo", "<img>", ' a="1"') == \
        '<p data-slot="logo" a="1"><img></p><p>x</p>'


# ---- 23 품목표 저장이 시안 고정을 풀지 않는다 ----------------------------------------------------------------

def test_items_save_keeps_variant_pin():
    disk = BannerInputs(items=[BannerItem(id="b1", kind="X배너", w_mm=600, h_mm=1800, variant_source="own",
                                          variant_id="v_abcdef12")])
    stale_draft = BannerInputs(items=[BannerItem(id="b1", kind="X배너", w_mm=600, h_mm=1800, place="정문")])
    out = bn.merge_for_save(disk, stale_draft)
    assert out.items[0].variant_source == "own" and out.items[0].variant_id == "v_abcdef12"
    assert out.items[0].place == "정문"


# ---- 24 일부 시안 실패 알림 -------------------------------------------------------------------------------

def test_partial_failure_is_reported_in_step(tmp_path, monkeypatch):
    _, event, folder = make_event(tmp_path)
    write_inputs(folder, good_inputs())
    install(monkeypatch, [GOOD, TRUNCATED, TRUNCATED])
    p = gen.prepare(event, folder, "poster", onprem_settings(), mode="draft", count=2)
    p.checker = fake_checker()
    job = FakeJob()
    out = asyncio.run(gen.run(p, job, None))
    assert len(out.variant_ids) == 1 and out.failed
    last = [s for k, s in job.states if k == "step"][-1]
    assert last.startswith(gen.PARTIAL_PREFIX) and "1/2" in last


# ---- API: 포스터가 닫힌 현수막 AI·더 새 앱의 행사 ------------------------------------------------------------------

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"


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


@pytest.fixture
def api_app(tmp_path, monkeypatch):
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "poster,banner")
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    a.state.today = lambda: date(2026, 11, 1)
    a.state.events_root = root
    yield a
    keyring.set_keyring(prev)


def _client(a):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=a), base_url=BASE, headers={HEADER: TOKEN})


async def _new_event(c) -> str:
    r = await c.post("/api/events", json=BEVENT)
    assert r.status_code == 201, r.text
    return r.json()["event"]["id"]


async def test_banner_ai_needs_poster_module(api_app, monkeypatch):
    async with _client(api_app) as c:
        eid = await _new_event(c)
        r = await c.put(f"/api/events/{eid}/promo/banner/items",
                        json={"items": [{"id": "b1", "kind": "X배너", "w_mm": 600, "h_mm": 1800, "place": "정문"}]})
        assert r.status_code == 200, r.text
        monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "banner")
        r = await c.post(f"/api/events/{eid}/promo/banner/items/b1/ai", json={})
        assert r.status_code == 409 and "포스터 화면" in r.json()["error"]


async def test_poster_open_keeps_needs_update(api_app, monkeypatch):
    from app.events.errors import NeedsUpdate, NewerSchema
    from app.events.store import EventStore
    async with _client(api_app) as c:
        eid = await _new_event(c)

        def newer(self, event_id):
            raise NeedsUpdate(NewerSchema(99, 3, event_id), "가상폴더")
        monkeypatch.setattr(EventStore, "get", newer)
        r = await c.get(f"/api/events/{eid}/promo/poster")
        assert r.status_code == 409 and r.json()["code"] == "needs_update"
        monkeypatch.undo()
        monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "poster,banner")
        r = await c.get("/api/events/ev_missing0000/promo/poster")
        assert r.status_code == 404


# ---- 렌더(브라우저가 있을 때만) ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def font() -> R.RenderFont:
    b = find_browser()
    if not b.ok:
        pytest.skip(f"렌더 브라우저 없음: {b.detail}")
    from app.printing import fonts as pfonts
    try:
        return R.RenderFont.of(pfonts.resolve(Settings()))
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"글꼴 없음: {e}")


@pytest.fixture(scope="module")
def renderer(font):
    with R.Renderer(settings=Settings()) as r:
        yield r


LONG = "가상 행사 안내 문구가 아주 길게 이어집니다 " * 12


def test_render_flex_end_hidden_is_clipped(renderer, font):
    fmt = PROMO_FORMATS["a4_p"]
    content = (f'<main style="padding:30mm"><h1 data-role="title" style="font-size:var(--fs-title)">제목</h1>'
               f'<div data-role="lead" style="margin-top:120mm;height:15mm;overflow:hidden;display:flex;'
               f'flex-direction:column;justify-content:flex-end;font-size:var(--fs-body)">{LONG}</div></main>')
    op = renderer.open(R.PromoDoc(content=content), fmt, font)
    try:
        raw = renderer.check(op, R.check_opts(fmt, Settings(), slots=()))
        assert any(i["check"] == "clipped" and i["where"] == "lead" for i in raw["issues"])
        fr = renderer.fit_loop(op, R.check_opts(fmt, Settings(), slots=()))
        assert fr.steps > 0
    finally:
        op.close()


def test_render_normal_title_not_flagged_top(renderer, font):
    fmt = PROMO_FORMATS["a4_p"]
    content = ('<main style="padding:30mm"><h1 data-role="title" style="font-size:var(--fs-display);line-height:1">'
               '가상 행사 제목</h1><p data-role="cta" style="font-size:var(--fs-body)">함께 해요</p></main>')
    op = renderer.open(R.PromoDoc(content=content), fmt, font)
    try:
        raw = renderer.check(op, R.check_opts(fmt, Settings(), slots=()))
        assert not [i for i in raw["issues"] if i["check"] in ("clipped", "text_spills")]
    finally:
        op.close()


def test_fit_loop_stops_on_non_text_overflow(renderer, font):
    fmt = PROMO_FORMATS["a4_p"]
    content = ('<style>.bx{position:absolute;left:150mm;top:20mm;width:80mm;height:20mm}</style><main>'
               '<h1 data-role="title" style="font-size:var(--fs-title);margin:20mm">행사 제목</h1>'
               '<div data-role="extra" class="bx"><svg viewBox="0 0 10 10" style="width:80mm;height:20mm">'
               '<rect width="10" height="10"/></svg></div></main>')
    op = renderer.open(R.PromoDoc(content=content), fmt, font)
    try:
        fr = renderer.fit_loop(op, R.check_opts(fmt, Settings(), slots=()))
        assert fr.reason == "stalled" and fr.steps <= 2 and fr.fs_scale == 1.0 and not fr.ok
    finally:
        op.close()


def _pages(pdf: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf.read_bytes()))


@pytest.mark.parametrize("w,h", [(5003, 907), (5000, 721)])
def test_scaled_pdf_single_page(renderer, font, tmp_path, w, h):
    fmt = pf.banner_format("가로 현수막", w, h)
    doc = R.PromoDoc(content='<style>main{background:#006B3C}</style><main><h1 data-role="title">행사</h1></main>',
                     module="banner")
    op = renderer.open(doc, fmt, font)
    try:
        out = renderer.pdf(op, tmp_path / "o.pdf")
    finally:
        op.close()
    assert _pages(out) == 1


def test_very_long_banner_renders(renderer, font, tmp_path):
    fmt = pf.banner_format("가로 현수막", 9000, 600)
    doc = R.PromoDoc(content='<style>main{background:#006B3C;color:#fff}</style><main><h1 data-role="title" '
                             'style="font-size:var(--fs-title)">가상 행사 현수막</h1></main>', module="banner")
    fr = renderer.render_format(doc, fmt, font, tmp_path, slots=(), png_long_side=4000)
    assert fr.png is not None and fr.png.width <= R.MAX_SIDE_PX


def test_bundle_csp_blocks_external_in_browser(renderer, font, tmp_path):
    """묶음 index.html을 file://로 열면 로고는 뜨고 정제를 빠져나간 외부 url()은 CSP가 막는다."""
    _, event, folder = make_event(tmp_path)
    inputs = cv.ensure_signature(event, good_inputs(qr_url=None))
    facts = cv.facts_for(event, inputs)
    body = GOOD.split("```html\n")[1].split("```")[0]
    b = cv.build_variant_doc(body, PROMO_FORMATS["a4_p"], facts, settings=Settings())
    b.doc.content = b.doc.content.replace("<main", "<style>main{background-image:url(https://evil.example.com/b.png)}"
                                                   "</style><main", 1)
    z = zipfile.ZipFile(io.BytesIO(cv.html_bundle(b, font, settings=Settings())))
    d = tmp_path / "bundle"
    z.extractall(d)
    ctx = renderer._browser.new_context()
    try:
        pg = ctx.new_page()
        failed: list = []
        pg.on("requestfailed", lambda r: failed.append((r.url, r.failure)))
        pg.goto((d / "index.html").resolve().as_uri())
        pg.wait_for_timeout(500)
        imgs = pg.evaluate("[...document.images].map(i => i.naturalWidth)")
    finally:
        ctx.close()
    assert imgs and all(w > 0 for w in imgs)
    assert any(EVIL in u and "csp" in (f or "") for u, f in failed)


# ---- 화면(빌드 없이 소스 계약) ------------------------------------------------------------------------

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_frontend_review_contracts():
    banner = (FRONT / "pages" / "stage4" / "BannerPage.tsx").read_text(encoding="utf-8")
    # 탭을 바꿔도 초안이 남게 세 탭을 붙여 두고 숨긴다(조건부 렌더 금지)
    assert "tab === 'items' &&" not in banner and "hidden={tab !== 'items'}" in banner
    assert "hidden={tab !== 'order'}" in banner and "hidden={tab !== 'vendor'}" in banner
    formats = (FRONT / "pages" / "stage4" / "PosterFormats.tsx").read_text(encoding="utf-8")
    assert "v.format_variants?.[fid]" in formats and "result?.variant_id ?? null" not in formats
    common = (FRONT / "pages" / "stage4" / "common.tsx").read_text(encoding="utf-8")
    assert f"PARTIAL_PREFIX = '{gen.PARTIAL_PREFIX}'" in common and "partialFailure(state.job)" in common
    api_ts = (FRONT / "api.ts").read_text(encoding="utf-8")
    assert "format_variants?: Record<string, string>" in api_ts


def test_html_outgoing_texts_known_drops_ai_written_parts():
    gen = '<main><p data-role="eyebrow">가상 공유회</p><h1 data-role="title">{{행사명}}</h1></main>'
    cur = gen.replace("</main>", '<p data-role="cta">가상관 101호</p></main>')
    assert pv.html_outgoing_texts(gen, known=gen) == []
    got = pv.html_outgoing_texts(cur, known=gen)
    assert got == [("대표 시안 문구", "가상관 101호")]
