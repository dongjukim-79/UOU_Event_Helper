"""안내 표시판 API(docs/stage4-design.md 7-2 중 signage 몫, 3-3). main.py 등록은 통합 갈래가 한다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/promo/signage | PromoView(입력·장별 결과·출력 파일·검사·바뀜·진행 작업) |
| GET / PUT | /api/events/{id}/promo/signage/inputs | SignageInputs. PUT은 id 중복·쪽 수·시그니처 허용 목록을 본다(422) |
| GET | /api/events/{id}/promo/signage/starter | 처음 화면에 제안하는 장 목록(저장 안 함) |
| POST | /api/events/{id}/promo/signage/render | {outputs?:["pdf","png"]} → 202 JobView(kind promo, 상태 exporting) |
| GET | /api/events/{id}/promo/signage/files/{name}?inline=1 | exports/ 안 PDF·PNG만(경로 탈출 차단) |

일반 경로 `/promo/{module}`(포스터 갈래의 app/promo/api.py)보다 **먼저** include_router 해야 이 경로가 이긴다.
AI를 쓰지 않으므로 공급자 줄을 서지 않고, 선행 대기는 모듈 선언(reads_artifacts=poster) 기본 동작을 따른다
— 포스터 시안 작업이 돌고 있으면 그것이 끝난 뒤 테마를 읽는다. 등록부에서 열리지 않았으면 404.
"""
from __future__ import annotations

import asyncio
import logging
import tempfile
import threading
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import ApiError, load_settings
from app.api.events import _store
from app.contracts import JobView, PromoView, SignageInputs
from app.docs.store import artifact_lock, mark_tasks_in_progress
from app.jobs.api import conflict_error, get_manager
from app.jobs.manager import JobConflict
from app.modules import registry
from app.promo import render as R
from app.promo import signage as S
from app.promo import signature as sg
from app.promo import store as ps

router = APIRouter(prefix="/api/events", tags=["promo-signage"])
log = logging.getLogger(__name__)
MODULE = S.MODULE


class SignageRenderRequest(BaseModel):
    outputs: list[str] = Field(default_factory=lambda: ["pdf", "png"])


def _validation_message(e: ValidationError) -> str:
    parts = [f"{'.'.join(str(x) for x in err.get('loc', ())) or '입력'}: {err.get('msg', '')}" for err in e.errors()[:5]]
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _open(request: Request, event_id: str):
    registry.require_enabled(MODULE)
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except ps.PromoNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", _validation_message(e)) from e
    except ValueError as e:      # SignageError 포함
        raise ApiError(422, "invalid", str(e)) from e


def build_view(request: Request | None, event, folder: Path) -> PromoView:
    inputs: SignageInputs = ps.read_inputs(folder, MODULE)
    meta = ps.read_meta(folder, MODULE)
    from app import changes as ch   # 바뀜 항목 — 행사 화면 카드와 같은 판정(changes/promo.py)
    changes = ch.changes(event, folder, MODULE)
    findings = list(meta.findings) if meta else []
    exports = [e for e in (meta.promo_exports if meta else []) if (ps.exports_dir(folder, MODULE) / e.file).is_file()]
    job = get_manager(request).running(event.id, MODULE) if request is not None else None
    cands = sg.candidates(event.organizer.department) if inputs.signature is None else []
    return PromoView(module=MODULE, inputs=inputs.model_dump(mode="json"), formats=S.read_results(folder),
                     files=exports, findings=findings, changes=changes, signature_candidates=cands, running_job=job)


# ---- 화면·입력 -------------------------------------------------------------------------------

@router.get("/{event_id}/promo/signage", response_model=PromoView)
def get_signage(request: Request, event_id: str) -> PromoView:
    _, _, event, folder = _open(request, event_id)
    return _guard(build_view, request, event, folder)


@router.get("/{event_id}/promo/signage/inputs")
def get_inputs(request: Request, event_id: str) -> dict:
    _, _, _, folder = _open(request, event_id)
    return _guard(ps.read_inputs, folder, MODULE).model_dump(mode="json")


@router.put("/{event_id}/promo/signage/inputs")
def put_inputs(request: Request, event_id: str, body: dict = Body(...)) -> dict:
    _, _, event, folder = _open(request, event_id)
    data: SignageInputs = _guard(SignageInputs.model_validate, body)
    _guard(S.validate, data)
    with artifact_lock(event.id, MODULE):
        ps.write_inputs(folder, MODULE, data)
    return data.model_dump(mode="json")


@router.get("/{event_id}/promo/signage/starter")
def get_starter(request: Request, event_id: str) -> list[dict]:
    _open(request, event_id)
    return [i.model_dump(mode="json") for i in S.starter_items()]


# ---- 출력 -----------------------------------------------------------------------------------

@router.post("/{event_id}/promo/signage/render", response_model=JobView, status_code=202)
async def post_render(request: Request, event_id: str,
                      body: SignageRenderRequest | None = Body(None)) -> JobView:
    store, _, event, folder = await asyncio.to_thread(_open, request, event_id)
    body = body or SignageRenderRequest()
    outputs = [o for o in body.outputs if o in ("pdf", "png")]
    if not outputs:
        raise ApiError(422, "invalid", "출력 형식은 pdf·png 중에서 고르세요.")
    settings = load_settings(request)
    inputs: SignageInputs = await asyncio.to_thread(_guard, ps.read_inputs, folder, MODULE, True)
    if not inputs.items:
        raise ApiError(422, "invalid", "표시판을 하나 이상 추가하세요.")
    _guard(S.validate, inputs)
    browser = getattr(request.app.state, "print_browser", None)             # 시험이 넣는다
    render_fn = getattr(request.app.state, "signage_render", None) or S.render_signage   # 시험이 가짜로 바꾼다

    async def run(job):
        cancel = threading.Event()
        with tempfile.TemporaryDirectory(prefix="uou_signage_") as td:
            # 작업 시작 시점의 행사·입력을 다시 읽는다(선행 포스터 작업이 끝난 뒤의 테마)
            ev, _ = store.get(event_id)
            cur: SignageInputs = ps.read_inputs(folder, MODULE)
            try:
                res = await R.run_cancellable(render_fn, ev, cur, Path(td), folder=folder, settings=settings,
                                              cancel=cancel, browser=browser, outputs=tuple(outputs))
            except S.SignageError as e:
                raise R.RenderError(str(e)) from e
            # 옮기기·meta는 취소 확인 뒤 이벤트 루프 쪽에서(4-1 8번)
            with artifact_lock(event.id, MODULE):
                meta = S.commit(ev, folder, res)
        try:
            mark_tasks_in_progress(store, event.id, MODULE)
        except Exception:   # 일정 쪽 실패로 출력을 실패로 만들지 않는다
            log.warning("일정 업무 '진행 중' 올리기 실패(%s/%s)", event.id, MODULE, exc_info=True)
        return {"files": meta.files, "counts": meta.finding_counts}

    try:
        return get_manager(request).submit(event_id, MODULE, run, provider=None, kind="promo",
                                           initial_state="exporting", step="표시판 출력 중")
    except JobConflict as e:
        raise conflict_error(e) from e


@router.get("/{event_id}/promo/signage/files/{name}")
def get_file(request: Request, event_id: str, name: str, inline: bool = Query(False)) -> FileResponse:
    _, _, _, folder = _open(request, event_id)
    from app.promo.poster_api import file_response    # 홍보물 공용 응답 규칙(질문 33)
    return file_response(_guard(S.resolve_export, folder, name), inline)
