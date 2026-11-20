"""현수막·배너(B) 단위 시험 — docs/stage4-design.md 3-2·3-2-1·6-6, 9장 '발주 지시서'.

브라우저 없이 도는 것만: 품목표 저장 규칙, 상태·업체 시안 확인, 바뀜 해시, 시안 출처·틀 옮기기, 문구 원고,
지시서 내용·메일 본문·안내 줄·검사, 출력 이름·경로 탈출. 값은 모두 지어낸 것이다(052-000-0000, example.com, 가상NN).
"""
from __future__ import annotations

import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.contracts import (
    BannerInputs, BannerItem, OrderSheet, PromoExport, PromoInputs, PromoMeta, PromoSettings, Settings,
)
from app.docs import stale as stale_mod
from app.events.schema import EventInput
from app.events.store import EventStore
from app.promo import banner as bn
from app.promo import formats as pf
from app.promo import order as po
from app.promo import store as ps

EVENT = {
    "title": "가상 연구성과 공유회", "kind": "공유회", "purpose": "성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "organizer": {"department": "가상지원팀"},
}

POSTER = ("<style>:root{--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent);--t-deco:none}"
          ".x{font-size:var(--fs-title)}</style>"
          '<main data-role="poster"><p data-role="eyebrow">가상 머리말</p>'
          '<h1 data-role="title">{{행사명}}</h1><p data-role="subtitle">함께 나누는 가상 성과</p>'
          '<div data-role="facts">{{일시}} {{장소}}</div><p data-role="host">{{주최}}</p>'
          '<div data-slot="logo"></div></main>')


def make_event(root: Path, **over):
    data = dict(EVENT, **over)
    store = EventStore(root)
    event, name = store.create(EventInput.model_validate(data))
    return store, event, root / name


def item(id="b1", kind="가로 현수막", w=5000, h=900, **kw) -> BannerItem:
    return BannerItem(id=id, kind=kind, w_mm=w, h_mm=h, place=kw.pop("place", "가상관 정문"), **kw)


def write_items(folder: Path, *items: BannerItem) -> BannerInputs:
    inp = BannerInputs(items=list(items))
    ps.write_inputs(folder, "banner", inp)
    return inp


def write_poster(folder: Path, html: str = POSTER, **inputs) -> None:
    d = ps.artifact_dir(folder, "poster")
    d.mkdir(parents=True, exist_ok=True)
    (d / ps.CURRENT_FILE).write_text(html, encoding="utf-8")
    if inputs:
        ps.write_inputs(folder, "poster", PromoInputs(**inputs))


# ---- 품목표 ----------------------------------------------------------------------------------

def test_presets_cover_design_table():
    got = {(p["kind"], p["w_mm"], p["h_mm"]) for p in bn.presets()}
    assert ("가로 현수막", 5000, 900) in got and ("X배너", 600, 1800) in got and ("입간판", 3600, 1800) in got
    assert len(got) == 11


@pytest.mark.parametrize("bad, msg", [
    ([item(id="a/b")], "id"),
    ([item(id="x"), item(id="x")], "겹칩니다"),
    ([item(finishing=["타공"])], "모르는 가공"),
    ([item(vendor_checks={"색상": True})], "업체 시안 확인"),
    ([item(kind="포토존", w=2000, h=2000, variant_source="own")], "시안을 만들지 않는"),
])
def test_validate_items_rejects(bad, msg):
    with pytest.raises(bn.BannerError, match=msg):
        bn.validate_items(bad)


def test_merge_keeps_status_and_checks_from_disk():
    disk = BannerInputs(items=[item(id="a", status="확정", vendor_checks={"오탈자": True})])
    incoming = BannerInputs(items=[item(id="a", qty=3, status="준비", vendor_checks={}),
                                   item(id="b", kind="바닥 스티커", w=1000, h=1000, status="설치", show_qr=True)])
    out = bn.merge_for_save(disk, incoming)
    a, b = out.items
    assert a.qty == 3 and a.status == "확정" and a.vendor_checks == {"오탈자": True}
    assert b.status == "준비" and b.vendor_checks == {} and b.show_qr is False   # 새 품목·시안 없는 품목


