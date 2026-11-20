"""설정 하나 → 공급자 객체."""
from __future__ import annotations

from app.llm.api import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.llm.base import Provider, ProviderConfig, ProviderError
from app.llm.cli import CLIProvider
from app.llm.openai_compat import OpenAICompatProvider


def make_provider(config: ProviderConfig, secret: str | None) -> Provider:
    kind = config.kind
    if kind == "openai_compat":
        return OpenAICompatProvider(config, secret)
    if kind in ("cli_claude", "cli_codex", "cli_gemini"):
        return CLIProvider(config, secret)   # CLI는 각자 로그인을 쓰므로 키를 쓰지 않는다
    if kind == "api_anthropic":
        return AnthropicProvider(config, secret)
    if kind == "api_openai":
        return OpenAIProvider(config, secret)
    if kind == "api_gemini":
        return GeminiProvider(config, secret)
    raise ProviderError(f"알 수 없는 공급자 종류입니다: {kind}")
