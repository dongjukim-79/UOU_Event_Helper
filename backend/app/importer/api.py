"""새 행사 가져오기 API(docs/event-import-design.md 5-1). main.py가 두 라우터를 SPA 경로보다 먼저 등록한다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| POST | /api/event-import | multipart files·paths → 202 ImportStart(작업 kind event_import, event_id '@import') |
| GET | /api/event-import/{import_id} | ImportResult(안 끝났거나 실패면 409 job, 없으면 404) |
| GET | /api/event-import/{import_id}/sources/{source_id}/text | ImportSourceText(그림은 404) |
| DELETE | /api/event-import/{import_id} | 작업 취소 + 임시 폴더 삭제 → 204 |
| POST | /api/events/{event_id}/references/from-import | ImportApply → ImportApplyResult(성공하면 임시 폴더 삭제) |
| GET | /api/events/{event_id}/references | ReferenceDoc[] |
| DELETE | /api/events/{event_id}/references/{ref_id} | 204 |

서버는 브라우저가 보낸 바이트만 읽는다(경로를 받아 디스크를 읽는 API는 없다). 응답은 Cache-Control: no-store.
"""
from __future__ import annotations

import asyncio
import secrets
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import get_args

from fastapi import APIRouter, Body, Request, Response

from app.api.deps import SEOUL, ApiError, config_dir, load_settings, today
from app.contracts import (ImportApply, ImportApplyResult, ImportDecision, ImportDocGuess, ImportResult, ImportSource,
                           ImportSourceText, ImportStart, ReferenceDoc, Settings, TaskState)
from app.importer import budget_rules, convert, extract, intake, limits, merge, prior, references, tmpstore
from app.jobs.api import get_manager
from app.jobs.manager import JobNotFound

router = APIRouter(prefix="/api/event-import", tags=["event-import"])
refs_router = APIRouter(prefix="/api/events", tags=["references"])
NO_STORE = {"Cache-Control": "no-store"}
EVENT_ID = "@import"
_guard = threading.Lock()
DOC_GUESSES = frozenset(get_args(ImportDocGuess))

NOT_FOUND = "가져온 자료를 찾을 수 없습니다 — 앱을 다시 켰거나 이미 정리했습니다. 다시 골라 분석해 주세요."


# ---- 가져오기 번호 → 작업 번호(메모리, 앱마다) -------------------------------------------------

def _imports(request: Request) -> dict[str, str]:
    state = request.app.state
    with _guard:
        m = getattr(state, "event_imports", None)
        if m is None:
            m = state.event_imports = {}
        return m


def _converter(request: Request, settings: Settings) -> convert.Converter:
    """시험은 app.state.import_converter에 가짜 변환기를 넣는다."""
    c = getattr(request.app.state, "import_converter", None)
    return c if c is not None else convert.Converter.default(settings.exporter.node_path)


def _check_id(import_id: str) -> None:
    if not tmpstore.ID_RE.match(import_id or ""):
        raise ApiError(404, "not_found", NOT_FOUND)


# ---- 작업 본문 ---------------------------------------------------------------------------------

