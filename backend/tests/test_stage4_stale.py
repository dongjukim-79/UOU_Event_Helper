"""4단계 계약(A) — 바뀜 판정 고침 5곳(docs/stage4-design.md 1-3) 시험. 값은 모두 지어낸 것이다.

고치기 전 코드에서 실패하던 시험을 먼저 썼다(설계 9장 '바뀜'):
① stale.compute()가 doc_kind 없는 모듈에서 '@inputs'·앞선 산출물을 건너뜀 → slides→scenario, 비문서 @inputs
② stale.doc_flags()가 비문서 모듈에서 카드 오류·주의 수·user_edited를 비움
③ 홍보물 전용 스냅숏 promo/store.take_snapshot(doc_module을 거치지 않음)
④ stale._artifacts_stale·⑤ docs/store.take_snapshot이 doc_kind 있는 모듈만 봄 → banner→poster
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.contracts import ArtifactMeta, Finding, PromoInputs, PromoMeta, PromoVariant, SignageInputs, SignItem
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events import artifacts
from app.events.artifacts import hash_fields
from app.events.schema import EventInput, ProgramItem, Venue
from app.events.store import EventStore
from app.modules import registry
from app.promo import store as ps

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 17, 10, 0, tzinfo=KST)


def make_input(**kw) -> EventInput:
    base = dict(
        title="가상 AI 활용 사례 공유회", kind="공유회", purpose="사례 공유",
        starts_at=datetime(2026, 12, 10, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 10, 17, 0, tzinfo=KST),
        venue=Venue(name="가상관 101호", kind="강의실"),
        program=[ProgramItem(start="14:00", title="개회"), ProgramItem(start="14:10", title="사례 발표", owner="가상01")],
    )
    base.update(kw)
    return EventInput(**base)


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "행사")


@pytest.fixture
def ev(store):
    event, name = store.create(make_input())
    return event, store.root / name


def _write(path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return ds.sha256_text(text)


def _scenario(folder, text: str = "# 가상 시나리오\n\n개회 안내\n") -> str:
    return _write(folder / "outputs" / "scenario" / ds.DOCUMENT_FILE, text)


def _poster_current(folder, text: str = '<main data-role="poster"><h1 data-role="title">가상</h1></main>\n') -> str:
    return _write(folder / "outputs" / "poster" / ps.CURRENT_FILE, text)


def _meta(event, module_id: str, **kw) -> ArtifactMeta:
    m = registry.get(module_id)
    return ArtifactMeta(module_id=module_id, created_at=NOW, files=[],
                        field_hashes=hash_fields(event, ds.tracked_paths(m)), **kw)


# ---- ① compute(): 비문서 모듈도 @inputs·앞선 산출물을 본다 -------------------------------------

def test_slides_sees_scenario_change(ev):
    """slides → scenario: 시나리오 현재본이 바뀌면 진행 슬라이드에 '바뀜'(지금은 doc_kind 조기 반환에 걸림)."""
    event, folder = ev
    sha = _scenario(folder)
    meta = _meta(event, "slides", artifact_hashes={"scenario": sha, "poster": ""})
    assert doc_stale.compute(event, folder, meta).artifacts == []
    _scenario(folder, "# 가상 시나리오\n\n개회 안내를 고침\n")
    info = doc_stale.compute(event, folder, meta)
    assert info.artifacts == ["scenario"]


def test_banner_sees_poster_current_change(ev):
    """banner → poster: 포스터 대표 시안 현재본(current.html) 해시가 바뀌면 현수막에 '바뀜'(④)."""
    event, folder = ev
    sha = _poster_current(folder)
    meta = _meta(event, "banner", artifact_hashes={"poster": sha})
    assert doc_stale.compute(event, folder, meta).artifacts == []
    _poster_current(folder, '<main data-role="poster"><h1 data-role="title">가상 고침</h1></main>\n')
    assert doc_stale.compute(event, folder, meta).artifacts == ["poster"]


def test_poster_appearing_later_is_stale(ev):
    """만들 때 포스터가 없었으면(''), 나중에 대표 시안이 생기면 바뀜(글 문서 규칙과 같음)."""
    event, folder = ev
    meta = _meta(event, "signage", artifact_hashes={"poster": ""})
    assert doc_stale.compute(event, folder, meta).artifacts == []
    _poster_current(folder)
    assert doc_stale.compute(event, folder, meta).artifacts == ["poster"]


def test_old_promo_meta_without_keys_is_not_stale(ev):
    """옛 meta(키 없음) = 판정 안 함(1-3 하위 호환)."""
    event, folder = ev
    meta = ArtifactMeta(module_id="slides", created_at=NOW, files=[], field_hashes={})
    _scenario(folder)
    _poster_current(folder)
    info = doc_stale.compute(event, folder, meta)
    assert info.fields == [] and info.inputs == [] and info.artifacts == []


# ---- ② doc_flags(): 홍보물 카드는 PromoMeta에서 오류·주의 수·사용자 수정을 읽는다 ------------------

def test_promo_card_reads_promo_meta(ev):
    event, folder = ev
    generated = '<main data-role="poster"><h1 data-role="title">가상 생성본</h1></main>\n'
    gen_sha = ds.sha256_text(generated)
    pm = PromoMeta(module_id="poster", created_at=NOW, files=[],
                   field_hashes=hash_fields(event, ds.tracked_paths(registry.get("poster"))),
                   chosen_variant="v1", generated_sha256=gen_sha,
                   variants=[PromoVariant(id="v1", created_at=NOW, file="variants/v1.html", sha256=gen_sha,
                                          concept="단색 면")],
                   finding_counts={"오류": 1, "주의": 2})
    ps.write_meta(folder, pm)
    _poster_current(folder, generated)
    views = {v.module_id: v for v in artifacts.list_artifacts(event, folder)}
    card = views["poster"]
    assert card.finding_counts == {"오류": 1, "주의": 2}
    assert card.user_edited is False and card.has_newer_generation is False
    # 사용자가 current.html을 고치면 user_edited
    _poster_current(folder, generated.replace("생성본", "고친 본"))
    card = {v.module_id: v for v in artifacts.list_artifacts(event, folder)}["poster"]
    assert card.user_edited is True
    # 대표보다 새 시안이 들어오면 has_newer_generation
    pm.variants.append(PromoVariant(id="v2", created_at=NOW + timedelta(minutes=5), file="variants/v2.html",
                                    sha256="0" * 64, concept="타이포"))
    ps.write_meta(folder, pm)
    card = {v.module_id: v for v in artifacts.list_artifacts(event, folder)}["poster"]
    assert card.has_newer_generation is True


def test_print_card_unchanged_by_narrowing(ev):
    """3단계 인쇄 모듈(비문서·비홍보물) 카드는 그대로 — 오류·주의 수·user_edited는 기본값."""
    event, folder = ev
    meta = _meta(event, "nameplate")
    info = doc_stale.compute(event, folder, meta)
    assert info.fields == [] and info.artifacts == []
    assert doc_stale.doc_flags(event, folder, meta) == {}


# ---- ③ 홍보물 전용 스냅숏 -------------------------------------------------------------

def test_promo_snapshot_does_not_go_through_doc_module(ev, monkeypatch):
    event, folder = ev
    with pytest.raises(ds.DocNotFound):
        ds.take_snapshot(event, folder, "slides")   # 글 문서 저장소는 여전히 비문서 모듈을 거부한다

    real = ds.doc_module

    def guarded(module_id):
        # 앞선 산출물(시나리오, 글 문서)의 해시는 글 문서 저장소가 낸다. 홍보물 모듈 자신은 거치지 않는다
        assert not ps.is_promo(module_id), "홍보물 모듈이 doc_module을 거치면 안 된다"
        return real(module_id)

    monkeypatch.setattr(ds, "doc_module", guarded)
    sc = _scenario(folder)
    snap = ps.take_snapshot(event, folder, "slides")
    assert set(ds.tracked_paths(registry.get("slides"))) <= set(snap.field_hashes)
    assert snap.field_hashes[ds.INPUTS_KEY] == ps.inputs_hash(folder, "slides")
    assert snap.artifact_hashes == {"poster": "", "scenario": sc}
    assert snap.prose_hashes == {}   # 글 문서 전용 계산은 하지 않는다


def test_promo_snapshot_optional_program(ev):
    """포스터 식순 끔 / 표시판 시간 줄 없음이면 program을 바뀜 근거로 적지 않는다(3-1·3-3 '바뀜')."""
    event, folder = ev
    assert "program" in ps.take_snapshot(event, folder, "poster").field_hashes
    ps.write_inputs(folder, "poster", PromoInputs(show_program=False))
    assert "program" not in ps.take_snapshot(event, folder, "poster").field_hashes
    assert "program" not in ps.take_snapshot(event, folder, "signage").field_hashes
    ps.write_inputs(folder, "signage", SignageInputs(items=[SignItem(id="s1", kind="입구", main="가상 등록",
                                                                     show_time=True)]))
    assert "program" in ps.take_snapshot(event, folder, "signage").field_hashes


def test_snapshot_then_change_round_trip(ev, store):
    """스냅숏으로 만든 meta → 기본정보·입력·앞선 산출물이 바뀌면 바뀜, 안 바뀌면 없음."""
    event, folder = ev
    _poster_current(folder)
    snap = ps.take_snapshot(event, folder, "banner")
    meta = ArtifactMeta(module_id="banner", created_at=NOW, files=[], field_hashes=snap.field_hashes,
                        artifact_hashes=snap.artifact_hashes)
    info = doc_stale.compute(event, folder, meta)
    assert (info.fields, info.inputs, info.artifacts) == ([], [], [])
    event2 = store.update(event.id, make_input(title="가상 AI 활용 사례 공유회(고침)"), event.revision)
    assert doc_stale.compute(event2, folder, meta).fields == ["title"]


# ---- ⑤ docs/store.take_snapshot: 앞선 산출물이 홍보물 저장소여도 해시를 적는다 ---------------------

def test_doc_snapshot_includes_promo_artifact(ev, monkeypatch):
    event, folder = ev
    sha = _poster_current(folder)
    plan = registry.get("plan")
    monkeypatch.setattr(plan, "reads_artifacts", [*plan.reads_artifacts, "poster", "nameplate"])
    snap = ds.take_snapshot(event, folder, "plan")
    assert snap.artifact_hashes["poster"] == sha
    assert snap.artifact_hashes["budget_table"] == ""
    assert "nameplate" not in snap.artifact_hashes   # 현재본 해시를 낼 수 없는 모듈은 그대로 뺀다


def test_artifact_sha_dispatch(ev):
    event, folder = ev
    assert ds.has_current("plan") and ds.has_current("poster") and ds.has_current("slides")
    # 7단계: report는 글 문서(doc_kind)가 됐다 — 회고(retro)는 글 문서가 아니지만 메타 요약 해시(META_ONLY_ARTIFACTS,
    # RetroArtifactSummary 확정본)로 바뀜 근거가 된다(stage7-design 2-1)
    assert ds.has_current("retro") and ds.has_current("survey")
    assert not ds.has_current("nameplate") and not ds.has_current("nope")
    assert ds.artifact_sha(folder, "poster") is None
    sha = _poster_current(folder)
    assert ds.artifact_sha(folder, "poster") == sha == ps.current_sha(folder, "poster")
    assert ds.artifact_sha(folder, "nameplate") is None


# ---- 2·3단계 바뀜은 그대로 ---------------------------------------------------------------

def test_doc_module_compute_unchanged(ev):
    """글 문서(계획서)는 고치기 전과 같은 결과 — 앞선 산출물(예산표)·@inputs·내보내기."""
    event, folder = ev
    _write(folder / "outputs" / "budget_table" / ds.DOCUMENT_FILE, "# 가상 예산표\n")
    snap = ds.take_snapshot(event, folder, "plan")
    meta = ArtifactMeta(module_id="plan", created_at=NOW, files=[], field_hashes=snap.field_hashes,
                        artifact_hashes=snap.artifact_hashes)
    assert doc_stale.compute(event, folder, meta).artifacts == []
    _write(folder / "outputs" / "budget_table" / ds.DOCUMENT_FILE, "# 가상 예산표 고침\n")
    assert doc_stale.compute(event, folder, meta).artifacts == ["budget_table"]


def test_finding_counts_counts_info_level():
    fs = [Finding(level="오류", kind="넘침", message="가짜"), Finding(level="정보", kind="빈 공간", message="가짜")]
    assert doc_stale.finding_counts(fs) == {"오류": 1, "주의": 0, "정보": 1}
