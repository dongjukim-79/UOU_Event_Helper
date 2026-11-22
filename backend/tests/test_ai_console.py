"""AI 작업 화면(콘솔) — CLI 출력을 줄 단위로 읽어 작업 화면에 보이기.

진짜 claude·codex 대신 시간차로 사건 줄을 찍는 가짜 CLI(파이썬 실행 파일)를 PATH 앞에 둔다.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from app.jobs import JobManager
from app.llm import cli as cli_mod
from app.llm import progress
from app.llm import router as router_mod
from app.llm.base import GenRequest, GenResult, Message, ProviderConfig, ProviderError, Usage
from app.llm.cli import CLIProvider
from app.llm.cli_progress import ClaudeNarrator, CodexNarrator, codex_events_text
from app.llm.progress import ConsoleLog
from app.llm.queue import ProviderQueue

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="가짜 CLI 실행 파일(shebang)은 POSIX 전용")

CLAUDE_HELP = "Usage: claude [options]\n  --output-format <format>  stream-json\n  --verbose\n" \
              "  --include-partial-messages  Include partial message chunks\n  --strict-mcp-config\n"

FAKE_CLAUDE = r'''
import json, os, sys, time
args = sys.argv[1:]
if "--help" in args:
    sys.stdout.write(os.environ["FAKE_HELP"]); sys.exit(0)
log = os.environ.get("FAKE_ARGS_LOG")
if log:
    open(log, "a").write(json.dumps(args) + "\n")
prompt = sys.stdin.read()
delay = float(os.environ.get("FAKE_DELAY", "0.15"))
result = {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 4200,
          "result": "안녕하세요\n반갑습니다", "usage": {"input_tokens": 10, "cache_read_input_tokens": 1990,
          "output_tokens": 7}, "modelUsage": {"fake-model": {}}}
def emit(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n"); sys.stdout.flush()
if "stream-json" not in args:
    emit(result); sys.exit(0)
def se(ev):
    emit({"type": "stream_event", "event": ev})
emit({"type": "system", "subtype": "init", "model": "fake-model"})
sys.stderr.write("경고: 가짜 표준 오류 줄\n"); sys.stderr.flush()
emit({"type": "system", "subtype": "status", "status": "requesting"})
time.sleep(delay)
se({"type": "message_start", "message": {}})
se({"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}})
se({"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "비밀 생각"}})
time.sleep(delay)
se({"type": "content_block_stop", "index": 0})
se({"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}})
for piece in ["안녕", "하세요\n반", "갑습니다"]:
    se({"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": piece}})
    time.sleep(delay)
se({"type": "content_block_stop", "index": 1})
emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "안녕하세요\n반갑습니다"}]}})
if os.environ.get("FAKE_HANG"):
    time.sleep(60)
emit(result)
'''


def install_fake(tmp_path: Path, monkeypatch, name: str, body: str, help_text: str) -> Path:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / name
    exe.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_HELP", help_text)
    cli_mod._LIVE_SUPPORT_CACHE.clear()
    return exe


def req(text: str = "인사해 주세요") -> GenRequest:
    return GenRequest(messages=[Message(role="user", content=text)], timeout_s=30)


def manager() -> JobManager:
    return JobManager(queue=ProviderQueue(), server_probe=lambda c: None, dependency_resolver=lambda mid: [])


# ---- 줄 버퍼 ---------------------------------------------------------------------------

def test_console_text_deltas_join_and_split():
    log = ConsoleLog()
    w = log.writer()
    w.line("클로드 시작")
    w.text("안녕")
    w.text("하세요\n반")
    w.text("갑습니다\n\n다음 문단")
    assert log.lines() == ["클로드 시작", "안녕하세요", "반갑습니다", "", "다음 문단"]


def test_console_status_updates_same_line_until_text():
    log = ConsoleLog()
    w = log.writer()
    w.status("요청을 보내는 중…")
    seq = log.seq
    w.status("생각하는 중… (1초)")
    w.status("생각하는 중… (1초)")            # 같은 글은 seq를 올리지 않는다
    assert log.lines() == ["생각하는 중… (1초)"] and log.seq == seq + 1
    w.text("본문")
    w.status("생각하는 중… (5초)")            # 글 뒤의 상태는 새 줄
    assert log.lines() == ["생각하는 중… (1초)", "본문", "생각하는 중… (5초)"]


def test_console_two_writers_do_not_mix():
    log = ConsoleLog()
    a, b = log.writer(), log.writer()
    a.text("가")
    b.text("A")
    a.text("나")
    b.text("B")
    assert log.lines() == ["가나", "AB"]


def test_console_trims_lines_and_chars():
    log = ConsoleLog()
    w = log.writer()
    for i in range(500):
        w.line(f"줄 {i}")
    lines = log.lines()
    assert len(lines) == progress.MAX_LINES and lines[-1] == "줄 499" and lines[0] == "줄 300"
    log2 = ConsoleLog()
    w2 = log2.writer()
    for _ in range(100):
        w2.line("x" * 1000)
    assert sum(len(x) for x in log2.lines()) <= progress.MAX_CHARS
    w2.text("y" * 100_000)                   # 줄바꿈 없는 아주 긴 글
    lines = log2.lines()
    assert len(lines) == 1 and lines[0].startswith("…") and len(lines[0]) <= progress.MAX_CHARS


def test_no_console_outside_job():
    assert progress.current() is None and progress.writer() is None


# ---- 사건 줄 → 글 ------------------------------------------------------------------------

def test_claude_narrator_hides_thinking_and_finishes():
    log = ConsoleLog()
    n = ClaudeNarrator(log.writer())
    for o in [{"type": "system", "subtype": "init", "model": "m1"},
              {"type": "stream_event", "event": {"type": "content_block_delta",
                                                 "delta": {"type": "thinking_delta", "thinking": "비밀"}}},
              {"type": "stream_event", "event": {"type": "content_block_delta",
                                                 "delta": {"type": "text_delta", "text": "본문"}}},
              {"type": "result", "duration_ms": 3000, "usage": {"input_tokens": 5, "output_tokens": 2}}]:
        n.feed("stdout", json.dumps(o, ensure_ascii=False))
    n.feed("stderr", "원문 오류")
    lines = log.lines()
    assert lines[0] == "클로드 시작 (모델 m1)"
    assert lines[1].startswith("생각하는 중…") and not any("비밀" in x for x in lines)
    assert lines[2] == "본문" and lines[3] == "마무리 — 3초 · 토큰 입력 5 · 출력 2" and lines[4] == "원문 오류"


def test_claude_narrator_whole_assistant_when_no_partials():
    log = ConsoleLog()
    n = ClaudeNarrator(log.writer())
    n.feed("stdout", json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "통째"}]}}))
    assert log.lines() == ["통째"]


CODEX_EVENTS = [
    {"type": "thread.started", "thread_id": "t"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "**비밀 계획**"}},
    {"type": "item.started", "item": {"id": "i1", "type": "command_execution", "command": "ls"}},
    {"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "1, 2, 3"}},
    {"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 11}},
]


def test_codex_narrator_and_last_message():
    log = ConsoleLog()
    n = CodexNarrator(log.writer())
    for o in CODEX_EVENTS:
        n.feed("stdout", json.dumps(o))
    lines = log.lines()
    assert lines[0] == "코덱스 시작" and lines[1].startswith("생각하는 중…")
    assert "명령 실행: ls" in lines and "1, 2, 3" in lines
    assert lines[-1].startswith("마무리 — ") and "토큰 입력 1,000 · 출력 11" in lines[-1]
    assert not any("비밀" in x for x in lines)
    out = "\n".join(json.dumps(o) for o in CODEX_EVENTS)
    assert codex_events_text(out) == "1, 2, 3"


def test_build_args_live():
    p = CLIProvider(ProviderConfig(id="c", kind="cli_claude"))
    args, stdin, _ = p.build_args("/bin/claude", req(), Path("/tmp"), live=True)
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert "--include-partial-messages" in args and "--verbose" in args and "--input-format" not in args
    assert stdin.startswith("인사해")      # 글 요청은 표준 입력이 글 그대로
    old, _, _ = p.build_args("/bin/claude", req(), Path("/tmp"))
    assert old[old.index("--output-format") + 1] == "json"
    cx = CLIProvider(ProviderConfig(id="x", kind="cli_codex"))
    args, _, _ = cx.build_args("/bin/codex", req(), Path("/tmp"), live=True)
    assert "--json" in args and args[-1] == "-"


# ---- 실제 프로세스(가짜 CLI) ---------------------------------------------------------------

@posix_only
async def test_generate_in_job_streams_console_and_same_result(tmp_path, monkeypatch):
    install_fake(tmp_path, monkeypatch, "claude", FAKE_CLAUDE, CLAUDE_HELP)
    argslog = tmp_path / "args.jsonl"
    monkeypatch.setenv("FAKE_ARGS_LOG", str(argslog))
    cfg = ProviderConfig(id="cc", kind="cli_claude")

    # 작업 밖(연결 시험 등) — 지금처럼 json 출력, 결과는 같다
    plain = await CLIProvider(cfg).generate(req())
    assert json.loads(argslog.read_text().splitlines()[0])[1:3] == ["--output-format", "json"]

    m = manager()
    out: dict = {}

    async def body(ctx):
        out["res"] = await CLIProvider(cfg).generate(req())

    v = m.submit("ev", "plan", body, provider=cfg)
    seen: list[tuple[int, list[str]]] = []
    while not m.get(v.id).state in ("done", "failed", "cancelled"):
        c = m.get(v.id).console
        assert c is not None
        if not seen or seen[-1][0] != c.seq:
            seen.append((c.seq, list(c.lines)))
        await asyncio.sleep(0.03)
    await m.drain(5)
    assert m.get(v.id).state == "done", m.get(v.id).error
    res = out["res"]
    assert res.text == plain.text == "안녕하세요\n반갑습니다"
    assert res.model == plain.model == "fake-model" and res.usage.output_tokens == 7
    live_args = json.loads(argslog.read_text().splitlines()[-1])
    assert "--include-partial-messages" in live_args
    final = m.get(v.id).console.lines
    assert final[0] == "클로드 시작 (모델 fake-model)"
    assert "경고: 가짜 표준 오류 줄" in final
    assert any(x.startswith("생각하는 중…") for x in final) and not any("비밀 생각" in x for x in final)
    assert "안녕하세요" in final and "반갑습니다" in final
    assert final[-1] == "마무리 — 4초 · 토큰 입력 2,000 · 출력 7"
    # 끝나기 전에 여러 번 나눠 보였다(실시간) — 글이 '안녕'까지만 보인 순간이 있다
    assert len(seen) >= 3
    assert any(any(x == "안녕" for x in lines) for _, lines in seen)


@posix_only
async def test_run_on_line_called_in_order_before_exit(tmp_path):
    script = ("import sys, time\n"
              "for i in range(5):\n"
              "    print(f'줄 {i}', flush=True); time.sleep(0.1)\n"
              "print('끝', file=sys.stderr, flush=True)\n")
    got: list[tuple[float, str, str]] = []
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    code, out, err = await p._run([sys.executable, "-c", script], "", tmp_path, 30,
                                  on_line=lambda s, l: got.append((time.monotonic(), s, l)))
    end = time.monotonic()
    assert code == 0 and out.splitlines() == [f"줄 {i}" for i in range(5)] and err.strip() == "끝"
    assert [(s, l) for _, s, l in got] == [("stdout", f"줄 {i}") for i in range(5)] + [("stderr", "끝")]
    assert end - got[0][0] > 0.3      # 첫 줄은 끝나기 한참 전에 왔다


@posix_only
async def test_run_callback_error_does_not_break(tmp_path):
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))

    def boom(s, l):
        raise RuntimeError("화면 오류")

    code, out, _ = await p._run([sys.executable, "-c", "print('a'); print('b')"], "", tmp_path, 30, on_line=boom)
    assert code == 0 and out.split() == ["a", "b"]


@posix_only
async def test_run_big_output_and_big_stdin_no_deadlock(tmp_path):
    # 입력 4MB를 다 읽기 전에 출력부터 많이 쓰고(파이프가 차도), 출력·오류 각 4MB + 한 줄 3MB
    script = ("import sys\n"
              "for i in range(40000):\n"
              "    sys.stdout.write('o' * 99 + '\\n'); sys.stderr.write('e' * 99 + '\\n')\n"
              "data = sys.stdin.buffer.read()\n"
              "sys.stdout.write('L' * 3_000_000 + '\\n')\n"
              "sys.stdout.write(f'IN {len(data)}\\n')\n")
    count = {"stdout": 0, "stderr": 0}

    def on_line(s, l):
        count[s] += 1

    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    stdin = "가" * 1_400_000      # 약 4.2MB(UTF-8)
    code, out, err = await asyncio.wait_for(p._run([sys.executable, "-c", script], stdin, tmp_path, 60,
                                                   on_line=on_line), 60)
    assert code == 0
    assert out.splitlines()[-1] == f"IN {len(stdin.encode())}"
    assert len(out) == 40000 * 100 + 3_000_001 + len(f"IN {len(stdin.encode())}\n")
    assert len(err) == 40000 * 100
    assert count == {"stdout": 40002, "stderr": 40000}


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def wait_for_line(m: JobManager, job_id: str, needle: str, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        c = m.get(job_id).console
        if c is not None and any(needle in x for x in c.lines):
            return
        await asyncio.sleep(0.03)
    raise AssertionError(f"작업 화면에 '{needle}'가 나오지 않음")


def fake_pid(argslog: Path) -> int:
    return int(json.loads(argslog.read_text().splitlines()[-1])["pid"])


PID_WRAP = "import os, json\nopen(os.environ['FAKE_PID_LOG'], 'a').write(json.dumps({'pid': os.getpid()}) + '\\n')\n"


@posix_only
async def test_job_cancel_while_streaming_kills_cli(tmp_path, monkeypatch):
    install_fake(tmp_path, monkeypatch, "claude", PID_WRAP + FAKE_CLAUDE, CLAUDE_HELP)
    pidlog = tmp_path / "pid.jsonl"
    monkeypatch.setenv("FAKE_PID_LOG", str(pidlog))
    monkeypatch.setenv("FAKE_HANG", "1")
    monkeypatch.setenv("FAKE_DELAY", "0.01")
    cfg = ProviderConfig(id="cc", kind="cli_claude")
    m = manager()

    async def body(ctx):
        await CLIProvider(cfg).generate(req())

    v = m.submit("ev", "plan", body, provider=cfg)
    await wait_for_line(m, v.id, "반갑습니다")
    pid = fake_pid(pidlog)
    assert alive(pid)
    assert (await m.cancel_wait(v.id)).state == "cancelled"
    await asyncio.wait_for(m.drain(), 5)
    assert not alive(pid) and pid not in cli_mod._LIVE
    assert m.get(v.id).console.lines[-1] == "그만두었습니다"


@posix_only
async def test_timeout_while_streaming_kills_cli(tmp_path, monkeypatch):
    install_fake(tmp_path, monkeypatch, "claude", PID_WRAP + FAKE_CLAUDE, CLAUDE_HELP)
    pidlog = tmp_path / "pid.jsonl"
    monkeypatch.setenv("FAKE_PID_LOG", str(pidlog))
    monkeypatch.setenv("FAKE_HANG", "1")
    monkeypatch.setenv("FAKE_DELAY", "0.01")
    cfg = ProviderConfig(id="cc", kind="cli_claude", timeout_s=2)
    m = manager()

    async def body(ctx):
        await CLIProvider(cfg).generate(GenRequest(messages=[Message(role="user", content="x")], timeout_s=2))

    v = m.submit("ev", "plan", body, provider=cfg)
    await asyncio.wait_for(m.drain(), 15)
    j = m.get(v.id)
    assert j.state == "failed" and "정해진 시간" in (j.error or "")      # 화면 주 문구는 지금의 쉬운 오류
    assert not alive(fake_pid(pidlog))
    assert any(x.startswith("멈춤: ") and "초과" in x for x in j.console.lines)   # 원문은 작업 화면에


FAKE_CODEX = r'''
import json, os, sys, time
args = sys.argv[1:]
if "--help" in args:
    sys.stdout.write(os.environ["FAKE_HELP"]); sys.exit(0)
sys.stdin.read()
out = args[args.index("--output-last-message") + 1]
events = json.loads(os.environ["FAKE_EVENTS"])
for e in events:
    print(json.dumps(e), flush=True); time.sleep(0.05)
open(out, "w").write("최종 답")
'''


@posix_only
async def test_codex_live_in_job(tmp_path, monkeypatch):
    install_fake(tmp_path, monkeypatch, "codex", FAKE_CODEX,
                 "Usage: codex exec\n  --json  Print events to stdout as JSONL\n  --ignore-user-config\n  --config\n")
    cli_mod._MCP_SUPPORT_CACHE.clear()
    monkeypatch.setenv("FAKE_EVENTS", json.dumps(CODEX_EVENTS))
    cfg = ProviderConfig(id="cx", kind="cli_codex")
    m = manager()
    out: dict = {}

    async def body(ctx):
        out["res"] = await CLIProvider(cfg).generate(req())

    v = m.submit("ev", "plan", body, provider=cfg)
    await asyncio.wait_for(m.drain(), 15)
    assert m.get(v.id).state == "done", m.get(v.id).error
    assert out["res"].text == "최종 답"         # 결과는 지금처럼 --output-last-message 파일
    lines = m.get(v.id).console.lines
    assert lines[0] == "코덱스 시작" and "1, 2, 3" in lines and lines[-1].startswith("마무리")


# ---- JobView.console ------------------------------------------------------------------

async def test_jobview_console_only_for_ai_jobs():
    m = manager()

    async def body(ctx):
        return None

    v1 = m.submit("ev", "export", body)
    v2 = m.submit("ev", "plan", body, provider=ProviderConfig(id="cc", kind="cli_claude"))
    await m.drain(5)
    assert m.get(v1.id).console is None
    c = m.get(v2.id).console
    assert c is not None and c.lines == [] and c.seq == 0
    assert m.get(v2.id).model_dump()["console"] == {"lines": [], "seq": 0}


class _FakeApi:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def generate(self, r):
        await asyncio.sleep(0)
        assert progress.current() is not None
        if self.fail:
            raise ProviderError("서버 오류 500")
        return GenResult(text="답", model="m", usage=Usage(input_tokens=1200, output_tokens=30),
                         elapsed_s=0.1, provider_id="api")


@pytest.mark.parametrize("fail", [False, True])
async def test_api_provider_waiting_line(monkeypatch, fail):
    from app.contracts import Settings
    cfg = ProviderConfig(id="api", kind="openai_compat", base_url="http://x.test")
    settings = Settings(providers=[cfg], default_provider="api")
    monkeypatch.setattr(router_mod, "make_provider", lambda c, s: _FakeApi(fail))
    m = manager()

    async def body(ctx):
        await router_mod.generate(settings, "plan", req(), secret_getter=lambda pid: None, queue=m.queue)

    v = m.submit("ev", "plan", body, provider=cfg)
    await m.drain(5)
    lines = m.get(v.id).console.lines
    assert lines[0] == "AI 서버에 요청을 보냈습니다 — 응답을 기다리는 중…"
    if fail:
        assert lines[-1] == "멈춤: 서버 오류 500"
    else:
        assert lines[-1].startswith("응답을 받았습니다 — ") and "토큰 입력 1,200 · 출력 30" in lines[-1]
