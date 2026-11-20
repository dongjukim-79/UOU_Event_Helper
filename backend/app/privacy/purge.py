"""행사 뒤 개인정보 삭제 — 항목표·부분/전체 삭제·삭제 기록(docs/stage3-design.md 2-9, 결정 37).

절차: 알림 → 지울 목록(종류·파일 수·건수, 값 없이 — items) → 확인 문구 입력 → 삭제(purge) → 기록
(log/deletions.jsonl, 값 없음). 휴지통이 아니라 실제 삭제다. 앱 수준 덮어쓰기는 하지 않는다(11-1).

삭제 범위(scope):

| scope | 지우는 것 |
|---|---|
| roster:car_plate | 명단의 car_plate 칸 + private/parking/ 전체(대상·등록 기록·실행 요약) |
| roster:contact | 명단의 phone·email 칸 + private/outputs/notice/(받는 사람 목록 CSV) |
| outputs:names | private/ 밖 글 문서의 이름을 표식으로 되돌려 다시 쓰고 이름 든 exports/를 지움(redact) |
| private/roster | private/roster/ 전체(roster.json·salt) |
| private/names | private/names.json(2단계 내빈·사회자 이름, 이름 사전) |
| private/outputs | private/outputs/ 전체(명패·서명부·좌석표 PDF, roster_snapshot.json) |
| private/seating | private/seating.json |
| private/esign | private/esign/ 전체(5단계 전자서명 기록·서명 PNG) |
| private/survey | private/survey/ 전체(5단계 만족도 응답 원본, 주관식 포함) |
| private/retro | private/retro/ 전체(7단계 회고에 붙여 넣은 의견 원문) |
| private/other | 위에 들지 않는 private/ 안 나머지(retained/ 제외) |
| retained:expired | private/retained/ 가운데 보존 기간이 끝난 증빙 스캔본만(전체 삭제에는 들지 않음) |

전체 삭제(ALL_SCOPES)가 끝나면 private/ 안에는 retained/(서명 스캔본)만 남는다.
6단계: 행사 폴더 최상위 receipts/(영수증·증빙 원본)는 private/ 밖이고 어느 범위에도 넣지 않는다(질문 28).
보존 만료분만 retained:expired가 지운다(retention.remove_expired, docs/stage6-design.md 2-7).

구글 쪽 원본(remote:webapp, 5단계)은 ALL_SCOPES·EXTRA_SCOPES에 넣지 않는다 — 네트워크 호출이 로컬 삭제 중간에
실패하거나 웹 앱을 안 쓰는 행사에서 is_full이 영영 참이 되지 않는 일을 막는다. 별도 API purge-remote가 먼저·따로
돌고 record_remote()로 자기 기록을 남긴다(docs/stage5-design.md 2-9). purge()는 범위마다 예외가 나도 지운 범위까지
기록한다(try/finally).
글 문서 되돌리기는 명단·names.json 이름이 있어야 하므로 **어떤 순서로 요청해도 가장 먼저** 하고, 명단·names.json을
지우는 요청에는 늘 함께 넣는다(그 뒤에는 이름을 찾을 수 없다).
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.contracts import DeletionRecord, PrivacyItem, RosterFile
from app.events.store import atomic_write_text, now_kst
from app.privacy import (
    PRIVATE_DIR, deletions_path, esign_dir, parking_dir, photos_dir, private_dir, retained_dir, retro_private_dir, roster_dir,
    roster_path, seating_path, survey_dir, waitlist_path,
)
from app.privacy import redact, retention

SCOPE_CAR = "roster:car_plate"
SCOPE_CONTACT = "roster:contact"
SCOPE_DOCS = "outputs:names"
SCOPE_ROSTER = "private/roster"
SCOPE_NAMES = "private/names"
SCOPE_OUTPUTS = "private/outputs"
SCOPE_SEATING = "private/seating"
SCOPE_OTHER = "private/other"
# ---- 5단계 (docs/stage5-design.md 2-9) ----
SCOPE_ESIGN = "private/esign"
SCOPE_SURVEY = "private/survey"
# 7단계(docs/stage7-design.md 3-2-9·6-3): 회고에 붙여 넣은 의견 원문(private/retro/). 전체 삭제에 든다
SCOPE_RETRO = "private/retro"
# 구글 쪽 원본 — ALL_SCOPES·EXTRA_SCOPES 밖. normalize_scopes가 받지 않는다(purge-remote 전용)
SCOPE_REMOTE = "remote:webapp"

# 보존 기간이 끝난 증빙 스캔본(private/retained/) — 전체 삭제(ALL_SCOPES)에는 넣지 않는다(보존 대상이므로)
SCOPE_RETAINED_EXPIRED = "retained:expired"
# 7단계(docs/stage7-design.md 2-7): 결과보고 현장 사진 작성 사본(행사 폴더 최상위 photos/). 사진은 기록물 원본이
# 아니라 사본이지만 '개인정보'로 자동 삭제하지도 않는다 — 전체 삭제(ALL_SCOPES)에 넣지 않고, 화면 기본값은 결과보고
# 결재 완료 확인(result_report_submit 완료) 여부로 정한다(PrivacyItem.suggest_delete, service.build_view)
SCOPE_PHOTOS = "photos"
EXTRA_SCOPES = [SCOPE_RETAINED_EXPIRED, SCOPE_PHOTOS]

CONTACT_SCOPES = [SCOPE_CAR, SCOPE_CONTACT]
# 실행 순서(되돌리기가 먼저 — 이름 사전이 지워지기 전에)
ALL_SCOPES = [SCOPE_DOCS, SCOPE_CAR, SCOPE_CONTACT, SCOPE_OUTPUTS, SCOPE_SEATING, SCOPE_ESIGN, SCOPE_SURVEY,
              SCOPE_RETRO, SCOPE_NAMES, SCOPE_ROSTER, SCOPE_OTHER]

LABELS = {
    SCOPE_CAR: "차량번호(명단 칸 + 주차 기록)",
    SCOPE_CONTACT: "연락처(명단의 휴대전화·이메일 + 안내 받는 사람 목록)",
    SCOPE_DOCS: "이름이 든 글 문서(이름을 표식으로 되돌림, 이름 든 내보낸 파일은 지움)",
    SCOPE_ROSTER: "참석자 명단(명단 해시 비밀값 포함)",
    SCOPE_NAMES: "내빈·사회자 이름과 이름 사전(names.json)",
    SCOPE_OUTPUTS: "이름이 든 출력물(명패·서명부·좌석표, 미서명 출력 PDF 포함)",
    SCOPE_SEATING: "자리배치(좌석 배정)",
    SCOPE_OTHER: "그 밖의 개인정보 폴더 파일",
    SCOPE_RETAINED_EXPIRED: "보존 기간이 끝난 증빙 서명 스캔본",
    SCOPE_ESIGN: "전자서명 기록과 서명 이미지",
    SCOPE_SURVEY: "만족도조사 응답 원본(주관식 포함)",
    SCOPE_RETRO: "회고에 붙여 넣은 의견 원문",
    SCOPE_REMOTE: "구글 쪽(웹 앱) 응답 원본",
    SCOPE_PHOTOS: "결과보고 현장 사진(앱의 작성 사본 — 원본은 카메라·결재 첨부)",
}

CONFIRM_PHRASE = "개인정보를 삭제합니다"
NOTICE_MODULE = "notice"
CONTACT_FIELDS = ("phone", "email")
CAR_FIELDS = ("car_plate",)
NAMES_FILE = "names.json"

# private/ 바로 아래에서 각 scope가 맡는 이름(private/other 계산용)
_OWNED_TOP = {"roster", NAMES_FILE, "outputs", "seating.json", "parking", "retained", "esign", "survey", "retro"}


class PurgeConfirmError(ValueError):
    """확인 문구 불일치(422 purge_confirm)."""


class UnknownScope(ValueError):
    pass


# ---- 읽기 도우미 -----------------------------------------------------------------------

def _files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if path.is_dir():
        return [p for p in path.rglob("*") if p.is_file()]
    return []


def _size(paths: list[Path]) -> int:
    total = 0
    for p in paths:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def _read_roster(folder: Path) -> RosterFile | None:
    try:
        return RosterFile.model_validate_json(roster_path(folder).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError) as e:
        raise ValueError("private/roster/roster.json을 읽을 수 없습니다. 파일을 확인하거나 명단 전체 삭제를 고르세요") from e


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError, UnicodeDecodeError):
        return None


def _other_paths(folder: Path) -> list[Path]:
    base = private_dir(folder)
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.name not in _OWNED_TOP)


def _private_outputs(folder: Path) -> Path:
    return private_dir(folder) / "outputs"


def _notice_outputs(folder: Path) -> Path:
    return _private_outputs(folder) / NOTICE_MODULE


# ---- 항목표 ---------------------------------------------------------------------------

def items(folder: Path, *, rp: redact.RedactPlan | None = None, today: date | None = None) -> list[PrivacyItem]:
    """지울 목록. 값 없이 종류·파일 수·건수·크기만(2-9 절차). 명단을 못 읽으면 칸 수는 0으로 둔다.
    today를 주면 보존 기간이 끝난 증빙 스캔본이 있을 때 그 항목(retained:expired)도 넣는다."""
    folder = Path(folder)
    try:
        roster = _read_roster(folder)
    except ValueError:
        roster = None
    people = roster.attendees if roster else []
    out: list[PrivacyItem] = []

    car_files = _files(parking_dir(folder))
    waiting = _waitlist_values(folder)            # 대기자 값(명단 밖)도 같은 칸 파기 대상
    out.append(PrivacyItem(scope=SCOPE_CAR, label=LABELS[SCOPE_CAR], files=len(car_files),
                           records=sum(1 for a in people if a.car_plate) + sum(1 for v in waiting if v.get("car_plate")),
                           bytes=_size(car_files)))
    notice_files = _files(_notice_outputs(folder))
    out.append(PrivacyItem(scope=SCOPE_CONTACT, label=LABELS[SCOPE_CONTACT], files=len(notice_files),
                           records=sum(1 for a in people if a.phone or a.email)
                           + sum(1 for v in waiting if v.get("phone") or v.get("email")),
                           bytes=_size(notice_files)))
    if rp is None:
        rp = redact.plan(folder)
    out.append(PrivacyItem(scope=SCOPE_DOCS, label=LABELS[SCOPE_DOCS], files=rp.files, records=rp.names_found,
                           bytes=rp.bytes))
    roster_files = _files(roster_dir(folder))
    out.append(PrivacyItem(scope=SCOPE_ROSTER, label=LABELS[SCOPE_ROSTER], files=len(roster_files),
                           records=len(people), bytes=_size(roster_files)))
    names_file = private_dir(folder) / NAMES_FILE
    names = _read_json(names_file)
    n_names = 0
    if isinstance(names, dict):
        n_names = len(names.get("guests") or {}) + (1 if names.get("mc") else 0) + len(names.get("mask") or [])
    out.append(PrivacyItem(scope=SCOPE_NAMES, label=LABELS[SCOPE_NAMES], files=len(_files(names_file)),
                           records=n_names, bytes=_size(_files(names_file))))
    po = _files(_private_outputs(folder))
    out.append(PrivacyItem(scope=SCOPE_OUTPUTS, label=LABELS[SCOPE_OUTPUTS], files=len(po), bytes=_size(po)))
    seat = _files(seating_path(folder))
    plan_json = _read_json(seating_path(folder))
    n_seats = 0
    if isinstance(plan_json, dict) and isinstance(plan_json.get("assignments"), dict):
        n_seats = len(plan_json["assignments"])        # SeatingPlan.assignments: 좌석 id → attendee id
    out.append(PrivacyItem(scope=SCOPE_SEATING, label=LABELS[SCOPE_SEATING], files=len(seat), records=n_seats,
                           bytes=_size(seat)))
    es = _files(esign_dir(folder))
    rec = _read_json(esign_dir(folder) / "records.json")
    n_sig = len(rec.get("records") or []) if isinstance(rec, dict) and isinstance(rec.get("records"), list) else 0
    out.append(PrivacyItem(scope=SCOPE_ESIGN, label=LABELS[SCOPE_ESIGN], files=len(es), records=n_sig,
                           bytes=_size(es)))
    sv = _files(survey_dir(folder))
    resp = _read_json(survey_dir(folder) / "responses.json")
    n_resp = 0
    if isinstance(resp, dict) and isinstance(resp.get("responses"), list):
        n_resp = len(resp["responses"])
    elif isinstance(resp, list):
        n_resp = len(resp)
    out.append(PrivacyItem(scope=SCOPE_SURVEY, label=LABELS[SCOPE_SURVEY], files=len(sv), records=n_resp,
                           bytes=_size(sv)))
    rt = _files(retro_private_dir(folder))
    out.append(PrivacyItem(scope=SCOPE_RETRO, label=LABELS[SCOPE_RETRO], files=len(rt), bytes=_size(rt)))
    other = [f for p in _other_paths(folder) for f in _files(p)]
    if other:
        out.append(PrivacyItem(scope=SCOPE_OTHER, label=LABELS[SCOPE_OTHER], files=len(other), bytes=_size(other)))
    ph = _files(photos_dir(folder))
    if ph:
        out.append(PrivacyItem(scope=SCOPE_PHOTOS, label=LABELS[SCOPE_PHOTOS], files=len(ph), bytes=_size(ph)))
    if today is not None:
        gone = retention.expired(retention.list_retained(folder), today)
        if gone:
            paths = [retention.item_path(folder, i) for i in gone]
            out.append(PrivacyItem(scope=SCOPE_RETAINED_EXPIRED, label=LABELS[SCOPE_RETAINED_EXPIRED],
                                   files=len(gone), bytes=_size(paths)))
    return out


# ---- 삭제 -----------------------------------------------------------------------------

def check_confirm(confirm: str) -> None:
    if " ".join((confirm or "").split()) != CONFIRM_PHRASE:
        raise PurgeConfirmError(f"확인 문구가 다릅니다. '{CONFIRM_PHRASE}'를 그대로 입력하세요")


def normalize_scopes(scopes: list[str]) -> list[str]:
    """실행 순서로 정리한다. 명단(private/roster)·names.json을 지우면 이름 사전이 사라져 글 문서의 이름을 다시는
    찾을 수 없으므로, 그 둘을 지울 때는 글 문서 되돌리기(outputs:names)를 늘 먼저 함께 한다."""
    bad = [s for s in scopes if s not in ALL_SCOPES and s not in EXTRA_SCOPES]
    if bad:
        raise UnknownScope("알 수 없는 삭제 범위입니다: " + ", ".join(sorted(set(bad))))
    want = set(scopes)
    if want & {SCOPE_ROSTER, SCOPE_NAMES}:
        want.add(SCOPE_DOCS)
    return [s for s in [*ALL_SCOPES, *EXTRA_SCOPES] if s in want]


def _remove(path: Path) -> int:
    """파일·폴더를 실제로 지운다(휴지통 아님). 지운 파일 수."""
    n = len(_files(path))
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()
    return n


def _clear_roster_fields(folder: Path, fields: tuple[str, ...], now: datetime) -> dict[str, int]:
    """명단에서 칸만 비운다(열 단위 파기, 3-1-42 제12조③1호). 한 번에 쓰고 revision을 하나 올려 열린 화면은
    409로 다시 읽게 한다. 필드별 비운 값 개수를 돌려준다."""
    counts = {f: 0 for f in fields}
    roster = _read_roster(folder)
    if roster is None or not fields:
        return counts
    for a in roster.attendees:
        for f in fields:
            if getattr(a, f):
                setattr(a, f, "")
                counts[f] += 1
        # 지운 칸의 '마지막으로 가져온 파일 값' HMAC도 지운다(값에서 나온 것)
        for sv in a.source_values.values():
            for f in fields:
                sv.pop(f, None)
    # 묘비의 (성명·전화)·(성명·이메일) HMAC도 연락처에서 나온 값이다. salt가 같은 폴더에 남아 이름을 알면
    # 전화 공간(10^8)을 대입해 지운 번호를 되살릴 수 있으므로 연락처를 지울 때 함께 지운다(출처 행 키는 남긴다)
    stones = 0
    if set(fields) & set(CONTACT_FIELDS):
        for t in roster.removed:
            if t.key_hashes:
                t.key_hashes = []
                stones += 1
    if not any(counts.values()) and not stones:
        return counts
    roster.revision += 1
    roster.updated_at = now
    atomic_write_text(roster_path(folder), roster.model_dump_json(indent=2) + "\n")
    return counts


def _waitlist_raw(folder: Path) -> dict | None:
    data = _read_json(waitlist_path(folder))
    return data if isinstance(data, dict) and isinstance(data.get("entries"), list) else None


def _waitlist_values(folder: Path) -> list[dict]:
    data = _waitlist_raw(folder)
    if data is None:
        return []
    return [e["values"] for e in data["entries"] if isinstance(e, dict) and isinstance(e.get("values"), dict)]


def _clear_waitlist_fields(folder: Path, fields: tuple[str, ...]) -> dict[str, int]:
    """대기자 값(private/roster/waitlist.json, 5단계 질문 20)에서도 같은 칸을 지운다. 명단 밖이라 명단 칸만 비우면
    대기자의 전화·이메일·차량번호가 남고, [명단으로 올리기]가 그 값을 다시 명단에 쓴다."""
    counts = {f: 0 for f in fields}
    data = _waitlist_raw(folder)
    if data is None or not fields:
        return counts
    for e in data["entries"]:
        vals = e.get("values") if isinstance(e, dict) else None
        if not isinstance(vals, dict):
            continue
        for f in fields:
            if vals.get(f):
                counts[f] += 1
            vals.pop(f, None)
    if any(counts.values()):
        atomic_write_text(waitlist_path(folder), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return counts


@dataclass
class PurgeOutcome:
    record: DeletionRecord
    scopes: list[str]
    counts: dict[str, int] = field(default_factory=dict)


def purge(folder: Path, scopes: list[str], *, department: str = "", now: datetime | None = None) -> PurgeOutcome:
    """고른 범위를 지우고 삭제 기록 한 줄을 쓴다. 잠금은 부르는 쪽(api)이 쥔다.

    counts는 scope별 '지운 파일 수 + 비운 칸 수'(값 없음). outputs:names는 다시 쓴·지운 파일 수.
    """
    folder = Path(folder)
    now = now or now_kst()
    order = normalize_scopes(scopes)
    counts: dict[str, int] = {}
    done: list[str] = []
    current: str | None = None
    record: DeletionRecord | None = None
    # 차량번호·연락처 칸은 한 번에 비운다(revision 한 번, 원자적 쓰기라 실패해도 반쯤 지워지지 않는다). 순서상 그
    # 범위에 닿았을 때 비운다 — 앞 범위(outputs:names)가 실패하면 칸도 손대지 않아 삭제 기록과 실제가 맞는다
    fields = (CAR_FIELDS if SCOPE_CAR in order else ()) + (CONTACT_FIELDS if SCOPE_CONTACT in order else ())
    cleared: dict[str, int] = {}
    if SCOPE_ROSTER in order:
        # 7단계 P-8(docs/stage7-design.md 2-3): 명단을 지우기 전에 비개인 출석 집계를 지금 명단으로 남긴다 —
        # 결과보고·만족도 응답률·회고가 삭제 뒤에도 출석 수를 잇게(수만, private/ 밖)
        from app.roster import counts as attendance_counts
        attendance_counts.refresh(folder, now)
    try:
        for scope in order:
            current = scope
            if scope in CONTACT_SCOPES and fields and not cleared:
                try:
                    cleared = _clear_roster_fields(folder, fields, now)
                except Exception:
                    current = None      # 원자적 쓰기라 손대지 않았다 — 이 범위는 기록하지 않는다
                    raise
                for f, n in _clear_waitlist_fields(folder, fields).items():
                    cleared[f] = cleared.get(f, 0) + n
            _purge_one(folder, scope, cleared, counts, now)
            done.append(scope)
        current = None
    finally:
        # 범위마다 예외가 나도 지운 범위까지 기록한다(docs/stage5-design.md 2-9). 실패한 범위는 일부만 지워졌을 수
        # 있으므로 incomplete에 적는다. 아무것도 손대기 전에 실패했으면 쓰지 않는다
        if done or current is not None:
            record = DeletionRecord(at=now, scopes=done, counts=counts, kept=retention.kept_summary(folder),
                                    by_department=department, incomplete=[current] if current else [])
            append_record(folder, record)
    if record is None:   # 지울 범위가 없었다
        record = DeletionRecord(at=now, scopes=[], by_department=department)
    return PurgeOutcome(record=record, scopes=order, counts=counts)


def _purge_one(folder: Path, scope: str, cleared: dict[str, int], counts: dict[str, int], now: datetime) -> None:
    """범위 하나를 지운다. counts에 '지운 파일 수 + 비운 칸 수'를 적는다."""
    if scope == SCOPE_DOCS:
        res = redact.apply(folder)
        counts[scope] = res.rewritten + res.deleted
    elif scope == SCOPE_CAR:
        counts[scope] = sum(cleared.get(f, 0) for f in CAR_FIELDS) + _remove(parking_dir(folder))
    elif scope == SCOPE_CONTACT:
        counts[scope] = sum(cleared.get(f, 0) for f in CONTACT_FIELDS) + _remove(_notice_outputs(folder))
    elif scope == SCOPE_OUTPUTS:
        counts[scope] = _remove(_private_outputs(folder))
    elif scope == SCOPE_SEATING:
        counts[scope] = _remove(seating_path(folder))
    elif scope == SCOPE_NAMES:
        counts[scope] = _remove(private_dir(folder) / NAMES_FILE)
    elif scope == SCOPE_ROSTER:
        counts[scope] = _remove(roster_dir(folder))
    elif scope == SCOPE_ESIGN:
        counts[scope] = _remove(esign_dir(folder))
    elif scope == SCOPE_SURVEY:
        counts[scope] = _remove(survey_dir(folder))
    elif scope == SCOPE_RETRO:
        counts[scope] = _remove(retro_private_dir(folder))
    elif scope == SCOPE_OTHER:
        counts[scope] = sum(_remove(p) for p in _other_paths(folder))
    elif scope == SCOPE_RETAINED_EXPIRED:
        counts[scope] = retention.remove_expired(folder, now.date())
    elif scope == SCOPE_PHOTOS:
        counts[scope] = _remove(photos_dir(folder))


def record_remote(folder: Path, counts: dict[str, int], remaining: dict[str, int], *,
                  trigger: str = "manual", department: str = "", now: datetime | None = None) -> DeletionRecord:
    """구글 쪽(웹 앱) 원본 삭제 기록 한 줄(remote:webapp). 로컬 purge()와 섞지 않는다(2-9).

    counts·remaining은 종류(apply·sign·survey)별 지운 건수·남은 건수. 값(이름·접수 번호)은 남기지 않는다.
    trigger: confirm(가져오기 확정 직후)·expired(웹 앱 기한 만료 기록을 받아 옮김)·manual(사람이 [구글 쪽 모두 지우기]).
    """
    rec = DeletionRecord(at=now or now_kst(), scopes=[SCOPE_REMOTE], counts=dict(counts), remaining=dict(remaining),
                         remote_trigger=trigger, by_department=department)
    append_record(Path(folder), rec)
    return rec


def is_full(scopes: list[str]) -> bool:
    return set(ALL_SCOPES) <= set(scopes)


def contact_done(scopes: list[str]) -> bool:
    return set(CONTACT_SCOPES) <= set(scopes)


# ---- 삭제 기록 --------------------------------------------------------------------------

def append_record(folder: Path, record: DeletionRecord) -> None:
    path = deletions_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(record.model_dump_json() + "\n")
        f.flush()


def read_records(folder: Path) -> list[DeletionRecord]:
    """삭제 기록(최근 것이 앞). 읽지 못하는 줄은 건너뛴다."""
    try:
        lines = deletions_path(folder).read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return []
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            out.append(DeletionRecord.model_validate_json(line))
        except (ValueError, ValidationError):
            continue
    return list(reversed(out))


def private_leftovers(folder: Path) -> list[str]:
    """private/ 안에 남은 것(retained/ 제외) — 전체 삭제 확인·시험용. 이름 대신 상대 경로."""
    base = private_dir(folder)
    if not base.is_dir():
        return []
    keep = retained_dir(folder)
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*")
                  if p.is_file() and not p.is_relative_to(keep))


__all__ = [
    "ALL_SCOPES", "EXTRA_SCOPES", "SCOPE_RETAINED_EXPIRED", "SCOPE_ESIGN", "SCOPE_SURVEY", "SCOPE_REMOTE",
    "record_remote", "CONTACT_SCOPES", "CONFIRM_PHRASE", "LABELS", "PRIVATE_DIR", "PurgeConfirmError", "UnknownScope",
    "items", "purge", "read_records", "check_confirm", "normalize_scopes", "private_leftovers", "is_full",
    "contact_done",
]
