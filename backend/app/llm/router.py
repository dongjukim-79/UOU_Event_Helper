"""공급자 선택(전역 기본 + 모듈별 지정)과 줄 세우기.

2026-11-20 대표 결정: 학내/학외 구분(D3)·가림(D4)·정밀 모드(D6)를 없앴다. 라우터는 공급자를 고르고,
줄을 세운 뒤 그대로 보낸다. 모든 공급자가 글·이미지 요청을 받는다(D5).
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from app.contracts import Settings
from app.llm import progress
from app.llm.base import GenRequest, GenResult, ProviderConfig, ProviderError, ProviderStatus
from app.llm.providers import make_provider
from app.llm.queue import ProviderQueue, default_queue

SecretGetter = Callable[[str], "str | None"]


def _default_secret(provider_id: str) -> str | None:
    from app.secrets import get_secret, provider_key
    return get_secret(provider_key(provider_id))   # API 화면과 같은 이름 규칙


def resolve(settings: Settings, module_id: str | None) -> ProviderConfig:
    """모듈별 지정이 있으면 그 공급자, 없으면 전역 기본 공급자. 자동 넘김은 없다(D1)."""
    pid = None
    if module_id:
        pid = settings.module_providers.get(module_id)
    if not pid:
        pid = settings.default_provider
    if not pid:
        raise ProviderError("사용할 AI 공급자가 정해지지 않았습니다 — 설정에서 전역 기본 공급자를 고르세요")
    config = next((p for p in settings.providers if p.id == pid), None)
    if config is None:
        raise ProviderError(f"설정에 없는 공급자입니다: '{pid}' — 설정에서 다시 고르세요")
    return config


async def generate(settings: Settings, module_id: str | None, req: GenRequest, *,
                   secret_getter: SecretGetter | None = None,
                   queue: ProviderQueue | None = None) -> GenResult:
    config = resolve(settings, module_id or req.module_id)
    getter = secret_getter or _default_secret
    provider = make_provider(config, getter(config.id))
    q = queue or default_queue
    # AI 작업 화면(app.llm.progress): CLI 공급자는 스스로 진행을 쓴다. API 공급자는 이번엔 스트리밍하지 않으므로
    # '응답을 기다리는 중'과 받은 결과만 적는다.
    w = None if config.kind.startswith("cli_") else progress.writer()
    async with q.slot(config):
        if w is not None:
            w.status("AI 서버에 요청을 보냈습니다 — 응답을 기다리는 중…")
        started = time.monotonic()
        try:
            result = await provider.generate(req)
        except ProviderError as e:
            if w is not None:
                w.line("멈춤: " + str(e)[:500])
            raise
    if w is not None:
        u = result.usage
        tok = (f" · 토큰 입력 {u.input_tokens or 0:,} · 출력 {u.output_tokens or 0:,}"
               if (u.input_tokens or u.output_tokens) else "")
        w.line(f"응답을 받았습니다 — {time.monotonic() - started:.0f}초{tok}")
    update: dict[str, Any] = {"provider_id": config.id}
    return result.model_copy(update=update)


async def check_provider(config: ProviderConfig, secret: str | None) -> ProviderStatus:
    try:
        return await make_provider(config, secret).check()
    except ProviderError as e:
        return ProviderStatus(ok=False, detail=str(e), kind=config.kind)
