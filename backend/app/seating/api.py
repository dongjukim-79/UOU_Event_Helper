"""자리배치 API(docs/stage3-design.md 7-2). main.py 등록은 통합 갈래가 한다 — SPA 경로보다 먼저 include_router.

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | /api/events/{id}/seating | SeatingPlan(없으면 빈 배치, revision 0) |
| PUT | /api/events/{id}/seating | SeatingPlan(revision = 읽은 값) → 저장한 SeatingPlan. 다르면 409 roster_conflict |
| POST | /api/events/{id}/seating/template | SeatingTemplateRequest → 배치 틀(저장하지 않음, revision은 지금 값) |
| POST | /api/events/{id}/seating/suggest | SeatingSuggestRequest{mode} → 제안한 SeatingPlan(저장하지 않음) |
| POST | /api/events/{id}/seating/confirm | {base_revision, roster_revision?} → SeatingConfirmView(명단 seat에 씀) |
| GET | /api/events/{id}/seating/svg?names=1 | 배치도 SVG(화면 미리보기 — 인쇄와 같은 그림) |

검사(6-4)와 출력은 인쇄 API(/api/events/{id}/print/seating)가 맡는다.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError

from app.api.deps import ApiError
from app.api.events import _store
from app.contracts import RosterView, SeatingConfirmView, SeatingPlan, SeatingSuggestRequest
from app.modules import registry
from app.printing import rosterdata
from app.printing.fonts import FAMILY
from app.seating import checks as seat_checks
from app.seating import store as sstore
from app.seating.layouts import LayoutError, SeatingTemplateRequest, template
from app.seating.suggest import suggest
from app.seating.svg import build_svg

router = APIRouter(prefix="/api/events", tags=["seating"])


class SeatingConfirmRequest(BaseModel):
    base_revision: int                         # seating.json revision
    roster_revision: int | None = None         # 주면 명단 revision도 맞춘다(다르면 409)


def _open(request: Request, event_id: str):
    registry.require_enabled("seating")
    store, _ = _store(request)
    event, name = store.get(event_id)
    return event, store.root / name


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except sstore.SeatingConflict as e:
        raise ApiError(409, "roster_conflict", str(e)) from e
    except rosterdata.RosterReadError as e:
        raise ApiError(422, "invalid", str(e)) from e
    except ValidationError as e:
        raise ApiError(422, "invalid", "입력값이 올바르지 않습니다 — " + "; ".join(
            f"{'.'.join(str(x) for x in er.get('loc', ()))}: {er.get('msg', '')}" for er in e.errors()[:5])) from e
    except (LayoutError, ValueError) as e:
        raise ApiError(422, "invalid", str(e)) from e


def roster_view(request: Request, event, folder, roster) -> RosterView:
    """확정 응답용 명단 보기 — 명단(B) 갈래의 build_view(검사·인원·공유 폴더 경고)를 그대로 쓴다."""
    from app.roster.api import build_view
    return build_view(request, event, folder, roster)


@router.get("/{event_id}/seating", response_model=SeatingPlan)
def get_seating(request: Request, event_id: str) -> SeatingPlan:
    _, folder = _open(request, event_id)
    return _guard(sstore.read_plan, folder)


@router.put("/{event_id}/seating", response_model=SeatingPlan)
def put_seating(request: Request, event_id: str, body: SeatingPlan) -> SeatingPlan:
    event, folder = _open(request, event_id)
    return _guard(sstore.save_plan, event.id, folder, body)


@router.post("/{event_id}/seating/template", response_model=SeatingPlan)
def post_template(request: Request, event_id: str, body: SeatingTemplateRequest = Body(...)) -> SeatingPlan:
    _, folder = _open(request, event_id)
    cur = _guard(sstore.read_plan, folder)
    plan = _guard(template, body)
    plan.revision = cur.revision
    return plan


@router.post("/{event_id}/seating/suggest", response_model=SeatingPlan)
def post_suggest(request: Request, event_id: str, body: SeatingSuggestRequest | None = Body(None)) -> SeatingPlan:
    _, folder = _open(request, event_id)
    body = body or SeatingSuggestRequest()
    plan = _guard(sstore.read_plan, folder)
    roster = _guard(rosterdata.load_roster, folder)
    return suggest(plan, roster.attendees, body.mode)


@router.post("/{event_id}/seating/confirm", response_model=SeatingConfirmView)
def post_confirm(request: Request, event_id: str, body: SeatingConfirmRequest) -> SeatingConfirmView:
    event, folder = _open(request, event_id)
    roster, changed = _guard(sstore.confirm, event.id, folder, base_revision=body.base_revision,
                             roster_revision=body.roster_revision)
    return SeatingConfirmView(roster=roster_view(request, event, folder, roster), changed_seats=changed)


@router.get("/{event_id}/seating/svg")
def get_svg(request: Request, event_id: str, names: bool = Query(True)) -> Response:
    event, folder = _open(request, event_id)
    plan = _guard(sstore.read_plan, folder)
    roster = _guard(rosterdata.load_roster, folder)
    svg = build_svg(plan, {a.id: a for a in roster.attendees}, names=names,
                    font_stack=f"'{FAMILY}','YoonGothic','Pretendard',sans-serif", title=event.title)
    return Response(svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/{event_id}/seating/findings")
def get_findings(request: Request, event_id: str) -> list[dict]:
    """편집 중 오른쪽 판(저장된 배치 기준). 인쇄 화면의 PrintView.findings와 같은 규칙."""
    _, folder = _open(request, event_id)
    plan = _guard(sstore.read_plan, folder)
    roster = _guard(rosterdata.load_roster, folder)
    return [f.model_dump() for f in seat_checks.check(plan, roster.attendees)]