def test_status_is_not_input_change(tmp_path):
    """상태·업체 확인은 '@inputs' 해시에서 빠진다 — 치수를 바꾸면 바뀜."""
    _, event, folder = make_event(tmp_path)
    write_items(folder, item())
    snap = ps.take_snapshot(event, folder, "banner")
    meta = bn.empty_meta(snap)
    ps.write_meta(folder, meta)
    inp, _ = bn.set_status(ps.read_inputs(folder, "banner"), "b1", "확정", {k: True for k in bn.VENDOR_CHECKS})
    ps.write_inputs(folder, "banner", inp)
    assert stale_mod.compute(event, folder, ps.read_meta(folder, "banner")).inputs == []
    ps.write_inputs(folder, "banner", inp.model_copy(update={"items": [inp.items[0].model_copy(update={"w_mm": 6000})]}))
    assert stale_mod.compute(event, folder, ps.read_meta(folder, "banner")).inputs == ["banner"]


def test_poster_change_marks_banner_stale(tmp_path):
    _, event, folder = make_event(tmp_path)
    write_items(folder, item())
    write_poster(folder)
    ps.write_meta(folder, bn.empty_meta(ps.take_snapshot(event, folder, "banner")))
    assert stale_mod.compute(event, folder, ps.read_meta(folder, "banner")).artifacts == []
    write_poster(folder, POSTER.replace("가상 머리말", "바뀐 머리말"))
    assert stale_mod.compute(event, folder, ps.read_meta(folder, "banner")).artifacts == ["poster"]


# ---- 상태·업체 시안 확인 ---------------------------------------------------------------------------

def test_confirm_without_checks_warns_but_saves():
    inp = BannerInputs(items=[item(id="a")])
    out, f = bn.set_status(inp, "a", "확정", {"오탈자": True, "수량": True})
    assert out.items[0].status == "확정"
    assert out.items[0].vendor_checks == {"오탈자": True, "날짜요일": False, "수량": True, "사이즈": False}
    assert [x.kind for x in f] == ["지시서 빈칸"] and f[0].level == "주의" and "날짜요일·사이즈" in f[0].message
    out, f = bn.set_status(out, "a", "확정", {k: True for k in bn.VENDOR_CHECKS})
    assert f == []
    out, f = bn.set_status(out, "a", "업체 시안 받음")          # 확인 칸을 안 주면 그대로
    assert out.items[0].vendor_checks["사이즈"] is True and f == []


def test_status_errors():
    inp = BannerInputs(items=[item(id="a")])
    with pytest.raises(bn.BannerError):
        bn.set_status(inp, "a", "확정", {"색": True})
    with pytest.raises(ps.PromoNotFound):
        bn.set_status(inp, "nope", "의뢰")


def test_mark_requested_only_ready_items():
    inp = BannerInputs(items=[item(id="a"), item(id="b", status="확정")])
    out, changed = bn.mark_requested(inp)
    assert changed == ["a"] and [i.status for i in out.items] == ["의뢰", "확정"]


# ---- 시안 출처·틀 옮기기 ---------------------------------------------------------------------------

def test_item_source_order(tmp_path):
    _, _, folder = make_event(tmp_path)
    it = item()
    s = bn.item_source(folder, it)
    assert s.origin == "code" and s.html is None and s.note is not None and s.note.level == "정보"
    write_poster(folder)
    s = bn.item_source(folder, it)
    assert s.origin == "poster" and s.sha256 == ps.current_sha(folder, "poster") and s.note is None
    vdir = ps.artifact_dir(folder, "banner") / ps.VARIANTS_DIR
    vdir.mkdir(parents=True)
    (vdir / "v_own1.html").write_text(POSTER.replace("가상 머리말", "현수막 전용"), encoding="utf-8")
    s = bn.item_source(folder, it.model_copy(update={"variant_source": "own", "variant_id": "v_own1"}))
    assert s.origin == "own" and s.variant_id == "v_own1" and "현수막 전용" in s.html
    s = bn.item_source(folder, it.model_copy(update={"variant_source": "own", "variant_id": "../v"}))
    assert s.origin == "poster" and s.note is not None               # 고정 생성본 없음 → 포스터 + 정보


