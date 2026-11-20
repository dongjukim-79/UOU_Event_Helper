"""그림 바이트 다루기 — 매직 바이트 판별·메타(Exif 위치 포함·XMP·IPTC·주석) 걷기·HEIC → JPEG(맥 sips).

결과보고 사진(app/report/photos.py)이 쓴다. 원래 6단계 회계 모듈에 있던 함수를 2026-11-20 회계 정리 때 이 중립
자리로 옮겼다(동작은 같다).
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def sniff(data: bytes) -> str | None:
    """매직 바이트로 형식. jpeg·png·webp·pdf·heic 밖이면 None."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"):
        return "heic"
    return None


_JPEG_KEEP_APP = {0xE0, 0xE2, 0xEE}     # JFIF, ICC 프로필, Adobe(색 변환) — 나머지 APPn·주석은 버림


def _jpeg_orientation(app1: bytes) -> int:
    """APP1 Exif의 Orientation(0x0112). 없거나 못 읽으면 1."""
    if not app1.startswith(b"Exif\x00\x00"):
        return 1
    t = app1[6:]
    try:
        bo = {b"II": "<", b"MM": ">"}[t[:2]]
        (off,) = struct.unpack(bo + "I", t[4:8])
        (n,) = struct.unpack(bo + "H", t[off:off + 2])
        for i in range(n):
            e = t[off + 2 + i * 12: off + 14 + i * 12]
            tag, typ = struct.unpack(bo + "HH", e[:4])
            if tag == 0x0112 and typ == 3:
                (v,) = struct.unpack(bo + "H", e[8:10])
                return v if 1 <= v <= 8 else 1
    except (KeyError, struct.error, IndexError):
        return 1
    return 1


def strip_jpeg(data: bytes) -> tuple[bytes, int]:
    """JPEG에서 Exif(위치 포함)·XMP·IPTC·주석을 걷는다. (새 바이트, 방향). 구조가 깨졌으면 ValueError."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("JPEG 아님")
    out = bytearray(b"\xff\xd8")
    i, orient = 2, 1
    while i < len(data):
        if data[i] != 0xFF:
            raise ValueError("JPEG 구조 오류")
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0xD9:                    # 그림 끝(EOI) — 뒤에 붙은 바이트(휴대전화 MPF 보조 JPEG·트레일러의 Exif)는 버린다
            out += b"\xff\xd9"
            return bytes(out), orient
        if marker == 0xDA:                    # 스캔 시작 — 머리 + 엔트로피 자료를 다음 표식(EOI·DHT·다음 SOS…) 앞까지
            (seg,) = struct.unpack(">H", data[i + 2:i + 4])
            j = i + 2 + seg
            while j < len(data):
                if data[j] == 0xFF and j + 1 < len(data):
                    m = data[j + 1]
                    if m == 0x00 or 0xD0 <= m <= 0xD7:   # 채움 바이트·재시작 표식은 자료의 일부
                        j += 2
                        continue
                    if m == 0xFF:
                        j += 1
                        continue
                    break
                j += 1
            out += data[i:j]
            if j >= len(data):                # EOI 없이 끝난 그림 — 있는 데까지
                return bytes(out), orient
            i = j
            continue
        if 0xD0 <= marker <= 0xD8 or marker == 0x01:
            out += data[i:i + 2]
            i += 2
            continue
        (seg,) = struct.unpack(">H", data[i + 2:i + 4])
        body = data[i + 4:i + 2 + seg]
        if len(body) != seg - 2:
            raise ValueError("JPEG 구조 오류")
        if marker == 0xE1 and orient == 1:
            orient = _jpeg_orientation(body)
        drop = (0xE0 <= marker <= 0xEF and marker not in _JPEG_KEEP_APP) or marker == 0xFE
        if not drop:
            out += data[i:i + 2 + seg]
        i += 2 + seg
    raise ValueError("JPEG 끝을 찾지 못했습니다")


_PNG_DROP = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"}


def strip_png(data: bytes) -> bytes:
    out = bytearray(data[:8])
    i = 8
    while i < len(data):
        (n,) = struct.unpack(">I", data[i:i + 4])
        typ = data[i + 4:i + 8]
        end = i + 12 + n
        if end > len(data):
            raise ValueError("PNG 구조 오류")
        if typ not in _PNG_DROP:
            out += data[i:end]
        i = end
        if typ == b"IEND":
            return bytes(out)
    raise ValueError("PNG 끝을 찾지 못했습니다")


def heic_to_jpeg(data: bytes, max_side: int | None = None) -> bytes | None:
    """맥 내장 sips로 HEIC → JPEG(질문 26). 맥이 아니거나 실패하면 None. 셸 없이 인자 배열로만 부른다.
    max_side를 주면 긴 변이 그 값을 넘지 않게 줄인다(sips -Z — 작은 그림은 키우지 않는다)."""
    if sys.platform != "darwin" or shutil.which("sips") is None:
        return None
    with tempfile.TemporaryDirectory(prefix="uou_heic_") as tmp:
        src, dst = Path(tmp) / "in.heic", Path(tmp) / "out.jpg"
        src.write_bytes(data)
        try:
            size = ["-Z", str(int(max_side))] if max_side else []
            subprocess.run(["sips", "-s", "format", "jpeg", *size, str(src), "--out", str(dst)], check=True,
                           capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        return dst.read_bytes() if dst.is_file() else None
