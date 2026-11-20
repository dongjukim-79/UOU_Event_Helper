"""머리 행 찾기·열 대응 추정·민감 열(docs/stage3-design.md 2-4).

- 머리 이름 정규화(공백·괄호·`/·.-:?_` 제거, 소문자) 뒤 동의어 부분 일치. 필드 우선순위로 충돌을 막는다
  (동의 → 타임스탬프 → 차량번호 → 이메일 → 전화 → 영문 성명 → … → 비고). '번호' 단독은 동의어가 아니다.
  주차 런처의 '/차량|번호/ 첫 열' 규칙은 쓰지 않는다('휴대전화 번호'가 차량 열로 잡힘).
- 민감 열: (1) 머리 이름(주민·생년·주소·계좌·은행·학번 등)이면 '버림'으로 고정, (2) 값 형태(주민번호 꼴이 하나라도,
  계좌·학번 꼴이 그 열 값의 절반 이상)면 '버림'으로 되돌린다. 머리가 'ID'·빈 칸이어도 값으로 잡는다.
- 대응 기억: 정규화한 머리 이름 집합의 SHA-256 지문으로 사용자 설정 폴더 roster_mappings.json에 둔다.
  머리 이름은 개인정보가 아니다. 열 위치가 바뀌어도 맞게 '정규화 머리 이름 → 필드'로 저장한다.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from app.contracts import ColumnMapping, HeaderColumn
from app.privacy.patterns import looks_like_account, looks_like_rrn, looks_like_student_id
from app.roster import normalize as nz
from app.roster.reader import column_key
from app.settings import write_atomic

MAPPINGS_FILE = "roster_mappings.json"
HEADER_SCAN = 15
SAMPLE_ROWS = 5
DROP = "버림"

# 필드 → 동의어(정규화 뒤 부분 일치). 순서가 우선순위다.
SYNONYMS: list[tuple[str, tuple[str, ...]]] = [
    ("timestamp", ("타임스탬프", "timestamp", "제출시각", "제출일시", "응답시간", "응답일시", "제출시간")),
    ("car_plate", ("차량번호", "차량", "차번호", "자동차번호", "plate", "car")),
    ("email", ("이메일", "전자우편", "email", "메일주소", "메일")),
    ("phone", ("휴대전화", "휴대폰", "핸드폰", "연락처", "전화", "phone", "mobile", "tel")),
    ("name_en", ("영문성명", "영문이름", "영문명", "영어이름", "englishname", "nameen")),
    ("attendance", ("참석여부", "참석의사", "참가여부", "참석가능", "참석유무", "참여여부")),
    ("category", ("참석구분", "참가구분", "구분", "분류")),
    ("intro_group", ("소개그룹", "소개구분")),
    ("name", ("성명", "이름", "성함", "name", "참석자명", "참석자")),
    ("affiliation", ("소속", "기관명", "기관", "학과", "부서", "단체", "회사", "organization", "affiliation")),
    ("position", ("직위", "직급", "직책", "직함", "보직", "position", "title")),
    ("seat", ("좌석", "자리")),
    ("precedence", ("의전순서", "서열", "의전순위")),
    ("tags", ("대상군", "표지", "태그", "tag")),
    ("note", ("비고", "메모", "기타", "note", "memo")),
]
FIELD_ORDER = [f for f, _ in SYNONYMS]

# 동의 문항 열: 머리에 '동의'가 있으면 목적 낱말로 고른다(차량번호 열보다 먼저 본다)
_CONSENT_PARKING = ("차량", "주차")
_CONSENT_CONTACT = ("연락", "안내", "문자", "발송", "메일", "전화")

# 저장하지 않는 민감 열의 머리 낱말(정규화 뒤 부분 일치)
SENSITIVE_HEADS = ("주민", "생년", "생일", "주소", "계좌", "은행", "예금주", "학번", "여권", "외국인등록",
                   "birth", "address", "account", "ssn", "passport")

_NORM = re.compile(r"[\s_·.()\[\]{}/\-:?？!,'\"<>~]")


def norm_head(s: str) -> str:
    return _NORM.sub("", s or "").lower()


def field_for(label: str) -> str | None:
    """머리 이름 하나 → 필드(우선순위대로 처음 걸리는 것). 동의 열·민감 열은 따로 본다."""
    h = norm_head(label)
    if not h or len(h) > 60:
        return None
    if "동의" in h:
        if any(w in h for w in _CONSENT_PARKING):
            return "consent_parking"
        if any(w in h for w in _CONSENT_CONTACT):
            return "consent_contact"
        return "consent_collect"
    for f, words in SYNONYMS:
        if any(norm_head(w) in h for w in words):
            return f
    return None


def sensitive_head(label: str) -> bool:
    h = norm_head(label)
    if ("메일" in h or "email" in h) and not any(w in h for w in SENSITIVE_HEADS if w not in ("주소", "address")):
        return False   # '이메일 주소'·'email address'는 이메일 열이다
    return any(w in h for w in SENSITIVE_HEADS)


def _score(row: list[str]) -> int:
    hits = {field_for(c) for c in row if c}
    hits.discard(None)
    return len(hits)


def find_header(grid: list[list[str]]) -> tuple[int, int]:
    """(머리 행 번호(1부터), 머리 줄 수). 동의어가 2개 이상 걸린 행 중 최고. 바로 위 행이 서로 다른 값 둘 이상이고
    동의어가 걸리면 상위 머리로 본다(머리 2줄 병합). 찾지 못하면 (1, 1)."""
    best, hi = 0, -1
    for i, row in enumerate(grid[:HEADER_SCAN]):
        s = _score(row)
        if s > best:
            best, hi = s, i
    if hi < 0 or best < 2:
        return 1, 1
    # 동점인 바로 아래 행이 세로 병합으로 펼쳐진 같은 칸을 품으면(성명·소속은 A1:A2 병합, '연락처'만 아래로 나뉨)
    # 그 아래 행이 진짜 머리 행이다 — 위 행을 머리로 고르면 아래 머리가 참석자 한 명으로 들어간다
    if hi + 1 < min(len(grid), HEADER_SCAN) and _score(grid[hi + 1]) == best and _vertical_merge(grid[hi], grid[hi + 1]):
        hi += 1
    if hi > 0:
        up = grid[hi - 1]
        distinct = {c for c in up if c}
        if len(distinct) >= 2 and _score(up) >= 1:
            return hi + 1, 2
    return hi + 1, 1


def _vertical_merge(up: list[str], down: list[str]) -> bool:
    """같은 열에 같은 머리 낱말(동의어가 걸리는 값)이 위·아래로 되풀이되고, 다른 칸이 하나 이상 있는가."""
    same = sum(1 for u, d in zip(up, down) if u and u == d and field_for(u))
    differ = sum(1 for u, d in zip(up, down) if d and u != d)
    return same >= 1 and differ >= 1


def header_parts(grid: list[list[str]], header_row: int, header_rows: int) -> list[tuple[str, str]]:
    """열마다 (위 머리, 아래 머리). 머리 1줄이면 위 머리는 빈 값. 위·아래가 같으면(세로 병합) 위 머리는 빈 값."""
    if not grid or header_row > len(grid):
        return []
    head = [nz.text(h) for h in grid[header_row - 1]]
    if not (header_rows == 2 and header_row >= 2):
        return [("", h) for h in head]
    up = [nz.text(u) for u in grid[header_row - 2]]
    up = up + [""] * (len(head) - len(up))
    return [("" if (not u or u == h) else u, h) for u, h in zip(up, head)]


def field_for_parts(upper: str, lower: str) -> str | None:
    """머리 2줄 열의 필드. 아래 머리를 먼저 본다 — '참석자 정보' 아래 '소속', '차량 및 연락처' 아래 '휴대전화'처럼
    위 머리 낱말이 아래 머리를 이기지 않게. 아래 머리만으로 안 걸리면('번호') 합친 이름으로 본다('차량 번호').
    합친 이름이 위 머리와 다른 필드를 내면('영문' + '성명' → 영문 성명) 합친 쪽을 쓴다."""
    combined = f"{upper} {lower}".strip() if upper and lower else (upper or lower)
    if not upper:
        return field_for(lower)
    f_lower = field_for(lower) if lower else None
    f_comb = field_for(combined)
    f_upper = field_for(upper)
    if f_lower is not None and f_comb == f_upper and f_lower != f_upper:
        return f_lower
    return f_comb if f_comb is not None else f_lower


def header_labels(grid: list[list[str]], header_row: int, header_rows: int) -> list[str]:
    if not grid or header_row > len(grid):
        return []
    head = list(grid[header_row - 1])
    if header_rows == 2 and header_row >= 2:
        up = grid[header_row - 2]
        head = [h if (not u or u == h) else (f"{u} {h}" if h else u)
                for u, h in zip(up + [""] * (len(head) - len(up)), head)]
    return [nz.text(h) for h in head]


def fingerprint(labels: list[str]) -> str:
    keys = sorted({norm_head(x) for x in labels if norm_head(x)})
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()


def guess_mapping(labels: list[str], kind: str, parts: list[tuple[str, str]] | None = None) -> dict[str, str]:
    """열 key → 필드. 한 필드는 한 열만(앞선 열), 단 비고·표지는 여러 열을 받는다.
    parts(머리 2줄의 (위, 아래))가 있으면 아래 머리를 먼저 본다(field_for_parts).
    kind='webapp'(5단계 웹 앱 응답)이면 웹 앱 고정 대응(attendee.rows.FIXED_MAPPING)을 먼저 주입한다 — 기억한
    대응이 없는 첫 가져오기에서도 동의 3목적·참석값·대상군이 맞는다(docs/stage5-design.md 2-7). 사용자는 같은
    화면에서 바꿀 수 있다."""
    fixed: dict[str, str] = {}
    if kind == "webapp":
        from app.attendee.rows import FIXED_MAPPING   # roster → attendee 순환을 피해 늦게 부른다
        fixed = FIXED_MAPPING
    out: dict[str, str] = {}
    used: set[str] = set()
    for j, label in enumerate(labels):
        key = column_key(j, kind)
        if label in fixed and fixed[label] not in used:
            out[key] = fixed[label]
            used.add(fixed[label])
            continue
        if sensitive_head(label):
            out[key] = DROP
            continue
        f = field_for_parts(*parts[j]) if parts is not None and j < len(parts) else field_for(label)
        if f is None:
            out[key] = DROP
            continue
        if f in used and f not in ("note", "tags"):
            out[key] = DROP
            continue
        used.add(f)
        out[key] = f
    return out


def value_drop_reason(values: list[str]) -> str | None:
    """열 값 형태로 본 민감 열 이유. 주민번호 꼴은 하나라도, 계좌·학번 꼴은 빈칸 아닌 값의 절반 이상."""
    vals = [v for v in (nz.text(x) for x in values) if v]
    if not vals:
        return None
    if any(looks_like_rrn(v) for v in vals):
        return "주민등록번호 형태"
    if re.fullmatch(r"\d{13}", vals[0]) and sum(bool(re.fullmatch(r"\d{13}", v)) for v in vals) * 2 >= len(vals):
        return "주민등록번호 형태"
    plain = [v for v in vals if not _phoneish(v)]
    if not plain:
        return None
    half = (len(vals) + 1) // 2
    if sum(looks_like_account(v) for v in plain) >= max(1, half):
        return "계좌번호 형태"
    if sum(looks_like_student_id(v) for v in plain) >= max(1, half):
        return "학번 형태"
    return None


def _phoneish(v: str) -> bool:
    if re.search(r"[^\d\-+ ().]", v):
        return False
    d = nz.phone_digits(v)
    return bool(nz.MOBILE_DIGITS.match(d) or re.fullmatch(r"0(?:2\d{7,8}|[3-7]\d{8,9})", d))


def build_columns(grid: list[list[str]], header_row: int, header_rows: int, kind: str) -> list[HeaderColumn]:
    labels = header_labels(grid, header_row, header_rows)
    body = grid[header_row:]
    out: list[HeaderColumn] = []
    for j, label in enumerate(labels):
        col = [r[j] if j < len(r) else "" for r in body]
        nonempty = [v for v in col if v]
        out.append(HeaderColumn(
            key=column_key(j, kind), label=label,
            samples=nonempty[:SAMPLE_ROWS],
            forced_drop=sensitive_head(label),
            value_drop=value_drop_reason(col),
        ))
    return out


def enforce_drops(mapping: ColumnMapping, columns: list[HeaderColumn]) -> ColumnMapping:
    """민감 열은 사용자가 무엇으로 대응했든 '버림'으로 되돌린다. 모르는 열 key도 버린다."""
    known = {c.key: c for c in columns}
    cols = {}
    for key, f in mapping.columns.items():
        c = known.get(key)
        if c is None:
            continue
        cols[key] = DROP if (c.forced_drop or c.value_drop) else f
    for key in known:
        cols.setdefault(key, DROP)
    return mapping.model_copy(update={"columns": cols})


# ---- 대응 기억(사용자 설정 폴더) ------------------------------------------------------

def _mappings_path(config_dir: Path) -> Path:
    return Path(config_dir) / MAPPINGS_FILE


def _load_all(config_dir: Path) -> dict:
    try:
        data = json.loads(_mappings_path(config_dir).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, OSError, ValueError):
        return {}


def remembered(config_dir: Path, fp: str, columns: list[HeaderColumn]) -> ColumnMapping | None:
    """기억한 대응을 지금 열 key로 옮긴다. 없으면 None."""
    raw = _load_all(config_dir).get(fp)
    if not isinstance(raw, dict):
        return None
    try:
        by_label: dict[str, str] = dict(raw.get("by_label") or {})
        base = ColumnMapping.model_validate({k: v for k, v in raw.items() if k != "by_label"} | {"columns": {}})
    except Exception:
        return None
    seq: dict[str, list] = dict(raw.get("by_label_seq") or {}) if isinstance(raw.get("by_label_seq"), dict) else {}
    cols: dict[str, str] = {}
    nth: dict[str, int] = {}
    for c in columns:
        h = norm_head(c.label)
        i = nth.get(h, 0)
        nth[h] = i + 1
        # 같은 머리 이름이 여러 열이면 열 순서대로 따로 기억한 대응을 쓴다(뒤 열이 앞 열을 덮지 않게)
        lst = seq.get(h)
        f = lst[i] if isinstance(lst, list) and i < len(lst) and isinstance(lst[i], str) else by_label.get(h)
        if f is not None:
            cols[c.key] = f
    try:
        return enforce_drops(base.model_copy(update={"columns": cols, "fingerprint": fp}), columns)
    except Exception:
        return None


def remember(config_dir: Path, mapping: ColumnMapping, columns: list[HeaderColumn]) -> None:
    data = _load_all(config_dir)
    labels = {c.key: norm_head(c.label) for c in columns}
    by_label: dict[str, str] = {}
    by_label_seq: dict[str, list[str]] = {}
    for c in columns:                                   # 열 순서대로(같은 머리 이름이 여러 열일 수 있다)
        h = labels[c.key]
        f = mapping.columns.get(c.key)
        if not h or f is None:
            continue
        by_label.setdefault(h, f)
        by_label_seq.setdefault(h, []).append(f)
    entry = mapping.model_dump(mode="json", exclude={"columns"})
    entry["by_label"] = by_label
    entry["by_label_seq"] = by_label_seq
    data[mapping.fingerprint] = entry
    path = _mappings_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
