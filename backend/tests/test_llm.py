"""AI 호출 계층 시험. 실제 서버·CLI에는 접속하지 않는다(가짜 전송·가짜 하위 프로세스)."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.contracts import Profile, Settings
from app.llm import cli as cli_mod
from app.llm import router
from app.llm.api import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.llm.base import GenRequest, GenResult, Message, ProviderConfig, ProviderError
from app.llm.cli import CLIProvider
from app.llm.masking import MaskLeak
from app.llm.openai_compat import OpenAICompatProvider, extract_json
from app.llm.providers import make_provider
from app.llm.queue import ProviderQueue
from app.modules.manifest import ModuleManifest

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}


def req(text="안녕", **kw):
    return GenRequest(system=kw.pop("system", "지시문"), messages=[Message(role="user", content=text)], **kw)


class Recorder:
    """httpx.MockTransport 처리기 — 요청을 기록하고 정해진 응답을 돌려준다."""

    def __init__(self, status=200, payload=None):
        self.status, self.payload, self.requests = status, payload or {}, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=self.payload)

    @property
    def body(self):
        return json.loads(self.requests[-1].content)

    @property
    def transport(self):
        return httpx.MockTransport(self)


def chat_payload(content, **msg):
    return {"model": "m", "choices": [{"message": {"content": content, **msg}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 5}}


# ---- extract_json ------------------------------------------------------------

@pytest.mark.parametrize("text", [
    '{"a": "x"}',
    '```json\n{"a": "x"}\n```',
    '결과입니다:\n{"a": "x"}\n이상입니다.',
])
def test_extract_json_tolerant(text):
    assert extract_json(text) == {"a": "x"}


def test_extract_json_fails():
    with pytest.raises(ProviderError):
        extract_json("JSON 없음")


# ---- openai_compat -----------------------------------------------------------

async def test_openai_compat_request_shape():
    rec = Recorder(payload=chat_payload('{"a": "값"}'))
    cfg = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://onprem.test/v1/",
                         model="qwen", options={"disable_thinking": True})
    p = OpenAICompatProvider(cfg, "tok", transport=rec.transport)
    r = await p.generate(req(json_schema=SCHEMA, temperature=0.2))
    sent = rec.requests[-1]
    assert str(sent.url) == "http://onprem.test/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer tok"
    b = rec.body
    assert b["messages"][0] == {"role": "system", "content": "지시문"}
    assert b["messages"][1] == {"role": "user", "content": "안녕"}
    assert b["chat_template_kwargs"] == {"enable_thinking": False}
    assert b["response_format"]["type"] == "json_schema"
    assert b["response_format"]["json_schema"] == {"name": "output", "schema": SCHEMA, "strict": True}
    assert b["model"] == "qwen" and b["temperature"] == 0.2
    assert r.parsed == {"a": "값"} and r.usage.output_tokens == 5 and r.provider_id == "dgx"


async def test_openai_compat_no_secret_no_header():
    rec = Recorder(payload=chat_payload("답"))
    cfg = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://onprem.test/v1")
    r = await OpenAICompatProvider(cfg, None, transport=rec.transport).generate(req())
    assert "authorization" not in rec.requests[-1].headers
    assert "chat_template_kwargs" not in rec.body and "response_format" not in rec.body
    assert r.text == "답" and r.parsed is None


async def test_openai_compat_reasoning_only_errors():
    rec = Recorder(payload=chat_payload(None, reasoning_content="생각 중…"))
    cfg = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://onprem.test/v1")
    with pytest.raises(ProviderError, match="생각 모드"):
        await OpenAICompatProvider(cfg, None, transport=rec.transport).generate(req())


async def test_openai_compat_check():
    rec = Recorder(payload={"data": [{"id": "qwen"}]})
    cfg = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://onprem.test/v1", model="qwen")
    st = await OpenAICompatProvider(cfg, "k", transport=rec.transport).check()
    assert st.ok and str(rec.requests[-1].url) == "http://onprem.test/v1/models"
    bad = Recorder(status=401, payload={"error": "unauthorized"})
    st = await OpenAICompatProvider(cfg, "k", transport=bad.transport).check()
    assert not st.ok and "키가 틀렸습니다" in st.detail


async def test_openai_compat_bad_json_in_structured_reply():
    rec = Recorder(payload=chat_payload("형식 없는 답"))
    cfg = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://onprem.test/v1")
    with pytest.raises(ProviderError):
        await OpenAICompatProvider(cfg, None, transport=rec.transport).generate(req(json_schema=SCHEMA))


# ---- api ---------------------------------------------------------------------

async def test_anthropic_shape_and_tool_forcing():
    rec = Recorder(payload={"model": "c", "content": [
        {"type": "tool_use", "name": "output", "input": {"a": "값"}}],
        "usage": {"input_tokens": 1, "output_tokens": 2}})
    cfg = ProviderConfig(id="an", kind="api_anthropic", model="claude-x")
    r = await AnthropicProvider(cfg, "sk-test", transport=rec.transport).generate(req(json_schema=SCHEMA))
    sent = rec.requests[-1]
    assert str(sent.url) == "https://api.anthropic.com/v1/messages"
    assert sent.headers["x-api-key"] == "sk-test"
    assert sent.headers["anthropic-version"] == "2023-06-01"
    b = rec.body
    assert b["system"] == "지시문" and b["max_tokens"] == 4096
    assert b["messages"] == [{"role": "user", "content": "안녕"}]
    assert b["tools"][0]["input_schema"] == SCHEMA
    assert b["tool_choice"] == {"type": "tool", "name": "output"}
    assert r.parsed == {"a": "값"} and json.loads(r.text) == {"a": "값"}


async def test_anthropic_plain_text_and_base_url():
    rec = Recorder(payload={"content": [{"type": "text", "text": "답"}]})
    cfg = ProviderConfig(id="an", kind="api_anthropic", model="m", base_url="http://proxy.test/v1/")
    r = await AnthropicProvider(cfg, "k", transport=rec.transport).generate(req())
    assert str(rec.requests[-1].url) == "http://proxy.test/v1/messages"
    assert "tools" not in rec.body and r.text == "답"


async def test_openai_api_shape():
    rec = Recorder(payload=chat_payload('{"a":"x"}'))
    cfg = ProviderConfig(id="oa", kind="api_openai", model="gpt-x")
    r = await OpenAIProvider(cfg, "sk", transport=rec.transport).generate(req(json_schema=SCHEMA))
    sent = rec.requests[-1]
    assert str(sent.url) == "https://api.openai.com/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer sk"
    assert rec.body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert rec.body["messages"][0]["role"] == "system"
    assert r.parsed == {"a": "x"}


async def test_gemini_shape():
    rec = Recorder(payload={"candidates": [{"content": {"parts": [
        {"text": "생각", "thought": True}, {"text": '{"a": "x"}'}]}}],
        "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 6}})
    cfg = ProviderConfig(id="gm", kind="api_gemini", model="gemini-x")
    multi = GenRequest(system="지시", messages=[Message(role="user", content="질문"),
                                               Message(role="assistant", content="답"),
                                               Message(role="user", content="다시")],
                       json_schema=SCHEMA)
    r = await GeminiProvider(cfg, "gk", transport=rec.transport).generate(multi)
    sent = rec.requests[-1]
    assert str(sent.url) == ("https://generativelanguage.googleapis.com/v1beta/"
                             "models/gemini-x:generateContent")
    assert sent.headers["x-goog-api-key"] == "gk"
    b = rec.body
    assert b["systemInstruction"] == {"parts": [{"text": "지시"}]}
    assert [c["role"] for c in b["contents"]] == ["user", "model", "user"]
    assert b["generationConfig"]["responseMimeType"] == "application/json"
    assert b["generationConfig"]["responseSchema"] == SCHEMA
    assert r.parsed == {"a": "x"} and r.usage.input_tokens == 4


@pytest.mark.parametrize("cls,kind", [(AnthropicProvider, "api_anthropic"),
                                      (OpenAIProvider, "api_openai"), (GeminiProvider, "api_gemini")])
async def test_api_requires_model_and_key(cls, kind):
    with pytest.raises(ProviderError, match="모델"):
        await cls(ProviderConfig(id="x", kind=kind), "k").generate(req())
    with pytest.raises(ProviderError, match="키"):
        await cls(ProviderConfig(id="x", kind=kind, model="m"), None).generate(req())


async def test_api_401_message():
    rec = Recorder(status=401, payload={})
    cfg = ProviderConfig(id="oa", kind="api_openai", model="m")
    with pytest.raises(ProviderError, match="키가 틀렸습니다"):
        await OpenAIProvider(cfg, "bad", transport=rec.transport).generate(req())


def test_make_provider_kinds():
    assert isinstance(make_provider(ProviderConfig(id="a", kind="openai_compat", base_url="http://x.test"), None),
                      OpenAICompatProvider)
    assert isinstance(make_provider(ProviderConfig(id="b", kind="cli_codex"), None), CLIProvider)
    assert isinstance(make_provider(ProviderConfig(id="c", kind="api_gemini"), "k"), GeminiProvider)


# ---- cli ---------------------------------------------------------------------

class FakeProc:
    def __init__(self, stdout=b"", stderr=b"", code=0, hang=False, on_start=None):
        self._out, self._err, self.returncode, self._hang = stdout, stderr, code, hang
        self.stdin_data = None
        self.killed = False

    async def communicate(self, data=None):
        self.stdin_data = data
        if self._hang:
            await asyncio.sleep(10)
        return self._out, self._err

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


@pytest.fixture
def fake_exec(monkeypatch):
    calls = []
    state = {"proc": FakeProc(), "before": None}

    async def _exec(*args, **kw):
        calls.append({"args": list(args), **kw})
        if state["before"]:
            state["before"](list(args), kw)
        return state["proc"]

    monkeypatch.setattr(cli_mod.asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: f"/fake/bin/{name}")
    return calls, state


async def test_cli_claude_args_and_parse(fake_exec):
    calls, state = fake_exec
    out = {"type": "result", "is_error": False, "result": "", "structured_output": {"a": "값"},
           "usage": {"input_tokens": 7, "output_tokens": 9}}
    state["proc"] = FakeProc(stdout=json.dumps(out).encode())
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude", model="sonnet"))
    r = await p.generate(req("질문", json_schema=SCHEMA))
    args = calls[0]["args"]
    assert args[:4] == ["/fake/bin/claude", "-p", "--output-format", "json"]
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--model") + 1] == "sonnet"
    # 지시·스키마·프롬프트는 모두 표준 입력으로 — 명령줄(윈도우 cmd.exe 재해석·프로세스 목록)에 두지 않는다.
    assert "--system-prompt" not in args and "--json-schema" not in args
    assert not any("질문" in a or "지시문" in a for a in args)
    stdin = state["proc"].stdin_data.decode("utf-8")
    assert "[지시]\n지시문" in stdin and "[사용자]\n질문" in stdin
    assert json.dumps(SCHEMA, ensure_ascii=False) in stdin
    cwd = Path(calls[0]["cwd"])
    assert cwd.name.startswith("uou_llm_") and not cwd.exists()  # 매 호출 새 임시 폴더, 끝나면 지움
    assert r.parsed == {"a": "값"} and r.usage.output_tokens == 9


async def test_cli_claude_text_result(fake_exec):
    calls, state = fake_exec
    state["proc"] = FakeProc(stdout=json.dumps({"result": "본문", "is_error": False}).encode())
    r = await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).generate(req())
    assert r.text == "본문" and "--json-schema" not in calls[0]["args"] and "--model" not in calls[0]["args"]


async def test_cli_codex_args_and_output_file(fake_exec):
    calls, state = fake_exec

    def before(args, kw):
        # codex가 마지막 메시지를 파일에 쓰는 것을 흉내 낸다.
        out = Path(args[args.index("--output-last-message") + 1])
        schema = Path(args[args.index("--output-schema") + 1])
        assert json.loads(schema.read_text(encoding="utf-8")) == SCHEMA
        assert out.parent == Path(kw["cwd"])
        out.write_text('{"a": "x"}', encoding="utf-8")

    state["before"] = before
    state["proc"] = FakeProc(stdout=b"log lines")
    r = await CLIProvider(ProviderConfig(id="cx", kind="cli_codex")).generate(req("질문", json_schema=SCHEMA))
    args = calls[0]["args"]
    assert args[:2] == ["/fake/bin/codex", "exec"] and args[-1] == "-"
    assert args[args.index("--sandbox") + 1] == "read-only"
    stdin = state["proc"].stdin_data.decode("utf-8")
    assert "지시문" in stdin and "질문" in stdin             # codex는 시스템 지시를 앞에 붙인다
    assert r.parsed == {"a": "x"}


async def test_cli_gemini_args_and_parse(fake_exec):
    calls, state = fake_exec
    state["proc"] = FakeProc(stdout=json.dumps({"response": "```json\n{\"a\": \"x\"}\n```"}).encode())
    r = await CLIProvider(ProviderConfig(id="gm", kind="cli_gemini", model="g")).generate(req(json_schema=SCHEMA))
    args = calls[0]["args"]
    assert args[0] == "/fake/bin/gemini" and "-p" in args
    assert args[args.index("--output-format") + 1] == "json"
    assert args[args.index("--approval-mode") + 1] == "plan"
    assert "JSON 스키마" in state["proc"].stdin_data.decode("utf-8")
    assert r.parsed == {"a": "x"}


async def test_cli_not_installed(monkeypatch):
    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: None)
    with pytest.raises(ProviderError, match="claude CLI가 설치돼 있지 않습니다"):
        await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).generate(req())
    st = await CLIProvider(ProviderConfig(id="cx", kind="cli_codex")).check()
    assert not st.ok and "codex CLI가 설치돼 있지 않습니다" in st.detail


async def test_cli_timeout_kills(fake_exec):
    calls, state = fake_exec
    state["proc"] = FakeProc(hang=True)
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude", timeout_s=0.05))
    with pytest.raises(ProviderError, match="초과"):
        await p.generate(req())
    assert state["proc"].killed


async def test_cli_nonzero_exit(fake_exec):
    _, state = fake_exec
    state["proc"] = FakeProc(stderr=b"not logged in", code=1)
    with pytest.raises(ProviderError, match="종료 코드 1"):
        await CLIProvider(ProviderConfig(id="cc", kind="cli_claude")).generate(req())


# ---- router ------------------------------------------------------------------

class FakeProvider:
    """받은 요청을 기록하고, 받은 내용을 그대로 되돌려준다(가림 왕복 확인용)."""

    def __init__(self, config, delay=0.0, tracker=None):
        self.config, self.delay, self.tracker, self.seen = config, delay, tracker, []

    async def generate(self, r: GenRequest) -> GenResult:
        self.seen.append(r)
        if self.tracker is not None:
            self.tracker["now"] += 1
            self.tracker["max"] = max(self.tracker["max"], self.tracker["now"])
        await asyncio.sleep(self.delay)
        if self.tracker is not None:
            self.tracker["now"] -= 1
        echo = r.messages[-1].content
        return GenResult(text=f"받음: {echo}", parsed={"echo": echo, "list": [echo]}, model="fake")

    async def check(self):
        raise AssertionError


ONPREM = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://10.0.0.5:8000/v1", concurrency=2)
EXTERNAL = ProviderConfig(id="claude", name="Claude CLI", kind="cli_claude")


def settings(**kw):
    base = dict(providers=[ONPREM, EXTERNAL], default_provider="dgx",
                profile=Profile(name="김교직"))
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def manifests(monkeypatch):
    table = {
        "budget": ModuleManifest(id="budget", name="예산표", stage=2, external_model_allowed=False),
        "plan": ModuleManifest(id="plan", name="계획서", stage=2),
    }
    monkeypatch.setattr(router, "_manifest", lambda mid: table.get(mid))
    return table


@pytest.fixture
def fake_providers(monkeypatch):
    made = []

    def _make(config, secret):
        p = FakeProvider(config)
        p.secret = secret
        made.append(p)
        return p

    monkeypatch.setattr(router, "make_provider", _make)
    return made


def test_resolve_default_and_module_override(manifests):
    s = settings(module_providers={"plan": "claude"})
    assert router.resolve(s, None).id == "dgx"
    assert router.resolve(s, "budget").id == "dgx"
    assert router.resolve(s, "plan").id == "claude"


def test_resolve_errors(manifests):
    with pytest.raises(ProviderError, match="정해지지 않았습니다"):
        router.resolve(Settings(), None)
    with pytest.raises(ProviderError, match="설정에 없는"):
        router.resolve(settings(default_provider="ghost"), None)


def test_resolve_blocks_external_for_forbidden_module(manifests):
    s = settings(module_providers={"budget": "claude"})
    with pytest.raises(ProviderError, match="외부 AI 모델 사용이 허용되지 않습니다"):
        router.resolve(s, "budget")
    # 전역 기본이 외부여도 막는다.
    with pytest.raises(ProviderError, match="예산표"):
        router.resolve(settings(default_provider="claude"), "budget")


async def test_generate_masks_external_roundtrip(manifests, fake_providers):
    s = settings(default_provider="claude")
    r = GenRequest(system="담당 김교직 (010-0000-0000)",
                   messages=[Message(role="user", content="홍길동 test@example.com 12가3456 900101-1234567")],
                   json_schema=SCHEMA)
    out = await router.generate(s, "plan", r, names=["홍길동"], secret_getter=lambda pid: None,
                                queue=ProviderQueue())
    sent = fake_providers[0].seen[0]
    assert sent.system == "담당 [이름1] ([전화1])"
    assert sent.messages[0].content == "[이름2] [메일1] [차량1] [주민번호]"
    assert out.text == "받음: 홍길동 test@example.com 12가3456 [주민번호]"
    assert out.parsed == {"echo": "홍길동 test@example.com 12가3456 [주민번호]",
                          "list": ["홍길동 test@example.com 12가3456 [주민번호]"]}
    assert out.masked_counts == {"이름": 2, "전화": 1, "메일": 1, "차량": 1, "주민번호": 1}
    assert out.provider_id == "claude"


async def test_generate_onprem_not_masked(manifests, fake_providers):
    out = await router.generate(settings(), "budget", req("홍길동 010-0000-0000"), names=["홍길동"],
                                secret_getter=lambda pid: "tok", queue=ProviderQueue())
    assert fake_providers[0].seen[0].messages[0].content == "홍길동 010-0000-0000"
    assert fake_providers[0].secret == "tok"
    assert out.masked_counts == {} and out.provider_id == "dgx"


async def test_generate_refuses_when_leak(manifests, fake_providers, monkeypatch):
    # 가림 단계가 값을 놓쳤다고 가정 — 보내기 전 이중 확인이 막아야 한다.
    monkeypatch.setattr(router.Masker, "mask", lambda self, text: text)
    with pytest.raises(MaskLeak):
        await router.generate(settings(default_provider="claude"), None, req("010-0000-0000"),
                              secret_getter=lambda pid: None, queue=ProviderQueue())
    assert fake_providers == [] or fake_providers[0].seen == []


async def test_generate_forbidden_module_external(manifests, fake_providers):
    with pytest.raises(ProviderError):
        await router.generate(settings(default_provider="claude"), "budget", req(),
                              secret_getter=lambda pid: None, queue=ProviderQueue())


async def test_queue_limits_concurrency(manifests, monkeypatch):
    tracker = {"now": 0, "max": 0}
    monkeypatch.setattr(router, "make_provider", lambda c, s: FakeProvider(c, delay=0.02, tracker=tracker))
    q = ProviderQueue()
    s = settings()   # dgx concurrency=2
    await asyncio.gather(*[router.generate(s, None, req(str(i)), secret_getter=lambda pid: None, queue=q)
                           for i in range(6)])
    assert tracker["max"] == 2


async def test_queue_new_semaphore_on_config_change():
    q = ProviderQueue()
    a = q.semaphore(ONPREM)
    assert q.semaphore(ONPREM) is a
    changed = ONPREM.model_copy(update={"concurrency": 3})
    assert q.semaphore(changed) is not a


async def test_check_provider_wraps_errors():
    st = await router.check_provider(ProviderConfig(id="x", kind="openai_compat"), None)
    assert not st.ok and "base_url" in st.detail
