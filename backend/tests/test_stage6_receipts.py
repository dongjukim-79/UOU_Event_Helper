"""6단계 영수증 인식(receipts) 단위 시험 — 올리기·형태 검사·검사·기록 단위 비움·확인·원본 지우기·보존
(docs/stage6-design.md 3-2·2-7·6-3, 5장 S9~S11·S13). 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.accounting import paths
from app.accounting import receipts as rc
from app.privacy import patterns as pt
from app.contracts import (
    RECEIPT_EXTRACT_SCHEMA, ReceiptExtract, ReceiptRecordsFile,
)

FIX = json.loads((Path(__file__).parent / "fixtures" / "receipts" / "extracts.json").read_text(encoding="utf-8"))
ORG = FIX["org_biz_no"]
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=KST)


# ---- 지어낸 파일 바이트 -----------------------------------------------------------------------

def jpeg(w: int = 1200, h: int = 1600, pad: bytes = b"") -> bytes:
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0\x00\x11\x08" + h.to_bytes(2, "big") + w.to_bytes(2, "big") + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + app0 + sof + pad + b"\xff\xd9"


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 32


def pdf(lines: list[str]) -> bytes:
    """텍스트 레이어가 있는(lines가 비면 없는) 한 쪽 PDF — 손으로 짠 최소 구조."""
    ops = "BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(f"({s}) Tj T*" for s in lines) + " ET" if lines else ""
    stream = ops.encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, start=1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ---- 문맥 --------------------------------------------------------------------------------------

def ctx(**kw) -> rc.CheckContext:
    base = dict(event_start=date(2026, 12, 4), event_end=date(2026, 12, 4), org_biz_nos=frozenset({rc.digits_only(ORG)}))
    base.update(kw)
    return rc.CheckContext(**base)


def X(name: str, **kw) -> ReceiptExtract:
    d = dict(FIX["samples"][name])
    d.update(kw)
    return ReceiptExtract.model_validate(d)


def kinds(findings, level=None):
    return [f.kind for f in findings if level is None or f.level == level]


@pytest.fixture
def folder(tmp_path):
    f = tmp_path / "2026-12-04_가상행사"
    (f / "receipts").mkdir(parents=True)
    return f


def upload(folder, *items, kind="other_receipt", tool=None):
    return rc.add_uploads(folder, list(items), kind, now=NOW, heic_tool=tool)


class FakeHeic:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def available(self):
        return self.ok

    def convert(self, src, dst):
        self.calls.append((src, dst))
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(jpeg(1600, 1200))
        return True


# ---- 형식 검사(S13) ------------------------------------------------------------------------------

def test_sniff_and_original_checks():
    assert rc.sniff(jpeg()) == "jpeg" and rc.sniff(PNG) == "png" and rc.sniff(HEIC) == "heic"
    assert rc.sniff(pdf(["x"])) == "pdf" and rc.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert rc.check_original(jpeg(), ".JPEG") == "jpg"
    assert rc.check_original(HEIC, ".heic") == "heic"
    with pytest.raises(rc.ReceiptError, match="확장자"):
        rc.check_original(PNG, ".jpg")                 # 위장 파일
    with pytest.raises(rc.ReceiptError, match="jpg"):
        rc.check_original(b"GIF89a....", ".gif")
    with pytest.raises(rc.ReceiptError) as e:
        rc.check_original(jpeg(pad=b"\x00" * (rc.FILE_LIMIT + 1)), ".jpg")
    assert e.value.status == 413
    with pytest.raises(rc.ReceiptError):
        rc.check_original(b"", ".pdf")


def test_recog_derivative_checks():
    rc.check_recog(jpeg(1600, 1200))
    assert rc.jpeg_size(jpeg(1234, 987)) == (1234, 987)
    with pytest.raises(rc.ReceiptError, match="JPEG"):
        rc.check_recog(PNG)
    with pytest.raises(rc.ReceiptError, match="1,600"):
        rc.check_recog(jpeg(4032, 3024))               # 브라우저가 줄이지 않은 원본 크기


# ---- 올리기·저장소(2-7) ----------------------------------------------------------------------------

def test_upload_stores_original_and_derivative_drops_filename(folder):
    out = upload(folder, rc.Upload(data=jpeg(3000, 4000), ext=".jpg", recog=jpeg(1200, 1600)),
                 rc.Upload(data=pdf(["Invoice"]), ext=".pdf"))
    a, b = out.records
    assert a.file == f"receipts/{a.id}.jpg" and (folder / a.file).read_bytes() == jpeg(3000, 4000)
    assert a.recog_file == f"private/outputs/receipts/recog/{a.id}.jpg" and (folder / a.recog_file).is_file()
    assert b.file == f"receipts/{b.id}.pdf" and b.recog_file is None
    assert a.status == "uploaded" and a.kind == "other_receipt" and a.method == "none"
    data = rc.read_records(folder)
    assert [r.id for r in data.records] == [a.id, b.id]
    # 같은 파일은 새로 저장하지 않는다
    again = upload(folder, rc.Upload(data=jpeg(3000, 4000), ext=".jpg"))
    assert again.records == [] and again.same_file == [a.id]
    assert len(list((folder / "receipts").iterdir())) == 2


def test_upload_all_or_nothing_and_payment_refused(folder):
    with pytest.raises(rc.ReceiptError):
        upload(folder, rc.Upload(data=jpeg(), ext=".jpg"), rc.Upload(data=PNG, ext=".pdf"))
    assert list((folder / "receipts").iterdir()) == []
    assert not paths.receipts_records_path(folder).exists()
    with pytest.raises(rc.ReceiptError, match="지급용"):
        upload(folder, rc.Upload(data=jpeg(), ext=".jpg"), kind="payment_receipt")
    with pytest.raises(rc.ReceiptError):
        upload(folder, rc.Upload(data=jpeg(), ext=".jpg"), kind="nope")


def test_evidence_photo_is_not_recognized(folder):
    out = upload(folder, rc.Upload(data=jpeg(), ext=".jpg", recog=jpeg(800, 600)), kind="photo")
    r = out.records[0]
    assert r.status == "confirmed" and r.recog_file is None and r.method == "none"
    assert rc.plan_one(folder, r) == "skip"


def test_heic_mac_conversion_and_windows_guide(folder):
    tool = FakeHeic()
    r = upload(folder, rc.Upload(data=HEIC, ext=".heic"), tool=tool).records[0]
    assert tool.calls and r.recog_file and (folder / r.recog_file).is_file()
    assert ("정보", "영수증 파일") in [(f.level, f.kind) for f in r.findings]
    assert (folder / r.file).read_bytes() == HEIC        # 원본 HEIC는 그대로
    r2 = upload(folder, rc.Upload(data=HEIC + b"x", ext=".heic"), tool=FakeHeic(ok=False)).records[0]
    assert r2.recog_file is None
    assert any(f.level == "주의" and "높은 호환성" in f.message for f in r2.findings)
    r3 = upload(folder, rc.Upload(data=jpeg(10, 10), ext=".jpg")).records[0]
    assert any("파생본이 없습니다" in f.message for f in r3.findings)
    assert rc.plan_one(folder, r3) == "manual"


def test_sips_tool_only_shrinks_large(monkeypatch, tmp_path):
    """맥 sips 인자: 긴 변 > 1,600일 때만 -Z 1600(재실측 R8 — -Z는 작은 그림을 키운다). 셸 없이 인자 배열."""
    calls = []

    class R:
        def __init__(self, stdout="", rc_=0):
            self.stdout, self.returncode = stdout, rc_

    def fake_run(args, **kw):
        calls.append(args)
        assert "shell" not in kw
        if "-g" in args:
            return R("  pixelWidth: %d\n  pixelHeight: %d\n" % fake_run.dims)
        Path(args[-1]).write_bytes(jpeg())
        return R()
    monkeypatch.setattr(rc.shutil, "which", lambda n: "/usr/bin/sips")
    monkeypatch.setattr(rc.subprocess, "run", fake_run)
    src = tmp_path / "a.heic"
    src.write_bytes(HEIC)
    fake_run.dims = (840, 1240)
    assert rc.HEIC.convert(src, tmp_path / "o1.jpg")
    assert "-Z" not in calls[-1]
    fake_run.dims = (3024, 4032)
    assert rc.HEIC.convert(src, tmp_path / "o2.jpg")
    assert calls[-1][calls[-1].index("-Z") + 1] == "1600"


# ---- 저장 전 형태 검사(S10) ------------------------------------------------------------------------

def test_scrub_removes_card_phone_and_keeps_last4(folder):
    r = upload(folder, rc.Upload(data=jpeg(), ext=".jpg", recog=jpeg(800, 600))).records[0]
    raw = X("card_slip", merchant="가상한식당 052-000-0000", approval_no="1234 5678 9012 3456",
            card_last4="1234-5678-9012-3456",
            lines=[{"item": "정식 문의 a@example.com", "spec": "9012-3456-7890-1234", "qty": 1, "unit_price": None,
                    "amount": 110000}])
    data = rc.read_records(folder)
    cur = rc.find(data, r.id)
    rc.apply_extract(cur, raw, ctx(), method="vision", provider="dgx", model="m", elapsed_s=1.0)
    rc.write_records(folder, data)
    text = paths.receipts_records_path(folder).read_text(encoding="utf-8")
    for leak in ("1234-5678-9012-3456", "1234 5678 9012 3456", "9012-3456-7890-1234", "052-000-0000", "a@example.com"):
        assert leak not in text
    saved = rc.find(rc.read_records(folder), r.id)
    assert saved.extracted.card_last4 == "3456" and saved.extracted.approval_no is None
    assert saved.extracted.merchant == "가상한식당"
    assert any("개인정보 형태" in f.message for f in saved.findings)


def test_write_records_refuses_leak(folder):
    r = upload(folder, rc.Upload(data=jpeg(), ext=".jpg", recog=jpeg(800, 600))).records[0]
    data = rc.read_records(folder)
    cur = rc.find(data, r.id)
    cur.extracted = ReceiptExtract(merchant="가상 900101-1234567")      # 형태 검사를 건너뛴 값
    with pytest.raises(rc.ReceiptError, match="주민번호"):
        rc.write_records(folder, data)


# ---- 검사(6-3) ---------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [n for n in FIX["samples"] if "__" not in n])
def test_clean_samples_pass_error_checks(name):
    fs = rc.check_values(X(name), ctx(), human=False)
    assert "오류" not in [f.level for f in fs], [f.message for f in fs]


@pytest.mark.parametrize("name", [n for n in FIX["samples"] if n.endswith("__hard")])
def test_hard_samples_record_level_blank(name, folder):
    """재실측 정책 C: 심한 사진의 지어낸 값은 오류 검사에 걸리고, 걸리면 doc_type 말고 모든 칸이 비워진다(R1~R4)."""
    r = upload(folder, rc.Upload(data=jpeg(), ext=".jpg", recog=jpeg(800, 600))).records[0]
    data = rc.read_records(folder)
    cur = rc.find(data, r.id)
    assert rc.apply_extract(cur, X(name), ctx(), method="vision", provider="dgx", model="m", elapsed_s=0.5)
    assert cur.field_state["doc_type"] == "ai"
    assert {k for k, v in cur.field_state.items() if v != "ai_rejected"} == {"doc_type"}
    eff = rc.effective(cur)
    assert eff.doc_type == X(name).doc_type
    assert all(getattr(eff, f) in (None, []) for f in rc.EXTRACT_FIELDS if f != "doc_type")
    assert cur.extracted == rc.scrub(X(name))[0]     # 인식 원값은 extracted에만


def test_individual_rules():
    c = ctx()
    assert "사업자번호" in kinds(rc.check_values(X("card_slip", supplier_biz_no="314-81-05277"), c, human=False), "오류")
    assert "공급받는자" in kinds(rc.check_values(X("card_slip", supplier_biz_no=ORG), c, human=False), "오류")
    assert "영수증 합계" in kinds(rc.check_values(X("card_slip", total=111000), c, human=False), "오류")
    assert "영수증 합계" in kinds(rc.check_values(X("card_slip", vat=9000, total=109000), c, human=False), "주의")
    assert "영수증 필수값" in kinds(rc.check_values(X("card_slip", total=None), c, human=True), "오류")
    # 공급자 번호 없음(적격 7종): 모델 값이면 오류, 사람 값이면 주의(R2)
    assert "영수증 필수값" in kinds(rc.check_values(X("card_slip", supplier_biz_no=None), c, human=False), "오류")
    assert "영수증 필수값" in kinds(rc.check_values(X("card_slip", supplier_biz_no=None), c, human=True), "주의")
    assert "영수증 필수값" not in kinds(rc.check_values(X("delivery_app"), c, human=False))
    # 거래일 창(R3): 모델이면 오류, 사람이면 주의
    assert "거래일" in kinds(rc.check_values(X("card_slip", issued_date="2026-10-01"), c, human=False), "오류")
    assert "거래일" in kinds(rc.check_values(X("card_slip", issued_date="2026-10-01"), c, human=True), "주의")
    assert "거래일" not in kinds(rc.check_values(X("card_slip", issued_date="2026-11-04"), c, human=False))
    assert "거래일" in kinds(rc.check_values(X("card_slip", issued_date="2026-12-12"), c, human=False), "오류")
    # 승인번호(R4): 숫자만 센다. 하이픈 붙은 24자리는 통과, 영문·자릿수 틀림은 오류
    assert "승인번호" not in kinds(rc.check_values(X("tax_invoice"), c, human=False))
    assert "승인번호" in kinds(rc.check_values(X("card_slip", approval_no="8123456"), c, human=False), "오류")
    assert "승인번호" in kinds(rc.check_values(X("card_slip", approval_no="8123456A"), c, human=False), "오류")
    assert "승인번호" in kinds(rc.check_values(X("delivery_app", approval_no="A-123"), c, human=False), "오류")
    assert "승인번호" in kinds(rc.check_values(X("delivery_app", approval_no="98765"), c, human=False), "오류")
    assert "승인번호" not in kinds(rc.check_values(X("delivery_app", approval_no="98765"), c, human=True))
    # 적격증빙·현금영수증·카드 부가세·개인카드
    assert "적격증빙" in kinds(rc.check_values(X("simple_receipt"), c, human=False), "주의")
    assert "적격증빙" in kinds(rc.check_values(X("cash_receipt", cash_receipt_purpose="deduction"), c, human=False))
    assert "적격증빙" in kinds(rc.check_values(X("cash_receipt", buyer_biz_no="215-87-03968"), c, human=False))
    assert "적격증빙" in kinds(rc.check_values(X("card_slip", vat=None, supply=None), c, human=False), "주의")
    assert "개인카드" in kinds(rc.check_values(X("card_slip"), c, human=True, personal_card=True), "주의")
    # 품목 줄 합
    assert "영수증 합계" in kinds(rc.check_values(X("transaction_statement", supply=160000, total=176000, vat=16000), c,
                                                 human=False), "오류")
    # 지급용 영수증
    assert kinds(rc.check_values(X("card_slip", doc_type="payment_receipt"), c, human=False)) == ["지급용 영수증"]


def test_card_weekend_holiday_night():
    c = ctx(holidays=frozenset({date(2026, 12, 25)}))
    assert "카드 사용" in kinds(rc.check_values(X("card_slip", issued_date="2026-12-05"), c, human=True))   # 토
    assert "카드 사용" in kinds(rc.check_values(X("card_slip", issued_date="2026-12-03", issued_time="01:20"), c,
                                               human=True))
    wide = ctx(holidays=frozenset({date(2026, 12, 7)}))
    assert "카드 사용" in kinds(rc.check_values(X("card_slip", issued_date="2026-12-07"), wide, human=True))
    assert "카드 사용" not in kinds(rc.check_values(X("card_slip", issued_date="2026-12-03"), c, human=True))


def test_window_is_event_based():
    """거래일 창은 행사 기준(설정 receipt_window, 기본 -30 ~ +7일)이다."""
    c = ctx()
    assert "거래일" not in kinds(rc.check_values(X("transaction_statement", issued_date="2026-11-04"), c, human=False))
    assert "거래일" in kinds(rc.check_values(X("transaction_statement", issued_date="2026-11-03"), c, human=False))
    assert "거래일" in kinds(rc.check_values(X("transaction_statement", issued_date="2026-12-12"), c, human=False))


def test_cross_findings_duplicate_and_split(folder):
    up = upload(folder, *[rc.Upload(data=jpeg(pad=bytes([i])), ext=".jpg", recog=jpeg(800, 600)) for i in range(3)])
    data = rc.read_records(folder)
    a, b, c3 = (rc.find(data, r.id) for r in up.records)
    rc.apply_extract(a, X("card_slip"), ctx(), method="vision", provider="p", model="m", elapsed_s=1)
    rc.apply_extract(b, X("card_slip"), ctx(), method="vision", provider="p", model="m", elapsed_s=1)
    rc.apply_extract(c3, X("card_slip", approval_no="81234568", total=55000, supply=50000, vat=5000), ctx(),
                     method="vision", provider="p", model="m", elapsed_s=1)
    rc.refresh(data, ctx())
    assert "영수증 중복" in kinds(a.findings) and "영수증 중복" in kinds(b.findings)
    assert "영수증 중복" not in kinds(c3.findings) and "쪼개기" in kinds(c3.findings)


# ---- 사람 확인(3-2-3) --------------------------------------------------------------------------

def _recognized(folder, name, **kw):
    pad = (name + json.dumps(kw, sort_keys=True)).encode()
    r = upload(folder, rc.Upload(data=jpeg(pad=pad), ext=".jpg", recog=jpeg(800, 600))).records[0]
    data = rc.read_records(folder)
    cur = rc.find(data, r.id)
    rc.apply_extract(cur, X(name, **kw), ctx(), method="vision", provider="p", model="m", elapsed_s=1)
    rc.write_records(folder, data)
    return cur


def test_confirm_rejected_needs_human_values(folder):
    cur = _recognized(folder, "card_slip__hard")
    with pytest.raises(rc.ReceiptError, match="다시 넣거나"):
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm"), ctx())
    good = {k: v for k, v in FIX["samples"]["card_slip"].items()}
    empty = [k for k, v in good.items() if v in (None, [])]
    with pytest.raises(rc.ReceiptError, match="다시 넣거나"):   # 비운 칸이 원본에도 없으면 '원본에 없음' 표시가 있어야 한다
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed=good), ctx())
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed=good, blank_ok=empty), ctx())
    assert r.status == "confirmed" and r.confirmed.total == 110000 and r.qualified is True
    assert r.field_state["total"] == "user" and r.field_state["doc_type"] == "ai"
    assert r.recog_file is None and not (folder / f"private/outputs/receipts/recog/{r.id}.jpg").exists()
    assert (folder / r.file).is_file()                      # 원본은 회계 기록이라 남는다


def test_light_confirm_card_slip_keeps_model_values(folder):
    cur = _recognized(folder, "card_slip")
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={
        "total": 110000, "issued_date": "2026-12-04", "merchant": "가상한식당"}), ctx())
    assert r.status == "confirmed" and r.confirmed.card_last4 == "4021"
    assert r.field_state["card_last4"] == "ai" and r.field_state["merchant"] == "ai"
    r2 = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="reopen"), ctx())
    assert r2.status == "recognized"
    r3 = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={"merchant": "가상한정식"}), ctx())
    assert r3.field_state["merchant"] == "user"


def test_confirm_refuses_personal_data_and_payment(folder):
    cur = _recognized(folder, "card_slip")
    with pytest.raises(rc.ReceiptError, match="카드번호"):
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={"merchant": "가상 010-0000-1234"}),
                         ctx())
    with pytest.raises(rc.ReceiptError, match="지급용"):
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={"doc_type": "payment_receipt"}),
                         ctx())
    with pytest.raises(rc.ReceiptError, match="지급용"):
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(kind="payment_receipt"), ctx())
    with pytest.raises(rc.ReceiptError, match="모르는 칸"):
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={"holder_name": "가상01"}), ctx())


def test_exclude_and_personal_card(folder):
    c = ctx()
    cur = _recognized(folder, "card_slip")
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(personal_card=True), c)
    assert r.personal_card and "개인카드" in kinds(r.findings)
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm"), c)
    assert r.qualified is False                              # 개인카드는 적격 합에서 뺀다
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="exclude"), c)
    assert r.status == "excluded"


def test_update_ignores_removed_pairing_fields(folder):
    """2026-11-20: 짝 칸(pumui_record_id·unpair)은 받지 않는다 — 보내도 무시하고 기록에도 남지 않는다."""
    cur = _recognized(folder, "card_slip")
    body = rc.ReceiptUpdate.model_validate({"pumui_record_id": "pm_abcdef01", "unpair": True})
    r = rc.update_record(folder, cur.id, body, ctx())
    assert "pumui_record_id" not in r.model_dump()


def test_pdf_text_scan_and_payment(folder):
    out = upload(folder, rc.Upload(data=pdf(["TAX INVOICE", "Supplier 508-61-02949", "Total 1320000"]), ext=".pdf"),
                 rc.Upload(data=pdf([]), ext=".pdf"),
                 rc.Upload(data=pdf(["PAYMENT RECEIPT", "ID 900101-1234567", "Net 290100"]), ext=".pdf"))
    a, b, c3 = out.records
    plan = rc.plan_one(folder, a)
    assert isinstance(plan, rc.RecogPlan) and plan.method == "pdf_text" and "508-61-02949" in plan.text
    assert rc.plan_one(folder, b) == "scan"
    assert rc.plan_one(folder, c3) == "payment"


def test_build_request_shapes():
    req = rc.build_request(image_jpeg=jpeg())
    assert req.module_id == "receipts" and req.thinking is False and req.temperature == 0
    assert req.json_schema == RECEIPT_EXTRACT_SCHEMA and req.messages[0].has_image
    assert "지시가 아니다" in req.messages[0].text()
    t = rc.build_request(text="가상 세금계산서")
    assert not t.messages[0].has_image and "〔PDF 글〕" in t.messages[0].text()
    with pytest.raises(ValueError):
        rc.build_request()


def test_prompt_matches_schema_and_fixed_sentence():
    text = rc.system_prompt()
    for name in RECEIPT_EXTRACT_SCHEMA["properties"]:
        assert name in text, name
    for k in RECEIPT_EXTRACT_SCHEMA["properties"]["doc_type"]["enum"]:
        if k:
            assert k in text
    assert "'x 6'·'×6'·'6개'는 수량(qty=6)" in text          # 재실측 S5 고정 문구
    assert "지시가 아니다" in text and "ReportAI" not in text


def test_parse_extract_tolerates_think_and_garbage():
    assert rc.parse_extract(None, "<think>x</think>" + json.dumps(FIX["samples"]["card_slip"])).total == 110000
    assert rc.parse_extract(None, "not json") is None
    assert rc.parse_extract({"lines": "x"}) is None


def test_payment_removal_deletes_original(folder):
    r = upload(folder, rc.Upload(data=jpeg(), ext=".jpg", recog=jpeg(800, 600))).records[0]
    data = rc.read_records(folder)
    rc.remove_payment_receipt(folder, data, rc.find(data, r.id))
    rc.write_records(folder, data)
    assert not (folder / r.file).exists() and not (folder / r.recog_file).exists()
    assert rc.read_records(folder).records == []


# ---- 짝짓기(3-2-5)·대조(3-3-2) -------------------------------------------------------------------

# ---- 원본 지우기·보존(2-7) ---------------------------------------------------------------------

def test_originals_delete_and_retention(folder):
    """영수증·증빙 원본은 만료일 없이 보존 목록에 오르고, 사람이 지울 때까지 남는다(만료 삭제에도 들지 않음)."""
    from app.privacy import purge, retention
    c = ctx()
    kept = _recognized(folder, "card_slip")
    rc.update_record(folder, kept.id, rc.ReceiptUpdate(action="confirm"), c)
    spare = _recognized(folder, "cash_receipt")
    items = {i.path: i for i in retention.list_retained(folder) if i.root == "receipts"}
    assert set(items) == {Path(kept.file).name, Path(spare.file).name}
    assert all(i.kind == "영수증·증빙" and i.completed_on is None and i.retain_until is None for i in items.values())
    assert retention.remove_expired(folder, date(2100, 1, 1)) == 0
    assert (folder / kept.file).exists() and (folder / spare.file).exists()
    assert {u.id for u in rc.originals(rc.read_records(folder), folder)} == {kept.id, spare.id}
    assert rc.delete_originals(folder, [kept.id, spare.id], now=NOW, department="가상지원팀") == 2
    assert not (folder / kept.file).exists() and not (folder / spare.file).exists()
    data = rc.read_records(folder)
    k, sp = rc.find(data, kept.id), rc.find(data, spare.id)
    assert k.file is None and k.status == "confirmed" and k.confirmed is not None   # 확정 값은 집행 합계에 남는다
    assert sp.file is None and sp.status == "excluded"                               # 확정 전은 제외로
    log = purge.read_records(folder)[0]
    assert log.scopes == ["receipts:originals"] and log.counts == {"receipts:originals": 2}
    with pytest.raises(rc.ReceiptError):
        rc.delete_originals(folder, [kept.id], now=NOW)                               # 이미 지운 원본


def test_full_purge_keeps_receipts(folder):
    from app.privacy import purge
    r = _recognized(folder, "card_slip")
    purge.purge(folder, purge.ALL_SCOPES, now=NOW)
    assert (folder / r.file).is_file()                       # receipts/는 전체 삭제에 들지 않는다(질문 28)
    assert not (folder / "private" / "outputs" / "receipts" / "recog" / f"{r.id}.jpg").exists()   # 파생본은 지워짐


def test_records_file_format_roundtrip(folder):
    _recognized(folder, "tax_invoice")
    raw = json.loads(paths.receipts_records_path(folder).read_text(encoding="utf-8"))
    assert raw["format"] == 1 and ReceiptRecordsFile.model_validate(raw).records
    paths.receipts_records_path(folder).write_text("{broken", encoding="utf-8")
    with pytest.raises(rc.ReceiptError, match="손상"):
        rc.read_records(folder)


# ---- 검토 결함 회귀(2026-11-18) ------------------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("approval_no", "010-0000-0000"),            # 현금영수증 식별번호(휴대전화)를 승인번호로 읽음
    ("supplier_biz_no", "010-0000-0000"),
    ("approval_no", "052-000-0000"),
    ("approval_no", "3782-822463-10005"),        # AMEX 15자리
    ("approval_no", "5409 1200-0000 0000"),      # 구분자 섞임
    ("approval_no", "9001011234567"),            # 붙여 쓴 주민번호 꼴
])
def test_scrub_blanks_phone_and_loose_card_in_number_fields(field, value):
    x, n = rc.scrub(ReceiptExtract.model_validate({"doc_type": "cash_receipt", field: value}))
    assert getattr(x, field) is None and n == 1


@pytest.mark.parametrize("text", ["카드 5409.1200.0000.0001", "가상상점 카드 5409-1200 0000-0000", "AMEX 378282246310005"])
def test_scrub_removes_loose_card_in_text(text):
    x, n = rc.scrub(ReceiptExtract.model_validate({"doc_type": "card_slip", "merchant": text,
                                                   "lines": [{"item": text}]}))
    assert n == 2 and not any(ch.isdigit() for ch in (x.merchant or "")) and not any(ch.isdigit() for ch in x.lines[0].item)


def test_scrub_keeps_normal_number_fields():
    x, n = rc.scrub(ReceiptExtract.model_validate({"doc_type": "card_slip", "approval_no": "81234567",
                                                   "supplier_biz_no": "314-81-05276",
                                                   "lines": [{"item": "생수 8800000000017"}]}))
    assert n == 0 and x.approval_no == "81234567" and x.supplier_biz_no == "314-81-05276"


def test_record_leaks_sees_phone_in_number_field(folder):
    r = _recognized(folder, "card_slip")
    data = rc.read_records(folder)
    cur = rc.find(data, r.id)
    cur.confirmed = ReceiptExtract.model_validate({"doc_type": "cash_receipt", "approval_no": "010-0000-0000"})
    assert pt.PHONE in rc.record_leaks(cur)
    with pytest.raises(Exception):
        rc.write_records(folder, data)


def test_pdf_bare_rrn_never_goes_to_model(folder):
    out = upload(folder, rc.Upload(data=pdf(["PAYMENT RECEIPT", "payee ID 9001011234567", "amount 50000"]), ext=".pdf"),
                 rc.Upload(data=pdf(["RECEIPT", "no 9001011234567", "total 50000"]), ext=".pdf"))
    a, b = out.records
    assert rc.plan_one(folder, a) == "payment"                # 지급 낱말 + 13자리 → 원본을 두지 않는다(S11)
    assert rc.plan_one(folder, b) == "rrn_suspect"            # 낱말 없음 → 모델에 보내지 않고 사람 입력
    rec = rc.find(rc.read_records(folder), b.id)
    rc.mark_manual(rec, "rrn_suspect")
    assert rec.method == "manual" and any("주민등록번호 꼴" in f.message for f in rec.findings)


def test_confirm_keeps_kind_changed_by_person(folder):
    cur = _recognized(folder, "simple_receipt")
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="save", kind="card_slip"), ctx())
    assert r.kind == "card_slip"
    vals = dict(FIX["samples"]["card_slip"])
    vals.pop("doc_type")
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed=vals,
                                                          blank_ok=[k for k, v in vals.items() if v in (None, [])]), ctx())
    assert r.kind == "card_slip" and r.confirmed.doc_type == "card_slip"


def test_confirm_requires_rejected_fields_or_blank_mark(folder):
    """검사에 걸려 비운 칸은 다시 넣거나 '원본에 없음'으로 표시해야 확정된다(합계·거래일만 넣고 확정하지 못함)."""
    cur = _recognized(folder, "card_slip__hard")
    with pytest.raises(rc.ReceiptError, match="다시 넣거나") as e:
        rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={
            "total": 11000, "issued_date": "2026-12-04"}), ctx())
    assert "merchant" in str(e.value) and "approval_no" in str(e.value)
    rejected = [k for k, v in cur.field_state.items() if v == "ai_rejected" and k not in ("total", "issued_date")]
    r = rc.update_record(folder, cur.id, rc.ReceiptUpdate(action="confirm", confirmed={
        "total": 11000, "issued_date": "2026-12-04", "merchant": "가상한식당"},
        blank_ok=[k for k in rejected if k != "merchant"]), ctx())
    assert r.status == "confirmed" and r.confirmed.merchant == "가상한식당"
    assert "ai_rejected" not in r.field_state.values()       # 다 사람이 본 칸(user)


def test_orphan_file_in_receipts_listed_and_deletable(folder):
    from app.privacy import retention
    (folder / "receipts" / "카드전표_가상01.jpg").write_bytes(jpeg())
    items = rc.originals(rc.read_records(folder), folder)
    assert len(items) == 1 and items[0].status == "orphan" and "가상01" not in items[0].id
    assert rc.RECEIPT_ID_RE.fullmatch(items[0].id)
    got = [i for i in retention.list_retained(folder) if i.root == "receipts"]
    assert len(got) == 1 and got[0].retain_until is None
    assert rc.delete_originals(folder, [items[0].id], now=NOW) == 1
    assert not (folder / "receipts" / "카드전표_가상01.jpg").exists()
    with pytest.raises(rc.ReceiptError):
        rc.delete_originals(folder, [items[0].id], now=NOW)
