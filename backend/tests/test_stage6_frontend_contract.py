"""6단계 프런트 API 층(frontend/src/api.ts·App.tsx·pages/stage6/)이 백엔드 계약·경로와 어긋나지 않는지 본다.

프런트에는 시험 도구가 없어(빌드만) 3~5단계 test_stage*_frontend_contract.py처럼 원본 글을 읽어 대조한다.
2026-11-20 대표 지시로 외부 회계 시스템 연동(초안 저장·지출 서류 준비·엔진 연동)은 앱에서 뺐다 — 6단계 화면은
영수증 인식 하나다. 여기서 보는 것:
- 영수증 계약·요청 모델의 필드 이름이 같은 이름의 TS interface 안에 모두 있는가
- Literal 값(증빙 종류·칸 상태·영수증 상태·사람 확인 동작)과 표시 이름 표가 TS에 모두 있는가
- api.ts의 회계 호출 경로가 실제 앱 라우트에 있는가, 올리기 한도 상수가 같은가
- 뺀 화면·경로(/api/uwin/*, 회계 연동 모듈 경로, 짝짓기·연동 건·옛 '쓰지 않은 원본' 경로)가 프런트에 남지 않았는가
- 보안 규칙의 화면 쪽: 영수증 값을 브라우저 저장소·console·주소에 두지 않음, 자동 주기 확인·HTML 주입 없음
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest
from pydantic import BaseModel

from app import contracts as c
from app.accounting import receipts, receipts_api
from app.main import create_app
from app.modules import registry

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
APP_TSX = (FRONT / "App.tsx").read_text(encoding="utf-8")
STAGE6 = FRONT / "pages" / "stage6"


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
    return sorted(f for f in model.model_fields if not re.search(rf"^\s*{f}\??:", body, re.M))


def _code(text: str) -> str:
    """주석(설명 글)을 뺀 코드만."""
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", text)


def _stage6_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(STAGE6.glob("*.ts*"))}


# (pydantic 모델, TS interface 이름) — 이름이 정해진 공용 계약만
MODELS: list[tuple[type[BaseModel], str]] = [
    (c.AccountingSettings, "AccountingSettings"), (c.ReceiptLine, "ReceiptLine"), (c.ReceiptExtract, "ReceiptExtract"),
    (c.ReceiptRecord, "ReceiptRecord"), (c.AccountingView, "AccountingView"), (c.RetainedItem, "RetainedItem"),
    (receipts.ReceiptUpdate, "ReceiptUpdate"), (receipts_api.RecognizeRequest, "ReceiptRecognizeRequest"),
    (receipts_api.UploadResult, "ReceiptUploadResult"),
]


@pytest.mark.parametrize("model,ts_name", MODELS, ids=[f"{m.__name__}-{t}" for m, t in MODELS])
def test_ts_interface_has_every_contract_field(model, ts_name):
    missing = _missing(model, ts_interface(ts_name))
    assert not missing, f"{ts_name}에 빠진 필드: {missing}"


@pytest.mark.parametrize("model,ts_name", [(c.ReceiptRecord, "ReceiptRecord"), (receipts.ReceiptUpdate, "ReceiptUpdate"),
                                           (c.AccountingView, "AccountingView"), (c.RetainedItem, "RetainedItem")])
def test_removed_fields_gone_from_ts(model, ts_name):
    """뺀 칸(짝·연동 건 표시·엔진 점검·쓰지 않은 원본 표시)이 TS 계약에 남지 않는다."""
    body = _code(ts_interface(ts_name))
    for gone in ("pumui_record_id", "unpair", "origin", "check", "unused"):
        if gone in model.model_fields:
            continue
        assert not re.search(rf"^\s*{gone}\??:", body, re.M), (ts_name, gone)


def test_recognize_summary_fields_match():
    assert set(receipts.RecogSummary().model_dump()) == {
        k for k in ("done", "rejected", "manual", "removed", "skipped")
        if re.search(rf"^\s*{k}:", ts_interface("ReceiptRecognizeSummary"), re.M)}


def _ts_list(name: str) -> str:
    m = re.search(rf"(?:export type {name}\s*=|export const {name}(?::[^=]+)?\s*=)([\s\S]*?)(?:\n\n|\nexport )", API_TS)
    assert m, f"api.ts에 {name}가 없습니다"
    return m.group(1)


@pytest.mark.parametrize("values,ts_list", [
    (get_args(c.EvidenceKind), "EVIDENCE_KINDS"), (get_args(c.ReceiptDocType), "RECEIPT_DOC_TYPES"),
    (get_args(c.FieldState), "FIELD_STATES"),
    (get_args(c.ReceiptRecord.model_fields["status"].annotation), "RECEIPT_STATUSES"),
    (get_args(receipts.ReceiptUpdate.model_fields["action"].annotation), "RECEIPT_UPDATE_ACTIONS"),
    (get_args(c.AccountingModule), "ACCOUNTING_MODULES"),
])
def test_ts_lists_every_value(values, ts_list):
    body = _ts_list(ts_list)
    missing = [v for v in values if f"'{v}'" not in body]
    assert values and not missing, f"{ts_list}에 빠진 값: {missing}"


def test_label_tables_cover_values():
    for values, table in [
        (get_args(c.EvidenceKind), "EVIDENCE_KIND_LABELS"), (get_args(c.FieldState), "FIELD_STATE_LABELS"),
        (get_args(c.ReceiptRecord.model_fields["status"].annotation), "RECEIPT_STATUS_LABELS"),
    ]:
        body = API_TS[API_TS.index(f"export const {table}"):]
        body = body[:body.index("\n}\n")]
        for v in values:
            assert re.search(rf"^\s*'?{re.escape(v)}'?:", body, re.M), (table, v)


def test_constants_match_backend():
    """올리기 한도·모듈 목록이 백엔드 값과 같다."""
    assert f"RECEIPT_MAX_FILES = {receipts.MAX_FILES}\n" in API_TS
    assert f"RECEIPT_RECOG_LONG_SIDE = {receipts.RECOG_LONG_SIDE}\n" in API_TS
    assert receipts.FILE_LIMIT == 20 * 1024 * 1024 and "RECEIPT_FILE_LIMIT = 20 * 1024 * 1024" in API_TS
    accept = re.search(r"RECEIPT_ACCEPT = '([^']+)'", API_TS).group(1).split(",")
    assert set(accept) == set(receipts.ALLOWED_EXT)
    assert re.findall(r"'(\w+)'", _ts_list("ACCOUNTING_MODULES")) == list(registry.ACCOUNTING_MODULES)
    # 영수증 올리기 칸 이름(kind·files·recog_<n>)이 서버 읽기와 같다
    form = API_TS[API_TS.index("function receiptForm("):]
    form = form[:form.index("\n}\n")]
    assert "fd.append('kind'" in form and "fd.append('files'" in form and "`recog_${i}`" in form
    src = Path(receipts_api.__file__).read_text(encoding="utf-8")
    assert 'key == "kind"' in src and 'key == "files"' in src and 'key.startswith("recog_")' in src


# ---- 경로 ------------------------------------------------------------------------------------

E = "/api/events/{event_id}/accounting"


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


@pytest.fixture(scope="module")
def routes(tmp_path_factory) -> set[tuple[str, str]]:
    tmp = tmp_path_factory.mktemp("s6front")
    app = create_app(config_dir=tmp, token="t", port=8765, frontend_dist=tmp / "no-dist")
    out = set()
    for r in app.router.routes:
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            for m in getattr(x, "methods", None) or ():
                out.add((m, _norm(x.path)))
    return out


def _receipt_calls() -> list[tuple[str, str]]:
    """api.ts에서 receiptsPath(id)로 시작하는 호출의 (메서드, 꼬리 경로)."""
    out = []
    for m in re.finditer(r"request<[^(]*>\(\s*'(\w+)',\s*(?:`\$\{receiptsPath\(id\)\}([^`]*)`|receiptsPath\(id\))",
                         API_TS):
        out.append((m.group(1), m.group(2) or ""))
    return out


def test_receipt_calls_hit_real_routes(routes):
    calls = _receipt_calls()
    assert ("GET", "") in calls and ("POST", "/files") in calls and ("POST", "/recognize") in calls
    for method, tail in calls:
        tail = re.sub(r"\$\{[^}]+\}", "{x}", tail)
        assert (method, _norm(f"{E}/receipts{tail}")) in routes, f"{method} …/receipts{tail} 라우트가 앱에 없습니다"
    # 원본 지우기는 새 경로(…/originals/delete)로, 확인(confirm: true)을 실어 보낸다
    assert ("POST", "/originals/delete") in calls and ("GET", "/originals") in calls
    seg = API_TS[API_TS.index("/originals/delete`"):][:200]
    assert "confirm: true" in seg


def test_receipt_file_url_hits_real_route(routes):
    assert ("GET", _norm(f"{E}/receipts/files/{{rc_id}}")) in routes
    fn = API_TS[API_TS.index("export function receiptFileUrl("):]
    fn = fn[:fn.index("\n}\n")]
    assert "?recog=1" in fn
    assert "accountingPath(id, 'receipts')" in API_TS


def test_removed_calls_and_routes_gone_from_front():
    code = _code(API_TS)
    for gone in ("/api/uwin", "pumuiPath", "gyeoluiPath", "accountingPath(id, 'pumui')", "accountingPath(id, 'gyeolui')",
                 "/uwin-link", "/match`", "/unused", "uwin_session"):
        assert gone not in code, gone
    for name in ("UwinCheck", "PumuiRecord", "GyeoluiPrep", "UwinLinkRequest", "ReceiptMatch", "UnusedReceipt"):
        assert not re.search(rf"export (interface|type) {name}\b", API_TS), name
    for gone in ("uwin_mcp_path", "dept_code", "match_window", "pumui_types"):
        assert not re.search(rf"^\s*{gone}\??:", code, re.M), gone


def test_removed_screens_gone():
    names = {p.stem for p in STAGE6.glob("*")}
    for gone in ("PumuiPage", "PumuiDrafts", "PumuiPrepare", "PumuiRecords", "pumuiModel", "GyeoluiPage",
                 "GyeoluiPrepCard", "UwinSettingsPage", "UwinEngineCard", "UwinDefaults", "uwinHints"):
        assert gone not in names, gone
    assert 'path="/settings/uwin"' not in APP_TSX
    assert not re.search(r"Uwin|Pumui|Gyeolui", _code(APP_TSX))
    for path in (FRONT / "pages").rglob("*.tsx"):
        assert not re.search(r"\b(UwinEngineCard|UWIN_MODULES|startUwinSession|getPumui|getGyeolui)\b",
                             _code(path.read_text(encoding="utf-8"))), path.name


# ---- 라우트·화면 --------------------------------------------------------------------------

def test_app_declares_accounting_route_before_fallback():
    fallback = APP_TSX.index('path="*" element={<Navigate to="/" replace />}')
    i = APP_TSX.find('path="/events/:id/accounting/:module"')
    assert i != -1 and i < fallback
    assert "import AccountingPage from './pages/stage6/AccountingPage'" in APP_TSX


def test_registry_accounting_modules_route_to_accounting_screen():
    """등록부의 6단계 모듈(영수증)은 screen 'accounting'이고, moduleScreenPath가 /accounting/<모듈>로 보낸다."""
    stage6 = [m for m in registry.all_modules() if m.stage == 6]
    assert {m.id for m in stage6} == set(registry.ACCOUNTING_MODULES) == {"receipts"}
    assert all(m.screen == "accounting" for m in stage6)
    body = API_TS[API_TS.index("export function moduleScreenPath"):]
    body = body[:body.index("\n}\n")]
    assert "case 'accounting'" in body and "/accounting/${enc(m.id)}" in body
    page = (STAGE6 / "AccountingPage.tsx").read_text(encoding="utf-8")
    assert "ReceiptsPage" in page


def test_receipt_page_files_exist():
    for name in ("AccountingPage", "ReceiptsPage", "AccountingModuleCard"):
        assert (STAGE6 / f"{name}.tsx").is_file(), name
    assert (STAGE6 / "receiptUtil.ts").is_file()
    util = (STAGE6 / "receiptUtil.ts").read_text(encoding="utf-8")
    assert "export async function makeRecogDerivative" in util and "RECEIPT_RECOG_LONG_SIDE" in util


def test_event_page_sends_accounting_screen_to_accounting_card():
    src = (FRONT / "pages" / "EventPage.tsx").read_text(encoding="utf-8")
    assert "import AccountingModuleCard from './stage6/AccountingModuleCard'" in src
    assert "m.screen === 'accounting'" in src
    card = (STAGE6 / "AccountingModuleCard.tsx").read_text(encoding="utf-8")
    # 카드는 보기만 읽는다 — 작업을 내지 않는다
    assert "getReceipts(" in card
    for banned in ("recognizeReceipts", "uploadReceipts", "deleteReceiptOriginals"):
        assert banned not in card, banned


# ---- 보안 규칙의 화면 쪽 ----------------------------------------------------------------------

def test_no_credential_fields_and_no_secret_calls():
    for name, text in _stage6_sources().items():
        code = _code(text)
        assert 'type="password"' not in code, name
        assert not re.search(r"putSecret|deleteSecret|keyring|credential|password|비밀번호 입력", code, re.I), name


def test_no_browser_storage_console_or_url_state():
    """7-3 6: 영수증 값을 localStorage·sessionStorage·IndexedDB·console·주소(history·search)에 두지 않는다."""
    for name, text in _stage6_sources().items():
        code = _code(text)
        assert not re.search(r"localStorage|sessionStorage|indexedDB|console\.|history\.(push|replace)State|"
                             r"useSearchParams|location\.search", code), name


def test_no_auto_polling_or_raw_html():
    """질문 23: 자동 주기 확인 없음(setInterval 없음 — 작업 진행은 useJob만). 영수증 값은 글자로만 그린다."""
    banned = re.compile(r"srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML\s*=|document\.write")
    for name, text in _stage6_sources().items():
        code = _code(text)
        assert "setInterval" not in code, name
        assert not banned.search(code), name
