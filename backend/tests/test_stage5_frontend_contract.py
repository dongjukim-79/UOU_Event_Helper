"""5단계 프런트 API 층(frontend/src/api.ts·App.tsx·pages/stage5/)이 백엔드 계약·경로와 어긋나지 않는지 본다.

프런트에는 시험 도구가 없어(빌드만) 3·4단계 test_stage*_frontend_contract.py처럼 원본 글을 읽어 대조한다.
- 계약·응답·요청 모델의 필드 이름이 같은 이름의 TS interface 안에 모두 있는가(PageCommon을 넓힌 입력은 extends로)
- Literal 값(상태·접근 방식·대조 결과·재원 구분·문항 종류·틀·환산 식·출력 형식 등)이 TS 목록에 모두 있는가
- api.ts의 5단계 호출 함수가 쓰는 (메서드, 경로)가 실제 앱 라우트에 있는가
- App.tsx에 /events/:id/pages/:module·/settings/attendee-pages 라우트가 있고, 행사 화면이 screen 'attendee'를 참석자 페이지 카드로 보내는가
- 관리 열쇠 원문은 만들기 응답에서 받은 한 번만 화면 상태에 두고(복사용), 저장소·주소·console에 남기지 않는가(7-2, 9장 프런트)
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest
from pydantic import BaseModel

from app import contracts as c
from app.api import attendee_pages as ap
from app.attendee import api as common_api
from app.attendee import esign, esign_api, pages, recruit, recruit_api, survey, survey_api, tokens
from app.main import create_app

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
APP_TSX = (FRONT / "App.tsx").read_text(encoding="utf-8")
STAGE5 = FRONT / "pages" / "stage5"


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


def _missing(model: type[BaseModel], body: str, only: set[str] | None = None) -> list[str]:
    names = only if only is not None else set(model.model_fields)
    return sorted(f for f in names if not re.search(rf"^\s*{f}\??:", body, re.M))


# (pydantic 모델, TS interface 이름)
MODELS: list[tuple[type[BaseModel], str]] = [
    # 계약(contracts.py 5단계)
    (c.AttendeePageSettings, "AttendeePageSettings"), (c.AckRecord, "AckRecord"), (c.EvidenceAck, "EvidenceAck"),
    (c.WebappCheck, "WebappCheck"), (c.PageWindow, "PageWindow"), (c.PrevToken, "PrevToken"),
    (c.PageCommon, "PageCommon"), (c.RecruitQuestion, "RecruitQuestion"), (c.WaitlistEntry, "WaitlistEntry"),
    (c.WaitlistFile, "WaitlistFile"), (c.EsignEvidence, "EsignEvidence"), (c.MatchChange, "MatchChange"),
    (c.EsignRecord, "EsignRecord"), (c.SurveyQuestion, "SurveyQuestion"), (c.SurveyQuestionStat, "SurveyQuestionStat"),
    (c.GroupStat, "GroupStat"), (c.SurveySummary, "SurveySummary"), (c.AttendeePageView, "AttendeePageView"),
    # 설정 API
    (ap.WebappKeyStatus, "WebappKeyStatus"), (ap.NewKeyBody, "NewKeyRequest"), (ap.NewKeyView, "NewKeyView"),
    (ap.ImportKeyBody, "ImportKeyRequest"), (ap.ImportKeyView, "ImportKeyView"), (ap.ScriptView, "ScriptView"),
    # 공통 페이지 API
    (common_api.InputsView, "AttendeeInputsView"), (common_api.InputsSave, "AttendeeInputsSave"),
    (common_api.StatusBody, "PageStatusRequest"), (common_api.RotateBody, "PageRotateRequest"),
    (common_api.PurgeBody, "PurgeRemoteRequest"), (common_api.PurgeView, "PurgeRemoteView"),
    (common_api.SurveyPullBody, "PagePullRequest"),
    # 모집
    (recruit_api.RecruitSuggestions, "RecruitSuggestions"), (recruit_api.RecruitInputsView, "RecruitInputsView"),
    (recruit_api.InputsSave, "AttendeeInputsSave"), (recruit_api.PurgeBody, "PurgeRemoteRequest"),
    (recruit_api.PurgeView, "PurgeRemoteView"), (recruit_api.PosterQrBody, "PosterQrRequest"),
    (recruit_api.PosterQrView, "PosterQrView"), (recruit_api.PromoteBody, "WaitlistPromoteRequest"),
    (recruit.PullResult, "RecruitPullResult"),
    # 전자서명
    (esign_api.EsignRecordsView, "EsignRecordsView"), (esign_api.MatchUpdate, "EsignMatchUpdate"),
    (esign_api.PullBody, "PagePullRequest"), (esign_api.ExportBody, "EsignExportRequest"),
    (esign_api.EvidenceView, "EsignEvidenceView"), (esign_api.LinksView, "EsignLinksView"),
    (esign.CheckinCandidate, "EsignCheckinCandidate"), (esign.OfflistSignature, "EsignOfflistSignature"),
    # 만족도
    (pages.SurveyPullResult, "SurveyPullResult"), (survey.SurveyImportPreview, "SurveyImportPreview"),
    (survey.SurveyImportMapping, "SurveyImportMapping"), (survey.FileColumn, "FileColumn"),
    (survey.FileQuarantine, "FileQuarantine"), (survey.FreeTextItem, "FreeTextItem"),
    (survey.FreeTextBlock, "FreeTextBlock"), (survey.FreeTextView, "FreeTextView"),
    (survey.SurveyExportResult, "SurveyExportResult"), (survey_api.SummaryRequest, "SurveySummaryRequest"),
    (survey_api.FreeTextRequest, "FreeTextRequest"), (survey_api.ExportRequest, "SurveyExportRequest"),
    # 행사 소개 페이지(docs/event-page-design.md 부록 A — 계약 모델)
    (c.EventPageLink, "EventPageLink"), (c.EventPageDirections, "EventPageDirections"),
    (c.EventPageNotice, "EventPageNotice"), (c.EventPageMeta, "EventPageMeta"), (c.EventPageView, "EventPageView"),
]


@pytest.mark.parametrize("model,ts_name", MODELS, ids=[f"{m.__name__}-{t}" for m, t in MODELS])
def test_ts_interface_has_every_contract_field(model, ts_name):
    missing = _missing(model, ts_interface(ts_name))
    assert not missing, f"{ts_name}에 빠진 필드: {missing}"


@pytest.mark.parametrize("model,ts_name", [
    (c.RecruitPageInputs, "RecruitPageInputs"), (c.EsignInputs, "EsignInputs"), (c.SurveyInputs, "SurveyInputs"),
    (c.EventPageInputs, "EventPageInputs"),
])
def test_page_inputs_extend_page_common(model, ts_name):
    """모듈 입력은 PageCommon을 넓힌다 — TS도 extends PageCommon으로 두고 더한 필드만 적는다."""
    assert re.search(rf"export interface {ts_name} extends PageCommon\b", API_TS), ts_name
    own = set(model.model_fields) - set(c.PageCommon.model_fields)
    assert own and not _missing(model, ts_interface(ts_name), own)


def test_settings_carries_attendee_pages_and_defaults_match_backend():
    """설정 화면은 ...draft로 보내므로 attendee_pages가 Settings에 있어야 하고, 옛 서버용 기본값이 백엔드 기본값과 같다."""
    assert re.search(r"^\s*attendee_pages\?: AttendeePageSettings", ts_interface("Settings"), re.M)
    body = API_TS[API_TS.index("export const DEFAULT_ATTENDEE_PAGE_SETTINGS"):]
    body = body[:body.index("\n}\n")]
    d = c.AttendeePageSettings()
    assert "webapp_url: null" in body and "account_kind: null" in body and "privacy_ack: null" in body
    assert f"rate_per_min: {d.rate_per_min}" in body
    assert f"purge_trigger: {str(d.purge_trigger).lower()}" in body
    assert "google_contact: ''" in body and "esign_evidence_acks: []" in body


def _ts_list(name: str) -> str:
    m = re.search(rf"(?:export type {name}\s*=|export const {name}(?::[^=]+)?\s*=)([\s\S]*?)(?:\n\n|\nexport )", API_TS)
    assert m, f"api.ts에 {name}가 없습니다"
    return m.group(1)


@pytest.mark.parametrize("values,ts_list", [
    (tuple(c.ATTENDEE_PAGE_INPUTS), "ATTENDEE_PAGE_MODULES"),
    (get_args(c.PageKind), "PAGE_KINDS"), (get_args(c.AccessKind), "ACCESS_KINDS"),
    (c.RESPONSE_PAGE_KINDS, "RESPONSE_PAGE_KINDS"),
    (get_args(c.EventStatus), "EVENT_STATUSES"), (get_args(c.QrTarget), "QR_TARGETS"), (get_args(c.ApplyState), "APPLY_STATES"),
    (get_args(c.EventPageView.model_fields["poster_qr_state"].annotation), "POSTER_QR_STATES"),
    (get_args(c.PageStatus), "PAGE_STATUSES"), (get_args(c.FundingKind), "FUNDING_KINDS"),
    (get_args(c.EsignMatch), "ESIGN_MATCHES"),
    (get_args(get_args(c.AttendeePageSettings.model_fields["account_kind"].annotation)[0]), "WEBAPP_ACCOUNT_KINDS"),
    (get_args(c.RecruitQuestion.model_fields["kind"].annotation), "RECRUIT_QUESTION_KINDS"),
    (get_args(c.SurveyQuestion.model_fields["kind"].annotation), "SURVEY_QUESTION_KINDS"),
    (get_args(c.SurveyInputs.model_fields["template"].annotation), "SURVEY_TEMPLATES"),
    (get_args(c.SurveySummary.model_fields["score100_formula"].annotation), "SCORE100_FORMULAS"),
    (get_args(c.EsignInputs.model_fields["order"].annotation), "ESIGN_ORDERS"),
    (get_args(get_args(survey_api.ExportRequest.model_fields["formats"].annotation)[0]), "SURVEY_EXPORT_FORMATS"),
])
def test_ts_lists_every_value(values, ts_list):
    body = _ts_list(ts_list)
    missing = [v for v in values if f"'{v}'" not in body]
    assert values and not missing, f"{ts_list}에 빠진 값: {missing}"


def test_label_tables_cover_values():
    for values, table in [
        (tuple(c.ATTENDEE_PAGE_INPUTS), "ATTENDEE_PAGE_MODULE_LABELS"), (get_args(c.AccessKind), "ACCESS_KIND_LABELS"),
        (get_args(c.PageStatus), "PAGE_STATUS_LABELS"), (get_args(c.EsignMatch), "ESIGN_MATCH_LABELS"),
        (get_args(c.ApplyState), "APPLY_STATE_LABELS"),
        (get_args(c.SurveyInputs.model_fields["template"].annotation), "SURVEY_TEMPLATE_LABELS"),
        (get_args(c.SurveySummary.model_fields["score100_formula"].annotation), "SCORE100_FORMULA_LABELS"),
        (get_args(get_args(c.AttendeePageSettings.model_fields["account_kind"].annotation)[0]), "WEBAPP_ACCOUNT_KIND_LABELS"),
    ]:
        body = API_TS[API_TS.index(f"export const {table}"):]
        body = body[:body.index("\n}\n")]
        for v in values:
            assert re.search(rf"^\s*'?{re.escape(v)}'?:", body, re.M), (table, v)


def test_module_access_matches_tokens():
    """QR이 생길 수 있는 접근 방식 표가 attendee/tokens.MODULE_ACCESS와 같다(꺼 둔 방식·다른 모듈 방식은 404)."""
    body = API_TS[API_TS.index("export const MODULE_ACCESS"):]
    body = body[:body.index("\n}\n")]
    for module, kinds in tokens.MODULE_ACCESS.items():
        m = re.search(rf"^\s*{module}: \[([^\]]*)\]", body, re.M)
        assert m, module
        assert re.findall(r"'(\w+)'", m.group(1)) == list(kinds), module


def test_purge_confirm_text_matches_backend():
    """구글 쪽 전부 지우기 확인 문구 — 서버는 f'DELETE {page_id}'와 대조한다."""
    fn = API_TS[API_TS.index("export function purgeConfirmText"):]
    fn = fn[:fn.index("\n}\n")]
    assert "`DELETE ${pageId}`" in fn
    for mod in (common_api, recruit_api):
        assert 'f"DELETE {inputs.page_id}"' in Path(mod.__file__).read_text(encoding="utf-8")


# 5단계 호출 함수 → (메서드, 백엔드 라우트). 함수가 api.ts에 있고 라우트가 앱에 있어야 한다.
E = "/api/events/{event_id}"
P = f"{E}/pages"
CALLS = {
    "attendeePagesCheck": ("GET", "/api/attendee-pages/check"),
    "attendeePagesScript": ("GET", "/api/attendee-pages/script"),
    "webappKeyStatus": ("GET", "/api/attendee-pages/key"),
    "createWebappKey": ("POST", "/api/attendee-pages/key"),
    "importWebappKey": ("POST", "/api/attendee-pages/key/import"),
    "saveAttendeePageSettings": ("PUT", "/api/attendee-pages/settings"),
    "getAttendeePage": ("GET", f"{P}/{{module}}"),
    "getRecruitInputs": ("GET", f"{P}/recruit_page/inputs"),
    "saveRecruitInputs": ("PUT", f"{P}/recruit_page/inputs"),
    "getAttendeeInputs": ("GET", f"{P}/{{module}}/inputs"),
    "saveAttendeeInputs": ("PUT", f"{P}/{{module}}/inputs"),
    "publishAttendeePage": ("POST", f"{P}/{{module}}/publish"),
    "setAttendeePageStatus": ("PUT", f"{P}/{{module}}/status"),
    "rotateAttendeePage": ("POST", f"{P}/{{module}}/rotate"),
    "countAttendeePage": ("GET", f"{P}/{{module}}/count"),
    "purgeAttendeeRemote": ("POST", f"{P}/{{module}}/purge-remote"),
    "startRecruitPull": ("POST", f"{P}/recruit_page/pull"),
    "getRecruitPull": ("GET", f"{P}/recruit_page/pull/{{job_id}}"),
    "recruitPosterQr": ("POST", f"{P}/recruit_page/poster-qr"),
    "getWaitlist": ("GET", f"{E}/roster/waitlist"),
    "promoteWaitlist": ("POST", f"{E}/roster/waitlist/{{root}}/promote"),
    "getEsignRecords": ("GET", f"{P}/esign/records"),
    "updateEsignRecord": ("PUT", f"{P}/esign/records/{{rid}}"),
    "startEsignPull": ("POST", f"{P}/esign/pull"),
    "startEsignExport": ("POST", f"{P}/esign/export"),
    "postEsignEvidence": ("POST", f"{P}/esign/evidence"),
    "getEsignLinks": ("GET", f"{P}/esign/links"),
    "getEsignPersonalLinks": ("GET", f"{P}/esign/personal-links"),
    "esignCheckin": ("GET", f"{P}/esign/checkin"),
    "rosterCheckin": ("POST", f"{E}/roster/checkin"),
    "startSurveyPull": ("POST", f"{P}/survey/pull"),
    "getSurveyPull": ("GET", f"{P}/survey/pull/{{job_id}}"),
    "surveyTemplate": ("GET", f"{P}/survey/template"),
    "surveyBank": ("GET", f"{P}/survey/bank"),
    "checkSurveyQuestions": ("POST", f"{P}/survey/questions/check"),
    "getSurveySummary": ("GET", f"{P}/survey/summary"),
    "refreshSurveySummary": ("POST", f"{P}/survey/summary"),
    "getSurveyFreeText": ("GET", f"{P}/survey/free-text"),
    "saveSurveyFreeText": ("PUT", f"{P}/survey/free-text"),
    "startSurveySummarize": ("POST", f"{P}/survey/summarize"),
    "uploadSurveyFile": ("POST", f"{P}/survey/import"),
    "previewSurveyImport": ("POST", f"{P}/survey/import/{{import_id}}/preview"),
    "commitSurveyImport": ("POST", f"{P}/survey/import/{{import_id}}/commit"),
    "cancelSurveyImport": ("DELETE", f"{P}/survey/import/{{import_id}}"),
    "exportSurvey": ("POST", f"{P}/survey/export"),
    "getPrivacy": ("GET", f"{E}/privacy"),
    "getJob": ("GET", "/api/jobs/{job_id}"),
    "cancelJob": ("DELETE", "/api/jobs/{job_id}"),
}

# 행사 소개 페이지 호출(event-page-design 10-1) — attendee/event_page_api.py 라우트와 대조한다
EP = f"{P}/event_page"
EVENT_PAGE_CALLS = {
    "getEventPage": ("GET", EP),
    "getEventPageInputs": ("GET", f"{EP}/inputs"),
    "saveEventPageInputs": ("PUT", f"{EP}/inputs"),
    "startEventIntroDraft": ("POST", f"{EP}/intro/draft"),
    "checkEventIntro": ("POST", f"{EP}/intro/check"),
    "confirmEventIntro": ("POST", f"{EP}/intro/confirm"),
    "confirmSpeakerConsent": ("POST", f"{EP}/speaker-consent"),
    "importEventDirections": ("POST", f"{EP}/directions/import"),
    "publishEventPage": ("POST", f"{EP}/publish"),
    "markEventPageTestChecked": ("POST", f"{EP}/test-checked"),
    "openEventPage": ("POST", f"{EP}/open"),
    "closeEventPage": ("POST", f"{EP}/close"),
    "rotateEventPage": ("POST", f"{EP}/rotate"),
    "eventPagePosterQr": ("POST", f"{EP}/poster-qr"),
    "exportEventPage": ("POST", f"{EP}/export"),
    "verifyEventPageExport": ("POST", f"{EP}/export/verify"),
}
# 글로 읽는 미리보기(requestText)·zip 받기(downloadFile)·QR(<img>)
EVENT_PAGE_URLS = {"getEventPagePreview": f"{EP}/preview", "eventPageExportDownloadUrl": f"{EP}/export/download"}

# URL 도우미(GET) — QR·접수대 A4·서명 그림·서명부 PDF·만족도 출력 파일
URL_ROUTES = [
    f"{P}/{{module}}/qr/{{name}}", f"{P}/recruit_page/qr/{{name}}", f"{P}/esign/desk.pdf",
    f"{P}/esign/sig/{{rid}}.png", f"{P}/esign/files/{{name}}", f"{P}/survey/files/{{name}}",
]


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


@pytest.fixture(scope="module")
def routes(tmp_path_factory) -> set[tuple[str, str]]:
    tmp = tmp_path_factory.mktemp("s5front")
    app = create_app(config_dir=tmp, token="t", port=8765, frontend_dist=tmp / "no-dist")
    out = set()
    for r in app.router.routes:
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            for m in getattr(x, "methods", None) or ():
                out.add((m, _norm(x.path)))
    return out


def test_every_stage5_call_hits_a_real_route(routes):
    for fn, (method, path) in CALLS.items():
        assert re.search(rf"^\s*{fn}: ", API_TS, re.M), f"api.ts에 {fn}이 없습니다"
        assert (method, _norm(path)) in routes, f"{fn}: {method} {path} 라우트가 앱에 없습니다"


def test_stage5_calls_use_the_declared_method():
    for fn, (method, _) in CALLS.items():
        m = re.search(rf"^\s*{fn}: [\s\S]*?(?=^\s*(?://|\w+: |\}}))", API_TS, re.M)
        assert m, fn
        assert f"'{method}'" in m.group(0), f"{fn}은 {method}로 불러야 합니다"


def test_url_helpers_hit_real_routes(routes):
    for path in URL_ROUTES:
        assert ("GET", _norm(path)) in routes, path
    for fn in ("attendeeQrUrl", "esignDeskPdfUrl", "esignSigUrl", "esignFileUrl", "surveyFileUrl"):
        assert f"export function {fn}(" in API_TS, fn
    body = API_TS[API_TS.index("function pagePath("):]
    body = body[:body.index("\n}\n")]
    assert "/pages/${module}" in body
    # 만족도 파일은 이름 하나만 받는다(resolve_export) — 행사 폴더 기준 경로의 마지막 이름을 쓴다
    fn = API_TS[API_TS.index("export function surveyFileUrl("):]
    fn = fn[:fn.index("\n}\n")]
    assert "split('/').pop()" in fn


def test_ts_error_codes_match_backend():
    """화면이 가려 읽는 오류 코드가 백엔드에 실제로 있다."""
    for code in ("webapp", "webapp_access", "webapp_version", "webapp_key", "page_gate", "page_too_large", "conflict"):
        assert f"e.code === '{code}'" in API_TS, code
    src = "".join(Path(m.__file__).read_text(encoding="utf-8") for m in (ap, common_api, recruit_api, esign_api, pages))
    src += (Path(pages.__file__).parent / "webapp.py").read_text(encoding="utf-8")
    for code in ("webapp", "webapp_access", "webapp_version", "webapp_key", "page_gate", "page_too_large", "conflict"):
        assert f'"{code}"' in src, code


# ---- 라우트·화면 --------------------------------------------------------------------------

def test_app_declares_stage5_routes_before_fallback():
    fallback = APP_TSX.index('path="*" element={<Navigate to="/" replace />}')
    for route in ('path="/events/:id/pages/:module"', 'path="/settings/attendee-pages"'):
        i = APP_TSX.find(route)
        assert i != -1 and i < fallback, route
    assert "import AttendeePage from './pages/stage5/AttendeePage'" in APP_TSX
    assert "import AttendeeSettingsPage from './pages/stage5/AttendeeSettingsPage'" in APP_TSX
    # 참석자 페이지 화면도 '행사 목록' 메뉴를 밝힌다
    assert r"\/pages\/[^/]+" in APP_TSX


def test_registry_attendee_modules_route_to_attendee_screen():
    """등록부의 5단계 모듈은 모두 screen 'attendee'이고, moduleScreenPath가 /pages/<모듈>로 보낸다."""
    from app.modules.registry import all_modules
    stage5 = [m for m in all_modules() if m.stage == 5]
    assert {m.id for m in stage5} == set(c.ATTENDEE_PAGE_INPUTS)
    assert all(m.screen == "attendee" for m in stage5)
    body = API_TS[API_TS.index("export function moduleScreenPath"):]
    body = body[:body.index("\n}\n")]
    assert "case 'attendee'" in body and "/pages/${enc(m.id)}" in body
    page = (STAGE5 / "AttendeePage.tsx").read_text(encoding="utf-8")
    for mid in c.ATTENDEE_PAGE_INPUTS:
        assert f"case '{mid}'" in page, mid


def test_stage5_page_files_exist():
    for name in ("AttendeePage", "RecruitPage", "EsignPage", "SurveyPage", "AttendeeSettingsPage", "AttendeeModuleCard",
                 "WebappSettingsCard", "PageFrame", "common"):
        assert (STAGE5 / f"{name}.tsx").is_file(), name
    assert (STAGE5 / "stage5.css").is_file()


def test_common_parts_for_screen_branches():
    """화면 갈래 둘이 쓰는 공용 부품: 작업 진행·가져오기 결과·경고 대화·QR 보기·페이지 상태 훅."""
    src = (STAGE5 / "common.tsx").read_text(encoding="utf-8")
    for name in ("useAttendeePage", "useAttendeeJob", "AttendeeJobLine", "PullSummary", "ConfirmDialog", "QrView",
                 "PageControls", "RemoteCountLine", "PageActionError", "PageStatusBadge", "useAttendeeSettings"):
        assert re.search(rf"export function {name}\b", src), name
    # 구글 쪽 전부 지우기처럼 글을 쳐야 하는 확인
    assert "confirmPhrase" in src
    # 자동 주기 확인을 두지 않는다(질문 11) — 화면 부품에 setInterval이 없다
    for p in STAGE5.glob("*.tsx"):
        assert "setInterval" not in p.read_text(encoding="utf-8"), p.name


def test_event_page_sends_attendee_screen_to_attendee_card():
    src = (FRONT / "pages" / "EventPage.tsx").read_text(encoding="utf-8")
    assert "import AttendeeModuleCard from './stage5/AttendeeModuleCard'" in src
    i = src.index("m.screen === 'attendee' ?")
    # 3단계 카드(m.screen 일반 분기)보다 먼저 고른다
    assert i < src.index("<Stage3ModuleCard")
    card = (STAGE5 / "AttendeeModuleCard.tsx").read_text(encoding="utf-8")
    # 카드는 웹 앱을 부르지 않는다(마지막으로 본 값만) — [새로 보기]는 화면 안에서만
    assert "getAttendeePage" in card and "countAttendeePage" not in card


def test_settings_page_has_webapp_card_and_keeps_saved_value():
    """설정 화면의 참석자 페이지 칸: 따로 저장한 값을 view·draft 양쪽에 넣어 [설정 저장]이 옛 값으로 덮지 않는다."""
    src = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")
    assert "import WebappSettingsCard from './stage5/WebappSettingsCard'" in src
    assert "isAttendeePageModule(m.id) && m.implemented" in src
    fn = src[src.index("const onAttendeeSaved"):]
    fn = fn[:fn.index("\n  }\n")]
    assert "setView(" in fn and "setDraft(" in fn and "attendee_pages: s" in fn
    card = (STAGE5 / "WebappSettingsCard.tsx").read_text(encoding="utf-8")
    for needle in ("saveAttendeePageSettings", "createWebappKey", "importWebappKey", "attendeePagesScript",
                   "attendeePagesCheck", "webappKeyStatus", "privacy_ack", "esign_evidence_acks", "FUNDING_KINDS",
                   "account_kind", "google_contact", "공유하지 않습니다"):
        assert needle in card, needle


def test_admin_key_shown_once_and_never_persisted():
    """관리 열쇠 원문(9장 프런트): 만들기 응답의 key만 부품 상태(shownKey)에 두고, 지우기·시간 경과로 비운다.
    localStorage·sessionStorage·console·주소에 남기지 않고, 다시 받는 API가 없다."""
    card = (STAGE5 / "WebappSettingsCard.tsx").read_text(encoding="utf-8")
    assert card.count("setShownKey(r.key)") == 1
    assert card.count("r.key") == 1
    assert "setShownKey(null)" in card and "KEY_SHOW_MS" in card and "clearTimeout" in card
    # 기존 열쇠 넣기 칸은 가린 입력이고, 보낸 뒤 바로 비운다
    assert 'type="password"' in card and "setImportValue('')" in card
    for p in STAGE5.glob("*.tsx"):
        # 주석(설명 글)은 빼고 코드만 본다
        text = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", p.read_text(encoding="utf-8"))
        assert not re.search(r"localStorage|sessionStorage|console\.|history\.(push|replace)State|indexedDB", text), p.name
    # api.ts에서 열쇠 원문을 받는 호출은 createWebappKey 하나뿐(상태 조회·넣기 응답에는 key가 없다)
    assert "key" not in ts_interface("WebappKeyStatus").replace("saved", "")
    assert not re.search(r"^\s*key\??:", ts_interface("ImportKeyView"), re.M)
    assert re.search(r"^\s*key: string", ts_interface("NewKeyView"), re.M)
    assert "key" not in ap.WebappKeyStatus.model_fields and "key" not in ap.ImportKeyView.model_fields


def test_stage5_screens_never_render_raw_html():
    """참석자 응답·웹 앱 원문을 앱 출처에 HTML로 띄우지 않는다(서명은 서버 PNG <img>만).
    예외는 행사 소개 미리보기 하나다(5-5): 서버가 실제 틀로 그린 HTML을 sandbox iframe(스크립트만, allow-same-origin 없음)에 둔다."""
    banned = re.compile(r"srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML\s*=|document\.write")
    for p in sorted(STAGE5.glob("*.tsx")):
        text = p.read_text(encoding="utf-8")
        if p.name == "EventInfoPage.tsx":
            frames = re.findall(r"<iframe\b[^>]*>", text)
            assert len(frames) == 1 and 'sandbox="allow-scripts"' in frames[0] and "srcDoc={html}" in frames[0], frames
            assert "allow-same-origin" not in re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", text)
            text = text.replace(frames[0], "")
        hits = banned.findall(text)
        assert not hits, f"{p.name}: {hits}"


# ---- 행사 소개 페이지(docs/event-page-design.md 4-3·10-1) --------------------------------------

def _event_page_router_loaded() -> bool:
    try:
        import app.attendee.event_page_api  # noqa: F401
    except ImportError:
        return False
    return True


def test_event_page_calls_declared_with_method():
    for fn, (method, _) in EVENT_PAGE_CALLS.items():
        m = re.search(rf"^\s*{fn}: [\s\S]*?(?=^\s*(?://|\w+: |\}}))", API_TS, re.M)
        assert m, f"api.ts에 {fn}이 없습니다"
        assert f"'{method}'" in m.group(0), f"{fn}은 {method}로 불러야 합니다"
    assert re.search(r"^\s*getEventPagePreview: [\s\S]*?requestText\(", API_TS, re.M)
    assert "export function eventPageExportDownloadUrl(" in API_TS


@pytest.mark.skipif(not _event_page_router_loaded(), reason="attendee/event_page_api.py가 아직 없음(백엔드 갈래)")
def test_event_page_calls_hit_real_routes(routes):
    for fn, (method, path) in EVENT_PAGE_CALLS.items():
        assert (method, _norm(path)) in routes, f"{fn}: {method} {path} 라우트가 앱에 없습니다"
    for fn, path in EVENT_PAGE_URLS.items():
        assert ("GET", _norm(path)) in routes, f"{fn}: GET {path}"
    # QR은 공통 {module}/qr/{name} 또는 전용 경로(info.svg·png)
    assert ("GET", _norm(f"{P}/{{module}}/qr/{{name}}")) in routes or ("GET", _norm(f"{EP}/qr/{{name}}")) in routes


def test_attendee_entry_and_event_info_screen():
    """입구 switch에 event_page가 있고, 소개 화면이 4-3 탭·확인 창 문구(8장)·공개 관문 단추를 갖는다."""
    page = (STAGE5 / "AttendeePage.tsx").read_text(encoding="utf-8")
    assert "case 'event_page'" in page and "import EventInfoPage from './EventInfoPage'" in page
    src = (STAGE5 / "EventInfoPage.tsx").read_text(encoding="utf-8")
    for label in ("소개글", "찾아오는 길", "알림", "공개 범위", "미리보기", "올리기"):
        assert f"label: '{label}'" in src, label
    assert ("발표자 이름이 누구나 볼 수 있는 웹(구글 서버 포함)에 올라갑니다. 행사 뒤 개인정보 삭제로도 앱이 지울 수 없습니다. "
            "발표자에게 공개 동의를 받았습니까?") in src
    for needle in ("휴대폰으로 열어 봤습니다", "안내 문안에서 가져오기", "아직 공개 전", "base_sha256", "confirmSpeakerConsent"):
        assert needle in src, needle
    # 이름 공개 켜기는 동의 호출로만(입력 저장으로 켜지 않는다)
    assert "show_speaker_names: true" not in src
