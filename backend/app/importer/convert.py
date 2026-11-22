"""형식별로 읽은 글(MD)·그림 만들기(docs/event-import-design.md 2-1).

- HWP·HWPX·DOCX·XLSX·XLS·PPTX → kordoc `<파일> -o <md> --silent --no-images`, 환경 KORDOC_OFFLINE=1, 60초.
  kordoc·node가 없으면 그 파일만 건너뛴다(PDF·그림·글은 계속 읽는다).
- PDF → pypdf 글(30쪽까지). 공백을 뺀 글자가 쪽당 평균 20자 미만이면 스캔으로 보고 앞 4쪽을 그림(pypdfium2)으로.
- 그림 JPG·PNG·WebP → 그대로(8MB·긴 변 2,048px 이하만). HEIC → 맥 sips로 JPEG, 안 되면 건너뜀.
- TXT·MD·CSV → UTF-8, 안 되면 cp949. CSV는 MD 표로.
변환기 묶음(`Converter`)을 바꿔 끼워 시험한다. 원본은 부르는 쪽이 `orig/`에 잠깐 쓰고 지운다.
"""
from __future__ import annotations

import csv
import io
import re
import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.importer import limits, pdfpage
from app.importer.intake import Item

KORDOC_KINDS = ("hwp", "hwpx", "docx", "xlsx", "xls", "pptx")
NO_KORDOC = "한글·워드 파일을 읽는 도구가 아직 설치되지 않았습니다"
XLS_FAILED = "이 엑셀 파일을 읽지 못했습니다 — 엑셀에서 xlsx로 저장해 넣어 주세요"


class ToolMissing(RuntimeError):
    """읽는 도구가 없다. 메시지는 ImportSource.reason."""


class ConvertFailed(RuntimeError):
    pass


# ---- 기본 변환기 ---------------------------------------------------------------------------

class KordocReader:
    """고정 설치 kordoc을 한 번만 찾아 쓴다(못 찾으면 ToolMissing)."""

    def __init__(self, node_path: str | None = None):
        self.node_path = node_path
        self._k = None
        self._missing: str | None = None

    def _locate(self):
        if self._k is None and self._missing is None:
            from app.exporter.kordoc import ExporterError, Kordoc
            try:
                self._k = Kordoc.locate(self.node_path)
            except ExporterError:
                self._missing = NO_KORDOC
        if self._k is None:
            raise ToolMissing(self._missing or NO_KORDOC)
        return self._k

    def __call__(self, src: Path, out_md: Path) -> str:
        from app.exporter.kordoc import ExporterError
        k = self._locate()
        try:
            r = k.run([str(src), "-o", str(out_md), "--silent", "--no-images"],
                      timeout_s=limits.KORDOC_TIMEOUT_S, extra_env={"KORDOC_OFFLINE": "1"})
        except ExporterError as e:
            raise ConvertFailed(str(e)) from e
        if r.returncode != 0 or not out_md.is_file():
            raise ConvertFailed((r.stderr or r.stdout or "")[-200:])
        try:
            return out_md.read_text(encoding="utf-8", errors="replace")
        finally:
            out_md.unlink(missing_ok=True)


def pypdf_text(data: bytes) -> tuple[str, int]:
    """(앞 30쪽 글, 전체 쪽 수). 암호·깨진 PDF는 ('', 0)."""
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise ToolMissing("PDF 글을 읽는 도구가 설치되지 않았습니다") from e
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return "", 0
        pages = reader.pages
        parts = [(p.extract_text() or "") for p in pages[:limits.PDF_PAGES_TEXT]]
        return "\n\n".join(parts).strip(), len(pages)
    except Exception:   # noqa: BLE001 — 깨진 PDF
        return "", 0


def pdfium_pages(data: bytes) -> tuple[list[bytes], int]:
    try:
        return pdfpage.render_pages(data)
    except pdfpage.ToolMissing as e:
        raise ToolMissing(str(e)) from e


def sips_heic(src: Path, dst: Path) -> bool:
    from app.accounting.receipts import HEIC
    return HEIC.available() and HEIC.convert(src, dst)


@dataclass
class Converter:
    kordoc: Callable[[Path, Path], str]
    pdf_text: Callable[[bytes], tuple[str, int]] = pypdf_text
    pdf_pages: Callable[[bytes], tuple[list[bytes], int]] = pdfium_pages
    heic: Callable[[Path, Path], bool] = sips_heic

    @classmethod
    def default(cls, node_path: str | None = None) -> "Converter":
        return cls(kordoc=KordocReader(node_path))


# ---- 결과 ----------------------------------------------------------------------------------

@dataclass
class Converted:
    kind: str | None
    status: str                          # read | partial | skipped | failed
    reason: str = ""
    markdown: str = ""
    truncated: bool = False
    images: list[tuple[str, bytes]] = field(default_factory=list)   # (media_type, 바이트)


def _cut(text: str) -> tuple[str, bool]:
    text = text.replace("\r\n", "\n").strip()
    if len(text) > limits.FILE_CHARS:
        return text[:limits.FILE_CHARS], True
    return text, False


def decode_text(data: bytes) -> str | None:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def csv_to_md(text: str) -> str:
    rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)

    def line(r: list[str]) -> str:
        cells = [c.replace("|", "/").replace("\n", " ").strip() for c in r] + [""] * (width - len(r))
        return "| " + " | ".join(cells) + " |"
    return "\n".join([line(rows[0]), "| " + " | ".join(["---"] * width) + " |", *(line(r) for r in rows[1:])])


