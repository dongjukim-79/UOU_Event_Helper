"""보존(회계) — 지출 증빙으로 쓴 서명 스캔본만 private/retained/에 분리해 둔다(2-9, 질문 28).

- 보존 대상은 **서명 받은 스캔본**뿐이다. 앱이 출력한 미서명 PDF는 증빙이 아니라 일반 삭제 대상이다.
- 파일 이름은 원래 이름을 쓰지 않는다(사람 이름이 파일 이름에 들어가는 일이 있다). 확장자만 남긴다.
- 만료일은 사용자가 입력하는 결의(기록물 처리) 완결일에서 계산한다(state.retain_until). 완결일 입력은
  log/retention.json에 둔다(경로 → 완결일, 값 없음). 입력이 없으면 서명부 입력의 증빙 표시
  (outputs/signin_paper/inputs.json의 evidence.completed_on)를 기본값으로 읽는다.
- 근거: 교내 3-1-26 제29조①5호 나목, ② 기산일. 상위 법령은 후보(사학기관 재무·회계 규칙 제53조의2①)만 적는다 —
  제53조 열거에 '지출 증빙서류'가 명시되지 않아 해석 문제가 남는다(docs/stage5-design.md 2-9·질문 17, 11-1).
- 5단계: private/retained/esign/<page_id>/ 아래(증빙용 전자서명부 PDF·기록표·서명 PNG zip)는 kind '전자서명부'이고
  완결일 기본값은 전자서명 입력의 증빙 표시(outputs/esign/inputs.json의 evidence.completed_on)다. 첫 폴더로 가른다.
- 6단계(docs/stage6-design.md 2-7, 질문 28): 행사 폴더 최상위 receipts/의 영수증·증빙 원본도 회계 기록이다.
  kind '영수증·증빙', root 'receipts'. 개인정보 전체 삭제(purge ALL_SCOPES)에도, 만료 삭제(retained:expired)에도 들지
  않는다 — 완결일·만료일이 없고(None), **사람이 영수증 화면에서 지울 때까지** 남는다(receipts.delete_originals).
  2026-11-20: 결의 완결일은 서명부·전자서명 증빙 폼에 사람이 직접 넣는 값만 쓴다(다른 모듈에서 받아 오는 경로 없음).
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date, datetime
from pathlib import Path

from app.contracts import PRINT_INPUTS, EsignInputs, RetainedItem
from app.events.store import atomic_write_text, now_kst
from app.privacy import log_dir, retained_dir
from app.privacy.state import retain_until

SIGNIN_DIR = "signin"
ESIGN_DIR = "esign"                    # 5단계 전자서명부 보존(private/retained/esign/<page_id>/)
BASIS = ("지출 증빙(회계 기록) — 교내 3-1-26 제29조①5호 나목, "
         "상위 법령 후보 사학기관 재무·회계 규칙 제53조의2①(해석 확인 필요, 11-1)")
# 첫 폴더 → (RetainedItem.kind, 완결일 기본값을 읽는 모듈)
_KINDS: dict[str, tuple[str, str]] = {SIGNIN_DIR: ("서명부", "signin_paper"), ESIGN_DIR: ("전자서명부", "esign")}
INDEX_FILE = "retention.json"          # log/retention.json
ALLOWED_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".heic", ".webp"}
_EXT_RE = re.compile(r"^\.[a-z0-9]{1,5}$")


def _index_path(folder: Path) -> Path:
    return log_dir(folder) / INDEX_FILE


def _read_index(folder: Path) -> dict[str, date]:
    try:
        raw = json.loads(_index_path(folder).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeDecodeError):
        return {}   # 날짜만 든 보조 파일 — 깨졌으면 '완결일 입력 필요'로 돌아간다
    out: dict[str, date] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                out[str(k)] = date.fromisoformat(str(v))
            except ValueError:
                continue
    return out


def _write_index(folder: Path, index: dict[str, date]) -> None:
    data = {k: v.isoformat() for k, v in sorted(index.items())}
    atomic_write_text(_index_path(folder), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _evidence_completed_on(folder: Path, module_id: str = "signin_paper") -> date | None:
    """서명부(signin_paper)·전자서명(esign) 입력의 증빙 표시에 적힌 완결일. 읽지 못하면 None."""
    model = EsignInputs if module_id == "esign" else PRINT_INPUTS.get(module_id)
    path = Path(folder) / "outputs" / module_id / "inputs.json"
    if model is None:
        return None
    try:
        inputs = model.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:   # 없음·깨짐 — 보존 목록은 완결일 없이도 떠야 한다
        return None
    ev = getattr(inputs, "evidence", None)
    return getattr(ev, "completed_on", None) if ev is not None else None


def _files(folder: Path) -> list[Path]:
    base = retained_dir(folder)
    if not base.is_dir():
        return []
    return sorted(p for p in base.rglob("*") if p.is_file() and not p.name.startswith("."))


RECEIPTS_KIND = "영수증·증빙"
RECEIPTS_BASIS = ("지출 증빙 원본(회계 기록) — 사학기관 재무·회계 규칙 제53조의2①(5년), "
                  "교내 3-1-26 제29조①5호 나목·② 기산일(다음 학년도 3월 1일)")


def _receipt_files(folder: Path) -> list[Path]:
    from app.accounting import paths
    base = paths.receipts_dir(folder)
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.is_file() and not p.name.startswith("."))


def _receipt_items(folder: Path) -> list[RetainedItem]:
    """최상위 receipts/ 원본(6단계). 만료일 없음 — 사람이 지울 때까지 보존."""
    return [RetainedItem(path=p.name, kind=RECEIPTS_KIND, basis=RECEIPTS_BASIS, root="receipts")
            for p in _receipt_files(folder)]


def list_retained(folder: Path) -> list[RetainedItem]:
    base = retained_dir(folder)
    index = _read_index(folder)
    fallbacks: dict[str, date | None] = {}
    out: list[RetainedItem] = []
    for p in _files(folder):
        rel = p.relative_to(base).as_posix()
        top = rel.split("/", 1)[0] if "/" in rel else ""
        kind, module_id = _KINDS.get(top, ("서명부", ""))
        if module_id and module_id not in fallbacks:
            fallbacks[module_id] = _evidence_completed_on(folder, module_id)
        done = index.get(rel, fallbacks.get(module_id) if module_id else None)
        out.append(RetainedItem(path=rel, kind=kind, basis=BASIS, completed_on=done, retain_until=retain_until(done)))
    out.extend(_receipt_items(folder))
    return out


def item_path(folder: Path, item: RetainedItem) -> Path:
    """보존 항목의 실제 파일 위치(root 갈래)."""
    if item.root == "receipts":
        from app.accounting import paths
        return paths.receipts_dir(folder) / item.path
    return retained_dir(folder) / item.path


def resolve(folder: Path, rel: str) -> Path:
    """private/retained/ 안의 파일. 경로 탈출·없는 파일은 FileNotFoundError.
    receipts/ 원본은 여기로 찾지 않는다 — 완결일이 없고 사람이 영수증 화면에서 지운다(2-7)."""
    base = retained_dir(folder).resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base) or target == base or not target.is_file():
        raise FileNotFoundError(rel)
    return target


def set_completed_on(folder: Path, rel: str, completed_on: date | None) -> RetainedItem:
    """결의 완결일을 적는다(None이면 지움). 만료일은 그 날짜에서 계산한다."""
    target = resolve(folder, rel)
    rel = target.relative_to(retained_dir(folder).resolve()).as_posix()
    index = _read_index(folder)
    if completed_on is None:
        index.pop(rel, None)
    else:
        index[rel] = completed_on
    _write_index(folder, index)
    return next(i for i in list_retained(folder) if i.path == rel)


def safe_ext(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if not _EXT_RE.match(ext) or ext not in ALLOWED_EXT:
        raise ValueError("서명 스캔본은 PDF 또는 그림 파일(png·jpg·tif·heic·webp)만 받습니다")
    return ext


def store_signin_scan(folder: Path, filename: str, data: bytes, *, completed_on: date | None = None,
                      now: datetime | None = None) -> RetainedItem:
    """서명 받은 스캔본을 private/retained/signin/에 둔다(인쇄 갈래의 증빙 업로드가 부른다).

    원래 파일 이름은 버리고 'signin_<시각>_<임의>.<확장자>'로 저장한다. 미서명 출력 PDF를 넘기지 않는다.
    """
    ext = safe_ext(filename)
    when = now or now_kst()
    name = f"signin_{when.strftime('%Y%m%dT%H%M%S')}_{secrets.token_hex(3)}{ext}"
    target = retained_dir(folder) / SIGNIN_DIR / name
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    rel = f"{SIGNIN_DIR}/{name}"
    if completed_on is not None:
        index = _read_index(folder)
        index[rel] = completed_on
        _write_index(folder, index)
    return next(i for i in list_retained(folder) if i.path == rel)


def expired(items: list[RetainedItem], today: date) -> list[RetainedItem]:
    return [i for i in items if i.retain_until is not None and i.retain_until <= today]


def remove_expired(folder: Path, today: date) -> int:
    """보존 기간이 끝난 스캔본만 지우고 완결일 기록에서도 뺀다(실제 삭제). 지운 파일 수.
    완결일이 없어 만료일을 모르는 파일은 지우지 않는다."""
    gone = expired(list_retained(folder), today)
    if not gone:
        return 0
    index = _read_index(folder)
    n = 0
    for item in gone:
        if item.root == "receipts":
            continue   # 영수증·증빙 원본은 만료가 아니라 사람 확인으로 지운다(2-7)
        try:
            item_path(folder, item).unlink()
            n += 1
        except FileNotFoundError:
            pass
        if item.root == "retained":
            index.pop(item.path, None)
    _write_index(folder, index)
    return n


def kept_summary(folder: Path) -> list[str]:
    """삭제 기록(DeletionRecord.kept)에 남길 보존 요약 — 파일 이름 대신 폴더별 개수와 근거."""
    base = retained_dir(folder)
    counts: dict[str, int] = {}
    for p in _files(folder):
        top = p.relative_to(base).parts[0] if len(p.relative_to(base).parts) > 1 else "."
        counts[top] = counts.get(top, 0) + 1
    out = []
    for top, n in sorted(counts.items()):
        where = "private/retained/" + ("" if top == "." else top + "/")
        out.append(f"{where} 파일 {n}개 — {BASIS}")
    receipts = _receipt_files(folder)
    if receipts:   # 6단계: 최상위 receipts/는 전체 삭제에 들지 않는다(질문 28)
        out.append(f"receipts/ 파일 {len(receipts)}개 — {RECEIPTS_BASIS}")
    return out
