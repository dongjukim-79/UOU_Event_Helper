"""인쇄(명패·서명부) 시험 — docs/stage3-design.md 3-1·3-2·5장·6-2·6-3, 9장 '명패'·'인쇄 글꼴'·'서명부'.

- 위쪽: 브라우저 없이 도는 단위 시험(대상·문안·글꼴 고르기·명단 HMAC·검사·HWPX 표 후처리).
- 아래쪽: 헤드리스 Chromium(2단계 find_browser)과 인쇄 글꼴이 있어야 도는 통합 시험. 없으면 건너뛴다.
값은 모두 지어낸 것이다(가상NN·가상기관).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.contracts import (
    NameplateInputs, PrintRequest, RosterFile, Settings, SigninEvidence, SigninInputs,
)
from app.exporter.pdf import find_browser, pdf_page_boxes
from app.printing import checks, fonts, nameplate, rosterdata, signin
from app.printing import store as pst
from app.printing.api import retain_until
from app.printing.fit import CALL as FIT_CALL
from app.printing.fit import FIT_JS
from app.printing.html_pdf import PrintError, html_to_pdf
from app.printing.service import run_print
from print_support import make_event, person, sample_people, write_roster

TTF = b"\x00\x01\x00\x00" + b"\x00" * 60


# =============================================================================
# 대상·문안
# =============================================================================

def test_nameplate_targets_default_vip_order_and_overrides():
    people = sample_people()
    got = [a.id[-2:] for a in nameplate.targets(people, NameplateInputs())]
    # 내빈 1~5(의전 순서) → 발표자 6(순서 없음). 참석자·스태프·불참 내빈(14)은 빠짐
    assert got == ["01", "02", "03", "04", "05", "06"]
    people[6].nameplate = True          # 참석자 한 명을 켬
    people[0].nameplate = False         # 내빈 한 명을 끔
    got = [a.id[-2:] for a in nameplate.targets(people, NameplateInputs())]
    assert "07" in got and "01" not in got
    allp = nameplate.targets(sample_people(), NameplateInputs(include_attendees=True))
    assert len(allp) == 12 and all(a.category != "스태프" for a in allp)


def test_face_text_modes():
    a = person(1, category="내빈", name="가상01", position="총장", affiliation="가상대학교", name_en="Gasang One")
    t = nameplate.face_text(a, NameplateInputs())
    assert (t.sub, t.main, t.main_small, t.en) == ("가상대학교", "가상01", "총장", "")
    t = nameplate.face_text(a, NameplateInputs(bilingual=True, default_plate_text="성명"))
    assert (t.main, t.main_small, t.en) == ("가상01", "", "Gasang One")
    a.plate_text = "직위"
    assert nameplate.face_text(a, NameplateInputs()).main == "총장"
    a.position = ""
    assert nameplate.face_text(a, NameplateInputs()).main == "가상01"   # 빈 명패 대신 성명(검사가 오류로 알림)


def test_geometry_layouts_and_custom_limits():
    g = nameplate.geometry(NameplateInputs())
    assert (g.page_w, g.page_h, g.face_h) == (210, 297, 99)
    g = nameplate.geometry(NameplateInputs(layout="a4_tri_landscape"))
    assert (g.page_w, g.page_h, g.face_h) == (297, 210, 70)
    g = nameplate.geometry(NameplateInputs(layout="custom", custom_w_mm=250, custom_h_mm=80))
    assert (g.page_w, g.page_h) == (297, 210)
    with pytest.raises(ValueError):
        nameplate.geometry(NameplateInputs(layout="custom", custom_w_mm=400, custom_h_mm=80))
    with pytest.raises(ValueError):
        nameplate.geometry(NameplateInputs(layout="custom"))


def test_signin_rows_order_and_absent():
    people = sample_people()
    rows = signin.rows(people, SigninInputs())
    assert "a_test00000014" not in [a.id for a in rows]          # 불참 제외
    assert [a.id[-2:] for a in rows[:5]] == ["01", "02", "03", "04", "05"]
    assert len(signin.rows(people, SigninInputs(include_absent=True))) == len(people)
    by_aff = signin.rows(people, SigninInputs(order="소속별"))
    affs = [a.affiliation for a in by_aff]
    assert affs == sorted(affs)
    names = [a.name for a in signin.rows(people, SigninInputs(order="가나다"))]
    assert names == sorted(names)


def test_signin_columns_fixed_five_plus_options():
    assert [c.label for c in signin.columns(SigninInputs())] == ["연번", "소속", "직위", "성명", "서명"]
    cols = signin.columns(SigninInputs(extra_columns=["비고", "영문"]))
    assert [c.label for c in cols] == ["연번", "소속", "직위", "성명", "영문 성명", "서명", "비고"]
    assert abs(sum(c.weight for c in cols) - 100) < 1e-6


def test_signin_markdown_has_no_contact_columns_and_escapes():
    people = [person(1, name="가상|01", phone="010-0000-0001", email="v01@example.com", car_plate="00가0000")]
    md = signin.build_markdown(_event(), people, SigninInputs(blank_rows=2))
    assert "010-0000" not in md and "example.com" not in md and "00가" not in md
    assert "가상\\|01" in md
    assert md.count("\n| ") == 1 + 3                      # 머리행 + 사람 1 + 빈 행 2
    assert signin.NOTICE_LINES[1] in md


def _event():
    from app.events.schema import Event
    from print_support import EVENT
    now = datetime(2026, 11, 16, tzinfo=timezone.utc)
    return Event.model_validate({**EVENT, "id": "e_test0001", "created_at": now, "updated_at": now})


def test_signin_head_markdown_passes_fact_check_and_detects_change():
    ev = _event()
    head = signin.head_markdown(ev, SigninInputs(content_line="가상 사업 협의"))
    assert "2026. 12. 4.(금) 14:00" in head and "가상관 101호" in head and "내용: 가상 사업 협의" in head
    meta = pst.PrintMeta(module_id="signin_paper", created_at=datetime.now(timezone.utc), files=[],
                         field_hashes={}, head_markdown=head, printed_count=0)
    assert [f for f in checks.signin_findings(ev, RosterFile(), SigninInputs(), meta) if f.kind != "인원"] == []
    moved = ev.model_copy(update={"starts_at": datetime.fromisoformat("2026-12-05T14:00:00+09:00")})
    kinds = {f.kind for f in checks.signin_findings(moved, RosterFile(), SigninInputs(), meta)}
    assert "필수 사실 누락" in kinds


def test_signin_findings_count_and_evidence():
    ev = _event()
    roster = RosterFile(attendees=sample_people())
    meta = pst.PrintMeta(module_id="signin_paper", created_at=datetime.now(timezone.utc), files=[],
                         field_hashes={}, printed_count=3)
    inputs = SigninInputs(evidence=SigninEvidence(funding="가상 사업", marked_at=datetime.now(timezone.utc)))
    kinds = [f.kind for f in checks.signin_findings(ev, roster, inputs, meta)]
    assert "인원" in kinds and "증빙" in kinds
    meta.printed_count = 13
    inputs.evidence.scan_files = ["signin/서명부_스캔_01.pdf"]
    assert checks.signin_findings(ev, roster, inputs, meta) == []


def test_retain_until_uses_privacy_rule():
    # 만료일 계산은 삭제(F) 갈래 규칙 하나만 쓴다(완결일 다음 학년도 3월 1일 + 5년, 그날 만료)
    assert retain_until(None) is None
    assert retain_until(date(2026, 12, 20)) == date(2032, 3, 1)
    assert retain_until(date(2027, 1, 15)) == date(2032, 3, 1)      # 1·2월은 앞 학년도
    assert retain_until(date(2027, 3, 5)) == date(2033, 3, 1)


# =============================================================================
# HWPX 표 후처리(손으로 만든 표)
# =============================================================================

def _tc(r, c, text, w=1000, h=2202):
    return (f'<hp:tc name="" header="{1 if r == 0 else 0}"><hp:subList id=""><hp:p><hp:run><hp:t>{text}</hp:t></hp:run>'
            f'</hp:p></hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
            f'<hp:cellSz width="{w}" height="{h}"/></hp:tc>')


def test_fix_table_sets_row_height_and_column_ratio():
    head = ["연번", "소속", "직위", "성명", "서명"]
    rows = [head, ["1", "가상기관", "교수", "가상01", ""], ["2", "", "", "", ""]]
    tbl = ('<hp:tbl rowCnt="3" colCnt="5"><hp:sz width="50000" widthRelTo="ABSOLUTE" height="6606" heightRelTo="ABSOLUTE"/>'
           + "".join("<hp:tr>" + "".join(_tc(r, c, t) for c, t in enumerate(row)) + "</hp:tr>"
                     for r, row in enumerate(rows)) + "</hp:tbl>")
    other = '<hp:tbl rowCnt="1" colCnt="1"><hp:sz width="900" height="100"/><hp:tr>' + _tc(0, 0, "제목") + "</hp:tr></hp:tbl>"
    sec = "<hs:sec>" + other + tbl + "</hs:sec>"
    weights = [c.weight for c in signin.columns(SigninInputs())]
    out, ok = signin.fix_table(sec, weights=weights, row_h=3118)
    assert ok
    assert out.startswith("<hs:sec>" + other)                              # 다른 표는 그대로
    sizes = re.findall(r'<hp:cellSz width="(\d+)" height="(\d+)"/>', out[len("<hs:sec>" + other):])
    widths = [int(w) for w, _ in sizes[:5]]
    assert widths == [5000, 15000, 7500, 10000, 12500] and sum(widths) == 50000
    assert {int(h) for _, h in sizes[5:]} == {3118}                        # 몸 행
    assert {int(h) for _, h in sizes[:5]} == {2202}                        # 머리행은 그대로
    assert 'height="8438"' in out                                           # 2202 + 3118 × 2


# =============================================================================
# 명단 HMAC·출력 기록
# =============================================================================

def test_salt_created_once_and_hash_depends_on_fields_only(tmp_path):
    k1 = rosterdata.salt(tmp_path)
    assert len(k1) == 32 and rosterdata.salt(tmp_path) == k1
    assert rosterdata.salt(tmp_path / "other", create=False) is None
    people = sample_people()
    fields = ["name", "position"]
    h = rosterdata.roster_hash(k1, people, fields)
    people[0].phone = "010-0000-0009"                       # 이 모듈이 읽지 않는 필드
    assert rosterdata.roster_hash(k1, people, fields) == h
    people[0].position = "부총장"
    assert rosterdata.roster_hash(k1, people, fields) != h
    assert rosterdata.roster_hash(b"x" * 32, people, fields) != rosterdata.roster_hash(k1, people, fields)
    assert "가상" not in h and len(h) == 16


def test_resolve_file_blocks_traversal(tmp_path):
    d = pst.files_dir(tmp_path, "nameplate")
    d.mkdir(parents=True)
    (d / "명패_2026-12-04_01.pdf").write_bytes(b"%PDF")
    (tmp_path / "private" / "roster").mkdir(parents=True)
    (tmp_path / "private" / "roster" / "roster.json").write_text("{}")
    assert pst.resolve_file(tmp_path, "nameplate", "명패_2026-12-04_01.pdf").name == "명패_2026-12-04_01.pdf"
    for bad in ("../../roster/roster.json", "..", "/etc/passwd", ".hidden.pdf", "없음.pdf", "a/b.pdf"):
        with pytest.raises(pst.PrintNotFound):
            pst.resolve_file(tmp_path, "nameplate", bad)
    with pytest.raises(pst.PrintNotFound):
        pst.check_module("plan")
    assert pst.next_name(tmp_path, "nameplate", "명패_2026-12-04", ".pdf") == "명패_2026-12-04_02.pdf"


# =============================================================================
# 6-2 명패 검사(출력 기록을 직접 써서)
# =============================================================================

def _np_meta(**kw) -> pst.PrintMeta:
    return pst.PrintMeta(module_id="nameplate", created_at=datetime.now(timezone.utc), files=[], field_hashes={}, **kw)


def test_nameplate_findings(tmp_path):
    people = sample_people()
    roster = RosterFile(attendees=people)
    inputs = NameplateInputs()
    kinds = {f.kind: f for f in checks.nameplate_findings(tmp_path, roster, inputs, None)}
    assert "명패 누락" in kinds and "아직 출력하지" in kinds["명패 누락"].message
    # 1·2번째만 출력한 기록 → 나머지 대상(3~6번째) 누락, 오류
    from app import changes as ch
    targets = nameplate.targets(people, inputs)
    ch.record_output(None, tmp_path, "nameplate", [a.model_copy() for a in targets[:2]],
                     at=datetime.now(timezone.utc))
    found = checks.nameplate_findings(tmp_path, roster, inputs, _np_meta())
    miss = [f for f in found if f.kind == "명패 누락"]
    assert miss and miss[0].level == "오류" and "3·4·5·6번째" in miss[0].message
    assert all("가상" not in f.message for f in found)            # 이름을 쓰지 않는다
    # 2번째 사람 직위가 바뀜 → 명단 바뀜(주의)
    people[1].position = "부처장"
    found = checks.nameplate_findings(tmp_path, roster, inputs, _np_meta())
    assert any(f.kind == "명단 바뀜" and "2번째" in f.message for f in found)
    # 압축·글꼴 다름
    found = checks.nameplate_findings(tmp_path, roster, inputs.model_copy(update={"font_sha256": "a" * 64}),
                                      _np_meta(squeezed={targets[0].id: 0.5}, font_sha256="b" * 64))
    kinds = {f.kind for f in found}
    assert {"글자 압축", "글꼴 다름"} <= kinds
    # '직위만'인데 직위 빔 → 명단 빈칸 오류
    people[0].plate_text = "직위"
    people[0].position = ""
    assert any(f.kind == "명단 빈칸" and f.level == "오류"
               for f in checks.nameplate_findings(tmp_path, roster, inputs, _np_meta()))
    # 대상 0명
    empty = checks.nameplate_findings(tmp_path, RosterFile(), inputs, None)
    assert [f.kind for f in empty] == ["명패 누락"] and "0명" in empty[0].message


# =============================================================================
# 글꼴 고르기
# =============================================================================

def test_font_resolve_order(tmp_path, monkeypatch):
    monkeypatch.setattr(fonts, "_system_dirs", lambda: [])
    monkeypatch.setattr(fonts, "BUNDLED_DIR", tmp_path / "동봉없음")   # 앱 동봉 Pretendard가 없는 경우(4단계 시험은 따로)
    brand = tmp_path / "brand"
    brand.mkdir()
    (brand / "YDYGO135.ttf").write_bytes(TTF)
    (brand / "YDYGO165.ttf").write_bytes(TTF + b"b")
    got = fonts.resolve(Settings(brand_font_dir=str(brand)))
    assert got.label.startswith("학교 서체") and [w for _, w in got.faces] == [400, 700]
    # 학교 서체 없음 → 설정 글꼴 폴더의 Pretendard(TTF가 없으면 OTF)
    pre = tmp_path / "fonts" / "pretendard"
    pre.mkdir(parents=True)
    (pre / "Pretendard-Regular.otf").write_bytes(b"OTTO" + b"\x00" * 60)
    s = Settings(brand_font_dir=str(tmp_path / "없음"))
    s.exporter.font_dirs = [str(tmp_path / "fonts")]
    got = fonts.resolve(s)
    assert got.label == "Pretendard" and [w for _, w in got.faces] == [400]
    assert "format('opentype')" in got.css() and "file://" in got.css()
    sha = got.sha256
    (pre / "Pretendard-Regular.otf").write_bytes(b"OTTO" + b"\x01" * 61)
    fonts._SHA_CACHE.clear()
    assert fonts.resolve(s).sha256 != sha                     # 파일이 바뀌면 해시가 바뀐다(글꼴 다름)
    # 아무것도 없음 → 오류(대체 글꼴로 인쇄하지 않음)
    s2 = Settings(brand_font_dir=str(tmp_path / "없음"))
    with pytest.raises(fonts.FontNotFound):
        fonts.resolve(s2)
    # 글꼴 파일이 아닌 것은 받지 않는다
    (brand / "YDYGO135.ttf").write_bytes(b"not a font")
    with pytest.raises(fonts.FontNotFound):
        fonts.resolve(Settings(brand_font_dir=str(brand)))


# =============================================================================
# 통합: 헤드리스 Chromium + 인쇄 글꼴
# =============================================================================

def _browser():
    b = find_browser()
    if not b.ok:
        pytest.skip(f"PDF 인쇄 브라우저 없음: {b.detail}")
    return b


def _font(settings: Settings | None = None):
    try:
        return fonts.resolve(settings or Settings())
    except fonts.FontNotFound as e:
        pytest.skip(str(e))


def _pdffonts(pdf: Path) -> str:
    if not shutil.which("pdffonts"):
        pytest.skip("pdffonts 없음")
    return subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True).stdout


def _pdftext(pdf: Path) -> list[str]:
    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext 없음")
    out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
    return out.split("\f")


def test_html_to_pdf_loads_font_file_then_fits(tmp_path):
    b = _browser()
    f = _font()
    doc = (f"<!doctype html><html><head><meta charset='utf-8'><style>{f.css()}@page{{size:210mm 297mm;margin:0}}"
           f"body{{font-family:{f.stack}}}.box{{width:60mm}}.fit{{display:inline-block;white-space:nowrap;font-size:20mm}}"
           f"</style></head><body><div class='box' data-fit-box><span class='fit' data-min='0.45' data-fit-id='x:name'>"
           f"가상긴이름가상긴이름</span></div><script>{FIT_JS}</script></body></html>")
    res = html_to_pdf(doc, tmp_path / "a.pdf", title="시험 문서", evaluate=FIT_CALL, browser=b)
    assert res.fonts and all(x.startswith(fonts.FAMILIES) for x in res.fonts)
    assert any(x.startswith(fonts.FAMILY) for x in res.fonts)          # 4단계 이름 'UEH Brand' + 별칭 'UEH Print'
    (fit,) = res.fit
    assert fit["id"] == "x:name" and fit["font_ratio"] == pytest.approx(0.45, abs=0.01) and fit["scale_x"] < 1
    assert pdf_page_boxes(tmp_path / "a.pdf") == [(pytest.approx(595, abs=1), pytest.approx(842, abs=1))]
    emb = [ln for ln in _pdffonts(tmp_path / "a.pdf").splitlines()[2:] if ln.strip()]
    assert emb and all(" yes " in ln for ln in emb)                 # 글꼴 파일이 박힘
    assert not any("AppleSDGothic" in ln or "Malgun" in ln for ln in emb) or f.label == "맑은 고딕"


def test_html_to_pdf_missing_font_file_is_error(tmp_path):
    b = _browser()
    missing = (tmp_path / "없는글꼴.ttf").as_uri()
    doc = (f"<!doctype html><html><head><style>@font-face{{font-family:'UEH Print';src:url('{missing}')}}"
           "body{font-family:'UEH Print'}</style></head><body>가상</body></html>")
    with pytest.raises(PrintError, match="글꼴을 불러오지 못했습니다"):
        html_to_pdf(doc, tmp_path / "x.pdf", title="t", browser=b)
    assert not (tmp_path / "x.pdf").exists()
    with pytest.raises(PrintError, match="선언되지"):
        html_to_pdf("<!doctype html><html><head></head><body>a</body></html>", tmp_path / "y.pdf", title="t",
                    browser=b)


@pytest.mark.parametrize("layout, size", [("a4_tri_portrait", (595, 842)), ("a4_tri_landscape", (842, 595)),
                                          ("a4_tent", (842, 595))])
def test_nameplate_print_pages_and_cumulative_reprint(tmp_path, layout, size):
    b = _browser()
    _font()
    store, event, folder = make_event(tmp_path)
    people = sample_people()
    write_roster(folder, people, revision=3)
    pst.write_inputs(folder, "nameplate", NameplateInputs(layout=layout, blanks=2))
    out = run_print(event, folder, "nameplate", PrintRequest(), Settings(), browser=b)
    main = pst.files_dir(folder, "nameplate") / out.files[0]
    assert out.files == ["명패_2026-12-04_01.pdf", "명패_대조표.pdf"]
    boxes = pdf_page_boxes(main)
    assert len(boxes) == 6 + 2                                   # 대상 6명 + 빈 명패 2
    assert all(bx == (pytest.approx(size[0], abs=1), pytest.approx(size[1], abs=1)) for bx in boxes)
    meta = pst.read_meta(folder, "nameplate")
    assert meta.roster_revision == 3 and meta.font_sha256 and "@roster" not in meta.field_hashes   # 출력 대상 기록만
    raw = (folder / "outputs" / "nameplate" / "meta.json").read_text(encoding="utf-8")
    assert "가상" not in raw.replace("가상 연구성과 공유회", "")      # meta에 이름 없음
    assert pst.read_inputs(folder, "nameplate").font_sha256 == meta.font_sha256   # 처음 글꼴 고정
    assert not [f for f in checks.nameplate_findings(folder, rosterdata.load_roster(folder),
                                                     pst.read_inputs(folder, "nameplate"), meta)
                if f.kind == "명패 누락"]
    # 새 내빈 추가 → 누락. 한 장 다시 뽑기 뒤에는 누락이 없고 나머지도 누락으로 뜨지 않는다(누적)
    people.append(person(20, category="내빈", position="관장", precedence=7))
    write_roster(folder, people, revision=4)
    found = checks.nameplate_findings(folder, rosterdata.load_roster(folder), pst.read_inputs(folder, "nameplate"),
                                      pst.read_meta(folder, "nameplate"))
    assert any(f.kind == "명패 누락" and "대상 6번째(1명)" in f.message for f in found)   # 의전 순서 7 → 순서 없는 발표자보다 앞
    out2 = run_print(event, folder, "nameplate", PrintRequest(only_ids=["a_test00000020"]), Settings(), browser=b)
    assert out2.files[0] == "명패_재출력_a_test00000020_01.pdf"
    assert len(pdf_page_boxes(pst.files_dir(folder, "nameplate") / out2.files[0])) == 1
    found = checks.nameplate_findings(folder, rosterdata.load_roster(folder), pst.read_inputs(folder, "nameplate"),
                                      pst.read_meta(folder, "nameplate"))
    assert not [f for f in found if f.kind == "명패 누락"]
    from app import changes as ch
    assert ch.changes(event, folder, "nameplate").people == {}          # 합쳐서 7명 모두 기록됨


def test_nameplate_long_name_squeezed_and_checklist(tmp_path):
    b = _browser()
    _font()
    store, event, folder = make_event(tmp_path)
    write_roster(folder, sample_people())
    out = run_print(event, folder, "nameplate", PrintRequest(), Settings(), browser=b)
    fit = {f["id"]: f for f in out.fit}
    assert fit["a_test00000001:name"]["scale_x"] == 1 and fit["a_test00000001:name"]["font_ratio"] == 1
    long_en = fit["a_test00000004:name"]
    assert long_en["font_ratio"] == pytest.approx(0.45, abs=0.01) and long_en["scale_x"] < nameplate.SQUEEZE_WARN
    found = checks.nameplate_findings(folder, rosterdata.load_roster(folder), pst.read_inputs(folder, "nameplate"),
                                      pst.read_meta(folder, "nameplate"))
    assert any(f.kind == "글자 압축" and "4번째" in f.message for f in found)
    pages = _pdftext(pst.files_dir(folder, "nameplate") / "명패_대조표.pdf")
    text = "\n".join(pages)
    assert "명패 대조표" in text and "출력 기록 없음 0명" in text and text.count("출력됨") == 6


def test_nameplate_font_change_warns(tmp_path, monkeypatch):
    b = _browser()
    f = _font()
    store, event, folder = make_event(tmp_path)
    write_roster(folder, sample_people())
    run_print(event, folder, "nameplate", PrintRequest(), Settings(), browser=b)
    from app.printing import service
    other = fonts.FontChoice(label=f.label, faces=f.faces, sha256="0" * 64)
    monkeypatch.setattr(service, "resolve", lambda s: other)
    out = run_print(event, folder, "nameplate", PrintRequest(only_ids=["a_test00000001"]), Settings(), browser=b)
    assert out.warnings and "글꼴 다름" in out.warnings[0]
    found = checks.nameplate_findings(folder, rosterdata.load_roster(folder), pst.read_inputs(folder, "nameplate"),
                                      pst.read_meta(folder, "nameplate"))
    assert any(x.kind == "글꼴 다름" for x in found)


def test_signin_pdf_60_people_pages_header_repeat(tmp_path):
    b = _browser()
    _font()
    store, event, folder = make_event(tmp_path)
    people = [person(i, affiliation=f"가상기관{i % 7}") for i in range(1, 61)]
    people.append(person(61, attendance="불참"))
    write_roster(folder, people)
    pst.write_inputs(folder, "signin_paper", SigninInputs(formats=["pdf"], blank_rows=5))
    out = run_print(event, folder, "signin_paper", PrintRequest(), Settings(), browser=b)
    assert out.files == ["서명부_2026-12-04_01.pdf"]
    pdf = pst.files_dir(folder, "signin_paper") / out.files[0]
    pages = [p for p in _pdftext(pdf) if p.strip()]
    assert len(pages) == len(pdf_page_boxes(pdf)) >= 3
    for i, p in enumerate(pages, start=1):
        assert p.count("참석자 서명부") == 1 and p.count("연번") == 1          # 쪽마다 머리 1번
        assert "울산대학교" in p and re.search(rf"\b{i}\s*/\s*{len(pages)}\b", p)
        assert "서명을 거부할 수 있으며" in p                                  # 수집 고지 반복
        assert "2026. 12. 4.(금) 14:00" in p
    text = "\n".join(pages)
    assert "가상60" in text and "가상61" not in text                          # 불참 제외
    assert re.search(r"\b65\b", text)                                         # 빈 행도 연번이 이어짐
    meta = pst.read_meta(folder, "signin_paper")
    assert meta.printed_count == 60 and meta.head_markdown.startswith("# 가상 연구성과 공유회 참석자 서명부")
    assert checks.signin_findings(event, rosterdata.load_roster(folder), pst.read_inputs(folder, "signin_paper"),
                                  meta) == []


@pytest.mark.exporter
def test_signin_hwpx_postfix(tmp_path):
    from app.exporter import kordoc as kd
    try:
        k = kd.Kordoc.locate()
    except kd.ExporterError as e:
        pytest.skip(f"내보내기 도구 없음: {e}")
    b = _browser()
    _font()
    store, event, folder = make_event(tmp_path)
    write_roster(folder, [person(i) for i in range(1, 31)])
    pst.write_inputs(folder, "signin_paper", SigninInputs(row_height_mm=11))
    out = run_print(event, folder, "signin_paper", PrintRequest(), Settings(), browser=b, kordoc=k)
    assert out.files == ["서명부_2026-12-04_01.pdf", "서명부_2026-12-04_01.hwpx"] and out.warnings == []
    hwpx = pst.files_dir(folder, "signin_paper") / out.files[1]
    assert k.validate(hwpx) == []
    with zipfile.ZipFile(hwpx) as z:
        sec = z.read("Contents/section0.xml").decode("utf-8")
    tbl = sec[sec.index('repeatHeader="1"') - 400:]
    heights = re.findall(r'<hp:cellSz width="\d+" height="(\d+)"/>', tbl)
    assert heights.count("3118") == 5 * (30 + 5)                                  # 몸 행 높이 약 11mm
    assert "끝." not in re.sub(r"<[^>]+>", "", sec)
    assert "가상30" in sec
    meta = pst.read_meta(folder, "signin_paper")
    assert {e.format for e in meta.exports} == {"pdf", "hwpx"}


def test_print_failure_keeps_previous_files(tmp_path, monkeypatch):
    b = _browser()
    _font()
    store, event, folder = make_event(tmp_path)
    write_roster(folder, sample_people())
    run_print(event, folder, "nameplate", PrintRequest(), Settings(), browser=b)
    before = pst.list_files(folder, "nameplate")
    from app import privacy
    snap_path = privacy.roster_snapshot_path(folder, "nameplate")
    snap_before = snap_path.read_bytes()
    from app.printing import service

    def boom(*a, **k):
        raise PrintError("가짜 실패")
    monkeypatch.setattr(service, "render_many", boom)
    with pytest.raises(PrintError):
        run_print(event, folder, "nameplate", PrintRequest(), Settings(), browser=b)
    assert pst.list_files(folder, "nameplate") == before
    assert snap_path.read_bytes() == snap_before                         # 실패하면 출력 기록도 그대로
    assert not [p for p in pst.files_dir(folder, "nameplate").iterdir() if p.name.startswith(".tmp-")]


def test_print_empty_targets_error(tmp_path):
    _font()
    store, event, folder = make_event(tmp_path)
    write_roster(folder, [person(1)])          # 참석자뿐
    pst.write_inputs(folder, "nameplate", NameplateInputs(blanks=0))
    with pytest.raises(PrintError, match="0명"):
        run_print(event, folder, "nameplate", PrintRequest(), Settings(), browser=find_browser())
    with pytest.raises(ValueError):
        run_print(event, folder, "nameplate", PrintRequest(only_ids=["a_없음"]), Settings())
    with pytest.raises(ValueError):
        run_print(event, folder, "signin_paper", PrintRequest(only_ids=["a_test00000001"]), Settings())
