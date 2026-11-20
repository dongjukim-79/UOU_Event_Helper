"""결과보고 현장 사진 — 행사 폴더 최상위 photos/의 작성 사본(docs/stage7-design.md 2-7·3-1-6, S3·S5).

- 브라우저가 긴 변 2,000px JPEG로 다시 그린 사본을 보내지만 서버는 그것을 믿지 않는다: **늘** 6단계 메타 제거
  (app.images.strip_jpeg·strip_png — Exif(위치 포함)·XMP·IPTC·주석)를 거친 바이트만 저장한다.
- 촬영일은 브라우저가 재인코딩 **전에** EXIF에서 읽은 날짜를 본문 칸(taken_on)으로 받을 뿐, 서버가 행사일로 채우지 않는다.
- 파일 이름은 앱이 짓는다(photos/ph_<무작위>.jpg|png) — 원래 이름에 사람 이름이 들 수 있다.
- 사진은 어떤 공급자로도 보내지 않는다(이 모듈은 AI 요청을 만들지 않는다. report.external_images_allowed=False가 이중 장치).
- 영수증 저장소의 '사진'(photo) 종류에서 가져올 때는 원본을 그대로 두고 같은 처리로 사본만 만든다(HEIC는 맥 sips).
"""
from __future__ import annotations

import secrets
import struct
from datetime import date
from pathlib import Path

from app.contracts import REPORT_PHOTO_ID_RE, ReportPhoto

MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 2000
EXTS = ("jpg", "png")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """같은 폴더 임시 파일에 쓴 뒤 os.replace(반쪽 파일이 남지 않게)."""
    import os
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class PhotoError(ValueError):
    """올릴 수 없는 사진(형식·크기·구조). 화면에 그대로 보인다(422)."""


def photos_dir(folder: Path) -> Path:
    from app.privacy import photos_dir as _pd
    return _pd(folder)


def new_photo_id() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "ph_" + "".join(secrets.choice(alphabet) for _ in range(12))


def photo_file(folder: Path | None, pid: str) -> Path | None:
    """photos/<pid>.jpg|png. id 형식이 틀리거나 파일이 없으면 None(경로 탈출 없음)."""
    if folder is None or not REPORT_PHOTO_ID_RE.fullmatch(pid or ""):
        return None
    base = photos_dir(folder)
    for ext in EXTS:
        p = base / f"{pid}.{ext}"
        if p.is_file():
            return p
    return None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        m = data[i + 1]
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        (seg,) = struct.unpack(">H", data[i + 2:i + 4])
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        if m == 0xDA:
            return None
        i += 2 + seg
    return None


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def clean(data: bytes) -> tuple[bytes, str]:
    """(메타를 걷은 바이트, 확장자). JPEG·PNG만(HEIC는 맥에서 JPEG로 바꾼 뒤). 크기·형식이 틀리면 PhotoError."""
    from app import images as g
    if not data:
        raise PhotoError("빈 파일입니다")
    if len(data) > MAX_BYTES:
        raise PhotoError("사진은 10MB까지 올릴 수 있습니다 — 화면에서 줄인 사본으로 다시 올리세요")
    kind = g.sniff(data)
    if kind == "heic":
        conv = g.heic_to_jpeg(data, max_side=MAX_SIDE)   # 휴대전화 원본(4032px 등)은 바꾸면서 줄인다
        if conv is None:
            raise PhotoError("HEIC 사진은 이 PC에서 바꿀 수 없습니다 — 휴대전화 '높은 호환성' 설정이나 JPEG로 다시 올리세요")
        data, kind = conv, "jpeg"
    if kind == "jpeg":
        try:
            out, _orient = g.strip_jpeg(data)
        except (ValueError, struct.error, IndexError) as e:
            raise PhotoError("JPEG 구조를 읽을 수 없습니다") from e
        size, ext = _jpeg_size(out), "jpg"
    elif kind == "png":
        try:
            out = g.strip_png(data)
        except (ValueError, struct.error) as e:
            raise PhotoError("PNG 구조를 읽을 수 없습니다") from e
        size, ext = _png_size(out), "png"
    else:
        raise PhotoError("JPEG·PNG 사진만 올릴 수 있습니다")
    if size is None:
        raise PhotoError("사진 크기를 읽을 수 없습니다")
    if max(size) > MAX_SIDE:
        raise PhotoError(f"사진의 긴 변은 {MAX_SIDE:,}px까지입니다 — 화면에서 줄인 사본으로 다시 올리세요")
    return out, ext


