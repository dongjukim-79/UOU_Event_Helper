"""가져온 웹 앱 응답 다시 검증(docs/stage5-design.md 6-5, R15·R19).

구글 쪽 데이터도 믿지 않는다(배포자 계정·스크립트가 바뀌었을 수 있다). webapp.parse_export가 모양(extra='forbid',
칸 수)을 본 뒤, 이 모듈이 행마다 같은 규칙을 다시 적용한다.

- 열 이름이 그 schema_version 스키마와 같아야 한다(EXPORT_COLUMNS, 옛 판은 읽기 전용으로 남긴다).
- 접수 번호 rid·root·supersedes는 RID_RE, 개인 링크 ref는 REF_RE. 어기면 그 행을 '형식 오류'로 격리하고
  파일 이름·경로·기록 키에 쓰지 않는다(R19).
- 텍스트: 제어 문자·양방향 제어 문자 제거, NFC, 길이 상한(넘으면 '형식 오류'). 성명·소속·직위에 <·>가 있으면
  행은 남기되 '확인 필요' 표시. 웹 앱이 붙인 수식 무력화 `'`는 떼지 않는다.
- 서명 PNG: data URL 접두·base64·60KB·시그니처·IHDR 치수·CRC·허용 청크·IEND 뒤 바이트 없음 → 허용 청크만으로
  다시 써서 SHA-256을 남긴다(Pillow 불필요). 실패하면 그 행을 '형식 오류'(서명 형식)로 격리.
- (rid, at, 내용 해시)가 같은 행은 하나만 남긴다. rid가 같은데 내용이 다르면 뒤 행을 격리한다.

격리 기록에는 값을 넣지 않는다(행 번호·열 이름·이유만).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import struct
import unicodedata
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.attendee.tokens import REF_RE
from app.attendee.webapp import ExportPage
from app.contracts import RESPONSE_PAGE_KINDS, RID_RE, Finding, PageKind

# ---- 스키마(웹 앱 시트 탭 열, 4-2). 원천은 app/attendee/gas/schemas.py 하나다(통합 갈래에서 합침) ----------
from app.attendee.gas import schemas as _schemas  # noqa: E402

APPLY_V1: tuple[str, ...] = _schemas.COLUMNS[1]["apply"]
SIGN_V1: tuple[str, ...] = _schemas.COLUMNS[1]["sign"]
# 만족도는 문항 수에 따라 가운데 열(s1..sN·t1..·why_sN)이 바뀐다
SURVEY_V1_HEAD: tuple[str, ...] = _schemas.SURVEY_HEAD[1]
SURVEY_V1_TAIL: tuple[str, ...] = _schemas.SURVEY_TAIL[1]
_SURVEY_MID_RE = _schemas.SURVEY_MID_RE

EXPORT_COLUMNS: dict[tuple[str, int], tuple[str, ...]] = {
    (kind, ver): cols for ver, kinds in _schemas.COLUMNS.items() for kind, cols in kinds.items() if kind != "survey"}
KNOWN_SCHEMAS: dict[str, frozenset[int]] = {
    kind: frozenset(v for v, kinds in _schemas.COLUMNS.items() if kind in kinds) for kind in ("apply", "sign", "survey")}

# ---- 길이 상한(4-4와 같은 상수) ---------------------------------------------------------
LIMITS: dict[str, int] = {
    "name": 40, "affiliation": 80, "position": 40, "phone": 20, "email": 100, "car_plate": 12,
    "short": 100, "text": 1_000, "sig_png": 45_000,
    "attendance": 10, "sub_events": 200, "group": 40, "consent_version": 16, "dedupe": 200,
    "access": 10, "link_v": 10, "sig_len": 10, "wl_no": 10, "sid": 64, "at": 40, "seq": 12, "test": 5,
    "cancel": 5, "waitlist": 5, "consent": 10, "age14": 5, "score": 2,
}
_ANGLE_FIELDS = ("name", "affiliation", "position")
_CTRL_RE = re.compile("[\u0000-\u001f\u007f‪-‮⁦-⁩]")

# ---- 서명 PNG(6-5 ①~⑩) ----------------------------------------------------------------
PNG_PREFIX = "data:image/png;base64,"
PNG_SIG = b"\x89PNG\r\n\x1a\n"
SIG_MAX_BYTES = 60 * 1024
SIG_W = (20, 1200)
SIG_H = (20, 600)
KEEP_CHUNKS = frozenset({b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"})
# 브라우저 캔버스가 붙일 수 있는 보조 청크 — 거부하지 않고 떼어 낸다(security.md 6장 미실측 항목)
DROP_CHUNKS = frozenset({b"sRGB", b"gAMA", b"cHRM", b"iCCP", b"pHYs", b"bKGD", b"sBIT", b"tIME"})
# 그 밖(tEXt·zTXt·iTXt·모르는 청크)은 거부
_B64_RE = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")
_VALID_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}


class PngError(ValueError):
    """서명 PNG 검증 실패. reason은 값 없는 짧은 이유(prefix·base64·size·signature·ihdr·dims·crc·chunk·trailing·iend·idat)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SigPng:
    data: bytes                 # 허용 청크만으로 다시 쓴 PNG
    sha256: str
    width: int
    height: int


