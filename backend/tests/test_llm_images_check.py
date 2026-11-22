"""2026-11-20 LLM 개편 시험(D1·D5·D7·D8·D9). 실제 CLI·서버에는 접속하지 않는다(가짜 하위 프로세스·가짜 전송).

값은 모두 지어낸 것이다.
"""
import base64
import json
from pathlib import Path

import httpx
import pytest

from app import settings as settings_mod
from app.contracts import SETTINGS_SCHEMA_VERSION, Settings
from app.llm import cli as cli_mod
from app.llm import guide
from app.llm.api import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.llm.base import GenRequest, ImagePart, Message, ProviderConfig, ProviderError, TextPart
from app.llm.cli import CLIProvider
from app.llm.openai_compat import OpenAICompatProvider

PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\n fake-png").decode()
JPG_B64 = base64.b64encode(b"\xff\xd8\xff fake-jpg").decode()


def img_req(**kw):
    return GenRequest(system="영수증을 읽으세요", messages=[Message(role="user", content=[
        TextPart(text="합계를 알려 주세요"),
        ImagePart(media_type="image/png", data_b64=PNG_B64),
        ImagePart(media_type="image/jpeg", data_b64=JPG_B64),
    ])], **kw)


def text_req():
    return GenRequest(system="지시문", messages=[Message(role="user", content="질문")])


class Recorder:
    def __init__(self, payload):
        self.payload, self.requests = payload, []

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(200, json=self.payload)

    @property
    def body(self):
        return json.loads(self.requests[-1].content)

    @property
    def transport(self):
        return httpx.MockTransport(self)


# ---- D8 기본 제한 시간 ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind,expect", [
    ("cli_claude", 300.0), ("cli_codex", 300.0), ("cli_gemini", 300.0),
    ("api_anthropic", 180.0), ("api_openai", 180.0), ("api_gemini", 180.0), ("openai_compat", 180.0),
])
def test_default_timeout_by_kind(kind, expect):
    assert ProviderConfig(id="x", kind=kind).timeout_s == expect
    assert ProviderConfig.model_validate({"id": "x", "kind": kind, "timeout_s": None}).timeout_s == expect
    assert ProviderConfig(id="x", kind=kind, timeout_s=42).timeout_s == 42


def test_provider_config_has_no_locality_or_thinking():
    c = ProviderConfig(id="x", kind="openai_compat", base_url="https://api.example.com/v1")
    for name in ("locality", "supports_thinking"):
        assert not hasattr(c, name)
    assert "thinking" not in GenRequest.model_fields
    # 옛 호출부가 thinking=False를 넘겨도 무시된다(깨지지 않는다)
    assert GenRequest(messages=[Message(role="user", content="a")], thinking=False).model_dump().get("thinking") is None


# ---- D5 API 이미지 형식 --------------------------------------------------------------------------

async def test_anthropic_image_blocks():
    rec = Recorder({"content": [{"type": "text", "text": "12,000원"}]})
    cfg = ProviderConfig(id="an", kind="api_anthropic", model="m")
    r = await AnthropicProvider(cfg, "k", transport=rec.transport).generate(img_req())
    content = rec.body["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "합계를 알려 주세요"}
    assert content[1] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG_B64}}
    assert content[2]["source"]["media_type"] == "image/jpeg"
    assert r.text == "12,000원"


async def test_openai_api_image_url():
    rec = Recorder({"choices": [{"message": {"content": "답"}}]})
    cfg = ProviderConfig(id="oa", kind="api_openai", model="m")
    await OpenAIProvider(cfg, "k", transport=rec.transport).generate(img_req())
    content = rec.body["messages"][1]["content"]
    assert content[1] == {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG_B64}"}}


async def test_gemini_api_inline_data():
    rec = Recorder({"candidates": [{"content": {"parts": [{"text": "답"}]}}]})
    cfg = ProviderConfig(id="gm", kind="api_gemini", model="g")
    await GeminiProvider(cfg, "k", transport=rec.transport).generate(img_req())
    parts = rec.body["contents"][0]["parts"]
    assert parts[0] == {"text": "합계를 알려 주세요"}
    assert parts[1] == {"inlineData": {"mimeType": "image/png", "data": PNG_B64}}
    assert parts[2]["inlineData"]["mimeType"] == "image/jpeg"


