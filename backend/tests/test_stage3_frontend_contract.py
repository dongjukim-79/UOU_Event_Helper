"""3단계 프런트 API 층(frontend/src/api.ts·App.tsx)이 백엔드 계약·경로와 어긋나지 않는지 본다.

프런트에는 시험 도구가 없어(빌드만), 2단계 test_checks_kinds_quality처럼 원본 글을 읽어 대조한다.
- 계약 모델의 필드 이름이 같은 이름의 TS interface 안에 모두 있는가
- Literal 값(FindingKind·JobState·JobKind·ModuleScreen 등)이 TS 쪽에 모두 있는가
- api.ts의 3단계 호출 함수가 쓰는 (메서드, 경로)가 실제 앱 라우트에 있는가
- App.tsx에 7-3 라우트가 있고, moduleScreenPath가 만드는 경로가 그 라우트와 맞는가
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest
from pydantic import BaseModel

from app import contracts as c
from app.main import create_app
from app.modules.manifest import ModuleScreen
from app.notice import models as nm
from app.privacy.api import RetainedDate, SettledRequest
from app.seating.api import SeatingConfirmRequest
from app.seating.layouts import SeatingTemplateRequest

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
APP_TSX = (FRONT / "App.tsx").read_text(encoding="utf-8")


def ts_interface(name: str) -> str:
    """`export interface Name { … }` 본문. 중괄호 짝을 세어 자른다."""
    m = re.search(rf"export interface {name}\b[^{{]*\{{", API_TS)
    assert m, f"api.ts에 interface {name}이 없습니다"
    depth, i = 1, m.end()
    while depth:
        ch = API_TS[i]
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
    return API_TS[m.end():i - 1]


# (pydantic 모델, TS interface 이름). 화면에서 쓰지 않는 저장 전용 모델(RosterFile 등)은 뺀다.
MODELS: list[tuple[type[BaseModel], str]] = [
    (c.Attendee, "Attendee"), (c.RosterSource, "RosterSource"), (c.RosterView, "RosterView"),
    (c.RosterSave, "RosterSave"), (c.ColumnMapping, "ColumnMapping"), (c.HeaderColumn, "HeaderColumn"),
    (c.MergePlan, "MergePlan"), (c.RosterImportPreview, "RosterImportPreview"),
    (c.RosterImportCommit, "RosterImportCommit"), (c.CheckinRequest, "CheckinRequest"),
    (c.NameplateInputs, "NameplateInputs"), (c.SigninEvidence, "SigninEvidence"), (c.SigninInputs, "SigninInputs"),
    (c.PrintRequest, "PrintRequest"), (c.PrintView, "PrintView"),
    (c.SeatTable, "SeatTable"), (c.Seat, "Seat"), (c.SeatingPlan, "SeatingPlan"),
    (c.SeatingConfirmView, "SeatingConfirmView"), (SeatingConfirmRequest, "SeatingConfirmRequest"),
    (SeatingTemplateRequest, "SeatingTemplateRequest"),
    (c.ParkingTarget, "ParkingTarget"), (c.ParkingTargets, "ParkingTargets"), (c.ParkingRunRequest, "ParkingRunRequest"),
    (c.ParkingRunSummary, "ParkingRunSummary"), (c.ParkingView, "ParkingView"), (c.ParkingCheck, "ParkingCheck"),
    (c.ParkingAccount, "ParkingAccount"),
    (c.NoticeAudience, "NoticeAudience"), (c.NoticeInputs, "NoticeInputs"), (c.RecipientsQuery, "RecipientsQuery"),
    (c.RecipientsView, "RecipientsView"), (nm.NoticeText, "NoticeText"), (nm.AudienceStatus, "AudienceStatus"),
    (nm.NoticeExportSummary, "NoticeExportSummary"), (nm.NoticeView, "NoticeView"),
    (nm.NoticeExportRequest, "NoticeExportRequest"), (nm.NoticeExportResult, "NoticeExportResult"),
    (c.PrivacyItem, "PrivacyItem"), (c.RetainedItem, "RetainedItem"), (c.PrivacyState, "PrivacyState"),
    (c.PrivacyView, "PrivacyView"), (c.PurgeRequest, "PurgeRequest"), (c.DeletionRecord, "DeletionRecord"),
    (SettledRequest, "SettledRequest"), (RetainedDate, "RetainedDate"),
    (c.ModuleView, "ModuleView"), (c.JobView, "JobView"),
]


@pytest.mark.parametrize("model,ts_name", MODELS, ids=[t for _, t in MODELS])
def test_ts_interface_has_every_contract_field(model, ts_name):
    body = ts_interface(ts_name)
    missing = [f for f in model.model_fields if not re.search(rf"^\s*{f}\??:", body, re.M)]
    assert not missing, f"{ts_name}에 빠진 필드: {missing}"


@pytest.mark.parametrize("literal,ts_list", [
    (c.FindingKind, "FindingKind"), (c.JobState, "JOB_STATES"), (c.JobKind, "JobKind"), (ModuleScreen, "ModuleScreen"),
    (c.AttendeeCategory, "ATTENDEE_CATEGORIES"), (c.Attendance, "ATTENDANCES"), (c.Consent, "CONSENTS"),
    (c.ConsentPurpose, "CONSENT_PURPOSES"), (c.IntroGroup, "INTRO_GROUPS"), (c.PlateText, "PLATE_TEXTS"),
    (c.RosterField, "ROSTER_FIELDS"), (c.NameplateLayout, "NAMEPLATE_LAYOUTS"), (c.SeatingKind, "SEATING_KINDS"),
    (c.ParkingStatus, "PARKING_STATUSES"),
])
def test_ts_lists_every_literal_value(literal, ts_list):
    m = re.search(rf"(?:export type {ts_list}\s*=|export const {ts_list}\s*=)([\s\S]*?)(?:\n\n|\nexport )", API_TS)
    assert m, f"api.ts에 {ts_list}가 없습니다"
    missing = [v for v in get_args(literal) if f"'{v}'" not in m.group(1)]
    assert not missing, f"{ts_list}에 빠진 값: {missing}"


def test_status_and_label_tables_cover_literals():
    """표시 이름 표(Record<…, string>)가 모든 값을 덮는다 — tsc도 잡지만 계약이 늘 때 여기서 먼저 알린다."""
    for literal, table in [(c.ParkingStatus, "PARKING_STATUS_LABELS"), (c.SeatingKind, "SEATING_KIND_LABELS"),
                           (c.NameplateLayout, "NAMEPLATE_LAYOUT_LABELS"), (c.RosterField, "ROSTER_FIELD_LABELS")]:
        body = API_TS[API_TS.index(f"export const {table}"):]
        body = body[:body.index("\n}\n")]
        for v in get_args(literal):
            assert re.search(rf"^\s*'?{re.escape(v)}'?:", body, re.M), (table, v)
    assert "running:" in API_TS[API_TS.index("JOB_STATE_LABELS"):][:800]


# 3단계 호출 함수 → (메서드, 백엔드 라우트). 함수가 api.ts에 있고 라우트가 앱에 있어야 한다.
CALLS = {
    "getRoster": ("GET", "/api/events/{event_id}/roster"),
    "saveRoster": ("PUT", "/api/events/{event_id}/roster"),
    "uploadRoster": ("POST", "/api/events/{event_id}/roster/imports"),
    "previewRosterImport": ("POST", "/api/events/{event_id}/roster/imports/{import_id}/preview"),
    "commitRosterImport": ("POST", "/api/events/{event_id}/roster/imports/{import_id}/commit"),
    "cancelRosterImport": ("DELETE", "/api/events/{event_id}/roster/imports/{import_id}"),
    "rosterToScenario": ("POST", "/api/events/{event_id}/roster/to-scenario"),
    "rosterCheckin": ("POST", "/api/events/{event_id}/roster/checkin"),
    "getPrintInputs": ("GET", "/api/events/{event_id}/print/{module_id}/inputs"),
    "savePrintInputs": ("PUT", "/api/events/{event_id}/print/{module_id}/inputs"),
    "startPrint": ("POST", "/api/events/{event_id}/print/{module_id}"),
    "getPrint": ("GET", "/api/events/{event_id}/print/{module_id}"),
    "printFileUrl": ("GET", "/api/events/{event_id}/print/{module_id}/files/{name}"),
    "postSigninEvidence": ("POST", "/api/events/{event_id}/print/signin_paper/evidence"),
    "getSeating": ("GET", "/api/events/{event_id}/seating"),
    "saveSeating": ("PUT", "/api/events/{event_id}/seating"),
    "seatingTemplate": ("POST", "/api/events/{event_id}/seating/template"),
    "suggestSeating": ("POST", "/api/events/{event_id}/seating/suggest"),
    "confirmSeating": ("POST", "/api/events/{event_id}/seating/confirm"),
    "seatingSvgUrl": ("GET", "/api/events/{event_id}/seating/svg"),
    "getSeatingFindings": ("GET", "/api/events/{event_id}/seating/findings"),
    "startSeatingPrint": ("POST", "/api/events/{event_id}/print/{module_id}"),   # 화면 B가 더함
    "parkingCheck": ("GET", "/api/parking/check"),
    "saveParkingAccount": ("PUT", "/api/parking/account"),
    "deleteParkingAccount": ("DELETE", "/api/parking/account"),
    "startParkingSession": ("POST", "/api/parking/session"),
    "deleteParkingSession": ("DELETE", "/api/parking/session"),
    "getParking": ("GET", "/api/events/{event_id}/parking"),
    "saveParkingTargets": ("PUT", "/api/events/{event_id}/parking/targets"),
    "proposeParkingTargets": ("POST", "/api/events/{event_id}/parking/targets/from-roster"),
    "startParkingRun": ("POST", "/api/events/{event_id}/parking/runs"),
    "getNotice": ("GET", "/api/events/{event_id}/notice"),
    "noticeRecipients": ("POST", "/api/events/{event_id}/notice/recipients"),
    "exportNotice": ("POST", "/api/events/{event_id}/notice/export"),
    "noticeFileUrl": ("GET", "/api/events/{event_id}/notice/files/{name}"),
    "saveNoticeInputs": ("PUT", "/api/events/{event_id}/docs/{module_id}/inputs"),
    "getPrivacy": ("GET", "/api/events/{event_id}/privacy"),
    "getPrivacyAlerts": ("GET", "/api/events/{event_id}/privacy/alerts"),
    "markSettled": ("POST", "/api/events/{event_id}/privacy/settled"),
    "purgePrivacy": ("POST", "/api/events/{event_id}/privacy/purge"),
    "setRetainedDate": ("PUT", "/api/events/{event_id}/privacy/retained"),
}


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _app_routes(tmp_path) -> set[tuple[str, str]]:
    app = create_app(config_dir=tmp_path, token="t", port=8765, frontend_dist=tmp_path / "no-dist")
    out = set()
    # FastAPI 0.16x는 include_router한 라우터를 묶음(_IncludedRouter) 하나로 둔다 — 안의 경로를 펼친다
    for r in app.router.routes:
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            for m in getattr(x, "methods", None) or ():
                out.add((m, _norm(x.path)))
    return out


def test_every_stage3_call_hits_a_real_route(tmp_path):
    routes = _app_routes(tmp_path)
    for fn, (method, path) in CALLS.items():
        assert re.search(rf"\b{fn}\b\s*[:(=]", API_TS) or f"function {fn}(" in API_TS, f"api.ts에 {fn}이 없습니다"
        assert (method, _norm(path)) in routes, f"{fn}: {method} {path} 라우트가 앱에 없습니다"


def test_stage3_calls_use_the_declared_method():
    """api 객체 안 함수는 request('메서드', …)로 부른다 — 표의 메서드와 같아야 한다(URL 도우미는 GET)."""
    for fn, (method, _) in CALLS.items():
        if fn.endswith("Url"):
            continue
        m = re.search(rf"^\s*{fn}: [\s\S]*?(?=^\s*(?://|\w+: |\}}))", API_TS, re.M)
        assert m, fn
        assert f"'{method}'" in m.group(0), f"{fn}은 {method}로 불러야 합니다"


def test_personal_lists_are_sent_in_body_not_url():
    """받는 사람 고르기·명단 저장은 본문으로(개인정보를 URL에 넣지 않음, 7-2)."""
    for fn in ("noticeRecipients", "saveRoster", "rosterCheckin", "saveParkingTargets"):
        m = re.search(rf"^\s*{fn}: [\s\S]*?\n(?=\s*(?://|\w+: ))", API_TS, re.M)
        assert m and "?" not in m.group(0).split("request")[1].split(",")[1], fn


STAGE3_ROUTES = ["/events/:id/roster", "/events/:id/print/:module", "/events/:id/seating", "/events/:id/parking",
                 "/events/:id/notice", "/events/:id/privacy", "/settings/parking"]


def test_app_declares_stage3_routes_before_fallback():
    fallback = APP_TSX.index('path="*" element={<Navigate to="/" replace />}')
    for r in STAGE3_ROUTES:
        i = APP_TSX.find(f'path="{r}"')
        assert i != -1, f"App.tsx에 {r} 라우트가 없습니다"
        assert i < fallback, r


def test_stage3_page_files_exist():
    for name in ("RosterPage", "PrivacyPage", "PrintPage", "SeatingPage", "ParkingPage", "NoticePage",
                 "ParkingSettingsPage", "ModuleCard", "common"):
        assert (FRONT / "pages" / "stage3" / f"{name}.tsx").is_file(), name


def test_module_screen_path_covers_every_screen():
    """moduleScreenPath가 ModuleScreen 값마다 App.tsx 라우트로 가는 경로를 만든다. 안내(message)는 /notice."""
    body = API_TS[API_TS.index("export function moduleScreenPath"):]
    body = body[:body.index("\n}\n")]
    for screen in get_args(ModuleScreen):
        assert f"case '{screen}'" in body, screen
    assert "doc_kind === 'message'" in body and "/notice" in body
    for seg in ("/roster", "/print/", "/seating", "/parking", "/docs/"):
        assert seg in body


def test_registry_screens_have_frontend_routes():
    """등록부의 3단계 모듈 screen이 모두 프런트 라우트로 이어진다."""
    from app.modules.registry import all_modules
    routes = {"roster": "/events/:id/roster", "print": "/events/:id/print/:module", "seating": "/events/:id/seating",
              "parking": "/events/:id/parking", "doc": "/events/:id/docs/:module"}
    for m in all_modules():
        if m.stage == 3 and m.screen:
            target = "/events/:id/notice" if m.doc_kind == "message" else routes[m.screen]
            assert f'path="{target}"' in APP_TSX, (m.id, target)