def sanitize_png(data_url: str) -> SigPng:
    if not isinstance(data_url, str) or not data_url.startswith(PNG_PREFIX):
        raise PngError("prefix")
    b64 = data_url[len(PNG_PREFIX):]
    if len(data_url) > LIMITS["sig_png"] or not _B64_RE.fullmatch(b64):
        raise PngError("base64")
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise PngError("base64") from None
    if len(raw) > SIG_MAX_BYTES:
        raise PngError("size")
    if raw[:8] != PNG_SIG:
        raise PngError("signature")
    pos = 8
    kept: list[bytes] = []
    first = True
    seen_iend = False
    seen_idat = False
    width = height = 0
    while pos < len(raw):
        if seen_iend:
            raise PngError("trailing")
        if pos + 12 > len(raw):
            raise PngError("trailing")
        (ln,) = struct.unpack(">I", raw[pos:pos + 4])
        typ = raw[pos + 4:pos + 8]
        end = pos + 12 + ln
        if ln > SIG_MAX_BYTES or end > len(raw):
            raise PngError("chunk")
        body = raw[pos + 8:pos + 8 + ln]
        (crc,) = struct.unpack(">I", raw[pos + 8 + ln:end])
        if zlib.crc32(typ + body) & 0xFFFFFFFF != crc:
            raise PngError("crc")
        if first:
            if typ != b"IHDR" or ln != 13:
                raise PngError("ihdr")
            width, height, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", body)
            if not (SIG_W[0] <= width <= SIG_W[1] and SIG_H[0] <= height <= SIG_H[1]):
                raise PngError("dims")
            if depth not in _VALID_DEPTHS.get(ctype, ()) or comp or filt or inter > 1:
                raise PngError("ihdr")
            first = False
        elif typ == b"IHDR":
            raise PngError("ihdr")
        if typ in KEEP_CHUNKS:
            kept.append(raw[pos:end])
            seen_idat |= typ == b"IDAT"
            seen_iend = typ == b"IEND"
        elif typ not in DROP_CHUNKS:
            raise PngError("chunk")
        pos = end
    if first:
        raise PngError("ihdr")
    if not seen_iend:
        raise PngError("iend")
    if not seen_idat:
        raise PngError("idat")
    clean = PNG_SIG + b"".join(kept)
    return SigPng(clean, hashlib.sha256(clean).hexdigest(), width, height)


# ---- 텍스트 -------------------------------------------------------------------------------

