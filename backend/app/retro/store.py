"""회고 저장소 — outputs/retro/retro.json(RetroRecord)과 붙여 넣은 의견(private/retro/pasted.json).

- 작성자는 한 명(행사 담당자)이다. 저장은 `revision` 비교(CAS) — 낡은 화면의 덮어쓰기는 409(질문 31).
  revision은 **사람이 쓴 내용**(항목·장소/업체 메모)이 바뀔 때만 오른다. AI 제안함·사실 카드 스냅샷을 쓰는 일은
  revision을 올리지 않는다(제안을 받는 동안 화면의 저장이 409로 막히지 않게).
- 저장(메모·확정 모두) 때 S6·S7 검사(checks.py). 오류가 하나라도 있으면 아무것도 쓰지 않는다.
- 확정(state='확정')된 회고만 결과보고·다음 행사가 읽는다(meta.py·carry.py). 확정 뒤 고쳐 저장해도 확정은 유지되고
  결과보고에는 '회고 바뀜'으로 보인다(확정본 해시가 바뀜).
- 붙여 넣은 의견은 AI로 보내지 않고 다음 행사·결과보고로도 넘기지 않는다. 확정 때 지우기가 기본이다(3-2-9).
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.contracts import Finding, RetroFactLine, RetroItem, RetroRecord, RetroSave, RetroSuggestion
from app.docs.store import artifact_lock
from app.events.schema import Event
from app.events.store import atomic_write_text
from app.privacy import retro_private_dir
from app.retro import MODULE
from app.retro import checks as ck

RETRO_DIR = ("outputs", "retro")
RECORD_FILE = "retro.json"
DOCUMENT_FILE = "document.md"
CARRY_FILE = "carry.json"
SUGGEST_FILE = "suggest.json"
PASTED_FILE = "pasted.json"

MAX_ITEMS = 200
MAX_NOTES = 50
NOTE_TEXT_MAX = 300
VENUE_MAX = 80
VENDOR_KIND_MAX = 20
PASTED_MAX = 50
PASTED_TEXT_MAX = 2000

SECTION_LABEL = {"good": "잘된 점", "bad": "아쉬운 점", "next": "다음에 바꿀 점"}
DETAIL_LABEL = {"situation": "상황(사실)", "cause": "원인(추정)", "action": "이번 조치", "prevention": "재발 방지"}


class RetroError(ValueError):
    """화면 문구. status는 API 상태 코드, findings는 검사 결과(값 없음)."""

    def __init__(self, message: str, *, status: int = 422, code: str = "invalid",
                 findings: list[Finding] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.findings = findings or []


# ---- 경로 ---------------------------------------------------------------------------

def retro_dir(folder: Path) -> Path:
    return Path(folder).joinpath(*RETRO_DIR)


def record_path(folder: Path) -> Path:
    return retro_dir(folder) / RECORD_FILE


def document_path(folder: Path) -> Path:
    return retro_dir(folder) / DOCUMENT_FILE


def carry_path(folder: Path) -> Path:
    return retro_dir(folder) / CARRY_FILE


def suggest_path(folder: Path) -> Path:
    return retro_dir(folder) / SUGGEST_FILE


def pasted_path(folder: Path) -> Path:
    return retro_private_dir(Path(folder)) / PASTED_FILE


# ---- 읽기·쓰기 ----------------------------------------------------------------------

def read_record(folder: Path) -> RetroRecord:
    """없으면 빈 기록(revision 0). 깨졌으면 RetroError(500)."""
    try:
        raw = record_path(folder).read_text(encoding="utf-8")
    except FileNotFoundError:
        return RetroRecord()
    except (OSError, UnicodeDecodeError) as e:
        raise RetroError("회고 파일(outputs/retro/retro.json)을 읽을 수 없습니다.", status=500) from e
    try:
        return RetroRecord.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise RetroError("회고 파일(outputs/retro/retro.json)이 손상됐습니다. 파일을 확인하세요.", status=500) from e


def exists(folder: Path) -> bool:
    return record_path(folder).is_file()


def write_record(folder: Path, rec: RetroRecord) -> None:
    atomic_write_text(record_path(folder), rec.model_dump_json(indent=2) + "\n")


def read_pasted(folder: Path) -> list[str]:
    try:
        data = json.loads(pasted_path(folder).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError):
        return []
    return [str(x) for x in data if isinstance(x, str)] if isinstance(data, list) else []


def clear_pasted(folder: Path) -> bool:
    try:
        pasted_path(folder).unlink()
        return True
    except FileNotFoundError:
        return False


# ---- 검사 ---------------------------------------------------------------------------

def names_for(event: Event, folder: Path, extra: Iterable[str] = ()) -> list[str]:
    """이름 사전 — 2단계 가림 사전(program.owner·공동 주관·내빈·사회자·mask) + 명단 이름 + extra(프로필 이름)."""
    from app.attendee.survey import summary_names
    return list(dict.fromkeys([*summary_names(event, folder), *(n for n in extra if n)]))


def _note_list(raw: list, key: str, key_max: int, what: str) -> list[dict]:
    if len(raw) > MAX_NOTES:
        raise RetroError(f"{what}는 {MAX_NOTES}개까지 적을 수 있습니다.")
    out: list[dict] = []
    for i, n in enumerate(raw, start=1):
        if not isinstance(n, dict) or set(n) - {key, "text"}:
            # 업체 메모에는 상호·담당자·연락처 칸이 없다(S7). 알 수 없는 칸은 받지 않는다
            raise RetroError(f"{what} {i}번째에 받지 않는 칸이 있습니다({key}·text만 적습니다).")
        k, t = ck.norm(str(n.get(key, "") or "")), ck.norm(str(n.get("text", "") or ""))
        if len(k) > key_max or len(t) > NOTE_TEXT_MAX:
            raise RetroError(f"{what} {i}번째가 너무 깁니다({key} {key_max}자·내용 {NOTE_TEXT_MAX}자까지).")
        if t:
            out.append({key: k, "text": t})
    return out


def normalize(items: list[RetroItem], venue_notes: list, vendor_notes: list
              ) -> tuple[list[RetroItem], list[dict], list[dict]]:
    if len(items) > MAX_ITEMS:
        raise RetroError(f"회고 항목은 {MAX_ITEMS}개까지 적을 수 있습니다.")
    seen: set[str] = set()
    clean: list[RetroItem] = []
    for it in items:
        if it.id in seen:
            raise RetroError("회고 항목 id가 겹칩니다. 화면을 새로고침하세요.")
        seen.add(it.id)
        text = ck.norm(it.text)
        if not text:
            continue
        detail = it.detail
        if detail is not None:
            detail = detail.model_copy(update={k: ck.norm(getattr(detail, k)) for k in DETAIL_LABEL})
            if not any(getattr(detail, k) for k in DETAIL_LABEL) or it.section != "bad":
                detail = None      # 상세는 '아쉬운 점'에만
        clean.append(it.model_copy(update={"text": text, "detail": detail,
                                           "sources": list(dict.fromkeys(s for s in it.sources if s))[:20]}))
    return (clean, _note_list(venue_notes, "venue", VENUE_MAX, "장소 메모"),
            _note_list(vendor_notes, "vendor_kind", VENDOR_KIND_MAX, "업체 메모"))


def record_findings(items: list[RetroItem], venue_notes: list[dict], vendor_notes: list[dict],
                    names: Iterable[str]) -> list[Finding]:
    names = list(names)
    out: list[Finding] = []
    count = {"good": 0, "bad": 0, "next": 0}
    for it in items:
        count[it.section] += 1
        where = f"{SECTION_LABEL[it.section]} {count[it.section]}번째"
        out += ck.text_findings(it.text, names, where)
        if it.detail is not None:
            for k, label in DETAIL_LABEL.items():
                out += ck.text_findings(getattr(it.detail, k), names, f"{where}의 {label}")
    for i, n in enumerate(venue_notes, start=1):
        out += ck.text_findings(n["venue"] + "\n" + n["text"], names, f"장소 메모 {i}번째")
    for i, n in enumerate(vendor_notes, start=1):
        out += ck.text_findings(n["vendor_kind"] + "\n" + n["text"], names, f"업체 메모 {i}번째")
    return out


def _raise_if_errors(findings: list[Finding], what: str) -> None:
    bad = ck.errors(findings)
    if bad:
        raise RetroError(f"{what}에 이름·연락처가 있어 저장하지 않았습니다. " + " ".join(f.message for f in bad),
                         findings=findings)


# ---- 저장·확정 ----------------------------------------------------------------------

def _drop_taken(suggestions: list[RetroSuggestion], items: list[RetroItem]) -> list[RetroSuggestion]:
    """[넣기]로 항목이 된 제안은 제안함에서 뺀다(같은 칸·같은 글의 ai 항목)."""
    taken = {(i.section, i.text) for i in items if i.origin == "ai"}
    return [s for s in suggestions if (s.section, ck.norm(s.text)) not in taken]


def save(event: Event, folder: Path, body: RetroSave, names: Iterable[str], *, now: datetime,
         facts: list[RetroFactLine] | None = None) -> tuple[RetroRecord, list[Finding]]:
    """사람 항목·메모 저장(CAS). 오류 검사가 있으면 RetroError(422, 아무것도 쓰지 않음)."""
    items, venue, vendor = normalize(body.items, body.venue_notes, body.vendor_notes)
    findings = record_findings(items, venue, vendor, names)
    _raise_if_errors(findings, "회고")
    with artifact_lock(event.id, MODULE):
        rec = read_record(folder)
        if body.base_revision != rec.revision:
            raise RetroError("다른 화면에서 회고가 먼저 저장됐습니다. 새로고침한 뒤 다시 고치세요.",
                             status=409, code="conflict")
        rec = rec.model_copy(update={
            "items": items, "venue_notes": venue, "vendor_notes": vendor,
            "suggestions": _drop_taken(rec.suggestions, items),
            "revision": rec.revision + 1, "updated_at": now,
        })
        write_record(folder, rec)
        write_document(event, folder, rec, facts if facts is not None else rec.facts)
    return rec, findings


def finalize(event: Event, folder: Path, names: Iterable[str], *, now: datetime, facts: list[RetroFactLine],
             base_revision: int | None = None, clear_pasted_opinions: bool = True) -> tuple[RetroRecord, list[Finding]]:
    """확정. 저장된 항목·메모를 같은 검사로 다시 보고(오류면 422), 사실 카드를 지금 값으로 남긴다.

    base_revision을 주면 CAS(다르면 409). 결과보고 화면의 [회고 지금 확정하고 쓰기]는 None으로 부를 수 있다.
    clear_pasted_opinions가 참이면(기본) 붙여 넣은 의견 원문(private/retro/pasted.json)을 지운다(3-2-9).
    """
    with artifact_lock(event.id, MODULE):
        rec = read_record(folder)
        if base_revision is not None and base_revision != rec.revision:
            raise RetroError("다른 화면에서 회고가 먼저 저장됐습니다. 새로고침한 뒤 다시 확정하세요.",
                             status=409, code="conflict")
        if not rec.items:
            raise RetroError("회고 항목이 없습니다. 잘된 점·아쉬운 점·다음에 바꿀 점을 하나 이상 적은 뒤 확정하세요.")
        findings = record_findings(rec.items, rec.venue_notes, rec.vendor_notes, names)
        _raise_if_errors(findings, "회고")
        rec = rec.model_copy(update={"state": "확정", "finalized_at": now, "facts": list(facts), "facts_at": now,
                                     "revision": rec.revision + 1, "updated_at": now})
        write_record(folder, rec)
        write_document(event, folder, rec, rec.facts)
        if clear_pasted_opinions:
            clear_pasted(folder)
    return rec, findings


def store_suggestions(event: Event, folder: Path, suggestions: list[RetroSuggestion], facts: list[RetroFactLine],
                      *, now: datetime) -> RetroRecord:
    """AI 제안함과 그때의 사실 카드를 쓴다. revision은 그대로(사람 내용이 아니다)."""
    with artifact_lock(event.id, MODULE):
        rec = read_record(folder)
        update: dict = {"suggestions": suggestions}
        if rec.state != "확정":          # 확정본의 사실 카드 스냅샷은 바꾸지 않는다
            update.update({"facts": list(facts), "facts_at": now})
        rec = rec.model_copy(update=update)
        write_record(folder, rec)
    return rec


def save_pasted(event: Event, folder: Path, texts: list[str], names: Iterable[str]) -> tuple[list[str], list[Finding]]:
    """붙여 넣은 의견 저장(private/retro/pasted.json). S6 검사 — 오류면 422(쓰지 않음)."""
    if len(texts) > PASTED_MAX:
        raise RetroError(f"붙여 넣은 의견은 {PASTED_MAX}개까지 둘 수 있습니다.")
    clean = [ck.norm(t) for t in texts]
    clean = [t for t in clean if t]
    if any(len(t) > PASTED_TEXT_MAX for t in clean):
        raise RetroError(f"붙여 넣은 의견 하나는 {PASTED_TEXT_MAX}자까지입니다.")
    names = list(names)
    findings: list[Finding] = []
    for i, t in enumerate(clean, start=1):
        findings += ck.text_findings(t, names, f"붙여 넣은 의견 {i}번째")
    _raise_if_errors(findings, "붙여 넣은 의견")
    with artifact_lock(event.id, MODULE):
        if clean:
            atomic_write_text(pasted_path(folder), json.dumps(clean, ensure_ascii=False, indent=2) + "\n")
        else:
            clear_pasted(folder)
    return clean, findings


# ---- 보기용 Markdown(코드가 그린다) --------------------------------------------------

def render_markdown(event: Event, rec: RetroRecord, facts: list[RetroFactLine]) -> str:
    """보기·내보내기용. 붙여 넣은 의견은 넣지 않는다. 사람 글은 글자 그대로(HTML 해석 없음 — S18은 화면 몫)."""
    lines = [f"# {event.title} 회고", "",
             f"- 상태: {rec.state}" + (f"(확정 {rec.finalized_at:%Y-%m-%d})" if rec.finalized_at else ""),
             f"- 행사일: {event.start_date.isoformat()}", f"- 장소: {event.venue.name or '—'}", ""]
    for sec in ("good", "bad", "next"):
        lines += [f"## {SECTION_LABEL[sec]}", ""]
        rows = [i for i in rec.items if i.section == sec]
        if not rows:
            lines += ["- (없음)", ""]
            continue
        for it in rows:
            tag = " (AI 제안을 넣음)" if it.origin == "ai" else ""
            lines.append(f"- [{it.area}] {it.text}{tag}")
            if it.detail is not None:
                for k, label in DETAIL_LABEL.items():
                    v = getattr(it.detail, k)
                    if v:
                        lines.append(f"  - {label}: {v}{' (추정)' if k == 'cause' and '추정' not in v else ''}")
        lines.append("")
    if rec.venue_notes:
        lines += ["## 장소 메모", ""] + [f"- {n['venue'] or '장소'}: {n['text']}" for n in rec.venue_notes] + [""]
    if rec.vendor_notes:
        lines += ["## 업체 메모(종류별)", ""] + [f"- {n['vendor_kind'] or '업체'}: {n['text']}"
                                                for n in rec.vendor_notes] + [""]
    if facts:
        lines += ["## 사실 카드(코드 계산)", ""] + [f"- {f.text}" for f in facts] + [""]
    return "\n".join(lines).rstrip() + "\n"


def write_document(event: Event, folder: Path, rec: RetroRecord, facts: list[RetroFactLine]) -> None:
    try:
        atomic_write_text(document_path(folder), render_markdown(event, rec, facts))
    except OSError:
        pass        # 보기용 파일이라 원본 저장을 막지 않는다
