"""CLI 공급자 — claude / codex / gemini 를 하위 프로세스로 부른다.

프롬프트는 표준 입력으로 넘긴다(명령줄 길이 제한·프로세스 목록 노출을 피함).
작업 폴더는 매 호출 새 빈 임시 폴더라서 모델 도구가 사용자 파일을 보지 못한다.

이미지 입력(D5, 2026-11-20 — 설치된 판 claude 2.1.173 · codex 0.155.0 · gemini 0.29.7의 --help로 확인):
- claude: `-p --input-format stream-json --output-format stream-json --verbose` — 표준 입력에 사용자 메시지
  한 줄(JSON)을 보내고 그 content에 image 블록(base64)을 넣는다. stream-json 입력은 stream-json 출력을,
  -p의 stream-json 출력은 --verbose를 요구한다. 출력의 마지막 {"type": "result"} 줄을 읽는다.
  글만 있는 요청은 1~5단계처럼 `--output-format json`에 글 표준 입력이다.
  작업 안(AI 작업 화면이 있는 때)에서 그 판이 알면 글·그림 요청 모두 `stream-json --verbose
  --include-partial-messages`로 부르고 같은 result 줄을 읽는다(LIVE_ARGS, 2026-11-22).
- codex: `exec -i <파일>` — 그림을 작업 폴더(임시)의 images/에 쓰고 파일마다 `-i 경로`를 붙인다.
- gemini: 그림을 작업 폴더의 images/에 쓰고 -p 문구에 `@images/<파일>` 참조를 넣고
  `--include-directories <images 폴더>`를 붙인다.
임시 그림 파일은 호출이 끝나면(성공·실패·취소 모두) 지운다 — 작업 폴더째 지워진다.
"""
from __future__ import annotations

import asyncio
import atexit
import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from collections.abc import Callable
from typing import Any

from app.llm import guide, progress
from app.llm.json_digest import DigestWriter
from app.llm.cli_progress import ClaudeNarrator, CodexNarrator, Narrator, codex_events_error, codex_events_text
from app.llm.base import (
    GenRequest, GenResult, ImagePart, Message, ProviderConfig, ProviderError, ProviderStatus, Usage, has_image,
)
from app.llm.openai_compat import finish

_BIN = {"cli_claude": "claude", "cli_codex": "codex", "cli_gemini": "gemini"}
# gemini -p 값은 표준 입력 뒤에 덧붙는다. 비대화식 모드를 켜려고 짧은 문구만 둔다.
_GEMINI_P = "위 입력에 답하세요."
# 그림 파일 확장자(작업 폴더 images/에 쓸 때)
_IMAGE_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
IMAGE_DIR = "images"
# [연결 시험]의 짧은 실제 호출(D7) — 로그인 여부를 본다
CHECK_PROMPT = "연결 시험입니다. '확인'이라고만 답하세요."
CHECK_TIMEOUT_S = 90.0
# 윈도우의 .cmd/.bat는 cmd.exe가 명령줄을 다시 해석한다(BatBadBut). 이 글자가 든 인자는 넘기지 않는다.
_CMD_UNSAFE = set('"&|<>^%!\r\n')

# ---- 사용자 MCP 서버 끄기(6단계 S17, 질문 4) -----------------------------------------------
# 앱이 띄우는 CLI는 사용자 전역 설정에 등록된 MCP 서버(업무 시스템 도구 등)를 되도록 불러오지 않는다.
# 그대로 두면 어느 모듈의 AI 작업에서든 모델이 사용자 MCP 도구를 부를 수 있다.
#   claude: --strict-mcp-config — --mcp-config로 준 서버만 쓴다(아무것도 주지 않음 → 0개).
#   codex : --ignore-user-config — $CODEX_HOME/config.toml(mcp_servers·plugins)을 읽지 않는다(인증은 그대로).
#           덧붙여 mcp_servers를 빈 표로 덮고, 앱 커넥터(apps)·플러그인 기능을 끈다.
#   gemini: --allowed-mcp-server-names <없는 이름> — 허용 목록이 비지 않으면 거기 없는 서버(사용자 settings·
#           mcp.serverCommand·확장이 더한 서버 모두)를 띄우지 않는다. 빈 목록은 '전부 허용'이라 쓰지 않는다.
#           -e none — 확장(자체 MCP 서버·문맥 파일을 가져올 수 있음)을 모두 끈다.
# 각 CLI가 이 인자를 아는지는 --help 출력으로 판별한다(로그인·모델 호출 없음). 모르는 판은 인자 없이 부른다
# (2026-11-20 — 사용자 MCP를 꼭 꺼야 했던 회계 연동 모듈을 뺐으므로 막지 않는다).
GEMINI_NO_MCP_NAME = "uou-event-helper-no-mcp"
MCP_OFF_ARGS: dict[str, list[str]] = {
    "cli_claude": ["--strict-mcp-config"],
    "cli_codex": ["--ignore-user-config",
                  "-c", "mcp_servers={}",
                  "-c", "features.apps=false",
                  "-c", "features.plugins=false"],
    "cli_gemini": ["--allowed-mcp-server-names", GEMINI_NO_MCP_NAME, "--extensions", "none"],
}
# 판별에 쓰는 --help 명령과, 그 출력에 모두 있어야 하는 문구.
_MCP_PROBE: dict[str, tuple[list[str], tuple[str, ...]]] = {
    "cli_claude": (["--help"], ("--strict-mcp-config",)),
    "cli_codex": (["exec", "--help"], ("--ignore-user-config", "--config")),
    "cli_gemini": (["--help"], ("--allowed-mcp-server-names", "--extensions")),
}
_PROBE_TIMEOUT_S = 20.0
# (실행 파일 경로, 크기, 수정 시각) → 지원 여부. CLI를 갱신하면 키가 바뀌어 다시 판별한다.
_MCP_SUPPORT_CACHE: dict[tuple[str, str, int, int], bool] = {}


