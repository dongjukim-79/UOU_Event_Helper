"""지침 파일 읽기·구획 고르기·자리표시자 엄격 치환(docs/stage2-design.md 2-2).

자리표시자 문법은 ReportAI(github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의
`{{이름}}`과 같다. 다만 ReportAI는 빠진 자리표시자를 빈 문자열로 바꾸지만, 여기서는 **오류로 멈춘다**.

지침 파일 형식:
- 맨 앞의 HTML 주석 하나는 머리 주석(출처 표기 등)이라 벗기고 AI에게 보내지 않는다.
- `<!-- section: 키 | 키2 -->` 줄부터 다음 구획 줄 또는 `<!-- /section -->`까지는 조건부 구획이다.
  고른 키 중 하나라도 있으면 넣고, 없으면 뺀다. 구획 줄 자체는 결과에 남지 않는다.
- `{{이름}}`은 값으로 한 번에 바꾼다. 값 안의 `{{…}}`는 다시 치환하지 않는다(사용자 문자열 보호).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

_HEADER_RE = re.compile(r"\A\s*<!--.*?-->[ \t]*\n?", re.S)
_SECTION_LINE_RE = re.compile(r"^\s*<!--\s*(/section|section:(.*?))\s*-->\s*$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_BLANKS_RE = re.compile(r"\n{3,}")

ValueFilter = Callable[[str], str]


class PromptError(ValueError):
    """지침 조립 실패. 조용히 비우거나 건너뛰지 않고 멈춘다."""


class MissingPlaceholderError(PromptError):
    """값이 주어지지 않은 자리표시자가 있다."""

    def __init__(self, names: Iterable[str], where: str = ""):
        self.names = sorted(set(names))
        loc = f" ({where})" if where else ""
        super().__init__(f"지침 자리표시자 값이 없습니다{loc}: {', '.join(self.names)}")


# ---- 파일 ---------------------------------------------------------------------

def strip_header(text: str) -> str:
    """맨 앞 HTML 주석(머리 주석) 하나를 벗긴다."""
    return _HEADER_RE.sub("", text, count=1)


@lru_cache(maxsize=128)
def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def prompt_path(rel: str) -> Path:
    p = (PROMPTS_DIR / rel).resolve()
    if not p.is_relative_to(PROMPTS_DIR):
        raise PromptError(f"지침 파일 경로가 지침 폴더 밖입니다: {rel}")
    return p


def read_prompt(rel: str) -> str:
    """`prompts/` 아래 지침 파일을 머리 주석을 벗겨 읽는다. 없으면 PromptError."""
    p = prompt_path(rel)
    if not p.is_file():
        raise PromptError(f"지침 파일이 없습니다: prompts/{rel}")
    return strip_header(_read(str(p)))


def prompt_exists(rel: str) -> bool:
    return prompt_path(rel).is_file()


# ---- 조건부 구획 ---------------------------------------------------------------

def _parse_keys(raw: str) -> list[str]:
    keys = [k.strip() for k in raw.split("|")]
    if not keys or any(not k for k in keys):
        raise PromptError(f"구획 키가 비어 있습니다: '{raw.strip()}'")
    return keys


def section_keys(text: str) -> set[str]:
    """글 안 조건부 구획에 쓰인 키 전부."""
    out: set[str] = set()
    for line in text.splitlines():
        m = _SECTION_LINE_RE.match(line)
        if m and m.group(1) != "/section":
            out.update(_parse_keys(m.group(2)))
    return out


def is_section_line(line: str) -> bool:
    return bool(_SECTION_LINE_RE.match(line))


def select_sections(text: str, selected: Collection[str]) -> str:
    """고른 키의 구획만 남기고 구획 줄을 지운다. 빈 줄이 셋 이상 이어지면 둘로 줄인다."""
    chosen = set(selected)
    keep = True
    out: list[str] = []
    for line in text.splitlines():
        m = _SECTION_LINE_RE.match(line)
        if m:
            if m.group(1) == "/section":
                keep = True
            else:
                keep = any(k in chosen for k in _parse_keys(m.group(2)))
            continue
        if keep:
            out.append(line)
    joined = "\n".join(out)
    return _BLANKS_RE.sub("\n\n", joined).strip("\n")


# ---- 자리표시자 ---------------------------------------------------------------

def placeholders(text: str) -> list[str]:
    """글에 나오는 자리표시자 이름(나온 순서, 중복 없음)."""
    seen: dict[str, None] = {}
    for m in _PLACEHOLDER_RE.finditer(text):
        seen.setdefault(m.group(1), None)
    return list(seen)


def check_braces(text: str, where: str) -> None:
    """`{{`가 올바른 자리표시자의 시작이 아니면 오타로 보고 멈춘다."""
    starts = {m.start() for m in _PLACEHOLDER_RE.finditer(text)}
    for m in re.finditer(r"\{\{", text):
        if m.start() not in starts:
            snippet = text[m.start():m.start() + 30].splitlines()[0]
            raise PromptError(f"자리표시자 형식이 잘못됐습니다({where}): '{snippet}'")


def sanitize_value(value: str) -> str:
    """값에 고정 블록 표식 괄호가 들어 있으면 일반 대괄호로 바꾼다.

    사용자 입력(추가 지침·inputs 문자열)에 '〔표:예산〕' 같은 글자가 있으면 AI 원고에 가짜 표식이 생겨
    고정 블록 끼우기가 엉킨다. 표식은 지침 파일(골격)에만 있다.
    """
    return value.replace("〔", "[").replace("〕", "]")


_check_braces = check_braces   # 예전 이름


def to_text(value: object, name: str) -> str:
    if isinstance(value, bool):
        raise PromptError(f"자리표시자 '{name}' 값이 참·거짓입니다 — 문자열로 넘기세요")
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return str(value)
    raise PromptError(f"자리표시자 '{name}' 값의 형식을 쓸 수 없습니다: {type(value).__name__}")


def render(text: str, values: Mapping[str, object], *, where: str = "",
           value_filter: ValueFilter | None = None, raw: Collection[str] = (),
           keep_markers: Collection[str] = ()) -> str:
    """`{{이름}}`을 값으로 바꾼다.

    - 글에 나온 자리표시자 중 값이 없거나 None인 것이 있으면 MissingPlaceholderError.
    - 쓰지 않는 값이 남는 것은 허용한다(공통 값 묶음을 그대로 넘길 수 있게).
    - value_filter(값 거르개 — 지금은 쓰는 곳이 없다)를 모든 값에 먼저 적용한다. 그다음 표식 괄호를 바꾼다(sanitize_value).
      `raw`에 든 이름(조립기가 만든 골격 등)은 필터·괄호 바꿈을 건너뛴다.
    - `keep_markers`에 든 이름(검토·재작성의 원고 등)은 필터는 적용하되 괄호 바꿈만 건너뛴다 —
      원고 속 진짜 표식(〔표:개요〕 등)이 [표:개요]로 바뀌어 재작성본에서 사라지지 않게 한다.
    """
    check_braces(text, where or "지침")
    names = placeholders(text)
    missing = [n for n in names if values.get(n) is None]
    if missing:
        raise MissingPlaceholderError(missing, where)
    prepared: dict[str, str] = {}
    for n in names:
        s = to_text(values[n], n)
        if n not in raw:
            if value_filter is not None:
                s = value_filter(s)
            if n not in keep_markers:
                s = sanitize_value(s)
        prepared[n] = s
    return _PLACEHOLDER_RE.sub(lambda m: prepared[m.group(1)], text)