async def test_openai_compat_image_any_address():
    """D2·D3: openai_compat는 주소와 상관없이(학외 주소도) 이미지를 보낸다."""
    rec = Recorder({"choices": [{"message": {"content": "답"}}]})
    cfg = ProviderConfig(id="c", kind="openai_compat", base_url="https://llm.example.com/v1")
    await OpenAICompatProvider(cfg, None, transport=rec.transport).generate(img_req())
    assert rec.body["messages"][1]["content"][2]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "chat_template_kwargs" not in rec.body   # 요청 단위 thinking 덮어쓰기는 없다(D6)


# ---- D5 CLI 명령 조립 -----------------------------------------------------------------------------

def test_claude_image_args_and_stdin(tmp_path):
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude", model="sonnet"))
    args, stdin, out = p.build_args("/bin/claude", img_req(), tmp_path)
    assert args[:8] == ["/bin/claude", "-p", "--input-format", "stream-json",
                        "--output-format", "stream-json", "--verbose", "--tools"]
    assert args[args.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in args and "--no-session-persistence" in args   # S17 유지
    assert out is None and not (tmp_path / cli_mod.IMAGE_DIR).exists()          # claude는 파일을 쓰지 않는다
    assert stdin.endswith("\n") and stdin.count("\n") == 1
    line = json.loads(stdin)
    assert line["type"] == "user" and line["message"]["role"] == "user"
    content = line["message"]["content"]
    assert content[0]["type"] == "text" and "[지시]\n영수증을 읽으세요" in content[0]["text"]
    assert content[1] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG_B64}}
    assert content[2]["source"]["media_type"] == "image/jpeg"
    assert not any(PNG_B64 in a for a in args)   # 그림 자료는 명령줄에 두지 않는다


def test_claude_text_args_unchanged(tmp_path):
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude"))
    args, stdin, _ = p.build_args("/bin/claude", text_req(), tmp_path)
    assert args[:4] == ["/bin/claude", "-p", "--output-format", "json"]
    assert "--input-format" not in args and "--verbose" not in args
    assert stdin.startswith("[지시]\n지시문")


def test_codex_image_args(tmp_path):
    p = CLIProvider(ProviderConfig(id="cx", kind="cli_codex"))
    args, stdin, out = p.build_args("/bin/codex", img_req(), tmp_path, mcp_off=True)
    folder = tmp_path / cli_mod.IMAGE_DIR
    a, b = folder / "image_1.png", folder / "image_2.jpg"
    assert args[:6] == ["/bin/codex", "exec", "-i", str(a), "-i", str(b)]
    assert args[6].startswith("--")                       # -i 값 목록 바로 뒤는 다른 인자
    assert args[-1] == "-" and "--ignore-user-config" in args
    assert a.read_bytes() == base64.b64decode(PNG_B64) and b.read_bytes() == base64.b64decode(JPG_B64)
    assert "합계를 알려 주세요" in stdin and PNG_B64 not in stdin


def test_gemini_image_args(tmp_path):
    p = CLIProvider(ProviderConfig(id="gm", kind="cli_gemini"))
    args, stdin, _ = p.build_args("/bin/gemini", img_req(), tmp_path, mcp_off=True)
    folder = tmp_path / cli_mod.IMAGE_DIR
    assert args[args.index("--include-directories") + 1] == str(folder)
    prompt = args[args.index("-p") + 1]
    assert "@images/image_1.png" in prompt and "@images/image_2.jpg" in prompt
    assert (folder / "image_1.png").exists() and "--allowed-mcp-server-names" in args
    assert "합계를 알려 주세요" in stdin


def test_gemini_codex_text_only_write_no_images(tmp_path):
    for kind in ("cli_codex", "cli_gemini"):
        args, _, _ = CLIProvider(ProviderConfig(id="x", kind=kind)).build_args("/bin/x", text_req(), tmp_path)
        assert "-i" not in args and "--include-directories" not in args
    assert not (tmp_path / cli_mod.IMAGE_DIR).exists()


