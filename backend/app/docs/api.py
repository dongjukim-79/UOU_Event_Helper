"""문서 API 중 저장소 부분(docs/stage2-design.md 7-2). 생성·내보내기·고정 블록 다시 채우기는 다른 단위.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/docs/{module}?part= | DocView |
| PUT | /api/events/{id}/docs/{module}?part= | DocSave. 해시가 다르면 409 doc_conflict. 저장 뒤 검사해 DocView |
| PUT | /api/events/{id}/docs/{module}/inputs | 문서별 입력 저장 → DocView |
| GET | /api/events/{id}/docs/{module}/generations/{gen_id}?part= | 생성본 원고(비교 화면) |
| POST | /api/events/{id}/docs/{module}/adopt/{gen_id} | 생성본 채택(고친 현재본은 사용자판으로 보존) |
| POST | /api/events/{id}/docs/{module}/dismiss/{gen_id} | 새 초안 버리기(has_newer_generation 끔) |
| GET | /api/events/{id}/docs/{module}/files/{name}?inline=1 | 내보낸 파일(경로 탈출 차단). inline=1이면 PDF만 화면 안 미리보기(inline) |
| GET / PUT | /api/events/{id}/private/names | 내빈·사회자 이름, 행사별 이름 사전 |
| GET | …/docs/{module}?view=markers, …/generations/{gen_id}?view=markers | MCP: 표식 원고 보기(블록을 표식으로 접고 블록 밖 사전 이름은 〔이름〕). 경계가 깨지면 422 boundaries_broken |

part는 'main'(document.md, 기본) 또는 'approval_body'(계획서의 내부결재 기안 본문).
이 라우터는 main.py에 등록하지 않았다 — 통합 단계가 SPA 라우트보다 먼저 등록한다.

다른 단위와 잇는 곳(app.state에 두면 쓴다, 없으면 건너뜀):
- app.state.doc_job_lookup(event_id, module_id) → JobView | None   (C 작업 관리자: DocView.running_job)
- 묶음 바뀜·고정 블록 바뀜 hasher는 app.changes.doc의 모듈 변수(pipeline.hooks가 넣는다)
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError

from app.api.deps import ApiError, today
from app.api.events import _store
from app import changes as changes_mod
from app.contracts import DocSave, DocView
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events.schema import Event

router = APIRouter(prefix="/api/events", tags=["docs"])
log = logging.getLogger(__name__)


class AdoptRequest(BaseModel):
    base_sha256: str | None = None      # 주면 디스크 해시와 비교(다르면 409 doc_conflict)


class GenerationText(BaseModel):
    id: str
    part: str
    markdown: str
    sha256: str


def _validation_message(e: ValidationError) -> str:
    parts = []
    for err in e.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ()))
        parts.append(f"{loc or '입력'}: {err.get('msg', '')}")
    return "입력값이 올바르지 않습니다 — " + "; ".join(parts)


def _open(request: Request, event_id: str, module_id: str, part: str = ds.MAIN):
    try:
        ds.doc_module(module_id)
        ds.check_part(module_id, part)
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    store, _ = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def build_view(request: Request | None, event: Event, folder: Path, module_id: str,
               part: str = ds.MAIN) -> DocView:
    """DocView 조립. request가 있으면 app.state의 작업·묶음 훅을 쓴다."""
    state = request.app.state if request is not None else None
    disk = ds.read_part(folder, module_id, part)
    meta = ds.read_meta(folder, module_id)
    findings = doc_stale.current_findings(event, folder, module_id, meta, disk, part)
    # 바뀜 항목 — 행사 화면 카드(changes_all)와 같은 판정. 묶음·블록 hasher는 app.changes.doc 훅(pipeline.hooks)
    changes = changes_mod.changes(event, folder, module_id, part=part)
    adopted = ds.adopted_generation(meta)
    job = None
    lookup = getattr(state, "doc_job_lookup", None) if state is not None else None
    if lookup is not None:
        job = lookup(event.id, module_id)
    inputs = ds.inputs_dict(folder, module_id)
    return DocView(
        module_id=module_id,
        markdown=disk.text,
        sha256=disk.sha256 or "",
        user_edited=ds.user_edited(meta, disk.sha256, part),
        has_newer_generation=ds.has_newer_generation(meta, disk.sha256, part),
        findings=findings,
        review=_review(meta, adopted, module_id, part),
        generations=list(meta.generations) if meta else [],
        exports=list(meta.exports) if meta else [],
        changes=changes,
        missing_requires=ds.missing_requires(event, module_id),
        inputs=inputs,
        running_job=job,
        venue_deadline_notice=doc_stale.venue_deadline_notice(
            event, folder, module_id, today(request) if request is not None else None),
    )


def _review(meta: ds.DocMeta | None, adopted, module_id: str, part: str) -> list:
    """화면의 AI 검토 기록. main은 채택 생성본의 기록, 7단계 main 밖 AI part(결과보고 요약)는 그 part 기록."""
    if part == ds.MAIN:
        return list(adopted.review) if adopted is not None else []
    if meta is not None and ds.has_own_meta(module_id, part):
        st = meta.parts.get(part)
        return list(st.review) if st is not None else []
    return []


def _guard(fn, *args, **kw):
    """저장소 오류를 ErrorBody 코드로 바꾼다."""
    try:
        return fn(*args, **kw)
    except ds.DocConflict as e:
        raise ApiError(409, "doc_conflict", str(e)) from e
    except ds.DocNotFound as e:
        raise ApiError(404, "not_found", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", _validation_message(e)) from e
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def _markers_names(request: Request, event: Event, folder: Path):
    from app.api.deps import load_settings
    from app.pipeline import external as ext_mod
    return ext_mod.NameFilter.for_event(event, folder, load_settings(request))


def _markers_view(request: Request, event: Event, folder: Path, module_id: str, part: str):
    """MCP read_doc(docs/mcp-design.md 3장·7-2): 열린 모듈만, 표식 원고 형태로."""
    from app.pipeline import external as ext_mod
    ext_mod.open_doc_module(module_id)
    disk = ds.read_part(folder, module_id, part)
    meta = ds.read_meta(folder, module_id)
    findings = doc_stale.current_findings(event, folder, module_id, meta, disk, part)
    lookup = getattr(request.app.state, "doc_job_lookup", None)
    job = lookup(event.id, module_id) if lookup is not None else None
    return ext_mod.doc_markers_view(event, folder, module_id, part, _markers_names(request, event, folder),
                                    findings, job)


@router.get("/{event_id}/docs/{module_id}", response_model=None)
def get_doc(request: Request, event_id: str, module_id: str, part: str = Query(ds.MAIN),
            view: str | None = Query(None)):
    """DocView. view=markers면 MCP용 표식 원고 보기(app.pipeline.external.MarkersView)."""
    _, event, folder = _open(request, event_id, module_id, part)
    if view == "markers":
        return _guard(_markers_view, request, event, folder, module_id, part)
    if view is not None:
        raise ApiError(422, "invalid", f"알 수 없는 보기: {view}")
    return _guard(build_view, request, event, folder, module_id, part)


@router.put("/{event_id}/docs/{module_id}", response_model=DocView)
def put_doc(request: Request, event_id: str, module_id: str, body: DocSave,
            part: str = Query(ds.MAIN)) -> DocView:
    store, event, folder = _open(request, event_id, module_id, part)
    result = _guard(ds.save_doc, event, folder, module_id, body.markdown, body.base_sha256, part)
    if result.first_created:
        # 부수 효과: 원고는 이미 저장됐으므로 일정 쪽 실패(schedule.json 손상 등)로 응답을 실패로 만들지 않는다.
        # 실패로 돌려주면 화면이 같은 base로 다시 저장해 409를 받는다
        try:
            ds.mark_tasks_in_progress(store, event.id, module_id)
        except Exception:
            log.warning("일정 업무 '진행 중' 올리기 실패(%s/%s) — 문서 저장은 끝남", event.id, module_id,
                        exc_info=True)
    return _guard(build_view, request, event, folder, module_id, part)


@router.put("/{event_id}/docs/{module_id}/inputs", response_model=DocView)
def put_inputs(request: Request, event_id: str, module_id: str, body: dict = Body(...)) -> DocView:
    _, event, folder = _open(request, event_id, module_id)
    _guard(ds.save_inputs, event, folder, module_id, body)
    return _guard(build_view, request, event, folder, module_id)


@router.get("/{event_id}/docs/{module_id}/generations/{gen_id}", response_model=None)
def get_generation(request: Request, event_id: str, module_id: str, gen_id: str,
                   part: str = Query(ds.MAIN), view: str | None = Query(None)):
    """생성본 원고(GenerationText). view=markers면 MCP용 표식 원고 보기."""
    _, event, folder = _open(request, event_id, module_id, part)
    if view == "markers":
        from app.pipeline import external as ext_mod
        ext_mod.open_doc_module(module_id)
        return _guard(ext_mod.generation_markers_view, folder, module_id, gen_id, part,
                      _markers_names(request, event, folder))
    if view is not None:
        raise ApiError(422, "invalid", f"알 수 없는 보기: {view}")
    text = _guard(ds.read_generation, folder, module_id, gen_id, part)
    return GenerationText(id=gen_id, part=part, markdown=text, sha256=ds.sha256_text(text))


@router.post("/{event_id}/docs/{module_id}/adopt/{gen_id}", response_model=DocView)
def adopt(request: Request, event_id: str, module_id: str, gen_id: str,
          body: AdoptRequest | None = Body(None)) -> DocView:
    _, event, folder = _open(request, event_id, module_id)
    _guard(ds.adopt_generation, event, folder, module_id, gen_id, body.base_sha256 if body else None)
    return _guard(build_view, request, event, folder, module_id)


@router.post("/{event_id}/docs/{module_id}/dismiss/{gen_id}", response_model=DocView)
def dismiss(request: Request, event_id: str, module_id: str, gen_id: str) -> DocView:
    _, event, folder = _open(request, event_id, module_id)
    _guard(ds.dismiss_generation, event, folder, module_id, gen_id)
    return _guard(build_view, request, event, folder, module_id)


@router.get("/{event_id}/docs/{module_id}/files/{name:path}")
def get_file(request: Request, event_id: str, module_id: str, name: str,
             inline: bool = Query(False)) -> FileResponse:
    """내보낸 파일. inline=1이면 PDF만 화면 안 미리보기용으로 Content-Disposition: inline으로 준다
    (HWPX·평문 등은 inline을 줘도 늘 내려받기). 경로 탈출 차단은 resolve_export_file이 그대로 한다."""
    _, _, folder = _open(request, event_id, module_id)
    path = _guard(ds.resolve_export_file, folder, module_id, name)
    if inline and path.suffix.lower() == ".pdf":
        return FileResponse(path, filename=path.name, media_type="application/pdf",
                            content_disposition_type="inline",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})
    return FileResponse(path, filename=path.name)


@router.get("/{event_id}/private/names", response_model=ds.PrivateNames)
def get_names(request: Request, event_id: str) -> ds.PrivateNames:
    store, _ = _store(request)
    _, name = store.get(event_id)
    return _guard(ds.read_names, store.root / name)


@router.put("/{event_id}/private/names", response_model=ds.PrivateNames)
def put_names(request: Request, event_id: str, body: ds.PrivateNames) -> ds.PrivateNames:
    store, _ = _store(request)
    event, name = store.get(event_id)
    return _guard(ds.save_names, event, store.root / name, body)
