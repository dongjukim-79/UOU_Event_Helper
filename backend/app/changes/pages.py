"""참석자 페이지 어댑터 — 모집(recruit_page)·전자서명(esign)·만족도(survey)·행사 소개(event_page)
(docs/changes-design.md 11-3 ⑤, docs/event-page-design.md 9장).

올린 본문(status 뺀 해시 config_sha256)과 지금 본문(attendee.pages.judged_body — 건수 상한 2/3 여유 규칙 포함)을
비교한다. 부분 해시(meta.config_parts)가 있으면 바뀐 부분 이름을 괄호에 낸다('올린 페이지 바뀜(행사 사실)'),
없는 옛 meta는 '올린 페이지 바뀜'. 처방은 [다시 올리기](republish) — 올리기가 새 해시·부분 해시를 적어 항목이 꺼진다.

항목 없음: 올린 적 없음, 상태 draft·closed(닫은 페이지는 [다시 올리기]로 되살리지 않는다 — 다시 열기는 상태 바꾸기로만),
본문을 지을 수 없음(입력 깨짐 등).

행사 소개(event_page)는 판을 둘로 나눠 본다(attendee.event_page.judge_hits): 웹 앱판은 '올린 페이지 바뀜(일시)'처럼
부분 이름 + [다시 올리기](모집 창·상태는 웹 앱이 실시간으로 읽으므로 빼고 잰다), HTML 판은 '내보낸 파일 오래됨(HTML 판)'
+ [다시 내보내기](reexport, 모집 창·상태까지 잰다).

훅: PAGE_SETTINGS(참석자 페이지 설정 읽기 — 본문의 google_contact·rate_per_min)는 pipeline.hooks.install이 넣는다.
없으면 기본값(AttendeePageSettings())으로 짓는다.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.changes._core import Hit
from app.contracts import ATTENDEE_PAGE_INPUTS, AttendeePageSettings
from app.events.schema import Event

PAGE_MODULES = frozenset(ATTENDEE_PAGE_INPUTS)
EVENT_PAGE = "event_page"
# reexport는 행사 소개 HTML 판만 낸다(다른 페이지 조각에는 없어 처방이 바뀌지 않는다)
CAN = frozenset({"republish", "reexport"})
PAGE_SETTINGS: Callable[[], AttendeePageSettings] | None = None
WHOLE_TEXT = "올린 페이지 바뀜"


def is_page(module_id: str) -> bool:
    return module_id in PAGE_MODULES


def _settings() -> AttendeePageSettings:
    if PAGE_SETTINGS is not None:
        try:
            return PAGE_SETTINGS()
        except Exception:   # noqa: BLE001 — 설정을 못 읽으면 기본값으로
            pass
    return AttendeePageSettings()


def read_meta(folder: Path, module_id: str):
    if module_id == EVENT_PAGE:
        from app.attendee import event_page
        return event_page.read_meta(folder)
    from app.attendee import pages
    return pages.read_meta(folder, module_id)


def published(folder: Path, module_id: str):
    """올린 페이지 meta(카드 목록용). 올린 적 없거나 깨졌으면 None. 행사 소개는 HTML 판만 내보낸 것도 넣는다
    (published_at이 없으면 exported_at을 그 자리에)."""
    meta = read_meta(folder, module_id)
    if module_id == EVENT_PAGE:
        if not (meta.config_sha256 or meta.export_sha256):
            return None
        if meta.published_at is None:
            meta = meta.model_copy(update={"published_at": meta.exported_at})
        return meta
    return meta if meta.config_sha256 else None


def judge(event: Event, folder: Path, module_id: str) -> list[Hit]:
    from app.attendee import config as page_config
    from app.attendee import pages
    from app.attendee.recruit import CONFIG_PARTS, config_hash, config_parts

    folder = Path(folder)
    if module_id == EVENT_PAGE:
        from app.attendee import event_page
        return event_page.judge_hits(event, folder, _settings())
    meta = read_meta(folder, module_id)
    if not meta.config_sha256:
        return []
    inputs = pages.read_inputs(folder, module_id, strict=False)
    if inputs.status in ("draft", "closed"):
        return []
    try:
        body = pages.judged_body(module_id, event, folder, inputs, _settings(), published_max=meta.published_max)
    except (ValueError, TypeError, KeyError, page_config.PageTooLarge):
        return []
    if config_hash(body) == meta.config_sha256:
        return []
    if meta.config_parts:
        now = config_parts(body)
        names = [n for n in CONFIG_PARTS if now.get(n) != meta.config_parts.get(n)]
        if names:
            return [Hit("올린 페이지", n, "republish") for n in names]
    return [Hit("올린 페이지", WHOLE_TEXT, "republish", whole=True)]
