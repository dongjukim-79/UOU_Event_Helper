"""private/ 밖 글 문서의 이름 되돌리기(docs/stage3-design.md 2-9, 질문 2 (a)).

2단계 글 문서는 코드가 이름을 끼우거나 가린 이름을 되살린 뒤 outputs/<모듈>/에 저장한다. 행사 뒤 삭제 때
명단(private/roster/roster.json)·private/names.json에 있는 이름 문자열을 찾아 표식으로 바꿔 다시 쓴다.

- 표식: names.json 내빈 → 〔내빈:n〕, 사회자 → 〔사회자〕, 명단에서 guest_no가 있는 사람 → 〔내빈:n〕, 그 밖 → 〔이름〕.
- 찾는 규칙은 privacy.name_match.name_pattern이다: 한글 이름은 글자 사이 선택적 공백('가 상 육')도 찾는다.
- outputs/ 아래 글(.md·.txt·.csv·.html·.svg·.xml)은 이름만 바꿔 다시 쓰고, .json은 문자열 값만 바꿔 다시 쓴다.
- exports/(HWPX·PDF·평문)는 고치지 않고 **이름이 든 것을 지운다**. 판정: 그 내보내기의 원천 원고
  (ExportRecord.from_sha256)에 이름이 있었거나, 원천을 모르면 같은 모듈 글에 이름이 있었거나, 파일을 열어
  (글·HWPX 안 XML) 이름이 보이면 지운다. PDF 안 글자는 열어 보지 않는다.
- 화면 편집기 편집본(outputs/<모듈>/edited.hwpx, docs/hwpx-edit-design.md)도 HWPX라 고쳐 쓸 수 없으므로 지운다:
  편집본 안이나 그 다시 읽은 글(edited.md)에 이름이 있으면 edited.hwpx·edited.md·edited.json을 함께 지운다.
  그러면 편집본이 없어지고 문서는 이름을 표식으로 바꾼 초안(document.md)으로 돌아간다(다음 내보내기도 초안).
  보관된 예전 편집본(edited_old/*.hwpx)은 이름이 보이면 지우고, 편집 시작용 사본(editor_cache/*.hwpx)은 초안에서
  다시 만들 수 있으므로 그 모듈에 이름이 있었으면 검사 결과와 관계없이 지운다.

**2단계 사용자 수정본 보호와의 관계**: 사용자 수정 여부는 sha(document.md) ≠ meta.generated_sha256으로 판정하고
(docs/store.py 머리말), 생성 기록·사용자판 기록도 원고 해시를 들고 있다. 원고를 다시 쓰면 해시가 바뀌므로,
다시 쓴 모든 글 파일의 (옛 해시 → 새 해시) 표를 만들어 meta.json·generations/*.json 안 64자 해시 값을 같은 표로
바꾼다. 바꾸기는 같은 글에 같은 결과를 내므로 '생성본 그대로'였던 원고는 다시 쓴 뒤에도 생성본과 같고(직접 고침
아님), 고친 원고는 여전히 다르다. 검사 결과(checked_sha256)도 같은 표로 따라가고, findings의 발췌는 이름을
바꾼다. 읽을 때 해시(base_sha256)를 들고 있던 화면은 409 doc_conflict로 다시 불러오게 된다(덮어쓰기 방지).
지운 내보내기 파일은 meta.exports·files 목록에서도 뺀다.

한계(확인 화면에 적는다): 명단·names.json에 없는 이름(사람이 직접 쳐 넣은 이름)은 찾지 못한다. event.json·
schedule.json 메모는 outputs/ 밖이라 대상이 아니다.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.events.store import atomic_write_text
from app.privacy.name_match import name_pattern
from app.privacy import roster_dir, roster_path

OUTPUTS_DIR = "outputs"
EXPORTS_DIR = "exports"
NAMES_REL = ("private", "names.json")

TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".html", ".htm", ".svg", ".xml", ".yaml", ".yml"}
JSON_EXT = {".json", ".jsonl"}
ZIP_EXT = {".hwpx", ".docx", ".xlsx", ".pptx", ".zip"}

REMOVED_NAMES_FILE = "removed_names.json"   # private/roster/ 안 — 명단에서 지운 사람 중 글 문서에 이름이 남은 사람

MARK_NAME = "〔이름〕"
MARK_MC = "〔사회자〕"
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_HANGUL_CORE = re.compile(r"[가-힣]{2,}")


def guest_mark(no: int) -> str:
    return f"〔내빈:{no}〕"


def _norm(name: str) -> str | None:
    """사전·일치 공통 열쇠. 한글 이름은 공백을 뺀 형, 그 밖은 앞뒤 공백만 뺀 원형."""
    n = (name or "").strip()
    if len(n) < 2:
        return None
    core = re.sub(r"\s+", "", n)
    if _HANGUL_CORE.fullmatch(core):
        return core
    return n


@dataclass
class NameBook:
    """이름 → 표식. 값(이름)은 메모리에만 있고 어디에도 쓰지 않는다."""
    marks: dict[str, str] = field(default_factory=dict)
    roster_read: bool = False        # 명단을 읽었는지(없으면 False — 화면 한계 문구)
    names_read: bool = False

    def add(self, name: str, mark: str) -> None:
        key = _norm(name)
        if key is not None and key not in self.marks:
            self.marks[key] = mark

    @property
    def pattern(self) -> re.Pattern[str] | None:
        return name_pattern(self.marks.keys())

    def mark_for(self, matched: str) -> str:
        key = _norm(matched)
        if key is not None and key in self.marks:
            return self.marks[key]
        return self.marks.get(matched, MARK_NAME)


def load_names(folder: Path) -> NameBook:
    """private/names.json과 명단에서 이름 사전을 만든다. 깨진 파일은 읽을 수 있는 만큼만 읽는다
    (모델 검증 없이 JSON으로) — 삭제 직전이라 한 칸이 틀려도 이름을 놓치지 않게."""
    book = NameBook()
    names = _read_json(Path(folder).joinpath(*NAMES_REL))
    if isinstance(names, dict):
        book.names_read = True
        guests = names.get("guests") or {}
        if isinstance(guests, dict):
            for no, nm in sorted(guests.items(), key=lambda kv: _int(kv[0])):
                if isinstance(nm, str):
                    book.add(nm, guest_mark(_int(no)))
        if isinstance(names.get("mc"), str):
            book.add(names["mc"], MARK_MC)
        for nm in names.get("mask") or []:
            if isinstance(nm, str):
                book.add(nm, MARK_NAME)
    removed = _read_json(removed_names_path(folder))
    if isinstance(removed, list):
        for nm in removed:
            if isinstance(nm, str):
                book.add(nm, MARK_NAME)
    roster = _read_json(roster_path(folder))
    if isinstance(roster, dict):
        book.roster_read = True
        people = [a for a in roster.get("attendees") or [] if isinstance(a, dict)]
        # 내빈 번호가 있는 사람을 먼저(동명이인이면 번호 표식이 이긴다)
        people.sort(key=lambda a: (a.get("guest_no") is None, _int(a.get("guest_no") or 0)))
        for a in people:
            no = a.get("guest_no")
            mark = guest_mark(_int(no)) if isinstance(no, int) else MARK_NAME
            for key in ("name", "name_en"):
                if isinstance(a.get(key), str):
                    book.add(a[key], mark)
    return book


def removed_names_path(folder: Path) -> Path:
    return roster_dir(Path(folder)) / REMOVED_NAMES_FILE


def names_in_outputs(folder: Path, names: list[str]) -> list[str]:
    """names 가운데 outputs/ 아래 글(내보낸 글 파일 포함)에 실제로 보이는 이름(정규화 형). 아무것도 바꾸지 않는다."""
    book = NameBook()
    for nm in names:
        book.add(nm, MARK_NAME)
    pat = book.pattern
    outputs = Path(folder) / OUTPUTS_DIR
    if pat is None or not outputs.is_dir():
        return []
    found: set[str] = set()
    for p in outputs.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() in ZIP_EXT:
            # 화면 편집기 편집본(edited.hwpx 등) 안 글도 본다 — 고쳐 쓸 수 없어 나중 삭제에서 지울 근거가 된다
            try:
                with zipfile.ZipFile(p) as z:
                    for info in z.infolist():
                        if info.is_dir() or info.file_size > 50 * 1024 * 1024:
                            continue
                        if not info.filename.lower().endswith((".xml", ".txt", ".hpf", ".html", ".md")):
                            continue
                        raw = z.read(info).decode("utf-8", errors="ignore")
                        for t in (raw, re.sub(r"<[^>]+>", "", raw)):
                            for m in pat.finditer(t):
                                key = _norm(m.group(0))
                                if key is not None:
                                    found.add(key)
            except (zipfile.BadZipFile, OSError, ValueError):
                pass
            continue
        if p.suffix.lower() not in TEXT_EXT | JSON_EXT:
            continue
        try:
            text = p.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if p.suffix.lower() in JSON_EXT:
            try:
                text = json.dumps(json.loads(text), ensure_ascii=False)     # \uXXXX로 적힌 이름도
            except ValueError:
                pass
        for m in pat.finditer(text):
            key = _norm(m.group(0))
            if key is not None:
                found.add(key)
    return sorted(found)


def remember_removed(folder: Path, names: list[str]) -> int:
    """[명단에서 지우기]로 빠진 사람 이름 가운데 글 문서에 남은 것만 private/roster/removed_names.json에 더한다.

    묘비에는 값이 없어 지운 사람의 이름은 나중 삭제(outputs:names)에서 찾을 수 없다. 글 문서에 이미 이름이 들어간
    사람만, 명단과 같은 폴더(private/roster — 명단 삭제 때 함께 지워짐)에 이름만 둔다. 더한 이름 수."""
    hits = names_in_outputs(folder, [n for n in names if n])
    if not hits:
        return 0
    path = removed_names_path(folder)
    cur = _read_json(path)
    keep = [x for x in cur if isinstance(x, str)] if isinstance(cur, list) else []
    new = [n for n in hits if n not in keep]
    if new:
        atomic_write_text(path, json.dumps(keep + new, ensure_ascii=False, indent=2) + "\n")
    return len(new)


def _int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError, UnicodeDecodeError):
        return None


# ---- 바꾸기 ----------------------------------------------------------------------------

def replace_names(text: str, book: NameBook, pattern: re.Pattern[str] | None = None) -> tuple[str, int]:
    pat = pattern if pattern is not None else book.pattern
    if pat is None or not text:
        return text, 0
    n = 0

    def sub(m: re.Match[str]) -> str:
        nonlocal n
        n += 1
        return book.mark_for(m.group(0))

    return pat.sub(sub, text), n


# json에서 이름을 찾지 않는 구조 칸(파일 경로·id·종류 값). 짧은 영문 이름이 경로 조각과 겹쳐 meta가
# 깨지는 일을 막는다. 열쇠(key)도 바꾸지 않는다 — 계약 모델의 열쇠에는 이름이 없다.
_STRUCT_KEYS = {"file", "files", "current_file", "id", "module_id", "format", "role", "bundle_id", "kind", "level",
                "provider_id", "model", "latest_generation", "dismissed_generations", "kordoc_version"}


def _walk(value: Any, fn, key: str | None = None) -> Any:
    if isinstance(value, str):
        return value if key in _STRUCT_KEYS else fn(value)
    if isinstance(value, list):
        return [_walk(v, fn, key) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v, fn, k if isinstance(k, str) else None) for k, v in value.items()}
    return value


# ---- 계획 -------------------------------------------------------------------------------

@dataclass
class FilePlan:
    path: Path
    kind: str                        # 'text' | 'json' | 'export'
    hits: int = 0                    # 이름 개수(값 없음)
    new_bytes: bytes | None = None   # text만: 다시 쓸 내용


@dataclass
class RedactPlan:
    rewrite: list[FilePlan] = field(default_factory=list)       # 다시 쓸 글·json
    delete: list[FilePlan] = field(default_factory=list)        # 지울 내보내기
    names_found: int = 0
    unscanned: int = 0                                          # 열어 보지 않은 내보내기(PDF 등)
    modules: set[str] = field(default_factory=set)

    @property
    def files(self) -> int:
        return len(self.rewrite) + len(self.delete)

    @property
    def bytes(self) -> int:
        total = 0
        for p in [*self.rewrite, *self.delete]:
            try:
                total += p.path.stat().st_size
            except OSError:
                pass
        return total


def _sha(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _module_of(outputs: Path, path: Path) -> str:
    rel = path.relative_to(outputs)
    return rel.parts[0] if len(rel.parts) > 1 else ""


def _in_exports(outputs: Path, path: Path) -> bool:
    return EXPORTS_DIR in path.relative_to(outputs).parts[1:-1]


def _zip_hits(data: bytes, pat: re.Pattern[str]) -> int | None:
    """HWPX·DOCX 같은 zip 안 XML·글에서 이름 수. zip이 아니면 None(열어 보지 못함)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            n = 0
            for info in z.infolist():
                if info.is_dir() or info.file_size > 50 * 1024 * 1024:
                    continue
                if not info.filename.lower().endswith((".xml", ".txt", ".hpf", ".html", ".md")):
                    continue
                text = z.read(info).decode("utf-8", errors="ignore")
                # XML 태그 사이에 쪼개진 글자도 잡으려고 태그를 지운 형도 본다
                n += len(pat.findall(text)) + len(pat.findall(re.sub(r"<[^>]+>", "", text)))
            return n
    except (zipfile.BadZipFile, OSError, ValueError):
        return None


