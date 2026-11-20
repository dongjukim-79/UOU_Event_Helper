"""글 문서 기계의 모듈 전용 확장 지점(7단계 P-10, docs/stage7-design.md 1-3·2-2·3-1-5, 질문 7-1·16).

3단계 안내 문안(notice)은 공용 파일이 `app.notice.*`를 직접 불렀다. 결과보고는 지침 값·구획·블록·기안 본문·
사실 묶음·검사 허용 값까지 여러 곳에 끼므로, 공용 파일(prompting·blocks·pipeline·docs.store·checks)에 분기를 두지
않고 아래 표에 함수를 등록한다. 표는 모듈 id 열쇠이고, 비어 있으면 그 모듈은 1~6단계와 같은 길로 돈다.

등록은 모듈 전용 패키지(PACKAGES — 결과보고는 `app.report`)가 가져올 때(import) 한다. 표에 열쇠가 없으면
lookup이 그 패키지를 한 번 가져온 뒤 다시 찾는다. 패키지가 아직 없으면(결과보고 갈래 전) 조용히 None.

| 표 | 꼴 | 쓰는 곳 |
|---|---|---|
| FACTS | (event, folder, inputs) → 사실 묶음(ReportFacts) | context.build_context → DocContext.report_facts·BlockContext.report_facts |
| FACT_PROSE | (facts, part) → {'@fact:<이름>': 해시} — 지침 값(AI)에 쓴 사실 부분의 해시 | 생성 스냅숏 prose_hashes, refill '산출물 바뀜 해소' |
| ARTIFACT_FACT_KEYS | {읽는 산출물 id 또는 '@roster': '@fact:<이름>'} | refill '산출물 바뀜 해소' — 그 산출물 값이 AI에 간 사실 키 |
| VALUES | (event, inputs, base_rows, *, part, facts, options, today, external) → (지침 값 dict, 사실 구획 [(제목, 본문)]) | prompting.values.build_values |
| SECTIONS | (event, inputs, *, part, facts, options) → 구획 키 set | prompting.values.select_sections |
| BLOCKS | (BlockContext) → (블록 dict, 주의 Finding 목록) — 모든 part의 블록을 함께 | blocks.generators.build_blocks |
| BLOCK_DATES | (BlockContext) → 블록이 쓰는 날짜 목록 | blocks.generators.block_dates |
| CODE_PARTS | {(모듈, part): (DocContext) → 평문} — 코드가 짓는 부속 part(결과보고 기안 본문) | generate.run, refill |
| EXTRA_PEOPLE | (event, folder) → 허용 인원 list[int] | docs.store.EXTRA_PEOPLE 훅(pipeline.hooks) → check_document(extra_people=) |
| EXTRA_AMOUNTS | (event, folder) → 허용 금액 list[int] | docs.store.EXTRA_AMOUNTS 훅 → check_document(extra_amounts=) |
| EXTRA_DATES | (event, folder) → 허용 날짜 list[date] | docs.store.EXTRA_DATES 훅(일정표 옮긴 날짜에 더함) |
| PARTS | (DocContext) → 켜진 part 목록(['summary','approval_body'] 등) | generate.prepare — 없으면 inputs.effective_parts() |
| CHECKS | (event, folder, part, markdown, inputs) → 모듈 전용 검사 Finding 목록(결과보고 5-1) | docs.store.default_checker, generate.check_copy |
| CHECK_FP | (event, folder) → 검사 지문에 넣을 값(JSON) — 모듈 전용 검사가 읽는 폴더 값(회고 항목·이름 사전 해시 등) | docs.store.check_fingerprint |
| SAVE_CHECK | (event, folder, inputs 모델) → 저장을 막을 문제 목록(사람 입력 칸 이름·개인정보 형태 검사, S6) | docs.store.save_inputs(비면 저장) |

모든 함수는 개인정보를 AI 지침으로 보내지 않는 책임을 등록한 쪽이 진다(VALUES는 사실 표만, 명단 개별 값 금지).
"""
from __future__ import annotations

import importlib
import threading
from collections.abc import Callable
from typing import Any

PACKAGES: dict[str, str] = {"report": "app.report"}

FACTS: dict[str, Callable[..., Any]] = {}
FACT_PROSE: dict[str, Callable[..., dict[str, str]]] = {}
ARTIFACT_FACT_KEYS: dict[str, dict[str, str]] = {}
VALUES: dict[str, Callable[..., tuple[dict[str, str], list[tuple[str, str]]]]] = {}
SECTIONS: dict[str, Callable[..., set[str]]] = {}
BLOCKS: dict[str, Callable[..., Any]] = {}
BLOCK_DATES: dict[str, Callable[..., list]] = {}
CODE_PARTS: dict[tuple[str, str], Callable[..., str]] = {}
EXTRA_PEOPLE: dict[str, Callable[..., list[int]]] = {}
EXTRA_AMOUNTS: dict[str, Callable[..., list[int]]] = {}
EXTRA_DATES: dict[str, Callable[..., list]] = {}
PARTS: dict[str, Callable[..., list[str]]] = {}
CHECKS: dict[str, Callable[..., list]] = {}
CHECK_FP: dict[str, Callable[..., Any]] = {}
SAVE_CHECK: dict[str, Callable[..., list[str]]] = {}

_loaded: set[str] = set()
_guard = threading.Lock()


def load_package(module_id: str) -> None:
    """모듈 전용 패키지를 한 번 가져온다(가져오며 표에 등록한다). 없으면 아무것도 하지 않는다."""
    pkg = PACKAGES.get(module_id)
    if pkg is None:
        return
    with _guard:
        if pkg in _loaded:
            return
        _loaded.add(pkg)
    try:
        importlib.import_module(pkg)
    except ModuleNotFoundError as e:
        if e.name is None or not (pkg == e.name or pkg.startswith(e.name + ".") or e.name.startswith(pkg)):
            raise        # 패키지 안에서 다른 모듈을 못 찾은 것은 숨기지 않는다


def lookup(table: dict, key: Any) -> Any:
    """표에서 key의 함수. 없으면 모듈 전용 패키지를 가져온 뒤 다시 찾는다(그래도 없으면 None)."""
    fn = table.get(key)
    if fn is not None:
        return fn
    module_id = key[0] if isinstance(key, tuple) else key
    if isinstance(module_id, str) and module_id in PACKAGES:
        load_package(module_id)
        return table.get(key)
    return None
