"""AI 공급자 공통 인터페이스.

2026-11-20 대표 결정(D1~D9):
- 기본 공급자는 구독 CLI '클로드'(cli_claude). 코덱스(cli_codex)·제미나이(cli_gemini)는 대등한 선택지다
  (자동 넘김 없음). API 형태(api_*·openai_compat)는 '고급·옵션'이다.
- '학내/학외(온프레미스/외부)' 구분은 없다. openai_compat는 'OpenAI 호환 API 주소'일 뿐이다.
- AI 요청 가림(masking)은 없다. 모든 공급자가 글과 이미지를 받는다(D4·D5).
- 정밀 모드(thinking 덮어쓰기)는 없다.
"""
from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field, model_validator

ProviderKind = Literal[
    "cli_claude", "cli_codex", "cli_gemini",          # 구독 CLI(기본·대등한 선택지)
    "api_anthropic", "api_openai", "api_gemini",      # 고급·옵션 — 개인 API 키
    "openai_compat",                                  # 고급·옵션 — OpenAI 호환 API 주소
]
CLI_KINDS = ("cli_claude", "cli_codex", "cli_gemini")
API_KINDS = ("api_anthropic", "api_openai", "api_gemini", "openai_compat")

# 기본 제한 시간(D8) — timeout_s를 적지 않은 설정에 종류별로 넣는다.
DEFAULT_TIMEOUT_CLI_S = 300.0
DEFAULT_TIMEOUT_API_S = 180.0


def default_timeout(kind: str) -> float:
    return DEFAULT_TIMEOUT_CLI_S if kind in CLI_KINDS else DEFAULT_TIMEOUT_API_S


class ProviderConfig(BaseModel):
    """settings.json에 저장되는 공급자 설정. 키는 여기 없다(keyring 서비스 UOU_Event_Helper, 이름 'provider:<id>')."""

    id: str
    name: str = ""
    kind: ProviderKind
    base_url: str | None = None       # openai_compat 필수, api_*는 선택(기본 공식 주소)
    model: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)  # 예: {"disable_thinking": true, "rewrite_rounds": 1}
    concurrency: int = Field(default=1, ge=1, le=8)
    timeout_s: float = DEFAULT_TIMEOUT_API_S   # 적지 않으면 CLI 300초·API 180초(D8)

    @model_validator(mode="before")
    @classmethod
    def _timeout_by_kind(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("timeout_s") is None:
            data = {**data, "timeout_s": default_timeout(str(data.get("kind") or ""))}
        return data

    @property
    def is_cli(self) -> bool:
        return self.kind in CLI_KINDS


def default_provider_config() -> ProviderConfig:
    """설정 파일이 없거나 옛 판일 때 쓰는 기본 공급자(D9) — 구독 CLI '클로드'."""
    return ProviderConfig(id="claude", name="클로드", kind="cli_claude", concurrency=1,
                          timeout_s=DEFAULT_TIMEOUT_CLI_S)


class TextPart(BaseModel):
    """메시지 글 부분(6단계, docs/stage6-design.md 7-1)."""
    type: Literal["text"] = "text"
    text: str


# 이미지 부분이 받는 형식 — 영수증 인식용 파생본(JPEG)과 PNG·WebP만(HEIC는 서버가 먼저 JPEG로 바꾼다)
IMAGE_MEDIA_TYPES = ("image/jpeg", "image/png", "image/webp")


class ImagePart(BaseModel):
    """메시지 이미지 부분(6단계, D5). 모든 공급자가 받는다 — 보내는 형식은 공급자마다 다르다:
    cli_claude = stream-json 입력의 image 블록(base64), cli_codex = `exec -i <임시 파일>`,
    cli_gemini = 프롬프트의 `@임시 파일` 참조 + --include-directories, api_anthropic = image 블록(base64),
    api_openai·openai_compat = image_url(data URL), api_gemini = inlineData."""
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


def has_image(req: "GenRequest") -> bool:
    return any(m.has_image for m in req.messages)


class GenRequest(BaseModel):
    system: str = ""
    messages: list[Message]
    json_schema: dict[str, Any] | None = None   # 주면 구조화 출력 요청, 결과는 GenResult.parsed
    temperature: float | None = None
    max_tokens: int = 4096
    module_id: str | None = None                # 라우터·기록용
    # 요청 단위 덮어쓰기(2단계). None이면 ProviderConfig 값 그대로.
    timeout_s: float | None = Field(default=None, gt=0)   # 이 요청의 시간 제한(초)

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
    # 4단계: 공급자가 알려 준 끝난 까닭('stop'·'length' 등). 'length'면 잘린 응답(docs/stage4-design.md 2-5).
    # 주지 못하는 공급자는 None — 그때 홍보물은 닫는 태그 검사만으로 잘림을 판정한다
    finish_reason: str | None = None


class ProviderStatus(BaseModel):
    """[연결 시험]·처음 실행 화면의 점검 결과(D7).

    CLI는 설치(실행 파일)·판 번호(--version)·로그인(짧은 실제 호출)을 차례로 본다. 앞 단계가 실패하면
    뒤 단계는 None(확인 안 함)이다. 실패하면 guide에 설치·로그인 방법, alternatives에 다른 선택지를 담는다.
    """
    ok: bool
    detail: str = ""
    model: str | None = None
    elapsed_s: float | None = None
    # ---- D7 (기본값 — API 공급자는 installed·version을 채우지 않는다) ----
    kind: str | None = None                 # 점검한 공급자 종류
    installed: bool | None = None           # CLI 실행 파일이 있는가
    version: str | None = None              # CLI --version 첫 줄
    logged_in: bool | None = None           # 짧은 실제 호출이 성공했는가(False = 로그인·인증 문제로 실패)
    guide: list[str] = Field(default_factory=list)          # 실패 때 설치·로그인 방법(한 줄씩)
    alternatives: list[str] = Field(default_factory=list)   # 실패 때 다른 CLI·API 선택지 안내


class ProviderError(Exception):
    """공급자 호출 실패. 사용자에게 보여줄 한국어 메시지를 담는다."""


@runtime_checkable
class Provider(Protocol):
    config: ProviderConfig

    async def generate(self, req: GenRequest) -> GenResult: ...

    async def check(self) -> ProviderStatus: ...