def test_pin_item_variant(tmp_path):
    _, _, folder = make_event(tmp_path)
    write_items(folder, item(id="a"), item(id="b", kind="X배너", w=600, h=1800))
    out = bn.pin_item_variant(folder, "item_b", "v1")
    assert (out.items[1].variant_source, out.items[1].variant_id) == ("own", "v1")
    out = bn.pin_item_variant(folder, "item_b", None)
    assert (out.items[1].variant_source, out.items[1].variant_id) == ("poster", None)
    with pytest.raises(ps.PromoNotFound):
        bn.pin_item_variant(folder, "item_zz", "v1")


def test_build_strip_from_code_blocks(tmp_path):
    _, event, folder = make_event(tmp_path)
    inp = write_items(folder, item())
    b = bn.build_item(event, folder, 1, inp.items[0], Settings(), inputs=inp)
    assert b.fmt.frame == "strip" and b.fmt.pdf_scale == 0.1 and b.group == "banner"
    assert b.slots == ["logo"] and b.frame.qr is None and b.source.origin == "code"
    lines = bn.visible_lines(b.frame.main_html)
    text = " ".join(lines)
    assert "가상 연구성과 공유회" in text and "2026. 12. 4.(금) 14:00~17:00" in text and "가상관 101호" in text
    assert not b.frame.markers                                    # 표식이 모두 채워짐
    assert "일시 2026. 12. 4.(금) 14:00~17:00" in lines and "장소 가상관 101호" in lines   # 줄 이름과 값 사이 띄움
    assert any(f.kind == "슬롯" and f.level == "정보" for f in b.findings)   # 포스터 없음 → 학교 기본 띠
    assert b.doc.files and all(str(k).startswith("assets/logo/") for k in b.doc.files)
    txt = bn.manuscript_text(b)
    assert txt.startswith("1번 품목 문구 원고 — 가로 현수막 5000×900mm (가로), 수량 1") and "가상관 101호" in txt


def test_build_from_poster_with_qr_and_override(tmp_path):
    _, event, folder = make_event(tmp_path)
    write_poster(folder, qr_url="https://forms.gle/AbCdEfGh1234567", contact="가상지원팀 052-000-0000")
    inp = write_items(folder, item(id="x", kind="X배너", w=600, h=1800, show_qr=True),
                      item(id="s", show_qr=True))
    meta = bn.empty_meta()
    meta.overrides = {"item_s": {"title#0": "한 줄 {{행사명}}"}}
    ps.write_meta(folder, meta)
    bx = bn.build_item(event, folder, 1, inp.items[0], Settings(), inputs=inp)
    assert bx.fmt.frame == "tall" and bx.fmt.pdf_scale == 1.0 and bx.fmt.keepout     # X배너 아일렛 금지 구역
    assert bx.slots == ["logo", "qr"] and bx.frame.qr is not None and bx.source.origin == "poster"
    assert bx.frame.theme["bg"] == "var(--c-primary)"                               # 포스터 테마 이어받음
    bs = bn.build_item(event, folder, 2, inp.items[1], Settings(), inputs=inp)
    assert "한 줄 가상 연구성과 공유회" in " ".join(bn.visible_lines(bs.frame.main_html))
    # QR 주소 없이 QR을 켜면 정보
    ps.write_inputs(folder, "poster", PromoInputs())
    b2 = bn.build_item(event, folder, 2, inp.items[1], Settings(), inputs=inp)
    assert b2.frame.qr is None and any(f.kind == "QR" and f.level == "정보" for f in b2.findings)