def save(folder: Path, data: bytes, *, slot: str = "기타", caption: str = "", taken_on: date | None = None,
         identifiable: bool = False, source: str = "upload", under14: bool = False) -> ReportPhoto:
    """메타를 걷은 사본을 photos/<새 id>.<ext>에 쓰고 ReportPhoto를 돌려준다(입력 저장은 호출자가)."""
    out, ext = clean(data)
    pid = new_photo_id()
    path = photos_dir(folder) / f"{pid}.{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, out)
    return ReportPhoto(id=pid, slot=slot, caption=caption, taken_on=taken_on,   # type: ignore[arg-type]
                       taken_on_source="exif" if taken_on else None, identifiable=identifiable,
                       use_in_report=not (under14 and identifiable), source=source)   # type: ignore[arg-type]


def delete(folder: Path, pid: str) -> bool:
    p = photo_file(folder, pid)
    if p is None:
        return False
    p.unlink(missing_ok=True)
    return True


def receipt_photos(folder: Path) -> list[dict]:
    """영수증 저장소의 '사진'(photo) 종류 — 가져오기 후보. 값은 id·올린 때만(파일 경로는 서버만 안다)."""
    from app.accounting import receipts as rc
    try:
        recs = rc.read_records(folder)
    except Exception:      # noqa: BLE001
        return []
    out = []
    for r in recs.records:
        if r.kind == "photo" and r.file and r.status != "excluded":
            out.append({"id": r.id, "uploaded_at": r.uploaded_at.isoformat()})
    return out


def from_receipt(folder: Path, receipt_id: str, *, slot: str = "기타", under14: bool = False) -> ReportPhoto:
    """영수증 저장소 사진 하나를 같은 처리(메타 제거)로 photos/에 사본. 원본은 그대로."""
    from app.accounting import receipts as rc
    recs = rc.read_records(folder)
    rec = next((r for r in recs.records if r.id == receipt_id and r.kind == "photo" and r.file), None)
    if rec is None:
        raise PhotoError("영수증 저장소에 그 사진이 없습니다")
    src = (Path(folder) / rec.file).resolve()
    if not src.is_relative_to(Path(folder).resolve()) or not src.is_file():
        raise PhotoError("영수증 저장소에 그 사진이 없습니다")
    data = src.read_bytes()
    if len(data) > MAX_BYTES:
        raise PhotoError("영수증 사진이 10MB를 넘습니다 — 화면에서 줄인 사본으로 올리세요")
    from app import images as g
    if g.sniff(data) == "heic":
        conv = g.heic_to_jpeg(data, max_side=MAX_SIDE)   # 휴대전화 원본(4032px 등)은 바꾸면서 줄인다
        if conv is None:
            raise PhotoError("HEIC 사진은 이 PC에서 바꿀 수 없습니다")
        data = conv
    # 영수증 원본은 긴 변이 클 수 있다 — 사본은 메타만 걷고 크기 검사는 건너뛴다(줄이기는 화면 몫)
    out, ext = _clean_any_size(data)
    pid = new_photo_id()
    path = photos_dir(folder) / f"{pid}.{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, out)
    return ReportPhoto(id=pid, slot=slot, source="receipts", use_in_report=True)   # type: ignore[arg-type]


def _clean_any_size(data: bytes) -> tuple[bytes, str]:
    from app import images as g
    kind = g.sniff(data)
    try:
        if kind == "jpeg":
            return g.strip_jpeg(data)[0], "jpg"
        if kind == "png":
            return g.strip_png(data), "png"
    except (ValueError, struct.error, IndexError) as e:
        raise PhotoError("사진 구조를 읽을 수 없습니다") from e
    raise PhotoError("JPEG·PNG 사진만 가져올 수 있습니다")
