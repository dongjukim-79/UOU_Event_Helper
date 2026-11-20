"""명단 가져오기 — 읽기·인코딩·머리 행·열 대응·민감 열·정규화(docs/stage3-design.md 2-4, 9장).

표본은 tests/fixtures/roster/(make_samples.py가 만든 지어낸 값)만 쓴다.
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.contracts import ColumnMapping
from app.roster import columns as cols
from app.roster import importer
from app.roster import normalize as nz
from app.roster import reader

FIX = Path(__file__).parent / "fixtures" / "roster"


def _parse(name: str, mapping: ColumnMapping | None = None, config_dir=None) -> importer.Parsed:
    f = FIX / name
    return importer.parse(f.read_bytes(), f.suffix, mapping, config_dir)


def _summary(p: importer.Parsed) -> list[dict]:
    return [{**r.values, **{f"동의:{k}": v for k, v in r.consent.items()}} for r in p.rows]


# ---- 인코딩 ----------------------------------------------------------------------------

def test_encodings_give_same_result():
    base = _summary(_parse("googleform.xlsx"))
    for name, enc in [("gf_utf8.csv", "utf-8"), ("gf_utf8sig.csv", "utf-8-sig"), ("gf_cp949.csv", "cp949"),
                      ("gf_utf16.txt", "utf-16-le")]:
        p = _parse(name)
        assert p.workbook.encoding == enc
        assert _summary(p) == base, name


def test_xls_and_unknown_extension_rejected():
    with pytest.raises(reader.ImportFormatError, match=".xlsx로 다시 저장"):
        reader.read(b"\xd0\xcf\x11\xe0", ".xls")
    with pytest.raises(reader.ImportFormatError):
        reader.read(b"x", ".pdf")
    with pytest.raises(reader.ImportFormatError, match="엑셀 파일을 열지"):
        reader.read(b"not a zip", ".xlsx")


def test_undecodable_text_is_import_format():
    # cp949로도 풀리지 않는 바이트
    with pytest.raises(reader.ImportFormatError):
        reader.decode_text(b"\xff\xff\xff\x80\x80")


# ---- 머리 행·병합 ----------------------------------------------------------------------

def test_manual_two_header_rows_merged_cells_and_sum_row():
    p = _parse("manual.xlsx")
    assert p.mapping.header_row == 4 and p.mapping.header_rows == 2
    by_label = {c.label: p.mapping.columns[c.key] for c in p.columns}
    assert by_label["인적사항 성 명"] == "name" and by_label["인적사항 직 위"] == "position"
    assert by_label["연락처 핸드폰"] == "phone" and by_label["연락처 E-mail"] == "email"
    assert by_label["연번"] == cols.DROP
    assert len(p.rows) == 6 and p.skipped == [11]                          # 합계 행 건너뜀
    first3 = [r.values.get("affiliation") for r in p.rows[:3]]
    assert len(set(first3)) == 1 and first3[0]                            # 소속 세로 병합이 펼쳐짐
    assert p.rows[0].values["name"] == "가상10"                           # '가 상 10' → 공백 없앰
    assert p.rows[0].values["phone"] == "010-0000-0010"                   # 숫자로 저장된 전화(앞 0 빠짐)
    assert p.rows[0].values["email"] == "user10@example.com"              # 소문자


def test_title_row_above_header_is_not_parent_header():
    wb = Workbook()
    ws = wb.active
    ws["A1"] = "가상 행사 참석자 명단"
    ws.merge_cells("A1:C1")
    ws.append(["성명", "소속", "휴대전화"])
    ws.append(["가상01", "가상기관", "010-0000-0001"])
    buf = io.BytesIO()
    wb.save(buf)
    p = importer.parse(buf.getvalue(), ".xlsx", None, None)
    assert p.mapping.header_row == 2 and p.mapping.header_rows == 1
    assert [c.label for c in p.columns] == ["성명", "소속", "휴대전화"]


def test_multiple_sheets_and_choice():
    p = _parse("uwin_like.xlsx")
    assert p.workbook.sheets == ["Sheet1", "메모"] and p.sheet == "Sheet1"
    p2 = _parse("uwin_like.xlsx", ColumnMapping(fingerprint="", sheet="메모"))
    assert p2.sheet == "메모" and p2.rows == []


def test_formula_without_cache_reads_empty():
    wb = Workbook()
    ws = wb.active
    ws.append(["성명", "소속", "비고"])
    ws.append(["가상01", "가상기관", "=1+1"])        # openpyxl이 쓴 수식 칸은 계산값이 없다
    buf = io.BytesIO()
    wb.save(buf)
    p = importer.parse(buf.getvalue(), ".xlsx", None, None)
    assert p.rows[0].values.get("note") is None


# ---- 열 대응 ---------------------------------------------------------------------------

def test_googleform_question_headers_phone_before_plate():
    p = _parse("googleform.xlsx")
    by_label = {c.label: p.mapping.columns[c.key] for c in p.columns}
    assert by_label["휴대전화 번호 (- 포함)"] == "phone"
    assert by_label["차량번호 (주차등록이 필요한 경우만)"] == "car_plate"
    assert by_label["이메일 주소"] == "email"                 # '주소'가 있어도 민감 열이 아니다
    assert by_label["개인정보 수집·이용에 동의하십니까?"] == "consent_collect"
    assert by_label["안내 문자 발송을 위한 연락처 이용에 동의하십니까?"] == "consent_contact"
    assert by_label["차량번호를 주차 관리 업체 시스템에 입력하는 것에 동의하십니까?"] == "consent_parking"


def test_number_alone_is_not_a_field():
    assert cols.field_for("번호") is None and cols.field_for("연번") is None
    assert cols.field_for("휴대전화 번호") == "phone" and cols.field_for("차량 번호") == "car_plate"
    assert cols.field_for("영문 성명") == "name_en" and cols.field_for("성 명") == "name"


def test_sensitive_header_forced_drop_even_if_user_maps_it():
    p = _parse("uwin_like.xlsx")
    col = next(c for c in p.columns if c.label == "학번/사번")
    assert col.forced_drop and p.mapping.columns[col.key] == cols.DROP
    m = p.mapping.model_copy(update={"columns": {**p.mapping.columns, col.key: "note"}})
    p2 = _parse("uwin_like.xlsx", m)
    assert p2.mapping.columns[col.key] == cols.DROP
    assert all("note" not in r.values for r in p2.rows)
    for head in ("주민등록번호", "생년월일", "주소", "계좌번호", "은행명", "학번", "Birth date", "Home address"):
        assert cols.sensitive_head(head), head


def test_sensitive_values_under_innocent_headers_reverted():
    """머리가 '식별번호'·'ID'·빈 칸이어도 주민번호·계좌·학번 꼴 값이면 note로 대응해도 버린다."""
    p = _parse("sensitive.xlsx")
    reasons = {c.label: c.value_drop for c in p.columns}
    assert reasons["식별번호"] == "주민등록번호 형태"
    assert reasons["ID"] == "계좌번호 형태"
    assert reasons[""] == "학번 형태"
    keys = {c.label: c.key for c in p.columns}
    m = p.mapping.model_copy(update={"columns": {**p.mapping.columns, keys["식별번호"]: "note",
                                                 keys["ID"]: "note", keys[""]: "tags"}})
    p2 = _parse("sensitive.xlsx", m)
    for k in (keys["식별번호"], keys["ID"], keys[""]):
        assert p2.mapping.columns[k] == cols.DROP
    for r in p2.rows:
        assert r.values.get("note") == "확인" and "tags" not in r.values


def test_phone_column_is_not_mistaken_for_account_or_student_id():
    assert cols.value_drop_reason(["010-0000-0001", "01000000002", "1000000003"]) is None
    assert cols.value_drop_reason(["1", "2", "3"]) is None
    assert cols.value_drop_reason(["2026-11-02 15:01:00"]) is None


def test_mapping_fingerprint_remembered(tmp_path):
    p = _parse("googleform.xlsx", config_dir=tmp_path)
    assert not p.remembered
    custom = dict(p.mapping.columns)
    note_key = next(c.key for c in p.columns if c.label == "직위")
    custom[note_key] = "note"                                       # 사용자가 바꾼 대응
    m = p.mapping.model_copy(update={"columns": custom, "default_category": "내빈"})
    cols.remember(tmp_path, m, p.columns)
    raw = (tmp_path / cols.MAPPINGS_FILE).read_text(encoding="utf-8")
    assert "가상" not in raw and "010-" not in raw                  # 머리 이름·필드만, 값 없음
    again = _parse("gf_cp949.csv", config_dir=tmp_path)             # 같은 머리 = 같은 지문(형식이 달라도)
    by_label = {c.label: again.mapping.columns[c.key] for c in again.columns}
    assert again.remembered and by_label["직위"] == "note"
    assert again.mapping.default_category == "내빈"
    assert again.mapping.fingerprint == p.mapping.fingerprint


# ---- 정규화 ----------------------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    ("010-0000-0001", "010-0000-0001"), ("01000000001", "010-0000-0001"), ("1000000001", "010-0000-0001"),
    ("+82 10-0000-0001", "010-0000-0001"), ("+82(0)10 0000 0001", "010-0000-0001"),
    ("821000000001", "010-0000-0001"), ("052-000-0000", "052-000-0000"), ("0520000000", "052-000-0000"),
    ("02-000-0000", "02-000-0000"), ("모름", "모름"), ("", ""),
])
def test_phone_normalize(raw, want):
    assert nz.phone(raw) == want


@pytest.mark.parametrize("raw,want", [
    ("12가3456", "12가3456"), ("123가 4567", "123가4567"), ("서울 12가-3456", "12가3456"), ("1가1111", "1가1111"),
    ("없음", ""), ("차 없어요", ""), ("해당 없음", ""), ("", ""), ("12-3456", "12-3456"),
])
def test_plate_normalize(raw, want):
    assert nz.car_plate(raw) == want


def test_names():
    assert nz.name(" 가 상 01 ") == "가상01"
    assert nz.name("Gasang  Kim") == "Gasang Kim"         # 영문 공백 유지
    assert nz.name_en(" Hong   Gil Dong ") == "Hong Gil Dong"
    assert nz.email(" User01@Example.COM ") == "user01@example.com"


@pytest.mark.parametrize("raw,want", [
    ("동의합니다", "동의"), ("동의함", "동의"), ("예", "동의"), ("Y", "동의"),
    ("동의하지 않습니다", "미동의"), ("동의 안 함", "미동의"), ("아니오", "미동의"), ("", "모름"), ("잘 모름", "모름"),
])
def test_consent_values(raw, want):
    assert nz.consent(raw) == want


def test_attendance_and_category_values():
    assert nz.attendance("참석") == "참석" and nz.attendance("불참") == "불참" and nz.attendance("") == "미정"
    assert nz.attendance("참석 불가") == "불참"
    assert nz.category("VIP") == "내빈" and nz.category("연사") == "발표자" and nz.category("진행요원") == "스태프"
    assert nz.category("아무말") is None
    assert nz.intro_group("학내") == "본교" and nz.intro_group("외부 기관") == "외부"
    assert nz.precedence("3") == 3 and nz.precedence("3.0") == 3 and nz.precedence("0") is None
    assert nz.tags("오찬, 단상/만찬") == ["오찬", "단상", "만찬"]


def test_guess_intro_group():
    assert nz.guess_intro_group("내빈", "울산대학교 교무처") == "본교"
    assert nz.guess_intro_group("내빈", "가상기관") == "외부"
    assert nz.guess_intro_group("발표자", "울산대학교") == "발표자"


# ---- 파일 안 중복 ----------------------------------------------------------------------

def test_in_file_duplicate_later_values_win_and_same_name_not_merged():
    p = _parse("googleform.xlsx")
    assert p.duplicate_groups == 1 and len(p.rows) == 8
    g3 = next(r for r in p.rows if r.values["name"] == "가상03")
    assert g3.values["position"] == "부교수" and g3.rows == [4, 10]
    rows = [importer.Row(row=2, values={"name": "가상01", "affiliation": "가", "phone": "010-0000-0001"}),
            importer.Row(row=3, values={"name": "가상01", "affiliation": "나", "phone": "010-0000-0002"})]
    out, dup, same = importer.dedupe(rows)
    assert len(out) == 2 and dup == 0 and same == [[2, 3]]
