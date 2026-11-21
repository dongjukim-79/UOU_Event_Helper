"""2단계 A0·A(계약) 시험 — 목록 skipped, 스키마 2, 계약 모델 기본값, 모듈 선언·공개 플래그, 요청 단위 timeout(정밀 모드 thinking은 2026-11-20 D6로 없앰).

값은 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import get_args

import httpx
import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app import settings as settings_mod
from app.contracts import (
    DOC_INPUTS, ArtifactMeta, ArtifactView, BundleOptions, CheckOptions, FindingKind, GenerationRecord,
    PlanInputs, Settings, VenueInputs,
)
from app.events.errors import NewerSchema
from app.events.schema import SCHEMA_VERSION, BudgetItem, Event, EventInput, ProgramItem
from app.events.store import EventStore, migrate
from app.llm import cli as cli_mod
from app.llm.api import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.llm.base import GenRequest, Message, ProviderConfig
from app.llm.cli import CLIProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.main import HEADER, create_app
from app.modules import registry

TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"

EVENT = {
    "title": "가상 공유회",
    "kind": "공유회",
    "starts_at": "2026-12-04T14:00:00+09:00",
    "ends_at": "2026-12-04T17:00:00+09:00",
    "venue": {"name": "가상관 101호", "kind": "강의실"},
    "audience": {"description": "교직원", "capacity": 40},
    "program": [
        {"start": "14:00", "end": "14:10", "title": "개회", "owner": "",
         "section": "1부", "note": "마이크 2개", "affiliation": "", "topic": ""},
        {"start": "14:10", "end": "14:40", "title": "발표", "owner": "",
         "section": "1부", "note": "", "affiliation": "가상학과", "topic": "가상 주제"},
    ],
    "budget": {"source": "가상사업비", "items": [
        {"name": "다과비", "unit_price": 5000, "quantity": 40, "unit": "명",
         "category": "회의비", "basis": "1인 1회"},
    ]},
}


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        self.data.pop((service, username), None)


@pytest.fixture(autouse=True)
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "events"
    d.mkdir()
    return d


@pytest.fixture
def client(tmp_path: Path, root: Path) -> TestClient:
    cfg = tmp_path / "config"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    app.state.today = lambda: date(2026, 11, 2)
    return TestClient(app, base_url=BASE, headers={HEADER: TOKEN})


def v1_event_json(eid: str = "e_V1") -> dict:
    """1단계 앱이 저장한 모양(새 필드 없음)."""
    return {
        "schema_version": 1, "id": eid, "revision": 3, "title": "옛 행사", "kind": "세미나",
        "starts_at": "2026-12-10T10:00:00+09:00",
        "program": [{"start": "10:00", "end": None, "title": "개회", "owner": "사회"}],
        "budget": {"source": "", "items": [{"name": "다과", "unit_price": 3000, "quantity": 10,
                                            "unit": "명", "note": ""}]},
        "created_at": "2026-11-01T09:00:00+09:00", "updated_at": "2026-11-01T09:00:00+09:00",
    }


def write_folder(root: Path, name: str, content: str) -> None:
    (root / name).mkdir()
    (root / name / "event.json").write_text(content, encoding="utf-8")


# ---- 스키마 2 ------------------------------------------------------------------

def test_schema_version_is_2_and_new_fields_default():
    assert SCHEMA_VERSION == 2
    b = BudgetItem(name="다과", unit_price=1, quantity=1)
    assert (b.category, b.basis) == ("", "")
    p = ProgramItem(start="09:00", title="개회")
    assert (p.section, p.note, p.affiliation, p.topic) == ("", "", "", "")


def test_migrate_v1_to_v2_fills_keys_and_keeps_values():
    raw = v1_event_json()
    out = migrate(raw)
    assert out["schema_version"] == 2
    assert out["budget"]["items"][0] == {"name": "다과", "unit_price": 3000, "quantity": 10, "unit": "명",
                                         "note": "", "category": "", "basis": ""}
    assert out["program"][0]["owner"] == "사회" and out["program"][0]["section"] == ""
    assert raw["schema_version"] == 1 and "category" not in raw["budget"]["items"][0]   # 원본 dict는 그대로
    Event.model_validate(out)


def test_migrate_keeps_odd_shapes_for_validation():
    out = migrate({"schema_version": 1, "id": "e_x", "budget": {"items": "이상한 값"}, "program": None})
    assert out["budget"]["items"] == "이상한 값" and out["program"] is None


def test_migrate_newer_and_bad_versions():
    with pytest.raises(NewerSchema) as ei:
        migrate({"schema_version": 3})
    assert ei.value.version == 3 and isinstance(ei.value, ValueError)
    for bad in (0, "2", True):
        with pytest.raises(ValueError):
            migrate({"schema_version": bad})


def test_v1_folder_read_then_saved_as_v2(root):
    write_folder(root, "2026-12-10_옛 행사", json.dumps(v1_event_json(), ensure_ascii=False))
    store = EventStore(root)
    ev, name = store.get("e_V1")
    assert ev.schema_version == 2 and ev.budget.items[0].category == ""
    data = EventInput.model_validate({**ev.model_dump(), "budget": {"items": [
        {"name": "다과", "unit_price": 3000, "quantity": 10, "category": "회의비", "basis": "1회"}]}})
    store.update(ev.id, data, ev.revision)
    saved = json.loads((root / name / "event.json").read_text(encoding="utf-8"))
    assert saved["schema_version"] == 2
    assert saved["budget"]["items"][0]["category"] == "회의비" and saved["budget"]["items"][0]["basis"] == "1회"


# A0(목록 skipped·needs_update) 시험은 test_a0_list_skipped.py — A0 패치에 따로 담으려고 나눴다.

def test_create_uses_settings_default_bundle(tmp_path, root):
    cfg = tmp_path / "config2"
    cfg.mkdir()
    settings_mod.save(Settings(events_root=str(root), default_bundle="우리-부서"), cfg)
    app = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    c = TestClient(app, base_url=BASE, headers={HEADER: TOKEN})
    assert c.post("/api/events", json=EVENT).json()["event"]["template_bundle"] == "우리-부서"
    explicit = c.post("/api/events", json={**EVENT, "template_bundle": "example-default"}).json()
    assert explicit["event"]["template_bundle"] == "example-default"


def test_api_roundtrip_keeps_new_fields(client):
    created = client.post("/api/events", json=EVENT).json()
    ev = created["event"]
    assert ev["schema_version"] == 2
    assert ev["budget"]["items"][0]["category"] == "회의비"
    assert ev["program"][1]["topic"] == "가상 주제" and ev["program"][0]["note"] == "마이크 2개"
    data = {k: v for k, v in ev.items()
            if k not in ("schema_version", "id", "revision", "created_at", "updated_at")}
    data["title"] = "가상 공유회 수정"
    r = client.put(f"/api/events/{ev['id']}", json={"revision": ev["revision"], "data": data})
    assert r.status_code == 200, r.text
    got = r.json()["event"]
    assert got["budget"]["items"][0]["basis"] == "1인 1회" and got["program"][1]["affiliation"] == "가상학과"


# ---- 계약 모델 ---------------------------------------------------------------

def test_old_meta_and_settings_read_with_defaults():
    meta = ArtifactMeta.model_validate({"module_id": "plan", "created_at": "2026-11-01T09:00:00+09:00",
                                        "files": ["a.md"], "field_hashes": {}})
    assert meta.current_file == "document.md" and meta.generations == [] and meta.exports == []
    assert meta.generated_sha256 is None and meta.findings == []
    view = ArtifactView(module_id="plan", module_name="계획서(안)", created_at=meta.created_at,
                        files=[])
    assert view.user_edited is False and view.finding_counts == {}
    s = Settings.model_validate({"events_root": None})
    assert s.default_bundle == "example-default" and "precise_provider" not in Settings.model_fields   # D6
    assert s.exporter.node_path is None and s.exporter.font_dirs == []


def test_meta_with_generation_roundtrip():
    rec = GenerationRecord(id="g_1", created_at="2026-11-16T10:00:00+09:00", file="generations/g_1.md",
                           sha256="0" * 64, llm_s=12.5)
    meta = ArtifactMeta(module_id="plan", created_at=rec.created_at, files=[], field_hashes={},
                        generations=[rec])
    again = ArtifactMeta.model_validate_json(meta.model_dump_json())
    assert again.generations[0].llm_s == 12.5 and again.generations[0].queue_wait_s == 0.0


def test_bundle_options_defaults_are_independent():
    a, b = BundleOptions(), BundleOptions()
    assert a.numbering[:2] == ["1.", "가."] and a.total_row == "bottom" and a.font_fallback == "신명조"
    assert a.money_hangul == {"coop_letter": True, "plan": True, "in_tables": False}
    a.money_hangul["plan"] = False
    a.numbering.append("x")
    assert b.money_hangul["plan"] is True and "x" not in b.numbering


def test_doc_inputs_cover_stage2_documents():
    stage2 = {m.id for m in registry.all_modules() if m.stage == 2}
    # 3단계 안내 문안(doc_kind='message')·7단계 결과보고(ReportInputs, stage7-design 6-1)도 글 문서 입력을 쓴다
    assert set(DOC_INPUTS) == stage2 | {"notice", "report"}
    for model in DOC_INPUTS.values():
        model()                                            # 모두 빈 입력으로 만들 수 있다
    assert VenueInputs().applicant_role == "직원" and PlanInputs().extra_sections == []


def test_finding_kinds_and_check_profile_defaults():
    kinds = set(get_args(FindingKind))
    assert {"필수 사실 누락", "끝 표시", "항목 기호", "단가 한도", "고정 블록", "장소 기한"} <= kinds
    opt = CheckOptions()
    assert opt.profile.date_style == "strict" and opt.profile.time_scope == "all" and opt.profile.end_mark


# ---- 모듈 선언·공개 플래그 ------------------------------------------------------------

def test_stage2_manifests():
    get = registry.get
    assert get("budget_table").requires == ["title"]
    # 협조 공문은 장소 확보의 inputs.json만 읽는다 — 바뀜 판정·선행 대기 대상(reads_artifacts)이 아니다
    assert get("coop_letter").reads_artifacts == ["plan"] and get("coop_letter").reads_inputs == ["venue"]
    # 7단계 결과보고도 검토 후 재작성 1회(결정 17, stage7-design 1-3)
    assert {m.id for m in registry.all_modules() if m.review_rewrite} == {"plan", "coop_letter", "press", "report"}
    assert get("scenario").timeout_s == 300 and get("scenario").max_tokens == 6000
    assert get("press").check.profile.date_style == "press"
    assert "organizer" in get("press").check.required_facts
    assert get("coop_letter").check.require_end_mark and not get("plan").check.require_end_mark
    for mid in ("plan", "budget_table", "coop_letter", "venue", "scenario", "press"):
        assert get(mid).doc_kind is not None and get(mid).check is not None
    assert get("schedule").doc_kind is None and get("schedule").check is None
    # 근거 날짜 표(E 단위 app.checks.fact_dates) — 글 문서 6종 + 3단계 안내 문안
    # 3단계 안내 문안(통합 때 추가), 7단계 결과보고(일정 날짜 — 폴더 날짜는 pipeline.ext.EXTRA_DATES, P-10)
    assert set(registry.FACT_DATES) == {"plan", "budget_table", "coop_letter", "venue", "scenario", "press",
                                      "notice", "report"}
    # 단계별 온도(3-1·3-3·3-6)
    assert (get("plan").review_temperature, get("plan").rewrite_temperature) == (0.1, 0.3)
    assert (get("press").review_temperature, get("press").rewrite_temperature) == (0.1, 0.35)
    for m in registry.all_modules():
        if m.review_rewrite:
            assert m.review_temperature is not None and m.rewrite_temperature is not None
    # 부속 산출물·구획별 검사(3-1 내부결재 기안 본문, 3-4 장소 확보의 공문 구획) — official 프로필
    ab = get("plan").sub_checks["approval_body"]
    assert ab.require_end_mark and ab.profile.end_mark and "budget_total" in ab.required_facts
    assert get("venue").sub_checks["letter"].profile.end_mark and not get("venue").check.require_end_mark
    # 시나리오: 날짜·시각 모두 진행표 표 안에서만 엄격
    prof = get("scenario").check.profile
    assert (prof.date_scope, prof.time_scope) == ("tables", "tables")
    assert CheckOptions().profile.date_scope == "all"


@pytest.mark.parametrize("field,value", [
    ("timeout_s", 0), ("timeout_s", -1), ("max_tokens", 0), ("temperature", -0.1),
    ("review_temperature", -1), ("rewrite_temperature", -1),
])
def test_manifest_rejects_bad_numbers(field, value):
    from app.modules.manifest import ModuleManifest
    with pytest.raises(ValueError):
        ModuleManifest(id="x", name="x", stage=2, description="", **{field: value})


def test_module_flag_env(monkeypatch, client):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    # 2단계는 공개됐다(2026-11-21, docs/mcp-design.md 12장 2) — 플래그는 그 뒤 단계 모듈을 하나씩 연다
    assert registry.IMPLEMENTED_STAGE == 2
    assert registry.get("plan").implemented and not registry.get("roster").implemented
    monkeypatch.setenv(registry.ENV_MODULES, " roster , poster,,없는모듈")
    assert registry.enabled_flags() == {"roster", "poster", "없는모듈"}
    assert registry.get("roster").implemented and registry.get("poster").implemented
    assert not registry.get("banner").implemented and registry.get("schedule").implemented
    # 7단계 앱 전역 모듈(기능 요청·요청함)은 단계 공개의 예외(stage7-design 질문 6-1 (a))
    assert [m.id for m in registry.enabled_modules()] == [
        "schedule", "plan", "budget_table", "coop_letter", "venue", "scenario", "press", "roster", "poster",
        "feature_request", "feature_inbox"]
    mods = {m["id"]: m for m in client.get("/api/modules").json()}
    assert mods["plan"]["implemented"] and mods["coop_letter"]["implemented"] and not mods["plan"]["preview"]
    assert mods["roster"]["implemented"] and mods["roster"]["env_flag"] and not mods["banner"]["implemented"]


# ---- 요청 단위 timeout ------------------------------------------------------

def make_req(**kw) -> GenRequest:
    return GenRequest(messages=[Message(role="user", content="안녕")], **kw)


class Recorder:
    def __init__(self, payload):
        self.payload, self.requests = payload, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json=self.payload)

    @property
    def transport(self):
        return httpx.MockTransport(self)

    @property
    def body(self):
        return json.loads(self.requests[-1].content)

    @property
    def timeout(self):
        return self.requests[-1].extensions["timeout"]["read"]


CHAT = {"model": "m", "choices": [{"message": {"content": "답"}}]}


def test_no_precise_mode_fields():
    """2026-11-20 D6: 정밀 모드(supports_thinking·GenRequest.thinking)는 없다."""
    assert not hasattr(ProviderConfig(id="d", kind="openai_compat", base_url="http://x.test/v1"), "supports_thinking")
    assert "thinking" not in GenRequest.model_fields


def test_genrequest_defaults():
    r = make_req()
    assert r.timeout_s is None
    assert r.effective_timeout(ProviderConfig(id="x", kind="cli_claude", timeout_s=42)) == 42
    with pytest.raises(ValueError):
        make_req(timeout_s=0)


async def test_openai_compat_disable_thinking_option_and_timeout():
    cfg = ProviderConfig(id="dgx", kind="openai_compat", base_url="http://compat.test/v1",
                         options={"disable_thinking": True}, timeout_s=300)
    rec = Recorder(CHAT)
    p = OpenAICompatProvider(cfg, None, transport=rec.transport)
    await p.generate(make_req())
    assert rec.body["chat_template_kwargs"] == {"enable_thinking": False} and rec.timeout == 300
    await p.generate(make_req(timeout_s=600))
    assert rec.body["chat_template_kwargs"] == {"enable_thinking": False} and rec.timeout == 600
    plain = OpenAICompatProvider(cfg.model_copy(update={"options": {}}), None, transport=rec.transport)
    await plain.generate(make_req())
    assert "chat_template_kwargs" not in rec.body


@pytest.mark.parametrize("cls,kind,payload", [
    (AnthropicProvider, "api_anthropic", {"content": [{"type": "text", "text": "답"}]}),
    (OpenAIProvider, "api_openai", CHAT),
    (GeminiProvider, "api_gemini", {"candidates": [{"content": {"parts": [{"text": "답"}]}}]}),
])
async def test_api_providers_request_timeout(cls, kind, payload):
    rec = Recorder(payload)
    p = cls(ProviderConfig(id="k", kind=kind, model="m", timeout_s=180), "fake-key", transport=rec.transport)
    await p.generate(make_req())
    assert rec.timeout == 180
    await p.generate(make_req(timeout_s=33))
    assert rec.timeout == 33


async def test_cli_request_timeout(monkeypatch):
    seen: list[float] = []

    async def fake_run(self, args, stdin, cwd, timeout):
        seen.append(timeout)
        return 0, json.dumps({"result": "답"}), ""

    monkeypatch.setattr(cli_mod.shutil, "which", lambda name: "/fake/bin/" + name)
    monkeypatch.setattr(CLIProvider, "_run", fake_run)
    p = CLIProvider(ProviderConfig(id="cc", kind="cli_claude", timeout_s=120))
    await p.generate(make_req())
    await p.generate(make_req(timeout_s=7))
    assert seen == [120, 7]


def test_stage2_dependencies_installed():
    import playwright  # noqa: F401
    import python_multipart  # noqa: F401


# ---- 통합 단계에서 계약으로 올린 것(B 단위 요청) -------------------------------------

def test_artifact_meta_keeps_docstore_fields():
    from app.contracts import ArtifactMeta, ArtifactPartState, GenerationRecord, PrivateNames
    m = ArtifactMeta(module_id="plan", created_at="2026-11-16T09:00:00+09:00", files=[], field_hashes={},
                     latest_generation="g_1", latest_part_sha={"approval_body": "x"},
                     dismissed_generations=["g_0"], parts={"approval_body": ArtifactPartState(checked_sha256="x")},
                     check_fingerprint="fp")
    back = ArtifactMeta.model_validate_json(m.model_dump_json())
    assert back.parts["approval_body"].checked_sha256 == "x" and back.check_fingerprint == "fp"
    assert back.dismissed_generations == ["g_0"] and back.latest_part_sha == {"approval_body": "x"}
    # 옛 meta.json(보조 필드 없음)도 읽힌다
    old = ArtifactMeta.model_validate({"module_id": "plan", "created_at": "2026-11-16T09:00:00+09:00",
                                       "files": [], "field_hashes": {}})
    assert old.parts == {} and old.latest_generation is None
    rec = GenerationRecord(id="g_1", created_at="2026-11-16T09:00:00+09:00", file="generations/g_1.md", sha256="s")
    assert rec.kind == "ai"
    assert PrivateNames(guests={1: "김가상"}).mc == ""