def test_outdoor_background_rule_uses_theme(tmp_path):
    """교외 품목만 바탕색 검사(질문 21). 허용 짝 바탕(흰·초록·짙은 초록)은 적·흑이 아니다."""
    _, event, folder = make_event(tmp_path)
    write_poster(folder, POSTER.replace("var(--c-primary)", "var(--c-primary-deep)", 1))
    inp = write_items(folder, item(outdoor=True))
    b = bn.build_item(event, folder, 1, inp.items[0], Settings(), inputs=inp)
    assert bn._theme_hex(b.frame.theme["bg"]) == "#004D2B"
    assert not [f for f in b.findings if f.kind == "바탕색"]
    from app.checks import promo as cp
    assert cp.background_findings("#000000", outdoor=True) and not cp.background_findings("#000000", outdoor=False)


def test_build_rejects_order_only_kinds(tmp_path):
    _, event, folder = make_event(tmp_path)
    inp = write_items(folder, item(kind="포토존", w=2400, h=2400))
    with pytest.raises(bn.BannerError):
        bn.build_item(event, folder, 1, inp.items[0], Settings(), inputs=inp)
    assert bn.draft_items(inp) == []
    with pytest.raises(bn.BannerError):
        bn.draft_items(inp, ["b1"])


def test_review_sets_facts_and_manuscript(tmp_path):
    _, event, folder = make_event(tmp_path)
    write_items(folder, item(), item(id="p", kind="바닥 스티커", w=1000, h=1000))
    r = bn.review(event, folder, "b1", Settings())
    assert r.number == 1 and r.size == "5000×900mm" and r.qty == 1 and r.orientation == "가로"
    assert {"label": "일시", "value": "2026. 12. 4.(금) 14:00~17:00"} in r.facts
    assert any("가상 연구성과 공유회" in x for x in r.manuscript)
    assert r.checks == {k: False for k in bn.VENDOR_CHECKS} and r.manuscript_file is None
    assert bn.review(event, folder, "p", Settings()).manuscript == []          # 지시서 행만인 품목


# ---- 출력 이름·경로 ---------------------------------------------------------------------------------

def test_names_and_scale_tags(tmp_path):
    assert bn.item_file_stem(1, item()) == "현수막_01_5000x900"
    assert bn.item_file_stem(12, item(kind="가로등 배너", w=700, h=1500)) == "가로등배너_12_700x1500"
    assert bn.scale_tag(pf.format_for_item(item())) == "1-10"
    assert bn.scale_tag(pf.format_for_item(item(kind="입간판", w=3600, h=1800))) == "1-1"
    (tmp_path / "a.pdf").write_bytes(b"x")
    (tmp_path / "a_02.pdf").write_bytes(b"x")
    assert bn.unique_name(tmp_path, "a.pdf") == "a_03.pdf" and bn.unique_name(tmp_path, "b.pdf") == "b.pdf"


def test_resolve_export_blocks_escape(tmp_path):
    _, _, folder = make_event(tmp_path)
    d = ps.exports_dir(folder, "banner")
    d.mkdir(parents=True)
    (d / "현수막_01_5000x900_1-10.pdf").write_bytes(b"%PDF")
    assert bn.resolve_export(folder, "현수막_01_5000x900_1-10.pdf").is_file()
    for bad in ("../inputs.json", ".hidden", "a/b.pdf", "없음.pdf", ""):
        with pytest.raises(ps.PromoNotFound):
            bn.resolve_export(folder, bad)


