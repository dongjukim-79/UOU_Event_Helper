"""6단계 영수증 화면이 API 층·백엔드 규칙과 맞는지 본다. 값은 모두 지어낸 것이다.

2026-11-20 대표 지시로 외부 회계 시스템 연동(초안과의 짝짓기·파일 없는 연동 건·지출 서류 준비)은 뺐다.
프런트에는 시험 도구가 없어(빌드만) 5단계 화면 시험처럼 두 갈래로 본다.
1. 순수 도우미(frontend/src/pages/stage6/logicB.ts)를 esbuild로 묶어 node로 돌리고 백엔드 함수 결과와 맞춘다:
   칸 이름·종류 묶음, 비운 칸(blank_rejected)·시작 값(_base_values), 다시 넣을 칸(missing_rejected), 가벼운 확인 본문
   (confirmPatch → update_record), 숫자만(digits_only)·카드 끝 4자리, 인식 전후 결과 나누기, 올리기 한도.
   node·esbuild가 없으면 건너뛴다.
2. 원본 글 대조: 화면이 부르는 api.<함수>가 api.ts에 있는가, HTML 주입·브라우저 저장·console·자동 주기 확인이 없는가,
   카드는 끝 4자리만 받는가, 파생본은 브라우저가 만들어 짝으로 보내는가, 원본 지우기는 확인 대화를 거치는가,
   뺀 기능(짝짓기·연동 건·회계 시스템 입력·상신)을 부르지 않는가, 영수증 CSS가 정의된 토큰만 쓰는가.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.accounting import receipts as rc
from app.contracts import (
    EvidenceKind, ReceiptDocType, ReceiptExtract, ReceiptLine, ReceiptRecord, ReceiptRecordsFile, digits_only,
)

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
SRC = FRONT / "src"
S6 = SRC / "pages" / "stage6"
API_TS = (SRC / "api.ts").read_text(encoding="utf-8")
ESBUILD = FRONT / "node_modules" / ".bin" / "esbuild"
NODE = shutil.which("node") or (str(Path.home() / ".local/bin/node") if (Path.home() / ".local/bin/node").exists() else None)
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=KST)

PAGES = {
    "ReceiptsPage.tsx": ["getReceipts", "recognizeReceipts"],
    "ReceiptUpload.tsx": ["uploadReceipts"],
    "ReceiptReview.tsx": ["updateReceipt"],
}


def src(name: str) -> str:
    return (S6 / name).read_text(encoding="utf-8")


def code_only(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", text)


def stage6_files() -> list[str]:
    return sorted(p.name for p in S6.glob("*.ts*"))


def api_functions() -> set[str]:
    body = API_TS[API_TS.index("export const api = {"):]
    return set(re.findall(r"^\s{2}(\w+):\s*(?:async\s*)?(?:<[^>]*>)?\(", body, re.M))


def api_functions_hitting(tail: str) -> set[str]:
    """api 객체에서 경로 꼬리(tail)를 부르는 함수 이름들."""
    body = API_TS[API_TS.index("export const api = {"):]
    out = set()
    for m in re.finditer(r"^\s{2}(\w+):[\s\S]*?(?=^\s{2}\w+:|^\s*//|^\})", body, re.M):
        if tail in m.group(0):
            out.add(m.group(1))
    return out


# =============================================================================
# 1. 순수 도우미를 node로 돌려 백엔드와 맞춘다
# =============================================================================

def rec(i: int, kind: str = "card_slip", *, total: int | None = 50_000, status: str = "confirmed",
        purpose: str | None = None, extracted: ReceiptExtract | None = None, field_state: dict | None = None,
        method: str = "manual", confirmed: bool = True) -> ReceiptRecord:
    conf = ReceiptExtract(doc_type=kind if kind in ReceiptDocType.__args__ else None, merchant="가상상회", total=total,
                          issued_date="2026-12-04", cash_receipt_purpose=purpose) if confirmed else None
    rid = f"rc_test{i:04d}"
    return ReceiptRecord(id=rid, file=f"receipts/{rid}.png", kind=kind, uploaded_at=NOW, status=status, confirmed=conf,
                         extracted=extracted, field_state=field_state or {}, method=method)


EXTRACT = ReceiptExtract(doc_type="transaction_statement", merchant="가상인쇄", supplier_biz_no="000-00-00000",
                         issued_date="2026-12-01", issued_time="10:20", approval_no=None, supply=90_000, vat=9_000,
                         total=99_000, lines=[ReceiptLine(item="가상 현수막", qty=1, unit_price=90_000, amount=90_000)])
FS_REJECTED = {"merchant": "ai_rejected", "supplier_biz_no": "ai_rejected", "issued_date": "ai_rejected",
               "supply": "ai_rejected", "vat": "ai_rejected", "total": "ai_rejected", "lines": "ai_rejected",
               "doc_type": "ai", "issued_time": "ai_rejected"}
DIGITS = ["000-00-00000", "１２３４-56", "카드 1234-5678-9012-3456", "", "abc", "(052)000-0000"]


@pytest.fixture(scope="module")
def sample():
    bases = [
        rec(20, "transaction_statement", status="recognized", confirmed=False, extracted=EXTRACT, field_state=FS_REJECTED,
            method="vision"),
        rec(21, "transaction_statement", status="recognized", confirmed=False, extracted=EXTRACT,
            field_state={k: "ai" for k in ("merchant", "total", "issued_date")}, method="vision"),
        rec(22, "card_slip", status="confirmed", total=12_000),
        rec(23, "other_receipt", status="uploaded", confirmed=False, method="none"),
    ]
    return {"bases": [r.model_dump(mode="json") for r in bases], "extract": EXTRACT.model_dump(mode="json"),
            "fs": FS_REJECTED, "digits": DIGITS}


ENTRY = r"""
import * as u from '%(logic)s'
const D = %(data)s
const base = u.baseValues(D.bases[1])
const form = { ...base, issued_time: '10:25', merchant: '가상인쇄소' }
const before = [
  { ...D.bases[3], id: 'rc_a', status: 'uploaded', method: 'none', extracted: null, field_state: {} },
  { ...D.bases[3], id: 'rc_b', status: 'uploaded', method: 'none', extracted: null, field_state: {} },
  { ...D.bases[3], id: 'rc_c', status: 'uploaded', method: 'none', extracted: null, field_state: {} },
  { ...D.bases[3], id: 'rc_d', status: 'uploaded', method: 'none', extracted: null, field_state: {} },
  { ...D.bases[3], id: 'rc_e', status: 'uploaded', method: 'none', extracted: null, field_state: {} },
]
const after = [
  { ...before[0], status: 'recognized', method: 'vision', extracted: D.extract, field_state: { total: 'ai' } },
  { ...before[1], status: 'recognized', method: 'vision', extracted: D.extract, field_state: { total: 'ai_rejected' } },
  { ...before[2], method: 'manual' },
  before[4],
]
const out = {
  fields: u.EXTRACT_FIELDS,
  top: u.REVIEW_TOP, rest: u.REVIEW_REST,
  recogKinds: u.RECOG_KINDS, uploadKinds: u.UPLOAD_KINDS,
  blank: u.blankRejected(D.extract, D.fs),
  bases: D.bases.map((r) => u.baseValues(r)),
  emph: D.bases.map((r) => u.emphasizedFields(r, u.baseValues(r))),
  missing: D.bases.map((r) => u.missingRejected(r, u.baseValues(r), new Set())),
  missingOk: u.missingRejected(D.bases[0], u.baseValues(D.bases[0]), new Set(['merchant', 'supplier_biz_no'])),
  patch: u.confirmPatch(base, form),
  patchNone: u.confirmPatch(base, { ...base, lines: base.lines.map((l) => ({ ...l })) }),
  digits: D.digits.map((s) => u.digitsOnly(s)),
  last4: D.digits.map((s) => u.last4(s)),
  masked: [u.maskedCard('1234-5678-9012-3456'), u.maskedCard(null)],
  won: ['1,234원', '', '０１２', '12.5', '-300'].map((s) => u.parseWon(s)),
  outcome: u.recogOutcome(['rc_a', 'rc_b', 'rc_c', 'rc_d', 'rc_e'], before, after),
  recognizable: D.bases.map((r) => [u.recognizable(r), u.recognizeDefault(r)]),
  uploads: [['a.JPG', 10], ['b.pdf', 0], ['c.gif', 10], ['d.heic', 21 * 1024 * 1024], ['e.webp', 20 * 1024 * 1024]]
    .map(([n, s]) => u.uploadProblem(n, s, 20 * 1024 * 1024, '.jpg,.jpeg,.png,.webp,.heic,.pdf')),
  chunks: u.chunk([1, 2, 3, 4, 5], 2),
}
console.log(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def js(sample, tmp_path_factory):
    if not NODE or not ESBUILD.exists():
        pytest.skip("node 또는 frontend/node_modules의 esbuild가 없습니다")
    d = tmp_path_factory.mktemp("stage6_screens_b_js")
    entry = d / "entry.mjs"
    entry.write_text(ENTRY % {"logic": (S6 / "logicB.ts").as_posix(), "data": json.dumps(sample, ensure_ascii=False)},
                     encoding="utf-8")
    bundle = d / "bundle.mjs"
    subprocess.run([str(ESBUILD), str(entry), "--bundle", "--format=esm", "--platform=node", "--log-level=error",
                    f"--outfile={bundle}"], check=True, cwd=FRONT, timeout=60)
    r = subprocess.run([NODE, str(bundle)], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout)


def test_field_names_and_kind_groups_match_backend(js):
    assert tuple(js["fields"]) == rc.EXTRACT_FIELDS
    assert set(js["recogKinds"]) == rc.RECEIPT_KINDS
    assert set(js["uploadKinds"]) == rc.UPLOAD_KINDS and "payment_receipt" not in js["uploadKinds"]
    assert set(js["uploadKinds"]) <= set(EvidenceKind.__args__)


def test_review_puts_money_and_date_first(js):
    """3-2-3: 금액·날짜 칸을 원본 확대와 함께 맨 위에. 칸은 모두 한 번씩 그린다(품목 줄은 따로)."""
    assert js["top"][:2] == ["total", "issued_date"]
    assert set(js["top"]) | set(js["rest"]) | {"lines"} == set(rc.EXTRACT_FIELDS)
    assert not set(js["top"]) & set(js["rest"])


def test_blank_and_base_values_match_backend(js, sample):
    want = rc.blank_rejected(EXTRACT, FS_REJECTED).model_dump(mode="json")
    assert js["blank"] == want
    for got, raw in zip(js["bases"], sample["bases"]):
        assert got == rc._base_values(ReceiptRecord.model_validate(raw)), raw["id"]


def test_emphasis_marks_emptied_and_required_fields(js):
    assert set(js["emph"][0]) == {k for k, v in FS_REJECTED.items() if v == "ai_rejected"}
    assert js["emph"][1] == []                 # 모델 값이 남은 칸은 강조하지 않는다
    assert js["emph"][2] == []                 # 확정한 값
    assert set(js["emph"][3]) == {"total", "issued_date"}   # 아무 값 없음 → 필수 칸만


def test_missing_rejected_matches_backend(js, sample):
    """확정 전 다시 넣을 칸(검사에 걸려 비운 칸 − '원본에 없음')을 화면과 서버가 같게 판정한다(3-2-3)."""
    for got, raw in zip(js["missing"], sample["bases"]):
        r = ReceiptRecord.model_validate(raw)
        assert got == rc.missing_rejected(r.field_state, rc._base_values(r)), raw["id"]
    r0 = ReceiptRecord.model_validate(sample["bases"][0])
    assert js["missingOk"] == rc.missing_rejected(r0.field_state, rc._base_values(r0), ["merchant", "supplier_biz_no"])
    assert js["missing"][0] and "merchant" not in js["missingOk"]


def test_confirm_patch_is_accepted_by_backend(js, sample, tmp_path):
    """가벼운 확인: 바꾼 칸만 보내면 서버가 나머지를 지금 값으로 채워 확정한다."""
    assert js["patch"] == {"issued_time": "10:25", "merchant": "가상인쇄소"}
    assert js["patchNone"] == {}
    folder = tmp_path / "ev"
    (folder / "receipts").mkdir(parents=True)
    raw = dict(sample["bases"][1])
    rc.write_records(folder, ReceiptRecordsFile(records=[ReceiptRecord.model_validate(raw)]))
    ctx = rc.CheckContext(event_start=date(2026, 12, 4), event_end=date(2026, 12, 4))
    out = rc.update_record(folder, raw["id"], rc.ReceiptUpdate(action="confirm", confirmed=js["patch"]), ctx)
    assert out.status == "confirmed" and out.confirmed.issued_time == "10:25" and out.confirmed.merchant == "가상인쇄소"
    assert out.confirmed.total == EXTRACT.total and out.field_state["merchant"] == "user"


def test_digits_and_card_last4_match_contract(js):
    assert js["digits"] == [digits_only(s) for s in DIGITS]
    assert js["last4"] == [digits_only(s)[-4:] for s in DIGITS]
    assert js["masked"] == ["**** 3456", "—"]
    assert js["won"] == [1234, None, 12, 125, 300]


def test_recognition_outcome_groups(js):
    assert js["outcome"] == {"done": ["rc_a"], "rejected": ["rc_b"], "manual": ["rc_c"], "removed": ["rc_d"],
                             "unchanged": ["rc_e"]}
    # 인식할 수 있는 기록: 올린 영수증류·확정 전(백엔드 기록에는 연동 건 표시 origin이 없다). 기본 고르기는 아직 읽지 않은 것
    assert js["recognizable"] == [[True, False], [True, False], [False, False], [True, True]]


def test_upload_limits_match_backend(js):
    assert js["uploads"][0] is None and js["uploads"][4] is None
    assert js["uploads"][1] == "빈 파일입니다."
    assert "형식" in js["uploads"][2] and "20MB" in js["uploads"][3]
    assert set(".jpg,.jpeg,.png,.webp,.heic,.pdf".split(",")) == set(rc.ALLOWED_EXT)
    assert rc.FILE_LIMIT == 20 * 1024 * 1024 and rc.MAX_FILES == 20
    assert js["chunks"] == [[1, 2], [3, 4], [5]]


# =============================================================================
# 2. 원본 글 대조
# =============================================================================

@pytest.mark.parametrize("page,need", list(PAGES.items()))
def test_screens_call_existing_api_functions(page, need):
    used = set(re.findall(r"\bapi\.(\w+)\b", code_only(src(page))))
    assert used - api_functions() == set(), f"{page}가 api.ts에 없는 함수를 부릅니다"
    assert set(need) <= used, f"{page}가 맡은 흐름의 함수를 부르지 않습니다: {set(need) - used}"


def test_every_stage6_api_call_exists():
    for name in stage6_files():
        used = set(re.findall(r"\bapi\.(\w+)\b", code_only(src(name))))
        assert used - api_functions() == set(), name


@pytest.mark.parametrize("name", stage6_files())
def test_no_placeholder_html_storage_or_polling(name):
    text = src(name)
    code = code_only(text)
    assert "<AccountingPlaceholder" not in code      # '준비 중' 자리를 쓰는 화면이 남지 않는다
    assert not re.search(r"srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML\s*=|document\.write", text)
    assert not re.search(r"localStorage|sessionStorage|indexedDB|console\.|history\.(push|replace)State|useSearchParams|"
                         r"location\.search", code)
    assert "setInterval" not in code                       # 자동 주기 확인 없음(질문 23)


@pytest.mark.parametrize("name", stage6_files())
def test_no_removed_or_submit_calls(name):
    """뺀 기능(짝짓기·연동 건·회계 시스템 연동)과 상신·집행을 부르지 않는다."""
    code = code_only(src(name))
    assert not re.search(r"api\.(submit|approve|sangsin|execute|startUwin|uwin|matchReceipts|addUwinLink|"
                         r"getUnusedReceipts|deleteUnusedReceipts|\w*Pumui\w*|\w*Gyeolui\w*)", code, re.I)
    assert not re.search(r"pumui_record_id|UWIN_LINK|uwinLink", code)
    assert not re.search(r"\btoken\b|password|credential|keyring", code, re.I)


def test_card_number_only_last4():
    """S10: 카드는 끝 4자리만 받는다 — 확인 화면은 넣은 글의 숫자 끝 4자리만 남긴다(전체 번호를 붙여 넣어도
    앞자리는 화면 상태에도 남지 않음). 4자 칸 자르기(maxLength)는 붙여 넣은 번호의 '앞' 4자리를 남겨 쓰지 않는다."""
    text = src("ReceiptReview.tsx")
    assert "last4(e.target.value)" in text
    assert "slice(0, 4)" not in text


def test_derivative_made_in_browser_and_sent_as_pair():
    """3-2-1: 사진은 브라우저가 긴 변 1,600px JPEG 파생본을 만들어 원본과 짝으로(recog). 한 번에 RECEIPT_MAX_FILES장씩."""
    up = src("ReceiptUpload.tsx")
    assert "makeRecogDerivative(file)" in up and "chunk(ok, RECEIPT_MAX_FILES)" in up
    util = src("receiptUtil.ts")
    assert "RECEIPT_RECOG_LONG_SIDE" in util and "'image/jpeg'" in util
    # 파생본은 메모리에서만 — 저장하거나 주소로 만들지 않는다
    assert "createObjectURL" not in code_only(up)


def test_recognition_any_provider_with_guidance():
    # D3(2026-11-20): 영수증 인식은 모든 공급자에서 쓴다 — 409 provider는 '공급자가 정해지지 않음'일 때만
    up = src("ReceiptUpload.tsx")
    assert "isProviderBlocked(error)" in up and "모델 공급자" in up
    assert "온프레미스" not in up and "학내" not in up and "학외" not in up


def test_review_shows_field_marks_and_emptied_fields():
    text = src("ReceiptReview.tsx")
    assert "emphasizedFields(rec, values)" in text
    assert "action: 'confirm'" in text
    assert "receiptFileUrl(eventId, rec.id, true)" in text           # HEIC는 파생본으로 본다


def test_original_delete_goes_through_confirm():
    """원본 지우기(되돌릴 수 없음)는 확인 대화를 거친다. 지우기 함수는 …/originals/delete를 부른다."""
    fns = api_functions_hitting("/originals/delete")
    assert len(fns) == 1, fns
    fn = next(iter(fns))
    callers = [n for n in stage6_files() if f"api.{fn}(" in code_only(src(n))]
    assert callers, f"api.{fn}을 부르는 화면이 없습니다"
    for n in callers:
        assert re.search(r"<\w*Confirm\w*", code_only(src(n))), n


def test_b_css_uses_defined_tokens():
    styles = (SRC / "styles.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[\w-]+)\s*:", styles))
    for css in S6.glob("*.css"):
        used = set(re.findall(r"var\((--[\w-]+)\)", css.read_text(encoding="utf-8")))
        assert used - defined == set(), css.name
