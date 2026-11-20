"""CLI 공급자 — claude / codex / gemini 를 하위 프로세스로 부른다.

프롬프트는 표준 입력으로 넘긴다(명령줄 길이 제한·프로세스 목록 노출을 피함).
작업 폴더는 매 호출 새 빈 임시 폴더라서 모델 도구가 사용자 파일을 보지 못한다.
"""
from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from app.llm.base import GenRequest, GenResult, ProviderConfig, ProviderError, ProviderStatus, Usage, require_text_only
from app.llm.openai_compat import finish

_BIN = {"cli_claude": "claude", "cli_codex": "codex", "cli_gemini": "gemini"}
# gemini -p 값은 표준 입력 뒤에 덧붙는다. 비대화식 모드를 켜려고 짧은 문구만 둔다.
_GEMINI_P = "위 입력에 답하세요."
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


def mcp_off_supported(kind: str, exe: str) -> bool | None:
    """이 CLI 판이 사용자 MCP 서버를 끄는 인자를 아는가. True/False, 판별 못 하면 None(캐시하지 않음)."""
    probe = _MCP_PROBE.get(kind)
    if probe is None:
        return False
    try:
        st = os.stat(exe)
        key: tuple[str, str, int, int] | None = (kind, exe, st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and key in _MCP_SUPPORT_CACHE:
        return _MCP_SUPPORT_CACHE[key]
    sub, needles = probe
    text = _probe_help([exe, *sub])
    if text is None:
        return None
    ok = all(n in text for n in needles)
    if key is not None:
        _MCP_SUPPORT_CACHE[key] = ok
    return ok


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
    """대화를 텍스트 하나로 펼친다. 시스템 지시 옵션이 없는 CLI는 앞에 붙인다."""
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
            raise ProviderError(f"{self._bin} CLI가 설치돼 있지 않습니다")
        return path

    def build_args(self, exe: str, req: GenRequest, workdir: Path,
                   *, mcp_off: bool = True) -> tuple[list[str], str, Path | None]:
        """(인자 목록, 표준 입력, 결과 파일) — 결과 파일은 codex만 쓴다.

        mcp_off: 사용자 MCP 서버를 끄는 인자(MCP_OFF_ARGS)를 넣는다(S17). claude는 늘 넣는다.
        False는 그 인자를 모르는 낮은 판을 회계 모듈이 꺼진 동안에만 1~5단계처럼 부를 때다.
        """
        model = self.config.model
        if self.config.kind == "cli_claude":
            args = [exe, "-p", "--output-format", "json",
                    "--tools", "",                     # 내장 도구 전부 끔
                    *MCP_OFF_ARGS["cli_claude"],       # 사용자 MCP 서버를 불러오지 않음(S17)
                    "--disable-slash-commands",
                    "--no-session-persistence"]
            if model:
                args += ["--model", model]
            # 지시·스키마는 명령줄에 두지 않는다 — 윈도우 cmd.exe 재해석·프로세스 목록 노출을 피함.
            return args, render_prompt(req, include_system=True), None
        if self.config.kind == "cli_codex":
            out = workdir / "last_message.txt"
            args = [exe, "exec", "--skip-git-repo-check", "--ephemeral",
                    "--sandbox", "read-only", "--cd", str(workdir),
                    "--color", "never", "--output-last-message", str(out)]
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
        args += ["-p", _GEMINI_P]
        return args, render_prompt(req, include_system=True), None

    async def _run(self, args: list[str], stdin: str, cwd: Path, timeout: float) -> tuple[int, str, str]:
        check_cmd_args(args)
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=str(cwd),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **_SPAWN_KW,
            )
        except FileNotFoundError:
            raise ProviderError(f"{self._bin} CLI가 설치돼 있지 않습니다") from None
        pid = getattr(proc, "pid", None)
        if pid:
            _LIVE.add(pid)
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin.encode("utf-8")), timeout)
        except asyncio.TimeoutError:
            await _kill(proc)
            raise ProviderError(f"{self._bin} CLI 응답 시간({int(timeout)}초)이 초과돼 중단했습니다") from None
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

    async def generate(self, req: GenRequest) -> GenResult:
        require_text_only(req, "CLI")   # 6단계: CLI 공급자는 이미지 요청을 받지 않는다(1차, S9)
        exe = self._exe()
        mcp_off = await self.resolve_mcp_off(exe)
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="uou_llm_") as tmp:
            workdir = Path(tmp)
            args, stdin, out_file = self.build_args(exe, req, workdir, mcp_off=mcp_off)
            # thinking 덮어쓰기는 CLI에 넘길 공통 방법이 없어 반영하지 않는다(시간 제한만 요청 단위).
            code, out, err = await self._run(args, stdin, workdir, req.effective_timeout(self.config))
            last = None
            if out_file is not None and out_file.exists():
                last = out_file.read_text(encoding="utf-8")
        if code != 0:
            tail = (err or out).strip().splitlines()[-1:] or [""]
            raise ProviderError(f"{self._bin} CLI 실행 실패 (종료 코드 {code}): {tail[0][:200]}")
        text, parsed, usage, model = self.parse_output(out, last)
        if not text.strip():
            raise ProviderError("응답 본문이 비었습니다")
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

    def parse_output(self, out: str, last_message: str | None) -> tuple[str, Any, Usage, str | None]:
        """(본문, 구조화 결과 또는 None, 사용량, 모델)."""
        kind = self.config.kind
        if kind == "cli_codex":
            return (last_message if last_message is not None else out), None, Usage(), None
        try:
            data = json.loads(out)
        except ValueError:
            raise ProviderError(f"{self._bin} CLI 출력을 해석할 수 없습니다") from None
        if not isinstance(data, dict):
            raise ProviderError(f"{self._bin} CLI 출력을 해석할 수 없습니다")
        if kind == "cli_claude":
            if data.get("is_error"):
                raise ProviderError(f"claude CLI 오류: {str(data.get('result') or '')[:200]}")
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
            raise ProviderError(f"gemini CLI 오류: {str(msg)[:200]}")
        return str(data.get("response") or ""), None, Usage(), None

    async def check(self) -> ProviderStatus:
        try:
            exe = self._exe()
        except ProviderError as e:
            return ProviderStatus(ok=False, detail=str(e))
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="uou_llm_") as tmp:
            try:
                code, out, err = await self._run([exe, "--version"], "", Path(tmp), 30.0)
            except ProviderError as e:
                return ProviderStatus(ok=False, detail=str(e))
        elapsed = round(time.monotonic() - started, 3)
        if code != 0:
            return ProviderStatus(ok=False, detail=f"{self._bin} --version 실패", elapsed_s=elapsed)
        ver = (out.strip().splitlines() or [""])[0][:80]
        # 사용자 MCP 끄기(S17) 판별 — --help만 보므로 로그인·모델 호출이 없다.
        supported = await asyncio.to_thread(mcp_off_supported, self.config.kind, exe)
        if supported:
            mcp_note = "사용자 MCP 서버 끔"
        else:
            mcp_note = "사용자 MCP 서버를 끄는 인자를 모르는 판 — 사용자 MCP 서버가 함께 뜰 수 있습니다"
        # 로그인 여부는 실제 프롬프트를 보내야 알 수 있어 여기서는 설치만 확인한다.
        return ProviderStatus(ok=True, detail=f"설치됨 ({ver}) · {mcp_note} — 로그인 여부는 첫 생성 때 확인됩니다",
                              model=self.config.model, elapsed_s=elapsed)
