"""공급자 선택(전역 기본 + 모듈별 지정), 외부 허용 검사, 가림·복원, 줄 세우기."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from app.contracts import Settings
from app.llm.base import GenRequest, GenResult, ProviderConfig, ProviderError, ProviderStatus, has_image
from app.llm.masking import Masker
from app.llm.providers import make_provider
from app.llm.queue import ProviderQueue, default_queue

SecretGetter = Callable[[str], "str | None"]


def _manifest(module_id: str):
    from app.modules.registry import get   # 등록부가 라우터를 import해도 순환되지 않게 늦게 부른다
    return get(module_id)


def _default_secret(provider_id: str) -> str | None:
    from app.secrets import get_secret, provider_key
    return get_secret(provider_key(provider_id))   # API 화면과 같은 이름 규칙


def resolve(settings: Settings, module_id: str | None) -> ProviderConfig:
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
    if module_id and config.locality == "external":
        manifest = _manifest(module_id)
        if manifest is not None and not manifest.external_model_allowed:
            raise ProviderError(
                f"'{manifest.name}' 모듈은 외부 AI 모델 사용이 허용되지 않습니다 — "
                f"'{config.name or config.id}'은(는) 학외 공급자입니다. 온프레미스 공급자를 지정하세요"
            )
        # 6단계(S9, 질문 24): 글 요청도 온프레미스만인 모듈(receipts — 영수증 글의 대표자·주소는 가림이 못 찾는다)
        if manifest is not None and manifest.onprem_only:
            raise ProviderError(
                f"'{manifest.name}' 모듈은 온프레미스 AI 공급자만 씁니다 — "
                f"'{config.name or config.id}'은(는) 학외 공급자입니다. 온프레미스 공급자를 지정하세요"
            )
    return config


def check_images(config: ProviderConfig, module_id: str | None, req: GenRequest) -> None:
    """이미지 부분이 든 요청의 공급자 경계(6단계 S9). 작업 시작 전(공급자 호출 전)에 부른다.

    - 이미지는 OpenAI 호환 공급자만 보낸다(CLI·API 공급자는 이미지 경로가 없다).
    - 외부 공급자면 모듈 선언 external_images_allowed가 True여야 한다. 모듈을 모르면(None) 외부로 보내지 않는다.
    """
    if not has_image(req):
        return
    if config.kind != "openai_compat":
        raise ProviderError("이미지가 든 요청은 온프레미스(OpenAI 호환) 공급자만 보낼 수 있습니다")
    if config.locality == "external":
        manifest = _manifest(module_id) if module_id else None
        if manifest is None or not manifest.external_images_allowed:
            raise ProviderError("이미지가 든 요청을 학외 공급자로 보내지 않습니다 — 온프레미스 공급자를 지정하세요")


def _map_strings(v: Any, fn: Callable[[str], str], *, keys: bool) -> Any:
    """JSON 값 안의 문자열에 fn을 적용한다. keys가 참이면 dict 키에도."""
    if isinstance(v, str):
        return fn(v)
    if isinstance(v, list):
        return [_map_strings(x, fn, keys=keys) for x in v]
    if isinstance(v, dict):
        return {(fn(k) if keys and isinstance(k, str) else k): _map_strings(x, fn, keys=keys)
                for k, x in v.items()}
    return v


def _strings(v: Any) -> list[str]:
    out: list[str] = []
    _map_strings(v, lambda s: out.append(s) or s, keys=True)
    return out


def _unmask_value(v: Any, masker: Masker) -> Any:
    # 이름을 키로 쓰는 응답({"[이름1]": "사회"})도 있어 키까지 되돌린다.
    return _map_strings(v, masker.unmask, keys=True)


async def generate(settings: Settings, module_id: str | None, req: GenRequest, *,
                   names: Iterable[str] = (), secret_getter: SecretGetter | None = None,
                   queue: ProviderQueue | None = None) -> GenResult:
    config = resolve(settings, module_id or req.module_id)
    check_images(config, module_id or req.module_id, req)   # 키를 읽거나 줄을 서기 전에 거부(S9)
    getter = secret_getter or _default_secret
    provider = make_provider(config, getter(config.id))
    q = queue or default_queue

    masker: Masker | None = None
    send = req
    if config.locality == "external":
        masker = Masker([*names, settings.profile.name])
        # 6단계: 가림은 글 부분(TextPart)만 지난다. 이미지 부분은 check_images가 허용한 경우에만 여기 온다
        texts = [req.system, *(m.text() for m in req.messages), *_strings(req.json_schema)]
        masker.reserve(texts)
        system = masker.mask(req.system)
        messages = [m.map_text(masker.mask) for m in req.messages]
        # 스키마도 요청과 함께 나간다(설명·enum·예시). 키는 형식이라 그대로 둔다.
        schema = (None if req.json_schema is None
                  else _map_strings(req.json_schema, masker.mask, keys=False))
        # 보내기 직전 이중 확인 — 남아 있으면 MaskLeak으로 멈춘다(스키마 키 포함).
        for t in [system, *(m.text() for m in messages), *_strings(schema)]:
            masker.assert_clean(t)
        send = req.model_copy(update={"system": system, "messages": messages, "json_schema": schema})

    async with q.slot(config):
        result = await provider.generate(send)

    update: dict[str, Any] = {"provider_id": config.id}
    if masker is not None:
        update["text"] = masker.unmask(result.text)
        update["parsed"] = _unmask_value(result.parsed, masker)
        update["masked_counts"] = masker.counts
    return result.model_copy(update=update)


async def check_provider(config: ProviderConfig, secret: str | None) -> ProviderStatus:
    try:
        return await make_provider(config, secret).check()
    except ProviderError as e:
        return ProviderStatus(ok=False, detail=str(e))
