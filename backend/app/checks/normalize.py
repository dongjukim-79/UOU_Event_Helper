"""검사 전 정규화 — 원고를 고치지 않고 검사용 사본만 만든다(docs/stage2-design.md 2-2·2-4).

- 날짜 이스케이프: kordoc용 '2026\\. 3. 18.'을 사용자가 직접 써 넣은 원고에 대비해 '\\.'→'.', '\\~'→'~'.
  이스케이프가 남아 있으면 날짜 정규식이 연도를 놓쳐 틀린 연도가 통과한다.
- 고정 블록 경계 주석(<!-- block:예산 sha=… --> … <!-- /block -->)을 벗긴다.

줄 번호가 원고와 같아야 화면에서 해당 줄로 갈 수 있으므로 줄 수는 바꾸지 않는다.
주석만 있던 줄은 빈 줄로 남는다.
"""
from __future__ import annotations

import re

_ESCAPE = re.compile(r"\\([.~])")
# 한 줄 안의 경계 주석. 여는 주석(block:이름 …)과 닫는 주석(/block) 모두
_BLOCK_COMMENT = re.compile(r"<!--\s*/?block(?::[^>]*?)?\s*-->")


def unescape(markdown: str) -> str:
    """'\\.'→'.', '\\~'→'~'."""
    return _ESCAPE.sub(r"\1", markdown)


def strip_block_comments(markdown: str) -> str:
    """경계 주석을 지운다. 주석만 있던 줄은 빈 줄이 된다(줄 번호 유지)."""
    out: list[str] = []
    for line in markdown.split("\n"):
        if "<!--" not in line:
            out.append(line)
            continue
        cleaned = _BLOCK_COMMENT.sub("", line)
        out.append("" if not cleaned.strip() else cleaned)
    return "\n".join(out)


def normalize_for_check(markdown: str) -> str:
    """사실 대조·서식 검사 앞에 한 번 거친다. 줄 수는 그대로다."""
    return unescape(strip_block_comments(markdown))