def _edited_names() -> tuple[str, str, str, str, str]:
    # docs.hwpx_edit가 docs.store를 부르므로 늦게 부른다(이름만 쓴다)
    from app.docs import hwpx_edit as he
    return he.EDITED_HWPX, he.EDITED_MD, he.EDITED_STATE, he.EDITED_OLD_DIR, he.EDITOR_CACHE_DIR


def _edited_kind(outputs: Path, path: Path) -> str | None:
    """exports/ 밖 zip 파일이 편집본 쪽 파일인지. 'edited'(outputs/<모듈>/edited.hwpx) · 'old'(edited_old/ 아래)
    · 'cache'(editor_cache/ 아래) · None(그 밖)."""
    hwpx, _md, _st, old_dir, cache_dir = _edited_names()
    rel = path.relative_to(outputs).parts
    if len(rel) == 2 and rel[1] == hwpx:
        return "edited"
    if len(rel) >= 3 and rel[1] == old_dir:
        return "old"
    if len(rel) >= 3 and rel[1] == cache_dir:
        return "cache"
    return None


def plan(folder: Path, book: NameBook | None = None) -> RedactPlan:
    """outputs/ 아래에서 다시 쓸 파일과 지울 내보내기를 고른다(아무것도 바꾸지 않음)."""
    book = book if book is not None else load_names(folder)
    out = RedactPlan()
    outputs = Path(folder) / OUTPUTS_DIR
    pat = book.pattern
    if pat is None or not outputs.is_dir():
        return out
    files = sorted(p for p in outputs.rglob("*") if p.is_file() and not p.name.endswith((".tmp", ".part")))
    named_sha: dict[str, set[str]] = {}       # 모듈 → 이름이 든 글의 옛 해시
    clean_sha: dict[str, set[str]] = {}
    exports: list[Path] = []
    edited_zips: list[Path] = []              # exports/ 밖 편집본·보관본·편집 시작용 사본(HWPX)
    edited_md_named: set[str] = set()         # 편집본을 다시 읽은 글(edited.md)에 이름이 있던 모듈
    _hwpx_name, edited_md_name, _st, _old, _cache = _edited_names()
    for p in files:
        if _in_exports(outputs, p):
            exports.append(p)
            continue
        ext = p.suffix.lower()
        if ext in ZIP_EXT:
            if _edited_kind(outputs, p) is not None:
                edited_zips.append(p)
            continue
        if ext not in TEXT_EXT and ext not in JSON_EXT:
            continue
        try:
            data = p.read_bytes()
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        mod = _module_of(outputs, p)
        if ext in JSON_EXT:
            hits = _json_hits(text, pat)
            if hits:
                out.rewrite.append(FilePlan(p, "json", hits))
                out.names_found += hits
                out.modules.add(mod)
            continue
        new, hits = replace_names(text, book, pat)
        if hits:
            out.rewrite.append(FilePlan(p, "text", hits, new.encode("utf-8")))
            out.names_found += hits
            out.modules.add(mod)
            named_sha.setdefault(mod, set()).add(_sha(data))
            if mod and p.parent == outputs / mod and p.name == edited_md_name:
                edited_md_named.add(mod)
        else:
            clean_sha.setdefault(mod, set()).add(_sha(data))
    _plan_edited(outputs, pat, edited_zips, edited_md_named, named_sha, out)
    # 내보내기: 원천 원고 해시 → 이름 여부
    sources = _export_sources(outputs)
    for p in exports:
        mod = _module_of(outputs, p)
        hits = 0
        scanned = True
        ext = p.suffix.lower()
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if ext in TEXT_EXT or ext in JSON_EXT:
            hits = len(pat.findall(data.decode("utf-8", errors="ignore")))
        elif ext in ZIP_EXT:
            z = _zip_hits(data, pat)
            scanned = z is not None
            hits = z or 0
        else:
            scanned = False
        src = sources.get(p.resolve())
        if src is not None and src in named_sha.get(mod, set()):
            from_named = True
        elif src is not None and src in clean_sha.get(mod, set()):
            from_named = False
        else:
            from_named = mod in named_sha        # 원천을 모르면 같은 모듈 글에 이름이 있었는지로
        if not scanned:
            out.unscanned += 1
        if hits or from_named:
            out.delete.append(FilePlan(p, "export", hits))
            out.names_found += hits
            out.modules.add(mod)
    return out


