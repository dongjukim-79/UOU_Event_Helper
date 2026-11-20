"""4단계 검사 규칙(app/checks/promo.py) — docs/stage4-design.md 6장."""
from __future__ import annotations

from datetime import date

from app.checks import promo as cp
from app.contracts import (
    PROMO_FORMATS, VENDOR_CHECKS, BannerItem, OrderSheet, PromoIssue, PromoSignature,
)
from datetime import datetime, timedelta, timezone

from app.events.schema import Event, Venue

KST = timezone(timedelta(hours=9))


def _issue(check, where="title", value=None, limit=None):
    return PromoIssue(check=check, where=where, value=value, limit=limit)


def test_issue_findings_levels_kinds_and_location_without_text():
    fmt = PROMO_FORMATS["a4_p"]
    fs = cp.issue_findings([
        _issue("out_of_page"), _issue("overlap", "title/slot:qr"), _issue("safe_area", "fact:일시"),
        _issue("font_small", "host", 6.67, 10.67), _issue("midword_break", "subtitle"), _issue("slot_hidden", "slot:qr"),
        _issue("empty_area", "page", 0.48, 0.4), _issue("contrast_pixel", "cta", 1.42, 4.5),
        _issue("glyph_fallback", "eyebrow", 1), _issue("blocked_requests", "page", 4), _issue("png_capped", "page", 103.2),
        _issue("png_blank", "page", 2), _issue("pseudo_text", "deco"), _issue("qr_module", "slot:qr", 5.84, 6),
        _issue("unknown_check"), _issue("out_of_page"),       # 모르는 것은 버리고, 같은 (종류, 위치)는 하나로
    ], fmt)
    got = [(f.level, f.kind) for f in fs]
    assert got == [("오류", "넘침"), ("오류", "겹침"), ("주의", "안전 여백"), ("주의", "글자 크기"), ("주의", "줄바꿈"),
                   ("오류", "슬롯"), ("정보", "빈 공간"), ("주의", "대비"), ("주의", "글꼴 대체"), ("주의", "외부 자원"),
                   ("정보", "화소"), ("주의", "화소"), ("정보", "슬롯"), ("주의", "QR")]
    assert fs[0].message.startswith("A4 세로 · 제목 블록: ")
    assert "제목 블록·QR 자리" in fs[1].message and "일시 값" in fs[2].message
    assert "(6.67px, 기준 10.67px)" in fs[3].message
    assert "(4건)" in fs[9].message


def test_where_label():
    assert cp.where_label("facts#1") == "사실 줄 블록 2번째"
    assert cp.where_label("page") == "판 전체"
    assert cp.where_label("slot:logo") == "로고 자리"


def test_counts():
    fs = cp.issue_findings([_issue("out_of_page"), _issue("safe_area"), _issue("empty_area", "page")])
    assert cp.counts(fs) == {"오류": 1, "주의": 1, "정보": 1}


def test_visible_text_values_markers_school_money():
    text = "가상 공유회 2026. 12. 10.(목) 14:00 가상관 {{문의}} ULSAN NATIONAL UNIVERSITY 참가비 10,000원"
    fs = cp.visible_text_findings(text, values={"행사명": "가상 공유회", "장소": "가상관 2층"}, prefix="A4 세로")
    kinds = [(f.level, f.kind) for f in fs]
    assert ("오류", "필수 사실 누락") in kinds          # 장소 값이 그대로 보이지 않음
    assert ("오류", "표식") in kinds and ("오류", "교명") in kinds and ("주의", "보도자료 금액") in kinds
    assert all(f.message.startswith("A4 세로 · ") for f in fs)
    ok = cp.visible_text_findings("University of Ulsan 가상 공유회", values={"행사명": "가상 공유회"})
    assert ok == []


def test_visible_text_with_event_uses_check_document():
    now = datetime(2026, 11, 1, 9, 0, tzinfo=KST)
    ev = Event(id="ev-p", title="가상 공유회", kind="공유회", starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST),
               ends_at=datetime(2026, 12, 10, 16, 0, tzinfo=KST), venue=Venue(name="가상관 2층", kind="회의실"),
               created_at=now, updated_at=now)
    fs = cp.visible_text_findings("가상 공유회 2026. 12. 10.(목) 14:00 가상관 2층", ev)
    assert not [f for f in fs if f.level == "오류"]
    fs = cp.visible_text_findings("가상 공유회 2026. 12. 10.(금) 14:00", ev)
    kinds = {f.kind for f in fs}
    assert "요일" in kinds and "필수 사실 누락" in kinds       # 요일 틀림, 장소 없음


def test_contact_shapes():
    assert [f.kind for f in cp.contact_findings("가상행정팀 052-000-0000")] == []
    assert [f.kind for f in cp.contact_findings("담당 010-0000-1111")] == ["문의처"]
    personal = "가상01" + "@" + "gmail.com"            # 개인 메일 도메인(훅이 형태로 잡지 않게 나눠 씀)
    assert [f.kind for f in cp.contact_findings(personal)] == ["문의처"]
    assert cp.contact_findings("office@example.com") == []


def test_background_red_black_only_outdoor():
    assert cp.is_red_or_black("#1A1A1A") == "흑색"
    assert cp.is_red_or_black("#C8102E") == "적색"
    assert cp.is_red_or_black("#006B3C") is None and cp.is_red_or_black("#004D2B") is None
    assert cp.is_red_or_black("#F2A900") is None and cp.is_red_or_black("#FFFFFF") is None
    assert cp.background_findings("#C8102E", outdoor=False) == []
    fs = cp.background_findings("#000000", outdoor=True, prefix="현수막 1번")
    assert fs[0].kind == "바탕색" and fs[0].level == "주의" and "조례 제12조①3호" in fs[0].message


