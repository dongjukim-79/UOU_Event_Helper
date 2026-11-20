"""양식 묶음 견본 시험 생성(docs/stage2-design.md 4-3 3번, 7-2 POST /api/bundles/{id}/try/{module}).

지어낸 예시 행사로 그 묶음의 골격·추가 지침·견본을 써서 문서를 만들고 HWPX·PDF로 내보낸다.
예시 행사는 설정 폴더 `bundle-trials/<묶음>/<시험 id>/`에 따로 두고(행사 루트에 섞지 않는다) 최근 몇 개만 남긴다.
값은 모두 지어낸 것이다. 실제 공급자를 쓰므로 AI 호출은 생성과 같은 줄·가림을 지난다.
"""
from __future__ import annotations

import secrets
import shutil
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from app.contracts import (
    Attachment, CoopLetterInputs, CoopRequest, ExportRecord, Guest, McInfo, PlanInputs, PressInputs,
    PrivateNames, ReportInputs, ScenarioInputs, VenueInputs,
)
from app.docs import store as ds
from app.events.schema import Audience, Budget, BudgetItem, EventInput, Organizer, ProgramItem, Venue
from app.events.store import EventStore

TRIALS_DIR = "bundle-trials"
KEEP = 3
KST = timezone(timedelta(hours=9))


def sample_event(start_day: date) -> EventInput:
    """지어낸 예시 행사(공유회)."""
    return EventInput(
        title="가상 연구성과 공유회(견본 시험)", kind="공유회", purpose="학내 연구성과 공유와 협업 과제 발굴",
        summary="분야별 성과 발표와 토론", starts_at=datetime.combine(start_day, time(14, 0), KST),
        ends_at=datetime.combine(start_day, time(16, 30), KST),
        venue=Venue(name="가상관 101호 세미나실", kind="강의실"),
        audience=Audience(description="교직원·대학원생", capacity=40),
        organizer=Organizer(department="가상연구지원팀"),
        program=[
            ProgramItem(start="14:00", end="14:10", title="개회·인사말씀", section="1부"),
            ProgramItem(start="14:10", end="15:10", title="성과 발표", section="1부",
                        affiliation="가상공학과", topic="가상 소재 연구 성과"),
            ProgramItem(start="15:10", end="15:20", title="휴식", section="휴식"),
            ProgramItem(start="15:20", end="16:20", title="토론", section="2부"),
            ProgramItem(start="16:20", end="16:30", title="폐회", section="2부"),
        ],
        budget=Budget(source="가상사업비", items=[
            BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명", category="회의비"),
            BudgetItem(name="자료집 인쇄", unit_price=4000, quantity=40, unit="부", category="인쇄비"),
        ]),
    )


SAMPLE_INPUTS = {
    "plan": PlanInputs(attachments=[Attachment(name="발표 자료")]),
    "coop_letter": CoopLetterInputs(approval_ref="가상연구지원팀-1(2026. 1. 2.)",
                                    requests=[CoopRequest(department="가상시설팀", request="행사장 의자 배치")],
                                    reply_method="전자우편"),
    "venue": VenueInputs(),
    "scenario": ScenarioInputs(mc=McInfo(affiliation="가상연구지원팀", position="팀원"),
                               guests=[Guest(no=1, affiliation="가상대학교", position="연구처장", group="본교",
                                             rank=1, role="인사말씀")]),
    "press": PressInputs(),
    # 7단계 결과보고(P-10): 견본 시험 화면은 main 원고를 보이므로 상세가 켜진 프로필(사업단 = 요약 + 상세)로 둔다.
    # 예시 행사에는 앞 단계 산출물이 없다 — 사실 묶음은 '원천 없음'으로 만든다(결과보고 갈래 build_facts)
    "report": ReportInputs(profile="사업단"),
}
SAMPLE_NAMES = PrivateNames(guests={1: "가나다"}, mc="라마바")


def new_trial(config_dir: Path, bundle_id: str, module_id: str, today: date) -> tuple[EventStore, str, str]:
    """예시 행사를 새로 만든다. (저장소, 행사 id, 시험 id). 오래된 시험 폴더는 지운다."""
    base = Path(config_dir) / TRIALS_DIR / bundle_id
    base.mkdir(parents=True, exist_ok=True)
    olds = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for p in olds[: max(0, len(olds) - (KEEP - 1))]:
        shutil.rmtree(p, ignore_errors=True)
    trial_id = "t_" + secrets.token_hex(6)
    store = EventStore(base / trial_id)
    data = sample_event(today + timedelta(days=45)).model_copy(update={"template_bundle": bundle_id})
    event, name = store.create(data)
    folder = store.root / name
    if module_id in SAMPLE_INPUTS:
        ds.save_inputs(event, folder, module_id, SAMPLE_INPUTS[module_id].model_dump(mode="json"))
    ds.save_names(event, folder, SAMPLE_NAMES)
    return store, event.id, trial_id


class TrialResult:
    def __init__(self, folder: Path, module_id: str, generation_id: str | None, exports: list[ExportRecord],
                 export_error: str | None):
        self.folder = folder
        self.module_id = module_id
        self.generation_id = generation_id
        self.exports = exports
        self.export_error = export_error

    @property
    def exports_dir(self) -> Path:
        return ds.exports_dir(self.folder, self.module_id)