def _probe_help(args: list[str]) -> str | None:
    """--help 출력(표준 출력+표준 오류). 실행하지 못하면 None. 로그인·네트워크 호출은 하지 않는 명령만 넘긴다."""
    check_cmd_args(args)
    try:
        r = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=_PROBE_TIMEOUT_S, **_SPAWN_KW)
    except (OSError, subprocess.SubprocessError, ProviderError):
        return None
    return (r.stdout or b"").decode("utf-8", "replace") + "\n" + (r.stderr or b"").decode("utf-8", "replace")


def _help_supports(kind: str, exe: str, probe: tuple[list[str], tuple[str, ...]] | None,
                   cache: dict[tuple[str, str, int, int], bool]) -> bool | None:
    """--help 출력에 needles가 모두 있는가. True/False, 판별 못 하면 None(캐시하지 않음)."""
    if probe is None:
        return False
    try:
        st = os.stat(exe)
        key: tuple[str, str, int, int] | None = (kind, exe, st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and key in cache:
        return cache[key]
    sub, needles = probe
    text = _probe_help([exe, *sub])
    if text is None:
        return None
    ok = all(n in text for n in needles)
    if key is not None:
        cache[key] = ok
    return ok


def mcp_off_supported(kind: str, exe: str) -> bool | None:
    """이 CLI 판이 사용자 MCP 서버를 끄는 인자를 아는가. True/False, 판별 못 하면 None(캐시하지 않음)."""
    return _help_supports(kind, exe, _MCP_PROBE.get(kind), _MCP_SUPPORT_CACHE)


# ---- 실시간 출력(AI 작업 화면, app.llm.progress) ----------------------------------------------
# 기다리는 동안 무엇을 하는지 보이게, 줄 단위 사건을 내는 출력 형식으로 부른다(--help로 판별·캐시).
#   claude: --output-format stream-json --verbose --include-partial-messages (결과는 마지막 result 줄)
#   codex : exec --json (JSONL 사건. 결과는 지금처럼 --output-last-message 파일)
#   gemini: 이번엔 바꾸지 않는다(--output-format json) — 화면은 '기다리는 중 n초'만.
# 모르는 판이면 지금처럼 부른다.
LIVE_ARGS: dict[str, list[str]] = {
    "cli_claude": ["--output-format", "stream-json", "--verbose", "--include-partial-messages"],
    "cli_codex": ["--json"],
}
_LIVE_PROBE: dict[str, tuple[list[str], tuple[str, ...]]] = {
    "cli_claude": (["--help"], ("--include-partial-messages", "stream-json", "--verbose")),
    "cli_codex": (["exec", "--help"], ("--json",)),
}
_LIVE_SUPPORT_CACHE: dict[tuple[str, str, int, int], bool] = {}


def live_output_supported(kind: str, exe: str) -> bool | None:
    """이 CLI 판이 실시간 사건 출력(LIVE_ARGS)을 아는가."""
    return _help_supports(kind, exe, _LIVE_PROBE.get(kind), _LIVE_SUPPORT_CACHE)


def check_cmd_args(args: list[str], platform: str = sys.platform) -> None:
    """윈도우에서 배치 파일로 실행할 때 cmd.exe가 해석할 글자가 인자에 있으면 거부한다."""
    if platform != "win32" or not args or not args[0].lower().endswith((".cmd", ".bat")):
        return
    for a in args[1:]:
        if any(ch in _CMD_UNSAFE for ch in a):
            raise ProviderError(
                "윈도우 명령 파일(.cmd)로 설치된 CLI에 특수문자가 든 값을 넘길 수 없어 실행하지 않았습니다. "
                "모델 이름이나 임시 폴더 경로에 \" & | < > ^ % ! 가 있는지 확인하세요."
            )


# 프로세스 트리째 끝낼 수 있게 CLI를 새 프로세스 그룹으로 띄운다(stage2-design 7-4).
# CLI(node 등)가 띄운 손자 프로세스까지 남기지 않으려는 것이다.
if sys.platform == "win32":
    _SPAWN_KW: dict[str, Any] = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    _SPAWN_KW = {"start_new_session": True}
_KILL_WAIT_S = 5.0          # kill 뒤 프로세스를 거두기까지 기다리는 최대 시간
# 살아 있는 CLI 프로세스 pid — 새 그룹이라 터미널 Ctrl+C가 닿지 않으므로 앱이 끝날 때 함께 끝낸다.
_LIVE: set[int | None] = set()


def _signal_tree(pid: int | None) -> None:
    """pid와 그 자손을 모두 끝낸다(이미 끝났으면 조용히 넘어간다). pid가 없으면(시험용 가짜) 넘어간다."""
    if not pid:
        return
    if sys.platform == "win32":
        # .cmd 심(cmd.exe) 아래의 node 본체까지 끝내려면 트리째 끝내야 한다.
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(pid, signal.SIGKILL)   # start_new_session이라 그룹 id = pid
    except (ProcessLookupError, PermissionError):
        pass


def kill_live() -> None:
    """앱이 끝날 때 남은 CLI 프로세스 트리를 끝낸다."""
    for pid in list(_LIVE):
        _signal_tree(pid)
    _LIVE.clear()


atexit.register(kill_live)


async def _kill(proc: asyncio.subprocess.Process) -> None:
    """자식 프로세스 트리를 끝내고 거둔다.

    거두는 중에 취소가 들어와도 끝까지(최대 _KILL_WAIT_S초) 거둔 뒤 CancelledError를 다시 낸다 —
    취소 요청을 삼키지 않는다(시간 초과 경로에서도 일반 실패로 바뀌지 않게).
    """
    cancelled = False

    async def settle(aw: Any, limit: float) -> None:
        """aw가 끝날 때까지(최대 limit초) 기다린다. 그 사이 들어온 취소는 기억만 해 둔다."""
        nonlocal cancelled
        fut = asyncio.ensure_future(aw)
        deadline = time.monotonic() + limit
        while not fut.done():
            left = deadline - time.monotonic()
            if left <= 0:
                return
            try:
                await asyncio.wait({fut}, timeout=left)   # fut 자체는 취소하지 않는다
            except asyncio.CancelledError:
                cancelled = True

    pid = getattr(proc, "pid", None)
    if sys.platform == "win32":
        await settle(asyncio.to_thread(_signal_tree, pid), 15.0)   # taskkill이 루프를 막지 않게
    else:
        _signal_tree(pid)
    try:
        proc.kill()                      # 그룹 신호가 막혔을 때를 대비해 직계 자식에도 보낸다
    except ProcessLookupError:
        pass
    await settle(proc.wait(), _KILL_WAIT_S)
    _LIVE.discard(pid)
    if cancelled:
        raise asyncio.CancelledError


def render_prompt(req: GenRequest, *, include_system: bool) -> str:
    """대화를 텍스트 하나로 펼친다(이미지 부분은 빼고). 시스템 지시 옵션이 없는 CLI는 앞에 붙인다."""
    head: list[str] = []
    tail: list[str] = []
    if include_system and req.system:
        head.append(f"[지시]\n{req.system}")
    if include_system and req.json_schema is not None:
        tail.append("[출력 형식]\n다음 JSON 스키마를 따르는 JSON 하나만 출력하세요.\n"
                    + json.dumps(req.json_schema, ensure_ascii=False))
    if len(req.messages) == 1 and req.messages[0].role == "user":
        body = [req.messages[0].text()] if not head else [f"[사용자]\n{req.messages[0].text()}"]
    else:
        body = [f"[{'사용자' if m.role == 'user' else '어시스턴트'}]\n{m.text()}" for m in req.messages]
    return "\n\n".join(head + body + tail)


def request_images(req: GenRequest) -> list[ImagePart]:
    """요청의 이미지 부분(메시지 순서대로)."""
    out: list[ImagePart] = []
    for m in req.messages:
        if isinstance(m.content, list):
            out += [p for p in m.content if isinstance(p, ImagePart)]
    return out


def write_images(req: GenRequest, workdir: Path) -> list[Path]:
    """이미지 부분을 workdir/images/image_N.<확장자>로 쓴다(codex·gemini). 없으면 빈 목록(폴더도 안 만든다)."""
    images = request_images(req)
    if not images:
        return []
    folder = workdir / IMAGE_DIR
    folder.mkdir(exist_ok=True)
    paths: list[Path] = []
    for i, img in enumerate(images, 1):
        try:
            raw = base64.b64decode(img.data_b64, validate=True)
        except (ValueError, TypeError):
            raise ProviderError("이미지 자료(base64)를 읽지 못했습니다") from None
        path = folder / f"image_{i}{_IMAGE_EXT[img.media_type]}"
        path.write_bytes(raw)
        paths.append(path)
    return paths


def remove_images(workdir: Path) -> None:
    """임시 그림 파일을 지운다(작업 폴더째 지워지기 전에 먼저 — 남은 프로세스가 붙잡아도 그림은 남기지 않게)."""
    folder = workdir / IMAGE_DIR
    if not folder.is_dir():
        return
    for f in folder.iterdir():
        try:
            f.unlink()
        except OSError:
            pass
    try:
        folder.rmdir()
    except OSError:
        pass


def claude_stream_input(req: GenRequest) -> str:
    """claude --input-format stream-json 표준 입력 — 사용자 메시지 한 줄. 글(지시·대화 펼친 것) 뒤에 image 블록."""
    content: list[dict[str, Any]] = [{"type": "text", "text": render_prompt(req, include_system=True)}]
    for img in request_images(req):
        content.append({"type": "image",
                        "source": {"type": "base64", "media_type": img.media_type, "data": img.data_b64}})
    line = {"type": "user", "message": {"role": "user", "content": content}}
    return json.dumps(line, ensure_ascii=False) + "\n"


def stream_result(out: str) -> dict | None:
    """stream-json 출력에서 마지막 {"type": "result"} 줄."""
    found: dict | None = None
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            found = obj
    return found


# ---- 실패 안내(쉬운 말) ------------------------------------------------------------------
# 생성 작업이 실패하면 화면(진행 표시)은 ProviderError 글을 그대로 보여 준다. 원인별 쉬운 안내를 앞에 두고,
# CLI 원문은 DETAIL_SEP 뒤에 붙인다(화면은 그 뒤를 접힌 '자세히'로 보여 준다). 원문은 e.raw에도 남긴다.
DETAIL_SEP = " — 자세히: "
_LIMIT_WORDS = ("usage limit", "rate limit", "rate_limit", "ratelimit", "quota", "429", "too many requests",
                "overloaded", "limit reached", "resource_exhausted", "credit balance", "한도")


def _strip_label(line: str | None, label: str) -> str:
    """guide 문구에서 머리말('로그인:')을 떼고, 명령을 감싼 역따옴표는 작은따옴표로 바꾼다
    (진행 표시는 글자 그대로 보여 주므로 역따옴표가 낯설게 보인다)."""
    return re.sub(r"`([^`]+)`", r"'\1'", (line or "").removeprefix(label).strip())


def friendly_error(kind: str, raw: str, *, cause: str | None = None, timeout_s: float | None = None) -> ProviderError:
    """CLI 실패 원문을 원인별 쉬운 안내로 바꾼 ProviderError. cause: 'missing'·'timeout'·None(원문으로 판별).

    로그인 판별 낱말·로그인/설치 안내 문구는 설정의 [연결 시험]과 같은 것(app.llm.guide)을 쓴다."""
    name = guide.CLI_NAMES.get(kind, "AI 프로그램")
    low = (raw or "").lower()
    if cause == "missing":
        how = _strip_label(guide.INSTALL.get(kind), "설치:")
        head = (f"{name} 프로그램을 이 컴퓨터에서 찾지 못했습니다. {how} "
                "설치한 뒤 설정 화면의 [연결 시험]으로 확인하세요.").replace("  ", " ")
    elif cause == "timeout":
        secs = f"({int(timeout_s)}초)" if timeout_s else ""
        head = (f"AI가 정해진 시간{secs} 안에 답하지 않아 멈췄습니다. 잠시 뒤 다시 만들어 보세요. "
                "자주 그러면 설정 화면에서 이 공급자의 응답 시간을 늘리세요.")
    elif any(w in low for w in _LIMIT_WORDS):
        head = (f"{name} 사용 한도에 걸렸거나 AI 서버가 붐빕니다. 한도가 풀릴 때까지 기다렸다가 다시 만들거나, "
                "설정 화면에서 다른 공급자를 고르세요.")
    elif guide.looks_like_login_error(raw):
        how = _strip_label(guide.LOGIN.get(kind), "로그인:") or guide.API_GUIDE
        head = f"{name} 로그인이 필요합니다. {how} ([연결 시험]은 설정 화면에 있습니다.) 그다음 다시 만들어 보세요."
    else:
        head = (f"{name} 실행이 실패했습니다. 잠시 뒤 다시 만들어 보고, 계속되면 설정 화면의 [연결 시험]으로 "
                "확인하세요.")
    err = ProviderError(f"{head}{DETAIL_SEP}{raw}" if raw else head)
    err.raw = raw   # type: ignore[attr-defined]
    err.cause = cause   # type: ignore[attr-defined]
    err.timeout_s = timeout_s   # type: ignore[attr-defined]
    return err


def check_hint(kind: str, raw: str, *, cause: str | None = None, timeout_s: float | None = None) -> str:
    """[연결 시험] 결과 줄의 쉬운 안내 + DETAIL_SEP + 원문. 화면은 원문을 접힌 '자세히'로 보여 준다.

    원인 판별은 friendly_error와 같다(한도·로그인·시간 초과·설치 안 됨). 설치·로그인 방법은 결과 아래
    guide 줄에 따로 나오므로 여기서는 '아래 방법'만 가리킨다."""
    name = guide.CLI_NAMES.get(kind, "AI 프로그램")
    low = (raw or "").lower()
    if cause == "missing":
        head = f"{name} 프로그램을 이 컴퓨터에서 찾지 못했습니다. 아래 방법으로 설치한 뒤 [연결 시험]을 다시 누르세요."
    elif cause == "timeout":
        secs = f"({int(timeout_s)}초)" if timeout_s else ""
        head = f"시험 질문에 정해진 시간{secs} 안에 답이 오지 않았습니다. 잠시 뒤 [연결 시험]을 다시 누르세요."
    elif any(w in low for w in _LIMIT_WORDS):
        head = f"{name} 사용 한도에 걸렸거나 AI 서버가 붐빕니다. 한도가 풀린 뒤 다시 시험하거나 다른 공급자를 고르세요."
    elif guide.looks_like_login_error(raw):
        head = f"{name} 로그인이 필요합니다. 아래 방법으로 로그인한 뒤 [연결 시험]을 다시 누르세요."
    else:
        head = f"{name} 시험 질문이 실패했습니다. 잠시 뒤 다시 시험하고, 계속되면 아래 방법을 확인하세요."
    return f"{head}{DETAIL_SEP}{raw}" if raw else head


def raw_error(e: BaseException) -> str:
    """ProviderError의 CLI 원문(쉬운 안내를 붙이기 전). 없으면 글 전체."""
    return str(getattr(e, "raw", None) or e)


LineCallback = Callable[[str, str], None]
_READ_CHUNK = 65536


async def _communicate(proc: Any, data: bytes, on_line: LineCallback | None) -> tuple[bytes, bytes]:
    """proc.communicate와 같되 표준 출력·표준 오류를 줄 단위로 on_line에 넘긴다.

    표준 입력 쓰기·두 출력 읽기를 동시에 돌린다(입력이 커도·출력이 커도 교착 없음). 아주 긴 한 줄(수 MB의
    result 줄)도 StreamReader 줄 길이 제한에 걸리지 않게 덩어리로 읽어 직접 나눈다.
    """
    async def feed() -> None:
        w = proc.stdin
        if w is None:
            return
        try:
            if data:
                w.write(data)
                await w.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass                          # CLI가 입력을 다 읽기 전에 끝남 — 종료 코드로 판단한다
        finally:
            try:
                w.close()
            except (BrokenPipeError, ConnectionResetError, RuntimeError):
                pass

    async def pump(reader: Any, name: str) -> bytes:
        if reader is None:
            return b""
        chunks: list[bytes] = []
        pending = bytearray()
        while True:
            chunk = await reader.read(_READ_CHUNK)
            if not chunk:
                break
            chunks.append(chunk)
            if on_line is None:
                continue
            start = len(pending)
            pending += chunk
            idx = pending.find(b"\n", start)
            cut = 0
            while idx != -1:
                _emit(name, bytes(pending[cut:idx]))
                cut = idx + 1
                idx = pending.find(b"\n", cut)
            if cut:
                del pending[:cut]
        if on_line is not None and pending:
            _emit(name, bytes(pending))
        return b"".join(chunks)

    def _emit(name: str, raw: bytes) -> None:
        try:
            on_line(name, raw.decode("utf-8", "replace").rstrip("\r"))   # type: ignore[misc]
        except Exception:   # noqa: BLE001 — 작업 화면 오류가 AI 호출을 멈추지 않게
            pass

    _, out, err = await asyncio.gather(feed(), pump(proc.stdout, "stdout"), pump(proc.stderr, "stderr"))
    await proc.wait()
    return out, err


class CLIProvider:
    def __init__(self, config: ProviderConfig, secret: str | None = None):
        if config.kind not in _BIN:
            raise ProviderError(f"CLI 공급자 종류가 아닙니다: {config.kind}")
        self.config = config
        self._bin = _BIN[config.kind]

    def _exe(self) -> str:
        # 윈도우의 claude.cmd 같은 확장자도 which가 찾아 준다.
        path = shutil.which(self._bin)
        if not path:
            raise friendly_error(self.config.kind, f"{self._bin} CLI가 설치돼 있지 않습니다", cause="missing")
        return path

    def build_args(self, exe: str, req: GenRequest, workdir: Path,
                   *, mcp_off: bool = True, live: bool = False) -> tuple[list[str], str, Path | None]:
        """(인자 목록, 표준 입력, 결과 파일) — 결과 파일은 codex만 쓴다.

        이미지 부분이 있으면 codex·gemini는 workdir/images/에 그림 파일을 쓴다(D5). 지우는 것은 부른 쪽(generate).
        mcp_off: 사용자 MCP 서버를 끄는 인자(MCP_OFF_ARGS)를 넣는다(S17). claude는 늘 넣는다.
        False는 그 인자를 모르는 낮은 판을 인자 없이 부를 때다.
        live: 실시간 사건 출력(LIVE_ARGS)으로 부른다 — 그 판이 아는 경우만(generate가 --help로 정한다).
        """
        model = self.config.model
        if self.config.kind == "cli_claude":
            images = has_image(req)
            args = [exe, "-p"]
            if live:
                if images:
                    args += ["--input-format", "stream-json"]
                args += LIVE_ARGS["cli_claude"]
            elif images:
                # stream-json 입력은 stream-json 출력을, -p의 stream-json 출력은 --verbose를 요구한다(2.1.173 확인)
                args += ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
            else:
                args += ["--output-format", "json"]
            args += ["--tools", "",                     # 내장 도구 전부 끔
                     *MCP_OFF_ARGS["cli_claude"],       # 사용자 MCP 서버를 불러오지 않음(S17)
                     "--disable-slash-commands",
                     "--no-session-persistence"]
            if model:
                args += ["--model", model]
            # 지시·스키마는 명령줄에 두지 않는다 — 윈도우 cmd.exe 재해석·프로세스 목록 노출을 피함.
            stdin = claude_stream_input(req) if images else render_prompt(req, include_system=True)
            return args, stdin, None
        if self.config.kind == "cli_codex":
            out = workdir / "last_message.txt"
            args = [exe, "exec"]
            # -i는 값을 여럿 받는다 — 바로 뒤에 다른 인자(--…)가 오게 맨 앞에 둔다(끝의 '-'를 그림으로 먹지 않게)
            for path in write_images(req, workdir):
                args += ["-i", str(path)]
            args += ["--skip-git-repo-check", "--ephemeral",
                     "--sandbox", "read-only", "--cd", str(workdir),
                     "--color", "never", "--output-last-message", str(out)]
            if live:
                args += LIVE_ARGS["cli_codex"]         # 사건을 JSONL로 표준 출력에(작업 화면용)
            if mcp_off:
                args += MCP_OFF_ARGS["cli_codex"]      # 사용자 config.toml·MCP·앱 커넥터를 읽지 않음(S17)
            if model:
                args += ["--model", model]
            if req.json_schema is not None:
                schema_file = workdir / "schema.json"
                schema_file.write_text(json.dumps(req.json_schema, ensure_ascii=False), encoding="utf-8")
                args += ["--output-schema", str(schema_file)]
            args.append("-")                           # 프롬프트는 표준 입력
            return args, render_prompt(req, include_system=True), out
        # gemini: plan 모드는 읽기 전용이라 파일 수정·명령 실행을 막는다.
        args = [exe, "--output-format", "json", "--approval-mode", "plan"]
        if mcp_off:
            args += MCP_OFF_ARGS["cli_gemini"]         # 사용자 MCP 서버·확장을 띄우지 않음(S17)
        if model:
            args += ["--model", model]
        prompt = _GEMINI_P
        paths = write_images(req, workdir)
        if paths:
            args += ["--include-directories", str(workdir / IMAGE_DIR)]
            refs = " ".join(f"@{IMAGE_DIR}/{p.name}" for p in paths)   # 작업 폴더 기준 상대 경로(공백 없음)
            prompt = f"첨부 그림: {refs}\n{_GEMINI_P}"
        args += ["-p", prompt]
        return args, render_prompt(req, include_system=True), None

    async def _run(self, args: list[str], stdin: str, cwd: Path, timeout: float,
                   on_line: LineCallback | None = None) -> tuple[int, str, str]:
        """CLI를 띄워 끝날 때까지 돌린다 → (종료 코드, 표준 출력 전체, 표준 오류 전체).

        표준 입력은 따로 다 쓰고 닫는 동안 표준 출력·표준 오류를 동시에 조금씩 읽는다(어느 쪽이 파이프를 채워도
        교착되지 않는다). 읽은 것은 전부 모아 돌려주고(기존 해석 그대로), on_line이 있으면 완성된 줄마다
        on_line('stdout'|'stderr', 줄)을 부른다(AI 작업 화면). 콜백 오류는 실행을 멈추지 않는다.
        시간 초과·취소 때는 프로세스 트리를 끝낸다(_kill).
        """
        check_cmd_args(args)
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=str(cwd),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **_SPAWN_KW,
            )
        except FileNotFoundError:
            raise friendly_error(self.config.kind, f"{self._bin} CLI가 설치돼 있지 않습니다", cause="missing") from None
        pid = getattr(proc, "pid", None)
        if pid:
            _LIVE.add(pid)
        try:
            out, err = await asyncio.wait_for(_communicate(proc, stdin.encode("utf-8"), on_line), timeout)
        except asyncio.TimeoutError:
            await _kill(proc)
            raise friendly_error(self.config.kind, f"{self._bin} CLI 응답 시간({int(timeout)}초)이 초과돼 중단했습니다",
                                 cause="timeout", timeout_s=timeout) from None
        except BaseException:
            # 작업 취소(CancelledError) 등 — 자식 프로세스를 남기면 구독 한도를 계속 쓰고,
            # 살아 있는 프로세스의 임시 폴더를 지우게 된다(stage2-design 7-4).
            await _kill(proc)
            raise
        _LIVE.discard(pid)
        if sys.platform != "win32":
            # CLI 본체가 끝나도 그룹에 남은 손자(백그라운드 도우미 등)가 있으면 함께 끝낸다.
            _signal_tree(pid)
        return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    async def resolve_live(self, exe: str) -> bool:
        """실시간 사건 출력으로 부를지(작업 화면). 작업 밖(연결 시험 등)이거나 모르는 판이면 지금처럼 부른다."""
        if progress.current() is None or self.config.kind not in LIVE_ARGS:
            return False
        return bool(await asyncio.to_thread(live_output_supported, self.config.kind, exe))

    async def generate(self, req: GenRequest) -> GenResult:
        exe = self._exe()
        mcp_off = await self.resolve_mcp_off(exe)
        live = await self.resolve_live(exe)
        started = time.monotonic()
        kind = self.config.kind
        stream = kind == "cli_claude" and (has_image(req) or live)
        events = kind == "cli_codex" and live
        w = progress.writer()
        narrator: Narrator | None = None
        log = progress.current()
        if w is not None and log is not None and log.lines():
            w.line("")   # 한 작업 안의 다음 AI 호출(초안 → 검토 등) — 빈 줄로 나눠 읽기 쉽게
        if w is not None:
            # JSON으로 답하는 요청은 원문 대신 쉬운 요약 줄로(대표 지시 2026-11-22)
            w = DigestWriter(w, force=req.json_schema is not None)  # type: ignore[assignment]
            if stream:
                narrator = ClaudeNarrator(w)
            elif events:
                narrator = CodexNarrator(w)
            else:
                narrator = Narrator(w)
                w.status(f"{guide.CLI_NAMES.get(kind, self._bin)}에게 맡겼습니다 — 응답을 기다리는 중… "
                         "(이 프로그램은 중간 과정을 보여 주지 않습니다)")
        on_line = narrator.feed if narrator is not None else None
        try:
            with tempfile.TemporaryDirectory(prefix="uou_llm_") as tmp:
                workdir = Path(tmp)
                try:
                    args, stdin, out_file = self.build_args(exe, req, workdir, mcp_off=mcp_off, live=live)
                    kw = {"on_line": on_line} if on_line is not None else {}   # 작업 밖은 예전 그대로 부른다
                    code, out, err = await self._run(args, stdin, workdir, req.effective_timeout(self.config), **kw)
                    last = None
                    if out_file is not None and out_file.exists():
                        last = out_file.read_text(encoding="utf-8")
                finally:
                    remove_images(workdir)   # 임시 그림은 작업 뒤 곧바로 지운다(D5)
            if code != 0:
                if stream:
                    # stream-json은 실패도 result 줄로 알려 줄 수 있다(로그인 안내 등)
                    data = stream_result(out)
                    if data is not None and data.get("is_error"):
                        raise friendly_error(kind, f"claude CLI 오류: {str(data.get('result') or '')[:200]}")
                detail = codex_events_error(out) if events and not err.strip() else None
                tail = [detail] if detail else ((err or out).strip().splitlines()[-1:] or [""])
                raise friendly_error(kind, f"{self._bin} CLI 실행 실패 (종료 코드 {code}): {tail[0][:200]}")
            text, parsed, usage, model = self.parse_output(out, last, stream=stream or events)
            if not text.strip():
                raise ProviderError("응답 본문이 비었습니다")
        except asyncio.CancelledError:
            if w is not None:
                w.line("그만두었습니다")
            raise
        except ProviderError as e:
            if w is not None:
                w.line("멈춤: " + raw_error(e)[:500])
            raise
        if w is not None and narrator is not None and type(narrator) is Narrator:
            w.line(f"응답을 받았습니다 ({time.monotonic() - started:.0f}초)")
        return finish(req, text.strip(), parsed=parsed if req.json_schema is not None else None,
                      model=model or self.config.model, usage=usage, started=started,
                      provider_id=self.config.id)

    async def resolve_mcp_off(self, exe: str) -> bool:
        """사용자 MCP 끄기 인자를 넣을지 정한다(S17, 질문 4).

        claude는 늘 넣는다(1~5단계 그대로). codex·gemini는 그 판이 인자를 알면 넣고, 모르거나 판별하지
        못하면 1~5단계처럼 인자 없이 부른다.
        """
        if self.config.kind == "cli_claude":
            return True
        supported = await asyncio.to_thread(mcp_off_supported, self.config.kind, exe)
        return bool(supported)

    def parse_output(self, out: str, last_message: str | None,
                     *, stream: bool = False) -> tuple[str, Any, Usage, str | None]:
        """(본문, 구조화 결과 또는 None, 사용량, 모델). stream: claude stream-json 출력(이미지·실시간) 또는
        codex --json 사건 출력."""
        kind = self.config.kind
        if kind == "cli_codex":
            if last_message is None and stream:
                last_message = codex_events_text(out) or ""   # --json 출력: 마지막 agent_message
            return (last_message if last_message is not None else out), None, Usage(), None
        if stream:
            data = stream_result(out)
            if data is None:
                raise friendly_error(kind, f"{self._bin} CLI 출력을 해석할 수 없습니다")
        else:
            try:
                data = json.loads(out)
            except ValueError:
                raise friendly_error(kind, f"{self._bin} CLI 출력을 해석할 수 없습니다") from None
        if not isinstance(data, dict):
            raise friendly_error(kind, f"{self._bin} CLI 출력을 해석할 수 없습니다")
        if kind == "cli_claude":
            if data.get("is_error"):
                raise friendly_error(kind, f"claude CLI 오류: {str(data.get('result') or '')[:200]}")
            u = data.get("usage") or {}
            usage = Usage(input_tokens=u.get("input_tokens"), output_tokens=u.get("output_tokens"))
            parsed = data.get("structured_output")
            text = data.get("result") or ""
            if parsed is not None and not text.strip():
                text = json.dumps(parsed, ensure_ascii=False)
            model = None
            mu = data.get("modelUsage")
            if isinstance(mu, dict) and len(mu) == 1:
                model = next(iter(mu))
            return text, parsed, usage, model
        # gemini
        if data.get("error"):
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise friendly_error(kind, f"gemini CLI 오류: {str(msg)[:200]}")
        return str(data.get("response") or ""), None, Usage(), None

    async def check(self, *, live: bool = True) -> ProviderStatus:
        """설치(실행 파일) → 판 번호(--version) → 로그인(짧은 실제 호출)을 차례로 본다(D7).

        live=False면 실제 호출을 하지 않는다(logged_in=None). 실패하면 설치·로그인 방법과 다른 선택지를 담는다.
        """
        kind = self.config.kind
        started = time.monotonic()

        def fail(detail: str, steps: list[str], **kw: Any) -> ProviderStatus:
            return ProviderStatus(ok=False, detail=detail, kind=kind, guide=steps,
                                  alternatives=guide.alternatives(kind), model=self.config.model,
                                  elapsed_s=round(time.monotonic() - started, 3), **kw)

        def hint(e: ProviderError) -> str:
            return check_hint(kind, raw_error(e), cause=getattr(e, "cause", None), timeout_s=getattr(e, "timeout_s", None))

        try:
            exe = self._exe()
        except ProviderError as e:
            return fail(hint(e), guide.install_guide(kind), installed=False)
        with tempfile.TemporaryDirectory(prefix="uou_llm_") as tmp:
            try:
                code, out, err = await self._run([exe, "--version"], "", Path(tmp), 30.0)
            except ProviderError as e:
                return fail(hint(e), guide.install_guide(kind), installed=True)
        if code != 0:
            name = guide.CLI_NAMES.get(kind, "AI 프로그램")
            tail = ((err or out).strip().splitlines() or [""])[-1][:200]
            raw = f"{self._bin} --version 실패 (종료 코드 {code})" + (f": {tail}" if tail else "")
            return fail(f"{name} 프로그램이 있지만 실행되지 않았습니다. 아래 방법으로 다시 설치한 뒤 [연결 시험]을 다시 누르세요."
                        f"{DETAIL_SEP}{raw}", guide.install_guide(kind), installed=True)
        ver = (out.strip().splitlines() or [""])[0][:80]
        # 사용자 MCP 끄기(S17) 판별 — --help만 보므로 로그인·모델 호출이 없다.
        supported = await asyncio.to_thread(mcp_off_supported, kind, exe)
        if supported:
            mcp_note = "사용자 MCP 서버 끔"
        else:
            mcp_note = "사용자 MCP 서버를 끄는 인자를 모르는 판 — 사용자 MCP 서버가 함께 뜰 수 있습니다"
        if not live:
            return ProviderStatus(ok=True, detail=f"설치됨 ({ver}) · {mcp_note} — 로그인은 확인하지 않았습니다",
                                  kind=kind, installed=True, version=ver, model=self.config.model,
                                  elapsed_s=round(time.monotonic() - started, 3))
        req = GenRequest(messages=[Message(role="user", content=CHECK_PROMPT)], max_tokens=32,
                         timeout_s=min(CHECK_TIMEOUT_S, self.config.timeout_s))
        try:
            res = await self.generate(req)
        except ProviderError as e:
            # 원문(CLI 출력)은 쉬운 안내 뒤 DETAIL_SEP에 붙인다 — 화면은 접힌 '자세히'로 보인다
            msg = raw_error(e)
            text = f"설치됨 ({ver}) · {hint(e)}"
            if getattr(e, "cause", None) != "timeout" and guide.looks_like_login_error(msg):
                return fail(text, guide.login_guide(kind), installed=True, version=ver, logged_in=False)
            return fail(text, guide.login_guide(kind), installed=True, version=ver)
        # 화면 첫 줄은 쉬운 말만 — 판 번호·MCP 같은 원문은 접힌 '자세히'(DETAIL_SEP 뒤)로
        return ProviderStatus(ok=True, detail=f"바로 쓸 수 있습니다{DETAIL_SEP}설치됨 ({ver}) · 로그인됨 · {mcp_note}",
                              kind=kind, installed=True, version=ver, logged_in=True,
                              model=res.model or self.config.model,
                              elapsed_s=round(time.monotonic() - started, 3))