def test_bad_base64_is_provider_error(tmp_path):
    bad = GenRequest(messages=[Message(role="user", content=[ImagePart(media_type="image/png", data_b64="@@@")])])
    with pytest.raises(ProviderError, match="base64"):
        CLIProvider(ProviderConfig(id="cx", kind="cli_codex")).build_args("/bin/codex", bad, tmp_path)


class FakeProc:
    def __init__(self, stdout=b"", stderr=b"", code=0):
        self._out, self._err, self.returncode = stdout, stderr, code
        self.stdin_data = None

    async def communicate(self, data=None):
        self.stdin_data = data
        return self._out, self._err

    def kill(self):
        pass

    async def wait(self):
        return self.returncode


@pytest.fixture
def fake_exec(monkeypatch):
    calls = []
    state = {"procs": [], "before": None}

    async def _exec(*args, **kw):
        calls.append({"args": list(args), **kw})
        if state["before"]:
            state["before"](list(args), kw)
        procs = state["procs"]
        return procs.pop(0) if len(procs) > 1 else procs[0]

    monkeypatch.setattr(cli_mod.asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: f"/fake/bin/{name}")
    monkeypatch.setattr(cli_mod, "mcp_off_supported", lambda kind, exe: True)
    return calls, state


def stream_out(result="12,000원", is_error=False):
    lines = [{"type": "system", "subtype": "init"},
             {"type": "assistant", "message": {"content": [{"type": "text", "text": result}]}},
             {"type": "result", "subtype": "success", "is_error": is_error, "result": result,
              "usage": {"input_tokens": 11, "output_tokens": 3}, "modelUsage": {"claude-x": {}}}]
    return ("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n").encode()


async def test_claude_image_generate_parses_stream(fake_exec):
    calls, state = fake_exec
    state["procs"] = [FakeProc(stdout=stream_out())]
    r = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).generate(img_req())
    assert r.text == "12,000원" and r.usage.input_tokens == 11 and r.model == "claude-x"
    sent = json.loads(state["procs"][0].stdin_data.decode())
    assert sent["message"]["content"][1]["type"] == "image"


async def test_claude_image_generate_stream_error(fake_exec):
    _, state = fake_exec
    state["procs"] = [FakeProc(stdout=stream_out("Not logged in · Please run /login", is_error=True), code=1)]
    with pytest.raises(ProviderError, match="Not logged in"):
        await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).generate(img_req())


@pytest.mark.parametrize("kind", ["cli_codex", "cli_gemini"])
async def test_cli_image_files_removed_after_run(fake_exec, kind):
    calls, state = fake_exec
    seen = {}

    def before(args, kw):
        folder = Path(kw["cwd"]) / cli_mod.IMAGE_DIR
        seen["files"] = sorted(p.name for p in folder.iterdir())
        seen["folder"] = folder

    state["before"] = before
    out = b'{"response": "ok"}' if kind == "cli_gemini" else b"ok"
    state["procs"] = [FakeProc(stdout=out)]
    await CLIProvider(ProviderConfig(id="x", kind=kind)).generate(img_req())
    assert seen["files"] == ["image_1.png", "image_2.jpg"]
    assert not seen["folder"].exists()


async def test_cli_image_files_removed_on_failure(fake_exec):
    _, state = fake_exec
    seen = {}
    state["before"] = lambda args, kw: seen.setdefault("folder", Path(kw["cwd"]) / cli_mod.IMAGE_DIR)
    state["procs"] = [FakeProc(stderr=b"boom", code=2)]
    with pytest.raises(ProviderError, match="종료 코드 2"):
        await CLIProvider(ProviderConfig(id="x", kind="cli_codex")).generate(img_req())
    assert not seen["folder"].exists()


# ---- D7 점검 --------------------------------------------------------------------------------------

