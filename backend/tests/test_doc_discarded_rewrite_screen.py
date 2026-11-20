"""글 문서 화면 — 버린 재작성본(discarded_rewrite)을 '새 생성본'으로 고르지 않고, 생성 이력에 결과보고 탭과 같게 표시한다.

generate.py는 버린 재작성본을 commit 뒤에 보관해 created_at이 더 늦다. 화면이 시각만 보고 고르면
'새 생성본이 있습니다' → [현재본으로 바꾸기]로 버린 판이 채택될 수 있다.
1. 순수 계산(frontend/src/pages/doc/generations.ts)을 node 타입 지우기로 돌린다(frontend/tests/docgen.test.mjs).
2. 화면 원문 대조: DocPage 생성 이력이 같은 판정·같은 표시를 쓰고, 결과보고 탭도 같은 판정을 쓴다.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests.test_stage7_screens_a import _node

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
PAGES = FRONT / "src" / "pages"


def _code(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\{/\*[\s\S]*?\*/\}", "", text)


def test_doc_generation_logic_node_tests():
    node = _node()
    if node is None:
        pytest.skip("node 22.6 이상이 없어 프런트 순수 계산 시험을 건너뜁니다")
    proc = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--test", str(FRONT / "tests" / "docgen.test.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert re.search(r"^# fail 0$", proc.stdout, re.M), proc.stdout[-2000:]


def test_generation_logic_has_no_value_imports():
    code = _code((PAGES / "doc" / "generations.ts").read_text(encoding="utf-8"))
    for line in re.findall(r"^import [^\n]+", code, re.M):
        assert line.startswith("import type "), line


def test_doc_page_history_marks_discarded_rewrite():
    src = _code((PAGES / "DocPage.tsx").read_text(encoding="utf-8"))
    hist = src[src.index("생성 이력 ("):]
    assert "isDiscardedRewrite(g, gens)" in hist
    assert "재작성본(남기지 않음)" in hist and "재작성본을 버리고 남긴 초안" in hist


def test_report_tab_uses_shared_discarded_rule():
    src = (PAGES / "stage7" / "ReportDocTab.tsx").read_text(encoding="utf-8")
    assert "from '../doc/generations'" in src
    assert "export function isDiscardedRewrite" not in src
    util = (PAGES / "doc" / "util.ts").read_text(encoding="utf-8")
    assert "export function latestAiGeneration" not in util and "from './generations'" in util
