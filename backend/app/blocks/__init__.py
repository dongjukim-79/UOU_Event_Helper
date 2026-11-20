"""고정 블록 — 숫자·개인정보가 들어가는 표·칸을 코드가 만들어 AI 원고의 표식 자리에 끼운다
(docs/stage2-design.md 2-3, 2-7, 3장, 3-4).

- markers: 표식 목록(〔표:예산〕·〔내빈:n〕 …)과 〔쪽나눔〕
- generators: 표·줄 생성기, 모듈별 build_blocks, 내부결재 기안 본문, 예산표 문서
- fill: 끼우기·경계 주석·벗기기·다시 채우기·남은 표식 검사
- venue_rules: 장소 신청 기한·경유·제출처
- money: 금액 한글 병기
"""
from app.blocks.fill import (
    InsertResult,
    RefillRefused,
    RefillResult,
    RequiredBlock,
    check_blocks,
    default_required,
    insert_blocks,
    refill,
    required_from_skeleton,
    skeleton_missing,
    strip_boundaries,
)
from app.blocks.generators import (
    BlockContext,
    BuiltBlocks,
    approval_body,
    block_dates,
    budget_document,
    build_blocks,
)
from app.blocks.markers import MARKERS, PAGE_BREAK, marker
from app.blocks.money import hangul_number, money_text

__all__ = [
    "InsertResult", "RefillRefused", "RefillResult", "RequiredBlock", "check_blocks",
    "default_required", "insert_blocks", "refill", "required_from_skeleton", "skeleton_missing",
    "strip_boundaries", "BlockContext", "BuiltBlocks", "approval_body", "block_dates",
    "budget_document", "build_blocks", "MARKERS", "PAGE_BREAK", "marker", "hangul_number", "money_text",
]
