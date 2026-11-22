"""새 행사 가져오기 — 단위 시험(docs/event-import-design.md 6-1 backend 1·2·3·7·12와 merge 규칙). 값은 모두 지어낸 것이다.

실제 kordoc 시험(node·고정 설치 kordoc이 없으면 건너뜀)은 앱의 HWPX 생성(Kordoc.generate)·openpyxl·손으로 만든 DOCX로
표본을 만들어 읽는다. 파일 하나 0.3초 안팎(2026-11-22 실측) — 느리면 -m 'not exporter'로 뺄 수 있다.
"""
from __future__ import annotations

import io
import stat
import zipfile
from datetime import date
from pathlib import Path

import pytest

from app.contracts import ImportBudgetRow
from app.importer import budget_rules, convert, extract, intake, limits, merge, pdfpage, prior, references, ziputil
from app.importer.intake import Item


# ---- 1. 변환기 바꿔 끼우기 ----------------------------------------------------------------------------

def _conv(**kw) -> convert.Converter:
    base = dict(kordoc=lambda src, out: src.read_bytes().decode("utf-8"), pdf_text=lambda d: ("", 0),
                pdf_pages=lambda d: ([], 0), heic=lambda a, b: False)
    base.update(kw)
    return convert.Converter(**base)


def test_convert_branches(tmp_path):
    orig = tmp_path / "orig"
    c = _conv()
    r = convert.convert(Item("a/계획.hwpx", "계획.hwpx", "hwpx", "# 제목\n본문".encode()), "s1", orig, c)
    assert (r.kind, r.status, r.markdown) == ("hwpx", "read", "# 제목\n본문")
    assert not list(orig.glob("*"))                                       # 원본은 읽은 뒤 바로 지운다
    r = convert.convert(Item("b.csv", "b.csv", "text", "항목,금액\n다과,1000\n".encode("cp949")), "s2", orig, c)
    assert r.markdown.splitlines()[0] == "| 항목 | 금액 |" and "| 다과 | 1000 |" in r.markdown
    r = convert.convert(Item("c.txt", "c.txt", "text", b"\xff\xfe\x00"), "s3", orig, c)
    assert r.status == "failed"
    r = convert.convert(Item("d.exe", "d.exe", None, b"MZ"), "s4", orig, c)
    assert r.status == "skipped" and r.kind is None and "형식" in r.reason
    big = "가" * (limits.FILE_CHARS + 10)
    r = convert.convert(Item("e.md", "e.md", "text", big.encode()), "s5", orig, c)
    assert r.status == "partial" and r.truncated and len(r.markdown) == limits.FILE_CHARS


def test_convert_tool_missing_and_xls_failure(tmp_path):
    def missing(src, out):
        raise convert.ToolMissing(convert.NO_KORDOC)

    def broken(src, out):
        raise convert.ConvertFailed("x")
    r = convert.convert(Item("a.hwp", "a.hwp", "hwp", b"x"), "s1", tmp_path, _conv(kordoc=missing))
    assert r.status == "skipped" and r.reason == convert.NO_KORDOC
    r = convert.convert(Item("a.xls", "a.xls", "xls", b"x"), "s1", tmp_path, _conv(kordoc=broken))
    assert r.status == "failed" and "xlsx로 저장" in r.reason


def test_pdf_text_vs_scan(tmp_path):
    text = ("가상 공유회 계획 " * 10, 1)
    r = convert.convert(Item("a.pdf", "a.pdf", "pdf", b"%PDF"), "s1", tmp_path, _conv(pdf_text=lambda d: text))
    assert r.kind == "pdf_text" and r.status == "read"
    pages = [pdfpage.png_gray(2, 2, 2, b"\0" * 4)] * 4
    r = convert.convert(Item("b.pdf", "b.pdf", "pdf", b"%PDF"), "s2", tmp_path,
                        _conv(pdf_text=lambda d: ("짧음", 6), pdf_pages=lambda d: (pages, 6)))
    assert r.kind == "pdf_scan" and r.status == "partial" and len(r.images) == 4 and "앞 4쪽" in r.reason

    def no_tool(d):
        raise convert.ToolMissing("스캔 문서를 그림으로 바꾸는 도구가 없습니다 — 쪽을 캡처해 그림으로 넣어 주세요")
    r = convert.convert(Item("c.pdf", "c.pdf", "pdf", b"%PDF"), "s3", tmp_path,
                        _conv(pdf_text=lambda d: ("", 1), pdf_pages=no_tool))
    assert r.status == "skipped" and "캡처" in r.reason