def _plan_edited(outputs: Path, pat: re.Pattern[str], zips: list[Path], md_named: set[str],
                 named_sha: dict[str, set[str]], out: RedactPlan) -> None:
    """편집본 쪽 HWPX를 계획에 넣는다(HWPX 안 글은 고쳐 쓸 수 없으므로 지운다).

    - edited.hwpx: 안에 이름이 보이거나, 다시 읽은 글(edited.md)에 이름이 있었거나, 열어 보지 못했는데 그 모듈
      글에 이름이 있었으면 지운다. 지울 때는 같은 폴더 edited.md·edited.json도 함께 지운다(다시 쓰기 대상에서
      빼고) — 편집본 상태가 없어져 문서는 이름을 바꾼 초안으로 돌아간다.
    - edited_old/*.hwpx: 이름이 보이거나, 열어 보지 못했는데 그 모듈 글에 이름이 있었으면 지운다.
    - editor_cache/*.hwpx: 초안에서 다시 만드는 사본이다. 이름이 보이거나 그 모듈 글에 이름이 있었으면 지운다.
    """
    _hwpx, md_name, state_name, _old, _cache = _edited_names()
    drop_with_edited: set[Path] = set()
    for p in zips:
        mod = _module_of(outputs, p)
        kind = _edited_kind(outputs, p)
        try:
            z = _zip_hits(p.read_bytes(), pat)
        except OSError:
            continue
        if z is None:
            out.unscanned += 1
        hits = z or 0
        module_named = mod in named_sha
        if kind == "edited":
            remove = bool(hits) or mod in md_named or (z is None and module_named)
        elif kind == "old":
            remove = bool(hits) or (z is None and module_named)
        else:   # cache
            remove = bool(hits) or module_named
        if not remove:
            continue
        out.delete.append(FilePlan(p, "export", hits))
        out.names_found += hits
        out.modules.add(mod)
        if kind == "edited":
            for name in (md_name, state_name):
                sib = p.parent / name
                if sib.is_file():
                    drop_with_edited.add(sib)
    if drop_with_edited:
        out.rewrite = [fp for fp in out.rewrite if fp.path not in drop_with_edited]
        listed = {fp.path for fp in out.delete}
        for sib in sorted(drop_with_edited):
            if sib not in listed:
                out.delete.append(FilePlan(sib, "edited", 0))


