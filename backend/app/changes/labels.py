"""바뀜 문구의 이름표 — 내보낸 파일·고정 블록 화면 이름(docs/changes-design.md 3장).

옛 판정(app.docs.stale)은 export_label만 옛 이름 호환으로 다시 내보낸다.
이 파일은 판정을 하지 않고 이름만 만든다(registry 밖 다른 단위를 부르지 않아 순환 import가 없다).
"""
from __future__ import annotations

from app.contracts import ExportRecord
from app.modules import registry

BLOCK_LABELS: dict[str, str] = {
    "개요": "개요 표", "진행": "진행표", "발표": "발표 표", "예산": "예산 표", "협조": "협조 요청 표",
    "장소": "장소 정리표", "연락처": "연락처", "사회자": "사회자", "내빈": "내빈",
    "소속": "내빈 소속",
}
EXPORT_LABELS = {"hwpx": "HWPX", "pdf": "PDF", "txt": "전자결재 본문 평문"}
ROLE_LABELS = {"main": "", "attachment": "붙임 ", "approval_body": "내부결재 본문 ", "summary": "1장 요약 "}


def export_label(e: ExportRecord) -> str:
    """내보낸 파일 하나의 화면 이름. 기안 본문 평문은 '내부결재 기안 본문 평문'
    ('내부결재 본문 전자결재 본문 평문'처럼 겹치지 않게 — 종단 확인 2026-11-16)."""
    if e.role == "approval_body":
        return "내부결재 기안 본문 " + ("평문" if e.format == "txt" else EXPORT_LABELS.get(e.format, e.format))
    return f"{ROLE_LABELS.get(e.role, '')}{EXPORT_LABELS.get(e.format, e.format)}"


def block_label(marker: str) -> str:
    """'표:진행' / '진행' / '내빈:2' → 화면 이름."""
    name = marker.removeprefix("표:")
    base, _, n = name.partition(":")
    label = BLOCK_LABELS.get(base, base)
    return f"{label} {n}" if n else label


def module_name(module_id: str) -> str:
    reg = registry.get(module_id)
    return reg.name if reg else module_id