def test_stale_render_findings(tmp_path):
    _, _, folder = make_event(tmp_path)
    inp = write_items(folder, item(), item(id="p", kind="포토존", w=2000, h=2000))
    f = bn.stale_render_findings(folder, inp, None)
    assert len(f) == 1 and f[0].level == "정보"                      # 포토존은 시안 없음
    meta = bn.empty_meta()
    meta.promo_exports = [PromoExport(format="pdf", format_id="item_b1", file="x.pdf", from_sha256="",
                                      font_sha256="f", at=bn.ps_now())]
    assert bn.stale_render_findings(folder, inp, meta) == []         # 학교 기본 띠('') 그대로
    write_poster(folder)
    f = bn.stale_render_findings(folder, inp, meta)
    assert len(f) == 1 and f[0].level == "주의"                       # 포스터가 생겨 원고가 바뀜


# ---- 발주 지시서 내용 -------------------------------------------------------------------------------

def _order() -> OrderSheet:
    return OrderSheet(draft_due=date(2026, 11, 13), confirm_due=date(2026, 11, 16), install_on=date(2026, 11, 27),
                      post_from=date(2026, 11, 27), post_to=date(2026, 12, 5), remove_on=date(2026, 12, 7),
                      remove_by="가상지원팀", contact_line="가상지원팀 052-000-0000", sponsors=["가상재단"],
                      free_note="작년 형식 유지, 바뀌는 부분만")


def test_doc_head_schedule_and_blanks(tmp_path):
    _, event, _ = make_event(tmp_path)
    inp = BannerInputs(items=[item(finishing=["열재단", "아일렛"]), item(id="p", kind="포토존", w=2400, h=2400,
                                                                  place="", outdoor=True)])
    doc = po.build_doc(event, inp, _order(), Settings())
    head = dict(doc.head)
    assert head["일시"] == "2026. 12. 4.(금) 14:00~17:00" and head["후원"] == "가상재단"
    assert head["담당 부서·연락"] == "가상지원팀 052-000-0000"
    assert dict(doc.schedule)["게시 기간"] == "2026. 11. 27.(금) ~ 2026. 12. 5.(토)"
    r0, r1 = doc.items
    assert r0["가공"] == "열재단·아일렛(금속링)" and r0["방향"] == "가로" and r0["게시"] == "교내"
    assert r1["설치 위치"] == po.CHECK_NEEDED and r1["게시"] == "교외"
    blank = po.build_doc(event, BannerInputs(), OrderSheet(), Settings())
    assert dict(blank.schedule)["시안 회신 희망일"] == po.CHECK_NEEDED
    assert dict(blank.head)["담당 부서·연락"].startswith("가상지원팀 [확인 필요]")


def test_notice_lines_rules(tmp_path):
    _, event, _ = make_event(tmp_path)
    inside = [item()]
    assert po.notice_lines(event, inside, Settings()) == ["교내 게시 장소·승인: [확인 필요]"]
    s = Settings(promo=PromoSettings(post_approval="가상홍보팀 승인 후 지정 게시대"))
    lines = po.notice_lines(event, [item(outdoor=True)], s)
    assert lines[0] == "교내 게시 장소·승인: 가상홍보팀 승인 후 지정 게시대"
    assert any("지정게시대" in x for x in lines) and any("전기" in x for x in lines)
    _, ev2, _ = make_event(tmp_path / "b", organizer={"department": "가상지원팀", "co_hosts": ["가상대학 총학생회"]})
    assert po.STUDENT_LINE in po.notice_lines(ev2, inside, Settings())