def test_signature_and_shape():
    fb = PromoSignature(file="svg/uou-signature-uou-horizontal.svg", section="기본", matched="fallback")
    assert [f.kind for f in cp.signature_findings(fb)] == ["로고"]
    ok = PromoSignature(file="svg/applied/x/y.svg", section="개편 후", matched="exact", white="box")
    assert cp.signature_findings(ok) == []
    der = ok.model_copy(update={"white": "derived"})
    assert cp.signature_findings(der)[0].level == "오류"
    assert cp.signature_shape_findings(["a-horizontal.svg", "b-vertical.svg"])[0].kind == "로고"
    assert cp.signature_shape_findings(["a-horizontal.svg", "c-horizontal.svg"]) == []


def test_qr_rules():
    assert cp.qr_findings(None)[0].level == "정보"
    assert [f.level for f in cp.qr_findings("forms.gle/x")] == ["오류"]
    long = "https://docs.google.com/forms/d/e/" + "x" * 80 + "/viewform"
    assert [f.level for f in cp.qr_findings(long)] == ["정보"]
    assert [f.level for f in cp.qr_findings("https://forms.gle/x", border_modules=0)] == ["오류"]
    assert cp.qr_findings("https://forms.gle/x") == []


def test_removed_and_type3():
    fs = cp.removed_findings({"external": 2, "script": 1, "gradient": 1, "keyframes": 1})
    assert [(f.level, f.kind) for f in fs] == [("정보", "외부 자원"), ("정보", "금지 요소"), ("주의", "애니메이션")]
    assert cp.pdf_font_findings([]) == []
    assert cp.pdf_font_findings(["AppleSDGothicNeo"])[0].kind == "글꼴 대체"


def _item(**kw):
    base = dict(id="b1", kind="가로 현수막", w_mm=5000, h_mm=900, qty=1, place="정문")
    base.update(kw)
    return BannerItem(**base)


def test_order_sheet_rules():
    order = OrderSheet(draft_due=date(2026, 11, 20), confirm_due=date(2026, 11, 18), install_on=date(2026, 12, 11),
                       post_from=date(2026, 11, 1), post_to=date(2026, 12, 11), remove_on=None)
    items = [_item(), _item(id="b2", place=""), _item(id="b3", kind="세로 현수막", w_mm=700, h_mm=4000, outdoor=True,
                                                         mount="지주"),
             _item(id="b4", w_mm=1200, h_mm=700, outdoor=True, mount="지주")]
    fs = cp.order_findings(order, items, date(2026, 12, 10))
    kinds = [(f.level, f.kind) for f in fs]
    assert ("주의", "게시 기간") in kinds                        # 41일 > 30일, 철거 빈칸
    assert sum(1 for k in kinds if k == ("주의", "게시 기간")) == 2
    assert ("오류", "지시서 빈칸") in kinds                      # 2번 설치 위치 빔
    assert sum(1 for k in kinds if k == ("정보", "규격")) == 2  # 3번 세로 4m, 4번 가로 > 세로/2
    assert sum(1 for k in kinds if k == ("오류", "지시서 일정")) == 2   # 회신 > 확정, 설치 > 행사일
    assert ("정보", "확인 필요") in kinds
    wall = cp.order_findings(OrderSheet(remove_on=date(2026, 12, 11), remove_by="가상행정팀"),
                             [_item(outdoor=True, mount="벽면", w_mm=5000, h_mm=900)], None, post_approval="학생복지팀")
    assert wall == []


def test_vendor_checks_and_outdoor_notice():
    it = _item(status="확정", vendor_checks={k: True for k in list(VENDOR_CHECKS)[:2]})
    fs = cp.vendor_check_findings(it, 1, VENDOR_CHECKS)
    assert fs and fs[0].level == "주의" and fs[0].kind == "지시서 빈칸"
    assert cp.vendor_check_findings(_item(status="의뢰"), 1, VENDOR_CHECKS) == []
    assert cp.outdoor_notice_findings([_item(outdoor=True)], ["지정게시대 규격·신청은 관할 구청 확인"])[0].kind == "지시서 빈칸"
    assert cp.outdoor_notice_findings([_item(outdoor=True)], ["지정게시대 확인", "현수막에는 조명(전기)을 쓸 수 없음"]) == []
    assert cp.outdoor_notice_findings([_item()], []) == []


def test_visible_text_inserted_value_dates_are_allowed():
    """끼운 값(신청 기한)에 든 날짜는 '근거 없는 날짜'가 아니다(E2E 2026-11-17)."""
    now = datetime(2026, 11, 1, 9, 0, tzinfo=KST)
    ev = Event(id="ev-q", title="가상 공유회", kind="공유회", starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST),
               venue=Venue(name="가상관 2층", kind="회의실"), created_at=now, updated_at=now)
    text = "가상 공유회 2026. 12. 10.(목) 14:00 가상관 2층 12월 5일까지 신청"
    assert [f for f in cp.visible_text_findings(text, ev) if f.kind == "근거 없는 날짜"]
    fs = cp.visible_text_findings(text, ev, inserted=iter(["12월 5일까지 신청"]))
    assert not [f for f in fs if f.kind == "근거 없는 날짜"]
