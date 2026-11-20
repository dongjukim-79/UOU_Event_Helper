"""OpenAI 호환 API 주소 공급자(고급·옵션, D2) — `/chat/completions`를 받는 아무 서버. 공급자 공통 도우미도 여기 둔다."""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.llm import guide
from app.llm.base import GenRequest, GenResult, ImagePart, ProviderConfig, ProviderError, ProviderStatus, Usage

# ---- 공통 도우미 (cli·api도 쓴다) ---------------------------------------------

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.DOTALL)
_THINK_RE = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)


def extract_json(text: str) -> Any:
    """모델 출력에서 JSON 값을 꺼낸다. 코드 블록·앞뒤 잡음을 허용한다."""
    if text is None:
        raise ProviderError("구조화 출력을 요청했지만 응답이 비었습니다")
    s = text.strip()
    try:
        return json.loads(s)
    except ValueError:
        pass
    for m in _FENCE_RE.finditer(s):
        try:
            return json.loads(m.group(1).strip())
        except ValueError:
            continue
    # 처음 나오는 { 또는 [ 부터 잘라서 한 덩어리를 읽는다.
    dec = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch in "{[":
            try:
                value, _ = dec.raw_decode(s[i:])
                return value
            except ValueError:
                continue
    raise ProviderError("응답에서 JSON을 찾지 못했습니다 — 모델이 요청한 형식으로 답하지 않았습니다")


def strip_think(text: str) -> str:
    """본문 앞에 붙은 <think>…</think> 블록을 뗀다."""
    return _THINK_RE.sub("", text or "", count=1)


def http_error(resp: httpx.Response) -> ProviderError:
    code = resp.status_code
    if code == 401:
        return ProviderError("키가 틀렸습니다 (401)")
    if code == 403:
        return ProviderError("이 키로는 권한이 없습니다 (403)")
    if code == 404:
        return ProviderError("주소나 모델 이름을 찾을 수 없습니다 (404)")
    if code == 429:
        return ProviderError("요청 한도를 넘었습니다 — 잠시 뒤 다시 시도하세요 (429)")
    body = (resp.text or "").strip().replace("\n", " ")[:200]
    return ProviderError(f"AI 서버 오류 ({code}): {body}")


def transport_error(e: Exception) -> ProviderError:
    if isinstance(e, httpx.TimeoutException):
        return ProviderError("AI 서버 응답 시간이 초과됐습니다")
    if isinstance(e, httpx.ConnectError):
        return ProviderError("AI 서버에 연결할 수 없습니다 — 주소와 네트워크를 확인하세요")
    return ProviderError(f"AI 서버 요청 실패: {type(e).__name__}")


def join_url(base: str, path: str) -> str:
    return base.rstrip("/") + "/" + path.lstrip("/")


def finish(req: GenRequest, text: str, *, parsed: Any = None, model: str | None,
           usage: Usage, started: float, provider_id: str, finish_reason: str | None = None) -> GenResult:
    """json_schema 요청이면 parsed를 채워 결과를 만든다."""
    if req.json_schema is not None and parsed is None:
        parsed = extract_json(text)
    return GenResult(
        text=text, parsed=parsed, model=model, usage=usage,
        elapsed_s=round(time.monotonic() - started, 3), provider_id=provider_id,
        finish_reason=finish_reason,
    )


def _content(m) -> str | list[dict[str, Any]]:
    """str은 그대로(1~5단계 요청 본문 불변). 부분 목록은 OpenAI 형식(text·image_url data URL)으로.
    api_openai·openai_compat가 함께 쓴다(D5)."""
    if isinstance(m.content, str):
        return m.content
    out: list[dict[str, Any]] = []
    for p in m.content:
        if isinstance(p, ImagePart):
            out.append({"type": "image_url", "image_url": {"url": f"data:{p.media_type};base64,{p.data_b64}"}})
        else:
            out.append({"type": "text", "text": p.text})
    return out