def test_image_checks(tmp_path):
    ok = pdfpage.png_gray(10, 5, 10, bytes(50))
    r = convert.convert(Item("a.png", "a.png", "image", ok), "s1", tmp_path, _conv())
    assert r.status == "read" and r.images[0][0] == "image/png"
    wide = pdfpage.png_gray(limits.IMAGE_LONG_SIDE + 1, 1, limits.IMAGE_LONG_SIDE + 1, bytes(limits.IMAGE_LONG_SIDE + 1))
    r = convert.convert(Item("b.png", "b.png", "image", wide), "s2", tmp_path, _conv())
    assert r.status == "skipped"
    heic = b"\0\0\0\x18ftypheic" + b"\0" * 20
    r = convert.convert(Item("c.heic", "c.heic", "image", heic), "s3", tmp_path, _conv())
    assert r.status == "skipped" and "JPG로 저장" in r.reason and not list(tmp_path.glob("s3*"))


def test_kordoc_unescape():
    assert convert._unescape_kordoc(r"| 다과비 | =B2\*C2 | a\|b |") == "| 다과비 | =B2*C2 | a｜b |"


# ---- 2. 실제 kordoc ------------------------------------------------------------------------------

def _kordoc_or_skip():
    from app.exporter.kordoc import ExporterError, Kordoc
    try:
        return Kordoc.locate()
    except ExporterError as e:
        pytest.skip(f"kordoc 없음: {e}")


def _docx(path: Path) -> None:
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def cell(t):
        return f"<w:tc><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:tc>"
    body = (f'<w:document {w}><w:body><w:p><w:r><w:t>가상 협조 공문</w:t></w:r></w:p><w:tbl>'
            f"<w:tr>{cell('항목')}{cell('금액')}</w:tr><w:tr>{cell('현수막')}{cell('50,000')}</w:tr>"
            "</w:tbl></w:body></w:document>")
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", body)


@pytest.mark.exporter
def test_real_kordoc_reads_hwpx_docx_xlsx_offline(tmp_path, monkeypatch):
    k = _kordoc_or_skip()
    md = ("# 가상 공유회 계획(안)\n\n재원: 가상 사업비\n\n| 항목 | 산출근거 | 금액 |\n|---|---|---|\n"
          "| 다과비 | 5,000원 × 40명 | 200,000 |\n| 합계 | | 200,000 |\n")
    samples = tmp_path / "samples"
    k.generate(md, samples / "계획.hwpx", ["--preset", "보고서"])
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["항목", "단가", "수량", "금액"])
    ws.append(["다과비", 5000, 40, "=B2*C2"])
    wb.save(samples / "예산.xlsx")
    _docx(samples / "공문.docx")

    from app.exporter import kordoc as kmod
    seen: list[tuple[list, dict | None]] = []
    real_run = kmod.Kordoc.run

    def spy(self, args, **kw):
        seen.append((list(args), kw.get("extra_env")))
        return real_run(self, args, **kw)
    monkeypatch.setattr(kmod.Kordoc, "run", spy)
    conv = convert.Converter.default()
    orig = tmp_path / "work" / "orig"
    out = {}
    for i, name in enumerate(("계획.hwpx", "예산.xlsx", "공문.docx"), start=1):
        it = Item(name, name, intake.kind_of(name), (samples / name).read_bytes())
        out[name] = convert.convert(it, f"s{i}", orig, conv)
        assert out[name].status == "read", (name, out[name].reason)
    assert "| 다과비 | 5,000원 × 40명 | 200,000 |" in out["계획.hwpx"].markdown
    assert "=B2*C2" in out["예산.xlsx"].markdown                        # 역슬래시 이스케이프를 푼다
    assert "| 현수막 | 50,000 |" in out["공문.docx"].markdown
    assert len(seen) == 3
    for args, env in seen:
        assert env == {"KORDOC_OFFLINE": "1"} and "--no-images" in args and "--ocr" not in args
    assert not list((tmp_path / "work").rglob("*.*"))                  # 원본·출력·images/ 없음
    found = budget_rules.extract([("s1", out["계획.hwpx"].markdown), ("s2", out["예산.xlsx"].markdown)])
    assert [(r.name, r.unit_price, r.quantity) for r in found.rows] == [("다과비", 5000, 40)]
    assert found.check.ok and found.source.value == "가상 사업비"


