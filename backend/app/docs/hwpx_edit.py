"""문서 편집본(HWPX) — 화면의 한글 편집기(rhwp)에서 고친 최종본(docs/decisions.md 42, docs/hwpx-edit-design.md).

AI 초안은 지금처럼 document.md(MD)다. 사람이 화면 편집기에서 고쳐 저장하면 그 HWPX가 '편집본'이 되고,
내려받기(HWPX·PDF)는 편집본을 그대로 쓴다. 사실 검사는 저장할 때 편집본을 kordoc으로 MD로 다시 읽어 돌린다.

파일(outputs/<모듈>/ 아래):
- edited.hwpx   편집본
- edited.md     편집본을 MD로 다시 읽은 것(검사·평문용 사본, 사람이 고치지 않는다)
- edited.json   EditedState(해시·어느 초안에서 시작했는지·저장 시각)
- edited_old/   [AI 초안으로 다시 시작]으로 치운 예전 편집본(지우지 않고 보관)
- editor_cache/ 초안 MD에서 만든 편집 시작용 HWPX(초안 해시 + 생성 옵션별, 최근 몇 개만)

편집본은 main part에만 있다(결과보고 요약·기안 본문은 지금처럼 MD).
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import threading
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

from app.docs import store as ds

EDITED_HWPX = "edited.hwpx"
EDITED_MD = "edited.md"
EDITED_STATE = "edited.json"
EDITED_OLD_DIR = "edited_old"
EDITOR_CACHE_DIR = "editor_cache"
CACHE_KEEP = 4
MAX_HWPX_BYTES = 40 * 1024 * 1024     # 사진이 든 결과보고도 넉넉히. 넘으면 413


class EditedState(BaseModel):
    sha256: str                     # edited.hwpx 해시
    from_md_sha256: str | None      # 편집을 시작한(또는 [편집본 계속 쓰기]로 맞춘) 초안 MD 해시
    md_sha256: str                  # edited.md(다시 읽은 MD) 해시
    saved_at: datetime
    size: int = 0


class EditedView(BaseModel):
    """DocView.edited — 화면이 편집본 상태를 그린다."""
    sha256: str
    from_md_sha256: str | None
    saved_at: datetime
    # 초안(document.md)이 편집을 시작한 뒤 바뀌었다(새로 만들기·채택·표 다시 채우기·MD 고치기)
    draft_changed: bool
    markdown: str                   # 편집본을 MD로 다시 읽은 글(검사 위치 찾기·[읽은 글 보기])


class HwpxInvalid(ValueError):
    """올린 파일이 HWPX가 아니거나 너무 큼."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


@dataclass
class EditedDoc:
    state: EditedState
    hwpx: Path
    markdown: str