def test_mail_text_and_html(tmp_path):
    _, event, _ = make_event(tmp_path)
    inp = BannerInputs(items=[item(status="업체 시안 받음", note="<b>앞면만</b>")])
    doc = po.build_doc(event, inp, _order(), Settings(), manuscripts=[("1. 가로 현수막 5000×900mm", ["가상 연구성과 공유회"])],
                       attachments=["발주지시서_2026-12-04.pdf", "현수막_01_5000x900_1-10.pdf"], signature_desc="학교 기본(x.svg)")
    mail = po.mail_text(doc)
    assert mail.startswith("제목: [울산대학교 가상지원팀] 가상 연구성과 공유회 현수막·배너 제작 의뢰")
    assert po.RGB_LINE in mail and "DIC 643" in mail and "#006B3C" in mail and "3M Bright Green" in mail
    assert "1. 가로 현수막 5000×900mm(가로) 1개, 단면" in mail and "2. 현수막_01_5000x900_1-10.pdf" in mail
    assert "업체 시안 받음" not in mail                              # 품목 상태는 지시서에 넣지 않는다
    html = po.order_html(doc, "")
    assert "&lt;b&gt;앞면만&lt;/b&gt;" in html and "<b>앞면만" not in html
    assert all(c in html for c in po.ITEM_COLUMNS) and "@page{size:210mm 297mm" in html
    assert "<script" not in html.lower()
    # 윤고딕에 없는 '—'(U+2014)를 지시서 제목에 쓰지 않는다(E2E 2026-11-17 — 시스템 글꼴로 대체됐다)
    assert doc.title == "가상 연구성과 공유회 현수막·배너 제작 의뢰" and "\u2014" not in html.split("<body>")[1].split("<h2>")[0]


def test_order_checks(tmp_path):
    _, event, _ = make_event(tmp_path)
    o = _order().model_copy(update={"post_to": date(2026, 11, 27) + timedelta(days=30), "remove_by": "",
                                    "draft_due": date(2026, 11, 20), "install_on": date(2026, 12, 5),
                                    "contact_line": "가상01 010-0000-0000"})
    items = [item(outdoor=True, mount="지주", w=900, h=5000),              # 세로 2m 초과
             item(id="v", outdoor=True, mount="지주", w=1200, h=1500),     # 가로 > 세로/2
             item(id="w", w=1200, h=1500, mount="벽면", outdoor=True),     # 지주가 아니면 규격 안 봄
             item(id="i", w=1200, h=1500, mount="지주")]                   # 교내면 규격 안 봄
    kinds = [(f.kind, f.level) for f in po.order_checks(event, BannerInputs(items=items), o, Settings())]
    assert ("게시 기간", "주의") in kinds                                 # 30일 초과 + 철거 책임 빔
    assert kinds.count(("규격", "정보")) == 2
    assert ("지시서 일정", "오류") in kinds and ("문의처", "주의") in kinds
    assert ("확인 필요", "정보") in kinds                                 # 게시 승인처 설정 빔
    assert ("지시서 빈칸", "오류") in [(f.kind, f.level) for f in
                                      po.order_checks(event, BannerInputs(), OrderSheet(), Settings())]


def test_head_fact_findings_ok(tmp_path):
    _, event, _ = make_event(tmp_path)
    doc = po.build_doc(event, BannerInputs(items=[item()]), _order(), Settings())
    assert [f for f in po.head_fact_findings(doc, event) if f.level == "오류"] == []
    doc.head = [(k, "다른 행사" if k == "행사명" else v) for k, v in doc.head]
    assert any(f.level == "오류" for f in po.head_fact_findings(doc, event))


def test_commit_order_records_exports(tmp_path):
    _, _, folder = make_event(tmp_path)
    tmp = tmp_path / "t"
    tmp.mkdir()
    for n in ("발주지시서_2026-12-04.pdf", "발주지시서_2026-12-04_메일본문.txt", "발주지시서_2026-12-04_붙임.zip"):
        (tmp / n).write_bytes(b"x")
    out = po.OrderOutput(pdf=tmp / "발주지시서_2026-12-04.pdf", mail=tmp / "발주지시서_2026-12-04_메일본문.txt",
                         zip=tmp / "발주지시서_2026-12-04_붙임.zip", findings=[], font_sha="f" * 64, font_kind="brand")
    recs = po.commit_order(folder, out, from_sha="s")
    assert [r.format for r in recs] == ["pdf", "txt", "zip"] and all(r.format_id == "order" for r in recs)
    meta = ps.read_meta(folder, "banner")
    assert isinstance(meta, PromoMeta) and len(meta.promo_exports) == 3
    for n in ("발주지시서_2026-12-04.pdf", "발주지시서_2026-12-04_메일본문.txt", "발주지시서_2026-12-04_붙임.zip"):
        (tmp / n).write_bytes(b"y")
    recs = po.commit_order(folder, out)
    assert recs[0].file == "발주지시서_2026-12-04_02.pdf"                  # 덮어쓰지 않는다