# ---- 3. 예산 규칙 --------------------------------------------------------------------------------

def test_budget_rules_cases():
    md = """재원: 가상 연구지원 사업비

| 비목 | 항목 | 산출근거 | 금액 | 비고 |
| --- | --- | --- | --- | --- |
| 회의비 | 다과비 | 5,000원 × 40명 | 200,000 | |
| 인쇄비 | 자료집 | 4,000원 x 40부 × 2회 | 330,000 | 양면 |
| | 현수막 | | 50,000원 | |
| 소계 | | | 580,000 | |
| 합계 | | | 590,000 | |
"""
    f = budget_rules.extract([("s1", md)])
    rows = {r.name: r for r in f.rows}
    assert (rows["다과비"].unit_price, rows["다과비"].quantity, rows["다과비"].unit) == (5000, 40, "명")
    assert (rows["자료집"].quantity, rows["자료집"].basis) == (80, "40부 × 2회")
    assert rows["자료집"].warnings == ["자료 금액 330,000원과 계산 320,000원이 다릅니다"]
    assert (rows["현수막"].unit_price, rows["현수막"].quantity) == (50000, 1)
    assert rows["다과비"].category == "회의비" and rows["자료집"].note == "양면"
    assert "합계" not in rows and "소계" not in rows
    assert f.check.source_total == 590000 and f.check.computed_total == 570000 and not f.check.ok
    assert "590,000원" in f.check.message
    assert f.source.value == "가상 연구지원 사업비" and f.source.method == "rule"


def test_budget_formula_dedupe_and_zero_price_kept():
    plan = "| 항목 | 금액 |\n| --- | --- |\n| 다과비 | 200,000 |\n"
    xl = ("| 항목 | 단가 | 수량 | 금액 |\n| --- | --- | --- | --- |\n| 다과비 | 200000 | 1 | =B2*C2 |\n"
          "| 기념품 | 123457 | 3 | =B3*C3 |\n")
    f = budget_rules.extract([("s1", plan), ("s2", xl)])
    assert [(r.name, r.source_id) for r in f.rows] == [("다과비", "s1"), ("기념품", "s2")]
    assert f.rows[1].warnings == []                                      # 수식 칸은 비교하지 않는다
    assert f.rows[1].unit_price == 123457                                # tidy()의 한도 0원 규칙을 쓰지 않는다
    assert f.check.source_total is None and f.check.ok


def test_non_budget_tables_are_ignored():
    md = "| 구분 | 내용 |\n| --- | --- |\n| 행사명 | 가상 공유회 |\n"
    assert budget_rules.extract([("s1", md)]).rows == []


# ---- 7. zip ---------------------------------------------------------------------------------------

def _zip(entries, *, utf8=True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            if isinstance(name, zipfile.ZipInfo):
                z.writestr(name, data)
            else:
                z.writestr(name, data)
    return buf.getvalue()


def test_zip_rejects_escape_absolute_link():
    for bad in ("../x.txt", "/abs.txt", "a/../../x.txt", "c:x.txt"):
        with pytest.raises(ziputil.ZipRejected):
            ziputil.extract(_zip([(bad, b"x")]))
    info = zipfile.ZipInfo("link")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ziputil.ZipRejected):
        ziputil.extract(_zip([(info, b"/etc/passwd")]))
    with pytest.raises(ziputil.ZipRejected):
        ziputil.extract(b"not a zip")
    with pytest.raises(ziputil.ZipRejected):
        ziputil.extract(b"PK\x03\x04broken")


