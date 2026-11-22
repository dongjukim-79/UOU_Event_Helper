"""6단계 S17(질문 4) — 앱이 띄우는 CLI 공급자는 사용자 MCP 서버를 불러오지 않는다.

실제 claude·codex·gemini는 부르지 않는다. 명령줄·판별 단위 시험과, 각 CLI의 MCP 적재 규칙을
흉내 내는 가짜 CLI(파이썬 스크립트)로 '사용자 설정의 MCP 서버가 띄워지지 않음'을 끝까지 확인한다.
가짜 CLI의 규칙은 실제 판(claude 2.1.173 --help, codex-cli 0.155.0 exec --help,
gemini 0.29.7 config.js·mcp-client-manager.js)에서 읽은 동작을 옮긴 것이다.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from app.llm import cli as cli_mod
from app.llm.base import GenRequest, Message, ProviderConfig
from app.llm.cli import GEMINI_NO_MCP_NAME, MCP_OFF_ARGS, CLIProvider, check_cmd_args, mcp_off_supported
from app.modules.registry import ENV_MODULES
from tests.cli_fake_support import FakeCliProc

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
KINDS = ("cli_claude", "cli_codex", "cli_gemini")
BINS = {"cli_claude": "claude", "cli_codex": "codex", "cli_gemini": "gemini"}

HELP_OK = {
    "cli_claude": "  --strict-mcp-config   Only use MCP servers from --mcp-config\n",
    "cli_codex": "  -c, --config <key=value>\n      --ignore-user-config\n          Do not load config.toml\n",
    "cli_gemini": "      --allowed-mcp-server-names  Allowed MCP server names\n  -e, --extensions  A list\n",
}
HELP_OLD = {
    "cli_claude": "  --mcp-config <configs...>\n",
    "cli_codex": "  -c, --config <key=value>\n      --skip-git-repo-check\n",
    "cli_gemini": "  -m, --model  Model\n",
}


def req(text="질문", **kw):
    return GenRequest(system="지시문", messages=[Message(role="user", content=text)], **kw)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    cli_mod._MCP_SUPPORT_CACHE.clear()
    monkeypatch.delenv(ENV_MODULES, raising=False)
    yield
    cli_mod._MCP_SUPPORT_CACHE.clear()


def accounting_on(monkeypatch, mid="receipts"):
    monkeypatch.setenv(ENV_MODULES, mid)


# ---- 명령줄 구성 -----------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_build_args_includes_mcp_off(kind, tmp_path):
    p = CLIProvider(ProviderConfig(id="x", kind=kind, model="m"))
    args, stdin, _ = p.build_args(f"/bin/{BINS[kind]}", req(json_schema=SCHEMA), tmp_path)
    off = MCP_OFF_ARGS[kind]
    # 끄는 인자가 순서 그대로 한 덩어리로 들어간다(값이 다른 옵션에 먹히지 않게).
    i = args.index(off[0])
    assert args[i:i + len(off)] == off
    # 사용자 MCP를 다시 여는 인자는 넣지 않는다.
    assert "--mcp-config" not in args
    assert "--allowed-mcp-server-names" not in args or kind == "cli_gemini"
    assert "질문" in stdin and not any("질문" in a for a in args)


def test_codex_mcp_off_args_exact(tmp_path):
    args, _, _ = CLIProvider(ProviderConfig(id="x", kind="cli_codex")).build_args("/bin/codex", req(), tmp_path)
    assert "--ignore-user-config" in args                      # 사용자 config.toml(mcp_servers) 안 읽음
    pairs = {args[i + 1] for i, a in enumerate(args) if a == "-c"}
    assert {"mcp_servers={}", "features.apps=false", "features.plugins=false"} <= pairs
    assert args[-1] == "-"                                      # 프롬프트는 여전히 표준 입력


def test_gemini_allowlist_is_nonempty_single_name(tmp_path):
    """gemini는 허용 목록이 비면 '전부 허용'이다 — 반드시 있지 않을 이름 하나를 준다."""
    args, _, _ = CLIProvider(ProviderConfig(id="x", kind="cli_gemini")).build_args("/bin/gemini", req(), tmp_path)
    name = args[args.index("--allowed-mcp-server-names") + 1]
    assert name == GEMINI_NO_MCP_NAME and name.strip() and "," not in name
    assert args[args.index("--extensions") + 1] == "none"
    assert args[args.index("-p") + 1] == cli_mod._GEMINI_P    # -p 값은 그대로 뒤에


@pytest.mark.parametrize("kind", ["cli_codex", "cli_gemini"])
def test_build_args_legacy_without_mcp_off(kind, tmp_path):
    args, _, _ = CLIProvider(ProviderConfig(id="x", kind=kind)).build_args(
        f"/bin/{BINS[kind]}", req(), tmp_path, mcp_off=False)
    assert not set(MCP_OFF_ARGS[kind]) & set(args) - {"-c"}


def test_claude_strict_mcp_even_when_mcp_off_false(tmp_path):
    args, _, _ = CLIProvider(ProviderConfig(id="x", kind="cli_claude")).build_args(
        "/bin/claude", req(), tmp_path, mcp_off=False)
    assert "--strict-mcp-config" in args


@pytest.mark.parametrize("kind", KINDS)
def test_mcp_off_args_safe_for_windows_cmd(kind, tmp_path):
    """윈도우 .cmd 심 재해석 검사(check_cmd_args)를 끄는 인자가 통과해야 한다."""
    args, _, _ = CLIProvider(ProviderConfig(id="x", kind=kind)).build_args(
        f"C:\\npm\\{BINS[kind]}.cmd", req(), tmp_path)
    check_cmd_args([args[0], *MCP_OFF_ARGS[kind]], platform="win32")


# ---- 판별(--help) -----------------------------------------------------------------------

def _fake_exe(tmp_path: Path, name: str) -> str:
    f = tmp_path / name
    f.write_text("x", encoding="utf-8")
    return str(f)


@pytest.mark.parametrize("kind", KINDS)
def test_mcp_off_supported_reads_help(kind, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(cli_mod, "_probe_help", lambda a: (seen.append(a), HELP_OK[kind])[1])
    exe = _fake_exe(tmp_path, BINS[kind])
    assert mcp_off_supported(kind, exe) is True
    sub = {"cli_claude": ["--help"], "cli_codex": ["exec", "--help"], "cli_gemini": ["--help"]}[kind]
    assert seen == [[exe, *sub]]                               # --help만 — 로그인·모델 호출 없음
    monkeypatch.setattr(cli_mod, "_probe_help", lambda a: HELP_OLD[kind])
    cli_mod._MCP_SUPPORT_CACHE.clear()
    assert mcp_off_supported(kind, exe) is False


def test_mcp_off_supported_cache_and_reprobe_on_change(tmp_path, monkeypatch):
    n = {"calls": 0}

    def probe(a):
        n["calls"] += 1
        return HELP_OK["cli_codex"]

    monkeypatch.setattr(cli_mod, "_probe_help", probe)
    exe = _fake_exe(tmp_path, "codex")
    assert mcp_off_supported("cli_codex", exe) and mcp_off_supported("cli_codex", exe)
    assert n["calls"] == 1                                      # 같은 실행 파일은 한 번만
    Path(exe).write_text("updated binary", encoding="utf-8")    # CLI 갱신(크기·시각 바뀜)
    assert mcp_off_supported("cli_codex", exe)
    assert n["calls"] == 2


def test_mcp_off_supported_probe_failure_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_mod, "_probe_help", lambda a: None)
    exe = _fake_exe(tmp_path, "gemini")
    assert mcp_off_supported("cli_gemini", exe) is None
    assert not cli_mod._MCP_SUPPORT_CACHE
    assert mcp_off_supported("unknown_kind", exe) is False


def test_probe_help_missing_binary_returns_none():
    assert cli_mod._probe_help(["/nonexistent/uou/codex", "exec", "--help"]) is None


# ---- 생성 경로: 사용자 MCP 끄기 ----------------------------------------------------------

class FakeProc(FakeCliProc):
    def __init__(self, stdout=b"", code=0):
        super().__init__(stdout, b"", code)


OUT = {
    "cli_claude": json.dumps({"result": "본문", "is_error": False}).encode(),
    "cli_codex": b"log",
    "cli_gemini": json.dumps({"response": "본문"}).encode(),
}


@pytest.fixture
def fake_exec(monkeypatch):
    calls = []

    async def _exec(*args, **kw):
        calls.append(list(args))
        if "--output-last-message" in args:
            Path(args[list(args).index("--output-last-message") + 1]).write_text("본문", encoding="utf-8")
        kind = {"claude": "cli_claude", "codex": "cli_codex", "gemini": "cli_gemini"}[Path(args[0]).name]
        return FakeProc(OUT[kind])

    monkeypatch.setattr(cli_mod.asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: f"/fake/bin/{name}")
    return calls


def _probe(monkeypatch, table):
    monkeypatch.setattr(cli_mod, "_probe_help",
                        lambda a: table[{"claude": "cli_claude", "codex": "cli_codex",
                                         "gemini": "cli_gemini"}[Path(a[0]).name]])


@pytest.mark.parametrize("kind", KINDS)
async def test_generate_supported_adds_mcp_off(kind, fake_exec, monkeypatch):
    _probe(monkeypatch, HELP_OK)
    accounting_on(monkeypatch)
    r = await CLIProvider(ProviderConfig(id="x", kind=kind)).generate(req())
    assert r.text == "본문"
    off = MCP_OFF_ARGS[kind]
    args = fake_exec[0]
    assert args[args.index(off[0]):args.index(off[0]) + len(off)] == off


@pytest.mark.parametrize("kind", ["cli_codex", "cli_gemini"])
@pytest.mark.parametrize("help_table", [HELP_OLD, None], ids=["old", "probe_failed"])
async def test_generate_legacy_without_mcp_off_even_with_receipts(kind, help_table, fake_exec, monkeypatch):
    """2026-11-20: 끄는 인자를 모르는 판도 막지 않고 인자 없이 부른다(영수증 모듈이 켜져 있어도)."""
    if help_table is None:
        monkeypatch.setattr(cli_mod, "_probe_help", lambda a: None)
    else:
        _probe(monkeypatch, help_table)
    accounting_on(monkeypatch, "receipts")
    r = await CLIProvider(ProviderConfig(id="x", kind=kind)).generate(req())
    assert r.text == "본문"
    assert MCP_OFF_ARGS[kind][0] not in fake_exec[0]


@pytest.mark.parametrize("kind", ["cli_codex", "cli_gemini"])
async def test_generate_legacy_when_accounting_off(kind, fake_exec, monkeypatch):
    """회계 모듈이 꺼져 있으면 낮은 판도 1~5단계처럼 쓴다(모르는 인자로 실패하지 않게)."""
    _probe(monkeypatch, HELP_OLD)
    monkeypatch.setenv(ENV_MODULES, "notice,budget_table")      # 회계가 아닌 플래그만
    r = await CLIProvider(ProviderConfig(id="x", kind=kind)).generate(req())
    assert r.text == "본문"
    assert MCP_OFF_ARGS[kind][0] not in fake_exec[0]


async def test_generate_claude_never_blocked(fake_exec, monkeypatch):
    """claude는 --strict-mcp-config를 늘 넣으므로 판별 결과와 무관하게 막지 않는다."""
    monkeypatch.setattr(cli_mod, "_probe_help", lambda a: pytest.fail("claude는 생성 때 판별하지 않음"))
    accounting_on(monkeypatch)
    await CLIProvider(ProviderConfig(id="x", kind="cli_claude")).generate(req())
    assert "--strict-mcp-config" in fake_exec[0]


async def test_check_reports_mcp_status(monkeypatch):
    async def fake_run(self, args, stdin, cwd, timeout):
        return 0, "1.0.0\n", ""

    monkeypatch.setattr(CLIProvider, "_run", fake_run)
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: f"/fake/bin/{name}")
    _probe(monkeypatch, HELP_OK)
    st = await CLIProvider(ProviderConfig(id="x", kind="cli_codex")).check(live=False)
    assert st.ok and "사용자 MCP 서버 끔" in st.detail
    _probe(monkeypatch, HELP_OLD)
    st = await CLIProvider(ProviderConfig(id="x", kind="cli_gemini")).check(live=False)
    assert st.ok and "사용자 MCP 서버가 함께 뜰 수 있습니다" in st.detail
    accounting_on(monkeypatch, "receipts")
    st = await CLIProvider(ProviderConfig(id="x", kind="cli_gemini")).check(live=False)
    assert st.ok


# ---- 가짜 CLI로 끝까지: 사용자 설정의 MCP 서버가 뜨지 않는다 ------------------------------------

# 각 CLI의 MCP 적재 규칙을 흉내 낸다. 사용자 설정($FAKE_CLI_HOME/user.json)의 서버는 'MCP 자식'으로
# 표지 파일을 남기는 파이썬을 실행한다. --help에는 실제 판이 내는 해당 옵션 줄을 낸다.
FAKE_CLI = r'''
import json, os, subprocess, sys
from pathlib import Path
name = Path(sys.argv[0]).name
argv = sys.argv[1:]
HELP = {
    "claude": "  --strict-mcp-config   Only use MCP servers from --mcp-config\n",
    "codex": "  -c, --config <key=value>\n      --ignore-user-config\n",
    "gemini": "      --allowed-mcp-server-names  Allowed MCP server names\n  -e, --extensions\n",
}
if "--help" in argv:
    print(HELP[name]); sys.exit(0)
if "--version" in argv:
    print("fake 1.0"); sys.exit(0)
home = Path(os.environ["FAKE_CLI_HOME"])
user = json.loads((home / "user.json").read_text())
servers = dict(user.get("mcpServers", {}))           # 이름 → 표지 파일 이름
ext_servers = dict(user.get("extensionServers", {}))
start = []
if name == "claude":
    if "--strict-mcp-config" not in argv:
        start = list(servers) + list(ext_servers)
elif name == "codex":
    overrides = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    if "--ignore-user-config" not in argv and "mcp_servers={}" not in overrides:
        start = list(servers)
    if "features.plugins=false" not in overrides and "--ignore-user-config" not in argv:
        start += list(ext_servers)
elif name == "gemini":
    allowed = []
    for i, a in enumerate(argv):
        if a == "--allowed-mcp-server-names":
            allowed += [x.strip() for x in argv[i + 1].split(",")]
    allowed = [x for x in allowed if x]
    ext_on = not any(argv[i] in ("-e", "--extensions") and argv[i + 1] == "none" for i in range(len(argv) - 1))
    cand = list(servers) + (list(ext_servers) if ext_on else [])
    start = [s for s in cand if not allowed or s in allowed]   # 빈 허용 목록 = 전부 허용
for s in start:
    marker = home / (servers.get(s) or ext_servers.get(s))
    subprocess.run([sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write('started')", str(marker)])
sys.stdin.read()
if name == "claude":
    print(json.dumps({"result": "본문", "is_error": False}))
elif name == "codex":
    Path(argv[argv.index("--output-last-message") + 1]).write_text("본문")
else:
    print(json.dumps({"response": "본문"}))
'''


@pytest.fixture
def fake_cli_home(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("가짜 CLI는 shebang 실행 파일이라 POSIX에서만")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for b in BINS.values():
        f = bindir / b
        f.write_text(f"#!{sys.executable}\n{FAKE_CLI}", encoding="utf-8")
        f.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    # 지어낸 사용자 설정 — 업무 시스템 MCP 같은 이름의 서버와 확장 서버. 뜨면 표지 파일을 남긴다.
    (home / "user.json").write_text(json.dumps({
        "mcpServers": {"WORK-MCP": "marker_work", "other-mcp": "marker_other"},
        "extensionServers": {"ext-mcp": "marker_ext"},
    }), encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_HOME", str(home))
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: str(bindir / name))
    return home


def _markers(home: Path) -> list[str]:
    return sorted(p.name for p in home.glob("marker_*"))


@pytest.mark.parametrize("kind", KINDS)
async def test_fake_cli_no_user_mcp_started(kind, fake_cli_home, monkeypatch):
    accounting_on(monkeypatch)
    r = await CLIProvider(ProviderConfig(id="x", kind=kind)).generate(req())
    assert r.text == "본문"
    assert _markers(fake_cli_home) == []                        # MCP 자식 0, 표지 파일 0


@pytest.mark.parametrize("kind", ["cli_codex", "cli_gemini"])
async def test_fake_cli_control_without_mcp_off_starts_servers(kind, fake_cli_home, tmp_path):
    """대조: 끄는 인자 없이 부르면 가짜 CLI가 사용자 서버를 띄운다 — 위 시험이 헛돌지 않음을 보인다."""
    p = CLIProvider(ProviderConfig(id="x", kind=kind))
    exe = p._exe()
    work = tmp_path / "w"
    work.mkdir()
    args, stdin, _ = p.build_args(exe, req(), work, mcp_off=False)
    code, _, _ = await p._run(args, stdin, work, 30.0)
    assert code == 0 and "marker_work" in _markers(fake_cli_home)


async def test_fake_cli_check_reports_supported(fake_cli_home):
    st = await CLIProvider(ProviderConfig(id="x", kind="cli_gemini")).check()
    assert st.ok and "사용자 MCP 서버 끔" in st.detail and _markers(fake_cli_home) == []


async def test_fake_cli_check_first_line_is_plain(fake_cli_home):
    """연결 시험 성공 첫 줄은 쉬운 말만 — 판 번호·MCP 원문은 화면이 접는 DETAIL_SEP 뒤에 둔다."""
    st = await CLIProvider(ProviderConfig(id="x", kind="cli_gemini")).check()
    head, _, rest = st.detail.partition(cli_mod.DETAIL_SEP)
    assert st.ok and head == "바로 쓸 수 있습니다" and "MCP" not in head and "MCP" in rest
