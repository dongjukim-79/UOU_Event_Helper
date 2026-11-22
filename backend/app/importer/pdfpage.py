"""스캔 PDF 쪽 → 흑백 PNG(docs/event-import-design.md 2-2). pypdfium2(PDFium, Apache-2.0/BSD-3)만 쓰고 Pillow는 쓰지 않는다.

`page.render(grayscale=True)`의 8비트 회색 버퍼를 zlib로 직접 PNG(색 형식 0)로 묶는다. 긴 변은 1,600px,
한 장이 8MB를 넘으면 배율을 낮춰 다시 그린다. pypdfium2가 없으면 ToolMissing.
"""
from __future__ import annotations

import struct
import zlib

from app.importer import limits


class ToolMissing(RuntimeError):
    pass


def png_gray(width: int, height: int, stride: int, buf: bytes) -> bytes:
    rows = b"".join(b"\x00" + buf[y * stride:y * stride + width] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")


def render_pages(data: bytes, max_pages: int = limits.SCAN_PAGES_PER_PDF,
                 long_side: int = limits.SCAN_LONG_SIDE) -> tuple[list[bytes], int]:
    """앞 max_pages쪽의 PNG와 전체 쪽 수. 깨진 PDF는 ([], 0)."""
    try:
        import pypdfium2 as pdfium
    except ImportError as e:
        raise ToolMissing("스캔 문서를 그림으로 바꾸는 도구가 없습니다 — 쪽을 캡처해 그림으로 넣어 주세요") from e
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception:   # noqa: BLE001 — 암호·깨진 PDF
        return [], 0
    try:
        total = len(pdf)
        out: list[bytes] = []
        for i in range(min(total, max_pages)):
            page = pdf[i]
            w, h = page.get_size()
            side = long_side
            png = b""
            for _ in range(4):
                scale = side / max(w, h, 1)
                bm = page.render(scale=scale, grayscale=True)
                buf = bytes(bm.buffer)
                png = png_gray(bm.width, bm.height, bm.stride, buf)
                if len(png) <= limits.IMAGE_LIMIT:
                    break
                side = int(side * 0.7)
            out.append(png)
        return out, total
    finally:
        pdf.close()
