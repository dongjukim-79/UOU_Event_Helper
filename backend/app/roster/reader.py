"""올린 명단 파일 → 칸 격자(docs/stage3-design.md 2-4 '올리기'·'인코딩'·'XLSX 읽기').

- .xlsx: openpyxl 일반 모드(read_only=False — 읽기 전용 모드에는 병합 범위가 없다), data_only=True(저장된 계산값).
  병합 범위는 왼쪽 위 값으로 펼친다. 시트가 여럿이면 고르게 한다.
- .csv·.tsv·.txt: BOM(EF BB BF) → utf-8-sig, BOM FF FE → UTF-16 LE(엑셀 '유니코드 텍스트', 탭 구분),
  BOM FE FF → UTF-16 BE, 그 밖에는 utf-8 엄격 디코드 → 실패하면 cp949.
- .xls(옛 형식)는 읽지 않는다 — 엑셀에서 .xlsx로 다시 저장하라고 알린다(질문 8).
- .webapp.json(5단계, docs/stage5-design.md 2-7): 웹 앱 응답을 attendee/rows.webapp_to_import가 변환한 JSON
  (contracts.WebappImportFile). 스키마를 검사해 Workbook(kind='webapp')으로 만든다. 웹 앱 조회(pull)만 staging에
  두고, 업로드 경로(POST /roster/imports)는 이 종류를 받지 않는다(importer.stage의 allow_webapp).
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20000
MAX_COLS = 200

EXTENSIONS = {".xlsx": "xlsx", ".csv": "csv", ".tsv": "tsv", ".txt": "tsv", ".webapp.json": "webapp"}
WEBAPP_EXT = ".webapp.json"
WEBAPP_SHEET = "웹 앱 응답"


class ImportFormatError(ValueError):
    """422 import_format으로 나가는 오류(한국어 메시지)."""


@dataclass
class Workbook:
    kind: str                         # xlsx | csv | tsv | webapp
    sheets: list[str] = field(default_factory=list)
    grids: dict[str, list[list[str]]] = field(default_factory=dict)   # 시트 이름 → 칸 격자(문자열)
    encoding: str | None = None
    # ---- 5단계 webapp 종류만(기본값) ----
    row_ids: list[str | None] = field(default_factory=list)   # 데이터 행(머리 다음 행부터)마다 웹 앱 root(R19)
    page_id: str | None = None
    next_seq: int | None = None
    meta: dict[str, int] = field(default_factory=dict)

    def grid(self, sheet: str | None) -> tuple[str, list[list[str]]]:
        name = sheet if sheet in self.grids else self.sheets[0]
        return name, self.grids[name]


def file_kind(ext: str) -> str:
    ext = ext.lower()
    if ext == ".xls":
        raise ImportFormatError("옛 엑셀 형식(.xls)은 읽지 못합니다. 엑셀에서 '다른 이름으로 저장'으로 .xlsx로 다시 저장해 올려 주세요.")
    kind = EXTENSIONS.get(ext)
    if kind is None:
        raise ImportFormatError("명단 파일은 .xlsx·.csv·.tsv·.txt만 올릴 수 있습니다.")
    return kind


def read_webapp(raw: bytes) -> Workbook:
    """웹 앱 응답 변환본(.webapp.json) → Workbook(kind='webapp'). 스키마 검사를 못 지나면 import_format."""
    from pydantic import ValidationError

    from app.contracts import WebappImportFile
    try:
        doc = WebappImportFile.model_validate_json(raw)
    except (ValidationError, ValueError):
        # 값(이름 등)이 오류 메시지에 섞이지 않게 원인은 붙이지 않는다
        raise ImportFormatError("웹 앱 응답 형식이 맞지 않습니다. 응답을 다시 가져오세요.") from None
    header = [cell_text(c) for c in doc.columns]
    grid = [header] + [[cell_text(c) for c in r] for r in doc.rows]
    grid = [(row + [""] * len(header))[:len(header)] for row in grid[:MAX_ROWS]]
    return Workbook(kind="webapp", sheets=[WEBAPP_SHEET], grids={WEBAPP_SHEET: grid}, encoding="utf-8",
                    row_ids=list(doc.row_ids) if doc.row_ids else [None] * len(doc.rows),
                    page_id=doc.page_id, next_seq=doc.next_seq, meta=dict(doc.meta))


def cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return repr(v)
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S") if (v.hour or v.minute or v.second) else v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, time):
        return v.strftime("%H:%M:%S")
    return re.sub(r"\s+", " ", str(v)).strip()


def decode_text(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), "utf-8-sig"
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le"), "utf-16-le"
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be"), "utf-16-be"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp949"), "cp949"
    except UnicodeDecodeError as e:
        raise ImportFormatError("파일의 글자 인코딩을 알 수 없습니다. 엑셀에서 'CSV UTF-8'로 다시 저장해 올려 주세요.") from e


def _trim(grid: list[list[str]]) -> list[list[str]]:
    grid = [row[:MAX_COLS] for row in grid[:MAX_ROWS]]
    width = max((len(r) for r in grid), default=0)
    # 오른쪽 빈 열을 잘라 낸다
    while width > 0 and all(len(r) < width or not r[width - 1] for r in grid):
        width -= 1
    return [(r + [""] * (width - len(r)))[:width] for r in grid]


def read_text_table(raw: bytes, kind: str) -> Workbook:
    text, enc = decode_text(raw)
    first = text.split("\n", 1)[0]
    delim = "\t" if kind == "tsv" or enc.startswith("utf-16") or ("\t" in first and "," not in first) else ","
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    except csv.Error as e:
        raise ImportFormatError("CSV 파일을 읽지 못했습니다. 따옴표가 맞는지 확인해 주세요.") from e
    grid = _trim([[cell_text(c) for c in r] for r in rows])
    return Workbook(kind=kind, sheets=["표"], grids={"표": grid}, encoding=enc)


def read_xlsx(raw: bytes) -> Workbook:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=False)
    except Exception as e:   # zip 손상·암호·형식 오류(InvalidFileException 포함)
        raise ImportFormatError("엑셀 파일을 열지 못했습니다. 파일이 손상되지 않았는지, 암호가 걸려 있지 않은지 확인해 주세요.") from e
    out = Workbook(kind="xlsx")
    try:
        for ws in wb.worksheets:
            if getattr(ws, "sheet_state", "visible") != "visible" and len(wb.worksheets) > 1:
                continue
            grid = [[cell_text(c) for c in row] for row in
                    ws.iter_rows(max_row=min(ws.max_row or 0, MAX_ROWS), max_col=min(ws.max_column or 0, MAX_COLS),
                                 values_only=True)]
            for mr in ws.merged_cells.ranges:
                if mr.min_row > len(grid):
                    continue
                v = grid[mr.min_row - 1][mr.min_col - 1] if mr.min_col - 1 < len(grid[mr.min_row - 1]) else ""
                for r in range(mr.min_row, min(mr.max_row, len(grid)) + 1):
                    row = grid[r - 1]
                    for c in range(mr.min_col, min(mr.max_col, len(row)) + 1):
                        row[c - 1] = v
            out.sheets.append(ws.title)
            out.grids[ws.title] = _trim(grid)
    finally:
        wb.close()
    if not out.sheets:
        raise ImportFormatError("엑셀 파일에 시트가 없습니다.")
    return out


def read(raw: bytes, ext: str) -> Workbook:
    kind = file_kind(ext)
    if len(raw) > MAX_BYTES:
        raise ImportFormatError("명단 파일이 10MB를 넘습니다.")
    if kind == "xlsx":
        return read_xlsx(raw)
    if kind == "webapp":
        return read_webapp(raw)
    return read_text_table(raw, kind)


def column_key(index: int, kind: str) -> str:
    """열 key: 엑셀은 'A'·'B'…, CSV·TSV는 1부터 번호."""
    if kind != "xlsx":
        return str(index + 1)
    s = ""
    n = index + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s