async def test_check_not_installed_gives_guide(monkeypatch):
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: None)
    st = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).check()
    assert not st.ok and st.installed is False and st.version is None and st.logged_in is None
    # 공식 설치 스크립트를 먼저, npm 설치는 다른 방법으로 함께 보인다
    assert any("claude.ai/install" in g for g in st.guide)
    assert any("npm install -g @anthropic-ai/claude-code" in g for g in st.guide)
    first = next(i for i, g in enumerate(st.guide) if "claude.ai/install" in g)
    npm = next(i for i, g in enumerate(st.guide) if "npm install -g" in g)
    assert first < npm
    assert any("코덱스" in a and "제미나이" in a for a in st.alternatives)
    assert any("API" in a for a in st.alternatives)


async def test_check_logged_in(fake_exec):
    calls, state = fake_exec
    state["procs"] = [FakeProc(stdout=b"2.1.173 (Claude Code)\n"),
                      FakeProc(stdout=json.dumps({"result": "확인", "is_error": False,
                                                  "modelUsage": {"claude-x": {}}}).encode())]
    st = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).check()
    assert st.ok and st.installed and st.logged_in is True
    assert st.version == "2.1.173 (Claude Code)" and st.kind == "cli_claude" and st.model == "claude-x"
    assert calls[0]["args"][1:] == ["--version"]
    live = calls[1]["args"]
    assert live[:4] == ["/fake/bin/claude", "-p", "--output-format", "json"]
    assert "--strict-mcp-config" in live
    assert cli_mod.CHECK_PROMPT in state["procs"][-1].stdin_data.decode()   # 짧은 실제 호출


async def test_check_not_logged_in(fake_exec):
    _, state = fake_exec
    state["procs"] = [FakeProc(stdout=b"0.155.0\n"), FakeProc(stderr=b"Error: Not logged in. Run codex login", code=1)]
    st = await CLIProvider(ProviderConfig(id="cx", kind="cli_codex")).check()
    assert not st.ok and st.installed and st.version == "0.155.0" and st.logged_in is False
    assert "로그인이 필요합니다" in st.detail
    assert any("codex login" in g for g in st.guide)
    assert any("클로드" in a for a in st.alternatives)


async def test_check_other_failure_keeps_logged_in_unknown(fake_exec):
    _, state = fake_exec
    state["procs"] = [FakeProc(stdout=b"0.29.7\n"), FakeProc(stdout=b"not json")]
    st = await CLIProvider(ProviderConfig(id="gm", kind="cli_gemini")).check()
    assert not st.ok and st.logged_in is None and "시험 질문이 실패했습니다" in st.detail and st.guide
    # 원문은 쉬운 안내 뒤 DETAIL_SEP에(화면은 접힌 '자세히'), 안내 쪽에는 영어 원문·'CLI'가 없다
    head, _, raw = st.detail.partition(cli_mod.DETAIL_SEP)
    assert "CLI" not in head and "출력을 해석할 수 없습니다" in raw


async def test_check_login_failure_keeps_cli_json_in_detail_only(fake_exec):
    """종료 코드 1 + JSON 결과 줄(실제 claude 판의 로그인 오류 꼴)이 결과 줄 앞에 그대로 나오지 않는다."""
    _, state = fake_exec
    body = json.dumps({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"})
    state["procs"] = [FakeProc(stdout=b"2.1.173 (Claude Code)\n"), FakeProc(stdout=body.encode(), code=1)]
    st = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).check()
    assert not st.ok and st.logged_in is False
    head, _, raw = st.detail.partition(cli_mod.DETAIL_SEP)
    assert "로그인이 필요합니다" in head and "[연결 시험]" in head
    assert "종료 코드" not in head and '{"type"' not in head and "CLI" not in head
    assert "종료 코드 1" in raw and '"type": "result"' in raw


async def test_check_limit_and_timeout_hints(fake_exec):
    _, state = fake_exec
    state["procs"] = [FakeProc(stdout=b"2.1.173\n"), FakeProc(stderr=b"Claude AI usage limit reached", code=1)]
    st = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).check()
    head = st.detail.partition(cli_mod.DETAIL_SEP)[0]
    assert "사용 한도" in head and st.logged_in is None
    hint = cli_mod.check_hint("cli_claude", "x 응답 시간(20초)이 초과돼 중단했습니다", cause="timeout", timeout_s=20)
    assert hint.startswith("시험 질문에 정해진 시간(20초)") and cli_mod.DETAIL_SEP in hint


