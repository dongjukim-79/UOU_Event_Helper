"""AI 작업 화면(콘솔) — AI가 정리하는 동안 CLI가 내는 진행을 사람이 읽을 글로 모은다.

- 작업 관리자가 작업 본문을 돌릴 때 `bind(ConsoleLog())`로 '현재 작업 로그'를 contextvar에 넣는다.
  CLI 공급자·라우터는 `current()`가 있으면 거기에 쓴다 — 모듈마다 고칠 필요 없이 모든 AI 작업에 적용된다.
  작업 밖(설정의 [연결 시험] 등)에서는 `current()`가 None이라 아무것도 하지 않는다.
- 이 글은 로컬 화면(JobView.console)에만 간다. 파일·기록에 저장하지 않는다(개인정보).
- 줄은 최근 MAX_LINES줄·합계 약 MAX_CHARS자만 남기고 앞에서 버린다.
- 쓰는 쪽은 `writer()`로 손잡이를 받는다(한 AI 호출에 하나). 손잡이마다 '이어 쓰는 줄'을 따로 쥐므로
  한 작업 안에서 AI 호출이 겹쳐도 글이 서로 섞이지 않는다.
  - text(델타): AI가 쓰는 글을 마지막 글 줄에 이어 붙이고, 줄바꿈에서 새 줄을 연다.
  - status(글): '생각하는 중…' 같은 상태 줄 — 그 사이 글이 없었으면 같은 줄을 고쳐 쓴다.
  - line(글): 한 줄을 통째로 더한다(시작·마무리·오류 원문).
"""
from __future__ import annotations

import contextvars
import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

MAX_LINES = 200
MAX_CHARS = 30_000
_ELLIPSIS = "…"


class _Line:
    __slots__ = ("text",)

    def __init__(self, text: str = "") -> None:
        self.text = text


class ConsoleLog:
    """작업 하나의 작업 화면 버퍼(스레드 안전)."""

    def __init__(self, *, max_lines: int = MAX_LINES, max_chars: int = MAX_CHARS) -> None:
        self._lines: deque[_Line] = deque()
        self._lock = threading.Lock()
        self._max_lines = max_lines
        self._max_chars = max_chars
        self.seq = 0

    # ---- 읽기 ---------------------------------------------------------------
    def lines(self) -> list[str]:
        with self._lock:
            return [ln.text for ln in self._lines]

    def snapshot(self) -> tuple[list[str], int]:
        with self._lock:
            return [ln.text for ln in self._lines], self.seq

    def __bool__(self) -> bool:   # 빈 로그도 '있는' 로그다(if sink: 로 거르지 않게)
        return True

    # ---- 쓰기(손잡이가 부른다) ------------------------------------------------
    def writer(self) -> ConsoleWriter:
        return ConsoleWriter(self)

    def _new(self, text: str) -> _Line:
        ln = _Line(text)
        self._lines.append(ln)
        return ln

    def _changed(self) -> None:
        self.seq += 1
        while len(self._lines) > self._max_lines:
            self._lines.popleft()
        total = sum(len(ln.text) for ln in self._lines)
        while total > self._max_chars and len(self._lines) > 1:
            total -= len(self._lines.popleft().text)
        if total > self._max_chars and self._lines:
            # 줄바꿈 없는 아주 긴 글 한 줄 — 앞을 잘라 끝부분만 남긴다
            first = self._lines[0]
            first.text = _ELLIPSIS + first.text[-(self._max_chars - 1):]


class ConsoleWriter:
    """AI 호출 하나가 쓰는 손잡이."""

    def __init__(self, log: ConsoleLog) -> None:
        self._log = log
        self._text: _Line | None = None     # 이어 쓰는 글 줄
        self._status: _Line | None = None   # 고쳐 쓰는 상태 줄

    def text(self, delta: str) -> None:
        if not delta:
            return
        delta = delta.replace("\r\n", "\n").replace("\r", "\n")
        with self._log._lock:
            self._status = None
            for i, part in enumerate(delta.split("\n")):
                if i > 0:                       # 줄바꿈: 열린 줄을 닫는다. 열린 줄이 없으면 빈 줄(문단 사이)
                    if self._text is None:
                        self._log._new("")
                    self._text = None
                if part:
                    if self._text is None:
                        self._text = self._log._new("")
                    self._text.text += part
            self._log._changed()

    def end(self) -> None:
        """이어 쓰던 글 줄을 닫는다(글 덩어리 하나가 끝남 — 다음 글은 새 줄에서)."""
        with self._log._lock:
            self._text = None

    def status(self, text: str) -> None:
        with self._log._lock:
            if self._status is not None and any(ln is self._status for ln in self._log._lines):
                if self._status.text == text:
                    return
                self._status.text = text
            else:
                self._status = self._log._new(text)
            self._text = None
            self._log._changed()

    def line(self, text: str) -> None:
        with self._log._lock:
            self._status = None
            self._text = None
            for part in (text or "").replace("\r\n", "\n").split("\n"):
                self._log._new(part)
            self._log._changed()


_CURRENT: contextvars.ContextVar[ConsoleLog | None] = contextvars.ContextVar("uou_ai_console", default=None)


def current() -> ConsoleLog | None:
    """지금 작업의 작업 화면 로그. 작업 밖이면 None."""
    return _CURRENT.get()


def writer() -> ConsoleWriter | None:
    log = _CURRENT.get()
    return log.writer() if log is not None else None


@contextmanager
def bind(log: ConsoleLog | None) -> Iterator[ConsoleLog | None]:
    token = _CURRENT.set(log)
    try:
        yield log
    finally:
        _CURRENT.reset(token)