def _json_hits(text: str, pat: re.Pattern[str]) -> int:
    """json 안 문자열 값의 이름 수(\\uXXXX로 적힌 이름도). JSON이 아니면 글로 센다."""
    try:
        data = json.loads(text)
    except ValueError:
        return len(pat.findall(text))
    n = 0

    def count(s: str) -> str:
        nonlocal n
        n += len(pat.findall(s))
        return s

    _walk(data, count)
    return max(n, len(pat.findall(text)))


def _export_sources(outputs: Path) -> dict[Path, str]:
    """내보낸 파일 → 원천 원고 해시(meta.exports[].from_sha256)."""
    out: dict[Path, str] = {}
    for meta_path in outputs.glob("*/meta.json"):
        meta = _read_json(meta_path)
        if not isinstance(meta, dict):
            continue
        for rec in meta.get("exports") or []:
            if not isinstance(rec, dict) or not isinstance(rec.get("file"), str):
                continue
            for base in (meta_path.parent, meta_path.parent / EXPORTS_DIR):
                out[(base / rec["file"]).resolve()] = str(rec.get("from_sha256") or "")
    return out


# ---- 실행 -------------------------------------------------------------------------------

@dataclass
class RedactResult:
    rewritten: int = 0
    deleted: int = 0
    names: int = 0