def test_zip_limits(monkeypatch):
    with pytest.raises(ziputil.ZipSkipped):
        ziputil.extract(_zip([(f"f{i}.txt", b"x") for i in range(limits.ZIP_ENTRIES + 1)]))
    monkeypatch.setattr(limits, "ZIP_TOTAL", 100)
    with pytest.raises(ziputil.ZipSkipped):
        ziputil.extract(_zip([("a.txt", b"x" * 60), ("b.txt", b"x" * 60)]))


def test_zip_size_lie_is_refused():
    data = bytearray(_zip([("a.txt", b"x" * 1000)]))
    # 중앙 디렉터리와 지역 머리의 '푼 크기'를 10으로 속인다(읽으면 더 크다)
    cd = data.rfind(b"PK\x01\x02")
    data[cd + 24:cd + 28] = (10).to_bytes(4, "little")
    data[22:26] = (10).to_bytes(4, "little")
    with pytest.raises((ziputil.ZipSkipped, ziputil.ZipRejected)):
        ziputil.extract(bytes(data))


def test_zip_cp949_names_top_strip_and_nested_zip():
    # 한글 윈도우 압축처럼: 이름을 cp949 바이트로, UTF-8 표시(0x800)를 끈다. 최상위 '자료/'는 벗긴다
    data = _cp949_zip([("자료/계획서.txt", "가상".encode()), ("자료/안/속.zip", b"PK\x03\x04"),
                       ("자료/__MACOSX/._x", b"x"), ("자료/.DS_Store", b"x")])
    out = ziputil.extract(data)
    assert [n for n, _ in out.files] == ["계획서.txt"]
    assert out.skipped == [("안/속.zip", "압축 파일 안의 압축 파일은 풀지 않습니다")]


def _cp949_zip(entries) -> bytes:
    """이름을 cp949 바이트로 적고 UTF-8 표시를 끈 zip(한글 윈도우 압축). 같은 길이의 ASCII 이름으로 쓴 뒤 바이트를 바꾼다."""
    buf = io.BytesIO()
    marks = []
    with zipfile.ZipFile(buf, "w") as z:
        for n, (name, data) in enumerate(entries):
            c = name.encode("cp949")
            mark = (f"N{n}_" + "q" * len(c))[:len(c)].encode()
            marks.append((mark, c))
            z.writestr(zipfile.ZipInfo(mark.decode()), data)
    raw = buf.getvalue()
    for mark, c in marks:
        raw = raw.replace(mark, c)
    info = zipfile.ZipFile(io.BytesIO(raw)).infolist()[0]
    assert info.flag_bits & 0x800 == 0
    return raw


def test_intake_paths_and_expand():
    assert intake.normalize_path("폴더\\안\\a.hwpx", "a.hwpx") == "폴더/안/a.hwpx"
    for bad in ("../a", "/a", "C:/a", "a/../../b", "a\0b"):
        with pytest.raises(intake.IntakeError):
            intake.normalize_path(bad, "x")
    z = _zip([("2026/계획.hwpx", b"# x")])
    items = intake.expand([intake.Upload("자료.zip", "자료.zip", z)])
    assert [(i.path, i.kind) for i in items] == [("자료.zip/계획.hwpx", "hwpx")]
    bad = _zip([("../x.txt", b"x")])
    with pytest.raises(intake.IntakeError):
        intake.expand([intake.Upload("자료.zip", "자료.zip", bad)])


