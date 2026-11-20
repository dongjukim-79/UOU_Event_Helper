"""회계 공통 행사 경로(docs/stage6-design.md 7-2 `…/accounting/{module}/inputs`).

영수증 전용 라우터(receipts_api)가 고정 경로(`…/accounting/receipts` 등)를 먼저 받으므로, main.py는 이 라우터를 그
**뒤**, SPA 경로보다 앞에 등록한다. 여기에 닿는 것은 전용 라우터가 내지 않는 입력 경로뿐이다.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/accounting/receipts/inputs | {inputs, sha256, saved} |
| PUT | /api/events/{id}/accounting/receipts/inputs | {inputs, base_sha256} — CAS(다르면 409). 1차 ReceiptsInputs는 빈 모델 |

모르는 모듈이나 열리지 않은 모듈은 404. 2026-11-20부터 회계 모듈은 영수증 인식(receipts) 하나다.
"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from app.accounting import paths
from app.api.deps import ApiError
from app.api.events import _store
from app.contracts import ACCOUNTING_INPUTS
from app.docs.store import artifact_lock
from app.events.store import atomic_write_text
from app.modules import registry

router = APIRouter(prefix="/api/events", tags=["accounting"])
NO_STORE = {"Cache-Control": "no-store"}


class InputsSave(BaseModel):
    inputs: dict
    base_sha256: str | None = None


def _open(request: Request, event_id: str, module: str):
    if module not in registry.ACCOUNTING_MODULES:
        raise ApiError(404, "not_found", "없는 회계 모듈입니다.")
    registry.require_enabled(module, "회계 기능이 아직 열리지 않았습니다.")
    store, _ = _store(request)
    event, name = store.get(event_id)
    return event, store.root / name


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _inputs_view(folder, module: str) -> dict:
    p = paths.inputs_path(folder, module)
    try:
        raw = p.read_bytes()
        saved = True
    except FileNotFoundError:
        raw, saved = b"", False
    model = ACCOUNTING_INPUTS[module]
    try:
        inputs = model.model_validate_json(raw) if raw else model()
    except ValueError as e:
        raise ApiError(500, "invalid", f"{module} 입력 파일(inputs.json)이 손상됐습니다. 파일을 확인하세요.") from e
    return {"inputs": inputs.model_dump(mode="json"), "sha256": _sha(raw), "saved": saved}


@router.get("/{event_id}/accounting/{module}/inputs")
def get_inputs(request: Request, event_id: str, module: str):
    _, folder = _open(request, event_id, module)
    return JSONResponse(content=_inputs_view(folder, module), headers=NO_STORE)


@router.put("/{event_id}/accounting/{module}/inputs")
def put_inputs(request: Request, event_id: str, module: str, body: InputsSave):
    event, folder = _open(request, event_id, module)
    model = ACCOUNTING_INPUTS[module]
    try:
        inputs = model.model_validate(body.inputs)
    except ValidationError as e:
        raise ApiError(422, "invalid", "입력 형식이 맞지 않습니다.") from e
    with artifact_lock(event.id, module):
        cur = _inputs_view(folder, module)["sha256"]
        if body.base_sha256 is not None and body.base_sha256 != cur:
            raise ApiError(409, "conflict", "다른 곳에서 먼저 고쳤습니다. 화면을 새로 고친 뒤 다시 하세요.")
        atomic_write_text(paths.inputs_path(folder, module), inputs.model_dump_json(indent=2) + "\n")
    return JSONResponse(content=_inputs_view(folder, module), headers=NO_STORE)


__all__ = ["router"]
