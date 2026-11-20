"""4단계 계약(A) 시험 — docs/stage4-design.md 7-1 모델, 1-3 계약 변경 표(등록부·일정·작업 갈래·지침 단계·
GenResult.finish_reason·설정), 8장 일정 업무, 새 의존성. 값은 모두 지어낸 것이다(전화 052-000-0000, example.com).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import get_args

import httpx
import pytest
from pydantic import ValidationError

from app import contracts as c
from app.contracts import (
    PROMO_FORMATS, PROMO_INPUTS, PROMO_MODULES, ArtifactMeta, BannerInputs, BannerItem, JobView, ModuleView,
    OrderSheet, PromoExport, PromoFormat, PromoFormatResult, PromoInputs, PromoMeta, PromoSettings, PromoView,
    ScheduleFile, Settings, SignageInputs, SlidesInputs, TaskState, frame_for,
)
from app.docs import store as ds
from app.events.schema import EventInput, Venue
from app.events.store import EventStore
from app.jobs.manager import view_kind
from app.llm.base import GenRequest, GenResult, Message, ProviderConfig
from app.llm.openai_compat import OpenAICompatProvider
from app.modules import registry
from app.modules.manifest import ModuleScreen
from app.prompting import PROMO_PROMPT_MODULES, STAGES, PromptError, assemble
from app.prompting.assembler import _parts
from app.schedule.holidays import holidays
from app.schedule.planner import plan

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 17, 10, 0, tzinfo=KST)
STAGE4 = ("poster", "banner", "signage", "slides")


# ---- 등록부 선언(1-3 '모듈 선언') ----------------------------------------------------------

def test_stage4_module_declarations():
    assert {m.id for m in registry.all_modules() if m.stage == 4} == set(STAGE4) == set(PROMO_MODULES)
    for mid in STAGE4:
        m = registry.get(mid)
        assert m.screen == "promo" and m.doc_kind is None and not m.handles_personal_data, mid
        assert m.external_model_allowed, mid   # 개인정보 없음 — 2-6 표의 값만 나간다
    assert registry.get("poster").uses_llm and registry.get("banner").uses_llm
    assert registry.get("signage").uses_llm is False   # 질문 27
    assert registry.get("slides").uses_llm is False    # 질문 25
    assert registry.get("poster").temperature == 0.8 and registry.get("banner").temperature == 0.8
    # 바뀜 근거(3장 '바뀜' 줄)
    assert registry.get("poster").reads_artifacts == ["plan"]
    assert registry.get("banner").reads_artifacts == ["poster"]
    assert registry.get("signage").reads_artifacts == ["poster"]
    assert registry.get("slides").reads_artifacts == ["poster", "scenario"]
    assert "promo" in get_args(ModuleScreen)


def test_stage4_closed_by_default_and_open_by_flag(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)
    assert registry.IMPLEMENTED_STAGE == 1   # 4단계 작업에서 올리지 않는다(1-2 선행 조건)
    assert not any(registry.get(mid).implemented for mid in STAGE4)
    monkeypatch.setenv(registry.ENV_MODULES, "poster")
    assert registry.get("poster").implemented
    assert not registry.get("banner").implemented and not registry.get("slides").implemented


# ---- 일정 업무(8장) ------------------------------------------------------------------

def _tasks():
    return {t.key: t for m in registry.all_modules() for t in m.schedule}


def test_stage4_schedule_tasks():
    t = _tasks()
    promo = t["promo"]
    assert promo.title == "홍보 포스터 시안 확정" and promo.offset_days == -25 and promo.module == "poster"
    assert promo.related_modules == ["banner"] and promo.touches("banner") and promo.depends_on == ["plan_draft", "recruit_page_setup"]   # 5단계 8장: 모집 페이지 선행(알림만)
    want = {
        "banner_items": (-30, "banner", False, []),
        "banner_order": (-20, "banner", False, ["promo", "banner_items"]),
        "banner_install": (-5, None, True, ["banner_order"]),
        "signage_print": (-3, "signage", False, ["promo"]),
        "slides_prepare": (-2, "slides", False, ["scenario"]),
        "banner_remove": (1, None, True, ["banner_install"]),
    }
    for key, (off, mod, human, deps) in want.items():
        task = t[key]
        assert (task.offset_days, task.module, task.human_only, task.depends_on) == (off, mod, human, deps), key
    # 품목(견적 근거)은 지시서보다 앞(질문 31)
    assert t["banner_items"].offset_days < t["banner_order"].offset_days
    assert "pumui" not in t
    assert "구글폼" in t["recruit_open"].note and t["recruit_open"].depends_on == ["promo"]


def _event():
    store_ev = EventInput(title="가상 공유회", kind="공유회", purpose="가상 목적",
                          starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST),
                          venue=Venue(name="가상관 101호", kind="강의실"))
    return store_ev


def test_existing_schedule_state_still_read(tmp_path):
    """업무 key를 바꾸지 않으므로 이미 있는 schedule.json의 'promo' 상태가 그대로 읽힌다. 새 업무는 '예정'."""
    store = EventStore(tmp_path / "행사")
    event, _ = store.create(_event())
    sf = ScheduleFile.model_validate_json(json.dumps({"tasks": {"promo": {"status": "완료", "memo": "가상 메모"}}}))
    v = plan(event, sf, date(2026, 11, 1), holidays())
    by = {p.key: p for p in v.tasks}
    assert by["promo"].status == "완료" and by["promo"].memo == "가상 메모"
    assert by["promo"].title == "홍보 포스터 시안 확정"
    for key in ("banner_items", "banner_order", "banner_install", "signage_print", "slides_prepare", "banner_remove"):
        assert by[key].status == "예정", key
    assert by["banner_order"].blocked_by == ["banner_items"]   # promo 완료, 품목 예정


def test_mark_tasks_in_progress_keys_only(tmp_path):
    """한 모듈에 업무가 여럿(현수막: 품목·지시서) — 품목표 저장은 banner_items만 올린다(8장)."""
    store = EventStore(tmp_path / "행사")
    event, _ = store.create(_event())
    changed = ds.mark_tasks_in_progress(store, event.id, "banner", keys_only=["banner_items"])
    assert changed == ["banner_items"]
    sf = store.read_schedule(event.id)
    assert sf.tasks["banner_items"].status == "진행 중"
    assert "banner_order" not in sf.tasks and "promo" not in sf.tasks
    # 기본(keys_only 없음)은 예전처럼 이 모듈에 닿는 업무 전부 — promo(related_modules)도 함께
    assert set(ds.mark_tasks_in_progress(store, event.id, "banner")) == {"promo", "banner_order"}


# ---- 작업 갈래·FindingKind·ErrorBody ----------------------------------------------------

def test_job_kind_promo():
    assert "promo" in get_args(c.JobKind)
    assert view_kind("promo") == "promo" and view_kind("generate") == "doc"
    v = JobView(id="j", event_id="e", module_id="poster", state="drafting", kind="promo")
    assert v.kind == "promo"
    assert JobView(id="j", event_id="e", module_id="plan", state="done").kind == "doc"   # 옛 응답 모양


NEW_KINDS = ["넘침", "겹침", "안전 여백", "글자 크기", "줄바꿈", "슬롯", "빈 공간", "대비", "토큰", "바탕색", "로고",
             "QR", "외부 자원", "애니메이션", "금지 요소", "글꼴 대체", "화소", "표식", "교명", "문의처", "게시 기간",
             "지시서 빈칸", "지시서 일정", "규격"]


def test_finding_kinds_and_info_level():
    kinds = get_args(c.FindingKind)
    assert set(NEW_KINDS) <= set(kinds) and len(kinds) == len(set(kinds))
    assert "필수 사실 누락" in kinds and "명단 바뀜" in kinds   # 옛 값 그대로
    assert get_args(c.FindingLevel) == ("오류", "주의", "정보")
    f = c.Finding(level="정보", kind="외부 자원", message="정제기가 외부 참조 2개를 지웠습니다")
    assert c.Finding.model_validate_json(f.model_dump_json()) == f


def test_error_codes_documented():
    """ErrorBody.code 값은 계약 주석으로 정한다(새 코드 3개, 7-1)."""
    import inspect
    body = inspect.getsource(c.ErrorBody)
    for code in ("promo_html", "promo_no_variant", "promo_fact_leak"):
        assert f"'{code}'" in body


# ---- 설정(PromoSettings) -----------------------------------------------------------------

def test_promo_settings_defaults_and_old_settings_file():
    s = Settings()
    p = s.promo
    assert p.vendor_font == "brand"   # 질문 10 확정 (b)
    assert (p.png_max_pixels, p.variant_keep, p.max_tokens) == (18_000_000, 12, 9_000)
    assert (p.qr_min_module_px, p.fit_floor, p.post_approval) == (6, 0.5, "")
    assert p.min_pt == {} and p.qr_min == {} and p.safe_mm == {}
    old = Settings.model_validate_json(json.dumps({"events_root": "/가상", "brand_font_dir": None}))
    assert old.promo == PromoSettings()
    with pytest.raises(ValidationError):
        PromoSettings(vendor_font="malgun")
    assert Settings.model_validate_json(Settings(promo=PromoSettings(vendor_font="pretendard")).model_dump_json()
                                        ).promo.vendor_font == "pretendard"


# ---- 7-1 모델 ---------------------------------------------------------------------------

def test_promo_inputs_table_and_defaults():
    assert set(PROMO_INPUTS) == set(PROMO_MODULES)
    for mid, model in PROMO_INPUTS.items():
        m = model()
        assert model.model_validate_json(m.model_dump_json()) == m, mid
    pi = PromoInputs()
    assert pi.formats == ["a4_p", "a3_p", "w16x9"] and pi.variants == 3 and not pi.brief_confirmed
    assert pi.show_program and not pi.show_program_owner and pi.qr_url is None
    with pytest.raises(ValidationError):
        PromoInputs(variants=5)
    assert set(PROMO_INPUTS) & set(c.DOC_INPUTS) == set() and set(PROMO_INPUTS) & set(c.PRINT_INPUTS) == set()


def test_banner_order_signage_slides_models():
    item = BannerItem(id="b1", kind="가로 현수막", w_mm=5000, h_mm=900, place="가상관 정문")
    assert item.status == "준비" and item.mount == "벽면" and not item.outdoor and not item.show_qr
    assert item.variant_source == "poster" and item.sides == 1
    with pytest.raises(ValidationError):
        BannerItem(id="b2", kind="X배너", w_mm=0, h_mm=1800)
    with pytest.raises(ValidationError):
        BannerItem(id="b3", kind="현수막", w_mm=5000, h_mm=900)
    bi = BannerInputs(items=[item])
    assert BannerInputs.model_validate_json(bi.model_dump_json()) == bi
    assert OrderSheet().post_from is None and OrderSheet(remove_by="가상팀").remove_by == "가상팀"
    for kind, w, h in c.BANNER_PRESETS:
        assert kind in get_args(c.BannerKind) and w > 0 and h > 0
    assert set(c.BANNER_DRAFT_KINDS) < set(get_args(c.BannerKind))
    assert c.VENDOR_CHECKS == ("오탈자", "날짜요일", "수량", "사이즈")
    si = SignageInputs.model_validate({"items": [{"id": "s1", "kind": "화살표", "main": "등록", "arrow": "↗"}]})
    assert si.items[0].format_id == "a4_l" and si.items[0].copies == 1
    with pytest.raises(ValidationError):
        SignageInputs.model_validate({"items": [{"id": "s1", "kind": "화살표", "main": "등록", "format_id": "w16x9"}]})
    sl = SlidesInputs.model_validate({"slides": [{"id": "x", "kind": "식순 강조", "program_index": 1}]})
    assert sl.slides[0].show_owner and not sl.auto_highlight


def test_promo_meta_compat():
    """PromoMeta는 옛 ArtifactMeta(1단계 모양)를 그대로 읽고, 카드가 쓰는 DocMeta는 PromoMeta 파일을 읽는다."""
    old = ArtifactMeta(module_id="poster", created_at=NOW, files=[], field_hashes={"title": "x"})
    pm = PromoMeta.model_validate_json(old.model_dump_json())
    assert pm.variants == [] and pm.chosen_variant is None and pm.finding_counts == {}
    pm.finding_counts = {"오류": 1}
    pm.promo_exports.append(PromoExport(format="pdf", format_id="a4_p", file="포스터_A4세로.pdf",
                                        from_sha256="a" * 64, font_sha256="b" * 64, at=NOW))
    dm = ds.DocMeta.model_validate_json(pm.model_dump_json())
    assert dm.module_id == "poster" and dm.field_hashes == {"title": "x"}


def test_format_result_and_view_defaults():
    r = PromoFormatResult(format_id="a4_p", frame="portrait", font_sha256="f", source_sha256="s", fit_steps=0,
                          fs_scale=1.0)
    assert r.issues == [] and r.floor_hits == 0 and r.png_retries == 0
    v = PromoView(module="poster", inputs=PromoInputs().model_dump())
    assert v.changes.items == [] and v.roles == [] and v.running_job is None and not v.user_edited
    with pytest.raises(ValidationError):
        PromoView(module="report", inputs={})


# ---- 판형·틀 배정(2-7 표) ----------------------------------------------------------------

@pytest.mark.parametrize("w,h,frame", [
    (210, 297, "portrait"), (297, 420, "portrait"), (1080, 1920, "tall"), (700, 1500, "tall"),
    (600, 1800, "tall"), (500, 1500, "tall"), (700, 4000, "tall"), (900, 5000, "tall"),
    (297, 210, "landscape"), (1920, 1080, "landscape"), (1200, 700, "landscape"), (3600, 1800, "landscape"),
    (2500, 1000, "landscape"), (4000, 700, "strip"), (5000, 700, "strip"), (5000, 900, "strip"),
    (6000, 900, "strip"),
    # 경계: 정사각은 세로(portrait), r = 1.6은 tall, r = 3.0은 strip, 바로 아래는 아래 구간
    (500, 500, "portrait"), (500, 800, "tall"), (500, 799, "portrait"), (800, 500, "landscape"),
    (1500, 500, "strip"), (1499, 500, "landscape"), (1000, 1600, "tall"), (3000, 1000, "strip"),
])
def test_frame_for(w, h, frame):
    assert frame_for(w, h) == frame


def test_frame_for_rejects_zero_and_every_preset_gets_one_frame():
    with pytest.raises(ValueError):
        frame_for(0, 10)
    for _, w, h in c.BANNER_PRESETS:
        assert frame_for(w, h) in get_args(c.PromoFrame)


def test_base_formats():
    assert set(PROMO_FORMATS) == {"a4_p", "a4_l", "a3_p", "a3_l", "w16x9", "t9x16"}
    for fid, f in PROMO_FORMATS.items():
        assert f.id == fid and f.final and f.frame == frame_for(f.w, f.h) and f.pdf_scale == 1.0
    assert PROMO_FORMATS["a4_p"].min_pt == 8 and PROMO_FORMATS["a3_p"].min_pt == 10
    assert PROMO_FORMATS["w16x9"].unit == "px" and PROMO_FORMATS["w16x9"].min_pt == 24
    assert PROMO_FORMATS["a4_p"].qr_min == 30 and PROMO_FORMATS["a3_l"].qr_min == 35
    assert PROMO_FORMATS["t9x16"].qr_min == pytest.approx(1080 * 0.3)
    with pytest.raises(ValidationError):   # 틀이 방향·비율과 다르면 거부
        PromoFormat(id="x", label="x", w=5000, h=900, unit="mm", frame="landscape", final=False, safe=70,
                    min_pt=120, qr_min=300)


# ---- 지침 단계(STAGES poster·banner) -----------------------------------------------------

def test_prompt_stages_for_promo():
    assert STAGES["poster"] == STAGES["banner"] == frozenset({"draft", "rewrite"})
    assert "signage" not in STAGES and "slides" not in STAGES
    assert PROMO_PROMPT_MODULES == {"poster", "banner"}
    for stage in ("draft", "rewrite"):
        files, user, addendum = _parts("poster", stage)
        assert "common/facts.md" not in files and "common/markdown.md" not in files   # 사실 표·예산 없음(2-6)
        assert files[0] == "promo/shell.md" and "common/style.md" in files and addendum
        assert user.startswith("promo/")
    assert _parts("banner", "draft")[0][-1] == "banner/writer.md"
    with pytest.raises(PromptError):
        assemble("poster", "review", {})   # 검토 단계는 없다


# ---- GenResult.finish_reason(2-5) ------------------------------------------------------

def test_gen_result_finish_reason_default():
    assert GenResult(text="x").finish_reason is None


@pytest.mark.parametrize("reason", ["length", "stop", None])
async def test_openai_compat_reads_finish_reason(reason):
    def handler(request: httpx.Request) -> httpx.Response:
        choice = {"message": {"content": "<main data-role=\"poster\"></main>"}}
        if reason is not None:
            choice["finish_reason"] = reason
        return httpx.Response(200, json={"choices": [choice], "model": "가상-모델"})

    cfg = ProviderConfig(id="local", kind="openai_compat", base_url="http://127.0.0.1:8000/v1", model="가상-모델")
    p = OpenAICompatProvider(cfg, None, transport=httpx.MockTransport(handler))
    r = await p.generate(GenRequest(messages=[Message(role="user", content="가상")], thinking=False))
    assert r.finish_reason == reason


# ---- 새 의존성(질문 36) ----------------------------------------------------------------

def test_segno_pinned_and_qr_reads_back():
    import segno
    assert segno.__version__ == "1.6.6"
    url = "https://example.com/form"
    q = segno.make(url, error="m", boost_error=False)
    assert q.error == "M" and q.version == 2   # boost_error=False — 판·모듈 수를 예측할 수 있게
    zxingcpp = pytest.importorskip("zxingcpp")   # 시험 전용 의존성([test] zxing-cpp)
    rows = [bytes(0 if v else 255 for v in row) for row in q.matrix_iter(scale=4, border=4)]
    img = memoryview(b"".join(rows)).cast("B", (len(rows), len(rows[0])))   # numpy·Pillow 없이 회색조 버퍼
    assert [r.text for r in zxingcpp.read_barcodes(img)] == [url]


def test_module_view_screen_promo(tmp_path, monkeypatch):
    """/api/modules가 4단계 모듈의 screen='promo'를 낸다(프런트 카드 분기, 7-3 1)."""
    from fastapi.testclient import TestClient

    from app import settings as settings_mod
    from app.main import HEADER, create_app
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "행사"
    root.mkdir()
    settings_mod.save(Settings(events_root=str(root)), cfg)
    monkeypatch.setenv(registry.ENV_MODULES, "poster")
    app = create_app(config_dir=cfg, token="t" * 32, port=8765, frontend_dist=cfg / "no-dist")
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={HEADER: "t" * 32})
    r = client.get("/api/modules")
    assert r.status_code == 200, r.text
    mods = {m["id"]: ModuleView.model_validate(m) for m in r.json()}
    assert mods["poster"].screen == "promo" and mods["poster"].implemented
    assert mods["slides"].screen == "promo" and not mods["slides"].implemented and not mods["slides"].uses_llm