def apply(folder: Path, book: NameBook | None = None, rp: RedactPlan | None = None) -> RedactResult:
    """계획대로 다시 쓰고 지운다. 잠금은 부르는 쪽(purge)이 쥔다."""
    book = book if book is not None else load_names(folder)
    rp = rp if rp is not None else plan(folder, book)
    res = RedactResult(names=rp.names_found)
    if not rp.files:
        return res
    pat = book.pattern
    outputs = Path(folder) / OUTPUTS_DIR
    # 1) 글 파일을 다시 쓰고 (옛 해시 → 새 해시) 표를 만든다
    remap: dict[str, str] = {}
    for fp in rp.rewrite:
        if fp.kind != "text" or fp.new_bytes is None:
            continue
        old = fp.path.read_bytes()
        remap[_sha(old)] = _sha(fp.new_bytes)
        atomic_write_text(fp.path, fp.new_bytes.decode("utf-8"))
        res.rewritten += 1
    # 2) 내보내기를 지운다
    deleted: dict[str, set[str]] = {}          # 모듈 → 지운 파일의 모듈 폴더 기준 상대 경로·이름
    for fp in rp.delete:
        mod = _module_of(outputs, fp.path)
        names = {fp.path.name}
        if mod:
            names.add(fp.path.relative_to(outputs / mod).as_posix())          # 'exports/x.pdf'
            exp = outputs / mod / EXPORTS_DIR
            if fp.path.is_relative_to(exp):
                names.add(fp.path.relative_to(exp).as_posix())                 # 'x.pdf'
        try:
            fp.path.unlink()
        except FileNotFoundError:
            pass
        deleted.setdefault(mod, set()).update(names)
        res.deleted += 1
        _prune_empty(fp.path.parent, stop=outputs)
    # 3) json: 이름을 바꾸고 해시를 따라 바꾸고 지운 내보내기 기록을 뺀다. 이름이 없던 meta.json도
    #    해시·내보내기 기록이 바뀌면 다시 쓴다
    json_targets = {fp.path for fp in rp.rewrite if fp.kind == "json"}
    for mod in {*rp.modules, *deleted.keys()}:
        base = outputs / mod if mod else outputs
        if base.is_dir():
            json_targets.update(p for p in base.rglob("*.json") if p.is_file() and not _in_exports(outputs, p))
    for p in sorted(json_targets):
        _rewrite_json(p, book, pat, remap, deleted.get(_module_of(outputs, p), set()))
    res.rewritten = len(rp.rewrite)          # 이름이 든 글·json 수(해시만 따라 바꾼 meta는 세지 않음)
    return res


