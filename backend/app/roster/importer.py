"""명단 가져오기 — 앱 캐시 staging, 행 읽기, 파일 안 중복, 다시 가져오기 병합(docs/stage3-design.md 2-4).

흐름: 올리기(stage) → 미리보기(preview: 시트·머리 행·열 대응 추정, 병합 계획) → 확정(commit).

- 원본 사본은 **행사 폴더 밖** 앱 캐시 roster_staging/에만 둔다(<import_id>.<확장자> + 값 없는 곁 파일 .json).
  확정·취소하면 지우고, 24시간 지난 것은 앱 시작 때(cleanup_staging)와 올릴 때 지운다. 파일 이름은 남기지 않는다.
- 병합 키 순서: ① 이미 연결된 출처 행 키(HMAC) → ② (성명, 전화) → ③ (성명, 이메일) → ④ (성명, 소속).
  먼저 묘비(지운 사람)와 대 보고, 맞으면 기본 제외(removed_again). restore_rows로 되살린다.
- 붙은 행: 열에서 온 빈칸 아닌 값이 다르면 바꾼다. edited 필드는 그 사람의 지난 파일 값 HMAC(source_values)과
  이번 값이 같으면 화면 값을 조용히 유지하고, 새로 바뀐 값만 충돌로 띄운다. 파일 단위 기본 구분은 새 행에만 쓴다.
- 동의 열을 대응했으면 '연락' 미동의 행의 전화·이메일, '주차업체' 미동의 행의 차량번호를 저장하지 않는다
  (keep_unconsented + retain_basis를 적었을 때만 남기고 그 근거를 RosterSource.retain_basis에 남긴다).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import platformdirs

from app.contracts import (CONSENT_FIELDS, Attendee, ColumnMapping, Finding, MergePlan, RosterFile,
                           RosterImportCommit, RosterImportPreview, RosterSource)
from app.events.store import now_kst
from app.roster import columns as cols
from app.roster import normalize as nz
from app.roster import reader
from app.roster import store as rs
from app.settings import APP_NAME

ENV_CACHE_DIR = "UOU_EVENT_HELPER_CACHE_DIR"
STAGING_DIR = "roster_staging"
STAGING_MAX_AGE_S = 24 * 3600
_IMPORT_ID = re.compile(r"^i_[0-9a-f]{16}$")

# 열에서 온 값을 Attendee에 그대로 옮기는 필드(동의·타임스탬프는 따로)
VALUE_FIELDS = ("name", "name_en", "category", "intro_group", "affiliation", "position", "phone", "email",
                "car_plate", "seat", "attendance", "precedence", "tags", "note")
_SUM_WORDS = {"합계", "계", "소계", "총계", "합", "total"}
WEBAPP_SOURCE_LABEL = "모집 페이지"     # 5단계 웹 앱 가져오기 출처 이름 기본값(2-7)


class ImportNotFound(LookupError):
    pass


# ---- staging(앱 캐시, 행사 폴더 밖) ------------------------------------------------------

def staging_root(override: Path | None = None) -> Path:
    if override is not None:
        return Path(override)
    env = os.environ.get(ENV_CACHE_DIR)
    base = Path(env).expanduser() if env else Path(platformdirs.user_cache_dir(APP_NAME, appauthor=False))
    return base / STAGING_DIR


def cleanup_staging(root: Path | None = None, max_age_s: int = STAGING_MAX_AGE_S, now: float | None = None) -> int:
    """24시간 지난 원본 사본을 지운다(앱 시작 때·올릴 때). 지운 원본 수."""
    d = staging_root(root)
    if not d.is_dir():
        return 0
    now = time.time() if now is None else now
    removed = 0
    for p in d.iterdir():
        try:
            if p.is_file() and now - p.stat().st_mtime > max_age_s:
                p.unlink()
                if p.suffix not in (".json", ".extra"):
                    removed += 1
        except OSError:
            continue
    return removed


def discard_event(root: Path | None, event_id: str) -> int:
    """그 행사의 원본 사본을 모두 지운다(개인정보 삭제 때). 지운 원본 수. 곁 파일을 못 읽는 사본은 두지 않는다."""
    d = staging_root(root)
    if not d.is_dir():
        return 0
    n = 0
    for side in d.glob("i_*.json"):
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or meta.get("event_id") != event_id:
            continue
        data = side.with_suffix(".bin")
        for p in (data, side.with_suffix(".extra"), side):
            try:
                p.unlink()
                if p is data:
                    n += 1
            except FileNotFoundError:
                pass
            except OSError:
                continue
    return n


def _paths(root: Path, import_id: str) -> tuple[Path, Path]:
    if not _IMPORT_ID.match(import_id or ""):
        raise ImportNotFound("가져오기를 찾을 수 없습니다")
    d = staging_root(root)
    return d / f"{import_id}.bin", d / f"{import_id}.json"


def _extra_path(root: Path | None, import_id: str) -> Path:
    """5단계 웹 앱 가져오기의 곁 자료(짧은 글·대기자·구글 쪽 삭제할 접수 번호, 확정 때만 씀) — 원본과 같이 지운다."""
    data, _ = _paths(root, import_id)
    return data.with_suffix(".extra")


def stage_extra(root: Path | None, import_id: str, payload: bytes) -> None:
    p = _extra_path(root, import_id)
    p.write_bytes(payload)


def load_extra(root: Path | None, event_id: str, import_id: str) -> bytes | None:
    load_staged(root, event_id, import_id)          # 다른 행사·없는 가져오기면 ImportNotFound
    try:
        return _extra_path(root, import_id).read_bytes()
    except OSError:
        return None


def stage(root: Path | None, event_id: str, raw: bytes, ext: str, *, allow_webapp: bool = False) -> str:
    """allow_webapp: 5단계 웹 앱 조회(pull)만 True로 부른다. 업로드 경로는 .webapp.json을 받지 않는다
    (사용자가 손으로 만든 JSON을 웹 앱 응답처럼 넣지 못하게, docs/stage5-design.md 2-7)."""
    kind = reader.file_kind(ext)   # 확장자부터 거른다(.xls 안내)
    if kind == "webapp" and not allow_webapp:
        raise reader.ImportFormatError("명단 파일은 .xlsx·.csv·.tsv·.txt만 올릴 수 있습니다.")
    if len(raw) > reader.MAX_BYTES:
        raise reader.ImportFormatError("명단 파일이 10MB를 넘습니다.")
    cleanup_staging(root)
    import_id = "i_" + secrets.token_hex(8)
    data, side = _paths(root, import_id)
    data.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(data.parent, 0o700)
    except OSError:
        pass
    data.write_bytes(raw)
    side.write_text(json.dumps({"event_id": event_id, "ext": ext.lower(), "kind": kind,
                                "created": time.time()}), encoding="utf-8")
    return import_id


def load_staged(root: Path | None, event_id: str, import_id: str) -> tuple[bytes, str]:
    data, side = _paths(root, import_id)
    cleanup_staging(root)          # 앱을 켜 둔 채 24시간이 지난 사본은 쓰기 전에 지운다
    try:
        meta = json.loads(side.read_text(encoding="utf-8"))
        raw = data.read_bytes()
    except (FileNotFoundError, OSError, ValueError) as e:
        raise ImportNotFound("가져오기를 찾을 수 없습니다. 24시간이 지났거나 이미 확정·취소됐습니다. 파일을 다시 올려 주세요") from e
    if meta.get("event_id") != event_id:
        raise ImportNotFound("가져오기를 찾을 수 없습니다")
    return raw, str(meta.get("ext") or "")


def discard(root: Path | None, import_id: str) -> bool:
    data, side = _paths(root, import_id)
    found = False
    try:
        _extra_path(root, import_id).unlink()
    except OSError:
        pass
    for p in (data, side):
        try:
            p.unlink()
            found = True
        except FileNotFoundError:
            pass
    return found


# ---- 행 읽기 ----------------------------------------------------------------------

@dataclass
class Row:
    row: int                                   # 파일 행 번호(1부터)
    values: dict[str, object] = field(default_factory=dict)   # 필드 → 정규화 값(빈 값은 넣지 않음)
    consent: dict[str, str] = field(default_factory=dict)     # 목적 → 동의/미동의(모름은 넣지 않음)
    timestamp: str = ""
    rows: list[int] = field(default_factory=list)            # 묶인 파일 행(파일 안 중복)
    # 5단계: 웹 앱 행의 최초 접수 번호(root, R19 형식). 있으면 출처 행 키 'w|{root}'를 먼저 쓴다(2-7)
    source_row_id: str | None = None


@dataclass
class Parsed:
    workbook: reader.Workbook
    sheet: str
    columns: list
    mapping: ColumnMapping
    rows: list[Row]
    skipped: list[int]
    duplicate_groups: int
    same_name_rows: list[list[int]]           # 동명이인(묶지 않음) 행 번호 묶음
    dropped_labels: list[str]
    remembered: bool = False


def _normalize(fieldname: str, raw: str):
    if fieldname == "name":
        return nz.name(raw)
    if fieldname == "name_en":
        return nz.name_en(raw)
    if fieldname == "phone":
        return nz.phone(raw)
    if fieldname == "email":
        return nz.email(raw)
    if fieldname == "car_plate":
        return nz.car_plate(raw)
    if fieldname == "category":
        return nz.category(raw)
    if fieldname == "intro_group":
        return nz.intro_group(raw)
    if fieldname == "attendance":
        v = nz.attendance(raw)
        return None if v == "미정" else v
    if fieldname == "precedence":
        return nz.precedence(raw)
    if fieldname == "tags":
        return nz.tags(raw) or None
    return nz.text(raw)


def _is_summary_row(name: str, row: list[str]) -> bool:
    if name.lower() in _SUM_WORDS or re.fullmatch(r"(?:총\s?)?\d+\s?명", name):
        return True
    return any(nz.text(c).replace(" ", "") in _SUM_WORDS for c in row[:3])


def read_rows(grid: list[list[str]], mapping: ColumnMapping, kind: str,
              row_ids: list[str | None] | None = None) -> tuple[list[Row], list[int]]:
    """row_ids(웹 앱 종류만): 머리 다음 데이터 행마다 최초 접수 번호 root → Row.source_row_id."""
    keys = [reader.column_key(j, kind) for j in range(max((len(r) for r in grid), default=0))]
    fields_by_col = {k: f for k, f in mapping.columns.items() if f != cols.DROP}
    rows: list[Row] = []
    skipped: list[int] = []
    for i in range(mapping.header_row, len(grid)):
        cells = grid[i]
        if not any(cells):
            continue
        r = Row(row=i + 1)
        if row_ids and kind == "webapp" and mapping.header_row == 1 and 0 <= i - 1 < len(row_ids):
            r.source_row_id = row_ids[i - 1]
        for j, key in enumerate(keys):
            f = fields_by_col.get(key)
            if f is None or j >= len(cells):
                continue
            raw = cells[j]
            if not raw:
                continue
            if f == "timestamp":
                r.timestamp = r.timestamp or nz.text(raw)
                continue
            if f in CONSENT_FIELDS:
                c = nz.consent(raw)
                if c != "모름":
                    r.consent[CONSENT_FIELDS[f]] = c
                continue
            v = _normalize(f, raw)
            if v in (None, "", []):
                continue
            if f in ("note", "tags") and f in r.values:
                old = r.values[f]
                r.values[f] = old + [t for t in v if t not in old] if f == "tags" else f"{old} / {v}"
            elif f not in r.values:
                r.values[f] = v
        name = r.values.get("name") or ""
        if not name or _is_summary_row(str(name), cells):
            skipped.append(i + 1)
            continue
        r.rows = [r.row]
        rows.append(r)
    return rows, skipped


def dedupe(rows: list[Row]) -> tuple[list[Row], int, list[list[int]]]:
    """(성명, 전화)·(성명, 이메일)이 같은 행을 묶는다. 나중 행의 빈칸 아닌 값이 이긴다(구글폼 마지막 제출이 최신).
    성명만 같은 행은 묶지 않고 동명이인 후보로 돌려준다."""
    parent = list(range(len(rows)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    seen: dict[tuple, int] = {}
    for i, r in enumerate(rows):
        name = r.values.get("name")
        for k in (("p", name, nz.phone_digits(str(r.values.get("phone") or ""))), ("e", name, r.values.get("email"))):
            if not k[2]:
                continue
            if k in seen:
                parent[find(i)] = find(seen[k])
            else:
                seen[k] = i
    groups: dict[int, list[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    out: list[Row] = []
    dup = 0
    for members in sorted(groups.values(), key=lambda m: m[0]):
        if len(members) > 1:
            dup += 1
        base = rows[members[0]]
        merged = Row(row=base.row, rows=[rows[m].row for m in members],
                     source_row_id=next((rows[m].source_row_id for m in members if rows[m].source_row_id), None))
        for m in members:
            r = rows[m]
            merged.values.update({k: v for k, v in r.values.items() if v not in (None, "", [])})
            merged.consent.update(r.consent)
            merged.timestamp = r.timestamp or merged.timestamp
        # 출처 행 키는 처음 제출 기준(다음 가져오기에서도 같은 키)
        merged.timestamp = next((rows[m].timestamp for m in members if rows[m].timestamp), "")
        out.append(merged)
    by_name: dict[str, list[int]] = {}
    for r in out:
        by_name.setdefault(str(r.values.get("name")), []).append(r.row)
    same = [v for v in by_name.values() if len(v) > 1]
    return out, dup, same


def parse(raw: bytes, ext: str, mapping: ColumnMapping | None, config_dir: Path | None) -> Parsed:
    """파일을 읽어 열·대응·행을 만든다. mapping이 없거나 열 대응이 비면 추정(또는 기억한 대응)."""
    wb = reader.read(raw, ext)
    sheet, grid = wb.grid(mapping.sheet if mapping else None)
    if mapping is not None and (mapping.columns or mapping.header_row > 1):
        header_row, header_rows = mapping.header_row, mapping.header_rows
    else:
        header_row, header_rows = cols.find_header(grid)
    header_row = min(max(header_row, 1), max(len(grid), 1))
    if header_row < 2:
        header_rows = 1
    columns = cols.build_columns(grid, header_row, header_rows, wb.kind)
    fp = cols.fingerprint([c.label for c in columns])
    was_remembered = False
    if mapping is not None and mapping.columns:
        m = mapping.model_copy(update={"sheet": sheet, "header_row": header_row, "header_rows": header_rows,
                                       "fingerprint": fp})
    else:
        m = cols.remembered(config_dir, fp, columns) if config_dir is not None else None
        if m is not None:
            was_remembered = True
            m = m.model_copy(update={"sheet": sheet, "header_row": header_row, "header_rows": header_rows,
                                     "default_category": mapping.default_category if mapping else m.default_category})
        else:
            m = ColumnMapping(fingerprint=fp, sheet=sheet, header_row=header_row, header_rows=header_rows,
                              columns=cols.guess_mapping([c.label for c in columns], wb.kind,
                                                         cols.header_parts(grid, header_row, header_rows)),
                              default_category=mapping.default_category if mapping else "참석자")
    m = cols.enforce_drops(m, columns)
    rows, skipped = read_rows(grid, m, wb.kind, wb.row_ids if wb.kind == "webapp" else None)
    rows, dup, same = dedupe(rows)
    dropped = [c.label for c in columns if m.columns.get(c.key) == cols.DROP and c.label]
    return Parsed(workbook=wb, sheet=sheet, columns=columns, mapping=m, rows=rows, skipped=skipped,
                  duplicate_groups=dup, same_name_rows=same, dropped_labels=dropped, remembered=was_remembered)


# ---- 병합 ----------------------------------------------------------------------------

@dataclass
class MergeOptions:
    conflict_choice: dict[str, str] = field(default_factory=dict)
    restore_rows: list[int] = field(default_factory=list)
    keep_unconsented: bool = False
    retain_basis: str = ""
    source_label: str = ""
    received_on: object = None
    purpose: str = ""
    # 5단계 웹 앱 행의 '확인 필요' 격리(2-7, 질문 21): 사람 id 집합. merge가 채우고 preview가 센다
    contact_changed: set[str] = field(default_factory=set)
    cancel_check: set[str] = field(default_factory=set)
    identity_check: set[str] = field(default_factory=set)   # 새 접수가 성명·소속만으로 기존 사람과 맞음
    cancel_unmatched: int = 0                                # 명단에 없는 사람의 신청 취소(대기자·모르는 이름)


def webapp_source_key(salt: bytes, root: str) -> str:
    """웹 앱 행의 출처 행 키 — 최초 접수 번호 root의 HMAC(앞 행이 구글에서 지워진 재제출도 같은 사람, 2-7)."""
    return rs.hmac16(salt, "src|w|" + root)


def _source_key(salt: bytes, r: Row) -> str:
    if r.source_row_id:
        return webapp_source_key(salt, r.source_row_id)
    name = str(r.values.get("name") or "")
    basis = f"t|{r.timestamp}|{name}" if r.timestamp else f"o|{name}|{r.values.get('affiliation') or ''}"
    return rs.hmac16(salt, "src|" + basis)


def _value_hash(salt: bytes, f: str, v) -> str:
    return rs.hmac16(salt, {"f": f, "v": v})


def _row_hashes(salt: bytes, r: Row) -> dict[str, str]:
    out = {f: _value_hash(salt, f, v) for f, v in r.values.items()}
    if r.consent:
        out["consent"] = _value_hash(salt, "consent", r.consent)
    return out


def _row_key_hashes(salt: bytes, r: Row) -> list[str]:
    a = Attendee(id="x", name=str(r.values.get("name") or "x"), phone=str(r.values.get("phone") or ""),
                 email=str(r.values.get("email") or ""))
    return rs.person_key_hashes(salt, a)


def _match(existing: list[Attendee], used: set[str], salt: bytes, r: Row, skey: str) -> Attendee | None:
    return _match_how(existing, used, salt, r, skey)[0]


def _match_how(existing: list[Attendee], used: set[str], salt: bytes, r: Row,
               skey: str) -> tuple[Attendee | None, str]:
    """(사람, 맞춘 방식 'key'·'phone'·'email'·'affiliation'·'')."""
    name = r.values.get("name")
    phone = nz.phone_digits(str(r.values.get("phone") or ""))
    email = r.values.get("email")
    aff = r.values.get("affiliation")
    avail = [a for a in existing if a.id not in used]
    # ① 출처 행 키. 타임스탬프가 없는 파일의 키는 '성명|소속'뿐이라 같은 소속 동명이인이 키를 나눠 갖는다 —
    #    여럿이 걸리면 전화·이메일로 좁히고, 그래도 하나로 안 되면 ①을 쓰지 않고 ②~④로 맞춘다(행 순서만 바뀌어도
    #    두 사람의 id가 뒤바뀌지 않게)
    by_key = [a for a in avail if skey in a.source_keys.values()]
    if len(by_key) > 1:
        by_key = [a for a in by_key
                  if (phone and nz.phone_digits(a.phone) == phone) or (email and a.email.lower() == email)]
    if len(by_key) == 1:
        return by_key[0], "key"
    tests = [
        ("phone", lambda a: bool(phone) and a.name == name and nz.phone_digits(a.phone) == phone),
        ("email", lambda a: bool(email) and a.name == name and a.email.lower() == email),
        ("affiliation", lambda a: bool(aff) and a.name == name and a.affiliation == aff),
    ]
    for how, t in tests:
        for a in existing:
            if a.id not in used and t(a):
                return a, how
    return None, ""


def _refused(r: Row, mapped: set[str], purpose: str) -> bool:
    """이번 파일에서 그 목적이 미동의인가. '수집'(명단 수집·이용 전체) 미동의는 연락·주차업체 미동의를 품는다."""
    field = {"연락": "consent_contact", "주차업체": "consent_parking"}[purpose]
    if field in mapped and r.consent.get(purpose) == "미동의":
        return True
    return "consent_collect" in mapped and r.consent.get("수집") == "미동의"


def _drop_unconsented(r: Row, mapped: set[str], keep: bool) -> None:
    if keep:
        return
    if _refused(r, mapped, "연락"):
        r.values.pop("phone", None)
        r.values.pop("email", None)
    if _refused(r, mapped, "주차업체"):
        r.values.pop("car_plate", None)


def _stone_matches(t, skey: str, khashes: set[str], strong_key: bool) -> bool:
    """묘비와 같은 사람인가. (성명·전화)·(성명·이메일) 키가 맞으면 같다. 출처 행 키는 구글폼(타임스탬프 + 이름)이면
    믿지만, 타임스탬프 없는 '성명|소속' 키는 같은 소속 동명이인도 같으므로 양쪽에 연락처 키가 있는데 서로 다르면
    다른 사람으로 본다(남아 있는 동명이인이 '지운 사람'으로 빠지지 않게)."""
    if khashes & set(t.key_hashes):
        return True
    if skey not in t.source_keys.values():
        return False
    return strong_key or not khashes or not t.key_hashes


def merge(roster: RosterFile, parsed: Parsed, salt: bytes, opts: MergeOptions, *, source_id: str,
          now: datetime | None = None) -> tuple[RosterFile, MergePlan]:
    """병합한 새 RosterFile(revision 그대로)과 병합 계획. 미리보기·확정이 같은 함수를 쓴다."""
    now = now or now_kst()
    out = roster.model_copy(deep=True)
    mapping = parsed.mapping
    mapped = {f for f in mapping.columns.values() if f != cols.DROP}
    plan = MergePlan(skipped_rows=list(parsed.skipped), duplicate_groups=parsed.duplicate_groups)
    used: set[str] = set()
    by_id = {a.id: a for a in out.attendees}
    restore = set(opts.restore_rows)
    added = updated = 0
    new_people: list[Attendee] = []
    for r in parsed.rows:
        _drop_unconsented(r, mapped, opts.keep_unconsented)
        skey = _source_key(salt, r)
        khashes = set(_row_key_hashes(salt, r))
        strong = bool(r.timestamp) or bool(r.source_row_id)
        stone = next((t for t in out.removed if _stone_matches(t, skey, khashes, strong)), None)
        if stone is not None:
            if r.row in restore:
                out.removed = [t for t in out.removed if t is not stone]
            else:
                plan.removed_again.append(r.row)
                continue
        a, how = _match_how(list(by_id.values()), used, salt, r, skey)
        webapp_row = bool(r.source_row_id)
        if a is None and webapp_row and not r.values.get("affiliation") and r.values.get("attendance") == "불참":
            # 웹 앱 신청 취소 행(성명만, 소속 빈칸 — 정상 신청은 소속이 필수)이 명단의 누구와도 맞지 않음: 대기자의
            # 취소이거나 신청한 적 없는 이름이다. 명단에 '불참' 새 사람으로 넣지 않는다(대기자는 확정 때 대기 목록에서 뺌)
            opts.cancel_unmatched += 1
            continue
        if a is not None and webapp_row and how == "affiliation" and not _identity_ok(a, opts, plan, salt, r, source_id,
                                                                                   skey, mapped):
            # 새 접수가 성명·소속만으로 기존 사람과 맞음 — 성명·소속은 남이 아는 값이라 확인 전에는 아무것도 바꾸지
            # 않고 출처 키도 달지 않는다(연락처 지우기·동의 덮기·직위 바꾸기를 막음, 질문 21)
            used.add(a.id)
            plan.unchanged += 1
            continue
        if a is None:
            cat = r.values.get("category") or mapping.default_category
            aff = str(r.values.get("affiliation") or "")
            data = {f: v for f, v in r.values.items() if f in VALUE_FIELDS}
            data.update(category=cat)
            if "intro_group" not in data and cat in ("내빈", "발표자"):
                data["intro_group"] = nz.guess_intro_group(cat, aff)
            person = Attendee(id=rs.new_attendee_id(), **data, consent=dict(r.consent), sources=[source_id],
                              source_keys={source_id: skey},
                              source_values={source_id: _row_hashes(salt, r)})
            new_people.append(person)
            used.add(person.id)
            added += 1
            continue
        used.add(a.id)
        changed, cat_changed = _apply(a, r, salt, source_id, skey, opts, plan, mapped)
        if changed:
            updated += 1
        else:
            plan.unchanged += 1
        if cat_changed:
            plan.category_changed += 1
    plan.added = added
    plan.updated = updated
    plan.missing_in_file = sum(1 for a in out.attendees if a.id not in used)
    out.attendees = [*out.attendees, *new_people]
    return out, plan


IDENTITY_FIELD = "identity"     # conflicts의 칸 이름: '같은 사람인지 확인'(성명·소속만 맞은 웹 앱 새 접수)


def _identity_ok(a: Attendee, opts: MergeOptions, plan: MergePlan, salt: bytes, r: Row, source_id: str, skey: str,
                 mapped: set[str]) -> bool:
    """성명·소속만 맞은 웹 앱 행을 그 사람에게 반영해도 되는가. 사람이 '파일'(신청 값으로)을 고른 경우만 참.
    반영해도 바뀌는 것이 없으면 조용히 넘긴다(확인 거리만 늘리지 않게) — 그때도 출처 키는 달지 않는다."""
    choice = opts.conflict_choice.get(f"{a.id}:{IDENTITY_FIELD}")
    if choice == "파일":
        return True
    if choice is None:
        trial = a.model_copy(deep=True)
        changed, _ = _apply(trial, _copy_row(r), salt,
                            source_id, skey, MergeOptions(conflict_choice=dict(opts.conflict_choice),
                                                          keep_unconsented=opts.keep_unconsented),
                            MergePlan(), mapped)
        if changed:
            opts.identity_check.add(a.id)
            if (a.id, IDENTITY_FIELD) not in plan.conflicts:
                plan.conflicts.append((a.id, IDENTITY_FIELD))
    return False


def _copy_row(r: Row) -> Row:
    import copy
    return copy.deepcopy(r)


def _last_file_hash(a: Attendee, f: str) -> str | None:
    for sid in reversed(a.sources):
        h = a.source_values.get(sid, {}).get(f)
        if h is not None:
            return h
    return None


def _webapp_held(a: Attendee, r: Row, opts: MergeOptions, plan: MergePlan) -> set[str]:
    """웹 앱 재제출 중 자동으로 넣지 않을 필드(2-7, 질문 21). 사람이 conflict_choice로 '파일'을 고른 것만 넣는다.

    - 전화·이메일이 기존 값과 다름(둘 다 비어 있지 않을 때) → '연락처 변경 — 확인 필요'. 남의 이름·전화를 아는
      사람이 연락처를 바꿔 개인 서명 링크를 가로채는 경로를 막는다.
    - 참석이던 사람이 '불참'(신청 취소·회신 변경)으로 들어옴 → '취소 확인 필요'.
    """
    held: set[str] = set()
    checks: list[tuple[str, set[str]]] = []
    new_phone = nz.phone_digits(str(r.values.get("phone") or ""))
    if new_phone and a.phone and new_phone != nz.phone_digits(a.phone):
        checks.append(("phone", opts.contact_changed))
    new_email = str(r.values.get("email") or "").lower()
    if new_email and a.email and new_email != a.email.lower():
        checks.append(("email", opts.contact_changed))
    if r.values.get("attendance") == "불참" and a.attendance != "불참":
        checks.append(("attendance", opts.cancel_check))
    for f, bucket in checks:
        choice = opts.conflict_choice.get(f"{a.id}:{f}")
        if choice == "파일":
            continue
        held.add(f)
        if choice is None:
            bucket.add(a.id)
            if (a.id, f) not in plan.conflicts:
                plan.conflicts.append((a.id, f))
    return held


def _apply(a: Attendee, r: Row, salt: bytes, source_id: str, skey: str, opts: MergeOptions, plan: MergePlan,
           mapped: set[str]) -> tuple[bool, bool]:
    changed = False
    cat_changed = False
    new_hashes: dict[str, str] = {}
    held = _webapp_held(a, r, opts, plan) if r.source_row_id else set()
    items: list[tuple[str, object]] = [(f, v) for f, v in r.values.items() if f not in held]
    if r.consent:
        merged = {**a.consent, **r.consent}
        items.append(("consent", merged))
    for f, v in items:
        if f == "consent":
            h = _value_hash(salt, f, r.consent)
        else:
            h = _value_hash(salt, f, v)
        new_hashes[f] = h
        cur = getattr(a, f)
        if cur == v:
            continue
        if f in a.edited:
            if _last_file_hash(a, f) == h:
                continue   # 파일은 그대로 — 사람이 화면에서 고친 값을 유지
            choice = opts.conflict_choice.get(f"{a.id}:{f}")
            if choice is None:
                plan.conflicts.append((a.id, f))
                continue
            if choice != "파일":
                continue
            a.edited = [x for x in a.edited if x != f]
        setattr(a, f, v)
        changed = True
        if f == "category":
            cat_changed = True
    # 동의 철회: 이번 파일에서 미동의면 저장된 연락처·차량번호도 비운다
    if not opts.keep_unconsented:
        if _refused(r, mapped, "연락") and (a.phone or a.email):
            a.phone, a.email = "", ""
            changed = True
        if _refused(r, mapped, "주차업체") and a.car_plate:
            a.car_plate = ""
            changed = True
    if source_id not in a.sources:
        a.sources.append(source_id)
    a.source_keys[source_id] = skey
    a.source_values[source_id] = new_hashes
    return changed, cat_changed


# ---- 미리보기·확정 --------------------------------------------------------------------

def preview(roster: RosterFile, parsed: Parsed, salt: bytes, import_id: str, findings_fn=None) -> RosterImportPreview:
    opts = MergeOptions()
    merged, plan = merge(roster, parsed, salt, opts, source_id="s_preview")
    findings: list[Finding] = []
    wb = parsed.workbook
    waitlist = int(wb.meta.get("waitlist", 0)) if wb.kind == "webapp" else 0
    if wb.kind == "webapp":
        # 6-2 '가져오기' 정보 — 연락처 변경·취소는 conflicts로 격리되어 사람이 고른 것만 반영된다
        if opts.contact_changed:
            findings.append(Finding(level="주의", kind="확인 필요",
                                    message=f"연락처 변경 — 확인 필요 {len(opts.contact_changed)}명: 다시 낸 신청의 전화·이메일이 "
                                            "명단과 다릅니다. 본인 확인 뒤 '파일'을 고른 사람만 바꿉니다."))
        if opts.cancel_check:
            findings.append(Finding(level="주의", kind="확인 필요",
                                    message=f"참석 취소 — 확인 필요 {len(opts.cancel_check)}명: '파일'을 고른 사람만 불참으로 바꿉니다."))
        if waitlist:
            findings.append(Finding(level="정보", kind="정원",
                                    message=f"대기자 {waitlist}명은 명단에 넣지 않고 대기 목록에 둡니다([명단으로 올리기]로 옮김)."))
        # 이름 오타를 고친 재제출은 웹 앱이 다른 사람으로 본다 — 같은 전화·이메일 + 다른 성명을 중복 후보로 알린다(2-7)
        old_ids = {a.id for a in roster.attendees}
        contacts = {(nz.phone_digits(a.phone), a.name) for a in roster.attendees if a.phone}
        mails = {(a.email.lower(), a.name) for a in roster.attendees if a.email}
        typo = 0
        for a in merged.attendees:
            if a.id in old_ids:
                continue
            p, e = nz.phone_digits(a.phone), a.email.lower()
            if any(c == p and n != a.name for c, n in contacts if p) or any(m == e and n != a.name for m, n in mails if e):
                typo += 1
        if typo:
            findings.append(Finding(level="주의", kind="중복 후보",
                                    message=f"명단에 있는 사람과 전화·이메일이 같은데 성명이 다른 새 신청 {typo}명 — 이름을 고친 "
                                            "재제출인지 확인하고 같은 사람이면 명단에서 합치세요."))
        if opts.identity_check:
            findings.append(Finding(level="주의", kind="확인 필요",
                                    message=f"성명·소속만 같은 새 신청 — 확인 필요 {len(opts.identity_check)}명: 전화·이메일로 "
                                            "같은 사람임이 확인되지 않아 명단 값을 바꾸지 않았습니다. 본인 확인 뒤 "
                                            "'신청 값으로'를 고른 사람만 반영합니다."))
        if opts.cancel_unmatched:
            findings.append(Finding(level="주의", kind="확인 필요",
                                    message=f"명단에 없는 사람의 신청 취소 {opts.cancel_unmatched}건 — 명단에 넣지 않았습니다"
                                            "(대기자의 취소면 확정할 때 대기 목록에서 뺍니다)."))
        # 명단에 넣지 않은 취소(위 주의)는 빼고 센다 — 같은 가져오기에서 신청하고 취소한 사람을 '불참으로 바꿨다'고
        # 함께 알리면 두 문구가 서로 어긋난다(E2E 2026-11-18)
        to_absent = int(wb.meta.get("cancel_check") or 0) - opts.cancel_unmatched
        if to_absent > 0:
            findings.append(Finding(level="정보", kind="확인 필요",
                                    message=f"신청 취소로 들어온 응답 {to_absent}건 — 참석여부 '불참'으로 바꿨습니다."))
    for c in parsed.columns:
        if c.forced_drop:
            findings.append(Finding(level="주의", kind="명단 형식",
                                    message=f"'{c.label}' 열은 민감 정보로 보여 저장하지 않습니다(열 이름)."))
        elif c.value_drop:
            findings.append(Finding(level="주의", kind="명단 형식",
                                    message=f"'{c.label or c.key}' 열 값이 {c.value_drop}로 보여 저장하지 않습니다."))
    if parsed.skipped:
        rows = ", ".join(str(x) for x in parsed.skipped[:10]) + (" …" if len(parsed.skipped) > 10 else "")
        findings.append(Finding(level="주의", kind="명단 빈칸",
                                message=f"성명이 비었거나 합계 행이라 건너뛴 행: {rows}"))
    for group in parsed.same_name_rows:
        findings.append(Finding(level="주의", kind="동명이인",
                                message=f"파일 {', '.join(map(str, group))}행의 성명이 같지만 연락처가 달라 묶지 않았습니다. 같은 사람인지 확인하세요."))
    if plan.removed_again:
        findings.append(Finding(level="주의", kind="중복 후보",
                                message=f"명단에서 지운 사람과 같은 사람이 파일에 다시 있습니다({len(plan.removed_again)}명). 기본으로 넣지 않습니다."))
    if findings_fn is not None:
        findings += findings_fn(merged)
    return RosterImportPreview(
        import_id=import_id, file_kind=parsed.workbook.kind, encoding=parsed.workbook.encoding,
        sheets=list(parsed.workbook.sheets), columns=parsed.columns, mapping=parsed.mapping,
        mapping_remembered=parsed.remembered, row_count=len(parsed.rows), merge=plan, findings=findings,
        contact_changed=len(opts.contact_changed), cancel_check=len(opts.cancel_check), waitlist=waitlist)


def commit(roster: RosterFile, parsed: Parsed, salt: bytes, req: RosterImportCommit,
           now: datetime | None = None) -> RosterFile:
    if req.keep_unconsented and not req.retain_basis.strip():
        raise ValueError("미동의 값을 남기려면 다른 근거(예: 소관 업무 근거)를 적어야 합니다")
    now = now or now_kst()
    sid = rs.new_source_id()
    opts = MergeOptions(conflict_choice=dict(req.conflict_choice), restore_rows=list(req.restore_rows),
                        keep_unconsented=req.keep_unconsented, retain_basis=req.retain_basis.strip())
    merged, plan = merge(roster, parsed, salt, opts, source_id=sid, now=now)
    mapped = [f for f in dict.fromkeys(parsed.mapping.columns.values()) if f != cols.DROP]
    wb = parsed.workbook
    webapp = wb.kind == "webapp"
    merged.sources.append(RosterSource(
        id=sid, label=req.source_label.strip() or (WEBAPP_SOURCE_LABEL if webapp else ""),
        received_on=req.received_on, purpose=req.purpose.strip(),
        retain_basis=opts.retain_basis if opts.keep_unconsented else "",
        file_kind=wb.kind, imported_at=now, rows_read=len(parsed.rows) + len(parsed.skipped),
        added=plan.added, updated=plan.updated, fields_used=mapped, columns_dropped=parsed.dropped_labels,
        page_id=wb.page_id if webapp else None, last_seq=wb.next_seq if webapp else None))
    return merged
