"""진행 슬라이드 API(docs/stage4-design.md 7-2·7-3·7-4 — 슬라이드(L) 갈래). main.py 등록은 통합 갈래가 한다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/promo/slides/deck | SlidesView(PromoView + 펼친 장 목록·미리보기 PNG 이름) |
| PUT | /api/events/{id}/promo/slides/deck/inputs | SlidesInputs 저장 → SlidesView |
| POST | /api/events/{id}/promo/slides/deck/render | 16:9 PDF + 발표 보기 zip + 장별 PNG → 202 JobView(kind promo, 상태 exporting) |
| GET | /api/events/{id}/promo/slides/deck/files/{name}?inline=1 | exports/ 안 파일. PDF만 inline, zip은 첨부 + CSP sandbox(질문 33) |
| GET | /api/events/{id}/promo/slides/deck/pages/{n}.png | 장별 미리보기 PNG('이 화면에서 미리 발표' — AI HTML을 띄우지 않음) |

공통 경로 `/promo/{module}/…`(포스터 갈래의 `promo/api.py`)와 겹치지 않게 `slides/deck` 아래에 둔다. 모든 경로는
`registry.require_enabled("slides")`가 거르며 열리지 않았으면 404다. AI를 쓰지 않으므로(질문 25) 공급자 줄을 서지
않고, 포스터 작업이 돌고 있으면 그것을 기다린다(reads_artifacts 기본 동작, 7-4).
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError

from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.contracts import JobView, SlidesInputs
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.modules import registry
from app.printing.fonts import FontNotFound
from app.promo import render as R
from app.promo import slides as S
from app.promo import store as ps

router = APIRouter(prefix="/api/events", tags=["promo-slides"])
log = logging.getLogger(__name__)

MODULE = S.MODULE
BASE = "/{event_id}/promo/slides/deck"
_NAME = re.compile(r"^[^/\\\x00]{1,200}$")
# HTML·zip은 앱 출처에서 문서로 열리지 않게(질문 33, 5장 '파일 내려받기')
SANDBOX_CSP = "sandbox; default-src 'none'"


def _open(request: Request, event_id: str):
    registry.require_enabled(MODULE)
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def _validation_message(e: ValidationError) -> str:
    parts = [f"{'.'.join(str(x) for x in err.get('loc', ())) or '입력'}: {err.get('msg', '')}" for err in e.errors()[:5]]
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except ps.PromoNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", _validation_message(e)) from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def _view(request: Request, event, folder: Path, settings) -> S.SlidesView:
    job = get_manager(request).running(event.id, MODULE)
    return S.build_view(event, folder, settings, running_job=job)


@router.get(BASE, response_model=S.SlidesView)
def get_deck(request: Request, event_id: str) -> S.SlidesView:
    _, settings, event, folder = _open(request, event_id)
    return _guard(_view, request, event, folder, settings)


@router.put(BASE + "/inputs", response_model=S.SlidesView)
def put_inputs(request: Request, event_id: str, body: dict = Body(...)) -> S.SlidesView:
    """장 목록·식순 강조 자동·시그니처·포스터 테마 따름. 장 id는 겹칠 수 없다(끌어서 순서 바꾸기의 열쇠)."""
    _, settings, event, folder = _open(request, event_id)
    data: SlidesInputs = _guard(SlidesInputs.model_validate, body)
    ids = [s.id for s in data.slides]
    if len(ids) != len(set(ids)):
        raise ApiError(422, "invalid", "장 id가 겹칩니다.")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", i) for i in ids):
        raise ApiError(422, "invalid", "장 id는 영문·숫자·_·- 64자 이내로 적으세요.")
    with ps.artifact_lock(event.id, MODULE):
        ps.write_inputs(folder, MODULE, data)
    return _guard(_view, request, event, folder, settings)


# 시험이 바꿔 끼우는 자리(3단계 print_api.run_print와 같은 방식)
render_deck = S.render_deck
commit = S.commit


@router.post(BASE + "/render", response_model=JobView, status_code=202)
async def post_render(request: Request, event_id: str) -> JobView:
    store, _, event, folder = await asyncio.to_thread(_open, request, event_id)
    settings = load_settings(request)
    browser = getattr(request.app.state, "promo_browser", None)     # 시험이 넣는다

    async def run(job):
        # 입력·포스터를 읽는 시점의 근거(바뀜 판정, 1-3 ③) — 렌더 중 바뀌면 다음 화면에 '바뀜'이 뜬다
        def prepare():
            ev, _name = store.get(event.id)
            snap = ps.take_snapshot(ev, folder, MODULE)
            deck = S.build_deck(ev, folder, settings)
            font, choice = S.font_for(settings)
            return ev, snap, deck, font, choice
        try:
            ev, snap, deck, font, choice = await asyncio.to_thread(prepare)
        except FontNotFound as e:
            raise R.RenderError(str(e)) from e
        if not deck.slides:
            raise R.RenderError("만들 장이 없습니다. 장을 하나 이상 넣으세요.")
        cancel = threading.Event()
        job.set_step(f"슬라이드 {len(deck.slides)}장 렌더·검사 중")
        with R.temp_dir("uou_slides_") as tmp:
            try:
                rendered = await R.run_cancellable(render_deck, deck, font, Path(tmp), cancel=cancel,
                                                   flag=cancel, browser=browser, settings=settings,
                                                   source_sha256=deck.poster_sha256 or "")
            except S.SlidesError as e:
                raise R.RenderError(str(e)) from e
            job.set_step("저장 중")
            meta = await R.commit_in_thread(commit, ev, folder, deck, rendered, snap, settings=settings,
                                            license_path=getattr(choice, "license", None))
        try:
            from app.docs.store import mark_tasks_in_progress
            await asyncio.to_thread(mark_tasks_in_progress, store, event.id, MODULE)
        except Exception:   # 일정 쪽 실패로 출력을 실패로 만들지 않는다
            log.warning("일정 업무 '진행 중' 올리기 실패(%s/%s)", event.id, MODULE, exc_info=True)
        return {"files": meta.files}

    try:
        return get_manager(request).submit(event_id, MODULE, run, provider=None, kind="promo",
                                           initial_state="exporting", step="출력 준비", depends_on=None)
    except JobConflict as e:
        raise conflict_error(e) from e


def _resolve(base: Path, name: str) -> Path:
    if not _NAME.match(name or "") or name.startswith("."):
        raise ApiError(404, "not_found", "파일을 찾을 수 없습니다")
    root = base.resolve()
    try:
        target = (root / name).resolve()
    except (OSError, ValueError) as e:
        raise ApiError(404, "not_found", "파일을 찾을 수 없습니다") from e
    if not target.is_relative_to(root) or target.parent != root or not target.is_file():
        raise ApiError(404, "not_found", "파일을 찾을 수 없습니다")
    return target




@router.get(BASE + "/files/{name}")
def get_file(request: Request, event_id: str, name: str, inline: bool = Query(False)) -> FileResponse:
    """exports/ 바로 아래 파일만(경로 탈출·하위 폴더 차단). PDF·PNG만 inline, 그 밖은 첨부 + CSP sandbox."""
    _, _, _, folder = _open(request, event_id)
    from app.promo.poster_api import file_response    # 홍보물 공용 응답 규칙(질문 33)
    return file_response(_resolve(ps.exports_dir(folder, MODULE), name), inline)


@router.get(BASE + "/pages/{n}.png")
def get_page(request: Request, event_id: str, n: int) -> FileResponse:
    _, _, _, folder = _open(request, event_id)
    if n < 1 or n > 999:
        raise ApiError(404, "not_found", "장을 찾을 수 없습니다")
    path = _resolve(ps.exports_dir(folder, MODULE) / S.PAGES_DIR, f"{n:02d}.png")
    return FileResponse(path, media_type="image/png", content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
