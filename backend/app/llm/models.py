"""모델 고르기 목록(설정 화면의 모델 선택칸, 피드백 1.2).

값을 비워 두는 '기본(권장)'은 화면이 맨 위에 붙인다(저장 형식 그대로 — model 비움 = CLI 기본).
이 모듈은 그 아래 선택지를 만든다.

- 클로드 CLI: 설치된 `claude --help`의 --model 설명에 든 별칭('fable'·'opus'·'sonnet' 같은 예)을 읽는다.
  별칭 집합이 판마다 바뀌므로 앱에 고정하지 않는다. 읽지 못하면 내장 목록.
- 코덱스 CLI: `codex debug models --bundled`(앱에 들어 있는 목록, 네트워크 없음)의 visibility == "list"만.
  실험 기능이라 출력이 바뀔 수 있으므로 읽지 못하면 내장 목록.
- 제미나이 CLI: 목록 명령이 없어 내장 목록.
- API 공급자: 각 서버의 /models(키를 저장한 뒤). 실패하면 빈 목록과 쉬운 안내.

설정을 열 때마다 프로세스를 띄우지 않게 결과를 캐시한다. CLI는 (실행 파일, 크기, 수정 시각)이 키라
CLI를 갱신하면 다시 읽는다. API는 성공한 결과만 10분 둔다.
시험은 `run_command`·`which`·`transport`를 바꿔 실제 CLI·서버를 부르지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from app.llm.base import ProviderConfig, ProviderError

ModelSource = Literal["cli", "builtin", "api", "none"]


class ModelOption(BaseModel):
    id: str                 # 저장할 값(CLI --model / API model)
    label: str              # 화면에 보일 이름
    hint: str = ""          # 쉬운 설명('빠름'·'균형'·'최고 품질' 등). 모르면 빈 칸


class ModelList(BaseModel):
    kind: str
    models: list[ModelOption] = Field(default_factory=list)
    source: ModelSource = "builtin"   # cli = 설치된 CLI에서 읽음, builtin = 앱 내장, api = 서버 목록, none = 못 받음
    note: str = ""                    # 화면에 그대로 보일 한 줄(쉬운 말). 문제없으면 빈 칸


# ---- 내장 목록·쉬운 설명 -------------------------------------------------------------------

# 클로드 별칭 → (보일 이름, 쉬운 설명). 순서 = 화면 순서(품질 높은 것부터).
CLAUDE_KNOWN: dict[str, tuple[str, str]] = {
    "fable": ("Fable", "최고 품질 — 가장 새 모델"),
    "opus": ("Opus", "높은 품질 — 느리고 사용량이 많음"),
    "sonnet": ("Sonnet", "균형 — 대부분 이것으로 충분"),
    "haiku": ("Haiku", "빠름 — 짧은 글에 알맞음"),
}
CLAUDE_BUILTIN = ["fable", "opus", "sonnet", "haiku"]
# 별칭이 아닌 낱말(설명 속 예시에 섞여 나올 수 있는 것)
_CLAUDE_SKIP = {"default", "e", "g", "eg"}

CODEX_BUILTIN: list[ModelOption] = [
    ModelOption(id="gpt-5.5", label="GPT-5.5", hint=""),
]

GEMINI_BUILTIN: list[ModelOption] = [
    ModelOption(id="gemini-2.5-pro", label="Gemini 2.5 Pro", hint="높은 품질"),
    ModelOption(id="gemini-2.5-flash", label="Gemini 2.5 Flash", hint="빠름"),
]

NOTE_BUILTIN = "설치된 프로그램에서 목록을 읽지 못해 앱에 들어 있는 목록을 보여 줍니다."
NOTE_NO_KEY = "API 키를 저장하면 쓸 수 있는 모델 목록이 나옵니다."
NOTE_NO_URL = "주소를 넣고 설정을 저장하면 서버의 모델 목록이 나옵니다."
NOTE_API_FAIL = "서버에서 모델 목록을 받지 못했습니다. 모델 이름을 직접 넣어도 됩니다."

# 대화용이 아닌 OpenAI 모델(그림·음성·임베딩 등)은 목록에서 뺀다
_OPENAI_SKIP = re.compile(r"embed|tts|whisper|dall-e|moderation|audio|realtime|transcribe|image|search|davinci|babbage",
                          re.I)


# ---- 시험에서 바꾸는 곳 ---------------------------------------------------------------------

def which(name: str) -> str | None:
    return shutil.which(name)


def run_command(argv: list[str], *, timeout: float) -> str | None:
    """표준 출력+표준 오류. 실행하지 못하거나 0이 아닌 코드로 끝나면 None. 로그인·네트워크가 없는 명령만 넘긴다."""
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return (r.stdout or b"").decode("utf-8", "replace") + "\n" + (r.stderr or b"").decode("utf-8", "replace")


_TIMEOUT_S = 20.0
_API_TTL_S = 600.0
_CLI_CACHE: dict[tuple[str, str, int, int], ModelList] = {}
_API_CACHE: dict[tuple[str, ...], tuple[float, ModelList]] = {}


def clear_cache() -> None:
    _CLI_CACHE.clear()
    _API_CACHE.clear()


# ---- 출력 읽기(순수 함수) ---------------------------------------------------------------------

def parse_claude_help(text: str) -> list[str]:
    """`claude --help`의 --model 설명에서 따옴표로 든 별칭(하이픈 없는 낱말)을 순서대로. 못 찾으면 []."""
    lines = text.splitlines()
    chunk: list[str] = []
    for i, line in enumerate(lines):
        if re.match(r"\s*--model\b", line):
            chunk.append(line)
            for nxt in lines[i + 1:]:
                if re.match(r"\s*-{1,2}[A-Za-z]", nxt) or not nxt.strip():
                    break
                chunk.append(nxt)
            break
    words = re.findall(r"['\"‘’“”`]([A-Za-z][A-Za-z0-9.]*)['\"‘’“”`]", " ".join(chunk))
    out: list[str] = []
    for w in words:
        low = w.lower()
        if "-" in low or low in _CLAUDE_SKIP or low.startswith("claude") or low in out:
            continue
        out.append(low)
    return out


def claude_options(aliases: list[str]) -> list[ModelOption]:
    rank = {a: i for i, a in enumerate(CLAUDE_BUILTIN)}
    ordered = sorted(aliases, key=lambda a: (rank.get(a, len(rank)), aliases.index(a)))
    out = []
    for a in ordered:
        label, hint = CLAUDE_KNOWN.get(a, (a[:1].upper() + a[1:], ""))
        out.append(ModelOption(id=a, label=label, hint=hint))
    return out


def parse_codex_models(text: str) -> list[ModelOption]:
    """`codex debug models --bundled` JSON에서 visibility == "list"인 것만(priority 순). 못 읽으면 []."""
    start = text.find("{")
    if start < 0:
        return []
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start:])
    except ValueError:
        return []
    items = data.get("models") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    rows = []
    for m in items:
        if not isinstance(m, dict) or m.get("visibility") != "list":
            continue
        slug = m.get("slug")
        if not isinstance(slug, str) or not slug.strip():
            continue
        label = m.get("display_name") if isinstance(m.get("display_name"), str) and m.get("display_name") else slug
        prio = m.get("priority") if isinstance(m.get("priority"), int) else 1_000
        rows.append((prio, len(rows), ModelOption(id=slug.strip(), label=str(label).strip())))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]


# ---- CLI ---------------------------------------------------------------------------------

_CLI_BIN = {"cli_claude": "claude", "cli_codex": "codex"}


def _builtin(kind: str, note: str = "") -> ModelList:
    if kind == "cli_claude":
        return ModelList(kind=kind, models=claude_options(CLAUDE_BUILTIN), source="builtin", note=note)
    if kind == "cli_codex":
        return ModelList(kind=kind, models=list(CODEX_BUILTIN), source="builtin", note=note)
    return ModelList(kind=kind, models=list(GEMINI_BUILTIN), source="builtin", note=note)


def cli_models(kind: str, *, refresh: bool = False) -> ModelList:
    """구독 CLI의 모델 선택지. 로그인·모델 호출 없이 도움말·내장 목록만 읽는다."""
    if kind == "cli_gemini":
        return _builtin(kind)
    exe = which(_CLI_BIN[kind])
    if not exe:
        return _builtin(kind, NOTE_BUILTIN)
    try:
        st = os.stat(exe)
        key: tuple[str, str, int, int] | None = (kind, exe, st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and not refresh and key in _CLI_CACHE:
        return _CLI_CACHE[key]
    if kind == "cli_claude":
        text = run_command([exe, "--help"], timeout=_TIMEOUT_S)
        aliases = parse_claude_help(text) if text else []
        result = (ModelList(kind=kind, models=claude_options(aliases), source="cli") if aliases
                  else _builtin(kind, NOTE_BUILTIN))
    else:
        text = run_command([exe, "debug", "models", "--bundled"], timeout=_TIMEOUT_S)
        opts = parse_codex_models(text) if text else []
        result = ModelList(kind=kind, models=opts, source="cli") if opts else _builtin(kind, NOTE_BUILTIN)
    if key is not None:
        _CLI_CACHE[key] = result
    return result


# ---- API ---------------------------------------------------------------------------------

def _api_key(config: ProviderConfig, secret: str | None) -> tuple[str, ...]:
    digest = hashlib.sha256((secret or "").encode("utf-8")).hexdigest()[:16]   # 키 원문은 두지 않는다
    return (config.id, config.kind, (config.base_url or "").rstrip("/"), digest)


def _parse_api(kind: str, data: object) -> list[ModelOption]:
    if not isinstance(data, dict):
        return []
    out: list[ModelOption] = []
    if kind == "api_gemini":
        for m in data.get("models") or []:
            if not isinstance(m, dict):
                continue
            methods = m.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            name = str(m.get("name") or "")
            mid = name.split("/", 1)[1] if name.startswith("models/") else name
            if mid:
                out.append(ModelOption(id=mid, label=str(m.get("displayName") or mid)))
        return out
    for m in data.get("data") or []:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"]:
            continue
        mid = m["id"]
        if kind == "api_openai" and _OPENAI_SKIP.search(mid):
            continue
        label = m.get("display_name") if kind == "api_anthropic" and isinstance(m.get("display_name"), str) else mid
        out.append(ModelOption(id=mid, label=label or mid))
    return out


async def api_models(config: ProviderConfig, secret: str | None, *, refresh: bool = False,
                     transport: httpx.AsyncBaseTransport | None = None) -> ModelList:
    kind = config.kind
    if kind == "openai_compat" and not config.base_url:
        return ModelList(kind=kind, source="none", note=NOTE_NO_URL)
    if kind.startswith("api_") and not secret:
        return ModelList(kind=kind, source="none", note=NOTE_NO_KEY)
    key = _api_key(config, secret)
    hit = _API_CACHE.get(key)
    if hit and not refresh and time.monotonic() - hit[0] < _API_TTL_S:
        return hit[1]
    from app.llm.api import AnthropicProvider, GeminiProvider, OpenAIProvider
    from app.llm.openai_compat import OpenAICompatProvider, join_url
    # 목록 조회는 짧게 — 공급자의 제한 시간(최대 수 분)을 기다리지 않는다
    short = config.model_copy(update={"timeout_s": min(config.timeout_s, _TIMEOUT_S)})
    try:
        if kind == "openai_compat":
            p = OpenAICompatProvider(short, secret, transport=transport)
            async with p._client() as client:
                resp = await client.get(join_url(short.base_url or "", "models"))
        else:
            cls = {"api_anthropic": AnthropicProvider, "api_openai": OpenAIProvider, "api_gemini": GeminiProvider}[kind]
            ap = cls(short, secret, transport=transport)
            path = {"api_anthropic": "models?limit=1000", "api_gemini": "models?pageSize=1000"}.get(kind, "models")
            resp = await ap._send("GET", join_url(ap.base, path))
    except (httpx.HTTPError, ProviderError):
        return ModelList(kind=kind, source="none", note=NOTE_API_FAIL)
    if resp.status_code >= 400:
        return ModelList(kind=kind, source="none", note=NOTE_API_FAIL)
    try:
        opts = _parse_api(kind, resp.json())
    except ValueError:
        opts = []
    if not opts:
        return ModelList(kind=kind, source="none", note=NOTE_API_FAIL)
    result = ModelList(kind=kind, models=opts, source="api")
    _API_CACHE[key] = (time.monotonic(), result)
    return result
