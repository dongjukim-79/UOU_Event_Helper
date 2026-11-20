"""개인 API 키 공급자(고급·옵션, D2) — Anthropic / OpenAI / Gemini 를 httpx로 직접 호출(SDK 의존 없음).

이미지 부분(ImagePart)은 각 API의 이미지 입력 형식으로 보낸다(D5):
Anthropic = {"type": "image", "source": {"type": "base64", ...}}, OpenAI = image_url(data URL),
Gemini = {"inlineData": {"mimeType", "data"}}.
"""
from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.llm import guide
from app.llm.base import (
    GenRequest, GenResult, ImagePart, Message, ProviderConfig, ProviderError, ProviderStatus, Usage,
)
from app.llm.openai_compat import (
    chat_messages, finish, http_error, join_url, strip_think, transport_error,
)

DEFAULT_BASE = {
    "api_anthropic": "https://api.anthropic.com/v1",
    "api_openai": "https://api.openai.com/v1",
    "api_gemini": "https://generativelanguage.googleapis.com/v1beta",
}
ANTHROPIC_VERSION = "2023-06-01"
_TOOL_NAME = "output"


class _ApiBase:
    # GenRequest.timeout_s는 반영한다(기본 180초, D8).
    def __init__(self, config: ProviderConfig, secret: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.config = config
        self._secret = secret
        self._transport = transport

    @property
    def base(self) -> str:
        return self.config.base_url or DEFAULT_BASE[self.config.kind]

    def _headers(self) -> dict[str, str]:  # 하위 클래스가 정한다
        raise NotImplementedError

    def _require(self) -> None:
        if not self._secret:
            raise ProviderError("API 키가 저장돼 있지 않습니다 — 설정에서 키를 입력하세요")
        if not self.config.model:
            raise ProviderError("모델 이름이 지정되지 않았습니다 — 설정에서 모델을 입력하세요")

    async def _send(self, method: str, url: str, body: dict | None = None,
                    timeout_s: float | None = None) -> httpx.Response:
        timeout = self.config.timeout_s if timeout_s is None else timeout_s
        try:
            async with httpx.AsyncClient(headers=self._headers(), transport=self._transport,
                                         timeout=httpx.Timeout(timeout)) as c:
                return await c.request(method, url, json=body)
        except httpx.HTTPError as e:
            raise transport_error(e) from None

    async def _post_json(self, url: str, body: dict, timeout_s: float | None = None) -> dict:
        resp = await self._send("POST", url, body, timeout_s)
        if resp.status_code >= 400:
            raise http_error(resp)
        try:
            return resp.json()
        except ValueError:
            raise ProviderError("AI 서버 응답 형식을 알 수 없습니다") from None

    async def _check(self, url: str) -> ProviderStatus:
        kind = self.config.kind

        def fail(detail: str, elapsed: float | None = None) -> ProviderStatus:
            return ProviderStatus(ok=False, detail=detail, kind=kind, elapsed_s=elapsed,
                                  guide=[guide.API_GUIDE], alternatives=guide.alternatives(kind))

        if not self._secret:
            return fail("API 키가 저장돼 있지 않습니다")
        started = time.monotonic()
        try:
            resp = await self._send("GET", url)
        except ProviderError as e:
            return fail(str(e))
        elapsed = round(time.monotonic() - started, 3)
        if resp.status_code >= 400:
            return fail(str(http_error(resp)), elapsed)
        detail = "연결됨" if self.config.model else "연결됨 — 모델 이름을 지정하세요"
        return ProviderStatus(ok=True, detail=detail, model=self.config.model, elapsed_s=elapsed, kind=kind,
                              logged_in=True)


def anthropic_content(m: Message) -> str | list[dict[str, Any]]:
    """글만이면 str 그대로(1~5단계 요청 본문 불변). 부분 목록이면 Anthropic 내용 블록(image는 base64)으로."""
    if isinstance(m.content, str):
        return m.content
    out: list[dict[str, Any]] = []
    for p in m.content:
        if isinstance(p, ImagePart):
            out.append({"type": "image",
                        "source": {"type": "base64", "media_type": p.media_type, "data": p.data_b64}})
        else:
            out.append({"type": "text", "text": p.text})
    return out


def gemini_parts(m: Message) -> list[dict[str, Any]]:
    """Gemini parts — 글은 text, 이미지는 inlineData(mimeType·base64 data)."""
    if isinstance(m.content, str):
        return [{"text": m.content}]
    out: list[dict[str, Any]] = []
    for p in m.content:
        if isinstance(p, ImagePart):
            out.append({"inlineData": {"mimeType": p.media_type, "data": p.data_b64}})
        else:
            out.append({"text": p.text})
    return out


class AnthropicProvider(_ApiBase):
    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._secret or "", "anthropic-version": ANTHROPIC_VERSION}

    def build_body(self, req: GenRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": req.max_tokens,
            "messages": [{"role": m.role, "content": anthropic_content(m)} for m in req.messages],
        }
        if req.system:
            body["system"] = req.system
        if req.temperature is not None:
            body["temperature"] = req.temperature
        if req.json_schema is not None:
            # 도구 하나를 강제로 부르게 해 입력값을 구조화 결과로 받는다(가장 넓게 지원되는 방식).
            body["tools"] = [{
                "name": _TOOL_NAME,
                "description": "결과를 이 형식으로 제출한다.",
                "input_schema": req.json_schema,
            }]
            body["tool_choice"] = {"type": "tool", "name": _TOOL_NAME}
        return body

    async def generate(self, req: GenRequest) -> GenResult:
        self._require()
        started = time.monotonic()
        data = await self._post_json(join_url(self.base, "messages"), self.build_body(req),
                                     req.effective_timeout(self.config))
        blocks = data.get("content") or []
        parsed = None
        texts: list[str] = []
        for b in blocks:
            if b.get("type") == "tool_use" and b.get("name") == _TOOL_NAME:
                parsed = b.get("input")
            elif b.get("type") == "text":
                texts.append(b.get("text") or "")
        if req.json_schema is not None and parsed is not None:
            text = json.dumps(parsed, ensure_ascii=False)
        else:
            text = "".join(texts).strip()
        if not text:
            raise ProviderError("응답 본문이 비었습니다")
        u = data.get("usage") or {}
        return finish(req, text, parsed=parsed, model=data.get("model") or self.config.model,
                      usage=Usage(input_tokens=u.get("input_tokens"), output_tokens=u.get("output_tokens")),
                      started=started, provider_id=self.config.id)

    async def check(self) -> ProviderStatus:
        return await self._check(join_url(self.base, "models"))


