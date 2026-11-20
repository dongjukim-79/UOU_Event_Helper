"""행사 폴더 저장소와 산출물 '기본정보 바뀜' 판정 시험."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.contracts import ArtifactMeta, ScheduleFile, TaskState
from app.events import artifacts
from app.events.errors import NotFound, RevisionConflict
from app.events.schema import SCHEMA_VERSION, Budget, BudgetItem, EventInput, Venue
from app.events.store import EventStore, migrate, new_event_id, safe_folder_name

KST = timezone(timedelta(hours=9))


def make_input(**kw) -> EventInput:
    base = dict(
        title="2026 연구성과 공유회",
        kind="공유회",
        purpose="성과 공유",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST),
        ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST),
        venue=Venue(name="가상관 101호", kind="강의실"),
        budget=Budget(source="가상사업비", items=[BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명")]),
    )
    base.update(kw)
    return EventInput(**base)


@pytest.fixture
def store(tmp_path):
    return EventStore(tmp_path / "행사")


# ---- 만들기·읽기 -------------------------------------------------------------

def test_create_makes_folder_and_files(store):
    ev, name = store.create(make_input())
    assert name == "2026-12-04_2026 연구성과 공유회"
    folder = store.root / name
    for sub in ("outputs", "receipts", "private", "log"):
        assert (folder / sub).is_dir()
    raw = json.loads((folder / "event.json").read_text(encoding="utf-8"))
    assert raw["id"] == ev.id and raw["schema_version"] == SCHEMA_VERSION == 2
    assert ev.id.startswith("e_")
    assert ev.created_at.utcoffset() == timedelta(hours=9)
    assert ev.updated_at.utcoffset() == timedelta(hours=9)
    assert not list(folder.glob("*.tmp"))  # 임시 파일이 남지 않음


def test_roundtrip_get(store):
    ev, name = store.create(make_input())
    got, got_name = store.get(ev.id)
    assert got == ev and got_name == name
    assert store.folder(ev.id) == store.root / name


def test_naive_datetime_gets_kst(store):
    ev, _ = store.create(make_input(starts_at=datetime(2026, 12, 4, 14, 0), ends_at=None))
    assert ev.starts_at.utcoffset() == timedelta(hours=9)


def test_get_missing_raises_notfound(store):
    store.create(make_input())
    with pytest.raises(NotFound) as ei:
        store.get("e_없음")
    assert "찾을 수 없습니다" in str(ei.value)


def test_ids_sort_by_time():
    import time
    a = new_event_id()
    time.sleep(0.003)
    b = new_event_id()
    assert a < b and len(a) == len(b) == 28


# ---- 폴더 이름 ---------------------------------------------------------------

def test_folder_name_strips_forbidden_chars():
    name = safe_folder_name("2026-12-04", 'A<B>C:D"E/F\\G|H?I*J\x01K. . ')
    assert name == "2026-12-04_ABCDEFGHIJK"


def test_folder_name_length_limit_and_trailing():
    name = safe_folder_name("2026-12-04", "가" * 100)
    assert len(name) == 60
    assert safe_folder_name("2026-12-04", "...") == "2026-12-04_행사"


def test_duplicate_folder_gets_suffix(store):
    _, n1 = store.create(make_input())
    _, n2 = store.create(make_input())
    _, n3 = store.create(make_input())
    assert n2 == n1 + "-2" and n3 == n1 + "-3"


def test_duplicate_suffix_respects_length(store):
    _, n1 = store.create(make_input(title="나" * 100))
    _, n2 = store.create(make_input(title="나" * 100))
    assert len(n1) == 60 and len(n2) == 60 and n2.endswith("-2")


# ---- 수정 ------------------------------------------------------------------

def test_update_increments_revision_and_keeps_folder(store):
    ev, name = store.create(make_input())
    new = store.update(ev.id, make_input(title="바뀐 제목", starts_at=datetime(2027, 1, 8, 10, tzinfo=KST),
                                         ends_at=None), ev.revision)
    assert new.revision == ev.revision + 1
    assert new.created_at == ev.created_at
    assert new.title == "바뀐 제목"
    _, same = store.get(ev.id)
    assert same == name  # 폴더 이름은 그대로
    assert [n for _, n in store.list()] == [name]


def test_update_revision_conflict(store):
    ev, _ = store.create(make_input())
    store.update(ev.id, make_input(title="첫 수정"), ev.revision)
    with pytest.raises(RevisionConflict):
        store.update(ev.id, make_input(title="옛 화면에서 수정"), ev.revision)
    assert store.get(ev.id)[0].title == "첫 수정"


# ---- 목록·외부 변경 ------------------------------------------------------------

def test_list_skips_broken_folders(store):
    ev, _ = store.create(make_input())
    (store.root / "깨진폴더").mkdir()
    (store.root / "깨진폴더" / "event.json").write_text("{깨짐", encoding="utf-8")
    (store.root / "빈폴더").mkdir()
    (store.root / "필드없음").mkdir()
    (store.root / "필드없음" / "event.json").write_text('{"id": "e_x"}', encoding="utf-8")
    (store.root / "파일.txt").write_text("x", encoding="utf-8")
    assert [e.id for e, _ in store.list()] == [ev.id]


def test_list_sorted_by_start(store):
    late, _ = store.create(make_input(starts_at=datetime(2027, 3, 1, 9, tzinfo=KST), ends_at=None))
    early, _ = store.create(make_input())
    assert [e.id for e, _ in store.list()] == [early.id, late.id]


def test_list_missing_root(tmp_path):
    assert EventStore(tmp_path / "없음").list() == []


def test_external_rename_is_found(store):
    ev, name = store.create(make_input())
    store.get(ev.id)  # 캐시에 넣음
    (store.root / name).rename(store.root / "동료가_바꾼_이름")
    _, got = store.get(ev.id)
    assert got == "동료가_바꾼_이름"


def test_external_edit_is_reflected(store):
    ev, name = store.create(make_input())
    store.get(ev.id)
    path = store.root / name / "event.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["title"] = "밖에서 고침"
    raw["revision"] = 5
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    got, _ = store.get(ev.id)
    assert got.title == "밖에서 고침" and got.revision == 5
    with pytest.raises(RevisionConflict):
        store.update(ev.id, make_input(), ev.revision)


# ---- 버전 변환 ---------------------------------------------------------------

def test_migrate_current_passthrough():
    raw = {"schema_version": SCHEMA_VERSION, "id": "e_a", "title": "x"}
    assert migrate(raw) == raw


def test_migrate_missing_version_treated_as_v1():
    assert migrate({"id": "e_a"})["schema_version"] == SCHEMA_VERSION


def test_migrate_newer_version_rejected():
    with pytest.raises(ValueError):
        migrate({"schema_version": 99})


# ---- 일정 상태 파일 ------------------------------------------------------------

def test_schedule_roundtrip(store):
    ev, name = store.create(make_input())
    assert store.read_schedule(ev.id) == ScheduleFile()
    sf = ScheduleFile(tasks={"basic_info": TaskState(status="완료", memo="메모")})
    store.write_schedule(ev.id, sf)
    assert store.read_schedule(ev.id) == sf
    assert (store.root / name / "schedule.json").is_file()


# ---- 산출물 ------------------------------------------------------------------

def _meta(ev, module_id="plan"):
    from app.modules import registry
    m = registry.get(module_id)
    paths = [*m.requires, *m.uses] if m else ["title"]
    return ArtifactMeta(
        module_id=module_id,
        created_at=datetime(2026, 11, 15, 10, tzinfo=KST),
        files=["계획서.md"],
        field_hashes=artifacts.hash_fields(ev, paths),
    )


def test_hash_fields_stable_and_16_chars(store):
    ev, _ = store.create(make_input())
    h = artifacts.hash_fields(ev, ["title", "venue.name", "budget", "starts_at", "없는필드"])
    assert all(len(v) == 16 for v in h.values())
    assert h == artifacts.hash_fields(ev, ["title", "venue.name", "budget", "starts_at", "없는필드"])


def test_artifact_not_stale_when_unchanged(store):
    ev, _ = store.create(make_input())
    folder = store.folder(ev.id)
    artifacts.write_meta(folder, _meta(ev))
    assert (folder / "outputs" / "plan" / "meta.json").is_file()
    views = artifacts.list_artifacts(ev, folder)
    assert len(views) == 1
    v = views[0]
    assert v.module_name == "계획서(안)" and v.changes.items == [] and v.files == ["계획서.md"]


def test_artifact_stale_after_change(store):
    ev, _ = store.create(make_input())
    folder = store.folder(ev.id)
    artifacts.write_meta(folder, _meta(ev))
    new = store.update(ev.id, make_input(
        starts_at=datetime(2026, 12, 11, 14, tzinfo=KST), ends_at=datetime(2026, 12, 11, 17, tzinfo=KST),
        venue=Venue(name="다른관 202호")), ev.revision)
    v = artifacts.list_artifacts(new, folder)[0]
    assert [i.text for i in v.changes.items] == ["기본정보 바뀜(일시, 장소, 종료 시각)"]


def test_artifact_skips_broken_meta(store):
    ev, _ = store.create(make_input())
    folder = store.folder(ev.id)
    (folder / "outputs" / "poster").mkdir(parents=True)
    (folder / "outputs" / "poster" / "meta.json").write_text("깨짐", encoding="utf-8")
    assert artifacts.list_artifacts(ev, folder) == []


def test_field_labels_cover_required():
    for p in ["title", "starts_at", "ends_at", "venue", "venue.name", "audience", "audience.capacity",
              "program", "budget", "purpose", "summary", "organizer"]:
        assert p in artifacts.FIELD_LABELS
    assert artifacts.FIELD_LABELS["starts_at"] == "일시"
    assert artifacts.FIELD_LABELS["audience.capacity"] == "인원"