def test_prior_detection_depth_and_loose_event_json():
    ev = b'{"id": "x", "title": "t", "starts_at": "2026-01-01T10:00:00+09:00"}'
    items = [Item("a/b/c/d/event.json", "event.json", None, ev)]
    assert intake.find_prior_roots(items) == []                         # 3단계 깊이는 보지 않는다
    loose = [Item("event.json", "event.json", None, ev), Item("계획.hwpx", "계획.hwpx", "hwpx", b"#")]
    got = intake.split(loose)
    assert got.prior is not None and got.prior.root == "" and set(got.prior.files) == {"event.json"}
    assert [i.name for i in got.items] == ["계획.hwpx"]


# ---- 12. pypdfium2 -------------------------------------------------------------------------------------

def test_scan_pdf_page_to_png():
    pdfium = pytest.importorskip("pypdfium2")
    doc = pdfium.PdfDocument.new()
    doc.new_page(595, 842)
    buf = io.BytesIO()
    doc.save(buf)
    pngs, total = pdfpage.render_pages(buf.getvalue())
    assert total == 1 and pngs[0][:4] == b"\x89PNG"
    info = convert.image_info(pngs[0])
    assert info is not None and max(info[1], info[2]) <= limits.SCAN_LONG_SIDE
    assert pdfpage.render_pages(b"%PDF-broken") == ([], 0)


