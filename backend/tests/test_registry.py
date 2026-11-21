"""모듈 등록부 시험."""
from __future__ import annotations

from app.modules import registry

EXPECTED = {
    1: {"schedule"},
    2: {"plan", "budget_table", "coop_letter", "venue", "scenario", "press"},
    3: {"roster", "nameplate", "signin_paper", "seating", "parking", "notice"},
    4: {"poster", "banner", "signage", "slides"},
    5: {"recruit_page", "esign", "survey", "event_page"},   # event_page: 행사 소개 페이지(event-page-design 10장)
    6: {"receipts"},   # 2026-11-20: 외부 회계 시스템 연동 모듈 둘을 뺐다
    7: {"report", "retro", "feature_request", "feature_inbox"},   # feature_inbox: 7단계 관리자 요청함(stage7-design 1-3)
}


def test_all_planned_modules_declared_with_stage():
    by_stage: dict[int, set[str]] = {}
    for m in registry.all_modules():
        by_stage.setdefault(m.stage, set()).add(m.id)
    assert by_stage == EXPECTED


def test_ids_unique():
    ids = [m.id for m in registry.MODULES]
    assert len(ids) == len(set(ids))


def test_implemented_stage(monkeypatch):
    monkeypatch.delenv(registry.ENV_MODULES, raising=False)   # 개발용 공개 플래그가 켜져 있어도 같은 결과
    # 2026-11-21 대표 결정(docs/mcp-design.md 12장 2): 2단계(글 문서)를 모든 사용자에게 공개
    assert registry.IMPLEMENTED_STAGE == 2
    assert registry.get("schedule").implemented
    assert all(registry.get(m).implemented for m in ("plan", "budget_table", "coop_letter", "venue", "scenario", "press"))
    assert not registry.is_preview(registry.get("plan"))
    assert not registry.get("roster").implemented


def test_get_unknown():
    assert registry.get("없음") is None
    assert registry.get(None) is None


def test_flags():
    sched = registry.get("schedule")
    assert sched.uses_llm is False
    parking = registry.get("parking")
    assert parking.uses_llm is False
    assert parking.handles_personal_data is True
    assert registry.get("roster").uses_llm is False   # 3단계: 열 대응은 규칙 + 사용자 확인(질문 7)
    assert registry.get("notice").uses_llm is True and registry.get("notice").doc_kind == "message"
    assert registry.get("receipts").uses_llm is True            # 영수증 인식 — 모든 공급자(D3·D5)
    for mid in ("roster", "signin_paper", "esign", "parking", "receipts"):
        assert registry.get(mid).handles_personal_data is True
    assert registry.get("plan").name == "계획서(안)"


def test_schedule_has_38_tasks_with_unique_keys():
    # 1단계 21개 + 3단계 새 업무 5개(notice_send·parking_run·notice_dayof·checkin_reflect·privacy_contact_purge)
    # + 4단계 새 업무 6개(banner_items·banner_order·banner_install·signage_print·slides_prepare·banner_remove,
    # docs/stage4-design.md 8장) + 5단계 새 업무 4개(recruit_page_setup·esign_prepare·survey_close·
    # webapp_purge_check, docs/stage5-design.md 8장) + 6단계 새 업무 1개(receipts_collect, docs/stage6-design.md 8장)
    # + 7단계 새 업무 2개(retro_finalize·result_report_submit, docs/stage7-design.md 7장).
    # 2026-11-20: 회계 시스템 연동 업무 4개(1단계 자리 둘 + 6단계 사람 업무 둘)를 뺐다 → 37
    # 2026-11-21: 행사 소개 페이지 만들기(event_page_setup, docs/event-page-design.md 6-4) → 38
    tasks = [t for m in registry.all_modules() for t in m.schedule]
    assert len(tasks) == 38
    keys = [t.key for t in tasks]
    assert len(keys) == len(set(keys))
    for k in keys:
        assert k.isascii() and k == k.lower() and " " not in k


def test_depends_on_refers_to_existing_keys():
    tasks = [t for m in registry.all_modules() for t in m.schedule]
    keys = {t.key for t in tasks}
    for t in tasks:
        assert set(t.depends_on) <= keys, t.key


def test_human_tasks_live_in_schedule_module():
    for m in registry.all_modules():
        for t in m.schedule:
            if t.human_only:
                assert m.id == "schedule" and t.module is None
            else:
                assert t.module == m.id


def test_requires_uses_are_valid_event_paths():
    from app.events.schema import Event
    top = set(Event.model_fields)
    for m in registry.all_modules():
        for p in [*m.requires, *m.uses]:
            assert p.split(".")[0] in top, (m.id, p)