def image_info(data: bytes) -> tuple[str, int, int] | None:
    """(media_type, 가로, 세로). JPEG·PNG·WebP만. 못 읽으면 None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return "image/png", w, h
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        tag = data[12:16]
        if tag == b"VP8X":
            return "image/webp", 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
        if tag == b"VP8 ":
            w, h = struct.unpack("<HH", data[26:30])
            return "image/webp", w & 0x3FFF, h & 0x3FFF
        if tag == b"VP8L" and len(data) >= 25:
            b = data[21:25]
            return "image/webp", 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
        return None
    if data[:3] == b"\xff\xd8\xff":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return "image/jpeg", w, h
            i += 2 + seg
    return None


def _is_heic(data: bytes) -> bool:
    return data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis",
                                                    b"mif1", b"msf1")


def table_count(md: str) -> int:
    return len(re.findall(r"(?m)^\|\s*:?-{3,}", md))


# ---- 한 파일 -------------------------------------------------------------------------------

def convert(item: Item, sid: str, orig_dir: Path, conv: Converter) -> Converted:
    """파일 하나를 읽는다. 원본이 필요한 변환기(kordoc·HEIC)는 orig_dir/<sid>.<확장자>에 잠깐 쓴다."""
    k = item.kind
    if item.skip_reason or k is None:
        return Converted(kind=None if k in (None, "zip") else _source_kind(k), status="skipped",
                         reason=item.skip_reason or "읽을 수 없는 형식입니다")
    data = item.data
    if k == "text":
        text = decode_text(data)
        if text is None:
            return Converted("text", "failed", "글자를 읽지 못했습니다(UTF-8·한글 완성형이 아님)")
        if item.name.lower().endswith(".csv"):
            text = csv_to_md(text)
        md, cut = _cut(text)
        return Converted("text", "partial" if cut else "read", markdown=md, truncated=cut)
    if k in KORDOC_KINDS:
        ext = Path(item.name).suffix.lower()
        orig_dir.mkdir(parents=True, exist_ok=True)
        src = orig_dir / f"{sid}{ext}"
        src.write_bytes(data)
        try:
            text = conv.kordoc(src, orig_dir / f"{sid}.out.md")
        except ToolMissing as e:
            return Converted(k, "skipped", str(e))
        except ConvertFailed:
            return Converted(k, "failed", XLS_FAILED if k == "xls" else "이 파일을 읽지 못했습니다 — 파일이 손상되었는지 확인해 주세요")
        finally:
            src.unlink(missing_ok=True)
        md, cut = _cut(_unescape_kordoc(text))
        if not md:
            return Converted(k, "failed", "파일에서 글을 찾지 못했습니다")
        return Converted(k, "partial" if cut else "read", markdown=md, truncated=cut)
    if k == "pdf":
        try:
            text, pages = conv.pdf_text(data)
        except ToolMissing as e:
            return Converted("pdf_text", "skipped", str(e))
        chars = len(re.sub(r"\s", "", text))
        if pages and chars / pages >= limits.SCAN_MIN_CHARS_PER_PAGE:
            md, cut = _cut(text)
            cut = cut or pages > limits.PDF_PAGES_TEXT
            return Converted("pdf_text", "partial" if cut else "read", markdown=md, truncated=cut)
        try:
            pngs, total = conv.pdf_pages(data)
        except ToolMissing as e:
            return Converted("pdf_scan", "skipped", str(e))
        if not pngs:
            return Converted("pdf_scan", "failed", "PDF를 열지 못했습니다(암호가 걸렸거나 손상됨)")
        partial = total > len(pngs)
        return Converted("pdf_scan", "partial" if partial else "read",
                         reason=f"앞 {len(pngs)}쪽만 그림으로 읽었습니다" if partial else "",
                         images=[("image/png", p) for p in pngs])
    if k == "image":
        if _is_heic(data):
            orig_dir.mkdir(parents=True, exist_ok=True)
            src, dst = orig_dir / f"{sid}.heic", orig_dir / f"{sid}.heic.jpg"
            src.write_bytes(data)
            try:
                ok = conv.heic(src, dst)
                data = dst.read_bytes() if ok and dst.is_file() else b""
            finally:
                src.unlink(missing_ok=True)
                dst.unlink(missing_ok=True)
            if not data:
                return Converted("image", "skipped", "이 PC에서 HEIC 사진을 바꿀 수 없습니다 — 사진 앱에서 JPG로 저장해 넣어 주세요")
        info = image_info(data)
        if info is None:
            return Converted("image", "failed", "그림 파일을 열지 못했습니다")
        media, w, h = info
        if len(data) > limits.IMAGE_LIMIT or max(w, h) > limits.IMAGE_LONG_SIDE:
            return Converted("image", "skipped", "그림이 너무 큽니다 — 화면에서 다시 넣으면 작게 줄여 보냅니다")
        return Converted("image", "read", images=[(media, data)])
    return Converted(None, "skipped", "읽을 수 없는 형식입니다")


def _source_kind(k: str) -> str | None:
    return {"pdf": "pdf_text"}.get(k, k) if k in (*KORDOC_KINDS, "pdf", "image", "text") else None


_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|~<>])")


def _unescape_kordoc(text: str) -> str:
    """kordoc MD의 역슬래시 이스케이프(`=B2\\*C2`)를 푼다 — 표 칸 구분 `\\|`는 전각 막대로 남긴다."""
    text = text.replace("\\|", "｜")
    return _MD_ESCAPE.sub(r"\1", text)