def test_view_mail_preview_and_findings(tmp_path):
    _, event, folder = make_event(tmp_path)
    write_items(folder, item(), item(id="p", kind="포토존", w=2400, h=2400))
    bn.write_order(folder, _order())
    v = po.view(event, folder, Settings())
    assert v.order.remove_by == "가상지원팀" and "발주지시서_2026-12-04.pdf" in v.mail_text
    assert "[1. 가로 현수막 5000×900mm]" in v.mail_text and "포토존" in v.mail_text
    assert v.notices == ["교내 게시 장소·승인: [확인 필요]"] and v.files == []
    findings = bn.module_findings(event, folder, Settings())
    assert any(f.kind == "지시서 빈칸" and "시안 파일" in f.message for f in findings)


def test_attachment_zip_license_rule(tmp_path, monkeypatch):
    """Pretendard로 낸 묶음에는 fonts/LICENSE(OFL 2항), 윤고딕이면 넣지 않는다 — html_to_pdf는 가짜로."""
    _, event, folder = make_event(tmp_path)
    write_items(folder, item())
    exp = ps.exports_dir(folder, "banner")
    exp.mkdir(parents=True)
    (exp / "현수막_01_5000x900_1-10.pdf").write_bytes(b"%PDF")
    meta = bn.empty_meta()
    meta.promo_exports = [PromoExport(format="pdf", format_id="item_b1", file="현수막_01_5000x900_1-10.pdf",
                                      from_sha256="", font_sha256="f", at=bn.ps_now())]
    ps.write_meta(folder, meta)
    import app.printing.html_pdf as hp
    monkeypatch.setattr(hp, "html_to_pdf", lambda html, out, **k: Path(out).write_bytes(b"%PDF-1.4 fake"))
    from app.printing import fonts
    for kind, has in (("pretendard", True), ("brand", False)):
        lic = tmp_path / "LICENSE"
        lic.write_text("OFL", encoding="utf-8")
        choice = fonts.FontChoice(label=kind, faces=[], sha256="a" * 64, kind=kind,
                                  license=lic if kind == "pretendard" else None)
        monkeypatch.setattr(fonts, "resolve_vendor", lambda s, c=choice: c)
        t = tmp_path / f"o_{kind}"
        t.mkdir()
        out = po.render_order(event, folder, Settings(), t)
        names = zipfile.ZipFile(out.zip).namelist()
        assert "발주지시서_2026-12-04.pdf" in names and "현수막_01_5000x900_1-10.pdf" in names
        assert ("fonts/LICENSE" in names) is has
        assert out.mail.read_text(encoding="utf-8").startswith("제목:")


def test_order_post_end_before_event_day(tmp_path):
    """행사 날짜를 옮긴 뒤 게시 종료일이 행사일보다 앞이면 '지시서 일정' 오류(E2E 2026-11-17)."""
    _, event, _ = make_event(tmp_path)
    day = event.starts_at.date()
    msg = "게시 종료일이 행사일보다 앞섭니다."
    ok_order = _order().model_copy(update={"post_from": day - timedelta(days=3), "post_to": day,
                                           "remove_on": day + timedelta(days=1)})
    assert msg not in [f.message for f in po.order_checks(event, BannerInputs(items=[item()]), ok_order, Settings())]
    early = ok_order.model_copy(update={"post_to": day - timedelta(days=1)})
    got = [(f.level, f.kind) for f in po.order_checks(event, BannerInputs(items=[item()]), early, Settings())
           if f.message == msg]
    assert got == [("오류", "지시서 일정")]
