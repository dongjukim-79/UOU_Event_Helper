"""AI 공급자 공통 인터페이스."""
from __future__ import annotations

import ipaddress
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

Locality = Literal["onprem", "external"]
ProviderKind = Literal[
    "openai_compat",   # 온프레미스 (DGX 등) — OpenAI 호환 HTTP
    "cli_claude", "cli_codex", "cli_gemini",
    "api_anthropic", "api_openai", "api_gemini",
]
EXTERNAL_KINDS = {"cli_claude", "cli_codex", "cli_gemini", "api_anthropic", "api_openai", "api_gemini"}

# openai_compat 주소가 이 범위일 때만 온프레미스로 본다. 나머지는 학외로 보고 가린다.
ONPREM_HOST_SUFFIXES = (".ulsan.ac.kr", ".ts.net", ".localhost", ".local", ".internal", ".lan", ".home.arpa")
_TAILNET = ipaddress.ip_network("100.64.0.0/10")


def is_onprem_url(url: str | None) -> bool:
    """학내·tailnet·사설망·이 PC 주소인가. 모르는 주소는 학외로 본다(안전한 쪽)."""
    if not url:
        return False
    try:
        host = (urlsplit(url.strip()).hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("localhost", "ulsan.ac.kr") or host.endswith(ONPREM_HOST_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in _TAILNET)


class ProviderConfig(BaseModel):
    """settings.json에 저장되는 공급자 설정. 키는 여기 없다(keyring 서비스 UOU_Event_Helper, 이름 'provider:<id>')."""

    id: str
    name: str = ""
    kind: ProviderKind
    base_url: str | None = None       # openai_compat 필수, api_*는 선택(기본 공식 주소)
    model: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)  # 예: {"disable_thinking": true, "rewrite_rounds": 1}
    concurrency: int = Field(default=1, ge=1, le=8)
    timeout_s: float = 180.0

    @property
    def supports_thinking(self) -> bool:
        """GenRequest.thinking 덮어쓰기를 실제로 반영하는 공급자인가(지금은 openai_compat만).

        CLI·API 공급자는 thinking 값을 무시한다. 정밀 모드(H·J)는 이 값이 False면 막거나 안내하고,
        GenerationRecord.thinking에는 반영된 값(요청 thinking and supports_thinking)만 적는다.
        """
        return self.kind == "openai_compat"

    @property
    def locality(self) -> Locality:
        """사용자가 바꿀 수 없다. CLI·API는 항상 external, openai_compat는 주소로 판정한다."""
        if self.kind in EXTERNAL_KINDS:
            return "external"
        return "onprem" if is_onprem_url(self.base_url) else "external"


class TextPart(BaseModel):
    """메시지 글 부분(6단계, docs/stage6-design.md 7-1). 가림(Masker)은 이 부분만 지난다."""
    type: Literal["text"] = "text"
    text: str


# 이미지 부분이 받는 형식 — 영수증 인식용 파생본(JPEG)과 PNG·WebP만(HEIC는 서버가 먼저 JPEG로 바꾼다)
IMAGE_MEDIA_TYPES = ("image/jpeg", "image/png", "image/webp")


class ImagePart(BaseModel):
    """메시지 이미지 부분(6단계). openai_compat만 image_url(data URL)로 보낸다. CLI·API 공급자는 거부한다(S9).
    외부 공급자 + 모듈 external_images_allowed=False면 라우터가 작업 시작 전 거부한다."""
    type: Literal["image"] = "image"
    media_type: Literal["image/jpeg", "image/png", "image/webp"]
    data_b64: str = Field(min_length=1, repr=False)   # 값은 로그·repr에 내지 않는다


ContentPart = TextPart | ImagePart


class Message(BaseModel):
    """대화 한 건. content는 글(str — 1~5단계 그대로) 또는 부분 목록(글·이미지, 6단계)."""
    role: Literal["user", "assistant"]
    content: str | list[TextPart | ImagePart]

    @property
    def has_image(self) -> bool:
        return isinstance(self.content, list) and any(isinstance(p, ImagePart) for p in self.content)

    def text(self) -> str:
        """글 부분만 이어 붙인 글(이미지는 뺀다). str이면 그대로."""
        if isinstance(self.content, str):
            return self.content
        return "\n\n".join(p.text for p in self.content if isinstance(p, TextPart))

    def map_text(self, fn) -> "Message":
        """글 부분에만 fn을 적용한 새 메시지(가림·복원용). 이미지 부분은 그대로."""
        if isinstance(self.content, str):
            return Message(role=self.role, content=fn(self.content))
        parts = [TextPart(text=fn(p.text)) if isinstance(p, TextPart) else p for p in self.content]
        return Message(role=self.role, content=parts)


def has_image(req: "GenRequest") -> bool:
    return any(m.has_image for m in req.messages)


def require_text_only(req: "GenRequest", who: str) -> None:
    """이미지 부분을 받지 않는 공급자(CLI·API)의 첫 줄 검사(S9). 메시지에 값은 넣지 않는다."""
    if has_image(req):
        raise ProviderError(f"{who} 공급자는 이미지가 든 요청을 받지 않습니다 — 온프레미스(OpenAI 호환) 공급자를 쓰세요")


class GenRequest(BaseModel):
    system: str = ""
    messages: list[Message]
    json_schema: dict[str, Any] | None = None   # 주면 구조화 출력 요청, 결과는 GenResult.parsed
    temperature: float | None = None
    max_tokens: int = 4096
    module_id: str | None = None                # 라우터·기록용
    # 요청 단위 덮어쓰기(2단계). None이면 ProviderConfig 값 그대로.
    timeout_s: float | None = Field(default=None, gt=0)   # 이 요청의 시간 제한(초)
    thinking: bool | None = None                # 생각 모드 켬·끔. ProviderConfig.supports_thinking인 공급자만 반영

    def effective_timeout(self, config: "ProviderConfig") -> float:
        return self.timeout_s if self.timeout_s is not None else config.timeout_s


class Usage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None


class GenResult(BaseModel):
    text: str
    parsed: Any | None = None
    model: str | None = None
    usage: Usage = Field(default_factory=Usage)
    elapsed_s: float = 0.0
    provider_id: str = ""
    masked_counts: dict[str, int] = Field(default_factory=dict)  # 가림 종류별 개수 (값은 기록 안 함)
    # 4단계: 공급자가 알려 준 끝난 까닭('stop'·'length' 등). 'length'면 잘린 응답(docs/stage4-design.md 2-5).
    # 주지 못하는 공급자는 None — 그때 홍보물은 닫는 태그 검사만으로 잘림을 판정한다
    finish_reason: str | None = None


class ProviderStatus(BaseModel):
    ok: bool
    detail: str = ""
    model: str | None = None
    elapsed_s: float | None = None


class ProviderError(Exception):
    """공급자 호출 실패. 사용자에게 보여줄 한국어 메시지를 담는다."""


@runtime_checkable
class Provider(Protocol):
    config: ProviderConfig

    async def generate(self, req: GenRequest) -> GenResult: ...

    async def check(self) -> ProviderStatus: ...
