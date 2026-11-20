"""통합 단계 — 단위 사이 약속이 한 기준을 따르는지 확인한다(값은 모두 지어낸 것)."""
from __future__ import annotations

import pytest

from app.blocks.markers import MARKERS, PAGE_BREAK, marker
from app.checks.format_rules import _Collector
from app.checks.quality import check_block_marks
from app.exporter.markdown import leftover_markers
from app.prompting.skeleton import PAGE_BREAK as D_PAGE_BREAK
from app.prompting.skeleton import is_repeatable


def _keys():
    return [{"내빈": "내빈:1", "소속": "소속:1"}.get(k, k) for k in MARKERS]


def _block_findings(text: str):
    col = _Collector()
    check_block_marks(text.splitlines(), col)
    return col.items


@pytest.mark.parametrize("key", _keys())
def test_marker_definitions_agree(key):
    """검사(E)·내보내기(F)·지침(D)이 I의 표식 목록을 같은 기준으로 본다."""
    text = f"본문 {marker(key)} 끝"
    assert leftover_markers(text) == [marker(key)]
    got = _block_findings(text)
    assert len(got) == 1 and got[0].level == "오류" and "남았습니다" in got[0].message
    assert is_repeatable(marker(key)) == MARKERS[key.split(":")[0] if key.startswith(("내빈:", "소속:")) else key].repeatable


def test_page_break_is_not_a_block_everywhere():
    assert D_PAGE_BREAK == PAGE_BREAK
    assert leftover_markers(f"가\n{PAGE_BREAK}\n나") == []


def test_malformed_marker_is_error_in_document_check():
    got = _block_findings("내빈 〔내빈 1〕 인사")
    assert len(got) == 1 and "꼴이 잘못" in got[0].message
    assert _block_findings("〔참고〕 관계없는 괄호") == []
    assert _block_findings(f"가 {PAGE_BREAK} 나") == []


# ---- 사용자 저장 검사가 생성 검사와 같은 진입점(E의 check_module_document)을 쓴다 ----------------

def test_default_checker_uses_module_check_and_bundle_hook(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.contracts import BundleOptions
    from app.docs import store as ds
    from app.events.schema import EventInput, Venue
    from app.events.store import EventStore

    kst = timezone(timedelta(hours=9))
    st = EventStore(tmp_path / "행사")
    event, name = st.create(EventInput(
        title="가상 공유회", kind="공유회", purpose="성과 공유",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=kst), ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=kst),
        venue=Venue(name="가상관 101호", kind="강의실")))
    folder = st.root / name
    md = "# 가상 공유회 계획(안)\n\n□ 개요\n\n〔표:개요〕 남은 표식\n"
    got = ds.default_checker(event, folder, "plan", "main", md)
    assert any(f.kind == "고정 블록" for f in got)          # 2단계 규칙(남은 표식)이 사용자 저장에서도 돈다

    fp0 = ds.check_fingerprint(event, folder, "plan")
    monkeypatch.setattr(ds, "BUNDLE_OPTIONS", lambda e: BundleOptions(banned_phrases=["가상 상투구"]))
    assert ds.check_fingerprint(event, folder, "plan") != fp0   # 묶음 설정이 바뀌면 저장된 대조 결과를 다시 쓰지 않는다
    got = ds.default_checker(event, folder, "plan", "main", md + "\n가상 상투구를 씁니다.\n")
    assert any(f.kind == "상투구" for f in got)
    monkeypatch.setattr(ds, "BUNDLE_OPTIONS", lambda e: 1 / 0)  # 훅 오류는 기본값으로 검사
    assert any(f.kind == "고정 블록" for f in ds.default_checker(event, folder, "plan", "main", md))


# ---- 지침 골격(D) → 필수 표식(I): H는 구획을 고른 골격을 넘긴다 ------------------------------

@pytest.mark.parametrize("module_id,sections,must,must_not", [
    ("plan", set(), {"표:개요", "표:진행", "표:예산"}, {"표:발표"}),
    ("plan", {"kind:세미나"}, {"표:발표"}, set()),
    ("coop_letter", {"no_coop_table"}, {"연락처"}, {"표:협조"}),
    ("coop_letter", {"coop_table"}, {"연락처", "표:협조"}, set()),
    ("venue", {"no_equipment"}, {"표:장소"}, {"표:협조"}),
    ("scenario", set(), {"표:진행", "사회자"}, set()),
    ("press", set(), {"연락처"}, set()),
])
def test_required_blocks_follow_selected_skeleton(module_id, sections, must, must_not):
    from app.blocks import required_from_skeleton
    from app.prompting import default_skeleton, required_markers
    from app.prompting.template import select_sections

    keys = {r.key for r in required_from_skeleton(select_sections(default_skeleton(module_id), sections), module_id)}
    assert must <= keys and not (must_not & keys)
    # D가 골격 검사에서 필수로 보는 표식은 I도 필수로 끼운다
    assert {m.strip("〔〕") for m in required_markers(module_id, frozenset(sections))} <= keys