async def run_import(job, *, settings: Settings, cfg: Path, folder: Path, import_id: str, got: intake.Intake,
                     conv: convert.Converter, today_d: date, queue=None) -> ImportResult | None:
    sources: list[ImportSource] = []
    texts: dict[str, str] = {}
    images: dict[str, list[tuple[str, bytes]]] = {}
    n = 0

    def next_sid() -> str:
        nonlocal n
        n += 1
        return f"s{n}"

    event_sid = None
    if got.prior is not None:
        event_sid = next_sid()
        p = got.prior.root
        sources.append(ImportSource(id=event_sid, path=f"{p}/event.json" if p else "event.json", name="event.json",
                                    kind="prior_event", status="read", reason="지난 행사 정보"))
    items = sorted(got.items, key=lambda it: it.path)
    orig = folder / "orig"
    try:
        total = len(items)
        for i, it in enumerate(items, start=1):
            if job.cancel_requested:
                return None
            job.set_state("checking", f"파일 읽는 중 {i}/{total}")
            sid = next_sid()
            res = await asyncio.to_thread(convert.convert, it, sid, orig, conv)
            src = ImportSource(id=sid, path=it.path, name=it.name, kind=res.kind, status=res.status,
                               reason=res.reason, chars=len(res.markdown), truncated=res.truncated)
            if res.markdown:
                (folder / f"{sid}.md").write_text(res.markdown, encoding="utf-8")
                texts[sid] = res.markdown
                src.reusable = True
                src.doc_guess = extract.guess_doc(it.name, res.markdown)
            if res.images:
                images[sid] = res.images
                for k, (media, data) in enumerate(res.images, start=1):
                    ext = "png" if media == "image/png" else ("webp" if media == "image/webp" else "jpg")
                    (folder / f"{sid}_{k}.{ext}").write_bytes(data)
                src.doc_guess = extract.guess_doc(it.name)
            sources.append(src)
    finally:
        shutil.rmtree(orig, ignore_errors=True)   # 원본은 변환이 끝나는 즉시 지운다
    result = ImportResult(import_id=import_id, mode="prior_event" if got.prior is not None else "documents",
                          sources=sources)
    pr = None
    if got.prior is not None:
        job.set_step("지난 행사 정보 읽는 중")
        try:
            pr = await asyncio.to_thread(prior.read, got.prior.files, event_sid, config_dir=cfg)
        except prior.PriorError as e:
            # event.json이 깨졌으면 지난 행사 값 없이 문서 자료만 본다(허용 목록 밖 파일은 이미 버렸다)
            sources[0].status, sources[0].reason = "failed", str(e)
            result.mode = "documents"
    if pr is not None and got.prior is not None:
        for module_id, name, text in pr.documents:
            sid = next_sid()
            (folder / f"{sid}.md").write_text(text[:limits.REF_KEEP_CHARS], encoding="utf-8")
            sources.append(ImportSource(
                id=sid, path=f"{got.prior.root}/outputs/{module_id}/document.md".lstrip("/"), name=name,
                kind="prior_event", status="read", chars=len(text), reusable=True,
                doc_guess=prior.DOC_GUESS_OF_MODULE.get(module_id, "other")))
        assert pr.extras is not None
        pr.extras.dropped_count = got.prior.dropped
        result.values, result.program, result.budget = pr.values, pr.program, pr.budget
        result.budget_source, result.decisions, result.prior = pr.budget_source, pr.decisions, pr.extras
        result.warnings = list(pr.warnings)
        if got.prior.dropped:
            result.warnings.append(f"명단·영수증·내보낸 파일 등 {got.prior.dropped}개는 가져오지 않았습니다")
        tmpstore.write_json(folder, "prior.json", {
            "inputs": pr.inputs,
            "memos": [m.model_dump(mode="json") for m in pr.extras.schedule_memos]})
    else:
        await _documents(job, result, settings, texts, images, today_d, queue)
    result.sources = sources     # 모델이 목록을 복사해 두므로 뒤에 더한 자료(지난 행사 원고)를 다시 넣는다
    tmpstore.write_json(folder, "sources.json", [s.model_dump(mode="json") for s in sources])
    if job.cancel_requested:
        return None
    tmpstore.write_json(folder, "result.json", result.model_dump(mode="json"))
    return result