_locks: dict[tuple[str, str], threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(folder: Path, module_id: str) -> threading.Lock:
    key = (str(Path(folder).resolve()), module_id)
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _dir(folder: Path, module_id: str) -> Path:
    return ds.artifact_dir(folder, module_id)


def edited_path(folder: Path, module_id: str) -> Path:
    return _dir(folder, module_id) / EDITED_HWPX


def read_state(folder: Path, module_id: str) -> EditedState | None:
    p = _dir(folder, module_id) / EDITED_STATE
    if not p.is_file() or not edited_path(folder, module_id).is_file():
        return None
    try:
        return EditedState.model_validate_json(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def edited_sha(folder: Path, module_id: str) -> str | None:
    """편집본(edited.hwpx) 해시 — edited.json만 읽는다. 편집본이 없으면 None."""
    st = read_state(folder, module_id)
    return st.sha256 if st is not None else None


def _read_md(folder: Path, module_id: str) -> str:
    try:
        return (_dir(folder, module_id) / EDITED_MD).read_text(encoding="utf-8")
    except OSError:
        return ""


def read_edited(folder: Path, module_id: str) -> EditedDoc | None:
    """편집본 상태와 다시 읽은 글. 저장과 겹쳐 서로 다른 판을 섞어 읽지 않게 잠금 안에서 함께 읽는다.
    hwpx는 경로만 준다 — 내보내기처럼 바이트를 나중에 쓰는 곳은 snapshot_edited를 쓴다."""
    with _lock(folder, module_id):
        st = read_state(folder, module_id)
        if st is None:
            return None
        md = _read_md(folder, module_id)
    return EditedDoc(state=st, hwpx=edited_path(folder, module_id), markdown=md)


def snapshot_edited(folder: Path, module_id: str, dst_dir: Path) -> EditedDoc | None:
    """편집본을 한 판으로 고정한다: 잠금 안에서 상태·다시 읽은 글·HWPX 바이트를 함께 읽어
    dst_dir/edited.hwpx에 사본을 쓴다. 돌려준 EditedDoc.hwpx는 그 사본이다(내보내기 도중 저장·되돌리기와
    겹쳐도 기록 해시·평문·HWPX가 같은 판). 편집본이 없으면 None."""
    with _lock(folder, module_id):
        st = read_state(folder, module_id)
        if st is None:
            return None
        try:
            data = edited_path(folder, module_id).read_bytes()
        except OSError:
            return None
        md = _read_md(folder, module_id)
    if ds.sha256_bytes(data) != st.sha256:
        # 저장은 잠금 안에서 hwpx·md·json을 함께 쓰므로 여기 오면 바깥에서 파일을 바꾼 것이다
        raise ds.DocConflict("편집본 파일이 기록과 다릅니다 — 편집 화면에서 다시 저장해 주세요")
    dst = Path(dst_dir) / EDITED_HWPX
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return EditedDoc(state=st, hwpx=dst, markdown=md)


def edited_view(folder: Path, module_id: str, part: str = ds.MAIN) -> EditedView | None:
    if part != ds.MAIN:
        return None
    ed = read_edited(folder, module_id)
    if ed is None:
        return None
    draft = ds.current_sha(folder, module_id, ds.MAIN)
    return EditedView(sha256=ed.state.sha256, from_md_sha256=ed.state.from_md_sha256,
                      saved_at=ed.state.saved_at,
                      draft_changed=draft is not None and draft != ed.state.from_md_sha256,
                      markdown=ed.markdown)


def check_hwpx(data: bytes) -> None:
    """HWPX(zip, mimetype=application/hwp+zip, Contents/section0.xml)인지 본다. 아니면 HwpxInvalid."""
    if len(data) > MAX_HWPX_BYTES:
        raise HwpxInvalid(f"파일이 너무 큽니다({len(data) // (1024 * 1024)}MB) — "
                          f"{MAX_HWPX_BYTES // (1024 * 1024)}MB까지 저장할 수 있습니다", status=413)
    if not data.startswith(b"PK"):
        raise HwpxInvalid("한글(HWPX) 파일이 아닙니다 — 편집기에서 다시 저장해 주세요")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            if any(n.startswith("/") or ".." in n.split("/") for n in names):
                raise HwpxInvalid("파일 안 경로가 올바르지 않습니다")
            mime = z.read("mimetype").decode("ascii", "replace").strip() if "mimetype" in names else ""
            if mime != "application/hwp+zip" or not any(n.startswith("Contents/section") for n in names):
                raise HwpxInvalid("한글(HWPX) 파일이 아닙니다 — 편집기에서 다시 저장해 주세요")
    except zipfile.BadZipFile as e:
        raise HwpxInvalid("파일이 깨져 열 수 없습니다 — 편집기에서 다시 저장해 주세요") from e


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def save_edited(folder: Path, module_id: str, data: bytes, *, base_sha256: str | None,
                from_md_sha256: str | None, markdown: str) -> EditedState:
    """편집본 저장. base_sha256은 화면이 연 편집본 해시(처음 저장이면 None) — 다르면 DocConflict.

    markdown은 호출자가 data를 kordoc으로 다시 읽은 글이다(읽기는 느려 잠금 밖에서 한다)."""
    check_hwpx(data)
    with _lock(folder, module_id):
        cur = read_state(folder, module_id)
        cur_sha = cur.sha256 if cur else None
        if (base_sha256 or None) != cur_sha:
            raise ds.DocConflict("다른 곳에서 편집본이 바뀌었습니다 — 다시 불러온 뒤 저장하세요")
        sha = ds.sha256_bytes(data)
        st = EditedState(sha256=sha, from_md_sha256=from_md_sha256, md_sha256=ds.sha256_text(markdown),
                         saved_at=datetime.now(timezone.utc), size=len(data))
        d = _dir(folder, module_id)
        _atomic_write(d / EDITED_HWPX, data)
        _atomic_write(d / EDITED_MD, markdown.encode("utf-8"))
        _atomic_write(d / EDITED_STATE, st.model_dump_json(indent=2).encode("utf-8"))
        return st


def keep_edited(folder: Path, module_id: str, base_sha256: str | None) -> EditedState:
    """[편집본 계속 쓰기]: 초안이 바뀌었다는 알림을 끈다(편집을 시작한 초안 해시를 지금 초안으로 맞춤)."""
    with _lock(folder, module_id):
        cur = read_state(folder, module_id)
        if cur is None:
            raise ds.DocNotFound("편집본이 없습니다")
        if base_sha256 and base_sha256 != cur.sha256:
            raise ds.DocConflict("다른 곳에서 편집본이 바뀌었습니다 — 다시 불러오세요")
        st = cur.model_copy(update={"from_md_sha256": ds.current_sha(folder, module_id, ds.MAIN)})
        _atomic_write(_dir(folder, module_id) / EDITED_STATE, st.model_dump_json(indent=2).encode("utf-8"))
        return st


def discard_edited(folder: Path, module_id: str, base_sha256: str | None) -> Path | None:
    """[AI 초안으로 다시 시작]: 편집본을 edited_old/로 치운다(지우지 않음). 치운 파일 경로."""
    with _lock(folder, module_id):
        cur = read_state(folder, module_id)
        if cur is None:
            return None
        if base_sha256 and base_sha256 != cur.sha256:
            raise ds.DocConflict("다른 곳에서 편집본이 바뀌었습니다 — 다시 불러오세요")
        d = _dir(folder, module_id)
        old = d / EDITED_OLD_DIR
        old.mkdir(parents=True, exist_ok=True)
        stamp = cur.saved_at.strftime("%Y%m%d-%H%M%S")
        dst = old / f"edited_{stamp}_{cur.sha256[:8]}.hwpx"
        os.replace(d / EDITED_HWPX, dst)
        for name in (EDITED_MD, EDITED_STATE):
            (d / name).unlink(missing_ok=True)
        return dst


# ---- 편집 시작용 HWPX(초안 MD → HWPX) 캐시 ------------------------------------------

def cache_dir(folder: Path, module_id: str) -> Path:
    return _dir(folder, module_id) / EDITOR_CACHE_DIR


def draft_cache_key(md_sha: str, *parts: str) -> str:
    """편집 시작용 HWPX 캐시 키 — 초안 해시와, 만든 HWPX를 바꾸는 값(묶음 해시·두문·글꼴·합계 행·견본 파일
    해시·사진 지문 등)을 함께 해시한다. 하나라도 바뀌면 새로 만든다."""
    h = hashlib.sha256(md_sha.encode("utf-8"))
    for p in parts:
        h.update(b"\0")
        h.update(p.encode("utf-8"))
    return h.hexdigest()


def files_fingerprint(d: Path | None) -> str:
    """폴더 안 파일(이름·크기·수정 시각) 지문 — 결과보고 사진을 바꾸면 달라진다. 폴더가 없으면 ''."""
    if d is None or not Path(d).is_dir():
        return ""
    rows = []
    for p in sorted(Path(d).iterdir()):
        try:
            if p.is_file():
                st = p.stat()
                rows.append(f"{p.name}:{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            continue
    return "\n".join(rows)


def cached_draft(folder: Path, module_id: str, key: str) -> Path | None:
    """key는 draft_cache_key(초안 해시 + 생성 옵션)."""
    p = cache_dir(folder, module_id) / f"draft_{key[:16]}.hwpx"
    return p if p.is_file() else None


_FLOATING_TABLE = re.compile(r'<hp:pos treatAsChar="0"(?P<rest>[^>]*?\bvertRelTo="PARA")')


def inline_floating_tables(data: bytes) -> tuple[bytes, int]:
    """문단에 붙어 떠 있는 표(글자처럼 취급 아님, 위아래 배치)를 '글자처럼 취급'으로 바꾼다.

    kordoc이 만드는 자료 표는 떠 있는 표(treatAsChar=0, vertRelTo=PARA)인데, 화면 편집기(rhwp 0.9.1)는
    그 뒤 문단을 표 아래로 밀지 못해 다음 제목이 표 위에 겹쳐 그려진다. 글자처럼 취급하면 한글과 편집기
    모두 표를 본문 흐름에 넣어 같은 자리에 그린다. (바꾼 바이트, 바꾼 표 수)"""
    src = zipfile.ZipFile(io.BytesIO(data))
    out_buf = io.BytesIO()
    changed = 0
    with src, zipfile.ZipFile(out_buf, "w") as out:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename.startswith("Contents/section") and info.filename.endswith(".xml"):
                text, n = _FLOATING_TABLE.subn(r'<hp:pos treatAsChar="1"\g<rest>', body.decode("utf-8"))
                if n:
                    changed += n
                    body = text.encode("utf-8")
            # mimetype은 압축하지 않고 맨 앞에 둔다(HWPX·OCF 규칙) — 원래 순서·압축 방식을 그대로 따른다
            out.writestr(info, body, compress_type=info.compress_type)
    return (out_buf.getvalue(), changed) if changed else (data, 0)


def store_draft(folder: Path, module_id: str, key: str, src: Path) -> Path:
    """초안 MD에서 만든 HWPX를 편집 시작용으로 보관한다(떠 있는 표는 글자처럼 취급으로 바꿈).
    key는 draft_cache_key(초안 해시 + 생성 옵션)."""
    d = cache_dir(folder, module_id)
    d.mkdir(parents=True, exist_ok=True)
    dst = d / f"draft_{key[:16]}.hwpx"
    data, _ = inline_floating_tables(src.read_bytes())
    _atomic_write(dst, data)
    olds = sorted((p for p in d.glob("draft_*.hwpx") if p != dst), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in olds[CACHE_KEEP - 1:]:
        p.unlink(missing_ok=True)
    return dst