def chat_messages(req: GenRequest) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = [{"role": "system", "content": req.system}] if req.system else []
    msgs += [{"role": m.role, "content": _content(m)} for m in req.messages]
    return msgs


# ---- 공급자 -----------------------------------------------------------------

class OpenAICompatProvider:
    def __init__(self, config: ProviderConfig, secret: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        if not config.base_url:
            raise ProviderError("OpenAI 호환 공급자에 API 주소(base_url)가 없습니다")
        self.config = config
        self._secret = secret
        self._transport = transport

    def _client(self, timeout_s: float | None = None) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self._secret}"} if self._secret else {}
        timeout = self.config.timeout_s if timeout_s is None else timeout_s
        return httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(timeout),
                                 transport=self._transport)

    def build_body(self, req: GenRequest) -> dict[str, Any]:
        body: dict[str, Any] = {"messages": chat_messages(req), "max_tokens": req.max_tokens}
        if self.config.model:
            body["model"] = self.config.model
        if req.temperature is not None:
            body["temperature"] = req.temperature
        # 공급자 설정 options.disable_thinking(생각 모드를 끄는 서버 옵션). 요청 단위 덮어쓰기는 없다(D6).
        if self.config.options.get("disable_thinking"):
            body["chat_template_kwargs"] = {"enable_thinking": False}
        if req.json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": req.json_schema, "strict": True},
            }
        return body

    async def generate(self, req: GenRequest) -> GenResult:
        started = time.monotonic()
        url = join_url(self.config.base_url, "chat/completions")
        try:
            async with self._client(req.effective_timeout(self.config)) as client:
                resp = await client.post(url, json=self.build_body(req))
        except httpx.HTTPError as e:
            raise transport_error(e) from None
        if resp.status_code >= 400:
            raise http_error(resp)
        try:
            data = resp.json()
            choice = data["choices"][0]
            msg = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProviderError("AI 서버 응답 형식을 알 수 없습니다") from None
        reason = choice.get("finish_reason") if isinstance(choice, dict) else None
        content = strip_think(msg.get("content") or "").strip()
        if not content:
            if msg.get("reasoning_content") or msg.get("reasoning"):
                raise ProviderError("응답 본문이 비었습니다 — 생각 모드를 끄거나(options.disable_thinking) max_tokens를 늘리세요")
            raise ProviderError("응답 본문이 비었습니다")
        u = data.get("usage") or {}
        usage = Usage(input_tokens=u.get("prompt_tokens"), output_tokens=u.get("completion_tokens"))
        return finish(req, content, model=data.get("model") or self.config.model, usage=usage,
                      started=started, provider_id=self.config.id,
                      finish_reason=reason if isinstance(reason, str) else None)

    async def check(self) -> ProviderStatus:
        kind = self.config.kind

        def fail(detail: str, elapsed: float | None = None) -> ProviderStatus:
            return ProviderStatus(ok=False, detail=detail, kind=kind, elapsed_s=elapsed,
                                  guide=[guide.API_GUIDE], alternatives=guide.alternatives(kind))

        started = time.monotonic()
        try:
            async with self._client() as client:
                resp = await client.get(join_url(self.config.base_url, "models"))
        except httpx.HTTPError as e:
            return fail(str(transport_error(e)))
        elapsed = round(time.monotonic() - started, 3)
        if resp.status_code >= 400:
            return fail(str(http_error(resp)), elapsed)
        ids: list[str] = []
        try:
            ids = [m.get("id") for m in resp.json().get("data", []) if isinstance(m, dict)]
        except (ValueError, AttributeError):
            pass
        model = self.config.model or (ids[0] if ids else None)
        detail = "연결됨"
        if self.config.model and ids and self.config.model not in ids:
            detail = f"연결됨 — 단, 서버 모델 목록에 '{self.config.model}'이(가) 없습니다"
        return ProviderStatus(ok=True, detail=detail, model=model, elapsed_s=elapsed, kind=kind, logged_in=True)
