"""글 문서 산출물 저장소(B) 시험 — 경계 주석, 사용자 수정본 보호(CAS·409), 생성본 채택, 바뀜 판정,
문서별 입력·이름, 내보내기 기록, 일정 업무 '진행 중'. 값은 모두 지어낸 것이다."""
from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.contracts import ArtifactMeta, ExportRecord, Finding
from app.docs import blocks
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events import artifacts
from app.events.schema import Budget, BudgetItem, EventInput, Venue
from app.events.store import EventStore

KST = timezone(timedelta(hours=9))


def make_input(**kw) -> EventInput:
    base = dict(
        title="가상 연구성과 공유회", kind="공유회", purpose="성과 공유",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST),
        venue=Venue(name="가상관 101호", kind="강의실"),
        budget=Budget(source="가상사업비", items=[BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명")]),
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


def no_check(event, folder, module_id, part, markdown):
    return []


def one_warning(event, folder, module_id, part, markdown):
    return [Finding(level="주의", kind="상투구", message="가짜 주의", line=1)]


def draft(md: str, **kw) -> ds.GenerationDraft:
    return ds.GenerationDraft(markdown=md, **kw)


# ---- 경계 주석 -----------------------------------------------------------------

def test_wrap_find_strip_block():
    table = "| 항목 | 금액 |\n|---|---|\n| 다과비 | 200,000 |"
    md = f"# 계획\n\n{blocks.wrap_block('예산', table)}\n\n끝 문단\n"
    found = blocks.find_blocks(md)
    assert len(found) == 1
    b = found[0]
    assert b.name == "예산" and b.content == table and not b.inline and not b.edited and b.line == 3
    stripped = blocks.strip_block_comments(md)
    assert "<!--" not in stripped and table in stripped
    kept = blocks.strip_block_comments(md, keep_lines=True)
    assert "<!--" not in kept and kept.count("\n") == md.count("\n")   # 줄 번호 유지


def test_inline_block_and_edit_detection():
    line = f"사회 {blocks.wrap_inline('사회자', '가상학과 교수 홍길순')} 진행"
    md = f"# 시나리오\n{line}\n대본 {blocks.wrap_inline('내빈:1', '가상대학교 총장 김가상')}\n"
    bs = blocks.find_blocks(md)
    assert [b.name for b in bs] == ["사회자", "내빈:1"] and all(b.inline for b in bs)
    assert blocks.strip_block_comments(md).splitlines()[1] == "사회 가상학과 교수 홍길순 진행"
    edited = md.replace("홍길순", "홍길동")
    assert blocks.find_blocks(edited)[0].edited


def test_replace_block_only_touches_inside():
    md = f"앞 줄\n{blocks.wrap_block('진행', '| 시각 |\n|---|\n| 14:00 |')}\n뒤 줄 사용자 수정\n"
    out = blocks.replace_block(md, "진행", "| 시각 |\n|---|\n| 15:00 |")
    assert out.startswith("앞 줄\n") and out.endswith("\n뒤 줄 사용자 수정\n")
    assert "15:00" in out and "14:00" not in out
    assert not blocks.find_blocks(out)[0].edited


def test_replace_block_missing_and_edited():
    with pytest.raises(blocks.BlockMissing):
        blocks.replace_block("경계가 사라진 원고\n| 14:00 |\n", "진행", "x")
    md = blocks.wrap_block("진행", "| 14:00 |").replace("14:00", "14:30")
    with pytest.raises(blocks.BlockEdited):
        blocks.replace_block(md, "진행", "| 15:00 |")
    assert "15:00" in blocks.replace_block(md, "진행", "| 15:00 |", force=True)


def test_broken_open_tag_is_skipped():
    md = "<!-- block:예산 sha=abcdef123456 -->\n닫는 주석 없음\n"
    assert blocks.find_blocks(md) == []
    with pytest.raises(blocks.BlockError):
        blocks.wrap_block("이름 공백", "x")


# ---- 경로·모듈 ------------------------------------------------------------------

def test_only_doc_modules(ev):
    _, folder = ev
    with pytest.raises(ds.DocNotFound):
        ds.artifact_dir(folder, "schedule")
    with pytest.raises(ds.DocNotFound):
        ds.artifact_dir(folder, "../plan")
    with pytest.raises(ds.DocNotFound):
        ds.part_path(folder, "press", "approval_body")   # 내부결재 본문은 계획서에만
    assert ds.part_path(folder, "plan", "approval_body").name == "approval_body.md"


# ---- 사용자 저장·CAS ---------------------------------------------------------------

def test_save_new_doc_and_conflict(ev):
    event, folder = ev
    r = ds.save_doc(event, folder, "plan", "# 가상 계획\n", "", checker=one_warning)
    assert r.first_created and (folder / "outputs/plan/document.md").read_text(encoding="utf-8") == "# 가상 계획\n"
    meta = ds.read_meta(folder, "plan")
    assert meta.checked_sha256 == r.sha256 == ds.current_sha(folder, "plan")
    assert meta.findings[0].kind == "상투구" and meta.files == ["document.md"]
    assert "@inputs" in meta.field_hashes and "title" in meta.field_hashes
    # 생성본 없이 사람이 쓴 원고는 '고친 원고'
    assert ds.user_edited(meta, r.sha256)
    # 옛 해시로 저장 → 충돌
    with pytest.raises(ds.DocConflict):
        ds.save_doc(event, folder, "plan", "# 덮어쓰기\n", "", checker=no_check)
    r2 = ds.save_doc(event, folder, "plan", "# 둘째 판\n", r.sha256, checker=no_check)
    assert not r2.first_created and ds.read_meta(folder, "plan").findings == []


def test_crlf_and_external_edit_hash_matches_disk(ev):
    event, folder = ev
    r = ds.save_doc(event, folder, "plan", "줄1\r\n줄2\r\n", None, checker=no_check)
    disk = ds.read_part(folder, "plan")
    assert disk.text == "줄1\r\n줄2\r\n" and disk.sha256 == r.sha256
    # 앱 밖(편집기·동기화)에서 고침 → 저장한 해시로는 저장 못 함
    (folder / "outputs/plan/document.md").write_bytes("다른 PC에서 고침\n".encode())
    with pytest.raises(ds.DocConflict):
        ds.save_doc(event, folder, "plan", "내 판\n", r.sha256, checker=no_check)


# ---- 생성본 채택·보호 ---------------------------------------------------------------

def test_first_generation_becomes_current(ev):
    event, folder = ev
    snap = ds.take_snapshot(event, folder, "plan")
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 1\n", snapshot=snap,
                               info={"provider_id": "가짜", "model": "m", "llm_s": 1.5}))
    assert res.adopted and res.first_created and res.adopted_parts == ["main"]
    meta = ds.read_meta(folder, "plan")
    assert meta.generated_sha256 == res.generation.sha256 == ds.current_sha(folder, "plan")
    assert meta.provider_id == "가짜" and meta.generations[0].llm_s == 1.5
    assert (folder / "outputs/plan" / res.generation.file).read_text(encoding="utf-8") == "# 생성 1\n"
    assert not ds.user_edited(meta, ds.current_sha(folder, "plan"))
    assert not ds.has_newer_generation(meta, ds.current_sha(folder, "plan"))
    assert res.generation.id.startswith("g_")


