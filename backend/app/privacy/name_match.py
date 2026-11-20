"""이름 사전 → 찾기 정규식. 명단 지우기(privacy.redact)·검사 문구 지우기가 함께 쓴다.

AI 요청 가림(옛 llm/masking.py)은 2026-11-20 대표 결정 D4로 없앴다. 이 정규식은 AI와 무관한
개인정보 장치(행사 끝난 뒤 명단 지우기, 검사 문구에서 이름 지우기 등)가 계속 쓰므로 여기로 옮겼다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

_HANGUL_NAME = re.compile(r"[가-힣]{2,}")


def _hangul_core(name: str) -> str | None:
    """공백을 뺀 형이 한글만 2자 이상이면 그 형. 아니면 None(영문·섞인 이름은 원형 그대로 찾는다)."""
    core = re.sub(r"\s+", "", name)
    return core if _HANGUL_NAME.fullmatch(core) else None


def _trie_regex(words: list[str]) -> str:
    """한글 이름들을 글자 나무로 묶은 정규식. 글자 사이에 선택적 공백(\\s?)을 허용한다.

    '가상육'은 '가\\s?상\\s?육'처럼 찾는다. 대안을 나무로 묶어 이름 수가 많아도(1,000명) 위치마다
    모든 이름을 하나씩 대 보지 않는다. 한 이름이 다른 이름의 앞부분이면 긴 쪽을 먼저 잡는다(탐욕 ?).
    """
    trie: dict = {}
    for w in words:
        node = trie
        for ch in w:
            node = node.setdefault(ch, {})
        node[""] = {}

    def build(node: dict) -> str:
        alts = []
        for ch in sorted(k for k in node if k):
            child = node[ch]
            rest = {k: v for k, v in child.items() if k}
            piece = re.escape(ch)
            if rest:
                sub = build(child)
                piece += rf"(?:\s?{sub})" + ("?" if "" in child else "")
            alts.append(piece)
        return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"

    return build(trie)


def name_pattern(names: Iterable[str]) -> re.Pattern[str] | None:
    """이름 사전 → 찾기 정규식(2자 이상만). 명단 지우기·검사 문구 지우기가 같은 규칙을 쓰게 공개한다.

    한글 이름(공백을 뺀 형이 한글만 2자 이상)은 글자 사이 선택적 공백을 허용한다(stage3-design 2-5).
    영문·섞인 이름은 원형 그대로, 긴 이름 먼저 찾는다.
    """
    hangul: set[str] = set()
    others: set[str] = set()
    for n in names:
        n = (n or "").strip()
        if len(n) < 2:
            continue
        core = _hangul_core(n)
        if core is not None:
            hangul.add(core)
        else:
            others.add(n)
    parts = [re.escape(n) for n in sorted(others, key=len, reverse=True)]
    if hangul:
        parts.append(_trie_regex(sorted(hangul)))
    return re.compile("|".join(parts)) if parts else None
