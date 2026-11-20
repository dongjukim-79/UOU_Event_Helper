"""전자서명부(esign) — 가져오기·대조·기록·출석 반영·서명부 PDF·증빙 보존(docs/stage5-design.md 3-2·6-3·2-9).

흐름(질문 7·12·14·15·16·17·18):
1. 접근: 공용 서명 QR(시간 창 시작 −30분 ~ 종료 +30분, 기본) + 개인 링크(선택, r = 명단 Attendee.id — 개인정보
   아닌 임의 코드) + 현장(키오스크) 모드(선택, 현장 토큰). 주소는 attendee.tokens가 짓고 이 모듈은 고른다.
2. 가져오기: 웹 앱 op=export(서명 포함) → attendee.validate가 다시 검증(R15·R19, PNG 허용 청크만 남겨 다시 씀 —
   픽셀 재인코딩 없음) → 서명 PNG를 private/esign/sig_<rid>.png로, 기록을 private/esign/records.json으로.
   같은 사람(root)의 재서명은 3회까지만 둔다(웹 앱과 같은 상한, 넘는 것은 버림).
3. 대조: 개인 링크는 r로 그 사람. 공용·현장은 정규화 성명(공백·가운뎃점 제거, NFC)이 명단에서 한 사람에게만 맞으면
   '일치'(소속이 다르면 '소속 다름' 표시만), 동명이인은 정규화 소속으로 가르고 못 가르면 '확인 필요', 없으면 '명단 외'.
   같은 사람 여러 건(같은 root 또는 같은 명단 사람)은 마지막을 대표로 두고 앞은 '중복'. 시간 창 밖·<> 든 입력은
   '확인 필요'. 담당자가 고친 기록(match_method='staff')은 다시 가져와도 자동 대조가 덮지 않고, 고칠 때마다 history.
4. 출석 반영: 일치 건을 당일 출석 반영 화면에 후보로 미리 체크(checkin_view) → 사람이 [반영]. 명단 외 서명은
   CheckinRequest.onsite_source='esign'·onsite_rids로 현장 추가 → 출처 '전자서명'(file_kind 'webapp')·attendee_id 갱신
   (reflect_checkin). 가져오기가 checked_in을 바로 바꾸지 않는다(질문 15).
5. 서명부 PDF: printing.signin.build_html(esign=EsignPrint) + 이 모듈의 기록표 별지·담당자 확인 칸. 업무용(명단 전원)과
   증빙용(서명한 행만). 증빙용은 그 행사 재원 구분의 '증빙 인정 확인' 기록이 있고 용도가 '증빙용'일 때만 열린다(질문 17·18).
6. 보존: 증빙 표시 → private/retained/esign/<page_id>/에 증빙용 PDF·기록표 CSV·서명 PNG zip 세 파일(질문 17).

다른 모듈이 reads_artifacts로 'esign'을 읽으면 artifact_summary의 메타만 받는다:
서명 건수·대조 수·증빙 여부·재원 구분·보존 파일 경로·기록표 해시. 서명 이미지·성명·소속·attendee id는 넣지 않는다.
값(이름·소속·서명)은 로그·예외 문구에 넣지 않는다.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import os
import re
import unicodedata
import uuid
import zipfile
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from app import privacy
from app.attendee import config as page_config
from app.attendee.validate import ValidatedExport
from app.contracts import (
    ATTENDEE_PAGE_INPUTS, RID_RE, AttendeePageSettings, Attendee, CheckinRequest, EsignArtifactSummary, EsignEvidence,
    EsignInputs, EsignPrint, EsignRecord, EsignRecordsFile, Finding, MatchChange, RosterFile, RosterSource,
    SigninInputs,
)
from app.events.schema import Event
from app.events.store import KST, atomic_write_text, now_kst
from app.privacy import esign_records_path, esign_sig_path, retained_esign_dir
from app.textsafe import neutralize_formula

MODULE = "esign"
MAX_SIGNS_PER_PERSON = 3          # 같은 사람 재서명은 3회까지(웹 앱 Code.gs와 같은 상한, 3-2)
BURST_PER_MINUTE = 10             # 공용 QR에서 같은 1분 안 서명 n건 이상이면 정보(6-3)
ONSITE_LABEL = "전자서명"         # 명단 외 서명 현장 추가자의 출처 이름(file_kind 'webapp', 3-2)
SIGN_LINK_FIELD = "〔서명 링크〕"  # 안내 문안 받는 사람별 칸(개인 링크를 켰을 때만, 1-3)
ACCESS_LABELS = {"shared": "공용 QR", "personal": "개인 링크", "kiosk": "현장"}
MATCH_LABELS = {"matched": "일치", "check": "확인 필요", "offlist": "명단 외", "dup": "중복"}
EDITION_LABELS = {"work": "업무용", "evidence": "증빙용"}
# 보존 묶음 파일 이름(private/retained/esign/<page_id>/, 질문 17). 사람 이름을 넣지 않는다
EVIDENCE_PDF = "전자서명부_증빙용.pdf"
LEDGER_CSV = "전자서명_기록표.csv"
SIG_ZIP = "서명이미지.zip"
DESK_TEXT = {
    "evidence": "QR로 서명하신 분은 종이 서명부에 쓰지 않습니다.",
    "attendance_only": "QR 서명 뒤 종이 서명부에도 서명해 주세요.",
}
_DOTS = "·ㆍ‧•･・∙"
_SPACE_RE = re.compile(r"[\s" + _DOTS + r"]+")
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class EsignError(ValueError):
    """사용자 입력·상태 오류(422). 메시지에 값(이름·서명)을 넣지 않는다."""


class EsignNotFound(LookupError):
    """기록·서명 파일이 없음(404)."""


# ---- 정규화 ---------------------------------------------------------------------------

def norm_name(s: str) -> str:
    """대조용 성명: NFC, 공백·가운뎃점 제거, 대소문자 무시(영문 이름)."""
    return _SPACE_RE.sub("", unicodedata.normalize("NFC", s or "")).casefold()


def norm_affiliation(s: str) -> str:
    return _SPACE_RE.sub("", unicodedata.normalize("NFC", s or "")).casefold()


def affiliation_differs(entered: str, roster_value: str) -> bool:
    a, b = norm_affiliation(entered), norm_affiliation(roster_value)
    return bool(a and b and a != b)


# ---- 저장 -----------------------------------------------------------------------------

def inputs_path(folder: Path) -> Path:
    return Path(folder) / "outputs" / MODULE / "inputs.json"


def read_inputs(folder: Path) -> EsignInputs:
    """outputs/esign/inputs.json(개인정보 없음). 없거나 깨졌으면 기본값."""
    try:
        return EsignInputs.model_validate_json(inputs_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return EsignInputs()


def write_inputs(folder: Path, inputs: EsignInputs) -> None:
    atomic_write_text(inputs_path(folder), inputs.model_dump_json(indent=2) + "\n")


def read_records(folder: Path) -> tuple[EsignRecordsFile | None, bytes | None]:
    """private/esign/records.json과 그 원문 바이트(해시용). 없거나 깨졌으면 (None, None)."""
    path = esign_records_path(folder)
    try:
        raw = path.read_bytes()
        return EsignRecordsFile.model_validate_json(raw), raw
    except (OSError, ValueError, ValidationError):
        return None, None


def load_records(folder: Path, page_id: str = "") -> EsignRecordsFile:
    recs, _ = read_records(folder)
    return recs if recs is not None else EsignRecordsFile(page_id=page_id)


def write_records(folder: Path, recs: EsignRecordsFile) -> None:
    atomic_write_text(esign_records_path(folder), recs.model_dump_json(indent=2) + "\n")


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load_signature(folder: Path, rec: EsignRecord) -> bytes | None:
    """기록에 묶인 서명 PNG. 파일이 없거나 해시가 기록과 다르면 None(바뀐 파일을 서명부에 넣지 않는다)."""
    try:
        data = esign_sig_path(folder, rec.rid).read_bytes()
    except (OSError, ValueError):
        return None
    return data if hashlib.sha256(data).hexdigest() == rec.png_sha256 else None


def signature_path(folder: Path, rid: str) -> Path:
    """GET …/sig/{rid}.png — rid 형식(R19)과 private/esign/ 안(resolve)을 본다. 기록에 없는 rid는 EsignNotFound."""
    if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
        raise EsignNotFound("서명을 찾을 수 없습니다.")
    recs = load_records(folder)
    if not any(r.rid == rid for r in recs.records):
        raise EsignNotFound("서명을 찾을 수 없습니다.")
    path = esign_sig_path(folder, rid)
    if not path.is_file():
        raise EsignNotFound("서명을 찾을 수 없습니다.")
    return path


# ---- 대조 -----------------------------------------------------------------------------

def representatives(recs: EsignRecordsFile) -> list[EsignRecord]:
    """대표 기록(중복이 아닌 것). 서명부·출석 반영·건수가 이것만 쓴다."""
    return [r for r in recs.records if r.match != "dup"]


def _outside(at: datetime, window: tuple[datetime | None, datetime | None] | None) -> bool:
    if not window:
        return False
    lo, hi = window
    return bool((lo and at < lo) or (hi and at > hi))


def _auto_match(rec: EsignRecord, roster: list[Attendee], by_name: dict[str, list[Attendee]],
                window: tuple[datetime | None, datetime | None] | None) -> tuple[str, str | None, bool]:
    ids = {a.id: a for a in roster}
    if rec.access == "personal" and rec.ref:
        a = ids.get(rec.ref)
        if a is None:
            return "check", None, False
        match, aid, diff = "matched", a.id, affiliation_differs(rec.affiliation, a.affiliation)
    else:
        cands = by_name.get(norm_name(rec.name), [])
        if not cands:
            return "offlist", None, False
        if len(cands) == 1:
            match, aid, diff = "matched", cands[0].id, affiliation_differs(rec.affiliation, cands[0].affiliation)
        else:
            want = norm_affiliation(rec.affiliation)
            narrowed = [a for a in cands if want and norm_affiliation(a.affiliation) == want]
            if len(narrowed) != 1:
                return "check", None, False       # 동명이인을 소속으로 못 가름
            match, aid, diff = "matched", narrowed[0].id, False
    # 시간 창 밖(구글 쪽이 바뀐 경우)·<> 든 입력은 사람이 본다 — 후보는 남겨 둔다
    if _outside(rec.signed_at, window) or any(ch in (rec.name + rec.affiliation + rec.position) for ch in "<>"):
        return "check", aid, diff
    return match, aid, diff


def rematch(recs: EsignRecordsFile, roster: list[Attendee],
            window: tuple[datetime | None, datetime | None] | None = None) -> EsignRecordsFile:
    """자동 대조를 다시 계산한다(담당자가 고친 기록은 그대로). 그다음 같은 사람 묶음의 대표를 정한다."""
    by_name: dict[str, list[Attendee]] = {}
    for a in roster:
        if a.name:
            by_name.setdefault(norm_name(a.name), []).append(a)
    for r in recs.records:
        if r.match_method == "auto":
            r.match, r.attendee_id, r.affiliation_differs = _auto_match(r, roster, by_name, window)
    # 같은 사람 묶음: 같은 root(웹 앱이 같은 사람으로 이은 재서명) 또는 같은 명단 사람(명단 외·중복 제외)
    parent = list(range(len(recs.records)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: dict[str, int] = {}
    for i, r in enumerate(recs.records):
        keys = [f"root:{r.root}"]
        if r.attendee_id and r.match in ("matched", "dup"):
            keys.append(f"id:{r.attendee_id}")
        for k in keys:
            if k in seen:
                parent[find(i)] = find(seen[k])
            else:
                seen[k] = i
    groups: dict[int, list[int]] = {}
    for i in range(len(recs.records)):
        groups.setdefault(find(i), []).append(i)
    for members in groups.values():
        if len(members) < 2:
            continue
        # 대표: 담당자가 고친 '일치' 기록이 있으면 그것(사람이 확인한 결합), 없으면 가장 늦은 서명. 담당자 기록이
        # 더 이르다고 나중 자동 일치와 둘 다 대표로 남으면 출석 후보·서명 건수가 두 번 잡힌다
        rep = max(members, key=lambda i: (recs.records[i].match_method == "staff" and recs.records[i].match == "matched",
                                          recs.records[i].signed_at, i))
        for i in members:
            r = recs.records[i]
            if i != rep and r.match_method == "auto":
                r.match = "dup"
    return recs


def _check_staff_target(match: str, attendee_id: str | None, roster_ids: set[str]) -> None:
    if attendee_id is not None and attendee_id not in roster_ids:
        raise EsignError("명단에 없는 사람입니다. 명단을 다시 불러온 뒤 고치세요.")
    if match == "matched" and attendee_id is None:
        raise EsignError("'일치'로 고치려면 명단 사람을 고르세요.")
    if match == "offlist" and attendee_id is not None:
        raise EsignError("'명단 외'에는 명단 사람을 고를 수 없습니다.")


def update_match(folder: Path, rid: str, attendee_id: str | None, match: str, roster: RosterFile, *,
                 window: tuple[datetime | None, datetime | None] | None = None,
                 now: datetime | None = None) -> EsignRecord:
    """대조 고치기(담당자). 이전 값을 history에 쌓고 match_method='staff'. rid는 R19 형식만."""
    if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
        raise EsignNotFound("서명 기록을 찾을 수 없습니다.")
    if match not in MATCH_LABELS:
        raise EsignError("대조 상태가 올바르지 않습니다.")
    recs = load_records(folder)
    rec = next((r for r in recs.records if r.rid == rid), None)
    if rec is None:
        raise EsignNotFound("서명 기록을 찾을 수 없습니다.")
    by_id = {a.id: a for a in roster.attendees}
    _check_staff_target(match, attendee_id, set(by_id))
    at = now or now_kst()
    if rec.attendee_id != attendee_id:
        rec.reflected = False
    rec.history.append(MatchChange(at=at, from_id=rec.attendee_id, to_id=attendee_id, match=match))  # type: ignore[arg-type]
    rec.attendee_id = attendee_id
    rec.match = match  # type: ignore[assignment]
    rec.match_method = "staff"
    a = by_id.get(attendee_id) if attendee_id else None
    rec.affiliation_differs = affiliation_differs(rec.affiliation, a.affiliation) if a else False
    rematch(recs, roster.attendees, window)
    write_records(folder, recs)
    return rec


# ---- 가져오기 ---------------------------------------------------------------------------

@dataclass
class ImportOutcome:
    added: int = 0
    test_rows: int = 0
    already: int = 0
    over_limit: int = 0            # 같은 사람 4번째 이후(웹 앱 상한을 넘어 온 것 — 버림)
    no_signature: int = 0          # 서명 없는 행(격리, 구글 쪽에 남김)
    quarantined: int = 0           # 검증에서 격리된 행(형식 오류)
    done_rids: list[str] = field(default_factory=list)   # 구글 쪽에서 지워도 되는 접수 번호(가져온·시험·버린 행)
    next_seq: int = 0
    findings: list[Finding] = field(default_factory=list)


def import_pages(folder: Path, pages: list[ValidatedExport], roster: RosterFile, *, page_id: str,
                 window: tuple[datetime | None, datetime | None] | None = None) -> ImportOutcome:
    """검증을 마친 export 쪽들을 기록·서명 파일로 둔다. 시험 행은 기록하지 않는다(대조·집계에서 빠짐, 질문 22)."""
    folder = Path(folder)
    recs = load_records(folder, page_id)
    if not recs.page_id:
        recs.page_id = page_id
    out = ImportOutcome(next_seq=recs.last_seq)
    have = {r.rid for r in recs.records}
    per_root: dict[str, int] = {}
    for r in recs.records:
        per_root[r.root] = per_root.get(r.root, 0) + 1
    rows = sorted((row for p in pages for row in p.rows), key=lambda r: r.seq)
    for p in pages:
        out.quarantined += len(p.quarantined)
        out.next_seq = max(out.next_seq, p.next_seq)
        out.findings.extend(p.findings())
    for row in rows:
        if row.test:
            out.test_rows += 1
            out.done_rids.append(row.rid)
            continue
        if row.rid in have:
            out.already += 1
            out.done_rids.append(row.rid)
            continue
        access = row.values.get("access", "")
        if row.sig is None or access not in ACCESS_LABELS:
            out.no_signature += 1
            continue
        root = row.root or row.rid
        if per_root.get(root, 0) >= MAX_SIGNS_PER_PERSON:
            out.over_limit += 1
            out.done_rids.append(row.rid)
            continue
        _write_bytes(esign_sig_path(folder, row.rid), row.sig.data)
        recs.records.append(EsignRecord(
            rid=row.rid, root=root, supersedes=row.supersedes, access=access,  # type: ignore[arg-type]
            ref=row.ref if access == "personal" else None,
            name=row.values.get("name", ""), affiliation=row.values.get("affiliation", ""),
            position=row.values.get("position", ""), signed_at=row.at, png_sha256=row.sig.sha256,
            png_file=f"sig_{row.rid}.png", match="check"))
        have.add(row.rid)
        per_root[root] = per_root.get(root, 0) + 1
        out.added += 1
        out.done_rids.append(row.rid)
    recs.last_seq = max(recs.last_seq, out.next_seq)
    rematch(recs, roster.attendees, window)
    write_records(folder, recs)
    if out.no_signature:
        out.findings.append(Finding(level="주의", kind="서명 형식",
                                    message=f"서명 이미지가 없는 응답 {out.no_signature}건은 가져오지 않았습니다."))
    if out.over_limit:
        out.findings.append(Finding(level="주의", kind="서명 대조",
                                    message=f"같은 사람의 재서명이 {MAX_SIGNS_PER_PERSON}회를 넘은 {out.over_limit}건은 "
                                            "기록하지 않았습니다."))
    return out


@dataclass
class PullOutcome:
    imported: ImportOutcome
    pages: int = 0
    purged: int | None = None          # 구글 쪽에서 지운 수(지우지 않았으면 None)
    remaining: int | None = None
    purge_error: str = ""


def pull(folder: Path, client, roster: RosterFile, *, page_id: str, after_seq: int,
         window: tuple[datetime | None, datetime | None] | None = None, purge: bool = True,
         limit: int = 100, max_pages: int = 1000, progress=None, department: str = "",
         lock=None, cancelled=None, commit=None) -> PullOutcome:
    """웹 앱에서 서명 응답을 쪽 단위로 받아 검증·저장·대조한 뒤, 가져온 행을 구글 쪽에서 지운다(질문 8).

    client는 attendee.webapp.WebappClient(시험은 가짜). 받는 도중 실패하면 아무것도 쓰지 않는다(쪽을 모두 받은 뒤 쓴다).
    lock은 쓰기 구간에만 쥘 잠금을 돌려주는 함수(artifact_lock) — 네트워크 호출은 잠금 밖이다.
    지우기는 가져오기를 망치지 않는다 — 실패하면 purge_error만 남기고 '구글 쪽 남은 응답'이 계속 보인다.
    """
    from app.attendee import validate
    from app.privacy import purge as pg

    if not page_id:
        raise EsignError("페이지 id가 없습니다. 먼저 전자서명 페이지를 올리세요.")
    pages: list[ValidatedExport] = []
    cursor = after_seq
    from app.attendee.recruit import PullCancelled
    for n in range(max_pages):
        if cancelled is not None and cancelled():    # 쪽마다 본다 — 취소한 뒤 남은 쪽을 계속 받지 않게
            raise PullCancelled()
        page = client.export(page_id, "sign", after_seq=cursor, limit=limit, with_sig=True)
        pages.append(validate.validate_export(page, "sign", window=window))
        if progress is not None:
            progress(n + 1)
        if len(page.rows) < limit or page.next_seq <= cursor:
            break
        cursor = page.next_seq
    # 취소면 받은 쪽을 버리고 아무것도 쓰지 않는다(7-4). commit 관문을 지나면 취소를 받지 않고 끝까지 쓴다
    if (cancelled is not None and cancelled()) or (commit is not None and not commit()):
        raise PullCancelled()
    with (lock() if lock is not None else nullcontext()):
        imported = import_pages(folder, pages, roster, page_id=page_id, window=window)
    out = PullOutcome(imported=imported, pages=len(pages))
    if purge and imported.done_rids:
        deleted = 0
        remaining = None
        try:
            for i in range(0, len(imported.done_rids), 1000):
                res = client.purge_rids(page_id, "sign", imported.done_rids[i:i + 1000])
                deleted += res.deleted if isinstance(res.deleted, int) else sum(res.deleted.values())
                remaining = res.remaining if isinstance(res.remaining, int) else sum(res.remaining.values())
        except Exception as e:   # noqa: BLE001 — 지우기 실패가 가져오기를 망치지 않게(문구만, 값 없음)
            out.purge_error = getattr(e, "message", None) or "구글 쪽 원본을 지우지 못했습니다."
        if deleted or remaining is not None:
            out.purged, out.remaining = deleted, remaining
            pg.record_remote(folder, {"sign": deleted}, {"sign": remaining or 0}, trigger="confirm",
                             department=department)
    return out


# ---- 출석 반영 ---------------------------------------------------------------------------

class CheckinCandidate(BaseModel):
    """당일 출석 반영 화면의 '전자서명' 열(일치 건 → 출석 후보로 미리 체크, 질문 15)."""
    attendee_id: str
    rid: str
    signed_at: datetime
    access: str
    affiliation_differs: bool = False
    already_checked_in: bool = False      # 이미 출석(종이 쪽 반영)인데 전자서명도 있음 → 양쪽 서명 주의
    reflected: bool = False


class OfflistSignature(BaseModel):
    """명단에 묶이지 않은 서명(명단 외·확인 필요). 현장 추가(onsite_source='esign')로 넣는다."""
    rid: str
    name: str
    affiliation: str = ""
    position: str = ""
    signed_at: datetime
    match: str
    suggested_id: str | None = None       # 확인 필요(시간 창 밖·동명이인)의 후보


class EsignCheckinView(BaseModel):
    candidates: list[CheckinCandidate] = Field(default_factory=list)
    offlist: list[OfflistSignature] = Field(default_factory=list)
    both: int = 0                         # 종이·전자 양쪽 서명 수
    findings: list[Finding] = Field(default_factory=list)


def checkin_view(folder: Path, roster: RosterFile) -> EsignCheckinView:
    recs = load_records(folder)
    by_id = {a.id: a for a in roster.attendees}
    out = EsignCheckinView()
    for r in representatives(recs):
        a = by_id.get(r.attendee_id) if r.attendee_id else None
        if r.match == "matched" and a is not None:
            already = a.checked_in is True and not r.reflected
            out.candidates.append(CheckinCandidate(attendee_id=a.id, rid=r.rid, signed_at=r.signed_at, access=r.access,
                                                   affiliation_differs=r.affiliation_differs,
                                                   already_checked_in=already, reflected=r.reflected))
            out.both += int(already)
        else:
            out.offlist.append(OfflistSignature(rid=r.rid, name=r.name, affiliation=r.affiliation, position=r.position,
                                                signed_at=r.signed_at, match=r.match,
                                                suggested_id=r.attendee_id if r.attendee_id in by_id else None))
    if out.both:
        out.findings.append(Finding(level="주의", kind="서명 대조",
                                    message=f"종이 서명부(출석 반영)와 전자서명 양쪽에 서명한 사람 {out.both}명 — 확인하세요."))
    return out


def check_onsite_rids(folder: Path, req: CheckinRequest, roster: RosterFile) -> None:
    """onsite_source='esign'일 때 onsite_rids가 기록에 있는 명단 외 대표 서명인지 본다(같은 서명 두 번 추가 방지)."""
    if req.onsite_source != "esign":
        return
    rids = [r for r in req.onsite_rids if r is not None]
    if len(set(rids)) != len(rids):
        raise EsignError("같은 서명을 두 번 현장 추가할 수 없습니다.")
    if not rids:
        return
    recs = load_records(folder)
    by_rid = {r.rid: r for r in recs.records}
    ids = {a.id for a in roster.attendees}
    for rid in rids:
        r = by_rid.get(rid)
        if r is None or r.match == "dup":
            raise EsignError("현장 추가할 서명 기록을 찾을 수 없습니다. 서명을 다시 불러오세요.")
        if r.match == "matched" and r.attendee_id in ids:
            raise EsignError("이미 명단 사람과 일치한 서명은 현장 추가하지 않습니다.")


def onsite_source(roster: RosterFile, at: datetime, page_id: str | None = None) -> RosterSource:
    """명단 외 서명 현장 추가자의 출처(file_kind 'webapp', label '전자서명'). 있으면 그것을 쓴다."""
    for s in roster.sources:
        if s.file_kind == "webapp" and s.label == ONSITE_LABEL:
            return s
    from app.roster import store as rs
    src = RosterSource(id=rs.new_source_id(), label=ONSITE_LABEL, file_kind="webapp", imported_at=at,
                       page_id=page_id or None)
    roster.sources.append(src)
    return src


def reflect_checkin(folder: Path, req: CheckinRequest, created: dict[str, str], roster: RosterFile, *,
                    window: tuple[datetime | None, datetime | None] | None = None,
                    now: datetime | None = None) -> int:
    """출석 반영 뒤 서명 기록 갱신: 현장 추가자 → attendee_id·'일치'(staff)·history, 출석 체크된 일치 건 → reflected.
    바뀐 기록 수. 기록이 없으면 0."""
    recs, _ = read_records(folder)
    if recs is None:
        return 0
    at = now or now_kst()
    changed = 0
    for r in recs.records:
        new_id = created.get(r.rid)
        if new_id:
            r.history.append(MatchChange(at=at, from_id=r.attendee_id, to_id=new_id, match="matched"))
            r.attendee_id, r.match, r.match_method = new_id, "matched", "staff"
            r.affiliation_differs, r.reflected = False, True
            changed += 1
        elif (r.match == "matched" and r.attendee_id and req.checked_in.get(r.attendee_id) is True
              and not r.reflected):
            r.reflected = True
            changed += 1
    if changed:
        rematch(recs, roster.attendees, window)
        write_records(folder, recs)
    return changed


# ---- 링크 ------------------------------------------------------------------------------

def links(settings: AttendeePageSettings, inputs: EsignInputs) -> dict[str, str]:
    """공용 서명 QR(sign)·현장 모드(kiosk) 주소. 켜지 않은 방식은 뺀다. 웹 앱·페이지 id가 없으면 빈 dict."""
    from app.attendee import tokens
    got = tokens.public_links(settings.webapp_url, inputs, MODULE)
    if not inputs.shared_qr:
        got.pop("sign", None)
    if not inputs.kiosk:
        got.pop("kiosk", None)
    return got


def personal_links(event: Event, inputs: EsignInputs, roster: RosterFile, webapp_url: str | None,
                   admin_key: str | None) -> dict[str, str]:
    """명단 id → 개인 서명 링크(안내 문안 〔서명 링크〕 칸 값). 개인 링크를 켜지 않았으면 빈 dict.

    r은 명단 Attendee.id(개인정보 아닌 임의 코드)뿐이고 이름은 주소에 넣지 않는다. 불참은 뺀다."""
    from app.attendee import tokens
    if not (inputs.personal_links and webapp_url and admin_key and inputs.page_id):
        return {}
    exp = page_config.link_expires(event, inputs)
    out: dict[str, str] = {}
    for a in roster.attendees:
        if a.attendance == "불참" or not tokens.REF_RE.fullmatch(a.id):
            continue
        out[a.id] = tokens.personal_link(webapp_url, inputs.page_id, a.id, exp, inputs.link_version, admin_key)
    return out


def purpose(inputs: EsignInputs, settings: AttendeePageSettings) -> str:
    """'evidence'(증빙용 — 재원 확인 있음) 또는 'attendance_only'(출석 확인용). 확인 기록이 없으면 늘 출석 확인용."""
    ev = inputs.evidence
    if ev is not None and ev.purpose == "evidence" and has_ack(settings, ev.funding_kind):
        return "evidence"
    return "attendance_only"


def has_ack(settings: AttendeePageSettings, funding_kind: str) -> bool:
    return any(a.funding_kind == funding_kind for a in settings.esign_evidence_acks)


# ---- 검사(6-3) --------------------------------------------------------------------------

def evidence_findings(inputs: EsignInputs, settings: AttendeePageSettings) -> list[Finding]:
    """질문 17·18 — 증빙용은 그 재원 구분의 확인 기록이 있어야 한다. 없으면 종이 서명부가 전원의 증빙."""
    ev = inputs.evidence
    if ev is None:
        return []
    if ev.purpose == "evidence" and not has_ack(settings, ev.funding_kind):
        return [Finding(level="오류", kind="증빙",
                        message=f"재원 구분 '{ev.funding_kind}'의 전자서명부 증빙 인정 확인 기록이 없습니다. 설정에 확인 "
                                "기록을 넣기 전에는 전자서명을 '출석 확인용'으로만 쓰고 종이 서명부에 전원 서명을 받으세요.")]
    if ev.purpose == "attendance_only":
        return [Finding(level="정보", kind="증빙",
                        message="전자서명은 출석 확인용입니다. 증빙은 종이 서명부(전원 서명) 스캔본이고, 접수대에 "
                                "'QR 서명 뒤 종이 서명부에도 서명해 주세요'를 붙입니다.")]
    return []


def ensure_evidence_allowed(ev: EsignEvidence, settings: AttendeePageSettings) -> None:
    """증빙 표시(purpose='evidence')는 재원 구분별 확인 기록이 있어야 한다. 없으면 PageGate(409 page_gate)."""
    if ev.purpose == "evidence" and not has_ack(settings, ev.funding_kind):
        raise page_config.PageGate(evidence_findings(EsignInputs(evidence=ev), settings))


def esign_findings(event: Event, folder: Path, inputs: EsignInputs, roster: RosterFile,
                   settings: AttendeePageSettings) -> list[Finding]:
    """가져온 서명·대조·용도 검사(6-3). 입력만 보는 올리기 관문은 attendee.config.gate_findings."""
    out: list[Finding] = []
    recs = load_records(folder)
    reps = representatives(recs)
    window = page_config.window(MODULE, event, inputs)
    n_check = sum(1 for r in reps if r.match == "check")
    n_off = sum(1 for r in reps if r.match == "offlist")
    n_dup = sum(1 for r in recs.records if r.match == "dup")
    n_aff = sum(1 for r in reps if r.match == "matched" and r.affiliation_differs)
    if n_check or n_off or n_dup or n_aff:
        parts = [f"{label} {n}건" for label, n in (("확인 필요", n_check), ("명단 외", n_off), ("중복", n_dup),
                                                    ("소속 다름", n_aff)) if n]
        out.append(Finding(level="주의", kind="서명 대조",
                           message="가져온 서명 중 " + ", ".join(parts) + " — 당일 출석 반영 화면에서 정리하세요."))
    hashes: dict[str, int] = {}
    for r in reps:
        hashes[r.png_sha256] = hashes.get(r.png_sha256, 0) + 1
    reused = sum(n for n in hashes.values() if n > 1)
    if reused:
        out.append(Finding(level="주의", kind="서명 재사용",
                           message=f"같은 서명 이미지가 둘 이상인 기록 {reused}건 — 재사용이 의심됩니다."))
    outside = sum(1 for r in reps if _outside(r.signed_at, window))
    if outside:
        out.append(Finding(level="주의", kind="접수 기간", message=f"서명 시각이 접수 시간 밖인 기록 {outside}건."))
    minutes: dict[str, int] = {}
    for r in reps:
        if r.access == "shared":
            k = r.signed_at.astimezone(KST).strftime("%Y%m%d%H%M")
            minutes[k] = minutes.get(k, 0) + 1
    burst = max(minutes.values(), default=0)
    if burst >= BURST_PER_MINUTE:
        out.append(Finding(level="정보", kind="서명 대조",
                           message=f"공용 QR에서 같은 1분 안에 서명 {burst}건 — 대리 서명이 없는지 접수대에서 확인하세요."))
    both = checkin_view(folder, roster).both
    if both:
        out.append(Finding(level="주의", kind="서명 대조",
                           message=f"종이 서명부(출석 반영)와 전자서명 양쪽에 서명한 사람 {both}명."))
    out += evidence_findings(inputs, settings)
    rec_in = _other_inputs(folder, "recruit_page")
    if rec_in is not None and rec_in.under14 != inputs.under14:
        out.append(Finding(level="주의", kind="동의",
                           message="모집과 전자서명의 '만 14세 미만 행사' 값이 다릅니다. 같은 값으로 맞추세요."))
    if reps and not (Path(folder) / "outputs" / "signin_paper" / "meta.json").is_file():
        out.append(Finding(level="정보", kind="증빙",
                           message="통신 장애 대비 종이 서명부를 준비하세요(종이 서명부 출력 기록이 없습니다)."))
    return out


def _other_inputs(folder: Path, module: str):
    path = Path(folder) / "outputs" / module / "inputs.json"
    try:
        return ATTENDEE_PAGE_INPUTS[module].model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return None


# ---- 서명부 PDF ------------------------------------------------------------------------

@dataclass
class LedgerRow:
    rid: str
    signed_at: datetime
    name: str
    affiliation: str
    position: str
    method: str                 # 자동 / 담당자 수정
    state: str                  # 일치 / 확인 필요 / 명단 외 (+ 소속 다름)
    sha256: str
    access: str


@dataclass
class PrintData:
    people: list[Attendee]
    esign: EsignPrint
    ledger: list[LedgerRow]
    signatures: dict[str, bytes]          # rid → PNG(묶음 zip용)
    warnings: list[str] = field(default_factory=list)


def signin_inputs(inputs: EsignInputs, edition: str, blank_rows: int = 5) -> SigninInputs:
    """전자서명부 출력 설정 → 3단계 서명부 설정(order·불참 포함·행 높이). 증빙용은 빈 행이 없다."""
    return SigninInputs(order=inputs.order, include_absent=inputs.include_absent,
                        row_height_mm=min(max(inputs.row_height_mm, 7.0), 20.0),
                        blank_rows=0 if edition == "evidence" else blank_rows, formats=["pdf"])


def window_text(event: Event, inputs: EsignInputs) -> str:
    lo, hi = page_config.window(MODULE, event, inputs)
    if not lo or not hi:
        return ""
    a, b = lo.astimezone(KST), hi.astimezone(KST)
    end = f"{b:%H:%M}" if a.date() == b.date() else f"{b.month}. {b.day}. {b:%H:%M}"
    return f"접수 {a:%H:%M}~{end}"


def print_data(event: Event, folder: Path, roster: RosterFile, inputs: EsignInputs, edition: str) -> PrintData:
    """서명부에 넣을 사람·서명·기록표. 명단과 묶인 대표 서명은 그 사람 행에, 묶이지 않은 서명(명단 외·확인 필요)은
    끝 행에 입력 원문으로 넣는다. 증빙용은 서명한 행만(2-9)."""
    from app.printing import signin

    if edition not in EDITION_LABELS:
        raise EsignError("출력 판이 올바르지 않습니다.")
    recs = load_records(folder)
    by_id = {a.id: a for a in roster.attendees}
    sigs: dict[str, bytes] = {}
    at: dict[str, datetime] = {}
    differs: set[str] = set()
    extra: list[Attendee] = []
    ledger: list[LedgerRow] = []
    by_rid: dict[str, bytes] = {}
    bad = 0
    reps = sorted(representatives(recs), key=lambda r: r.signed_at)
    for r in reps:
        png = load_signature(folder, r)
        if png is None:
            bad += 1
            continue
        a = by_id.get(r.attendee_id) if r.attendee_id and r.match == "matched" else None
        key = a.id if a is not None else f"offlist:{r.rid}"
        if a is None:
            extra.append(Attendee(id=key, name=r.name, affiliation=r.affiliation, position=r.position))
        elif norm_name(r.name) != norm_name(a.name) or r.affiliation_differs:
            differs.add(key)
        sigs[key] = png
        at[key] = r.signed_at
        by_rid[r.rid] = png
        state = MATCH_LABELS[r.match] + (" · 소속 다름" if r.affiliation_differs else "")
        ledger.append(LedgerRow(rid=r.rid, signed_at=r.signed_at, name=r.name, affiliation=r.affiliation,
                                position=r.position, method="자동" if r.match_method == "auto" else "담당자 수정",
                                state=state, sha256=r.png_sha256, access=ACCESS_LABELS.get(r.access, r.access)))
    ep = EsignPrint(edition=edition, signatures=sigs, signed_at=at, entered_differs=differs,  # type: ignore[arg-type]
                    window_text=window_text(event, inputs), time_column=inputs.time_column)
    s_in = signin_inputs(inputs, edition)
    people = signin.rows(roster.attendees, s_in, ep) + extra
    warnings = [f"서명 파일이 없거나 기록과 다른 {bad}건은 서명부에 넣지 않았습니다."] if bad else []
    return PrintData(people=people, esign=ep, ledger=ledger, signatures=by_rid, warnings=warnings)


def signature_zip(signatures: dict[str, bytes]) -> bytes:
    """서명 PNG 묶음(zip 한 개). 같은 서명이면 같은 바이트(시각 고정·이름 순) — 기록표의 묶음 해시로 대조한다."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for rid in sorted(signatures):
            if not RID_RE.fullmatch(rid):
                continue
            zi = zipfile.ZipInfo(f"sig_{rid}.png", date_time=_ZIP_TIME)
            zi.external_attr = 0o644 << 16
            z.writestr(zi, signatures[rid], compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


def evidence_check(data: PrintData) -> None:
    """출력 검사(6-3): 증빙용 판에 서명 없는 사람 이름이 있으면 오류(2-9)."""
    from app.printing.html_pdf import PrintError
    if data.esign.edition != "evidence":
        return
    unsigned = [p for p in data.people if p.id not in data.esign.signatures]
    if unsigned:
        raise PrintError(f"증빙용 서명부에 서명 없는 행 {len(unsigned)}개가 들어가려 했습니다. 출력을 멈췄습니다.")
    if not data.people:
        raise PrintError("서명한 사람이 없어 증빙용 서명부를 만들 수 없습니다.")


def _e(s: str) -> str:
    return html.escape(s or "", quote=True)


def ledger_html(event: Event, data: PrintData, inputs: EsignInputs, *, bundle_sha256: str, created_at: datetime) -> str:
    """전자서명 기록표 별지 + 담당자 확인 칸(질문 16). 서명부 표 뒤 새 쪽."""
    rows = []
    for i, r in enumerate(data.ledger, start=1):
        rows.append(
            f"<tr><td>{i}</td><td class=mono>{_e(r.rid)}</td><td class=nw>{_e(r.signed_at.astimezone(KST).strftime('%m.%d %H:%M:%S'))}</td>"
            f"<td>{_e(r.name)}</td><td>{_e(r.affiliation)}</td><td>{_e(r.method)}<br>{_e(r.state)}</td>"
            f"<td class=mono>{_e(r.sha256[:12])}</td><td>{_e(r.access)}</td></tr>")
    ev = inputs.evidence
    mixed = ""
    if data.esign.edition == "evidence" and ev is not None and ev.mixed_with_paper:
        mixed = "<p class=lgn>종이 서명부에 서명한 분은 별도 붙임(종이 서명부 스캔본).</p>"
    confirm = ""
    if inputs.staff_confirm:
        confirm = (f"<div class=cf>위 서명은 {_e(event.title)} 현장에서 전자로 받은 것임을 확인합니다.<br>"
                   "<span class=cfl>담당</span> ____________________ (서명)</div>")
    label = EDITION_LABELS[data.esign.edition]
    return (
        "<section class=ledger>"
        f"<div class=lgt>전자서명 기록표({_e(label)})</div>"
        f"<p class=lgn>행사: {_e(event.title)} · {_e(window_text(event, inputs))} · 생성 "
        f"{_e(created_at.astimezone(KST).strftime('%Y-%m-%d %H:%M'))} · 서명 {len(data.ledger)}건</p>"
        "<table class=lg><colgroup><col style='width:5%'><col style='width:20%'><col style='width:13%'>"
        "<col style='width:12%'><col style='width:17%'><col style='width:11%'><col style='width:12%'>"
        "<col style='width:10%'></colgroup><thead><tr><th>연번</th><th>접수 번호</th><th>서명 시각</th><th>입력 성명</th>"
        "<th>입력 소속</th><th>대조 방식</th><th>서명 해시(앞 12자)</th><th>접근 방식</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        f"<p class=lgn>원본 묶음(서명 이미지 zip) SHA-256: <span class=mono>{_e(bundle_sha256)}</span></p>"
        f"{mixed}{confirm}</section>")


LEDGER_CSS = (
    ".ledger{break-before:page}.lgt{font-size:14pt;font-weight:700;text-align:center;margin:0 0 3mm}"
    ".lgn{font-size:8.5pt;margin:1.5mm 0}"
    "table.lg th{height:7mm;font-size:8pt;white-space:normal}"
    "table.lg tbody td{height:6.5mm;font-size:7.5pt;white-space:normal;word-break:break-all;line-height:1.25;padding:0.5mm}"
    "table.lg tbody td.nw{white-space:nowrap;word-break:normal}.mono{font-family:monospace;font-size:7pt}.cf{margin-top:8mm;font-size:10.5pt;line-height:2}.cfl{font-weight:700}"
)


def build_html(event: Event, data: PrintData, inputs: EsignInputs, font, *, bundle_sha256: str,
               created_at: datetime) -> str:
    """서명 넣은 서명부 HTML 전체(본표 + 기록표 별지)."""
    from app.printing import signin
    doc = signin.build_html(event, data.people, signin_inputs(inputs, data.esign.edition), font, data.esign)
    doc = doc.replace("</style>", LEDGER_CSS + "</style>", 1)
    sheet = ledger_html(event, data, inputs, bundle_sha256=bundle_sha256, created_at=created_at)
    return doc.replace("</table><script>", "</table>" + sheet + "<script>", 1)


def ledger_csv(data: PrintData) -> bytes:
    """기록표 CSV(보존 묶음). 학외 입력이 들어가므로 칸마다 수식 무력화(R18). UTF-8 BOM(엑셀)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["연번", "접수 번호", "서명 시각", "입력 성명", "입력 소속", "입력 직위", "대조 방식", "대조 상태",
                "서명 이미지 SHA-256", "접근 방식"])
    for i, r in enumerate(data.ledger, start=1):
        w.writerow([neutralize_formula(str(x)) for x in (
            i, r.rid, r.signed_at.astimezone(KST).isoformat(), r.name, r.affiliation, r.position, r.method, r.state,
            r.sha256, r.access)])
    return ("﻿" + buf.getvalue()).encode("utf-8")


class EsignExport(BaseModel):
    at: datetime
    edition: str
    file: str
    signed: int


class EsignPrintMeta(BaseModel):
    """outputs/esign/print_meta.json — 마지막 출력의 명단 revision·서명 기록 해시(이름 없음, 7-4)."""
    roster_revision: int | None = None
    records_sha256: str | None = None
    exports: list[EsignExport] = Field(default_factory=list)


def print_meta_path(folder: Path) -> Path:
    return Path(folder) / "outputs" / MODULE / "print_meta.json"


def read_print_meta(folder: Path) -> EsignPrintMeta | None:
    try:
        return EsignPrintMeta.model_validate_json(print_meta_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return None


_FILE_RE = re.compile(r"^[0-9A-Za-z가-힣_\-]+\.pdf$")


def files_dir(folder: Path) -> Path:
    return privacy.private_outputs_dir(folder, MODULE)


def list_files(folder: Path) -> list[str]:
    d = files_dir(folder)
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file() and _FILE_RE.fullmatch(p.name))


def resolve_file(folder: Path, name: str) -> Path:
    if not _FILE_RE.fullmatch(name or ""):
        raise EsignNotFound("파일을 찾을 수 없습니다.")
    base = files_dir(folder).resolve()
    target = (base / name).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise EsignNotFound("파일을 찾을 수 없습니다.")
    return target


def _next_name(folder: Path, stem: str) -> str:
    have = set(list_files(folder))
    for n in range(1, 100):
        name = f"{stem}_{n:02d}.pdf"
        if name not in have:
            return name
    raise EsignError("같은 날 출력 파일이 너무 많습니다. 옛 파일을 정리하세요.")


@dataclass
class EsignPrintOutcome:
    file: str
    signed: int
    warnings: list[str] = field(default_factory=list)
    blocked: int = 0


def _render(event: Event, data: PrintData, inputs: EsignInputs, font, out_pdf: Path, browser,
            bundle_sha256: str, at: datetime) -> int:
    from app.printing.fit import CALL as FIT_CALL
    from app.printing.html_pdf import PrintJob, render_many
    doc = build_html(event, data, inputs, font, bundle_sha256=bundle_sha256, created_at=at)
    job = PrintJob(html=doc, out_pdf=out_pdf, title=f"{event.title} 전자서명부", evaluate=FIT_CALL)
    render_many([job], browser=browser)
    return job.blocked


def run_print(event: Event, folder: Path, edition: str, settings, *, browser=None, at: datetime | None = None
              ) -> EsignPrintOutcome:
    """서명 넣은 서명부 PDF 한 판(업무용·증빙용) → private/outputs/esign/. 동기(Playwright) — 작업 관리자가 to_thread.

    증빙용은 용도가 '증빙용'이고 그 재원 구분 확인 기록이 있을 때만(질문 17·18). 아니면 PageGate."""
    from app.printing import rosterdata
    from app.printing.fonts import FontNotFound, resolve
    from app.printing.html_pdf import PrintError

    folder = Path(folder)
    at = at or now_kst()
    inputs = read_inputs(folder)
    if edition == "evidence":
        if purpose(inputs, settings.attendee_pages) != "evidence":
            raise page_config.PageGate(evidence_findings(inputs, settings.attendee_pages) or [Finding(
                level="오류", kind="증빙", message="전자서명 용도가 '증빙용'이 아닙니다. 증빙용 서명부는 만들지 않습니다.")])
    roster = rosterdata.load_roster(folder)
    data = print_data(event, folder, roster, inputs, edition)
    if not data.esign.signatures:
        raise PrintError("가져온 서명이 없습니다. 먼저 서명을 가져오세요.")
    evidence_check(data)
    try:
        font = resolve(settings)
    except FontNotFound as e:
        raise PrintError(str(e)) from e
    bundle = hashlib.sha256(signature_zip(data.signatures)).hexdigest()
    d = files_dir(folder)
    d.mkdir(parents=True, exist_ok=True)
    name = _next_name(folder, f"전자서명부_{EDITION_LABELS[edition]}_{event.start_date.isoformat()}")
    blocked = _render(event, data, inputs, font, d / name, browser, bundle, at)
    _, raw = read_records(folder)
    meta = read_print_meta(folder) or EsignPrintMeta()
    meta.roster_revision = roster.revision
    meta.records_sha256 = hashlib.sha256(raw).hexdigest() if raw is not None else None
    meta.exports = (meta.exports + [EsignExport(at=at, edition=edition, file=name, signed=len(data.ledger))])[-50:]
    atomic_write_text(print_meta_path(folder), meta.model_dump_json(indent=2) + "\n")
    return EsignPrintOutcome(file=name, signed=len(data.ledger), warnings=data.warnings, blocked=blocked)


# ---- 증빙 표시·보존(질문 17·18) ---------------------------------------------------------

@dataclass
class EvidenceOutcome:
    inputs: EsignInputs
    files: list[str] = field(default_factory=list)       # private/retained/ 기준 상대 경로
    warnings: list[str] = field(default_factory=list)


def mark_evidence(event: Event, folder: Path, ev: EsignEvidence, settings, *, browser=None,
                  at: datetime | None = None) -> EvidenceOutcome:
    """증빙 표시. '출석 확인용'이면 설정만 적고, '증빙용'이면 재원 구분 확인을 본 뒤 증빙용 PDF(서명한 행만)·기록표 CSV·
    서명 PNG zip을 private/retained/esign/<page_id>/로 둔다. 보존 만료는 completed_on(결의 완결일)에서 계산된다."""
    from app.printing import rosterdata
    from app.printing.fonts import FontNotFound, resolve
    from app.printing.html_pdf import PrintError

    folder = Path(folder)
    at = at or now_kst()
    ensure_evidence_allowed(ev, settings.attendee_pages)
    inputs = read_inputs(folder)
    ev = ev.model_copy(update={"marked_at": at})
    out = EvidenceOutcome(inputs=inputs)
    if ev.purpose == "evidence":
        recs = load_records(folder)
        page_id = inputs.page_id or recs.page_id
        try:
            base = retained_esign_dir(folder, page_id)
        except ValueError as e:
            raise EsignError("전자서명 페이지 id가 없어 보존 위치를 정할 수 없습니다.") from e
        roster = rosterdata.load_roster(folder)
        probe = inputs.model_copy(update={"evidence": ev})
        data = print_data(event, folder, roster, probe, "evidence")
        evidence_check(data)
        try:
            font = resolve(settings)
        except FontNotFound as e:
            raise PrintError(str(e)) from e
        zbytes = signature_zip(data.signatures)
        bundle = hashlib.sha256(zbytes).hexdigest()
        tmp = base.parent / f".tmp-{uuid.uuid4().hex}"
        tmp.mkdir(parents=True)
        try:
            _render(event, data, probe, font, tmp / EVIDENCE_PDF, browser, bundle, at)
            (tmp / LEDGER_CSV).write_bytes(ledger_csv(data))
            (tmp / SIG_ZIP).write_bytes(zbytes)
            base.mkdir(parents=True, exist_ok=True)
            for n in (EVIDENCE_PDF, LEDGER_CSV, SIG_ZIP):
                os.replace(tmp / n, base / n)
        finally:
            for p in tmp.glob("*"):
                p.unlink(missing_ok=True)
            tmp.rmdir()
        out.files = [f"esign/{page_id}/{n}" for n in (EVIDENCE_PDF, LEDGER_CSV, SIG_ZIP)]
        out.warnings = data.warnings
    inputs = read_inputs(folder).model_copy(update={"evidence": ev})
    write_inputs(folder, inputs)
    out.inputs = inputs
    return out


def desk_html(event: Event, inputs: EsignInputs, settings: AttendeePageSettings, link: str, font) -> str:
    """접수대에 붙일 A4 한 장(공용 서명 QR). 문구는 용도에 따라 다르다(질문 18)."""
    from app.promo.qr import make_qr
    qr = make_qr(link)
    lines = [
        "휴대전화 카메라로 QR을 찍어 서명하세요.",
        window_text(event, inputs).replace("접수", "서명 가능 시간"),
        DESK_TEXT[purpose(inputs, settings)],
        "통신이 안 되거나 전자서명을 원하지 않으면 종이 서명부에 서명하세요.",
    ]
    body = "".join(f"<p>{_e(x)}</p>" for x in lines if x)
    css = (f"{font.css()}@page{{size:210mm 297mm;margin:20mm}}body{{font-family:{font.stack};margin:0;text-align:center}}"
           "h1{font-size:22pt;margin:0 0 6mm}h2{font-size:30pt;margin:0 0 10mm}.qr{width:110mm;height:110mm;margin:0 auto 10mm}"
           ".qr svg{width:100%;height:100%}p{font-size:15pt;margin:3mm 0}")
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>전자서명 안내</title><style>{css}</style>'
            f"</head><body><h1>{_e(event.title)}</h1><h2>전자서명은 여기로</h2><div class=qr>{qr.svg}</div>{body}"
            "</body></html>")


# ---- 산출물 읽기 계약(2-11) --------------------------------------------------------------

def artifact_summary(folder: Path) -> EsignArtifactSummary:
    """reads_artifacts로 esign을 읽는 모듈에 주는 메타(2-11). 값(이름·소속·서명)은 담지 않는다."""
    folder = Path(folder)
    inputs = read_inputs(folder)
    recs, raw = read_records(folder)
    live: list[EsignRecord] = []
    if recs is not None:
        replaced = {r.supersedes for r in recs.records if r.supersedes}
        live = [r for r in recs.records if r.rid not in replaced and r.match != "dup"]
    ev = inputs.evidence
    page_id = inputs.page_id or (recs.page_id if recs else "")
    files: list[str] = []
    if page_id:
        try:
            base = retained_esign_dir(folder, page_id)
            if base.is_dir():
                files = sorted(p.relative_to(folder).as_posix() for p in base.rglob("*") if p.is_file())
        except ValueError:
            files = []
    summary = EsignArtifactSummary(
        page_id=page_id,
        signed=len(live),
        matched=sum(1 for r in live if r.match == "matched"),
        offlist=sum(1 for r in live if r.match == "offlist"),
        evidence=bool(ev and ev.purpose == "evidence"),
        funding_kind=ev.funding_kind if ev else None,
        files=files,
        records_sha256=hashlib.sha256(raw).hexdigest() if raw is not None else None,
        # 6단계(docs/stage6-design.md 7-1): 혼합 증빙·완결일, 바뀜 판정용 요약 해시
        mixed_with_paper=bool(ev and ev.mixed_with_paper),
        completed_on=ev.completed_on if ev else None,
    )
    if raw is not None or ev is not None or files:
        from app.accounting.meta import summary_digest   # accounting.meta가 이 파일을 부르므로 늦게 부른다
        summary.summary_sha256 = summary_digest(summary)
    return summary


__all__ = [
    "EsignError", "EsignNotFound", "artifact_summary", "checkin_view", "import_pages", "mark_evidence", "pull",
    "rematch", "reflect_checkin", "run_print", "update_match",
]
