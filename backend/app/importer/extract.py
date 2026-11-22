"""AI 추출 요청 만들기·부르기(docs/event-import-design.md 3-1).

- 한 번 가져올 때 1번 부른다. 답(parsed)이 스키마 모양이 아니면 끝에 한 줄을 붙여 **딱 1번** 더 부른다(최대 2번).
- 자료 글은 `〔참고 자료 sN: 이름〕 … 〔참고 자료 sN 끝〕`으로 하나씩 감싼다. 감싸기 전에 글 안의 〔〕를
  sanitize_value로 []로 바꿔 가짜 끝 표시·가짜 고정 블록 표시를 넣을 수 없게 한다.
- 그림은 `〔참고 그림 sN: 이름〕` 글 뒤에 ImagePart로 붙인다.
- 공급자: router.generate(settings, 'event_import', …). 공급자가 정해지지 않았으면(ProviderError) 부르지 않는다.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.contracts import AI_IMPORT_FIELDS, EVENT_IMPORT_SCHEMA, ImportBudgetRow, Settings
from app.events.schema import format_date_ko
from app.importer import limits
from app.llm.base import GenRequest, GenResult, ImagePart, Message, ProviderError, TextPart
from app.prompting.template import read_prompt, sanitize_value

MODULE = "event_import"
PROMPT = "event_import/extract.md"
RETRY_NOTE = "앞 답은 형식이 맞지 않았다. 스키마대로 JSON만 다시 답하라."
NO_PROVIDER = "AI 공급자가 정해지지 않아 자동으로 채우지 못했습니다. 설정 → AI에서 고를 수 있습니다"
BAD_ANSWER = "AI 답을 읽지 못했습니다 — 읽은 글은 아래에서 볼 수 있습니다"

# 문서 종류 추정(파일 이름 → 첫 제목줄 순서로 낱말 규칙). 앞에 있을수록 먼저 맞춘다
_GUESS_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("budget", ("예산", "소요액", "산출내역")),
    ("coop_letter", ("협조",)),
    ("venue", ("대관", "장소사용", "사용신청")),
    ("scenario", ("시나리오", "식순")),
    ("press", ("보도",)),
    ("notice", ("안내문", "안내")),
    ("plan", ("계획", "기획")),
    ("report", ("결과", "보고서")),
)
# AI에 보낼 순서 점수: 계획 > 예산 > 공문 > 시나리오·보도 > 그 밖
GUESS_SCORE = {"plan": 5, "budget": 4, "coop_letter": 3, "scenario": 2, "press": 2}


def guess_doc(name: str, markdown: str = "") -> str:
    stem = re.sub(r"\s", "", name.rsplit(".", 1)[0])
    heading = ""
    for line in markdown.splitlines():
        if line.strip():
            heading = re.sub(r"[\s#*|]", "", line)[:60]
            break
    for text in (stem, heading):
        for guess, words in _GUESS_RULES:
            if any(w in text for w in words):
                return guess
    return "other"


@dataclass
class AiSource:
    sid: str
    name: str
    path: str
    markdown: str = ""
    images: list[tuple[str, bytes]] = field(default_factory=list)
    guess: str = "other"
    tables: int = 0


def order_for_ai(sources: list[AiSource]) -> list[AiSource]:
    return sorted(sources, key=lambda s: (-GUESS_SCORE.get(s.guess, 0), -s.tables, s.path))


def wrap(sid: str, name: str, text: str) -> str:
    n = sanitize_value(name)
    return f"〔참고 자료 {sid}: {n}〕\n{sanitize_value(text)}\n〔참고 자료 {sid} 끝〕"


def build_request(sources: list[AiSource], rule_rows: list[ImportBudgetRow], today: date) -> GenRequest:
    lines = [f"오늘 날짜(서울): {today.isoformat()} ({format_date_ko(today)})", "", "## 자료 목록"]
    for s in sources:
        lines.append(f"- {s.sid}: {sanitize_value(s.name)}" + (" (그림)" if s.images else ""))
    lines += ["", "## 코드가 표에서 뽑은 예산 행(번호 · 비목 · 항목 · 단가 × 수량)"]
    if rule_rows:
        for i, r in enumerate(rule_rows, start=1):
            lines.append(f"{i}. {sanitize_value(r.category) or '(비목 없음)'} · {sanitize_value(r.name)} · "
                         f"{r.unit_price:,}원 × {r.quantity}{sanitize_value(r.unit)}")
    else:
        lines.append("(없음)")
    content: list[TextPart | ImagePart] = [TextPart(text="\n".join(lines))]
    for s in sources:
        if s.images:
            for i, (media, data) in enumerate(s.images, start=1):
                label = f"〔참고 그림 {s.sid}: {sanitize_value(s.name)}" + (f" {i}쪽" if len(s.images) > 1 else "") + "〕"
                content.append(TextPart(text=label))
                content.append(ImagePart(media_type=media, data_b64=base64.b64encode(data).decode("ascii")))
        elif s.markdown:
            content.append(TextPart(text=wrap(s.sid, s.name, s.markdown)))
    return GenRequest(system=read_prompt(PROMPT), messages=[Message(role="user", content=content)],
                      json_schema=EVENT_IMPORT_SCHEMA, temperature=0.0, max_tokens=limits.AI_MAX_TOKENS,
                      module_id=MODULE)


def _retry_request(req: GenRequest) -> GenRequest:
    msg = req.messages[0]
    parts = list(msg.content) if isinstance(msg.content, list) else [TextPart(text=msg.content)]
    return req.model_copy(update={"messages": [Message(role="user", content=[*parts, TextPart(text=RETRY_NOTE)])]})


def answer_ok(parsed: Any) -> bool:
    """스키마 모양(필수 키·형)을 가볍게 본다. 세부 값은 merge가 다듬는다."""
    if not isinstance(parsed, dict):
        return False
    fields = parsed.get("fields")
    if not isinstance(fields, dict) or not all(isinstance(fields.get(k), dict) for k in AI_IMPORT_FIELDS):
        return False
    for k in ("program", "budget_categories", "budget_extra", "doc_types", "needs_decision"):
        if not isinstance(parsed.get(k), list):
            return False
    bs = parsed.get("budget_source")
    return bs is None or isinstance(bs, dict)


def _plain_error(msg: str) -> str:
    """공급자 오류에서 서버가 보낸 원문(JSON 등)은 떼고 첫 줄 쉬운 말만 남긴다."""
    msg = (msg or "").strip().splitlines()[0] if msg and msg.strip() else "알 수 없는 오류"
    for mark in ("{", "<"):
        if mark in msg:
            msg = msg.split(mark, 1)[0]
    return msg.rstrip(" :—-").strip()[:120] or "알 수 없는 오류"


@dataclass
class AiOutcome:
    parsed: dict | None = None
    error: str | None = None
    calls: int = 0
    provider_id: str | None = None
    model: str | None = None


def provider_ready(settings: Settings) -> str | None:
    """공급자를 쓸 수 있으면 None, 아니면 화면 문구."""
    from app.llm import router as llm_router
    try:
        llm_router.resolve(settings, MODULE)
    except ProviderError as e:
        return NO_PROVIDER if not settings.default_provider and not settings.module_providers.get(MODULE) else str(e)
    return None


async def run(settings: Settings, req: GenRequest, *, queue=None) -> AiOutcome:
    from app.llm import router as llm_router
    out = AiOutcome()
    err = provider_ready(settings)
    if err is not None:
        out.error = err
        return out
    last_err: str | None = None
    for attempt in range(2):
        r = req if attempt == 0 else _retry_request(req)
        out.calls += 1
        try:
            res: GenResult = await llm_router.generate(settings, MODULE, r, queue=queue)
        except ProviderError as e:
            last_err = _plain_error(str(e))
            continue
        out.provider_id, out.model = res.provider_id or None, res.model
        if answer_ok(res.parsed):
            out.parsed = res.parsed
            return out
        last_err = None
    out.error = (BAD_ANSWER if last_err is None or "JSON" in last_err
                 else f"AI를 부르지 못했습니다({last_err}). 잠시 뒤 다시 해 보거나 설정에서 AI 연결을 확인하세요.")
    return out
