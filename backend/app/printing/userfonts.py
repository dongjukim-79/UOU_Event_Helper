"""사용자가 넣은 글꼴(앱 설정 폴더 fonts/) — 피드백 1.6(2026-11-22).

경로를 치는 대신 화면에서 글꼴 파일·폴더를 끌어다 놓으면 서버가 `<설정 폴더>/fonts/`에 복사한다.
- 받는 형식: .ttf·.otf·.ttc. 첫 4바이트(매직)에 더해 표 목록(table directory)과 name 표를 실제로 읽어
  가족 이름이 나와야 받는다(매직만 맞는 쓰레기 파일 거부, .ttc는 첫 글꼴). 최소 크기 `MIN_FONT_BYTES`,
  파일당 크기 상한 `MAX_FONT_BYTES`, 폴더 안 개수 상한 `MAX_FONTS`. 저장 이름은 UTF-8 `MAX_NAME_BYTES` 바이트 이하.
- 학교 서체(윤고딕 YDYGO135·155·165)는 파일 이름으로 알아본다. 이 폴더에 있으면 학교 서체 폴더로 쓴다
  (예전 설정 brand_font_dir가 있으면 그것이 먼저 — 옛 값 호환, api/brand.py `font_dir`).
- 쓰는 곳: 명패·서명부·홍보물 인쇄 글꼴 찾기(printing/fonts.py `resolve`), HWPX → PDF(exporter/pdf.py
  `svg_pages_html`이 이 폴더의 글꼴을 글꼴 파일 안의 가족 이름으로 @font-face 선언 — kordoc SVG가
  HWPX의 원래 글꼴 이름을 font-family 맨 앞에 적으므로 이름이 같으면 그 파일로 그린다).
- 가족 이름은 글꼴 파일의 name 표(ID 1·16, 모든 언어)를 직접 읽는다(새 의존성 없음 — fontTools 미설치).

설정 폴더는 create_app이 `set_config_dir`로 알려 준다(인쇄 코드는 Settings만 받으므로 모듈 전역으로 둔다).
알려 주지 않았으면(시험에서 앱 없이 부를 때) 사용자 글꼴은 없는 것으로 본다.
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

DIR_NAME = "fonts"
EXTS = (".ttf", ".otf", ".ttc")
MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf")
MAX_FONT_BYTES = 60 * 1024 * 1024     # 한컴 글꼴 묶음(.ttc)도 대개 30MB 안
MIN_FONT_BYTES = 96                   # 머리(12) + 표 목록 몇 줄 + name 표도 못 담는 크기는 글꼴이 아니다
MAX_NAME_BYTES = 200                  # 저장 이름(확장자 포함) — 파일 시스템 한도 255바이트 안, ' (2)' 붙일 여유
MAX_FONTS = 300
BRAND_FILES = {"YDYGO135.ttf": 400, "YDYGO155.ttf": 600, "YDYGO165.ttf": 700}

_CONFIG_DIR: Path | None = None


def set_config_dir(path: Path | None) -> None:
    global _CONFIG_DIR
    _CONFIG_DIR = Path(path) if path else None


def fonts_dir(config_dir: Path | None = None) -> Path | None:
    """`<설정 폴더>/fonts` (만들지 않는다). 설정 폴더를 모르면 None."""
    base = config_dir if config_dir is not None else _CONFIG_DIR
    return (base / DIR_NAME) if base is not None else None


class FontUploadError(ValueError):
    """화면에 그대로 보여 줄 쉬운 한국어 메시지."""


# ---- 글꼴 파일 읽기(name·OS/2 표) -------------------------------------------------------------

@dataclass
class FontMeta:
    families: list[str] = field(default_factory=list)   # 가족 이름(중복 없이, 한국어 이름 포함)
    weight: int = 400
    italic: bool = False


def _decode(platform: int, encoding: int, raw: bytes) -> str | None:
    try:
        if platform in (0, 3) or (platform == 2 and encoding == 1):
            return raw.decode("utf-16-be")
        if platform == 1:
            return raw.decode("mac_roman")
    except UnicodeDecodeError:
        return None
    return None


def _tables(data: bytes, base: int) -> dict[bytes, tuple[int, int]]:
    num = struct.unpack_from(">H", data, base + 4)[0]
    out: dict[bytes, tuple[int, int]] = {}
    for i in range(min(num, 64)):
        rec = base + 12 + i * 16
        tag = data[rec:rec + 4]
        off, length = struct.unpack_from(">II", data, rec + 8)
        out[tag] = (off, length)
    return out


def read_meta(data: bytes) -> FontMeta:
    """글꼴 바이트 → 가족 이름·굵기·기울임. 읽지 못하면 빈 FontMeta(오류를 내지 않는다).
    .ttc는 첫 글꼴만 본다."""
    meta = FontMeta()
    try:
        base = 0
        if data[:4] == b"ttcf":
            base = struct.unpack_from(">I", data, 12)[0]
        tables = _tables(data, base)
        if b"name" in tables:
            off, _ = tables[b"name"]
            _fmt, count, str_off = struct.unpack_from(">HHH", data, off)
            preferred: list[str] = []
            legacy: list[str] = []
            for i in range(min(count, 2000)):
                pid, eid, _lang, nid, ln, so = struct.unpack_from(">HHHHHH", data, off + 6 + i * 12)
                if nid not in (1, 16):
                    continue
                start = off + str_off + so
                name = _decode(pid, eid, data[start:start + ln])
                if not name:
                    continue
                name = name.replace("\x00", "").strip()
                if not name or len(name) > 120:
                    continue
                (preferred if nid == 16 else legacy).append(name)
            seen: set[str] = set()
            for n in preferred + legacy:
                if n not in seen:
                    seen.add(n)
                    meta.families.append(n)
        if b"OS/2" in tables:
            off, length = tables[b"OS/2"]
            if length >= 64:
                w = struct.unpack_from(">H", data, off + 4)[0]
                if 1 <= w <= 1000:
                    meta.weight = w
                fs_sel = struct.unpack_from(">H", data, off + 62)[0]
                meta.italic = bool(fs_sel & 1)
    except (struct.error, IndexError):
        return FontMeta()
    return meta


def is_font_bytes(head: bytes) -> bool:
    return head[:4] in MAGIC


BROKEN_MSG = "글꼴 파일이 아니거나 손상됐습니다"


def validate_font(data: bytes) -> FontMeta:
    """올린 글꼴을 엄격히 확인한다 — 표 목록이 파일 안에 있고, name 표를 읽어 가족 이름이 하나 이상 나와야 한다.
    .ttc는 첫 글꼴을 본다. 틀리면 FontUploadError(BROKEN_MSG)."""
    n = len(data)
    if n < MIN_FONT_BYTES or not is_font_bytes(data[:4]):
        raise FontUploadError(BROKEN_MSG)
    try:
        base = 0
        if data[:4] == b"ttcf":
            num_fonts = struct.unpack_from(">I", data, 8)[0]
            if not 1 <= num_fonts <= 10000:
                raise FontUploadError(BROKEN_MSG)
            base = struct.unpack_from(">I", data, 12)[0]
            if base + 12 > n or data[base:base + 4] not in MAGIC[:3]:
                raise FontUploadError(BROKEN_MSG)
        num = struct.unpack_from(">H", data, base + 4)[0]
        if not 1 <= num <= 64 or base + 12 + num * 16 > n:
            raise FontUploadError(BROKEN_MSG)
        tables: dict[bytes, tuple[int, int]] = {}
        for i in range(num):
            rec = base + 12 + i * 16
            tag = data[rec:rec + 4]
            off, length = struct.unpack_from(">II", data, rec + 8)
            if off + length > n:
                raise FontUploadError(BROKEN_MSG)
            tables[tag] = (off, length)
        if b"name" not in tables:
            raise FontUploadError(BROKEN_MSG)
        off, length = tables[b"name"]
        if length < 6:
            raise FontUploadError(BROKEN_MSG)
        _fmt, count, str_off = struct.unpack_from(">HHH", data, off)
        if count == 0 or 6 + count * 12 > length or str_off > length:
            raise FontUploadError(BROKEN_MSG)
    except struct.error as e:
        raise FontUploadError(BROKEN_MSG) from e
    meta = read_meta(data)
    if not meta.families:
        raise FontUploadError(BROKEN_MSG)
    return meta


def _cut_utf8(s: str, limit: int) -> str:
    """UTF-8로 limit 바이트 이하가 되게 글자 경계에서 자른다."""
    raw = s.encode("utf-8")
    if len(raw) <= limit:
        return s
    return raw[:max(0, limit)].decode("utf-8", errors="ignore")


# ---- 폴더 다루기 -------------------------------------------------------------------------------

@dataclass
class UserFont:
    name: str
    path: Path
    size: int
    meta: FontMeta

    @property
    def brand_weight(self) -> int | None:
        return BRAND_FILES.get(self.name)


def _safe_entries(d: Path) -> list[Path]:
    try:
        items = sorted(d.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    out = []
    for p in items:
        try:
            if p.is_symlink() or not p.is_file() or p.name.startswith("."):
                continue
            if p.suffix.lower() not in EXTS:
                continue
        except OSError:
            continue
        out.append(p)
    return out


_META_CACHE: dict[tuple[str, int, int], FontMeta] = {}


def _meta_of(p: Path) -> FontMeta:
    st = p.stat()
    key = (str(p), st.st_size, int(st.st_mtime))
    got = _META_CACHE.get(key)
    if got is None:
        try:
            got = read_meta(p.read_bytes())
        except OSError:
            got = FontMeta()
        _META_CACHE[key] = got
    return got


def list_fonts(config_dir: Path | None = None) -> list[UserFont]:
    d = fonts_dir(config_dir)
    if d is None or not d.is_dir():
        return []
    out = []
    for p in _safe_entries(d):
        try:
            with p.open("rb") as f:
                if not is_font_bytes(f.read(4)):
                    continue
            out.append(UserFont(name=p.name, path=p, size=p.stat().st_size, meta=_meta_of(p)))
        except OSError:
            continue
    return out


def brand_dir(config_dir: Path | None = None) -> Path | None:
    """이 폴더에 윤고딕 보통 굵기(YDYGO135.ttf)가 있으면 이 폴더."""
    d = fonts_dir(config_dir)
    if d is None:
        return None
    p = d / "YDYGO135.ttf"
    try:
        if p.is_file() and not p.is_symlink():
            with p.open("rb") as f:
                if is_font_bytes(f.read(4)):
                    return d
    except OSError:
        return None
    return None


_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')


def clean_name(raw: str) -> str:
    """끌어다 놓은 파일 이름 → 저장할 이름(폴더 경로는 버리고 파일 이름만)."""
    base = re.split(r"[\\/]", raw or "")[-1].strip()
    base = _BAD_CHARS.sub("_", base).strip(" .")
    if not base:
        raise FontUploadError("파일 이름이 비어 있습니다.")
    stem, ext = os.path.splitext(base)
    if ext.lower() not in EXTS:
        raise FontUploadError("글꼴 파일(.ttf·.otf·.ttc)만 넣을 수 있습니다.")
    if base in BRAND_FILES:
        return base
    ext = ext.lower()
    # 글자 수가 아니라 UTF-8 바이트로 자른다(한글 한 글자 = 3바이트) — 확장자는 지킨다
    stem = _cut_utf8(stem, MAX_NAME_BYTES - len(ext.encode("utf-8"))).rstrip(" .") or "글꼴"
    return stem + ext


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def save_font(config_dir: Path, raw_name: str, data: bytes) -> tuple[str, str]:
    """글꼴 하나를 fonts/에 저장한다. (저장한 이름, 결과) — 결과: added·same·renamed·replaced.

    같은 이름이 있을 때: 내용이 같으면 그대로(same). 다르면 학교 서체 이름(YDYGO…)은 새 파일로 바꾸고
    (replaced — 이름으로 알아보므로 이름을 지킨다), 다른 글꼴은 '이름 (2).ttf'로 함께 둔다(renamed).
    """
    name = clean_name(raw_name)
    if len(data) > MAX_FONT_BYTES:
        raise FontUploadError(f"글꼴 파일이 너무 큽니다({MAX_FONT_BYTES // (1024 * 1024)}MB까지): {name}")
    if not is_font_bytes(data[:4]):
        raise FontUploadError(f"글꼴 파일이 아닙니다(이름만 글꼴이고 내용이 다릅니다): {name}")
    try:
        validate_font(data)
    except FontUploadError:
        raise FontUploadError(f"{BROKEN_MSG}: {name}") from None
    d = fonts_dir(config_dir)
    assert d is not None
    d.mkdir(parents=True, exist_ok=True)
    status = "added"
    target = d / name
    if target.exists() or target.is_symlink():
        if target.is_file() and not target.is_symlink() and _file_sha(target) == _sha(data):
            return name, "same"
        if name in BRAND_FILES:
            status = "replaced"
        else:
            stem, ext = os.path.splitext(name)
            n = 2
            while True:
                cand = d / f"{stem} ({n}){ext}"
                if not cand.exists() and not cand.is_symlink():
                    break
                if cand.is_file() and not cand.is_symlink() and _file_sha(cand) == _sha(data):
                    return cand.name, "same"
                n += 1
            target, status = cand, "renamed"
    if status != "replaced" and len(_safe_entries(d)) >= MAX_FONTS:
        raise FontUploadError(f"글꼴은 {MAX_FONTS}개까지 넣을 수 있습니다. 안 쓰는 글꼴을 빼고 다시 넣으세요.")
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".up_", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target.name, status


def remove_font(config_dir: Path, name: str) -> bool:
    d = fonts_dir(config_dir)
    if d is None or "/" in name or "\\" in name or name.startswith(".") or name in ("", "..")\
            or os.path.splitext(name)[1].lower() not in EXTS:
        return False
    p = d / name
    try:
        if p.is_symlink() or not p.is_file() or p.resolve().parent != d.resolve():
            return False
        p.unlink()
    except OSError:
        return False
    return True


# ---- HWPX → PDF 인쇄용 @font-face --------------------------------------------------------------

def _css_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def font_face_css(config_dir: Path | None = None, fonts: list[UserFont] | None = None) -> str:
    """fonts/의 모든 글꼴을 파일 안 가족 이름마다 @font-face로 선언(file:// 주소 — 임시 HTML을 goto로 열 때 로드)."""
    out = []
    for f in (fonts if fonts is not None else list_fonts(config_dir)):
        if not f.meta.families:
            continue
        ext = f.path.suffix.lower()
        fmt = "opentype" if ext == ".otf" else "truetype"
        url = f.path.resolve().as_uri()
        style = "italic" if f.meta.italic else "normal"
        for fam in f.meta.families:
            if any(ch in fam for ch in "<>{}\\;\n\r"):
                continue           # <style> 안에 넣으므로 CSS·HTML을 깨는 이름은 뺀다
            out.append(f"@font-face{{font-family:{_css_str(fam)};src:url('{url}') format('{fmt}');"
                       f"font-weight:{f.meta.weight};font-style:{style};font-display:block}}")
    return "".join(out)


_FF_ATTR = re.compile(r"""font-family\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_FF_CSS = re.compile(r"font-family\s*:\s*([^;\"}]+)")


def svg_families(svg: str) -> set[str]:
    """SVG에 적힌 font-family 스택의 글꼴 이름들(따옴표·&apos; 풀고)."""
    names: set[str] = set()
    vals = [a or b for a, b in _FF_ATTR.findall(svg)] + _FF_CSS.findall(svg)
    for v in vals:
        v = v.replace("&apos;", "'").replace("&quot;", '"').replace("&amp;", "&")
        for part in v.split(","):
            n = part.strip().strip("'\"").strip()
            if n:
                names.add(n)
    return names
