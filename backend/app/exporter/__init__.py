"""HWPX·PDF 내보내기(docs/stage2-design.md 5장, 9장 F).

공개 인터페이스:
- `export_document(markdown, out_dir, ExportOptions, …) -> ExportResult` — 현재본 한 건 내보내기
- `to_export_records(result, …) -> list[ExportRecord]` — meta.exports 기록
- `to_plaintext(md)` — 전자결재 본문 평문, `split_attachment(md)` — 붙임 1 분리
- `prepare_for_kordoc(md)` — 주석 벗기기·쪽 나눔 정리·날짜 이스케이프(남은 표식이면 ExportPrepError)
- `Kordoc` — 고정 설치 kordoc 래퍼(generate·validate·render_svg), `postfix_hwpx`, `svgs_to_pdf`
- `run_check()` / `api.router` — 내보내기 점검
"""
from app.exporter.check import ExporterCheck, run_check
from app.exporter.kordoc import KORDOC_VERSION, ExporterError, Kordoc
from app.exporter.markdown import (
    ExportPrepError,
    escape_dates,
    leftover_markers,
    prepare_for_kordoc,
    split_attachment,
    strip_comments,
    to_plaintext,
)
from app.exporter.pdf import find_browser, svgs_to_pdf
from app.exporter.postfix import postfix_hwpx
from app.exporter.service import (
    ExportedFile,
    ExportOptions,
    ExportResult,
    export_document,
    to_export_records,
)

__all__ = [
    "KORDOC_VERSION", "ExporterError", "ExportPrepError", "Kordoc", "ExporterCheck", "run_check",
    "escape_dates", "leftover_markers", "prepare_for_kordoc", "split_attachment", "strip_comments",
    "to_plaintext", "find_browser", "svgs_to_pdf", "postfix_hwpx", "ExportedFile", "ExportOptions",
    "ExportResult", "export_document", "to_export_records",
]