async def _documents(job, result: ImportResult, settings: Settings, texts: dict[str, str],
                     images: dict[str, list[tuple[str, bytes]]], today_d: date, queue) -> None:
    sources = result.sources
    readable = [s for s in sources if s.id in texts or s.id in images]
    found = budget_rules.extract([(s.id, texts[s.id]) for s in readable if s.id in texts])
    ai_sources = extract.order_for_ai([
        extract.AiSource(sid=s.id, name=s.name, path=s.path, markdown=texts.get(s.id, ""),
                         images=list(images.get(s.id, [])), guess=s.doc_guess or "other",
                         tables=convert.table_count(texts.get(s.id, ""))) for s in readable])
    chars_left, images_left = limits.AI_CHARS, limits.MAX_IMAGES
    sent: list[extract.AiSource] = []
    by_id = {s.id: s for s in sources}
    for a in ai_sources:
        src = by_id[a.sid]
        if a.images:
            if images_left <= 0:
                src.status = "skipped"
                src.reason = f"그림이 많아 앞의 {limits.MAX_IMAGES}장까지만 AI가 읽었습니다(이 자료는 빠짐)"
                continue
            if len(a.images) > images_left:
                a.images = a.images[:images_left]
                src.status = "partial"
                src.reason = f"그림이 많아 앞의 {limits.MAX_IMAGES}장까지만 AI가 읽었습니다"
            images_left -= len(a.images)
            src.images_sent = len(a.images)
        else:
            if chars_left < 500:
                src.reason = src.reason or "글이 많아 AI에는 보내지 않았습니다(읽은 글은 볼 수 있습니다)"
                continue
            if len(a.markdown) > chars_left:
                # 통째로 빼지 않고 앞부분만 보낸다(계획서·예산은 대개 앞에 있다)
                a.markdown = a.markdown[:chars_left]
                src.status = "partial"
                src.reason = src.reason or "글이 길어 앞부분만 AI가 읽었습니다"
            chars_left -= len(a.markdown)
        src.sent_to_ai = True
        sent.append(a)
    outcome = extract.AiOutcome()
    if not sent:
        outcome.error = "읽을 수 있는 자료가 없어 자동으로 채우지 못했습니다"
    else:
        err = extract.provider_ready(settings)
        if err is not None:
            outcome.error = err
        else:
            job.set_state("drafting", "AI가 정리하는 중")
            req = extract.build_request(sent, found.rows, today_d)
            outcome = await extract.run(settings, req, queue=queue)
            job.set_state("checking", "결과 맞추는 중")
    mg = merge.merge(outcome.parsed, [merge.SourceText(a.sid, a.markdown, bool(a.images)) for a in sent],
                     found.rows, found.source, today_d)
    result.values, result.program, result.budget = mg.values, mg.program, mg.budget
    result.budget_source, result.budget_check = mg.budget_source, found.check
    result.decisions = mg.decisions
    if found.check is not None and not found.check.ok:
        result.decisions.append(ImportDecision(key="budget", label="예산 합계", reason="conflict",
                                               message=found.check.message))
    for sid, guess in mg.doc_types.items():
        s = by_id.get(sid)
        if s is not None and s.doc_guess in (None, "other") and guess in DOC_GUESSES:
            s.doc_guess = guess   # type: ignore[assignment]
    result.ai_used = outcome.parsed is not None
    result.ai_error = outcome.error
    result.provider_id, result.model = outcome.provider_id, outcome.model


# ---- 경로 ---------------------------------------------------------------------------------------

@router.post("", response_model=ImportStart, status_code=202)
async def post_import(request: Request, response: Response) -> ImportStart:
    settings = await asyncio.to_thread(load_settings, request)
    cfg = config_dir(request)
    try:
        uploads = await intake.read_uploads(request)
    except intake.IntakeError as e:
        raise ApiError(e.status, e.code, e.message) from e

    def prepare():
        got = intake.split(intake.expand(uploads))
        gone = tmpstore.prune(cfg, keep=limits.TMP_KEEP - 1)
        import_id = "imp_" + secrets.token_hex(8)
        return import_id, tmpstore.create(cfg, import_id), got, gone

    try:
        import_id, folder, got, gone = await asyncio.to_thread(prepare)
    except intake.IntakeError as e:
        raise ApiError(e.status, e.code, e.message) from e
    manager = get_manager(request)
    imports = _imports(request)
    for old in gone:
        jid = imports.pop(old, None)
        if jid:
            try:
                manager.cancel(jid)
            except JobNotFound:
                pass
    conv = _converter(request, settings)
    today_d = today(request)
    queue = manager.queue

    async def body(job):
        return await run_import(job, settings=settings, cfg=cfg, folder=folder, import_id=import_id, got=got,
                                conv=conv, today_d=today_d, queue=queue)

    step = "지난 행사 정보 읽는 중" if got.prior is not None and not got.items else "파일 읽는 중"
    view = manager.submit(EVENT_ID, import_id, body, provider=None, kind="event_import",
                          initial_state="checking", step=step, depends_on=[])
    imports[import_id] = view.id
    response.headers.update(NO_STORE)
    return ImportStart(import_id=import_id, job=view)