async def test_check_live_false_skips_call(fake_exec):
    calls, state = fake_exec
    state["procs"] = [FakeProc(stdout=b"2.1.173\n")]
    st = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).check(live=False)
    assert st.ok and st.logged_in is None and len(calls) == 1


async def test_api_check_failure_has_guide():
    st = await AnthropicProvider(ProviderConfig(id="an", kind="api_anthropic", model="m"), None).check()
    assert not st.ok and st.guide == [guide.API_GUIDE] and st.alternatives and st.kind == "api_anthropic"


def test_login_word_detection():
    assert guide.looks_like_login_error("Invalid API key · Please run /login")
    assert guide.looks_like_login_error("401 Unauthorized")
    assert not guide.looks_like_login_error("응답 시간(300초)이 초과돼 중단했습니다")


# ---- D9 설정 판 번호·옮기기 ------------------------------------------------------------------------

def test_settings_default_is_claude_cli():
    s = Settings()
    assert s.schema_version == SETTINGS_SCHEMA_VERSION == 2
    assert s.default_provider == "claude" and s.module_providers == {}
    assert [p.model_dump(include={"id", "kind", "concurrency", "timeout_s"}) for p in s.providers] == [
        {"id": "claude", "kind": "cli_claude", "concurrency": 1, "timeout_s": 300.0}]
    assert "precise_provider" not in Settings.model_fields


def test_load_missing_file_gives_default_without_writing(tmp_path):
    s = settings_mod.load(tmp_path)
    assert s.default_provider == "claude" and not (tmp_path / "settings.json").exists()


def test_load_old_settings_drops_llm_and_keeps_rest(tmp_path):
    old = {
        "events_root": str(tmp_path),
        "profile": {"name": "가상인", "department": "가상팀"},
        "providers": [{"id": "dgx", "kind": "openai_compat", "base_url": "http://10.0.0.5/v1"},
                      {"id": "an", "kind": "api_anthropic", "model": "m"}],
        "default_provider": "dgx",
        "module_providers": {"receipts": "dgx"},
        "precise_provider": "an",
        "preview_modules": ["retro"],
    }
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    s = settings_mod.load(tmp_path)
    assert [p.id for p in s.providers] == ["claude"] and s.default_provider == "claude"
    assert s.module_providers == {} and s.schema_version == 2
    assert s.profile.name == "가상인" and s.events_root == str(tmp_path) and s.preview_modules == ["retro"]
    saved = json.loads(path.read_text(encoding="utf-8"))   # 바꾼 값을 곧바로 저장한다
    assert saved["schema_version"] == 2 and saved["default_provider"] == "claude"
    assert "precise_provider" not in saved and [p["id"] for p in saved["providers"]] == ["claude"]
    assert saved["profile"]["department"] == "가상팀"


def test_load_current_settings_keeps_llm(tmp_path):
    s = Settings(providers=[ProviderConfig(id="cx", kind="cli_codex")], default_provider="cx",
                 module_providers={"budget_table": "cx"})
    settings_mod.save(s, tmp_path)
    back = settings_mod.load(tmp_path)
    assert [p.id for p in back.providers] == ["cx"] and back.module_providers == {"budget_table": "cx"}


def test_old_secrets_untouched(tmp_path, monkeypatch):
    """옛 공급자의 키체인 비밀값은 건드리지 않는다(옮기기는 설정 파일만 고친다)."""
    from app import secrets as secret_store
    touched = []
    for name in ("set_secret", "delete_secret"):
        monkeypatch.setattr(secret_store, name, lambda *a, **k: touched.append(a))
    (tmp_path / "settings.json").write_text(json.dumps({"providers": [{"id": "an", "kind": "api_anthropic"}],
                                                        "default_provider": "an"}), encoding="utf-8")
    settings_mod.load(tmp_path)
    assert touched == []

