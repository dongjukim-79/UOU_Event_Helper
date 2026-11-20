"""서버 쪽 대기 수 — OpenAI 호환 서버의 `/health` 응답에서 `live.waiting`을 읽는다(stage2-design 7-4).

지원하지 않는 서버이거나 읽지 못하면 None(화면에 표시 안 함). 화면이 1초마다 폴링하므로
같은 서버는 잠깐 동안 결과를 재사용한다. openai_compat 공급자(주소가 있는 것)만 조회한다 —
학내/학외 구분은 없다(2026-11-20 D3). `/health`를 모르는 서버는 404 등으로 None이 된다.
"""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.llm.base import ProviderConfig

HEALTH_TIMEOUT_S = 1.5
CACHE_TTL_S = 2.0

ServerWaitingProbe = Callable[[ProviderConfig], Awaitable["int | None"]]


def health_url(base_url: str) -> str:
    """'http://host:port/v1' → 'http://host:port/health'."""
    base = base_url.strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    return base + "/health"


def parse_waiting(data: Any) -> int | None:
    live = data.get("live") if isinstance(data, dict) else None
    w = live.get("waiting") if isinstance(live, dict) else None
    if isinstance(w, bool) or not isinstance(w, (int, float)) or w < 0:
        return None
    return int(w)


def supports(config: ProviderConfig) -> bool:
    return config.kind == "openai_compat" and bool(config.base_url)


class HealthProbe:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None,
                 ttl_s: float = CACHE_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self._transport = transport
        self._ttl = ttl_s
        self._clock = clock
        self._cache: dict[str, tuple[float, int | None]] = {}

    async def __call__(self, config: ProviderConfig) -> int | None:
        if not supports(config):
            return None
        url = health_url(config.base_url or "")
        now = self._clock()
        hit = self._cache.get(url)
        if hit is not None and now - hit[0] < self._ttl:
            return hit[1]
        value: int | None = None
        try:
            async with httpx.AsyncClient(timeout=HEALTH_TIMEOUT_S, transport=self._transport) as client:
                resp = await client.get(url)
            if resp.status_code == 200:
                value = parse_waiting(resp.json())
        except (httpx.HTTPError, ValueError):
            value = None
        self._cache[url] = (now, value)
        return value