def clean_text(value: object) -> str:
    """제어 문자·양방향 제어 문자 제거 + NFC. 수식 접두 `'`는 그대로 둔다."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = str(value)
    return unicodedata.normalize("NFC", _CTRL_RE.sub("", s))


def _limit_for(col: str) -> int:
    if col in LIMITS:
        return LIMITS[col]
    if re.fullmatch(r"q\d", col):
        return LIMITS["short"]
    if re.fullmatch(r"t\d{1,2}|why_s\d{1,2}", col):
        return LIMITS["text"]
    if re.fullmatch(r"s\d{1,2}", col):
        return LIMITS["score"]
    if col.startswith("consent_"):
        return LIMITS["consent"]
    return LIMITS["short"]


def _truthy(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "y", "yes")


# ---- 행 검증 -------------------------------------------------------------------------------

Reason = Literal["형식 오류", "확인 필요"]


@dataclass
class Quarantined:
    index: int                  # export 쪽 안 행 번호(0부터) — 값은 넣지 않는다
    reason: Reason
    field: str                  # 걸린 열 이름 또는 'columns'·'rid 중복'·'sig'
    detail: str = ""            # 값 없는 짧은 이유(PngError.reason 등)


@dataclass
class ValidRow:
    rid: str
    seq: int
    at: datetime
    test: bool
    values: dict[str, str]      # 정리한 값(sig_png 열은 비움 — 서명은 sig로)
    root: str | None = None
    supersedes: str | None = None
    ref: str | None = None
    sig: SigPng | None = None
    flags: list[str] = field(default_factory=list)   # '확인 필요' 이유(열 이름)


@dataclass
class ValidatedExport:
    kind: PageKind
    schema_version: int
    columns: tuple[str, ...]
    rows: list[ValidRow]
    quarantined: list[Quarantined]
    next_seq: int
    duplicates_removed: int = 0

    def findings(self) -> list[Finding]:
        out: list[Finding] = []
        fmt = [q for q in self.quarantined if q.reason == "형식 오류" and q.field != "sig"]
        sig = [q for q in self.quarantined if q.field == "sig"]
        chk = [r for r in self.rows if r.flags]
        if fmt:
            out.append(Finding(level="주의", kind="응답 형식",
                               message=f"형식이 맞지 않는 응답 {len(fmt)}건을 따로 두었습니다(접수 번호·길이·시각 등)."))
        if sig:
            out.append(Finding(level="주의", kind="서명 형식", message=f"서명 이미지가 검사를 통과하지 못한 응답 {len(sig)}건을 따로 두었습니다."))
        if chk:
            out.append(Finding(level="주의", kind="확인 필요",
                               message=f"성명·소속·직위에 <·>가 들었거나 시간 창 밖인 응답 {len(chk)}건 — 확인이 필요합니다."))
        return out


class SchemaError(ValueError):
    """export 열 목록이 앱이 아는 스키마와 다름(쪽 전체 거부)."""


def check_columns(kind: str, schema_version: int, columns: list[str]) -> tuple[str, ...]:
    if schema_version not in KNOWN_SCHEMAS.get(kind, frozenset()):
        raise SchemaError("앱이 모르는 웹 앱 응답 판입니다. 앱을 새 판으로 올리세요.")
    cols = tuple(columns)
    if kind == "survey":
        head, tail = SURVEY_V1_HEAD, SURVEY_V1_TAIL
        mid = cols[len(head):len(cols) - len(tail)]
        if (cols[:len(head)] != head or cols[len(cols) - len(tail):] != tail or len(set(cols)) != len(cols)
                or not all(_SURVEY_MID_RE.fullmatch(c) for c in mid)):
            raise SchemaError("만족도 응답 열이 그 판 스키마와 다릅니다.")
        return cols
    if cols != EXPORT_COLUMNS[(kind, schema_version)]:
        raise SchemaError("웹 앱 응답 열이 그 판 스키마와 다릅니다.")
    return cols


def _parse_at(v: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else None


def validate_export(page: ExportPage, kind: PageKind, *, max_rows: int | None = None,
                    window: tuple[datetime | None, datetime | None] | None = None) -> ValidatedExport:
    """한 쪽(op=export 응답)을 행 단위로 다시 검증한다. SchemaError는 쪽 전체 거부."""
    if kind not in RESPONSE_PAGE_KINDS:     # 행사 소개(info)는 응답이 없다(docs/event-page-design.md 6-1)
        raise SchemaError("응답을 받지 않는 페이지 종류입니다.")
    cols = check_columns(kind, page.schema_version, page.columns)
    if max_rows is not None and len(page.rows) > max_rows:
        raise SchemaError("응답 행 수가 설정 상한을 넘습니다.")
    rows: list[ValidRow] = []
    quarantined: list[Quarantined] = []
    seen: dict[str, str] = {}               # rid → 내용 해시
    dups = 0
    for i, raw in enumerate(page.rows):
        values: dict[str, str] = {}
        bad: Quarantined | None = None
        for col, cell in zip(cols, raw):
            v = clean_text(cell)
            if col == "sig_png":
                values[col] = v
                continue
            if len(v) > _limit_for(col):
                bad = Quarantined(i, "형식 오류", col, "length")
                break
            values[col] = v
        if bad:
            quarantined.append(bad)
            continue
        rid = values.get("rid", "")
        if not RID_RE.fullmatch(rid):
            quarantined.append(Quarantined(i, "형식 오류", "rid", "format"))
            continue
        id_bad = next((c for c in ("root", "supersedes") if values.get(c) and not RID_RE.fullmatch(values[c])), None)
        if id_bad:
            quarantined.append(Quarantined(i, "형식 오류", id_bad, "format"))
            continue
        if kind == "sign" and values.get("ref") and not REF_RE.fullmatch(values["ref"]):
            quarantined.append(Quarantined(i, "형식 오류", "ref", "format"))
            continue
        at = _parse_at(values.get("at", ""))
        seq_s = values.get("seq", "")
        if at is None or not seq_s.isdigit() or int(seq_s) < 1:
            quarantined.append(Quarantined(i, "형식 오류", "at" if at is None else "seq", "format"))
            continue
        if kind == "survey":
            score_bad = next((c for c in cols if re.fullmatch(r"s\d{1,2}", c) and values.get(c)
                              and values[c] not in ("1", "2", "3", "4", "5")), None)
            if score_bad:
                quarantined.append(Quarantined(i, "형식 오류", score_bad, "scale"))
                continue
        sig: SigPng | None = None
        if kind == "sign" and values.get("sig_png"):
            try:
                sig = sanitize_png(values["sig_png"])
            except PngError as e:
                quarantined.append(Quarantined(i, "형식 오류", "sig", e.reason))
                continue
        values["sig_png"] = "" if kind == "sign" else values.get("sig_png", "")
        if kind != "sign":
            values.pop("sig_png", None)
        digest = hashlib.sha256(json.dumps([values, sig.sha256 if sig else None], ensure_ascii=False,
                                           sort_keys=True).encode("utf-8")).hexdigest()
        if rid in seen:
            if seen[rid] == digest:
                dups += 1
            else:
                quarantined.append(Quarantined(i, "형식 오류", "rid 중복", "conflict"))
            continue
        seen[rid] = digest
        flags = [c for c in _ANGLE_FIELDS if ("<" in values.get(c, "") or ">" in values.get(c, ""))]
        if window and ((window[0] and at < window[0]) or (window[1] and at > window[1])):
            flags.append("at")
        rows.append(ValidRow(rid=rid, seq=int(seq_s), at=at, test=_truthy(values.get("test", "")), values=values,
                             root=values.get("root") or None, supersedes=values.get("supersedes") or None,
                             ref=values.get("ref") or None, sig=sig, flags=flags))
    return ValidatedExport(kind=kind, schema_version=page.schema_version, columns=cols, rows=rows,
                           quarantined=quarantined, next_seq=page.next_seq, duplicates_removed=dups)