def test_unedited_doc_is_replaced_by_regeneration(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n"))
    assert res.adopted and not res.first_created
    assert ds.read_part(folder, "plan").text == "# 생성 2\n"
    assert len(ds.read_meta(folder, "plan").generations) == 2


def test_user_edit_protected_on_regeneration(ev):
    event, folder = ev
    g1 = ds.commit_generation(event, folder, "plan", draft("# 생성 1\n")).generation
    cur = ds.current_sha(folder, "plan")
    ds.save_doc(event, folder, "plan", "# 사용자 수정\n", cur, checker=no_check)
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n"))
    assert not res.adopted and res.kept_parts == ["main"]
    assert ds.read_part(folder, "plan").text == "# 사용자 수정\n"
    meta = ds.read_meta(folder, "plan")
    disk = ds.current_sha(folder, "plan")
    assert meta.generated_sha256 == g1.sha256
    assert ds.user_edited(meta, disk) and ds.has_newer_generation(meta, disk)
    # 버리기 → 표시가 꺼지고 파일은 남는다
    ds.dismiss_generation(event, folder, "plan", res.generation.id)
    meta = ds.read_meta(folder, "plan")
    assert not ds.has_newer_generation(meta, disk)
    assert ds.read_generation(folder, "plan", res.generation.id) == "# 생성 2\n"


def test_replace_current_overrides_user_edit(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    ds.save_doc(event, folder, "plan", "# 사용자 수정\n", ds.current_sha(folder, "plan"), checker=no_check)
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n"), replace_current=True)
    assert res.adopted and ds.read_part(folder, "plan").text == "# 생성 2\n"


def test_cas_disk_changed_during_generation(ev):
    """생성 중(AI 호출 중) 다른 PC가 원고를 고치면 커밋 때 디스크 해시를 다시 읽어 덮어쓰지 않는다."""
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    snap = ds.take_snapshot(event, folder, "plan")       # 작업 시작
    (folder / "outputs/plan/document.md").write_text("# 동기화로 들어온 수정\n", encoding="utf-8")
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n", snapshot=snap))
    assert not res.adopted
    assert ds.read_part(folder, "plan").text == "# 동기화로 들어온 수정\n"


def test_adopt_preserves_user_version(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n", findings=[]))
    ds.save_doc(event, folder, "plan", "# 사용자 수정\n", ds.current_sha(folder, "plan"), checker=no_check)
    g2 = ds.commit_generation(event, folder, "plan", draft(
        "# 생성 2\n", findings=[Finding(level="오류", kind="요일", message="가짜")])).generation
    base = ds.current_sha(folder, "plan")
    with pytest.raises(ds.DocConflict):
        ds.adopt_generation(event, folder, "plan", g2.id, base_sha256="0" * 64)
    meta = ds.adopt_generation(event, folder, "plan", g2.id, base_sha256=base)
    assert ds.read_part(folder, "plan").text == "# 생성 2\n"
    assert meta.generated_sha256 == g2.sha256 and meta.findings[0].kind == "요일"
    users = [g for g in meta.generations if g.id.startswith("u_")]
    assert len(users) == 1 and ds.read_generation(folder, "plan", users[0].id) == "# 사용자 수정\n"
    assert users[0].kind == "user" and all(g.kind == "ai" for g in meta.generations if g not in users)
    assert not ds.has_newer_generation(meta, ds.current_sha(folder, "plan"))
    # 사용자판을 다시 채택해도 '고친 원고'로 남아 다음 재생성이 덮지 않는다
    meta = ds.adopt_generation(event, folder, "plan", users[0].id)
    disk = ds.current_sha(folder, "plan")
    assert ds.read_part(folder, "plan").text == "# 사용자 수정\n" and ds.user_edited(meta, disk)
    assert not ds.commit_generation(event, folder, "plan", draft("# 생성 3\n")).adopted


def test_adopt_unknown_generation(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    with pytest.raises(ds.DocNotFound):
        ds.adopt_generation(event, folder, "plan", "g_없음")
    with pytest.raises(ds.DocNotFound):
        ds.read_generation(folder, "plan", "../meta")


def test_archive_generation_not_newer(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    rec = ds.archive_generation(event, folder, "plan", draft("# 버린 재작성본\n", info={"rejected_rewrite": True}))
    meta = ds.read_meta(folder, "plan")
    assert rec.id in {g.id for g in meta.generations}
    assert not ds.has_newer_generation(meta, ds.current_sha(folder, "plan"))
    with pytest.raises(ValueError):
        ds.archive_generation(event, folder, "plan", draft("x", info={"없는필드": 1}))


def test_approval_body_part_protected_separately(ev):
    event, folder = ev
    r = ds.commit_generation(event, folder, "plan", draft("# 계획\n", parts={"approval_body": "수신  내부결재\n"}))
    assert set(r.adopted_parts) == {"main", "approval_body"}
    assert ds.read_meta(folder, "plan").files == ["document.md", "approval_body.md"]
    ab = ds.current_sha(folder, "plan", "approval_body")
    ds.save_doc(event, folder, "plan", "수신  내부결재\n고침\n", ab, part="approval_body", checker=no_check)
    r2 = ds.commit_generation(event, folder, "plan", draft("# 계획 2\n", parts={"approval_body": "새 본문\n"}))
    assert r2.adopted_parts == ["main"] and r2.kept_parts == ["approval_body"]
    meta = ds.read_meta(folder, "plan")
    ab_now = ds.current_sha(folder, "plan", "approval_body")
    assert ds.has_newer_generation(meta, ab_now, "approval_body")
    assert not ds.has_newer_generation(meta, ds.current_sha(folder, "plan"))
    assert ds.read_generation(folder, "plan", r2.generation.id, "approval_body") == "새 본문\n"


# ---- 잠금 -----------------------------------------------------------------------

def test_lock_not_held_during_ai_call_and_commit_runs_in_thread(ev):
    event, folder = ev
    seen: dict = {}

    async def fake_job():
        snap = ds.take_snapshot(event, folder, "plan")
        await asyncio.sleep(0.01)                           # AI 호출 자리
        seen["locked_during_ai"] = ds.is_locked(event.id, "plan")
        loop_thread = threading.get_ident()
        orig = ds._write_meta

        def spy(f, meta):
            seen["write_thread"] = threading.get_ident()
            seen["locked_while_writing"] = ds.is_locked(event.id, "plan")
            orig(f, meta)

        ds._write_meta = spy
        try:
            res = await ds.commit_generation_async(event, folder, "plan", draft("# 비동기\n", snapshot=snap))
        finally:
            ds._write_meta = orig
        seen["loop_thread"] = loop_thread
        return res

    res = asyncio.run(fake_job())
    assert res.adopted
    assert seen["locked_during_ai"] is False
    assert seen["locked_while_writing"] is True
    assert seen["write_thread"] != seen["loop_thread"]
    assert not ds.is_locked(event.id, "plan")


# ---- 문서별 입력·이름 ------------------------------------------------------------

def test_inputs_roundtrip_and_validation(ev):
    event, folder = ev
    assert ds.read_inputs(folder, "press").mode == "사전"
    v = ds.save_inputs(event, folder, "coop_letter", {"approval_ref": "가상-123(2026. 11. 1.)",
                                                     "reply_due": "2026-11-27"})
    assert ds.read_inputs(folder, "coop_letter") == v
    with pytest.raises(ValidationError):
        ds.save_inputs(event, folder, "press", {"mode": "중간"})
    (folder / "outputs/press").mkdir(parents=True, exist_ok=True)
    (folder / "outputs/press/inputs.json").write_text("깨짐", encoding="utf-8")
    with pytest.raises(ValueError):
        ds.read_inputs(folder, "press")
    assert ds.inputs_dict(folder, "press")["mode"] == "사전"   # 화면용은 기본값


def test_private_names(ev):
    event, folder = ev
    assert ds.read_names(folder) == ds.PrivateNames()
    names = ds.PrivateNames(guests={1: "김가상"}, mc="이가상", mask=["박가상"])
    ds.save_names(event, folder, names)
    assert (folder / "private/names.json").is_file()
    assert ds.read_names(folder) == names
    # inputs.json에는 이름이 들어가지 않는다(내빈은 번호만)
    ds.save_inputs(event, folder, "scenario", {"guests": [{"no": 1, "position": "총장"}]})
    assert "김가상" not in (folder / "outputs/scenario/inputs.json").read_text(encoding="utf-8")


# ---- 바뀜 판정 -------------------------------------------------------------------

def test_record_export_replaces_same_format_role(ev):
    """같은 형식·역할 내보내기 기록은 바꾼다. (바뀜 판정 시험은 test_changes.py로 옮겼다)"""
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 계획\n"))
    for name in ("exports/a.hwpx", "exports/b.hwpx"):
        ds.record_export(event, folder, "plan", ExportRecord(format="hwpx", file=name,
                                                             from_sha256=ds.current_sha(folder, "plan"),
                                                             bundle_id="example-default", at=datetime.now(KST)))
    assert [e.file for e in ds.read_meta(folder, "plan").exports] == ["exports/b.hwpx"]


def test_list_artifacts_enriched(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 계획 1\n",
                         findings=[Finding(level="오류", kind="요일", message="가짜")]))
    ds.save_doc(event, folder, "plan", "# 사용자 수정\n", ds.current_sha(folder, "plan"), checker=one_warning)
    ds.commit_generation(event, folder, "plan", draft("# 계획 2\n"))
    v = artifacts.list_artifacts(event, folder)[0]
    assert v.module_id == "plan" and v.user_edited and v.has_newer_generation
    assert v.finding_counts == {"오류": 0, "주의": 1}
    assert v.files == ["document.md"]


def test_list_artifacts_old_meta_still_reads(ev):
    """1단계 meta.json(새 필드 없음)도 그대로 읽히고, 원고가 없으면 새 표시는 꺼져 있다."""
    event, folder = ev
    old = ArtifactMeta(module_id="plan", created_at=datetime(2026, 11, 15, 10, tzinfo=KST), files=["계획서.md"],
                       field_hashes=artifacts.hash_fields(event, ["title"]))
    artifacts.write_meta(folder, old)
    v = artifacts.list_artifacts(event, folder)[0]
    assert v.files == ["계획서.md"] and not v.user_edited and not v.has_newer_generation
    assert v.changes.items == [] and v.finding_counts == {}


def test_external_edit_findings_recomputed(ev, monkeypatch):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 계획\n", findings=[]))
    (folder / "outputs/plan/document.md").write_text("# 앱 밖에서 고침\n", encoding="utf-8")
    monkeypatch.setattr(ds, "default_checker", one_warning)
    meta = ds.read_meta(folder, "plan")
    got = doc_stale.current_findings(event, folder, "plan", meta, ds.read_part(folder, "plan"))
    assert [f.kind for f in got] == ["상투구"]
    assert ds.read_meta(folder, "plan").findings == []        # 읽기는 저장하지 않는다


def test_default_checker_strips_comments_and_escapes(ev):
    event, folder = ev
    md = ("# 가상 연구성과 공유회 계획(안)\n"
          f"{blocks.wrap_block('개요', '| 일시 | 2026. 12. 4.(금) 14:00 |')}\n"
          "장소: 가상관 101호, 40명, 200,000원\n")
    found = ds.default_checker(event, folder, "plan", "main", md)
    assert not any(f.kind == "남은 기호" for f in found)
    assert not any("<!--" in f.excerpt for f in found)
    # 이스케이프된 틀린 연도는 정규화 뒤 잡힌다
    bad = md.replace("2026. 12. 4.(금)", "2025\\. 12. 4.(금)")
    kinds = {f.kind for f in ds.default_checker(event, folder, "plan", "main", bad)}
    assert "근거 없는 날짜" in kinds or "필수 사실 누락" in kinds


# ---- 일정 업무 '진행 중' -----------------------------------------------------------

def test_mark_tasks_in_progress(store, ev):
    event, _ = ev
    from app.contracts import ScheduleFile, TaskState
    store.write_schedule(event.id, ScheduleFile(tasks={"venue_deadline": TaskState(status="완료")}))
    changed = ds.mark_tasks_in_progress(store, event.id, "venue")
    assert changed == ["venue_request"]
    sf = store.read_schedule(event.id)
    assert sf.tasks["venue_request"].status == "진행 중" and sf.tasks["venue_deadline"].status == "완료"
    assert ds.mark_tasks_in_progress(store, event.id, "venue") == []      # 두 번째는 그대로
    assert ds.mark_tasks_in_progress(store, event.id, "press") == []      # 연결된 업무 없음


def test_missing_requires(store):
    event, _ = store.create(make_input(purpose=""))
    assert ds.missing_requires(event, "plan") == ["purpose"]
    assert ds.missing_requires(event, "budget_table") == []


# ---- 검토 회귀 시험 ----------------------------------------------------------------

def test_replace_current_preserves_user_version(ev):
    """replace_current로 덮어도 사용자가 고친 원고는 사용자판(u_)으로 남는다."""
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n", parts={"approval_body": "본문 1\n"}))
    ds.save_doc(event, folder, "plan", "# 사용자 수정 중요\n", ds.current_sha(folder, "plan"), checker=no_check)
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n", parts={"approval_body": "본문 2\n"}),
                               replace_current=True)
    assert res.adopted and ds.read_part(folder, "plan").text == "# 생성 2\n"
    meta = ds.read_meta(folder, "plan")
    users = [g for g in meta.generations if g.id.startswith("u_")]
    assert len(users) == 1 and ds.read_generation(folder, "plan", users[0].id) == "# 사용자 수정 중요\n"
    assert not ds.user_edited(meta, ds.current_sha(folder, "plan"))
    # 고치지 않은 원고를 replace_current로 덮으면 사용자판을 만들지 않는다
    ds.commit_generation(event, folder, "plan", draft("# 생성 3\n"), replace_current=True)
    assert len([g for g in ds.read_meta(folder, "plan").generations if g.id.startswith("u_")]) == 1


def test_findings_recomputed_when_event_or_inputs_change(ev, monkeypatch):
    """대조 결과는 원고가 같아도 기본정보·문서별 입력이 바뀌면 다시 검사한다."""
    event, folder = ev

    def by_date(e, f, module_id, part, md):
        return [Finding(level="오류", kind="요일", message=e.starts_at.date().isoformat())]

    monkeypatch.setattr(ds, "default_checker", by_date)
    r = ds.save_doc(event, folder, "press", "# 보도자료\n", "")
    meta = ds.read_meta(folder, "press")
    disk = ds.read_part(folder, "press")
    assert meta.check_fingerprint and meta.checked_sha256 == r.sha256
    calls = []
    monkeypatch.setattr(ds, "default_checker", lambda *a: calls.append(1) or by_date(*a))
    assert [f.message for f in doc_stale.current_findings(event, folder, "press", meta, disk)] == ["2026-12-04"]
    assert calls == []                                       # 같은 입력 → 저장값
    moved = event.model_copy(update={"starts_at": datetime(2027, 3, 18, 14, 0, tzinfo=KST),
                                     "ends_at": datetime(2027, 3, 18, 17, 0, tzinfo=KST)})
    assert [f.message for f in doc_stale.current_findings(moved, folder, "press", meta, disk)] == ["2027-03-18"]
    assert calls == [1]
    ds.save_inputs(event, folder, "press", {"mode": "사후", "actual_attendance": 38})
    doc_stale.current_findings(event, folder, "press", meta, disk)
    assert calls == [1, 1]                                   # 입력이 바뀜 → 다시 검사
    # 지문이 없는 옛 meta도 다시 검사한다(바로 앞과 같은 원고·지문의 메모리 캐시는 비우고 본다)
    doc_stale._recheck_cache.clear()
    old = meta.model_copy(update={"check_fingerprint": None})
    doc_stale.current_findings(event, folder, "press", old, disk)
    assert len(calls) == 3


def test_user_version_does_not_claim_stale_findings(ev, monkeypatch):
    """앱 밖에서 고친 원고를 사용자판으로 남길 때 옛 원고의 대조 결과를 붙이지 않는다."""
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft(
        "# 생성 1\n", findings=[Finding(level="오류", kind="요일", message="AI1 오류")]))
    (folder / "outputs/plan/document.md").write_text("# 앱 밖에서 고침\n", encoding="utf-8")
    g2 = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n")).generation
    meta = ds.adopt_generation(event, folder, "plan", g2.id)
    user = next(g for g in meta.generations if g.id.startswith("u_"))
    meta = ds.adopt_generation(event, folder, "plan", user.id)
    assert meta.checked_sha256 is None and meta.findings == []
    monkeypatch.setattr(ds, "default_checker", no_check)
    got = doc_stale.current_findings(event, folder, "plan", meta, ds.read_part(folder, "plan"))
    assert got == []


def test_user_version_keeps_findings_of_same_text(ev):
    """앱에서 저장한 원고(검사 결과가 그 원고의 것)는 사용자판에도 결과가 그대로 간다."""
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    ds.save_doc(event, folder, "plan", "# 사용자 수정\n", ds.current_sha(folder, "plan"), checker=one_warning)
    g2 = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n")).generation
    meta = ds.adopt_generation(event, folder, "plan", g2.id)
    user = next(g for g in meta.generations if g.id.startswith("u_"))
    meta = ds.adopt_generation(event, folder, "plan", user.id)
    assert meta.checked_sha256 == ds.current_sha(folder, "plan") and [f.kind for f in meta.findings] == ["상투구"]


def test_archive_before_commit_keeps_first_created(ev):
    event, folder = ev
    ds.archive_generation(event, folder, "plan", draft("# 버린 재작성본\n", info={"rejected_rewrite": True}))
    assert artifacts.list_artifacts(event, folder) == []      # 원고가 없으면 카드도 없다
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    assert res.first_created and res.adopted
    assert len(ds.read_meta(folder, "plan").generations) == 2
    assert [v.module_id for v in artifacts.list_artifacts(event, folder)] == ["plan"]
    # 사용자 저장도 같은 기준(원고 파일 유무)
    ds.archive_generation(event, folder, "press", draft("# 버린 보도자료\n"))
    assert ds.save_doc(event, folder, "press", "# 보도자료\n", "", checker=no_check).first_created


def test_invalid_draft_leaves_no_files(ev):
    event, folder = ev
    gdir = folder / "outputs/plan/generations"
    with pytest.raises(ValueError):
        ds.commit_generation(event, folder, "plan", draft("# x\n", info={"bogus": 1}))
    with pytest.raises(ds.DocNotFound):
        ds.commit_generation(event, folder, "press", draft("# x\n", parts={"approval_body": "y"}))
    with pytest.raises(ValueError):
        ds.archive_generation(event, folder, "plan", draft("# x\n", parts={"main": "y"}))
    assert not gdir.exists() or list(gdir.iterdir()) == []
    assert not (folder / "outputs/press/generations").exists() or \
        list((folder / "outputs/press/generations").iterdir()) == []


def test_concurrent_save_and_commit_never_lose_user_text(ev):
    """사용자 저장과 생성본 커밋이 동시에 들어와도 사용자 원고는 덮이지 않는다(CAS + 잠금).

    결과는 둘 중 하나다: 저장이 먼저면 커밋이 사용자 수정을 보고 비켜 가고, 커밋이 먼저면 저장이 409로 막힌다.
    """
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 0\n"))
    seen = set()
    for i in range(30):
        base = ds.current_sha(folder, "plan")
        user_text = f"# 사용자 {i}\n"
        ai_text = f"# 생성 {i + 1}\n"
        barrier = threading.Barrier(2)
        out: dict = {}

        def save():
            barrier.wait()
            try:
                out["save"] = ds.save_doc(event, folder, "plan", user_text, base, checker=no_check)
            except ds.DocConflict:
                out["save"] = None

        def commit():
            barrier.wait()
            out["commit"] = ds.commit_generation(event, folder, "plan", draft(ai_text))

        ts = [threading.Thread(target=save), threading.Thread(target=commit)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        disk = ds.read_part(folder, "plan").text
        if out["save"] is not None:
            assert disk == user_text and not out["commit"].adopted
            seen.add("save_first")
        else:
            assert disk == ai_text and out["commit"].adopted
            seen.add("commit_first")
        meta = ds.read_meta(folder, "plan")
        assert meta.generations[-1].sha256 == ds.sha256_text(ai_text)
        # 다음 회차를 위해 생성본 상태로 되돌린다(사용자판은 보존된다)
        ds.adopt_generation(event, folder, "plan", out["commit"].generation.id)
    assert seen   # 어느 쪽이 먼저든 불변식이 지켜진다


# ---- 표 다시 채우기 보조(record_refill·prose_hashes)·생성 기록 kind·장소 기한 주의 -----------------

def test_record_refill_marks_refilled_not_user_edited(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    disk = ds.read_part(folder, "plan")
    saved = ds.save_doc(event, folder, "plan", "# 생성 1 (표 다시 채움)\n", disk.sha256, checker=no_check)
    assert ds.user_edited(ds.read_meta(folder, "plan"), saved.sha256)
    ds.record_refill(event, folder, "plan", refilled_sha=saved.sha256, block_hashes={"표:개요": "h"},
                     field_hashes={"program": "p"})
    meta = ds.read_meta(folder, "plan")
    assert meta.refilled_sha256 == saved.sha256 and not ds.user_edited(meta, saved.sha256)
    assert meta.block_hashes["표:개요"] == "h" and meta.field_hashes["program"] == "p"
    # 그 뒤 사용자가 고치면 다시 '직접 고침'
    s2 = ds.save_doc(event, folder, "plan", "# 내가 고침\n", saved.sha256, checker=no_check)
    assert ds.user_edited(ds.read_meta(folder, "plan"), s2.sha256)
    # 고치지 않은 원고로 보므로 새 생성본은 바로 채택된다 — 채택하면 refilled 표시는 지운다
    ds.save_doc(event, folder, "plan", "# 생성 1 (표 다시 채움)\n", s2.sha256, checker=no_check)
    res = ds.commit_generation(event, folder, "plan", draft("# 생성 2\n"))
    assert res.adopted and ds.read_meta(folder, "plan").refilled_sha256 is None


def test_record_refill_skips_when_disk_changed(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 생성 1\n"))
    ds.record_refill(event, folder, "plan", refilled_sha="0" * 64)
    assert ds.read_meta(folder, "plan").refilled_sha256 is None


def test_record_refill_part(ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", draft("# 계획\n", parts={"approval_body": "본문 1\n"}))
    disk = ds.read_part(folder, "plan", "approval_body")
    s = ds.save_doc(event, folder, "plan", "본문 1(새 값)\n", disk.sha256, part="approval_body", checker=no_check)
    ds.record_refill(event, folder, "plan", part="approval_body", refilled_sha=s.sha256)
    meta = ds.read_meta(folder, "plan")
    assert meta.parts["approval_body"].refilled_sha256 == s.sha256
    assert not ds.user_edited(meta, s.sha256, "approval_body") and meta.refilled_sha256 is None


def test_snapshot_prose_hashes_follow_ai_part_only(store, ev):
    event, folder = ev
    snap = ds.take_snapshot(event, folder, "plan")
    assert {p for p in snap.prose_hashes if not p.startswith("@")} == set(ds.tracked_paths(ds.doc_module("plan")))
    ds.commit_generation(event, folder, "plan", draft("# 계획\n", snapshot=snap))
    assert ds.read_meta(folder, "plan").prose_hashes == snap.prose_hashes
    # 단가만 바꾸면(합계 그대로) AI에게 나간 부분은 같다 / 합계가 바뀌면 다르다
    items = [BudgetItem(name="다과비", unit_price=4000, quantity=50, unit="명")]
    same_total = store.update(event.id, make_input(budget=Budget(source="가상사업비", items=items)), event.revision)
    assert ds.prose_hashes(same_total, "plan")["budget"] == snap.prose_hashes["budget"]
    assert ds.prose_hashes(same_total, "plan", ["budget"]) == {"budget": snap.prose_hashes["budget"]}
    # 예산표 문서는 예산·인원이 서술에 없다
    assert ds.prose_hashes(same_total, "budget_table")["budget"] == ds.prose_hashes(event, "budget_table")["budget"]


def test_generation_kind_code(ev):
    event, folder = ev
    r = ds.commit_generation(event, folder, "budget_table", draft("# 예산표\n", kind="code"))
    assert r.generation.kind == "code"
    meta = ds.read_meta(folder, "budget_table")
    assert meta.generations[0].kind == "code" and ds.adopted_generation(meta).id == r.generation.id
    with pytest.raises(ValidationError):
        ds.GenerationDraft(markdown="x", kind="user")


def test_venue_deadline_notice(ev):
    from datetime import date

    event, folder = ev       # 행사일 2026-12-04
    fixed = lambda e, f: date(2026, 11, 27)   # noqa: E731
    n = doc_stale.venue_deadline_notice(event, folder, "venue", date(2026, 11, 25), deadline_fn=fixed)
    assert n is not None and n.level == "주의" and n.kind == "장소 기한" and "2일 남았습니다" in n.message
    passed = doc_stale.venue_deadline_notice(event, folder, "venue", date(2026, 11, 30), deadline_fn=fixed)
    assert passed is not None and "지났습니다" in passed.message
    assert doc_stale.venue_deadline_notice(event, folder, "venue", date(2026, 11, 1), deadline_fn=fixed) is None
    assert doc_stale.venue_deadline_notice(event, folder, "plan", date(2026, 11, 25), deadline_fn=fixed) is None
    assert doc_stale.venue_deadline_notice(event, folder, "venue", None, deadline_fn=fixed) is None
    assert doc_stale.venue_deadline_notice(event, folder, "venue", date(2026, 12, 5), deadline_fn=fixed) is None
    # 기한 계산 오류는 None(화면이 깨지지 않게)
    def boom(e, f):
        raise RuntimeError("x")
    assert doc_stale.venue_deadline_notice(event, folder, "venue", date(2026, 11, 25), deadline_fn=boom) is None
    # 기본 계산(강의실: 내장 규칙) — 행사일 직전이면 기한이 지났다
    d = doc_stale.venue_deadline_notice(event, folder, "venue", date(2026, 12, 3))
    assert d is not None and d.kind == "장소 기한"
