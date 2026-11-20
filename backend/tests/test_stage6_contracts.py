"""6단계(회계 — 영수증 인식) 계약 시험 — docs/stage6-design.md 1-4·5장·7-1·8장, 11-5의 1번(계약 갈래).

2026-11-20 대표 지시로 외부 회계 시스템 연동 계약은 뺐다. 지어낸 값만 쓴다(가상NN, 052-000-0000, example.com,
형식만 맞는 가짜 사업자번호).
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from app import contracts as c
from app import privacy
from app.accounting import meta
from app.accounting import paths as ap
from app.attendee import esign as attendee_esign
from app.docs import store as ds
from app.jobs.manager import view_kind
from app.llm import router
from app.llm.api import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.llm.base import GenRequest, GenResult, ImagePart, Message, ProviderConfig, ProviderError, TextPart
from app.llm.cli import CLIProvider, render_prompt
from app.llm.masking import Masker
from app.llm.openai_compat import OpenAICompatProvider, chat_messages
from app.llm.queue import ProviderQueue
from app.modules import registry
from app.modules.manifest import ModuleManifest, ModuleScreen
from app.privacy import patterns
from app.privacy import purge as pg
from app.privacy import retention

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
NOW = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)


# ---- 등록부(1-4·7-1) ----------------------------------------------------------------------

def test_implemented_stage_stays_1(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    assert registry.IMPLEMENTED_STAGE == 1
    for mid in registry.ACCOUNTING_MODULES:
        m = registry.get(mid)
        assert m.stage == 6 and not m.implemented


def test_accounting_modules_open_only_by_flag(monkeypatch):
    monkeypatch.setenv(registry.ENV_MODULES, "receipts")
    assert registry.get("receipts").implemented
    assert not hasattr(registry, "accounting_enabled") and not hasattr(registry, "uwin_enabled")


def test_accounting_declarations():
    r = registry.get("receipts")
    assert r.screen == "accounting"
    # AI: 영수증은 온프레미스만(질문 24)
    assert r.uses_llm and r.onprem_only and r.external_images_allowed is False and r.handles_personal_data
    assert registry.ACCOUNTING_MODULES == ("receipts",)
    assert registry.get("pumui") is None and registry.get("gyeolui") is None


def test_manifest_defaults_keep_old_modules():
    for m in registry.all_modules():
        if m.id not in ("receipts", "feature_inbox"):   # 7단계 요청 분석도 온프레미스만(stage7-design S10)
            assert m.onprem_only is False
        assert m.external_images_allowed is False   # 어느 모듈도 외부로 이미지를 보내지 않는다
    with pytest.raises(ValidationError):
        ModuleManifest(id="x", name="x", stage=6, onprem_only=True, external_images_allowed=True)


def test_meta_only_artifacts_and_read_direction():
    # 7단계(stage7-design 2-1, 질문 16): 만족도·회고도 메타 요약만
    assert registry.META_ONLY_ARTIFACTS == {"esign", "signin_paper", "receipts", "survey", "retro"}
    # 읽기 방향(2-6): 영수증은 결과보고·회고만 메타로 읽는다. 2단계 글 문서는 회계를 읽지 않는다
    readers = {m.id for m in registry.all_modules() if "receipts" in m.reads_artifacts}
    assert readers == {"report", "retro"}


def test_literals_extended():
    assert "accounting" in get_args(ModuleScreen)
    assert "accounting" in get_args(c.JobKind) and "uwin_session" not in get_args(c.JobKind)
    assert view_kind("accounting") == "accounting" and view_kind("uwin_session") == "doc"
    assert "영수증·증빙" in get_args(c.RetainedItem.model_fields["kind"].annotation)
    new = {"쪼개기", "카드 사용", "사업자번호", "공급받는자", "영수증 합계", "거래일", "승인번호", "영수증 중복",
           "적격증빙", "개인카드", "지급용 영수증", "영수증 파일", "영수증 필수값"}
    assert new <= set(get_args(c.FindingKind))
    gone = {"엔진 점검", "품의 분류", "산출내역", "예산행", "잔액", "이중 품의", "사후 품의", "구매요구", "품의 기록",
            "결의 대조", "필수첨부", "결의 완결일", "묶음 바뀜"}
    assert not gone & set(get_args(c.FindingKind))
    assert set(c.ACCOUNTING_INPUTS) == set(registry.ACCOUNTING_MODULES)


# ---- 일정(8장) ------------------------------------------------------------------------------

def _tasks():
    return {t.key: t for m in registry.all_modules() for t in m.schedule}


def test_schedule_new_tasks_and_links():
    t = _tasks()
    assert len(t) == 37   # 7단계 2개 포함(stage7-design 7장)
    assert not {"pumui", "pumui_submit", "gyeolui", "gyeolui_submit"} & set(t)
    for task in t.values():
        assert not {"pumui", "pumui_submit", "gyeolui", "gyeolui_submit"} & set(task.depends_on), task.key
        assert "품의" not in task.note and "품의" not in task.title, task.key
    rc = t["receipts_collect"]
    assert rc.offset_days == 2 and rc.module == "receipts" and not rc.human_only and rc.depends_on == ["event_day"]
    assert t["banner_order"].depends_on == ["promo", "banner_items"]
    assert "영수증·증빙 원본" in t["privacy_purge"].note
    assert "receipts_collect" in t["result_report"].depends_on and "receipts_collect" in t["retro_finalize"].depends_on


def test_schedule_old_states_of_removed_tasks_are_ignored():
    from app.contracts import ScheduleFile, TaskState
    from app.schedule.planner import plan
    from tests.test_schedule import make_event
    ev = make_event(date(2026, 12, 4))
    # 옛 행사의 schedule.json에 뺀 업무 상태가 남아 있어도 일정표는 뜬다
    sf = ScheduleFile(tasks={"pumui": TaskState(status="완료"), "gyeolui": TaskState(status="진행 중")})
    v = plan(ev, sf, date(2026, 11, 6), set())
    keys = [p.key for p in v.tasks]
    assert "pumui" not in keys and "gyeolui" not in keys and len(keys) == 37


# ---- 설정·옛 파일 호환 -------------------------------------------------------------------------

def test_old_settings_json_loads_with_accounting_defaults():
    old = {"events_root": None, "profile": {"name": "가상01"}, "engines": {"uwin_mcp_path": "/x"},
           "accounting": {"dept_code": "12345", "match_window": [-7, 3], "call_timeout_s": 300}}
    s = c.Settings.model_validate(old)
    a = s.accounting
    assert a.receipt_window == (-30, 7) and a.org_biz_nos == []
    assert set(c.AccountingSettings.model_fields) == {"org_biz_nos", "receipt_window"}
    assert "uwin_mcp_path" not in c.EngineSettings.model_fields
    again = c.Settings.model_validate_json(s.model_dump_json())
    assert again.accounting == a


def test_accounting_settings_validation():
    a = c.AccountingSettings(org_biz_nos=["000-00-00000"])
    assert a.org_biz_nos == ["0000000000"]
    for bad in ({"org_biz_nos": ["123-45"]}, {"receipt_window": (7, -30)}):
        with pytest.raises(ValidationError):
            c.AccountingSettings(**bad)


def test_old_stage3_5_files_still_read():
    ev = c.SigninEvidence.model_validate({"funding": "가상사업", "marked_at": NOW.isoformat()})
    assert ev.paper_only is False
    item = c.RetainedItem.model_validate({"path": "signin/x.pdf", "basis": "b", "unused": True})
    assert item.kind == "서명부" and item.root == "retained" and "unused" not in item.model_dump()
    s = c.EsignArtifactSummary.model_validate({"page_id": "", "signed": 0})
    assert s.mixed_with_paper is False and s.summary_sha256 is None
    assert "pumui_types" not in c.BundleOptions.model_fields
    assert c.BundleOptions.model_validate({"pumui_types": {"다과비": ["커피"]}}) == c.BundleOptions()


# ---- 영수증 추출 계약(재실측 S1~S8) ---------------------------------------------------------------

def test_receipt_doc_type_is_ten_receipt_kinds():
    docs = set(get_args(c.ReceiptDocType))
    assert len(docs) == 10 and docs < set(get_args(c.EvidenceKind)) and len(get_args(c.EvidenceKind)) == 16
    assert not {"photo", "minutes", "quote"} & docs
    assert c.QUALIFIED_DOC_TYPES < docs and len(c.QUALIFIED_DOC_TYPES) == 7
    with pytest.raises(ValidationError):
        c.ReceiptExtract(doc_type="photo")


def test_receipt_schema_matches_model():
    """손으로 쓴 strict 스키마(S8)와 pydantic 모델의 칸 이름·enum이 같다."""
    sch = c.RECEIPT_EXTRACT_SCHEMA
    assert sch["additionalProperties"] is False
    assert set(sch["properties"]) == set(c.ReceiptExtract.model_fields) == set(sch["required"])
    line = sch["properties"]["lines"]["items"]
    assert line["additionalProperties"] is False
    assert set(line["properties"]) == set(c.ReceiptLine.model_fields) == set(line["required"])
    assert set(sch["properties"]["doc_type"]["enum"]) - {None} == set(get_args(c.ReceiptDocType))
    for name in ("cash_receipt_purpose", "receipt_or_claim"):
        ann = c.ReceiptExtract.model_fields[name].annotation
        lit = next(a for a in get_args(ann) if a is not type(None))
        assert set(sch["properties"][name]["enum"]) - {None} == set(get_args(lit))
    # 시간대를 붙이는 date-time 형식을 쓰지 않는다(S2)
    assert '"format"' not in json.dumps(sch)
    assert "time_known" not in c.ReceiptExtract.model_fields and "issued_at" not in c.ReceiptExtract.model_fields


@pytest.mark.parametrize("raw,want", [
    ("2026-11-12", "2026-11-12"), ("2026.11.2", "2026-11-02"), ("2026/11/12", "2026-11-12"),
    ("2026-10-28T00:00:00.000Z", "2026-10-28"),          # Z(UTC)를 한국 시각으로 바꾸지 않는다 — 9시간 밀림 방지
    ("2026-11-12T19:42:08+09:00", "2026-11-12"), ("2026-02-30", None), ("11월 14일", None), (None, None),
])
def test_receipt_issued_date_normalized_without_timezone(raw, want):
    assert c.ReceiptExtract(issued_date=raw).issued_date == want


@pytest.mark.parametrize("raw,want", [("19:42", "19:42"), ("9:05:07", "09:05:07"), ("25:00", None), ("오후 3시", None)])
def test_receipt_issued_time(raw, want):
    assert c.ReceiptExtract(issued_time=raw).issued_time == want


def test_card_last4_only_in_contract():
    """S10: 모델이 전체 카드번호를 돌려줘도 계약에는 끝 4자리만 남는다."""
    for raw in ("1234-5678-9012-3456", "1234 56** **** 3456", "****3456", "3456"):
        assert c.ReceiptExtract(card_last4=raw).card_last4 == "3456"
    assert c.ReceiptExtract(card_last4="12").card_last4 is None
    dumped = c.ReceiptExtract(card_last4="1234-5678-9012-3456").model_dump_json()
    assert "1234" not in dumped and "5678" not in dumped


def test_digits_only_keys():
    assert c.digits_only("000-00-00000") == "0000000000"
    assert c.digits_only("20261114-41000000-00000001") == "202611144100000000000001"
    assert c.digits_only("１２３") == "123" and c.digits_only(None) == ""


def test_receipt_record_paths_and_ids():
    base = dict(kind="card_slip", uploaded_at=NOW)
    r = c.ReceiptRecord(id="rc_abcdef", file="receipts/rc_abcdef.jpg",
                        recog_file="private/outputs/receipts/recog/rc_abcdef.jpg", **base)
    assert r.status == "uploaded" and r.method == "none"
    for bad in (dict(id="rc_abcdef", file="receipts/../x.jpg"), dict(id="rc_abcdef", file="/tmp/rc_abcdef.jpg"),
                dict(id="rc_abcdef", file="receipts/rc_other1.jpg"), dict(id="../x"),
                dict(id="rc_abcdef", field_state={"holder_name": "ai"}),
                dict(id="rc_abcdef", recog_file="private/roster/roster.json")):
        with pytest.raises(ValidationError):
            c.ReceiptRecord(**{**base, **bad})
    gone = c.ReceiptRecord(id="rc_link01", **base)      # 원본을 지운 기록(파일 없음)
    assert gone.file is None
    assert not {"origin", "pumui_record_id"} & set(c.ReceiptRecord.model_fields)


def test_receipt_contract_has_no_personal_fields():
    """S10: 소지자·대표자 이름, 현금영수증 식별번호, 배달 주소·연락처 칸이 계약에 없다."""
    names = set(c.ReceiptExtract.model_fields) | set(c.ReceiptRecord.model_fields)
    for bad in ("holder", "holder_name", "owner_name", "representative", "phone", "address", "card_no",
                "card_number", "identity_no"):
        assert bad not in names


def _field_names(model, seen=None) -> set[str]:
    seen = seen or set()
    out: set[str] = set()
    for name, f in model.model_fields.items():
        out.add(name)
        for a in [f.annotation, *get_args(f.annotation), *(x for g in get_args(f.annotation) for x in get_args(g))]:
            if isinstance(a, type) and issubclass(a, c.BaseModel) and a not in seen:
                seen.add(a)
                out |= _field_names(a, seen)
    return out


def test_disk_models_have_no_balance_token_or_raw():
    """S2·S5: 디스크에 쓰는 영수증·설정 모델에 잔액·rowId·raw·토큰 칸이 없다."""
    for model in (c.ReceiptRecordsFile, c.AccountingSettings):
        names = _field_names(model)
        for bad in ("balance", "row_id", "rowid", "row_ref", "raw", "token", "budget_rows"):
            assert bad not in names, (model.__name__, bad)


def test_removed_contracts_are_gone():
    for name in ("PumuiRecord", "PumuiRecordsFile", "PumuiDraft", "PumuiInputs", "PumuiSnapshot", "PumuiSaveRequest",
                 "PumuiArtifactSummary", "GyeoluiPrep", "GyeoluiInputs", "GyeoluiArtifactSummary", "UwinCheck",
                 "AttachmentCheck", "BudgetRowCandidate", "BudgetItemRef", "PUMUI_RECORD_ID_RE"):
        assert not hasattr(c, name), name
    assert set(get_args(c.AccountingModule)) == {"receipts"} and set(c.ACCOUNTING_INPUTS) == {"receipts"}
    assert "check" not in c.AccountingView.model_fields


# ---- 카드번호 형태·가림(2-7, S10) ---------------------------------------------------------------

@pytest.mark.parametrize("text", ["1234-5678-9012-3456", "1234 5678 9012 3456", "1234567890123456",
                                  "1234-56**-****-3456"])
def test_card_pattern_masks_unrestorable(text):
    m = Masker()
    out = m.mask(f"카드 {text} 결제")
    assert out == "카드 [카드] 결제" and m.counts == {"카드": 1}
    m.assert_clean(out)
    assert m.unmask(out) == out   # 복원하지 않는다
    assert patterns.has_card_number(text)


def test_card_pattern_edges_and_last4():
    assert not patterns.has_card_number("1234-5678-9012-345")       # 15자리
    assert not patterns.has_card_number("1234-5678 9012-3456")      # 구분자가 섞임
    assert not patterns.has_card_number("12345678901234567")        # 17자리의 일부
    assert patterns.card_last4("1234-56**-****-3456") == "3456" and patterns.card_last4("**") is None
    m = Masker(["가상01"])
    out = m.mask("가상01 052-000-0000 1234-5678-9012-3456")
    assert out == "[이름1] [전화1] [카드]"


# ---- LLM 메시지 이미지 부분(1-4·S9) ---------------------------------------------------------------

IMG = ImagePart(media_type="image/jpeg", data_b64="QUJD")


def test_message_str_path_unchanged():
    req = GenRequest(system="지시", messages=[Message(role="user", content="글")])
    assert chat_messages(req) == [{"role": "system", "content": "지시"}, {"role": "user", "content": "글"}]
    m = req.messages[0]
    assert m.text() == "글" and not m.has_image and isinstance(m.content, str)


def test_message_parts_serialize_to_openai_image_url():
    msg = Message(role="user", content=[TextPart(text="영수증을 읽어라"), IMG])
    body = chat_messages(GenRequest(messages=[msg]))
    assert body[0]["content"] == [{"type": "text", "text": "영수증을 읽어라"},
                                  {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}]
    assert msg.has_image and msg.text() == "영수증을 읽어라"
    assert "QUJD" not in repr(IMG)   # 이미지 값은 repr·로그에 내지 않는다
    masked = msg.map_text(lambda t: t.replace("영수증", "[X]"))
    assert masked.content[0].text == "[X]을 읽어라" and masked.content[1] == IMG
    with pytest.raises(ValidationError):
        ImagePart(media_type="image/heic", data_b64="QUJD")


def test_cli_and_api_providers_refuse_images():
    req = GenRequest(messages=[Message(role="user", content=[TextPart(text="x"), IMG])])
    for prov in (AnthropicProvider(ProviderConfig(id="a", kind="api_anthropic", model="m"), "k"),
                 OpenAIProvider(ProviderConfig(id="o", kind="api_openai", model="m"), "k"),
                 GeminiProvider(ProviderConfig(id="g", kind="api_gemini", model="m"), "k")):
        with pytest.raises(ProviderError, match="이미지"):
            prov.build_body(req)
    # 글 부분만 있는 목록은 글로 펼친다
    txt = GenRequest(messages=[Message(role="user", content=[TextPart(text="가"), TextPart(text="나")])])
    assert render_prompt(txt, include_system=False) == "가\n\n나"


async def test_cli_provider_refuses_image_before_running():
    prov = CLIProvider(ProviderConfig(id="c", kind="cli_claude"))
    req = GenRequest(messages=[Message(role="user", content=[IMG])])
    with pytest.raises(ProviderError, match="이미지"):
        await prov.generate(req)


class _Fake:
    def __init__(self, config):
        self.config, self.seen = config, []

    async def generate(self, r: GenRequest) -> GenResult:
        self.seen.append(r)
        return GenResult(text="{}", parsed={}, model="fake")

    async def check(self):
        raise AssertionError


ONPREM = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://10.0.0.5:8000/v1")
EXT_COMPAT = ProviderConfig(id="far", kind="openai_compat", base_url="https://llm.example.com/v1")
EXT_CLI = ProviderConfig(id="claude", kind="cli_claude")


@pytest.fixture
def fakes(monkeypatch):
    made: list[_Fake] = []

    def _make(config, secret):
        made.append(_Fake(config))
        return made[-1]

    monkeypatch.setattr(router, "make_provider", _make)
    return made


def _settings(default: str, **kw) -> c.Settings:
    return c.Settings(providers=[ONPREM, EXT_COMPAT, EXT_CLI], default_provider=default, **kw)


def _img_req() -> GenRequest:
    return GenRequest(messages=[Message(role="user", content=[TextPart(text="가상01 052-000-0000"), IMG])],
                      module_id="receipts")


async def test_router_refuses_external_image_before_any_call(fakes):
    """S9: 외부 공급자 + 이미지 → 작업 시작 전 거부. 키도 읽지 않고 요청 0."""
    asked: list[str] = []
    for pid in ("far", "claude"):
        with pytest.raises(ProviderError):
            await router.generate(_settings(pid), "receipts", _img_req(), secret_getter=lambda p: asked.append(p),
                                  queue=ProviderQueue())
    assert fakes == [] and asked == []
    # 모듈을 모르는 이미지 요청도 외부로 보내지 않는다
    with pytest.raises(ProviderError, match="학외"):
        router.check_images(EXT_COMPAT, None, _img_req())
    with pytest.raises(ProviderError, match="OpenAI 호환"):
        router.check_images(EXT_CLI, "notice", _img_req())


async def test_router_sends_image_to_onprem_unmasked(fakes):
    out = await router.generate(_settings("dgx"), "receipts", _img_req(), secret_getter=lambda p: None,
                                queue=ProviderQueue())
    sent = fakes[0].seen[0]
    assert out.provider_id == "dgx" and sent.messages[0].content[1] == IMG


async def test_receipts_text_request_onprem_only(fakes):
    """S9: receipts는 PDF 글 요청도 외부로 0건 — 지어낸 대표자 이름·주소가 든 글."""
    req = GenRequest(messages=[Message(role="user", content="대표 가상02 울산시 가상구 가상로 1")], module_id="receipts")
    for pid in ("far", "claude"):
        with pytest.raises(ProviderError, match="온프레미스"):
            await router.generate(_settings(pid), "receipts", req, secret_getter=lambda p: None, queue=ProviderQueue())
    assert fakes == []
    # 모듈별 지정이 외부여도 막는다
    with pytest.raises(ProviderError):
        router.resolve(_settings("dgx", module_providers={"receipts": "far"}), "receipts")
    # 외부 허용 모듈(안내 문안)은 글 요청을 외부로 보낼 수 있다(결정 14)
    assert router.resolve(_settings("claude"), "notice").id == "claude"


async def test_router_masks_only_text_parts_when_images_allowed(fakes, monkeypatch):
    """Masker는 글 부분만 지난다. 이미지 부분은 그대로(외부 허용 모듈이 생겨도 이미지는 가리지 않음)."""
    allowed = ModuleManifest(id="imgok", name="시험", stage=6, external_images_allowed=True)
    monkeypatch.setattr(router, "_manifest", lambda mid: allowed if mid == "imgok" else registry.get(mid))
    req = GenRequest(messages=[Message(role="user", content=[TextPart(text="가상01 1234-5678-9012-3456"), IMG])])
    out = await router.generate(_settings("far"), "imgok", req, names=["가상01"], secret_getter=lambda p: None,
                                queue=ProviderQueue())
    sent = fakes[0].seen[0].messages[0]
    assert sent.content[0].text == "[이름1] [카드]" and sent.content[1] == IMG
    assert out.masked_counts == {"이름": 1, "카드": 1}


# ---- 메타 요약 디스패처(2-6·7-1) -----------------------------------------------------------------

MERCHANT, APPROVAL = "가상상회", "41000000"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_accounting(folder: Path) -> None:
    ex = c.ReceiptExtract(doc_type="card_slip", merchant=MERCHANT, supplier_biz_no="000-00-00000",
                          approval_no=APPROVAL, total=48000, card_last4="9999")
    rr = c.ReceiptRecordsFile(records=[
        c.ReceiptRecord(id="rc_aaaaaa", file="receipts/rc_aaaaaa.jpg", kind="card_slip", uploaded_at=NOW,
                        extracted=ex, confirmed=ex, status="confirmed"),
        c.ReceiptRecord(id="rc_bbbbbb", file="receipts/rc_bbbbbb.jpg", kind="photo", uploaded_at=NOW,
                        status="uploaded"),
        c.ReceiptRecord(id="rc_cccccc", file="receipts/rc_cccccc.pdf", kind="quote", uploaded_at=NOW,
                        status="excluded"),
    ])
    _write(ap.receipts_records_path(folder), rr.model_dump_json())
    for name in ("rc_aaaaaa.jpg", "rc_bbbbbb.jpg", "rc_cccccc.pdf"):
        (ap.receipts_dir(folder)).mkdir(parents=True, exist_ok=True)
        (ap.receipts_dir(folder) / name).write_bytes(b"fake-" + name.encode())


def test_meta_empty_folder_has_no_hash(tmp_path):
    for mid in ("signin_paper", "esign", "receipts"):
        s = meta.read_artifact_meta(tmp_path, mid)
        assert s.summary_sha256 is None, mid
        assert ds.has_current(mid) and ds.artifact_sha(tmp_path, mid) is None
    for mid in ("plan", "roster", "pumui", "gyeolui"):
        with pytest.raises(ValueError):
            meta.read_artifact_meta(tmp_path, mid)
    assert not ds.has_current("roster")   # 명단은 여전히 바뀜 근거가 아니다


def test_meta_summaries_without_values(tmp_path):
    _seed_accounting(tmp_path)
    r = meta.read_artifact_meta(tmp_path, "receipts")
    assert r.count == 2 and r.confirmed == 1 and r.confirmed_total == 48000 and r.by_kind == {"card_slip": 1, "photo": 1}
    dumped = r.model_dump_json()
    for leak in (MERCHANT, APPROVAL, "9999", "0000000000", "rc_"):
        assert leak not in dumped, leak
    assert r.summary_sha256 == meta.summary_digest(r) and len(r.summary_sha256) == 64


def test_artifact_hash_changes_with_summary_only(tmp_path):
    _seed_accounting(tmp_path)
    before = ds.artifact_sha(tmp_path, "receipts")
    assert before == meta.summary_sha(tmp_path, "receipts")
    # 같은 내용을 다시 쓰면(들여쓰기만 다름) 해시가 그대로다
    path = ap.receipts_records_path(tmp_path)
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")), indent=4), encoding="utf-8")
    assert ds.artifact_sha(tmp_path, "receipts") == before
    rr = c.ReceiptRecordsFile.model_validate_json(path.read_text(encoding="utf-8"))
    rr.records[1].status = "confirmed"
    path.write_text(rr.model_dump_json(), encoding="utf-8")
    assert ds.artifact_sha(tmp_path, "receipts") != before
    # 깨진 파일도 화면은 뜨고 바뀜은 알 수 있다
    path.write_text("{깨짐", encoding="utf-8")
    broken = meta.read_artifact_meta(tmp_path, "receipts")
    assert broken.count == 0 and broken.summary_sha256 and broken.summary_sha256 != before


def test_stale_detects_meta_artifact_change(tmp_path):
    """docs/stale은 artifact_hashes의 메타 요약 해시가 바뀌면 바뀜으로 본다(기존 has_current 갈래)."""
    from app.docs import stale
    _seed_accounting(tmp_path)
    m = c.ArtifactMeta(module_id="report", created_at=NOW, files=[], field_hashes={},
                       artifact_hashes={"receipts": ds.artifact_sha(tmp_path, "receipts") or "",
                                        "esign": ds.artifact_sha(tmp_path, "esign") or ""})
    assert stale._artifacts_stale(tmp_path, m) == []
    rr = c.ReceiptRecordsFile.model_validate_json(ap.receipts_records_path(tmp_path).read_text(encoding="utf-8"))
    rr.records[1].status = "confirmed"
    _write(ap.receipts_records_path(tmp_path), rr.model_dump_json())
    assert stale._artifacts_stale(tmp_path, m) == ["receipts"]


def test_signin_summary(tmp_path):
    base = privacy.retained_dir(tmp_path) / "signin"
    base.mkdir(parents=True)
    (base / "signin_x.pdf").write_bytes(b"%PDF-fake")
    ev = c.SigninEvidence(funding="가상사업", marked_at=NOW, scan_files=["signin/signin_x.pdf", "signin/없음.pdf",
                                                                          "../../outputs/x.pdf"],
                          completed_on=date(2026, 12, 1))
    _write(ap.inputs_path(tmp_path, "signin_paper"), c.SigninInputs(evidence=ev).model_dump_json())
    s = meta.read_artifact_meta(tmp_path, "signin_paper")
    assert s.evidence and s.scan_count == 1 and s.files == ["private/retained/signin/signin_x.pdf"]
    assert s.completed_on == date(2026, 12, 1) and s.retain_until == date(2032, 3, 1) and s.paper_only is False
    assert s.summary_sha256 and "가상01" not in s.model_dump_json()
    # 증빙 표시 없는 입력: 요약은 비었지만 해시는 있다(입력 파일이 있음)
    _write(ap.inputs_path(tmp_path, "signin_paper"), c.SigninInputs().model_dump_json())
    s2 = meta.read_artifact_meta(tmp_path, "signin_paper")
    assert s2.evidence is False and s2.summary_sha256 and s2.summary_sha256 != s.summary_sha256


def test_esign_summary_mixed_and_completed(tmp_path):
    ev = c.EsignEvidence(funding="가상사업", funding_kind="교비", purpose="evidence", mixed_with_paper=True,
                         completed_on=date(2027, 1, 10))
    _write(tmp_path / "outputs" / "esign" / "inputs.json", c.EsignInputs(evidence=ev).model_dump_json())
    s = meta.read_artifact_meta(tmp_path, "esign")
    assert s.mixed_with_paper is True and s.completed_on == date(2027, 1, 10)
    assert s.summary_sha256 == meta.summary_digest(s)
    assert attendee_esign.artifact_summary(tmp_path).summary_sha256 == s.summary_sha256


# ---- 보존 사슬·삭제(2-7·2-8, 질문 28) --------------------------------------------------------------

def test_receipts_listed_as_retained_without_expiry(tmp_path):
    _seed_accounting(tmp_path)
    items = {(i.root, i.path): i for i in retention.list_retained(tmp_path)}
    for name in ("rc_aaaaaa.jpg", "rc_bbbbbb.jpg", "rc_cccccc.pdf"):   # 확정·미확정·제외 모두 같은 규칙
        it = items[("receipts", name)]
        assert it.kind == "영수증·증빙" and it.completed_on is None and it.retain_until is None
    # receipts 원본의 완결일은 보존 화면에서 넣지 않는다 — resolve가 찾지 않는다
    with pytest.raises(FileNotFoundError):
        retention.resolve(tmp_path, "rc_aaaaaa.jpg")


def test_completed_on_comes_from_evidence_form_or_person(tmp_path):
    """서명부 스캔본의 완결일: 사람이 보존 화면에 넣은 값 → 서명부 증빙 폼의 완결일. 다른 모듈에서 받아 오지 않는다."""
    base = privacy.retained_dir(tmp_path) / "signin"
    base.mkdir(parents=True)
    (base / "a.pdf").write_bytes(b"%PDF")
    (base / "b.pdf").write_bytes(b"%PDF")
    ev = c.SigninEvidence(funding="가상사업", marked_at=NOW, completed_on=date(2026, 1, 5))
    _write(ap.inputs_path(tmp_path, "signin_paper"), c.SigninInputs(evidence=ev).model_dump_json())
    # 옛 결의 준비 파일이 남아 있어도 읽지 않는다
    _write(ap.inputs_path(tmp_path, "gyeolui"), json.dumps({"preps": [{"record_id": "pm_aaaaaa",
                                                                        "completed_on": "2026-12-20"}]}))
    retention.set_completed_on(tmp_path, "signin/b.pdf", date(2026, 3, 3))
    items = {i.path: i for i in retention.list_retained(tmp_path)}
    assert items["signin/a.pdf"].completed_on == date(2026, 1, 5)     # 증빙 폼 값
    assert items["signin/b.pdf"].completed_on == date(2026, 3, 3)     # 사람이 넣은 값이 가장 앞


def test_full_purge_and_expiry_keep_receipts(tmp_path):
    _seed_accounting(tmp_path)
    (tmp_path / "private" / "outputs" / "receipts" / "recog").mkdir(parents=True)
    (tmp_path / "private" / "outputs" / "receipts" / "recog" / "rc_aaaaaa.jpg").write_bytes(b"x")
    pg.purge(tmp_path, list(pg.ALL_SCOPES), now=NOW)
    left = sorted(p.name for p in ap.receipts_dir(tmp_path).iterdir())
    assert left == ["rc_aaaaaa.jpg", "rc_bbbbbb.jpg", "rc_cccccc.pdf"]          # 전체 삭제 제외
    assert not (tmp_path / "private" / "outputs" / "receipts").exists()       # 파생본은 private/outputs 범위
    assert any("receipts/ 파일 3개" in k for k in retention.kept_summary(tmp_path))
    # 영수증 원본은 만료 삭제에도 들지 않는다 — 사람이 영수증 화면에서 지운다
    assert retention.remove_expired(tmp_path, date(2100, 1, 1)) == 0
    items = pg.items(tmp_path, today=date(2100, 1, 1))
    assert not any(i.scope == pg.SCOPE_RETAINED_EXPIRED for i in items)
    left = sorted(p.name for p in ap.receipts_dir(tmp_path).iterdir())
    assert left == ["rc_aaaaaa.jpg", "rc_bbbbbb.jpg", "rc_cccccc.pdf"]


# ---- 프런트 계약 --------------------------------------------------------------------------------

def test_frontend_types_cover_stage6_contract():
    api = (FRONT / "api.ts").read_text(encoding="utf-8")
    body = api[api.index("export interface AccountingSettings"):]
    body = body[:body.index("\n}\n")]
    for f in c.AccountingSettings.model_fields:
        assert f"  {f}:" in body, f
    assert "accounting?: AccountingSettings" in api
    ri = api[api.index("export interface RetainedItem"):]
    ri = ri[:ri.index("\n}\n")]
    for f in c.RetainedItem.model_fields:
        assert f"  {f}" in ri, f
    assert "'영수증·증빙'" in ri
    assert "case 'accounting'" in api and "/accounting/" in api