def test_pdfium_missing_branch(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **kw):
        if name == "pypdfium2":
            raise ImportError("없음")
        return real(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(pdfpage.ToolMissing):
        pdfpage.render_pages(b"%PDF")
    with pytest.raises(convert.ToolMissing):
        convert.pdfium_pages(b"%PDF")


# ---- 3-2 다듬기 ------------------------------------------------------------------------------------

def test_merge_formats():
    assert merge.parse_date("2027. 3. 18.(목)") == date(2027, 3, 18)
    assert merge.parse_date("2027년 3월 18일") == date(2027, 3, 18)
    assert merge.parse_date("3월 18일") is None
    assert merge.parse_time("오후 2시") == "14:00" and merge.parse_time("9:5") == "09:05"
    assert merge.parse_time("25:00") is None
    assert merge.parse_bool("예") is True and merge.parse_bool("없음") is False and merge.parse_bool("?") is None


def test_merge_rules():
    src = [merge.SourceText("s1", "| 행사명 | 가상 공유회 |\n| 인원 | 40명 |"), merge.SourceText("s2", "", image=True)]

    def f(v, s="s1", e="", c="high"):
        return {"value": v, "source": s, "evidence": e, "confidence": c}
    parsed = {"fields": {
        "title": f("가상 공유회", e="행사명 | 가상 공유회"), "kind": f("파티"), "venue.kind": f("강당", "s2"),
        "audience.capacity": f("약 40명", e="인원 | 40명"), "audience.external": f("포함"),
        "organizer.co_hosts": f("가상A, 가상B·가상C"), "end_date": f("2026-01-02"), "start_time": f("오후 2시 30분"),
        "venue.map_url": f("javascript:alert(1)"), "notes": f("메모", "s7")},
        "program": [], "budget_categories": [], "budget_extra": [], "doc_types": [],
        "needs_decision": [{"field": "x", "message": f"다름 {i}"} for i in range(12)]}
    m = merge.merge(parsed, src, [], None, date(2026, 11, 22))
    v = {x.field: x for x in m.values}
    assert v["title"].confidence == "high"
    assert "kind" not in v and v["venue.kind"].value == "강당" and v["venue.kind"].confidence == "high"
    assert v["audience.capacity"].value == 40 and v["audience.external"].value is True
    assert v["organizer.co_hosts"].value == ["가상A", "가상B", "가상C"]
    assert v["start_time"].value == "14:30" and v["start_time"].confidence == "low"
    assert "venue.map_url" not in v and v["notes"].source_id is None and v["notes"].confidence == "low"
    assert "end_date" not in v
    reasons = [(d.key, d.reason) for d in m.decisions]
    assert ("end_date", "old_date") in reasons and ("date", "missing") in reasons
    assert ("purpose", "missing") in reasons   # 계획서 등 만들 때 꼭 필요한 목적도 정해야 할 것으로
    assert sum(1 for d in m.decisions if d.reason == "conflict") == limits.MAX_CONFLICTS
    assert all(d.key == "other" for d in m.decisions if d.reason == "conflict")


# ---- 3-1 요청 ---------------------------------------------------------------------------------------

def test_order_and_request_shape():
    a = [extract.AiSource("s1", "기타.txt", "b", "x", guess="other"),
         extract.AiSource("s2", "예산안.xlsx", "a", "| a |\n| --- |", guess="budget", tables=1),
         extract.AiSource("s3", "계획서.hwpx", "c", "x", guess="plan")]
    assert [s.sid for s in extract.order_for_ai(a)] == ["s3", "s2", "s1"]
    req = extract.build_request(extract.order_for_ai(a), [ImportBudgetRow(name="다과비", unit_price=5000, quantity=40,
                                                                           unit="명")], date(2026, 11, 22))
    first = req.messages[0].content[0].text
    assert "2026-11-22" in first and "1. (비목 없음) · 다과비 · 5,000원 × 40명" in first and "- s3: 계획서.hwpx" in first
    assert req.json_schema["required"][0] == "fields" and "\\" not in req.system


def test_guess_doc():
    assert extract.guess_doc("2026 공유회 계획(안).hwpx") == "plan"
    assert extract.guess_doc("예산안.xlsx") == "budget"
    assert extract.guess_doc("자료.hwp", "# 행사장 사용 협조 요청") == "coop_letter"
    assert extract.guess_doc("x.txt", "아무 글") == "other"


# ---- 2-4 허용 키 ------------------------------------------------------------------------------------

def test_filter_inputs_allowlist():
    co = {"approval_ref": "가상-1", "reply_due": "2026-03-01", "recipients": ["가상팀"],
          "requests": [{"department": "가상팀", "request": "의자", "due": "2026-03-01", "reply_method": "메일"}]}
    out = prior.filter_inputs("coop_letter", co)
    assert out == {"recipients": ["가상팀"], "requests": [{"department": "가상팀", "request": "의자",
                                                                "reply_method": "메일"}]}
    assert prior.filter_inputs("scenario", {"mc": {"x": 1}, "guests": [1]}) is None
    assert prior.filter_inputs("survey", {"a": 1}) is None


# ---- 4. references ---------------------------------------------------------------------------------

def test_references_mask_cut_and_for_prompt(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    now = datetime(2026, 11, 22, tzinfo=timezone.utc)
    big = "가" * (limits.REF_KEEP_CHARS + 5)
    docs = references.save(tmp_path, [("계획.hwpx", "주민 900101-1234567 카드 1234-5678-9012-3456 전화 010-1111-2222",
                                       "plan", "import"), ("큰.txt", big, "budget", "import"),
                                      ("공문.hwp", "공문", "coop_letter", "import")], now=now)
    text = (tmp_path / "references" / f"{docs[0].id}.md").read_text(encoding="utf-8")
    assert "900101" not in text and "1234-5678" not in text and text.count("[가림]") == 2
    assert "010-1111-2222" in text                                       # 문의처는 둔다
    assert (tmp_path / "references" / f"{docs[1].id}.md").read_text(encoding="utf-8").rstrip().endswith("(뒤는 줄였습니다)")
    refs = references.for_prompt(tmp_path, "plan")
    assert [r.name for r in refs] == ["계획.hwpx", "큰.txt"]
    assert sum(len(r.text) for r in refs) <= references.PROMPT_TOTAL and len(refs[1].text) <= references.PROMPT_EACH
    assert references.for_prompt(tmp_path, "budget_table") == []
    assert [r.name for r in references.for_prompt(tmp_path, "coop_letter")] == ["공문.hwp", "계획.hwpx"]
    (tmp_path / "references" / "index.json").write_text("{깨짐", encoding="utf-8")
    assert references.for_prompt(tmp_path, "plan") == []
    assert references.for_prompt(tmp_path / "없음", "plan") == []
