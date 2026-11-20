"""결과보고 API(docs/stage7-design.md 6-2) — 글 문서 기계(…/docs/report/generate·refill·export) 위의 결과보고 전용 경로.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/report/facts | ReportFacts + 원천 상태·바뀐 칸·명단 붙임 '켬 제안'·저장 주의(저장 안 함) |
| POST | /api/events/{id}/report/retro-finalize | [회고 지금 확정하고 쓰기] — 회고 확정(회고 갈래 API에 맡김, 같은 검사) |
| GET | /api/events/{id}/report/photos | 사진 목록 + 영수증 저장소 사진 후보(id·올린 때만) |
| POST | /api/events/{id}/report/photos | 사진 사본 올리기(multipart: file, slot, taken_on, identifiable) — 메타 제거 뒤 저장 |
| POST | /api/events/{id}/report/photos/from-receipts | 영수증 저장소 '사진'에서 사본({receipt_id, slot}) |
| GET | /api/events/{id}/report/photos/{pid} | 미리보기(저장 사본 그대로) |
| DELETE | /api/events/{id}/report/photos/{pid} | 사진 지우기(파일 + 입력의 줄) |
| POST | /api/events/{id}/report/finalize | [결과보고 확정] — 실적 한 줄 스냅샷(이전 판은 이력) |
| GET | /api/events/{id}/report/snapshot | 스냅샷(없으면 null)·이력 수 |
| GET | /api/events/{id}/report/snapshot.csv | 실적 한 줄 CSV(UTF-8 BOM, 수식 무력화) |

이 라우터는 main.py에 등록하지 않았다 — 통합 갈래가 SPA 라우트보다 먼저 등록한다(`app.report.api.router`).
모든 경로는 registry.require_enabled('report')로 거른다(7단계 — 플래그·미리 써 보기로만 열림).
사진은 어떤 공급자로도 보내지 않는다(이 라우터는 AI를 부르지 않는다, S3).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.api.deps import ApiError
from app.api.events import _store
from app.contracts import PROFILE_ROSTER_SUGGEST, ReportFacts, ReportInputs, ReportPhoto, ReportSnapshot
from app.docs import store as ds
from app.modules import registry

router = APIRouter(prefix="/api/events", tags=["report"])
MODULE = "report"


class ChangeRow(BaseModel):
    field: str
    label: str
    before: str | None          # None = 옛 계획서(변경 전 값을 사람이 쓴다)
    after: str


class FactsView(BaseModel):
    facts: ReportFacts
    changes: list[ChangeRow] = Field(default_factory=list)
    roster_suggest: bool = False         # 명단 붙임 '켬 제안' 띠(S4)
    retro_state: str = "없음"
    save_warnings: list[str] = Field(default_factory=list)   # '성 + 직위' 꼴(주의, 저장은 됨)
    needs_confirm: list[str] = Field(default_factory=list)   # 생성 전 확인 창(출석 미반영·부풀리기 의심·회고 메모)
    identifiable_photos: int = 0         # 내보내기 확인 창 '얼굴이 식별되는 사진 n장'(S5)


class PhotosView(BaseModel):
    photos: list[ReportPhoto] = Field(default_factory=list)
    receipt_photos: list[dict] = Field(default_factory=list)
    under14: bool = False


class FromReceipt(BaseModel):
    receipt_id: str = Field(pattern=r"^rc_[A-Za-z0-9]{6,40}$")
    slot: str = "기타"


class SnapshotView(BaseModel):
    snapshot: ReportSnapshot | None = None
    history: int = 0


def _open(request: Request, event_id: str):
    registry.require_enabled(MODULE, "결과보고 기능이 아직 열리지 않았습니다")
    store, settings = _store(request)
    event, name = store.get(event_id)
    return store, settings, event, store.root / name


def _inputs(folder: Path) -> ReportInputs:
    got = ds.read_inputs(folder, MODULE, strict=False)
    return got if isinstance(got, ReportInputs) else ReportInputs()


def _save_inputs(event, folder: Path, inp: ReportInputs) -> None:
    try:
        ds.save_inputs(event, folder, MODULE, inp.model_dump(mode="json"))
    except ValueError as e:
        raise ApiError(422, "invalid", str(e)) from e


def under14(folder: Path) -> bool:
    """행사 단위 under14(5단계 모집·전자서명 입력, 질문 5). 없으면 False."""
    import json
    for mid in ("recruit_page", "esign"):
        try:
            raw = json.loads((Path(folder) / "outputs" / mid / "inputs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and raw.get("under14"):
            return True
    return False


@router.get("/{event_id}/report/facts", response_model=FactsView)
def get_facts(request: Request, event_id: str) -> FactsView:
    from app.report import checks, facts as rf
    _, _, event, folder = _open(request, event_id)
    inp = _inputs(folder)
    f = rf.build_facts(event, folder, inp)
    confirm = []
    if f.attendance.checked_in is None and f.attendance.source != "override":
        confirm.append("당일 출석 반영(D+1) 전입니다. 신청 수로 쓸까요, 반영한 뒤 쓸까요?")
    if f.survey is not None and "부풀리기 의심" in f.survey.warnings:
        confirm.append("만족도 응답 수가 출석 수보다 많습니다(부풀리기 의심) — 결과보고에 쓰기 전에 확인하세요.")
    if f.retro_state == "메모" and not inp.retro_use_memo and not inp.retro_skip:
        confirm.append("회고가 메모 상태입니다 — [회고 지금 확정하고 쓰기]·[메모 항목으로 쓰기]·[회고 없이] 중에서 고르세요.")
    return FactsView(
        facts=f.public(),
        changes=[ChangeRow(field=c.field, label=c.label, before=c.before, after=c.after) for c in f.x.changes],
        roster_suggest=inp.profile in PROFILE_ROSTER_SUGGEST and inp.roster_attachment is None,
        retro_state=f.retro_state, save_warnings=checks.save_warnings(inp), needs_confirm=confirm,
        identifiable_photos=sum(1 for p in inp.photos if p.use_in_report and p.identifiable),
    )


@router.post("/{event_id}/report/retro-finalize")
def post_retro_finalize(request: Request, event_id: str) -> Response:
    """회고 화면을 열지 않고 지금 항목으로 확정(3-1-4). 검사·확정은 회고 갈래 API(app.retro.api)가 한다."""
    _open(request, event_id)
    try:
        from app.retro import api as retro_api
    except ModuleNotFoundError as e:
        raise ApiError(409, "retro_unavailable", "회고 기능이 없어 확정할 수 없습니다") from e
    return retro_api.post_finalize(request, event_id, None)


# ---- 사진 ----------------------------------------------------------------------------------

@router.get("/{event_id}/report/photos", response_model=PhotosView)
def get_photos(request: Request, event_id: str) -> PhotosView:
    from app.report import photos
    _, _, _, folder = _open(request, event_id)
    return PhotosView(photos=_inputs(folder).photos, receipt_photos=photos.receipt_photos(folder),
                      under14=under14(folder))


def _add_photo(event, folder: Path, photo: ReportPhoto) -> PhotosView:
    from app.report import photos
    inp = _inputs(folder)
    inp = inp.model_copy(update={"photos": [*inp.photos, photo]})
    try:
        _save_inputs(event, folder, inp)
    except ApiError:
        photos.delete(folder, photo.id)
        raise
    return PhotosView(photos=inp.photos, receipt_photos=photos.receipt_photos(folder), under14=under14(folder))


@router.post("/{event_id}/report/photos", response_model=PhotosView)
async def post_photo(request: Request, event_id: str) -> PhotosView:
    import asyncio
    from app.report import photos
    _, _, event, folder = _open(request, event_id)
    form = await request.form(max_files=1, max_fields=6)
    up = form.get("file")
    if up is None or not hasattr(up, "read"):
        raise ApiError(422, "invalid", "사진 파일이 없습니다")
    data = await up.read(photos.MAX_BYTES + 1)
    slot = str(form.get("slot") or "기타")
    if slot not in ("모집 안내", "행사장", "운영", "단체", "기타"):
        raise ApiError(422, "invalid", "사진 칸이 올바르지 않습니다")
    taken_raw = str(form.get("taken_on") or "").strip()
    try:
        taken = date.fromisoformat(taken_raw) if taken_raw else None
    except ValueError as e:
        raise ApiError(422, "invalid", "촬영일 형식이 올바르지 않습니다") from e
    ident = str(form.get("identifiable") or "").lower() in ("1", "true", "on", "yes")
    try:
        photo = await asyncio.to_thread(photos.save, folder, data, slot=slot, taken_on=taken, identifiable=ident,
                                        under14=under14(folder))
    except photos.PhotoError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return _add_photo(event, folder, photo)


@router.post("/{event_id}/report/photos/from-receipts", response_model=PhotosView)
def post_photo_from_receipt(request: Request, event_id: str, body: FromReceipt) -> PhotosView:
    from app.report import photos
    _, _, event, folder = _open(request, event_id)
    if body.slot not in ("모집 안내", "행사장", "운영", "단체", "기타"):
        raise ApiError(422, "invalid", "사진 칸이 올바르지 않습니다")
    try:
        photo = photos.from_receipt(folder, body.receipt_id, slot=body.slot, under14=under14(folder))
    except photos.PhotoError as e:
        raise ApiError(422, "invalid", str(e)) from e
    return _add_photo(event, folder, photo)


@router.get("/{event_id}/report/photos/{pid}")
def get_photo(request: Request, event_id: str, pid: str) -> FileResponse:
    from app.report import photos
    _, _, _, folder = _open(request, event_id)
    p = photos.photo_file(folder, pid)
    if p is None:
        raise ApiError(404, "not_found", "사진이 없습니다")
    media = "image/png" if p.suffix == ".png" else "image/jpeg"
    return FileResponse(p, media_type=media, headers={"Cache-Control": "no-store",
                                                      "X-Content-Type-Options": "nosniff"})


@router.delete("/{event_id}/report/photos/{pid}", response_model=PhotosView)
def delete_photo(request: Request, event_id: str, pid: str) -> PhotosView:
    from app.report import photos
    _, _, event, folder = _open(request, event_id)
    inp = _inputs(folder)
    if not any(p.id == pid for p in inp.photos) and photos.photo_file(folder, pid) is None:
        raise ApiError(404, "not_found", "사진이 없습니다")
    inp = inp.model_copy(update={"photos": [p for p in inp.photos if p.id != pid]})
    with ds.artifact_lock(event.id, MODULE):
        from app.events.store import atomic_write_text
        atomic_write_text(ds.artifact_dir(folder, MODULE) / ds.INPUTS_FILE, inp.model_dump_json(indent=2) + "\n")
    photos.delete(folder, pid)
    return PhotosView(photos=inp.photos, receipt_photos=photos.receipt_photos(folder), under14=under14(folder))


# ---- 확정·실적 한 줄 -------------------------------------------------------------------------

@router.post("/{event_id}/report/finalize", response_model=SnapshotView)
def post_finalize(request: Request, event_id: str) -> SnapshotView:
    from app.report import snapshot
    _, _, event, folder = _open(request, event_id)
    snap = snapshot.finalize(event, folder, _inputs(folder))
    return SnapshotView(snapshot=snap, history=len(snapshot.history(folder)))


@router.get("/{event_id}/report/snapshot", response_model=SnapshotView)
def get_snapshot(request: Request, event_id: str) -> SnapshotView:
    from app.report import snapshot
    _, _, _, folder = _open(request, event_id)
    return SnapshotView(snapshot=snapshot.read(folder), history=len(snapshot.history(folder)))


@router.get("/{event_id}/report/snapshot.csv")
def get_snapshot_csv(request: Request, event_id: str) -> Response:
    from app.report import snapshot
    _, _, _, folder = _open(request, event_id)
    snap = snapshot.read(folder)
    if snap is None:
        raise ApiError(404, "not_found", "결과보고를 먼저 확정하세요")
    body = "﻿" + snapshot.csv_line(snap)
    return Response(content=body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=\"report_snapshot.csv\"",
                             "Cache-Control": "no-store"})


__all__ = ["router", "under14", "FactsView", "PhotosView", "SnapshotView"]
