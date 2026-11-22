"""참고 자료 — 행사 폴더 `references/`(docs/event-import-design.md 4장).

- `references/index.json`(ReferenceIndex) + `<ref_id>.md`. 원본 파일은 저장하지 않는다.
- 저장할 때 주민번호·카드번호 꼴은 `[가림]`으로 바꾼다(저장 위생 — 전화·메일은 문의처라 둔다).
- `for_prompt`: 2단계 문서 초안·재작성 요청에 넣을 글(use_in_drafts만, 이 모듈과 종류가 맞는 것만, 합계 12,000자·한 건 6,000자).
  파일이 없거나 깨졌으면 빈 목록(오류를 내지 않는다).
"""
from __future__ import annotations

import secrets
import string
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.contracts import ReferenceDoc, ReferenceIndex
from app.importer import limits
from app.privacy.patterns import CARD_RE, RRN_BARE_RE, RRN_RE
from app.prompting.template import read_prompt, sanitize_value

DIR = "references"
INDEX = "index.json"
MASK = "[가림]"
CUT_NOTE = "\n\n(뒤는 줄였습니다)"
PROMPT_TOTAL = 12_000
PROMPT_EACH = 6_000
HEAD_PROMPT = "common/references.md"
# 문서 모듈 → 참고로 고를 문서 종류(앞일수록 먼저). budget_table(코드가 만드는 문서)은 넣지 않는다
MODULE_KINDS: dict[str, tuple[str, ...]] = {
    "plan": ("plan", "budget"), "budget_table": (), "coop_letter": ("coop_letter", "plan"),
    "venue": ("venue", "plan"), "scenario": ("scenario", "plan"), "press": ("press", "plan"),
    "notice": ("notice", "plan"),
}
_ID_CHARS = string.ascii_lowercase + string.digits
_lock = threading.Lock()


class RefNotFound(KeyError):
    pass


@dataclass(frozen=True)
class ReferenceText:
    name: str
    text: str


def ref_dir(folder: Path) -> Path:
    return Path(folder) / DIR


def mask(text: str) -> str:
    for rx in (RRN_RE, RRN_BARE_RE, CARD_RE):
        text = rx.sub(MASK, text)
    return text


def read_index(folder: Path) -> ReferenceIndex:
    path = ref_dir(folder) / INDEX
    try:
        return ReferenceIndex.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ReferenceIndex()
    except (OSError, ValueError, ValidationError, UnicodeDecodeError):
        return ReferenceIndex()


def _write_index(folder: Path, idx: ReferenceIndex) -> None:
    from app.events.store import atomic_write_text
    atomic_write_text(ref_dir(folder) / INDEX, idx.model_dump_json(indent=2) + "\n")


def _new_id(taken: set[str]) -> str:
    while True:
        rid = "r_" + "".join(secrets.choice(_ID_CHARS) for _ in range(12))
        if rid not in taken:
            return rid


def save(folder: Path, items: list[tuple[str, str, str | None, str]], *, now: datetime) -> list[ReferenceDoc]:
    """items: (이름, 읽은 글, 문서 종류, origin 'import'|'prior_event'). 저장한 ReferenceDoc 목록."""
    from app.events.store import atomic_write_text
    d = ref_dir(folder)
    out: list[ReferenceDoc] = []
    with _lock:
        d.mkdir(parents=True, exist_ok=True)
        idx = read_index(folder)
        taken = {r.id for r in idx.items}
        for name, text, guess, origin in items:
            body = mask(text.strip())
            if len(body) > limits.REF_KEEP_CHARS:
                body = body[:limits.REF_KEEP_CHARS] + CUT_NOTE
            rid = _new_id(taken)
            taken.add(rid)
            atomic_write_text(d / f"{rid}.md", body + "\n")
            doc = ReferenceDoc(id=rid, name=name[:120], doc_guess=guess, chars=len(body), added_at=now,
                               origin=origin)
            idx.items.append(doc)
            out.append(doc)
        _write_index(folder, idx)
    return out


def list_refs(folder: Path) -> list[ReferenceDoc]:
    return list(read_index(folder).items)


def delete(folder: Path, ref_id: str) -> None:
    with _lock:
        idx = read_index(folder)
        keep = [r for r in idx.items if r.id != ref_id]
        if len(keep) == len(idx.items):
            raise RefNotFound(ref_id)
        (ref_dir(folder) / f"{ref_id}.md").unlink(missing_ok=True)
        _write_index(folder, ReferenceIndex(items=keep))


def for_prompt(folder: Path, module_id: str) -> list[ReferenceText]:
    try:
        idx = read_index(folder)
        kinds = MODULE_KINDS.get(module_id, ("other",))
        if not kinds or not idx.items:
            return []
        picked = [r for k in kinds for r in idx.items if r.use_in_drafts and (r.doc_guess or "other") == k]
        out: list[ReferenceText] = []
        left = PROMPT_TOTAL
        for r in picked:
            if left <= 0:
                break
            try:
                text = (ref_dir(folder) / f"{r.id}.md").read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError):
                continue
            text = text[:min(PROMPT_EACH, left)]
            if text:
                out.append(ReferenceText(name=r.name, text=text))
                left -= len(text)
        return out
    except Exception:   # noqa: BLE001 — 참고 자료 문제로 문서 생성이 멈추지 않게
        return []


def render_block(refs: list[ReferenceText]) -> str:
    """초안·재작성 요청 user 끝에 붙이는 참고 블록(머리 지침 + 건마다 감싸기)."""
    parts = [read_prompt(HEAD_PROMPT).strip()]
    for r in refs:
        parts.append(f"〔참고 자료: {sanitize_value(r.name)}〕\n{sanitize_value(r.text)}\n〔참고 자료 끝〕")
    return "\n\n".join(parts)
