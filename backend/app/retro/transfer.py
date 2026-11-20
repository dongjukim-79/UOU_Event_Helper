"""확정 회고 넘기기 — `.uouretro.json` 내보내기·가져오기(docs/stage7-design.md 3-2-6, 질문 29).

다음 회차는 다른 담당자(다른 PC)가 맡는 일이 흔하다. 확정 회고를 파일로 내보내 넘기고, 받는 쪽은 [파일에서 가져오기]로
설정 폴더 `retro_library/`에 둔다. 공유 폴더(NAS 등)를 Settings.retro_library_paths로 더하면 그 폴더의
`*.uouretro.json`도 후보에 뜬다.

- 파일에 넣는 것: 행사 종류·제목·장소 이름·날짜, 항목(잘된 점·아쉬운 점·다음에 바꿀 점 — 상세(원인 추정·조치)·근거 id는 비움),
  장소·업체 메모. **사실 카드·붙여 넣은 의견·아쉬운 점 상세는 넣지 않는다.**
- 내보낼 때 이름 검사(S6·S7)를 지금 이름 사전으로 다시 한다(오류면 내보내지 않음).
- 가져올 때는 형식(RetroExport)·크기·연락처 형태를 검사한다(받는 PC에는 출처 행사의 명단이 없어 사전 검사는 못 한다).
- 가져온 회고의 id는 `lib:<파일 내용 해시 앞 16자>` — 어디에 있든(설정 폴더·공유 폴더) 같은 파일은 같은 id다.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from app.contracts import RetroExport, RetroFactLine, RetroItem, RetroRecord
from app.events.schema import Event
from app.events.store import atomic_write_text
from app.retro import checks as ck
from app.retro import store as rs

LIBRARY_DIR = "retro_library"
SUFFIX = ".uouretro.json"
MAX_BYTES = 512 * 1024
MAX_FILES_PER_DIR = 200
LIB_PREFIX = "lib:"


@dataclass
class SourceRetro:
    """후보·출처 회고 한 건(같은 PC 행사의 확정 회고 또는 가져온 파일)."""
    id: str                         # 행사 id 또는 'lib:<해시>'
    source: str                     # 'event' | 'library'
    title: str
    kind: str
    venue: str
    date: date
    items: list[RetroItem]
    venue_notes: list[dict] = field(default_factory=list)
    vendor_notes: list[dict] = field(default_factory=list)
    facts: list[RetroFactLine] = field(default_factory=list)   # 같은 PC 행사만(오프셋 제안 3-2-7)
    path: Path | None = None


def library_dir(config_dir: Path) -> Path:
    return Path(config_dir) / LIBRARY_DIR


def file_name(lib_id: str) -> str:
    return lib_id.removeprefix(LIB_PREFIX) + SUFFIX


def lib_id_of(raw: bytes) -> str:
    return LIB_PREFIX + hashlib.sha256(raw).hexdigest()[:16]


# ---- 내보내기 -------------------------------------------------------------------------

def build_export(event: Event, rec: RetroRecord, names: Iterable[str]) -> RetroExport:
    if rec.state != "확정":
        raise rs.RetroError("확정한 회고만 내보낼 수 있습니다. 먼저 회고를 확정하세요.", status=409, code="invalid_state")
    items = [it.model_copy(update={"detail": None, "sources": []}) for it in rec.items]
    findings = rs.record_findings(items, rec.venue_notes, rec.vendor_notes, names)
    bad = ck.errors(findings)
    if bad:
        raise rs.RetroError("회고에 이름·연락처가 있어 내보내지 않았습니다. " + " ".join(f.message for f in bad),
                            findings=findings)
    return RetroExport(kind=event.kind, title=event.title, venue=event.venue.name, date=event.start_date,
                       items=items, venue_notes=list(rec.venue_notes), vendor_notes=list(rec.vendor_notes))


def dump(exp: RetroExport) -> str:
    return exp.model_dump_json(by_alias=True, indent=2) + "\n"


def export_filename(exp: RetroExport) -> str:
    return f"retro_{exp.date.isoformat()}{SUFFIX}"


# ---- 가져오기 -------------------------------------------------------------------------

def parse_file(raw: bytes) -> RetroExport:
    if len(raw) > MAX_BYTES:
        raise rs.RetroError(f"회고 파일이 너무 큽니다({MAX_BYTES // 1024}KB까지).")
    try:
        exp = RetroExport.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise rs.RetroError("회고 파일(.uouretro.json) 형식이 아닙니다.") from e
    items, venue, vendor = rs.normalize(exp.items, exp.venue_notes, exp.vendor_notes)
    items = [it.model_copy(update={"detail": None, "sources": []}) for it in items]
    return exp.model_copy(update={"items": items, "venue_notes": venue, "vendor_notes": vendor,
                                  "title": ck.norm(exp.title)[:200], "kind": ck.norm(exp.kind)[:40],
                                  "venue": ck.norm(exp.venue)[:rs.VENUE_MAX]})


def file_findings(exp: RetroExport) -> list:
    """가져올 회고 파일 검사 — 항목·장소 메모·업체 메모·행사 제목·장소·종류 칸의 연락처 형태(가져오기·공유 폴더 공통)."""
    findings = rs.record_findings(exp.items, exp.venue_notes, exp.vendor_notes, names=())
    findings += ck.text_findings(exp.title, (), "행사 제목")
    findings += ck.text_findings(exp.venue, (), "장소")
    findings += ck.text_findings(exp.kind, (), "행사 종류")
    return findings


def import_file(raw: bytes, config_dir: Path) -> SourceRetro:
    """검사 뒤 설정 폴더 retro_library/에 둔다. 같은 파일을 다시 가져오면 같은 id(덮어쓰기)."""
    exp = parse_file(raw)
    findings = file_findings(exp)
    bad = ck.errors(findings)
    if bad:
        raise rs.RetroError("가져올 회고에 연락처 형태가 있어 가져오지 않았습니다. " + " ".join(f.message for f in bad),
                            findings=findings)
    text = dump(exp)
    lid = lib_id_of(text.encode("utf-8"))
    path = library_dir(config_dir) / file_name(lid)
    atomic_write_text(path, text)
    return _from_export(lid, exp, path)


def _from_export(lid: str, exp: RetroExport, path: Path | None) -> SourceRetro:
    return SourceRetro(id=lid, source="library", title=exp.title, kind=exp.kind, venue=exp.venue, date=exp.date,
                       items=list(exp.items), venue_notes=list(exp.venue_notes), vendor_notes=list(exp.vendor_notes),
                       path=path)


def _scan_dir(d: Path) -> list[Path]:
    try:
        if not d.is_dir():
            return []
        files = sorted(p for p in d.iterdir() if p.name.endswith(SUFFIX) and p.is_file())
    except OSError:
        return []
    return files[:MAX_FILES_PER_DIR]


def library_sources(config_dir: Path | None, shared_paths: Iterable[str] = ()) -> list[SourceRetro]:
    """설정 폴더 retro_library/ + 공유 폴더의 회고 파일. 읽지 못하는 파일은 조용히 뺀다(후보 목록일 뿐)."""
    dirs: list[Path] = []
    if config_dir is not None:
        dirs.append(library_dir(config_dir))
    dirs += [Path(p).expanduser() for p in shared_paths if p and str(p).strip()]
    out: dict[str, SourceRetro] = {}
    for d in dirs:
        for f in _scan_dir(d):
            try:
                raw = f.read_bytes()
                exp = parse_file(raw)
            except (OSError, rs.RetroError):
                continue
            if ck.errors(file_findings(exp)):      # 가져오기에서 막히는 파일(연락처 형태)은 공유 폴더에서도 후보가 아니다
                continue
            lid = lib_id_of(dump(exp).encode("utf-8"))
            out.setdefault(lid, _from_export(lid, exp, f))
    return list(out.values())
