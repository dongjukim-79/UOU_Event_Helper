"""외부 모델로 나가는 텍스트의 개인정보 가림·복원.

외부 공급자 호출은 모두 router.generate를 지나며 여기서 가린다(결정 13).
이름은 사전 정확 일치(한글 이름은 글자 사이 띄어쓰기 하나까지 같은 이름으로 본다),
전화·이메일·차량번호·주민번호·카드번호(6단계)는 형태로 찾는다(app.privacy.patterns).
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from app.llm.base import ProviderError
from app.privacy.patterns import CAR, CARD, EMAIL, NAME, PATTERNS, PHONE, RRN

# 종류 → 기호 접두어. 주민번호·카드번호는 번호 없이 한 기호로 바꾸고 복원하지 않는다.
# 형태 정규식은 명단 정규화·검사와 같은 것을 쓰도록 app.privacy.patterns에 둔다(docs/stage3-design.md 2-5).
_RESTORABLE = (NAME, PHONE, EMAIL, CAR)
_PATTERNS = PATTERNS   # 옛 이름(모듈 안에서만 쓰던 것) — 바깥은 app.privacy.patterns.PATTERNS를 쓴다
_PRIORITY = {RRN: 0, CARD: 1, EMAIL: 2, PHONE: 3, CAR: 4, NAME: 5}
_UNRESTORABLE = (RRN, CARD)   # '[주민번호]'·'[카드]' — 복원하지 않는 한 기호

# 기호 번호는 4자리까지만 기호로 본다. '[전화01012345678]'처럼 번호를 품은 괄호를 보호 구간으로 두지 않게.
_TOKEN_RE = re.compile(r"\[(이름|전화|메일|차량)([1-9]\d{0,3})\]")


class MaskLeak(ProviderError):
    """가린 텍스트에 원래 값이 남아 있음 — 보내지 않는다."""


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
    """이름 사전 → 찾기 정규식(2자 이상만). 가림(Masker)과 검사 문구 지우기가 같은 규칙을 쓰게 공개한다.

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


def _key(kind: str, value: str) -> str:
    # 같은 번호의 하이픈 유무 차이는 같은 값으로 본다.
    if kind in (PHONE, CAR, RRN):
        return re.sub(r"[^0-9가-힣]", "", value)
    if kind == EMAIL:
        return value.lower()
    if kind == NAME:
        # 띄어 쓴 한글 이름('가 상 육')은 붙여 쓴 이름과 같은 기호를 받는다.
        core = _hangul_core(value)
        return core if core is not None else value
    return value


class Masker:
    """한 요청 동안 쓰는 가림기. 같은 값은 같은 기호를 받는다."""

    def __init__(self, names: Iterable[str] = ()):
        cleaned = {n.strip() for n in names if n and len(n.strip()) >= 2}
        self._names = sorted(cleaned, key=len, reverse=True)   # 긴 이름 먼저
        self._name_re = name_pattern(self._names)
        self._symbol_of: dict[tuple[str, str], str] = {}   # (종류, 정규화 값) → 기호
        self._value_of: dict[str, str] = {}                # 기호 → 처음 본 원래 값
        self._originals: set[str] = set()                  # assert_clean용 원래 값
        self._next: dict[str, int] = {k: 1 for k in _RESTORABLE}
        self._reserved: set[str] = set()                   # 원문에 이미 있던 기호 꼴 문자열
        self._counts: dict[str, int] = {}

    # ---- 공개 ----------------------------------------------------------------

    @property
    def counts(self) -> dict[str, int]:
        """종류별 가린 횟수(값은 담지 않는다)."""
        return dict(self._counts)

    def reserve(self, texts: Iterable[str]) -> None:
        """여러 텍스트를 가리기 전에 원문 속 '[이름1]' 같은 문자열을 미리 피해 둔다."""
        for t in texts:
            for m in _TOKEN_RE.finditer(t or ""):
                self._reserved.add(m.group(0))

    def mask(self, text: str) -> str:
        if not text:
            return text
        self.reserve([text])
        spans = self._find(text)
        out: list[str] = []
        pos = 0
        for start, end, kind, value in spans:
            out.append(text[pos:start])
            out.append(self._symbol(kind, value))
            self._originals.add(value)
            self._counts[kind] = self._counts.get(kind, 0) + 1
            pos = end
        out.append(text[pos:])
        return "".join(out)

    def unmask(self, text: str) -> str:
        """이 가림기가 만든 기호만 되돌린다. 모르는 기호·주민번호는 그대로 둔다."""
        if not text:
            return text
        return _TOKEN_RE.sub(lambda m: self._value_of.get(m.group(0), m.group(0)), text)

    def assert_clean(self, text: str) -> None:
        """보낼 텍스트에 개인정보가 남았으면 MaskLeak. 메시지에 값은 넣지 않는다."""
        if not text:
            return
        # 기호 안의 글자(예: 이름이 '전화')는 원래 값으로 치지 않는다.
        bare = _TOKEN_RE.sub("\x00", text)
        for k in _UNRESTORABLE:
            bare = bare.replace(f"[{k}]", "\x00")
        for value in self._originals:
            if value and value in bare:
                raise MaskLeak("가린 뒤에도 개인정보 원래 값이 남아 있어 외부 모델로 보내지 않았습니다")
        found = self._find(text)
        if found:
            kinds = sorted({k for _, _, k, _ in found}, key=_PRIORITY.get)
            raise MaskLeak(
                f"가린 뒤에도 개인정보({', '.join(kinds)})가 남아 있어 외부 모델로 보내지 않았습니다"
            )

    # ---- 내부 ----------------------------------------------------------------

    def _find(self, text: str) -> list[tuple[int, int, str, str]]:
        cands: list[tuple[int, int, str, str]] = []
        for kind, pat in _PATTERNS:
            for m in pat.finditer(text):
                cands.append((m.start(), m.end(), kind, m.group(0)))
        if self._name_re is not None:
            for m in self._name_re.finditer(text):
                cands.append((m.start(), m.end(), NAME, m.group(0)))
        # 원문에 있던 기호 꼴 문자열 안은 건드리지 않는다(예: 이름이 '전화'일 때).
        protected = [(m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]
        for k in _UNRESTORABLE:
            protected += [(m.start(), m.end()) for m in re.finditer(re.escape(f"[{k}]"), text)]
        cands.sort(key=lambda c: (c[0], -(c[1] - c[0]), _PRIORITY[c[2]]))
        chosen: list[tuple[int, int, str, str]] = []
        last_end = 0
        for c in cands:
            if c[0] < last_end:
                continue
            if any(c[0] < pe and ps < c[1] for ps, pe in protected):
                continue
            chosen.append(c)
            last_end = c[1]
        return chosen

    def _symbol(self, kind: str, value: str) -> str:
        if kind in _UNRESTORABLE:
            return f"[{kind}]"
        key = (kind, _key(kind, value))
        sym = self._symbol_of.get(key)
        if sym is None:
            while True:
                if self._next[kind] > 9999:   # _TOKEN_RE가 알아보는 범위를 넘으면 복원하지 못한다
                    raise ProviderError("가릴 값이 너무 많아 외부 모델로 보내지 않았습니다")
                sym = f"[{kind}{self._next[kind]}]"
                self._next[kind] += 1
                if sym not in self._reserved:
                    break
            self._symbol_of[key] = sym
            self._value_of[sym] = value
        return sym
