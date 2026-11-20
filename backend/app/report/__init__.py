"""7단계 결과보고 — `report`(docs/stage7-design.md 3-1, 5-1, 6장).

2단계 글 문서 기계(생성·검토·재작성 1회·사실 대조·표 다시 채우기·내보내기)를 그대로 쓰는 서술 문서다.
AI는 서술 줄만 쓰고, 표·사실 줄·붙임·사진·사람 입력 칸은 코드가 〔…〕 자리에 끼운다(결정 15).
공용 파일에 분기를 두지 않고 가져올 때(import) pipeline.ext 표에 함수를 등록한다(P-10).

- facts: 사실 묶음(ReportFacts) — 앞 단계 산출물 메타만 읽음, 검사 허용 인원·금액·날짜
- prompt: 지침 값(AI로 가는 사실만)·조건부 구획 키·프로필별 절 제목
- blocks: 상세·1장 요약 고정 블록(〔표:개요〕~〔표지서명〕)
- approval: 결과보고 내부결재 기안 본문(코드)
- checks: 결과보고 전용 검사(5-1)·[입력] 저장 검사(S6)
- photos: 현장 사진 작성 사본(photos/, 메타 제거)
- snapshot: 확정 실적 한 줄·CSV·전년 대비
- api: 결과보고 라우터(통합 갈래가 main.py에 등록)

외부 import는 함수 안에서 한다(prompting·blocks·docs.store가 이 패키지를 ext 표로 부르므로 순환을 피한다).
"""
from __future__ import annotations

from app.pipeline import ext as _ext


def _register() -> None:
    from app.report import approval, blocks, checks, facts, prompt

    mid = "report"
    _ext.FACTS[mid] = facts.build_facts
    _ext.FACT_PROSE[mid] = facts.fact_prose
    _ext.ARTIFACT_FACT_KEYS[mid] = {"survey": "@fact:survey", "receipts": "@fact:spend", "retro": "@fact:retro",
                                    "@roster": "@fact:attendance"}
    _ext.VALUES[mid] = prompt.report_values
    _ext.SECTIONS[mid] = prompt.report_sections
    _ext.BLOCKS[mid] = blocks.report_blocks
    _ext.BLOCK_DATES[mid] = blocks.report_block_dates
    _ext.CODE_PARTS[(mid, "approval_body")] = approval.code_part
    _ext.EXTRA_PEOPLE[mid] = facts.extra_people
    _ext.EXTRA_AMOUNTS[mid] = facts.extra_amounts
    _ext.EXTRA_DATES[mid] = facts.extra_dates
    _ext.CHECKS[mid] = checks.checker
    _ext.CHECK_FP[mid] = checks.check_fp
    _ext.SAVE_CHECK[mid] = checks.save_check


_register()
