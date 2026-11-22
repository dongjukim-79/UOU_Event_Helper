"""CLI 출력 줄 → AI 작업 화면 글(app.llm.progress). CLIProvider._run이 줄마다 feed(stream, line)를 부른다.

사건 이름은 설치된 판(claude 2.1.173 · codex 0.155.0, 2026-11-22)에서 짧은 실제 호출로 확인했다.
- claude `-p --output-format stream-json --verbose --include-partial-messages`:
  {"type":"system","subtype":"init","model":…} · {"type":"system","subtype":"status","status":"requesting"} ·
  {"type":"stream_event","event":{"type":"content_block_start"|"content_block_delta"|…}} (델타: thinking_delta·
  text_delta) · {"type":"assistant",…}(블록 통째) · {"type":"result","duration_ms","usage",…}.
- codex `exec --json`: thread.started · turn.started · item.started/item.completed(item.type: reasoning·
  agent_message·command_execution·error …) · turn.completed(usage) · turn.failed · error.
생각(thinking·reasoning) 내용은 보이지 않고 '생각하는 중…' 한 줄만 고쳐 쓴다. 표준 오류 줄은 원문 그대로 보인다.
해석하지 못한 줄도 그대로 보인다(작업 화면은 참고용 — 결과 해석은 기존 parse_output이 한다).
"""
from __future__ import annotations

import json
import time
from typing import Any

from app.llm.progress import ConsoleWriter

_MAX_RAW = 500   # 해석 못 한 줄·오류 원문 한 줄의 최대 길이


def _clip(s: str) -> str:
    s = s.rstrip()
    return s if len(s) <= _MAX_RAW else s[:_MAX_RAW] + "…"


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def finish_line(secs: float | None, tokens_in: int | None, tokens_out: int | None) -> str:
    """'마무리 — 12초 · 토큰 입력 5,000 · 출력 300'."""
    parts: list[str] = []
    if secs is not None:
        parts.append(f"{secs:.0f}초")
    if tokens_in or tokens_out:
        parts.append(f"토큰 입력 {tokens_in or 0:,} · 출력 {tokens_out or 0:,}")
    return "마무리 — " + " · ".join(parts) if parts else "마무리"


class Narrator:
    """기본: 표준 출력은 보이지 않고(끝에 한꺼번에 오는 JSON), 표준 오류 줄만 보인다."""

    def __init__(self, w: ConsoleWriter) -> None:
        self.w = w
        self.started = time.monotonic()
        self._think_shown = -1

    def feed(self, stream: str, line: str) -> None:
        if stream == "stderr":
            if line.strip():
                self.w.line(_clip(line))
            return
        self.stdout(line)

    def stdout(self, line: str) -> None:   # noqa: B027 — 기본은 보이지 않음
        pass

    def thinking(self) -> None:
        secs = int(time.monotonic() - self.started)
        if secs != self._think_shown:      # 같은 초 안의 델타는 고쳐 쓰지 않는다
            self._think_shown = secs
            self.w.status(f"생각하는 중… ({secs}초)")

    def raw(self, line: str) -> None:
        if line.strip():
            self.w.line(_clip(line))