@router.get("/{import_id}", response_model=ImportResult)
def get_import(request: Request, response: Response, import_id: str) -> ImportResult:
    _check_id(import_id)
    jid = _imports(request).get(import_id)
    if jid is None:
        raise ApiError(404, "not_found", NOT_FOUND)
    manager = get_manager(request)
    try:
        view = manager.get(jid)
    except JobNotFound as e:
        raise ApiError(404, "not_found", NOT_FOUND) from e
    if view.state == "failed":
        raise ApiError(409, "job", view.error or "자료를 읽지 못했습니다")
    if view.state == "cancelled":
        raise ApiError(409, "job", "그만둔 가져오기입니다 — 다시 골라 분석해 주세요")
    if view.state != "done":
        raise ApiError(409, "job", "아직 자료를 읽는 중입니다 — 잠시 뒤 다시 보세요")
    res = manager.result(jid)
    if not isinstance(res, ImportResult):
        raise ApiError(409, "job", "가져온 결과가 없습니다 — 다시 골라 분석해 주세요")
    response.headers.update(NO_STORE)
    return res


@router.get("/{import_id}/sources/{source_id}/text", response_model=ImportSourceText)
def get_source_text(request: Request, response: Response, import_id: str, source_id: str) -> ImportSourceText:
    _check_id(import_id)
    if not tmpstore.SID_RE.match(source_id):
        raise ApiError(404, "not_found", "읽은 글이 없습니다")
    folder = tmpstore.path(config_dir(request), import_id)
    md = folder / f"{source_id}.md"
    if not md.is_file():
        raise ApiError(404, "not_found", "읽은 글이 없습니다(그림이거나 읽지 못한 파일)")
    name, truncated = source_id, False
    try:
        for s in tmpstore.read_json(folder, "sources.json"):
            if s.get("id") == source_id:
                name, truncated = s.get("name") or name, bool(s.get("truncated"))
    except (OSError, ValueError):
        pass
    response.headers.update(NO_STORE)
    return ImportSourceText(source_id=source_id, name=name, markdown=md.read_text(encoding="utf-8"),
                            truncated=truncated)


@router.delete("/{import_id}", status_code=204)
async def delete_import(request: Request, import_id: str) -> Response:
    _check_id(import_id)
    jid = _imports(request).pop(import_id, None)
    if jid is not None:
        try:
            await get_manager(request).cancel_wait(jid, timeout=5.0)
        except JobNotFound:
            pass
    await asyncio.to_thread(tmpstore.remove, config_dir(request), import_id)
    return Response(status_code=204)


# ---- 행사에 붙이기·참고 자료 -----------------------------------------------------------------------

def _event_folder(request: Request, event_id: str):
    from app.api.events import _store
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, event, store.root / name


def _now() -> datetime:
    return datetime.now(SEOUL)


