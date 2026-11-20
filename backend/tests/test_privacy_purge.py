"""삭제(F) 시험 — docs/stage3-design.md 2-9, 9장 '삭제' 행.

값은 모두 지어낸 것이다(이름 '가상NN'꼴, 전화 010-0000-xxxx, 메일 example.com). 번호판 꼴 값은 커밋 전 형태
검사에 걸리지 않게 조각을 이어 만든다.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import privacy
from app.contracts import (
    Attendee, DocView, ExportRecord, Finding, GenerationRecord, PrivacyState, PrivateNames, RosterFile, ScheduleFile,
    TaskState,
)
from app.docs import store as ds
from app.events.schema import EventInput
from app.events.store import EventStore
from app.privacy import purge as pg
from app.privacy import redact, retention, service
from app.privacy import state as st

KST = timezone(timedelta(hours=9))
PLATE_1 = "12" + "가" + "3456"
PLATE_2 = "3" + "나" + "0001"
# 지어낸 이름
G1, G2, MC, MASK = "가상일", "가상이", "가상삼", "가상사"
P5, P6 = "가상오", "가상육"
EN1 = "Gasang Il"
ALL_NAMES = [G1, G2, MC, MASK, P5, P6, EN1]


def _sha(text: str) -> str:
    return ds.sha256_text(text)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _hwpx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", f"<hs:sec><hp:p><hp:t>{text}</hp:t></hp:p></hs:sec>")
    return buf.getvalue()


def _doc_module(folder: Path, module: str, *, document: str, generation: str, export_names: bool,
                exports: bool = True) -> None:
    """2단계 글 문서 저장소와 같은 모양: document.md·generations·meta(생성 기록·내보내기 기록)."""
    base = folder / "outputs" / module
    _write(base / "document.md", document)
    _write(base / "generations" / "g_1.md", generation)
    snap = {"findings": [{"level": "주의", "kind": "날짜 표기", "message": "확인", "excerpt": generation[:20]}],
            "checked_sha256": _sha(generation)}
    _write(base / "generations" / "g_1.json", json.dumps(snap, ensure_ascii=True))   # \uXXXX로 적힌 이름도
    now = datetime(2026, 11, 20, 10, tzinfo=KST)
    recs = []
    if exports:
        (base / "exports").mkdir(parents=True, exist_ok=True)
        (base / "exports" / f"{module}.pdf").write_bytes(b"%PDF-1.4\n%binary\n")
        (base / "exports" / f"{module}.hwpx").write_bytes(_hwpx(document if export_names else "본문"))
        for fmt in ("pdf", "hwpx"):
            recs.append(ExportRecord(format=fmt, file=f"exports/{module}.{fmt}", from_sha256=_sha(document),
                                     bundle_id="example-default", at=now))
    meta = ds.DocMeta(
        module_id=module, created_at=now, files=["document.md"], field_hashes={},
        generated_sha256=_sha(generation), checked_sha256=_sha(document),
        findings=[Finding(level="주의", kind="날짜 표기", message="확인", excerpt=document[:30])],
        generations=[GenerationRecord(id="g_1", created_at=now, file="generations/g_1.md", sha256=_sha(generation))],
        latest_generation="g_1", latest_part_sha={"main": _sha(generation)}, exports=recs,
    )
    _write(base / "meta.json", meta.model_dump_json(indent=2))


@pytest.fixture
def ev(tmp_path):
    store = EventStore(tmp_path / "events")
    (tmp_path / "events").mkdir()
    event, name = store.create(EventInput(
        title="가상 공유회", kind="공유회",
        starts_at=datetime(2026, 12, 4, 14, tzinfo=KST), ends_at=datetime(2026, 12, 5, 17, tzinfo=KST)))
    folder = store.root / name
    # 개인정보 폴더
    _write(folder / "private" / "names.json",
           PrivateNames(guests={1: G1, 2: G2}, mc=MC, mask=[MASK]).model_dump_json(indent=2))
    roster = RosterFile(revision=3, attendees=[
        Attendee(id="a_1", category="내빈", name=G1, name_en=EN1, guest_no=1, phone="010-0000-0001",
                 email="g1@example.com", car_plate=PLATE_1, source_values={"s1": {"phone": "h" * 16, "name": "n" * 16}}),
        Attendee(id="a_2", name=P5, phone="010-0000-0002", car_plate=PLATE_2),
        Attendee(id="a_3", name=P6),
    ])
    _write(privacy.roster_path(folder), roster.model_dump_json(indent=2))
    privacy.roster_salt_path(folder).write_bytes(b"\x00" * 32)
    _write(folder / "private" / "outputs" / "nameplate" / "nameplate.pdf", "%PDF name")
    _write(folder / "private" / "outputs" / "notice" / "recipients.csv", "phone\n010-0000-0001\n")
    _write(privacy.seating_path(folder), json.dumps({"assignments": {"s1": "a_1", "s2": "a_2"}}))
    _write(privacy.parking_targets_path(folder), json.dumps({"targets": [{"plate": PLATE_1}]}, ensure_ascii=False))
    _write(privacy.parking_runs_path(folder), "{}\n")
    _write(folder / "private" / "stray.txt", "남은 파일")
    _write(privacy.retained_dir(folder) / "signin" / "signin_x.pdf", "%PDF scan")
    # private/ 밖 글 문서
    scen = f"# 시나리오\n\n{G1} 님 인사말씀, 이어서 {G2} 님 축사.\n사회: {MC}\n소개: 가 상 육 님, {EN1}\n"
    _doc_module(folder, "scenario", document=scen, generation=scen, export_names=True)
    press = "# 보도자료\n\n행사를 열었다.\n"
    _doc_module(folder, "press", document=press, generation=press, export_names=False)
    # 사용자가 고친 원고(생성본과 다름)
    plan_gen = f"# 계획\n\n{P5} 담당.\n"
    _doc_module(folder, "plan", document=plan_gen + "고친 줄\n", generation=plan_gen, export_names=True, exports=False)
    # 이름 없는 비문서 모듈 meta
    _write(folder / "outputs" / "nameplate" / "meta.json", json.dumps({"module_id": "nameplate", "files": []}))
    return store, event, folder


def _all_text(folder: Path) -> str:
    out = []
    for p in (folder / "outputs").rglob("*"):
        if p.is_file():
            try:
                out.append(p.read_bytes().decode("utf-8"))
            except UnicodeDecodeError:
                pass
            if p.suffix == ".json":
                out.append(json.dumps(json.loads(p.read_text(encoding="utf-8")), ensure_ascii=False))
    return "\n".join(out)


# ---- 기한 ---------------------------------------------------------------------------------

def test_contact_deadline_is_event_end_plus_5(ev):
    _, event, _ = ev
    assert st.event_end_date(event) == date(2026, 12, 5)        # 이틀 행사 — 종료일 기준
    assert st.contact_deadline(event) == date(2026, 12, 10)
    assert st.contact_purge_opens(event) == date(2026, 12, 6)


def test_default_deadline_d19_and_manual_task_date(ev):
    _, event, _ = ev
    assert st.default_deadline(event) == date(2026, 12, 23)       # 시작일 12-04 + 14 + 5
    sf = ScheduleFile(tasks={"privacy_purge": TaskState(manual_date=date(2026, 12, 30))})
    assert st.default_deadline(event, sf) == date(2027, 1, 4)


@pytest.mark.parametrize("done, until", [
    (date(2026, 11, 20), date(2032, 3, 1)),
    (date(2027, 2, 10), date(2032, 3, 1)),      # 2026학년도(3월~이듬해 2월) 안
    (date(2027, 3, 1), date(2033, 3, 1)),
    (None, None),
])
def test_retain_until_next_school_year_plus_5(done, until):
    assert st.retain_until(done) == until


def test_settled_moves_purge_task_and_clear_restores(ev):
    store, event, folder = ev
    s = service.mark_settled(event, folder, date(2026, 12, 20), store=store)
    assert s.settled_at == date(2026, 12, 20) and s.deadline == date(2026, 12, 25)
    assert s.contact_deadline == date(2026, 12, 10)
    sf = store.read_schedule(event.id)
    assert sf.tasks["privacy_purge"].manual_date == date(2026, 12, 25)
    view = service.build_view(event, folder, date(2026, 12, 21), store=store)
    assert view.default_deadline == date(2026, 12, 23)           # 옮긴 업무 날짜를 D+19 계산에 쓰지 않음
    s2 = service.mark_settled(event, folder, None, store=store)
    assert s2.settled_at is None and s2.deadline is None
    assert store.read_schedule(event.id).tasks["privacy_purge"].manual_date is None


def test_settled_keeps_user_moved_task_date(ev):
    store, event, folder = ev
    from app.contracts import SchedulePatch
    from app.schedule.planner import apply_patch
    store.write_schedule(event.id, apply_patch(ScheduleFile(), "privacy_purge",
                                               SchedulePatch(manual_date=date(2027, 1, 8))))
    service.mark_settled(event, folder, date(2026, 12, 20), store=store)
    assert store.read_schedule(event.id).tasks["privacy_purge"].manual_date == date(2027, 1, 8)


def test_alerts_contact_overdue_and_roster_deadline(ev):
    _, event, folder = ev
    assert service.alerts(event, folder, date(2026, 12, 4)) == []
    soon = service.alerts(event, folder, date(2026, 12, 7))
    assert any("2026. 12. 10." in a and "까지" in a for a in soon)
    late = service.alerts(event, folder, date(2026, 12, 24))
    assert any("차량번호·연락처 파기 기한" in a and "지났" in a for a in late)
    assert any("명단 파기 기한" in a and "D+19" in a for a in late)
    for a in late:
        assert not any(n in a for n in ALL_NAMES)


# ---- 항목표 -------------------------------------------------------------------------------

def test_items_have_counts_but_no_values(ev):
    _, _, folder = ev
    its = {i.scope: i for i in pg.items(folder)}
    assert its[pg.SCOPE_CAR].records == 2 and its[pg.SCOPE_CAR].files == 2
    assert its[pg.SCOPE_CONTACT].records == 2 and its[pg.SCOPE_CONTACT].files == 1
    assert its[pg.SCOPE_ROSTER].records == 3 and its[pg.SCOPE_ROSTER].files == 2   # roster.json + salt
    assert its[pg.SCOPE_NAMES].records == 4
    assert its[pg.SCOPE_SEATING].records == 2
    assert its[pg.SCOPE_OTHER].files == 1
    assert its[pg.SCOPE_DOCS].files >= 4 and its[pg.SCOPE_DOCS].records > 0
    dump = json.dumps([i.model_dump() for i in its.values()], ensure_ascii=False)
    for v in [*ALL_NAMES, "010-0000", "example.com", PLATE_1, PLATE_2]:
        assert v not in dump


# ---- 글 문서 되돌리기 ------------------------------------------------------------------------

def test_redact_replaces_names_with_markers_and_keeps_user_edit_state(ev):
    _, _, folder = ev
    before = {m: ds.user_edited(ds.read_meta(folder, m), ds.current_sha(folder, m)) for m in ("scenario", "press", "plan")}
    assert before == {"scenario": False, "press": False, "plan": True}
    book = redact.load_names(folder)
    res = redact.apply(folder, book)
    assert res.deleted == 2                      # 시나리오 PDF·HWPX
    doc = (folder / "outputs" / "scenario" / "document.md").read_text(encoding="utf-8")
    assert "〔내빈:1〕 님 인사말씀" in doc and "〔내빈:2〕 님 축사" in doc
    assert "사회: 〔사회자〕" in doc
    assert "소개: 〔이름〕 님, 〔내빈:1〕" in doc        # 띄어 쓴 이름·영문 이름
    # 2단계 사용자 수정본 보호: 해시를 따라 바꿔 '생성본 그대로'/'직접 고침'이 그대로다
    after = {m: ds.user_edited(ds.read_meta(folder, m), ds.current_sha(folder, m)) for m in ("scenario", "press", "plan")}
    assert after == before
    meta = ds.read_meta(folder, "scenario", strict=True)
    assert meta.generated_sha256 == ds.current_sha(folder, "scenario")
    assert meta.generations[0].sha256 == meta.generated_sha256
    assert meta.checked_sha256 == meta.generated_sha256
    assert meta.latest_part_sha["main"] == meta.generated_sha256
    assert not ds.has_newer_generation(meta, ds.current_sha(folder, "scenario"))
    assert meta.exports == []                    # 지운 내보내기 기록도 뺌
    assert not (folder / "outputs" / "scenario" / "exports" / "scenario.pdf").exists()
    assert (folder / "outputs" / "scenario" / "exports").is_dir()
    # 이름 없는 원고에서 낸 내보내기는 남는다
    assert (folder / "outputs" / "press" / "exports" / "press.pdf").exists()
    assert len(ds.read_meta(folder, "press").exports) == 2
    assert ds.read_generation(folder, "scenario", "g_1") == doc
    assert redact.remaining_hits(folder, book) == 0


def test_redact_deletes_export_when_source_unknown_but_module_had_names(ev):
    _, _, folder = ev
    extra = folder / "outputs" / "plan" / "exports" / "old.pdf"
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_bytes(b"%PDF old")
    redact.apply(folder)
    assert not extra.exists()


def test_redact_scans_hwpx_even_in_clean_module(ev):
    _, _, folder = ev
    p = folder / "outputs" / "press" / "exports" / "extra.hwpx"
    p.write_bytes(_hwpx(f"<hp:t>가상</hp:t><hp:t>일</hp:t> 참석"))   # 태그 사이에 쪼개진 이름
    redact.apply(folder)
    assert not p.exists()
    assert (folder / "outputs" / "press" / "exports" / "press.hwpx").exists()


# ---- 삭제 ---------------------------------------------------------------------------------

def test_confirm_phrase_and_unknown_scope(ev):
    store, event, folder = ev
    with pytest.raises(pg.PurgeConfirmError):
        service.run_purge(event, folder, pg.ALL_SCOPES, "삭제", store=store)
    with pytest.raises(pg.UnknownScope):
        service.run_purge(event, folder, ["private/all"], pg.CONFIRM_PHRASE, store=store)
    assert privacy.roster_path(folder).exists()
    assert not privacy.deletions_path(folder).exists()
    # 띄어쓰기 차이는 받는다
    pg.check_confirm("  개인정보를   삭제합니다 ")


def test_contact_purge_clears_columns_only(ev):
    store, event, folder = ev
    now = datetime(2026, 12, 7, 9, tzinfo=KST)
    out = service.run_purge(event, folder, pg.CONTACT_SCOPES, pg.CONFIRM_PHRASE, store=store,
                            department="가상지원팀", now=now)
    roster = RosterFile.model_validate_json(privacy.roster_path(folder).read_text(encoding="utf-8"))
    assert roster.revision == 4                         # 열린 명단 화면은 409로 다시 읽는다
    assert all(a.phone == "" and a.email == "" and a.car_plate == "" for a in roster.attendees)
    assert [a.name for a in roster.attendees] == [G1, P5, P6]      # 이름은 남는다(기한 ②)
    assert roster.attendees[0].source_values == {"s1": {"name": "n" * 16}}
    assert not privacy.parking_dir(folder).exists()
    assert not (folder / "private" / "outputs" / "notice").exists()
    assert (folder / "private" / "outputs" / "nameplate" / "nameplate.pdf").exists()
    assert out.counts == {pg.SCOPE_CAR: 2 + 2, pg.SCOPE_CONTACT: 3 + 1}
    s = st.read_state(folder)
    assert s.contact_purged_at == now and s.last_purge_at == now and s.contact_deadline == date(2026, 12, 10)
    sf = store.read_schedule(event.id)
    assert sf.tasks["privacy_contact_purge"].status == "완료"
    assert "privacy_purge" not in sf.tasks
    assert service.alerts(event, folder, date(2026, 12, 12)) == []


def test_full_purge_leaves_only_retained_and_no_names_in_outputs(ev):
    store, event, folder = ev
    book = redact.load_names(folder)                    # 지우기 전 이름 사전(확인용)
    out = service.run_purge(event, folder, list(reversed(pg.ALL_SCOPES)), pg.CONFIRM_PHRASE, store=store,
                            department="가상지원팀")
    assert out.scopes == pg.ALL_SCOPES                  # 되돌리기가 먼저
    # private/에는 retained/만
    assert pg.private_leftovers(folder) == []
    assert sorted(p.name for p in (folder / "private").iterdir()) == ["retained"]
    assert (privacy.retained_dir(folder) / "signin" / "signin_x.pdf").exists()
    assert not privacy.roster_salt_path(folder).exists()
    # outputs/ 아래 이름 0건(띄어 쓴 형 포함), 이름 든 내보내기 없음
    assert redact.remaining_hits(folder, book) == 0
    text = _all_text(folder)
    for n in [*ALL_NAMES, "가 상 육"]:
        assert n not in text
    assert not list((folder / "outputs" / "scenario" / "exports").glob("*"))
    # 삭제 기록: 값 없음, 부서만
    lines = privacy.deletions_path(folder).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["by_department"] == "가상지원팀" and rec["method"] == "삭제"
    assert rec["kept"] and rec["kept"][0].startswith("private/retained/signin/ 파일 1개")
    for v in [*ALL_NAMES, "010-0000", "example.com", PLATE_1, PLATE_2, "signin_x"]:
        assert v not in lines[0]
    sf = store.read_schedule(event.id)
    assert sf.tasks["privacy_purge"].status == "완료" and sf.tasks["privacy_contact_purge"].status == "완료"
    # 다시 열어도 화면이 뜨고 남은 항목은 0
    view = service.build_view(event, folder, date(2026, 12, 30), store=store)
    assert all(i.files == 0 and i.records == 0 for i in view.items)
    assert view.deletions[0].scopes == pg.ALL_SCOPES
    assert any("명단과 names.json이 없어" in n for n in view.notes)


def test_purge_without_docs_scope_keeps_documents(ev):
    store, event, folder = ev
    service.run_purge(event, folder, [pg.SCOPE_OUTPUTS], pg.CONFIRM_PHRASE, store=store)
    assert not (folder / "private" / "outputs").exists()
    assert G1 in (folder / "outputs" / "scenario" / "document.md").read_text(encoding="utf-8")
    assert privacy.roster_path(folder).exists()


# ---- 보존 ---------------------------------------------------------------------------------

def test_store_signin_scan_drops_original_name_and_sets_expiry(ev):
    _, event, folder = ev
    item = retention.store_signin_scan(folder, f"{G1}_서명부.pdf", b"%PDF scan", completed_on=date(2026, 12, 28))
    assert item.path.startswith("signin/signin_") and G1 not in item.path and item.path.endswith(".pdf")
    assert item.retain_until == date(2032, 3, 1) and item.basis == retention.BASIS
    with pytest.raises(ValueError):
        retention.store_signin_scan(folder, "a.exe", b"x")
    # 완결일이 없는 것은 '입력 필요'(None), 입력하면 만료일 계산
    other = [i for i in retention.list_retained(folder) if i.path == "signin/signin_x.pdf"][0]
    assert other.completed_on is None and other.retain_until is None
    upd = service.set_retained_completed(event, folder, "signin/signin_x.pdf", date(2027, 3, 2))
    assert upd.retain_until == date(2033, 3, 1)
    with pytest.raises(FileNotFoundError):
        retention.set_completed_on(folder, "../roster/roster.json", date(2027, 1, 1))
    # 만료가 지나면 알림만
    assert any("보존 기간이 끝난" in a for a in service.alerts(event, folder, date(2032, 3, 2)))
    assert privacy.roster_path(folder).exists()


def test_retained_fallback_from_signin_evidence(ev):
    _, _, folder = ev
    from app.contracts import SigninEvidence, SigninInputs
    inputs = SigninInputs(evidence=SigninEvidence(funding="가상 사업", marked_at=datetime(2026, 12, 5, tzinfo=KST),
                                                  completed_on=date(2026, 12, 28)))
    _write(folder / "outputs" / "signin_paper" / "inputs.json", inputs.model_dump_json())
    item = retention.list_retained(folder)[0]
    assert item.completed_on == date(2026, 12, 28) and item.retain_until == date(2032, 3, 1)


def test_shared_folder_heuristic():
    assert service.shared_folder("/Users/x/Library/CloudStorage/OneDrive-가상/행사")
    assert service.shared_folder(r"\\nas\행사")
    assert service.shared_folder("/Volumes/행사")
    assert not service.shared_folder("/Users/x/Documents/행사")
    assert not service.shared_folder(None)


def test_state_file_roundtrip_and_broken(ev):
    _, event, folder = ev
    assert st.read_state(folder) == PrivacyState()
    st.write_state(folder, PrivacyState(settled_at=date(2026, 12, 20)))
    assert st.refresh(event, st.read_state(folder)).deadline == date(2026, 12, 25)
    privacy.privacy_state_path(folder).write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        st.read_state(folder)


def test_docview_model_unchanged():
    # 되돌리기는 2단계 DocView 계약을 바꾸지 않는다(필드 추가 없음)
    assert "user_edited" in DocView.model_fields


def test_json_structural_fields_are_not_rewritten(tmp_path):
    folder = tmp_path / "ev"
    _write(folder / "private" / "names.json", PrivateNames(mask=["Kim Gasang", "Kim"]).model_dump_json())
    meta = folder / "outputs" / "report" / "meta.json"
    _write(meta, json.dumps({"module_id": "report", "files": ["exports/Kim.pdf"],
                             "findings": [{"excerpt": "Kim 발표"}]}))
    redact.apply(folder)
    data = json.loads(meta.read_text(encoding="utf-8"))
    assert data["files"] == ["exports/Kim.pdf"]            # 경로 칸은 건드리지 않는다
    assert data["findings"][0]["excerpt"] == "〔이름〕 발표"