class ClaudeNarrator(Narrator):
    def __init__(self, w: ConsoleWriter) -> None:
        super().__init__(w)
        self._saw_delta = False

    def stdout(self, line: str) -> None:
        s = line.strip()
        if not s:
            return
        try:
            obj = json.loads(s)
        except ValueError:
            self.raw(s)
            return
        if not isinstance(obj, dict):
            return
        t = obj.get("type")
        if t == "system":
            sub = obj.get("subtype")
            if sub == "init":
                model = obj.get("model")
                self.w.line(f"클로드 시작 (모델 {model})" if model else "클로드 시작")
            elif sub == "status" and obj.get("status") == "requesting":
                self.w.status("AI에게 요청을 보내는 중…")
            elif isinstance(sub, str) and "retry" in sub:
                self.w.line("AI 서버 응답이 늦어 다시 시도하는 중…")
        elif t == "stream_event":
            self._event(obj.get("event") or {})
        elif t == "assistant":
            if self._saw_delta:
                self._saw_delta = False
                return
            # 부분 메시지가 없는 판·그림 요청 — 블록 통째로 보인다
            for b in ((obj.get("message") or {}).get("content") or []):
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text"):
                    self.w.text(str(b["text"]))
                    self.w.end()
                elif b.get("type") in ("thinking", "redacted_thinking"):
                    self.thinking()
        elif t == "result":
            if obj.get("is_error"):
                self.w.line("오류: " + _clip(str(obj.get("result") or obj.get("subtype") or "")))
                return
            u = obj.get("usage") or {}
            tin = _int(u.get("input_tokens")) + _int(u.get("cache_creation_input_tokens")) \
                + _int(u.get("cache_read_input_tokens"))
            ms = obj.get("duration_ms")
            secs = ms / 1000 if isinstance(ms, (int, float)) else time.monotonic() - self.started
            self.w.line(finish_line(secs, tin, _int(u.get("output_tokens"))))
        elif t == "rate_limit_event":
            info = obj.get("rate_limit_info") or {}
            if info.get("status") not in (None, "allowed", "allowed_warning"):
                self.w.line("사용 한도 알림: " + str(info.get("status")))

    def _event(self, ev: dict) -> None:
        et = ev.get("type")
        if et == "message_start":
            self._saw_delta = False
        elif et == "content_block_start":
            cb = ev.get("content_block") or {}
            if cb.get("type") in ("thinking", "redacted_thinking"):
                self.thinking()
            elif cb.get("type") == "tool_use":
                self.w.line(f"도구 사용: {cb.get('name') or ''}")
        elif et == "content_block_delta":
            d = ev.get("delta") or {}
            dt = d.get("type")
            if dt in ("thinking_delta", "signature_delta"):
                self.thinking()
            elif dt == "text_delta":
                self._saw_delta = True
                self.w.text(str(d.get("text") or ""))
        elif et == "content_block_stop":
            self.w.end()


class CodexNarrator(Narrator):
    def stdout(self, line: str) -> None:
        s = line.strip()
        if not s:
            return
        try:
            obj = json.loads(s)
        except ValueError:
            self.raw(s)
            return
        if not isinstance(obj, dict):
            return
        t = obj.get("type")
        item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
        it = item.get("type")
        if t == "thread.started":
            self.w.line("코덱스 시작")
        elif t == "turn.started":
            self.thinking()
        elif t == "item.started":
            if it == "command_execution":
                self.w.line("명령 실행: " + _clip(str(item.get("command") or "")))
            elif it == "reasoning":
                self.thinking()
        elif t == "item.completed":
            if it == "reasoning":
                self.thinking()
            elif it == "agent_message":
                self.w.text(str(item.get("text") or ""))
                self.w.end()
            elif it == "error":
                self.w.line("알림: " + _clip(str(item.get("message") or "")))
            elif it in ("mcp_tool_call", "web_search", "file_change"):
                self.w.line(f"도구 사용: {item.get('tool') or it}")
        elif t == "turn.completed":
            u = obj.get("usage") or {}
            self.w.line(finish_line(time.monotonic() - self.started,
                                    _int(u.get("input_tokens")), _int(u.get("output_tokens"))))
        elif t == "turn.failed":
            err = obj.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else err
            self.w.line("실패: " + _clip(str(msg or "")))
        elif t == "error":
            self.w.line("오류: " + _clip(str(obj.get("message") or "")))


def codex_events_text(out: str) -> str | None:
    """codex --json 출력의 마지막 agent_message 글(결과 파일이 없을 때 대신 쓴다)."""
    found: str | None = None
    for line in out.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        item = obj.get("item") if isinstance(obj, dict) else None
        if isinstance(item, dict) and obj.get("type") == "item.completed" and item.get("type") == "agent_message":
            found = str(item.get("text") or "")
    return found


def codex_events_error(out: str) -> str | None:
    """codex --json 출력의 마지막 실패 글(turn.failed·error)."""
    found: str | None = None
    for line in out.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") == "turn.failed":
            err = obj.get("error")
            found = str((err.get("message") if isinstance(err, dict) else err) or "") or found
        elif obj.get("type") == "error" and obj.get("message"):
            found = str(obj["message"])
    return found
