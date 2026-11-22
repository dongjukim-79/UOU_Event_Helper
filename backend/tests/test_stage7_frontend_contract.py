"""7단계 프런트 API 층(frontend/src/api.ts·App.tsx·pages/stage7/)이 백엔드 계약·경로와 어긋나지 않는지 본다.

프런트에는 시험 도구가 없어(빌드만) 3~6단계 test_stage*_frontend_contract.py처럼 원본 글을 읽어 대조한다.
- 계약·응답·요청 모델의 필드 이름이 같은 이름의 TS interface 안에 모두 있는가
- Literal 값(프로필·part·사진 칸·회고 영역·칸·사실 카드·이어받기 선택·요청 종류·상태)과 상수가 TS에 모두 있는가
- api.ts의 7단계 호출 함수가 쓰는 (메서드, 경로)가 실제 앱 라우트에 있는가, 오류 코드가 백엔드에 실재하는가
- App.tsx: /requests·/requests/admin·/events/:id/retro 라우트, scope 'app' 상단 메뉴, 행사 화면의 회고 카드·지난 회고 카드
- 보안 규칙(4장)의 화면 쪽: 원문은 글자로만(S18 — dangerouslySetInnerHTML 없음), 요청 받는 곳 코드·제출 토큰·관리 열쇠를
  브라우저 저장소·console·주소에 두지 않음, 일반 비밀값 경로(putSecret)로 frsubmit·frinbox를 넣지 않음, gh를 실행하지 않음(S13)
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest
from pydantic import BaseModel

from app import contracts as c
from app.feedback import admin_api, colleague, inbox, issue, organize, precheck, textcheck
from app.feedback import api as fr_api
from app.feedback import report as fr_report
from app.main import create_app
from app.modules import registry
from app.pipeline import api as pipeline_api
from app.report import api as report_api
from app.report import photos as report_photos
from app.retro import api as retro_api
from app.retro import carry

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
APP_TSX = (FRONT / "App.tsx").read_text(encoding="utf-8")
STAGE7 = FRONT / "pages" / "stage7"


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


def _missing(model: type[BaseModel], body: str) -> list[str]:
    names = {f.alias or n for n, f in model.model_fields.items()} if model is c.RetroExport else set(model.model_fields)
    return sorted(f for f in names if not re.search(rf"^\s*{f}\??:", body, re.M))


def _code(text: str) -> str:
    """주석(설명 글)을 뺀 코드만."""
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", text)


def _stage7_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(STAGE7.glob("*.ts*"))}


# (pydantic 모델, TS interface 이름)
MODELS: list[tuple[type[BaseModel], str]] = [
    # 결과보고
    (c.ReportTarget, "ReportTarget"), (c.ReportChange, "ReportChange"), (c.ReportPhoto, "ReportPhoto"),
    (c.ReportInputs, "ReportInputs"), (c.SurveyQuestionRank, "SurveyQuestionRank"),
    (c.SurveyArtifactSummary, "SurveyArtifactSummary"), (c.RetroArtifactSummary, "RetroArtifactSummary"),
    (c.FactAttendance, "FactAttendance"), (c.FactSpend, "FactSpend"), (c.ReportFacts, "ReportFacts"),
    (c.ReportSnapshot, "ReportSnapshot"), (report_api.ChangeRow, "ReportChangeRow"),
    (report_api.FactsView, "ReportFactsView"), (report_api.PhotosView, "ReportPhotosView"),
    (report_api.FromReceipt, "ReportFromReceiptRequest"), (report_api.SnapshotView, "ReportSnapshotView"),
    # 회고
    (c.RetroDetail, "RetroDetail"), (c.RetroItem, "RetroItem"), (c.RetroFactLine, "RetroFactLine"),
    (c.RetroSuggestion, "RetroSuggestion"), (c.RetroRecord, "RetroRecord"), (c.RetroSave, "RetroSave"),
    (c.CarryState, "CarryState"), (c.CarryFile, "CarryFile"), (retro_api.RetroView, "RetroView"),
    (retro_api.PastedSave, "RetroPastedSave"), (retro_api.PastedView, "RetroPastedView"),
    (retro_api.FinalizeRequest, "RetroFinalizeRequest"), (retro_api.TaskRequest, "CarryTaskRequest"),
    (retro_api.SuggestStatus, "RetroSuggestStatus"), (carry.Candidate, "RetroCandidate"),
    (carry.CarryItemView, "CarryItemView"), (carry.VenueNoteView, "VenueNoteView"), (carry.CarryView, "CarryView"),
    (carry.OffsetSuggestion, "OffsetSuggestion"), (carry.OffsetView, "OffsetView"),
    # 기능 요청(동료)
    (c.FRContext, "FRContext"), (c.SentRequest, "SentRequest"), (c.FeatureRequestSettings, "FeatureRequestSettings"),
    (colleague.ConnectionView, "FRConnectionView"), (fr_api.ModuleOption, "FRModuleOption"),
    (fr_api.RequestsView, "RequestsView"), (fr_api.ConnectionBody, "FRConnectionBody"), (precheck.DraftIn, "FRDraftIn"),
    (textcheck.Hit, "FRHit"), (precheck.CheckView, "FRCheckView"), (colleague.SubmitResult, "FRSubmitResult"),
    (colleague.FileExport, "FRFileExport"),
    (organize.Organized, "FROrganized"), (organize.OrganizeResult, "FROrganizeResult"),
    (fr_api.OrganizeBody, "FROrganizeRequest"),
    # 요청함(관리자)
    (admin_api.AdminCheck, "InboxAdminCheck"), (admin_api.ScriptView, "InboxScriptView"),
    (admin_api.NewKeyBody, "InboxNewKeyRequest"), (admin_api.NewKeyView, "InboxNewKeyView"),
    (admin_api.ImportKeyBody, "InboxImportKeyRequest"), (admin_api.ImportKeyView, "InboxImportKeyView"),
    (admin_api.AdminSettingsBody, "InboxAdminSettingsBody"), (admin_api.ColleagueView, "ColleagueView"),
    (admin_api.NewColleagueBody, "NewColleagueRequest"), (admin_api.NewColleagueView, "NewColleagueView"),
    (inbox.PullResult, "InboxPullResult"), (admin_api.ImportFileBody, "InboxImportFileRequest"),
    (inbox.ImportResult, "InboxImportResult"), (admin_api.AnalyzeBody, "InboxAnalyzeRequest"),
    (fr_report.ReportHead, "InboxReportHead"), (fr_report.ItemRow, "InboxItemRow"), (fr_report.GroupRow, "InboxGroupRow"),
    (fr_report.WarnRow, "InboxWarnRow"), (fr_report.StageRow, "InboxStageRow"), (fr_report.ReportView, "InboxReportView"),
    (c.FRInboxRecord, "FRInboxRecord"), (admin_api.ItemPatch, "InboxItemPatch"), (admin_api.ItemSaved, "InboxItemSaved"),
    (admin_api.PushResult, "InboxPushResult"), (admin_api.GroupPatch, "InboxGroupPatch"),
    (issue.IssueDraft, "IssueDraft"), (admin_api.DraftEdit, "IssueDraftEdit"), (issue.SavedFiles, "IssueSavedFiles"),
    # 문서 기계의 7단계 칸
    (pipeline_api.RefillRequest, "RefillRequest"), (c.ExportRequest, "ExportRequest"), (c.GenerateRequest, "GenerateRequest"),
]


@pytest.mark.parametrize("model,ts_name", MODELS, ids=[f"{m.__name__}-{t}" for m, t in MODELS])
def test_ts_interface_has_every_contract_field(model, ts_name):
    missing = _missing(model, ts_interface(ts_name))
    assert not missing, f"{ts_name}에 빠진 필드: {missing}"


def test_refill_view_and_settings_have_stage7_fields():
    assert re.search(r"^\s*cleared_artifacts\?: string\[\]", ts_interface("RefillView"), re.M)
    assert "cleared_artifacts" in pipeline_api.RefillView.model_fields
    body = ts_interface("Settings")
    for f in ("feature_requests", "preview_modules", "retro_library_paths"):
        assert f in c.Settings.model_fields and re.search(rf"^\s*{f}\??:", body, re.M), f
    view = ts_interface("ModuleView")
    assert re.search(r"^\s*scope\?: 'event' \| 'app'", view, re.M) and re.search(r"^\s*preview\?: boolean", view, re.M)
    assert set(get_args(c.ModuleView.model_fields["scope"].annotation)) == {"event", "app"}
    assert "'summary'" in re.search(r"export type DocPart = ([^\n]+)", API_TS).group(1)
    for k in ("retro", "feedback"):
        assert f"'{k}'" in API_TS[API_TS.index("export type JobKind"):][:400], k
    assert "'retro'" in re.search(r"export type ModuleScreen = ([^\n]+)", API_TS).group(1)


def _literal(annotation) -> tuple:
    """`Literal[...] | None`의 Literal 값."""
    return get_args(next(a for a in get_args(annotation) if a is not type(None)))


def _ts_list(name: str) -> str:
    m = re.search(rf"(?:export type {name}\s*=|export const {name}(?::[^=]+)?\s*=)([\s\S]*?)(?:\n\n|\nexport )", API_TS)
    assert m, f"api.ts에 {name}가 없습니다"
    return m.group(1)


@pytest.mark.parametrize("values,ts_list", [
    (get_args(c.ReportProfile), "REPORT_PROFILES"), (get_args(c.ReportPart), "REPORT_PARTS"),
    (get_args(c.ReportPhotoSlot), "REPORT_PHOTO_SLOTS"), (get_args(c.RetroArea), "RETRO_AREAS"),
    (get_args(c.RetroSection), "RETRO_SECTIONS"),
    (get_args(c.RetroFactLine.model_fields["card"].annotation), "RETRO_FACT_CARDS"),
    (_literal(c.CarryState.model_fields["state"].annotation), "CARRY_CHOICES"),
    (get_args(c.FRKind), "FR_KINDS"), (get_args(c.FRStatus), "FR_STATUSES"),
    (get_args(c.ReportChange.model_fields["field"].annotation), "ReportChangeField"),
    (get_args(c.ReportRetroState), "ReportRetroState"),
    (_literal(c.FRGroup.model_fields["decision"].annotation), "INBOX_GROUP_DECISIONS"),
])
def test_ts_lists_every_value(values, ts_list):
    body = _ts_list(ts_list)
    missing = [v for v in values if f"'{v}'" not in body]
    assert values and not missing, f"{ts_list}에 빠진 값: {missing}"


def test_label_tables_cover_values():
    for values, table in [
        (get_args(c.RetroSection), "RETRO_SECTION_LABELS"), (get_args(c.FRKind), "FR_KIND_LABELS"),
        (get_args(c.ReportPart), "REPORT_PART_LABELS"),
        (get_args(c.RetroFactLine.model_fields["card"].annotation), "RETRO_FACT_CARD_LABELS"),
    ]:
        body = API_TS[API_TS.index(f"export const {table}"):]
        body = body[:body.index("}\n")]
        for v in values:
            assert re.search(rf"(?:^|[{{,]\s*)'?{re.escape(v)}'?:", body, re.M), (table, v)


def test_constants_match_backend():
    def ts_values(name: str) -> list[str]:
        return re.findall(r"'([^']+)'", _ts_list(name))

    assert set(ts_values("FR_FINAL_STATUSES")) == set(c.FR_FINAL_STATUSES)
    assert set(ts_values("FR_CLOSED_STATUSES")) == set(c.FR_CLOSED_STATUSES)
    assert set(ts_values("REPORT_ROSTER_SUGGEST")) == set(c.PROFILE_ROSTER_SUGGEST)
    body = API_TS[API_TS.index("export const REPORT_PROFILE_PARTS"):]
    body = body[:body.index("\n}\n")]
    for profile, parts in c.PROFILE_PARTS.items():
        m = re.search(rf"^\s*'?{re.escape(profile)}'?: \[([^\]]*)\]", body, re.M)
        assert m and re.findall(r"'(\w+)'", m.group(1)) == parts, profile
    assert "REPORT_PHOTO_MAX_BYTES = 10 * 1024 * 1024" in API_TS and report_photos.MAX_BYTES == 10 * 1024 * 1024
    assert f"REPORT_PHOTO_LONG_SIDE = {report_photos.MAX_SIDE}\n" in API_TS
    assert f"FR_TEXT_MAX = {c.FeatureRequestDraft.model_fields['text'].metadata[0].max_length}\n" in API_TS
    assert re.findall(r"'(\w+)'", _ts_list("REPORT_AI_PARTS")) == list(_literal(c.GenerateRequest.model_fields["part"].annotation))
    assert c.FR_LABEL_RE.pattern in API_TS.replace("\\/", "/")
    assert c.RETRO_ID_RE.pattern in API_TS
    # 사진 올리기 칸 이름이 서버 읽기와 같다
    form = API_TS[API_TS.index("function reportPhotoForm("):]
    form = form[:form.index("\n}\n")]
    for key in ("file", "slot", "identifiable", "taken_on"):
        assert f"fd.append('{key}'" in form, key
    src = Path(report_api.__file__).read_text(encoding="utf-8")
    for key in ("file", "slot", "identifiable", "taken_on"):
        assert f'form.get("{key}")' in src, key
    assert "'photo.jpg'" in form   # 원래 파일 이름을 보내지 않는다


# 7단계 호출 함수 → (메서드, 백엔드 라우트). 함수가 api.ts에 있고 라우트가 앱에 있어야 한다.
E = "/api/events/{event_id}"
A = "/api/requests/admin"
CALLS = {
    # 결과보고
    "getReportFacts": ("GET", f"{E}/report/facts"),
    "reportRetroFinalize": ("POST", f"{E}/report/retro-finalize"),
    "getReportPhotos": ("GET", f"{E}/report/photos"),
    "uploadReportPhoto": ("POST", f"{E}/report/photos"),
    "reportPhotoFromReceipt": ("POST", f"{E}/report/photos/from-receipts"),
    "deleteReportPhoto": ("DELETE", f"{E}/report/photos/{{pid}}"),
    "finalizeReport": ("POST", f"{E}/report/finalize"),
    "getReportSnapshot": ("GET", f"{E}/report/snapshot"),
    "saveReportInputs": ("PUT", f"{E}/docs/{{module}}/inputs"),
    "generateReport": ("POST", f"{E}/docs/{{module}}/generate"),
    "refillReport": ("POST", f"{E}/docs/{{module}}/refill"),
    "exportReport": ("POST", f"{E}/docs/{{module}}/export"),
    # 회고
    "getRetro": ("GET", f"{E}/retro"),
    "saveRetro": ("PUT", f"{E}/retro"),
    "saveRetroPasted": ("PUT", f"{E}/retro/pasted"),
    "startRetroSuggest": ("POST", f"{E}/retro/suggest"),
    "getRetroSuggest": ("GET", f"{E}/retro/suggest/{{job_id}}"),
    "finalizeRetro": ("POST", f"{E}/retro/finalize"),
    "getRetroPrevious": ("GET", f"{E}/retro/previous"),
    "importRetroLibrary": ("POST", "/api/retro-library/import"),
    "getRetroCarry": ("GET", f"{E}/retro/carry"),
    "saveRetroCarry": ("PUT", f"{E}/retro/carry"),
    "makeRetroCarryTask": ("POST", f"{E}/retro/carry/{{item_id}}/task"),
    "getRetroOffsetSuggestions": ("GET", f"{E}/retro/offset-suggestions"),
    "patchTask": ("PATCH", f"{E}/schedule/{{key}}"),
    # 기능 요청
    "getRequests": ("GET", "/api/requests"),
    "checkRequest": ("POST", "/api/requests/check"),
    "submitRequest": ("POST", "/api/requests"),
    "exportRequestFile": ("POST", "/api/requests/export-file"),
    "connectRequests": ("PUT", "/api/requests/connection"),
    "disconnectRequests": ("PUT", "/api/requests/connection"),
    # 요청함
    "inboxCheck": ("GET", f"{A}/check"),
    "getInboxScript": ("GET", f"{A}/script"),
    "createInboxKey": ("POST", f"{A}/key"),
    "importInboxKey": ("POST", f"{A}/key/import"),
    "putInboxSettings": ("PUT", f"{A}/settings"),
    "listColleagues": ("GET", f"{A}/colleagues"),
    "addColleague": ("POST", f"{A}/colleagues"),
    "revokeColleague": ("DELETE", f"{A}/colleagues/{{label}}"),
    "pullInbox": ("POST", f"{A}/pull"),
    "importInboxFile": ("POST", f"{A}/import-file"),
    "analyzeInbox": ("POST", f"{A}/analyze"),
    "getInboxReport": ("GET", f"{A}/report"),
    "patchInboxItem": ("PATCH", f"{A}/items/{{fr_id}}"),
    "pushInboxStatus": ("POST", f"{A}/push-status"),
    "patchInboxGroup": ("PATCH", f"{A}/groups/{{gid}}"),
    "getItemIssueDraft": ("GET", f"{A}/items/{{fr_id}}/issue-draft"),
    "getGroupIssueDraft": ("GET", f"{A}/groups/{{gid}}/issue-draft"),
    "checkIssueDraft": ("POST", f"{A}/issue-draft/{{did}}/check"),
    "saveIssueDraftFiles": ("POST", f"{A}/issue-draft/{{did}}/save-files"),
    "importInboxBox": ("POST", f"{A}/box-import"),
    "getJob": ("GET", "/api/jobs/{job_id}"),
    "cancelJob": ("DELETE", "/api/jobs/{job_id}"),
}

URL_ROUTES = {
    "reportPhotoUrl": f"{E}/report/photos/{{pid}}",
    "reportSnapshotCsvUrl": f"{E}/report/snapshot.csv",
    "retroExportUrl": f"{E}/retro/export",
    "inboxBoxExportUrl": f"{A}/box-export",
}


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


@pytest.fixture(scope="module")
def routes(tmp_path_factory) -> set[tuple[str, str]]:
    tmp = tmp_path_factory.mktemp("s7front")
    app = create_app(config_dir=tmp, token="t", port=8765, frontend_dist=tmp / "no-dist")
    out = set()
    for r in app.router.routes:
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            for m in getattr(x, "methods", None) or ():
                out.add((m, _norm(x.path)))
    return out


def test_every_stage7_call_hits_a_real_route(routes):
    for fn, (method, path) in CALLS.items():
        assert re.search(rf"^\s*{fn}: ", API_TS, re.M), f"api.ts에 {fn}이 없습니다"
        assert (method, _norm(path)) in routes, f"{fn}: {method} {path} 라우트가 앱에 없습니다"


def test_stage7_calls_use_the_declared_method():
    for fn, (method, _) in CALLS.items():
        m = re.search(rf"^\s*{fn}: [\s\S]*?(?=^\s*(?://|\w+: |\}}))", API_TS, re.M)
        assert m, fn
        assert f"'{method}'" in m.group(0), f"{fn}은 {method}로 불러야 합니다"


def test_report_doc_calls_use_report_module_and_part():
    for fn in ("saveReportInputs", "generateReport", "refillReport", "exportReport"):
        m = re.search(rf"^\s*{fn}: [\s\S]*?(?=^\s*(?://|\w+: |\}}))", API_TS, re.M)
        assert "docPath(id, 'report')" in m.group(0), fn
    gen = re.search(r"^\s*generateReport: [^\n]*\n[^\n]*", API_TS, re.M).group(0)
    assert "part }" in gen and "satisfies GenerateRequest" in gen
    exp = re.search(r"^\s*exportReport: [^\n]*\n[^\n]*", API_TS, re.M).group(0)
    assert "confirmed }" in exp
    assert "'identifiable_photos'" in _ts_list("ExportConfirm")


def test_url_helpers_hit_real_routes(routes):
    for fn, path in URL_ROUTES.items():
        assert ("GET", _norm(path)) in routes, path
        assert f"export function {fn}(" in API_TS, fn


def test_ts_error_codes_match_backend():
    """화면이 가려 읽는 오류 코드가 백엔드에 실제로 있다. 검사·게이트 위치는 본문(check·hits)으로 온다."""
    codes = re.findall(r"'([a-z_]+)'", _ts_list("STAGE7_ERROR_CODES"))
    assert len(codes) >= 15
    roots = [Path(m.__file__).parent for m in (fr_api, retro_api, report_api, pipeline_api)]
    src = "".join(p.read_text(encoding="utf-8") for r in roots for p in r.rglob("*.py"))
    src += Path(fr_api.__file__).parents[1].joinpath("attendee", "gas_client.py").read_text(encoding="utf-8")
    from app.feedback import gas as frgas
    profiles = [frgas.COLLEAGUE_PROFILE, frgas.ADMIN_PROFILE]
    derived = {p.prefix for p in profiles} | {f"{p.prefix}_key" for p in profiles}
    derived |= {f"{p.prefix}_{suffix}" for p in profiles for suffix, _ in p.server_errors.values()}
    for code in codes:
        assert code in derived or f'"{code}"' in src, code
    fa = Path(admin_api.__file__).read_text(encoding="utf-8")
    assert '"hits": [h.model_dump(mode="json") for h in hits]' in fa
    assert '"check": e.view.model_dump(mode="json")' in Path(fr_api.__file__).read_text(encoding="utf-8")
    fn = API_TS[API_TS.index("function errorFromBody("):]
    fn = fn[:fn.index("\n}\n")]
    assert "findings, body)" in fn
    for helper in ("precheckOf", "gateHitsOf", "isInboxKeyMissing"):
        assert f"export function {helper}(" in API_TS, helper


# ---- 라우트·화면 --------------------------------------------------------------------------

def test_app_declares_stage7_routes_before_fallback():
    fallback = APP_TSX.index('path="*" element={<Navigate to="/" replace />}')
    for route in ('path="/events/:id/retro"', 'path="/requests"', 'path="/requests/admin"'):
        i = APP_TSX.find(route)
        assert i != -1 and i < fallback, route
    for imp in ("RequestsPage", "InboxPage", "RetroPage"):
        assert f"import {imp} from './pages/stage7/{imp}'" in APP_TSX, imp
    assert "|retro))?$/" in APP_TSX   # 회고 화면도 '행사 목록' 메뉴를 밝힌다
    assert 'export const REQUESTS_SCREEN_PATH = \'/requests\'' in API_TS
    assert "export const INBOX_SCREEN_PATH = '/requests/admin'" in API_TS


def test_top_menu_follows_app_scope_modules():
    """기능 요청·요청함은 scope 'app' — 단계 공개와 따로 열리고 상단 메뉴로 연다(질문 6-1). 요청함은 스위치·열쇠 판정 뒤."""
    for mid in ("feature_request", "feature_inbox"):
        m = registry.get(mid)
        assert m.scope == "app" and m.stage == 7
        assert f"'{mid}'" in API_TS
    assert "{requestsOpen && (" in APP_TSX and "<NavLink to={REQUESTS_SCREEN_PATH} end>" in APP_TSX
    assert "{inboxMenu && <NavLink to={INBOX_SCREEN_PATH}>요청함</NavLink>}" in APP_TSX
    assert "const inboxMenu = inboxOpen && showInboxMenu(" in APP_TSX
    fn = API_TS[API_TS.index("export function appModuleOpen("):]
    assert "(m.scope ?? 'event') === 'app' && m.implemented" in fn[:fn.index("\n}\n")]
    fn = API_TS[API_TS.index("export function showInboxMenu("):]
    assert "!!fr?.show_admin || keySaved === true" in fn[:fn.index("\n}\n")]
    # 행사 화면·행사 만들기 화면은 앱 전역 모듈을 뺀다
    for page in ("EventPage.tsx", "EventFormPage.tsx"):
        assert "setModules(eventModules(ms))" in (FRONT / "pages" / page).read_text(encoding="utf-8"), page


def test_registry_stage7_modules_route_to_screens():
    report = registry.get("report")
    retro = registry.get("retro")
    assert report.doc_kind == "report" and report.screen in (None, "doc")
    assert retro.screen == "retro"
    body = API_TS[API_TS.index("export function moduleScreenPath"):]
    body = body[:body.index("\n}\n")]
    assert "case 'retro'" in body and "return `${ev}/retro`" in body
    doc = (FRONT / "pages" / "DocPage.tsx").read_text(encoding="utf-8")
    assert "if (module === 'report') return <ReportPage key={id} eventId={id} />" in doc


def test_event_page_has_retro_cards():
    src = (FRONT / "pages" / "EventPage.tsx").read_text(encoding="utf-8")
    assert "import RetroModuleCard from './stage7/RetroModuleCard'" in src
    assert "import PreviousRetroCard from './stage7/PreviousRetroCard'" in src
    i = src.index("m.screen === 'retro' ?")
    assert i < src.index("<Stage3ModuleCard") and i < src.index("<DocModuleCard")
    assert "{retroEnabled && <PreviousRetroCard eventId={id} onScheduleChange={() => void loadSchedule()} />}" in src
    assert "m.id === 'retro' && m.implemented" in src
    card = (STAGE7 / "RetroModuleCard.tsx").read_text(encoding="utf-8")
    # 카드는 보기만 읽는다 — 제안 작업을 내거나 저장하지 않는다
    assert "getRetro(" in card
    for banned in ("startRetroSuggest", "saveRetro", "finalizeRetro", "pasted"):
        assert banned not in _code(card), banned


def test_stage7_page_files_exist():
    for name in ("RequestsPage", "InboxPage", "RetroPage", "RetroModuleCard", "PreviousRetroCard", "ReportPage",
                 "FeatureRequestSettingsCard", "common"):
        assert (STAGE7 / f"{name}.tsx").is_file(), name
    assert (STAGE7 / "stage7.css").is_file() and (STAGE7 / "reportApi.ts").is_file()


def test_common_parts_for_screen_branches():
    src = (STAGE7 / "common.tsx").read_text(encoding="utf-8")
    for name in ("PlainText", "useOnceSecret", "OnceSecretBox", "HitList", "Stage7Error", "useStage7Job",
                 "Stage7JobLine", "Stage7Placeholder", "formatAt"):
        assert re.search(rf"export function {name}\b", src), name
    assert "SECRET_SHOW_MS = 10 * 60 * 1000" in src
    # 결과보고 도우미는 api.ts 호출만 이어 준다(따로 fetch하지 않음 — 세션 오류 풀이가 같게)
    ra = (STAGE7 / "reportApi.ts").read_text(encoding="utf-8")
    assert "fetch(" not in _code(ra) and "api.getReportFacts(id)" in ra


def test_settings_page_has_stage7_cards():
    src = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")
    assert "import { RequestConnectionCard } from './stage7/FeatureRequestSettingsCard'" in src
    assert "{requestsOpen && <RequestConnectionCard" in src
    # 요청함 관리자 설정(주소·이슈 저장소)은 요청함 화면 안으로 옮겼다 — 설정 화면에는 없다
    assert "InboxAdminSettingsCard" not in src and "{inboxOpen && (" not in src
    assert "m.id === 'feature_request' && m.implemented" in src
    # 전용 경로로 저장한 값을 draft에도 넣어 [설정 저장]이 옛 값으로 덮지 않게 한다
    assert "setDraft((old) => (old ? { ...old, feature_requests: fr } : old))" in src
    assert "retro_library_paths" in src and "preview_modules" in src
    card = (STAGE7 / "FeatureRequestSettingsCard.tsx").read_text(encoding="utf-8")
    for call in ("connectRequests", "disconnectRequests", "putInboxSettings", "inboxCheck", "getInboxScript"):
        assert f"api.{call}(" in card, call
    # 코드 입력 칸은 보내자마자 비운다
    assert "setCode('') // 입력 칸에서 바로 지운다" in card
    # 열쇠 만들기·넣기는 설정 화면이 아니라 요청함 화면에서
    assert "createInboxKey" not in card and "importInboxKey" not in card


# ---- 보안 규칙(4장)의 화면 쪽 ----------------------------------------------------------------

def test_raw_text_is_drawn_as_text_only():
    """S18: 요청 원문·AI 요약·회고 글은 글자로만 — HTML 해석·마크다운 렌더러를 쓰지 않는다."""
    for name, text in _stage7_sources().items():
        code = _code(text)
        assert "dangerouslySetInnerHTML" not in code and "innerHTML" not in code, name
        assert "MarkdownView" not in code, name


def test_no_secret_in_browser_storage_console_or_url():
    """요청 받는 곳 코드·제출 토큰·관리 열쇠·붙여 넣은 의견을 브라우저 저장소·console·주소에 두지 않는다."""
    for name, text in _stage7_sources().items():
        code = _code(text)
        assert not re.search(r"localStorage|sessionStorage|indexedDB|console\.|history\.(push|replace)State|"
                             r"useSearchParams|location\.search", code), name
    stage7_api = API_TS[API_TS.index("  // ---- 7단계: 결과보고 (report/api.py)"):API_TS.index("// ---- 3단계 도우미")]
    assert not re.search(r"console\.|localStorage|sessionStorage", _code(stage7_api))
    # 비밀은 본문으로만 — 주소(쿼리)에 code·key·token을 싣지 않는다
    for fn in ("connectRequests", "importInboxKey", "createInboxKey", "addColleague"):
        m = re.search(rf"^\s*{fn}: [^\n]*\n?[^\n]*", API_TS, re.M).group(0)
        assert not re.search(r"\?(code|key|token)=", m), fn
    # 한 번만 보이는 비밀은 부품 상태에만(10분 뒤 지움)
    common = (STAGE7 / "common.tsx").read_text(encoding="utf-8")
    assert "setTimeout(clear, ms)" in common


def test_feature_secrets_never_go_through_generic_secret_route():
    """S9: frsubmit·frinbox는 전용 경로로만 — 일반 PUT /api/secrets로 넣지 않는다(서버도 422)."""
    for name, text in _stage7_sources().items():
        code = _code(text)
        assert not re.search(r"putSecret|deleteSecret|frsubmit:|frinbox:", code), name
    assert not re.search(r"frsubmit:|frinbox:", _code(API_TS))
    # 화면에 오는 연결 보기에는 코드·토큰 원문 칸이 없다
    for ts in ("FRConnectionView", "InboxAdminCheck", "ColleagueView", "FeatureRequestSettings"):
        body = ts_interface(ts)
        assert not re.search(r"^\s*(token|code|key|secret)\??:", body, re.M), ts


def test_app_never_runs_gh():
    """S13: 이슈는 앱이 만들지 않는다 — 초안 파일 저장과 고정 문자열 명령 복사만. 화면이 gh를 실행하거나 GitHub API를 부르지 않는다."""
    for name, text in _stage7_sources().items():
        code = _code(text)
        assert "api.github.com" not in code and "child_process" not in code, name
    assert "api.github.com" not in _code(API_TS)
    # 이슈 초안 경로는 check·save-files·issue-draft(GET)만
    paths = set(re.findall(r"`\$\{INBOX_PATH\}([^`]*)`", API_TS))
    issue_paths = {p for p in paths if "issue" in p}
    assert issue_paths == {"/items/${enc(frId)}/issue-draft", "/groups/${enc(gid)}/issue-draft",
                           "/issue-draft/${enc(did)}/check", "/issue-draft/${enc(did)}/save-files"}, issue_paths


def test_requests_context_route_is_a_template():
    """S17: 상황 정보의 화면 경로는 틀(':id')로 — 행사 id를 보내지 않는다(서버도 다시 틀로 바꾼다)."""
    fn = API_TS[API_TS.index("export function routeTemplate("):]
    fn = fn[:fn.index("\n}\n")]
    assert "'/events/:id'" in fn and ".split('?')[0]" in fn


# ---- 검토 결함 고침(2026-11-18) — 화면 쪽 고정 ---------------------------------------------------------

def _src(name: str) -> str:
    return (STAGE7 / name).read_text(encoding="utf-8")


def test_discarded_rewrite_is_told_apart_from_kept_draft():
    """rejected_rewrite는 채택된 초안 기록에도 참이다 — 화면은 discarded_rewrite(또는 옛 기록 규칙)로 가른다."""
    assert "discarded_rewrite" in c.GenerationRecord.model_fields and "discarded_rewrite" in ts_interface("GenerationRecord")
    src = _src("ReportDocTab.tsx")
    assert "isDiscardedRewrite" in src
    assert "g.kind === 'ai' && !g.rejected_rewrite" not in src and "g.rejected_rewrite ? '재작성본'" not in src
    gen = (Path(__file__).resolve().parents[1] / "app" / "pipeline" / "generate.py").read_text(encoding="utf-8")
    assert gen.count('"discarded_rewrite": True') == 2


def test_previous_route_tracked_on_in_app_navigation():
    """HashRouter의 앱 안 이동은 pushState라 hashchange가 오지 않는다 — App이 위치 바뀜마다 noteRoute를 부른다."""
    assert "export function noteRoute" in _src("requestDraft.ts")
    assert "noteRoute()" in APP_TSX and "[location.pathname]" in APP_TSX


def test_inbox_menu_rechecks_key_after_admin_switch_off():
    assert "if (showAdmin) setInboxKey(null)" in APP_TSX


def test_event_page_previous_retro_card_reloads_schedule():
    ev = (FRONT / "pages" / "EventPage.tsx").read_text(encoding="utf-8")
    assert "<PreviousRetroCard eventId={id} onScheduleChange={() => void loadSchedule()} />" in ev


def test_retro_and_inbox_reattach_running_job():
    assert "running_job" in retro_api.RetroView.model_fields and "running_job" in ts_interface("RetroView")
    assert "running_job" in fr_report.ReportView.model_fields and "running_job" in ts_interface("InboxReportView")
    for name in ("RetroPage.tsx", "InboxReport.tsx"):
        src = _src(name)
        assert "running_job && !job.active) job.start(" in src and "e.code === 'job'" in src, name


def test_settings_preview_list_shows_env_flag_modules_as_open():
    assert "env_flag" in c.ModuleView.model_fields and "env_flag" in ts_interface("ModuleView")
    st = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")
    assert "checked={previewIds.includes(m.id) || !!m.env_flag}" in st and "disabled={!!m.env_flag}" in st


def test_report_facts_tab_has_skip_retro_button_named_in_confirm():
    assert "retro_skip" in c.ReportInputs.model_fields and "retro_skip" in ts_interface("ReportInputs")
    page = _src("ReportPage.tsx")
    assert "회고 없이" in page and "retro_skip: on" in page


def test_file_only_colleague_on_screen():
    assert "file_only" in admin_api.NewColleagueBody.model_fields and "file_only" in ts_interface("NewColleagueRequest")
    assert "file_only: fileOnly" in _src("InboxColleagues.tsx")
