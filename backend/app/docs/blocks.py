"""고정 블록 경계 주석(docs/stage2-design.md 2-3).

코드가 끼운 블록은 경계 주석으로 감싸 document.md에 남긴다.

    <!-- block:예산 sha=3f9a0c1d2e4b -->
    | 연번 | 항목 | … |
    <!-- /block -->

줄 단위 이름 칸(〔내빈:n〕·〔사회자〕·〔연락처〕)은 한 줄 안에서 감싼다.

    사회 <!-- block:사회자 sha=… -->가상학과 교수 홍길순<!-- /block -->

`sha`는 끼운 내용의 해시라, 블록 안을 사용자가 고쳤는지 안다. "표 다시 채우기"(2-7)는
경계 사이만 바꾸고 다른 줄은 건드리지 않는다. 미리보기·내보내기·검사 때는 주석을 벗긴다.
이 모듈은 형식(감싸기·찾기·벗기기·바꿔 끼우기)만 맡는다. 블록 내용을 만드는 것은 I(고정 블록) 단위다.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

CLOSE_TAG = "<!-- /block -->"
_OPEN = re.compile(r"<!-- block:(?P<name>[^\s>]+) sha=(?P<sha>[0-9a-f]{6,64}) -->")
# 주석만 있는 줄(블록형) — 줄째 지운다. 검사용(keep_lines)에서는 빈 줄로 남겨 줄 번호를 지킨다.
_TAG_LINE = re.compile(
    r"^[ \t]*<!-- (?:block:[^\s>]+ sha=[0-9a-f]{6,64}|/block) -->[ \t]*(?:\r?\n|$)", re.MULTILINE)
_TAG_ANY = re.compile(r"<!-- (?:block:[^\s>]+ sha=[0-9a-f]{6,64}|/block) -->")
_NAME_OK = re.compile(r"^[^\s>]+$")

SHA_LEN = 12


class BlockError(ValueError):
    """경계 주석 문제 — 메시지는 화면에 그대로 보여 줄 수 있는 한국어."""


class BlockMissing(BlockError):
    """경계 주석이 사용자 수정으로 사라짐 — 다시 채우기를 막는다."""


class BlockEdited(BlockError):
    """블록 안을 사용자가 고침 — 덮어쓰기 전에 확인을 받는다."""


def _norm(content: str) -> str:
    return content.replace("\r\n", "\n").strip("\n")


def block_sha(content: str) -> str:
    """끼운 내용의 해시(줄바꿈 형식과 앞뒤 빈 줄은 무시)."""
    return hashlib.sha256(_norm(content).encode("utf-8")).hexdigest()[:SHA_LEN]


def _check_name(name: str) -> None:
    if not _NAME_OK.match(name):
        raise BlockError(f"고정 블록 이름에 공백이나 '>'를 쓸 수 없습니다: {name!r}")


def wrap_block(name: str, content: str) -> str:
    """여러 줄 블록(표 등)을 경계 주석으로 감싼다. 끝에 줄바꿈은 붙이지 않는다."""
    _check_name(name)
    body = _norm(content)
    return f"<!-- block:{name} sha={block_sha(body)} -->\n{body}\n{CLOSE_TAG}"


def wrap_inline(name: str, content: str) -> str:
    """줄 단위 이름 칸을 한 줄 안에서 감싼다."""
    _check_name(name)
    body = _norm(content)
    if "\n" in body:
        raise BlockError(f"한 줄 블록에 줄바꿈이 있습니다: {name}")
    return f"<!-- block:{name} sha={block_sha(body)} -->{body}{CLOSE_TAG}"


@dataclass(frozen=True)
class Block:
    name: str
    sha: str            # 주석에 적힌 해시(끼울 때 내용)
    content: str        # 지금 경계 사이 내용
    start: int          # 여는 주석 시작 위치(문자 단위)
    end: int            # 닫는 주석 끝 위치
    inline: bool        # 한 줄 블록인지
    line: int           # 여는 주석이 있는 줄(1부터)

    @property
    def edited(self) -> bool:
        """끼운 뒤 블록 안을 누가 고쳤는지."""
        return block_sha(self.content) != self.sha


def find_blocks(markdown: str) -> list[Block]:
    """온전한(여는·닫는 주석이 짝이 맞는) 블록 목록. 짝이 깨진 여는 주석은 빼고 넘어간다."""
    out: list[Block] = []
    pos = 0
    while True:
        m = _OPEN.search(markdown, pos)
        if m is None:
            break
        close = markdown.find(CLOSE_TAG, m.end())
        nxt = _OPEN.search(markdown, m.end())
        if close < 0 or (nxt is not None and nxt.start() < close):
            # 닫는 주석이 없거나 다음 블록이 먼저 열림 — 이 여는 주석은 깨졌다
            pos = m.end()
            continue
        between = markdown[m.end():close]
        block_form = between.startswith("\n") or between.startswith("\r\n")
        if block_form:
            content = between[2:] if between.startswith("\r\n") else between[1:]
            # 닫는 주석 앞 줄바꿈 하나는 형식이다
            if content.endswith("\r\n"):
                content = content[:-2]
            elif content.endswith("\n"):
                content = content[:-1]
        else:
            content = between
        out.append(Block(
            name=m.group("name"), sha=m.group("sha"), content=content,
            start=m.start(), end=close + len(CLOSE_TAG), inline=not block_form,
            line=markdown.count("\n", 0, m.start()) + 1,
        ))
        pos = close + len(CLOSE_TAG)
    return out


def strip_block_comments(markdown: str, keep_lines: bool = False) -> str:
    """경계 주석을 벗긴다(미리보기·내보내기·검사용).

    keep_lines=True면 주석만 있던 줄을 빈 줄로 남겨 줄 번호가 document.md와 같게 한다
    (대조 결과를 눌러 해당 줄로 가야 하므로 검사는 이것을 쓴다).
    """
    if keep_lines:
        text = _TAG_LINE.sub(lambda m: "\n" if m.group(0).endswith("\n") else "", markdown)
    else:
        text = _TAG_LINE.sub("", markdown)
    return _TAG_ANY.sub("", text)


def replace_block(markdown: str, name: str, new_content: str, *, force: bool = False) -> str:
    """이름이 name인 블록의 경계 사이만 새 내용으로 바꾼다. 다른 줄은 그대로 둔다.

    같은 이름 블록이 여럿이면(〔내빈:n〕이 대본에 여러 번 나오는 경우) 모두 바꾼다.
    경계가 없으면 BlockMissing, 블록 안을 사용자가 고쳤고 force가 아니면 BlockEdited.
    """
    blocks = [b for b in find_blocks(markdown) if b.name == name]
    if not blocks:
        raise BlockMissing(f"'{name}' 블록의 경계 표시가 원고에서 사라져 다시 채울 수 없습니다. "
                           "표를 직접 고치거나 문서를 다시 생성하세요")
    if not force:
        edited = [b for b in blocks if b.edited]
        if edited:
            raise BlockEdited(f"'{name}' 블록 안을 고친 흔적이 있습니다({edited[0].line}행). "
                              "다시 채우면 고친 내용이 사라집니다")
    out = markdown
    for b in reversed(blocks):   # 뒤에서부터 바꿔야 앞 블록 위치가 그대로다
        wrapped = wrap_inline(name, new_content) if b.inline else wrap_block(name, new_content)
        out = out[:b.start] + wrapped + out[b.end:]
    return out