class OpenAIProvider(_ApiBase):
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._secret}"} if self._secret else {}

    def build_body(self, req: GenRequest) -> dict[str, Any]:
        # 이미지 부분은 chat_messages가 image_url(data URL)로 넣는다(D5).
        # 최신 모델은 max_tokens 대신 max_completion_tokens 를 받는다.
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": chat_messages(req),
            "max_completion_tokens": req.max_tokens,
        }
        if req.temperature is not None:
            body["temperature"] = req.temperature
        if req.json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": req.json_schema, "strict": True},
            }
        return body

    async def generate(self, req: GenRequest) -> GenResult:
        self._require()
        started = time.monotonic()
        data = await self._post_json(join_url(self.base, "chat/completions"), self.build_body(req),
                                     req.effective_timeout(self.config))
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("AI 서버 응답 형식을 알 수 없습니다") from None
        if msg.get("refusal"):
            raise ProviderError("모델이 응답을 거절했습니다")
        text = strip_think(msg.get("content") or "").strip()
        if not text:
            raise ProviderError("응답 본문이 비었습니다 — max_tokens를 늘려 보세요")
        u = data.get("usage") or {}
        return finish(req, text, model=data.get("model") or self.config.model,
                      usage=Usage(input_tokens=u.get("prompt_tokens"), output_tokens=u.get("completion_tokens")),
                      started=started, provider_id=self.config.id)

    async def check(self) -> ProviderStatus:
        return await self._check(join_url(self.base, "models"))


class GeminiProvider(_ApiBase):
    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._secret or ""}

    def build_body(self, req: GenRequest) -> dict[str, Any]:
        contents = [
            {"role": "model" if m.role == "assistant" else "user", "parts": gemini_parts(m)}
            for m in req.messages
        ]
        gen: dict[str, Any] = {"maxOutputTokens": req.max_tokens}
        if req.temperature is not None:
            gen["temperature"] = req.temperature
        if req.json_schema is not None:
            gen["responseMimeType"] = "application/json"
            gen["responseSchema"] = req.json_schema
        body: dict[str, Any] = {"contents": contents, "generationConfig": gen}
        if req.system:
            body["systemInstruction"] = {"parts": [{"text": req.system}]}
        return body

    async def generate(self, req: GenRequest) -> GenResult:
        self._require()
        started = time.monotonic()
        url = join_url(self.base, f"models/{self.config.model}:generateContent")
        data = await self._post_json(url, self.build_body(req),
                                     req.effective_timeout(self.config))
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            if reason:
                raise ProviderError(f"모델이 요청을 차단했습니다 ({reason})") from None
            raise ProviderError("응답 본문이 비었습니다") from None
        # thought=true 인 부분은 생각 과정이므로 본문에서 뺀다.
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        if not text:
            raise ProviderError("응답 본문이 비었습니다 — max_tokens를 늘려 보세요")
        u = data.get("usageMetadata") or {}
        return finish(req, text, model=data.get("modelVersion") or self.config.model,
                      usage=Usage(input_tokens=u.get("promptTokenCount"),
                                  output_tokens=u.get("candidatesTokenCount")),
                      started=started, provider_id=self.config.id)

    async def check(self) -> ProviderStatus:
        return await self._check(join_url(self.base, "models"))