def apply(request: Request, event_id: str, body: ImportApply) -> ImportApplyResult:
    from app.docs import store as ds
    _check_id(body.import_id)
    store, event, efolder = _event_folder(request, event_id)
    tfolder = tmpstore.path(config_dir(request), body.import_id)
    if not tfolder.is_dir():
        raise ApiError(404, "not_found", NOT_FOUND)
    try:
        result = ImportResult.model_validate(tmpstore.read_json(tfolder, "result.json"))
    except FileNotFoundError as e:
        raise ApiError(409, "job", "아직 자료를 읽는 중입니다 — 끝난 뒤 다시 하세요") from e
    except ValueError as e:
        raise ApiError(409, "job", "가져온 결과를 읽지 못했습니다 — 다시 골라 분석해 주세요") from e
    out = ImportApplyResult()
    by_id = {s.id: s for s in result.sources}
    items = []
    for sid in dict.fromkeys(body.source_ids):
        s = by_id.get(sid)
        if s is None or not s.reusable or not tmpstore.SID_RE.match(sid):
            raise ApiError(422, "invalid", f"참고 자료로 남길 수 없는 자료입니다: {sid}")
        try:
            text = (tfolder / f"{sid}.md").read_text(encoding="utf-8")
        except OSError:
            out.warnings.append(f"{s.name}의 읽은 글을 찾지 못해 남기지 않았습니다")
            continue
        items.append((s.name, text, s.doc_guess, "prior_event" if s.kind == "prior_event" else "import"))
    if items:
        out.references = references.save(efolder, items, now=_now())
    pdata: dict = {}
    if result.prior is not None:
        try:
            pdata = tmpstore.read_json(tfolder, "prior.json")
        except (OSError, ValueError):
            pdata = {}
    memos = pdata.get("memos") or []
    if memos and (body.schedule_memos or body.schedule_offsets):
        with store.schedule_lock(event.id):
            sf = store.read_schedule(event.id)
            for m in memos:
                key = m.get("task_key")
                if not isinstance(key, str):
                    continue
                st = sf.tasks.get(key) or TaskState()
                changed = False
                memo = m.get("memo") or ""
                if body.schedule_memos and memo and not st.memo:
                    st.memo = memo
                    out.schedule_memos += 1
                    changed = True
                off = m.get("offset_days")
                if body.schedule_offsets and isinstance(off, int) and st.manual_date is None:
                    st.manual_date = event.start_date + timedelta(days=off)
                    out.schedule_dates += 1
                    changed = True
                if changed:
                    sf.tasks[key] = st
            if out.schedule_memos or out.schedule_dates:
                store.write_schedule(event.id, sf)
    inputs = pdata.get("inputs") or {}
    for module_id in dict.fromkeys(body.inputs_modules):
        data = inputs.get(module_id)
        if not isinstance(data, dict):
            continue
        try:
            if (ds.artifact_dir(efolder, module_id) / ds.INPUTS_FILE).is_file():
                out.warnings.append(f"{module_id}: 이미 적어 둔 문서 입력이 있어 넣지 않았습니다")
                continue
            ds.save_inputs(event, efolder, module_id, data)
            out.inputs_saved.append(module_id)
        except Exception:   # noqa: BLE001 — 한 문서 입력이 안 맞아도 나머지는 남긴다
            out.warnings.append(f"{module_id}: 지난 행사 문서 입력을 넣지 못했습니다")
    tmpstore.remove(config_dir(request), body.import_id)
    _imports(request).pop(body.import_id, None)
    return out


@refs_router.post("/{event_id}/references/from-import", response_model=ImportApplyResult)
def post_apply(request: Request, response: Response, event_id: str,
               body: ImportApply = Body(...)) -> ImportApplyResult:
    response.headers.update(NO_STORE)
    return apply(request, event_id, body)


@refs_router.get("/{event_id}/references", response_model=list[ReferenceDoc])
def get_references(request: Request, response: Response, event_id: str) -> list[ReferenceDoc]:
    _, _, efolder = _event_folder(request, event_id)
    response.headers.update(NO_STORE)
    return references.list_refs(efolder)


@refs_router.delete("/{event_id}/references/{ref_id}", status_code=204)
def delete_reference(request: Request, event_id: str, ref_id: str) -> Response:
    _, _, efolder = _event_folder(request, event_id)
    try:
        references.delete(efolder, ref_id)
    except references.RefNotFound as e:
        raise ApiError(404, "not_found", "참고 자료를 찾을 수 없습니다") from e
    return Response(status_code=204)


def startup_cleanup(cfg: Path) -> None:
    """앱 시작 때 import_tmp/를 통째로 비운다(main.py 시작 훅)."""
    tmpstore.clear_all(cfg)