def _rewrite_json(path: Path, book: NameBook, pat, remap: dict[str, str], gone: set[str]) -> None:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    try:
        data = json.loads(raw)
    except ValueError:
        # JSON이 아니면 글처럼 이름만 바꾼다
        new, n = replace_names(raw, book, pat)
        if n:
            atomic_write_text(path, new)
        return

    def fix(s: str) -> str:
        if _SHA_RE.match(s) and s in remap:
            return remap[s]
        new, _ = replace_names(s, book, pat)
        return new

    new_data = _walk(data, fix)
    if gone and isinstance(new_data, dict):
        if isinstance(new_data.get("exports"), list):
            new_data["exports"] = [r for r in new_data["exports"]
                                   if not (isinstance(r, dict) and str(r.get("file", "")) in gone)]
        if isinstance(new_data.get("files"), list):
            new_data["files"] = [f for f in new_data["files"] if not (isinstance(f, str) and f in gone)]
    if new_data != data:
        atomic_write_text(path, json.dumps(new_data, ensure_ascii=False, indent=2) + "\n")


def _prune_empty(d: Path, stop: Path) -> None:
    """지운 뒤 빈 하위 폴더(exports/<stem>_pages 등)를 치운다. exports/ 자체와 그 위는 남긴다."""
    while d != stop and d.name != EXPORTS_DIR and d.is_dir():
        try:
            d.rmdir()
        except OSError:
            return
        d = d.parent


def remaining_hits(folder: Path, book: NameBook) -> int:
    """outputs/ 아래 글(텍스트로 읽히는 파일)과 HWPX 같은 zip 안 글에 남은 이름 수 — 삭제 뒤 확인·시험용."""
    pat = book.pattern
    outputs = Path(folder) / OUTPUTS_DIR
    if pat is None or not outputs.is_dir():
        return 0
    n = 0
    for p in outputs.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() in ZIP_EXT:
            try:
                n += _zip_hits(p.read_bytes(), pat) or 0     # 편집본(edited.hwpx)·보관본·내보낸 HWPX
            except OSError:
                pass
            continue
        try:
            text = p.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        n += _json_hits(text, pat) if p.suffix.lower() == ".json" else len(pat.findall(text))
    return n
