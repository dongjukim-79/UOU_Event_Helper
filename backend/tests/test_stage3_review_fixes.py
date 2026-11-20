"""3단계 검토 결함 후보 회귀 시험(2026-11-16 검토 — 주차·개인정보·명단·인쇄·자리배치).

값은 모두 지어낸 것이다(가상NN 이름, 010-0000-xxxx, 자리표시 번호판). 실제 nicepark에 접속하지 않는다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.contracts import (Attendee, ParkingRunRequest, ParkingRunSummary, ParkingTargets, RosterFile)
from app.parking import engine, records, runner
from app.parking import lock as plock
from app.privacy import patterns

from test_parking import _manager, _plan, att, isolated, needs_node, tg   # noqa: F401 — isolated는 autouse 픽스처
from test_parking_wrapper import NODE, RUN, env_for, make_engine

NOW = datetime(2026, 11, 16, 9, 0, tzinfo=timezone.utc)


# ---- 주차: 확정 대상과 명단(동의 철회·삭제·번호 바뀜) ------------------------------------

def _confirmed(*targets) -> ParkingTargets:
    return ParkingTargets(revision=1, confirmed_at=NOW, targets=list(targets))


def test_select_drops_consent_withdrawn_or_removed_person():
    roster = RosterFile(attendees=[att(1, "47나0000"), att(2, "56다0000")])
    t = _confirmed(tg("p_aaaa", "47나0000", attendee_id="a_000000000001"),
                   tg("p_bbbb", "56다0000", attendee_id="a_000000000002"),
                   tg("p_man1", "99가0000"))                         # 수동 추가는 명단과 무관
    req = ParkingRunRequest(discount="d")
    pick = lambda r: [x.id for x in records.select(t, req, [], {}, r)]  # noqa: E731
    assert pick(roster) == ["p_aaaa", "p_bbbb", "p_man1"]
    assert not records.roster_changed(t, roster)
    # (1) 화면에서 동의를 '미동의'로 바꿈 → 실행에서 빠지고 '명단 바뀜'
    roster.attendees[0].consent = {"주차업체": "미동의"}
    assert pick(roster) == ["p_bbbb", "p_man1"]
    assert records.roster_changed(t, roster)
    kinds = [f.kind for f in records.findings_for(t, roster, [], None, None)]
    assert "명단 바뀜" in kinds
    # (2) [명단에서 지우기]로 사람이 빠짐 → 빠짐
    roster.attendees = [roster.attendees[0]]              # 가상02(동의)를 지움
    assert pick(roster) == ["p_man1"]
    # 명단이 없으면(지움·깨짐) 명단과 이어진 대상은 돌지 않는다
    assert pick(None) == ["p_man1"]
    # 동의 '모름'은 사람이 확인하고 넣은 대상만
    roster2 = RosterFile(attendees=[att(3, "12가0000", consent=None)])
    t2 = _confirmed(tg("p_cccc", "12가0000", attendee_id="a_000000000003"),
                    tg("p_dddd", "12가0000", attendee_id="a_000000000003", note="동의 확인: 사용자"))
    assert [x.id for x in records.select(t2, req, [], {}, roster2)] == ["p_dddd"]


def test_plate_change_gets_new_target_id():
    """번호가 바뀐 사람은 옛 번호의 '성공' 상태를 물려받지 않는다(후보 18)."""
    roster = RosterFile(attendees=[att(1, "12가0000")])
    cur = _confirmed(tg("p_aaaa", "12가0000", attendee_id="a_000000000001"))
    runs = [ParkingRunSummary(id="r_000001", started_at=NOW, discount="d", statuses={"p_aaaa": "success"})]
    roster.attendees[0].car_plate = "34가0000"
    prop, _ = records.targets_from_roster(roster, cur)
    (x,) = prop.targets
    assert x.plate == "34가0000" and x.id != "p_aaaa"
    picked = records.select(prop, ParkingRunRequest(discount="d"), runs, {"12가0000": {}}, roster)
    assert [p.plate for p in picked] == ["34가0000"]
    # 번호가 그대로면 id 유지
    prop2, _ = records.targets_from_roster(RosterFile(attendees=[att(1, "12가0000")]), cur)
    assert prop2.targets[0].id == "p_aaaa"
    # 화면 PUT도 같은 id에 다른 번호가 오면 새 id
    saved = records.normalize_targets(_confirmed(tg("p_aaaa", "34가0000")), cur)
    assert saved.targets[0].id != "p_aaaa"
    same = records.normalize_targets(_confirmed(tg("p_aaaa", "12 가 0000")), cur)
    assert same.targets[0].id == "p_aaaa"


def test_fullwidth_plate_normalized_like_wrapper():
    """전각 숫자는 NFKC로 바꿔 ASCII 번호판으로(후보 19) — 래퍼 PLATE_FORM과 같은 판정."""
    assert patterns.extract_plate("１２가３４５６") == "12가3456"
    assert not patterns.plate_ok("１２가３４５６")
    assert records.normalize_plate("１２가３４５６") == "12가3456"


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_wrapper_accepts_fullwidth_digits(tmp_path):
    eng = make_engine(tmp_path)
    p = subprocess.Popen([NODE, str(engine.WRAPPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env_for(eng, tmp_path))
    assert p.stdin is not None
    p.stdin.write((json.dumps({**RUN, "plates": ["12가0000", "１２가３４５６"]}, ensure_ascii=False) + "\n").encode())
    p.stdin.flush()
    out, _ = p.communicate(timeout=30)
    ev = engine.parse_lines(out)
    assert not [e for e in ev if e.get("type") == "error" and e.get("code") == "bad_input"]
    assert len([e for e in ev if e.get("type") == "result"]) == 2


# ---- 주차: 반복 전 오류·저널 끝 표시·남은 래퍼 -------------------------------------------

@needs_node
async def test_engine_import_failure_does_not_mark_check(tmp_path):
    """엔진을 불러오지 못한(반복 전) internal 오류는 첫 차량에 '확인 필요'를 붙이지 않는다(후보 16)."""
    plan, root = _plan(tmp_path, ["12가0000", "34가0000"])
    shutil.rmtree(root / "node_modules")
    m = _manager()
    view = m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
                    initial_state="running")
    await m.drain(timeout=30)
    assert m.get(view.id).state == "failed"
    summary = records.read_runs(plan.folder)[-1]
    assert summary.error_code == "internal" and summary.statuses == {}
    picked = records.select(records.read_targets(plan.folder), ParkingRunRequest(discount="d"),
                            records.read_runs(plan.folder), {})
    assert [x.id for x in picked] == ["p_0000", "p_0001"]


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_reconcile_after_clean_eof_does_not_mark_next(tmp_path):
    """앱이 죽어 stdin EOF → 래퍼는 경계에서 끝나고 끝 표시를 남긴다. 저널 맞추기가 다음 차량에 check를 붙이지
    않는다(후보 17). 끝 표시가 없으면(강제 종료) 예전처럼 다음 한 대가 check."""
    eng = make_engine(tmp_path)
    folder = tmp_path / "행사"
    folder.mkdir()
    records.write_targets(folder, ParkingTargets(targets=[tg("p_aaaa", "12바0000"), tg("p_bbbb", "34바0000"),
                                                          tg("p_cccc", "56바0000")]))
    run_id = "r_20261116T090000_abcdef"
    jpath = records.start_journal(folder, run_id, ["p_aaaa", "p_bbbb", "p_cccc"], "1시간 무료", NOW)
    p = subprocess.Popen([NODE, str(engine.WRAPPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL,
                         env=env_for(eng, tmp_path, journal=jpath, FAKE_PARKING_DELAY_MS="300"))
    assert p.stdin is not None
    p.stdin.write((json.dumps({**RUN, "plates": ["12바0000", "34바0000", "56바0000"]}, ensure_ascii=False)
                   + "\n").encode())
    p.stdin.flush()
    time.sleep(0.15)
    p.stdin.close()
    p.stdin = None
    p.communicate(timeout=30)
    assert p.returncode == 130
    assert records.reconcile(folder) == [run_id]
    st = records.read_runs(folder)[-1].statuses
    assert "check" not in st.values() and st.get("p_aaaa") == "success"
    # 끝 표시 없는 저널(강제 종료)은 다음 한 대가 '확인 필요'
    run2 = "r_20261116T090100_abcdef"
    j2 = records.start_journal(folder, run2, ["p_bbbb", "p_cccc"], "1시간 무료", NOW)
    with open(j2, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "result", "index": 0, "status": "notfound"}) + "\n")
    records.reconcile(folder)
    assert records.read_runs(folder)[-1].statuses == {"p_bbbb": "notfound", "p_cccc": "check"}


def test_orphan_wrapper_blocks_lock_and_reconcile(tmp_path):
    """앞선 앱이 남긴 살아 있는 래퍼가 있으면 잠금을 주지 않고 그 저널을 맞추지 않는다(후보 20)."""
    folder = tmp_path / "행사"
    folder.mkdir()
    records.write_targets(folder, ParkingTargets(targets=[tg("p_aaaa", "12바0000")]))
    run_id = "r_20261116T090000_fedcba"
    records.start_journal(folder, run_id, ["p_aaaa"], "1시간 무료", NOW)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        engine.mark_running(proc.pid, run_id)
        plock.reset()                                     # 새 앱: 프로세스 안 잠금은 비어 있음
        with pytest.raises(plock.ParkingBusy):
            plock.acquire()
        assert run_id in runner.live_runs()
        assert records.reconcile(folder, active_runs=runner.live_runs()) == []
        assert records.read_runs(folder) == []
    finally:
        proc.kill()
        proc.wait()
    # 래퍼가 끝나면 표시를 지우고 잠금·맞추기가 다시 된다
    tok = plock.acquire()
    plock.release(tok)
    assert not engine.running_path().exists()
    assert records.reconcile(folder, active_runs=runner.live_runs()) == [run_id]


@needs_node
async def test_running_marker_cleared_after_run(tmp_path):
    plan, _ = _plan(tmp_path, ["12가0000"])
    m = _manager()
    m.submit("e_test", "parking", lambda ctx: runner.run_registration(ctx, plan), kind="parking",
             initial_state="running")
    await m.drain(timeout=30)
    assert not engine.running_path().exists() and not plock.OWN_PIDS


# ---- 가림 정규식(후보 5) ---------------------------------------------------------------------

@pytest.mark.parametrize("text", ["차량 12가 3456 등록", "차량 12 가 3456 등록", "차량 12가-3456 등록",
                                  "주민 000101-5234567", "주민 900101 1234567"])
def test_masker_catches_spaced_plates_and_foreign_rrn(text):
    from app.llm.masking import Masker
    out = Masker(["가상열둘"]).mask(text)
    assert out != text and "3456" not in out and "234567" not in out


def test_masker_leaves_amounts_with_spaces():
    from app.llm.masking import Masker
    text = "참석 40명 5000원, 1일 2026년"
    assert Masker([]).mask(text) == text


# ---- 개인정보 삭제(후보 2·3·6·8) ------------------------------------------------------------

from test_privacy_purge import G1, MC, ev  # noqa: E402,F401 — ev 픽스처(지어낸 행사 폴더)
from app.privacy import purge as pg  # noqa: E402
from app.privacy import redact, retention, service  # noqa: E402
from app import privacy  # noqa: E402
from app.roster import store as rs  # noqa: E402


def test_roster_purge_alone_also_redacts_documents(ev):
    """명단을 먼저 지우면 이름 사전이 사라지므로, 명단 삭제 요청에 글 문서 되돌리기를 함께 한다(후보 2-A)."""
    store, event, folder = ev
    out = service.run_purge(event, folder, [pg.SCOPE_ROSTER], pg.CONFIRM_PHRASE, store=store)
    assert pg.SCOPE_DOCS in out.scopes
    text = (folder / "outputs" / "scenario" / "document.md").read_text(encoding="utf-8")
    assert G1 not in text


def test_removed_person_name_is_redacted_on_full_purge(ev):
    """[명단에서 지우기]로 묘비가 된 사람의 이름도 글 문서에서 지운다(후보 2-B)."""
    store, event, folder = ev
    doc = folder / "outputs" / "press" / "document.md"
    doc.write_text("# 보도자료\n\n축사: 가상열둘 원장\n", encoding="utf-8")
    roster = rs.read(folder)
    roster.attendees.append(Attendee(id="a_9", name="가상열둘"))
    privacy.roster_path(folder).write_text(roster.model_dump_json(), encoding="utf-8")
    cur = rs.read(folder)
    rs.save_screen(event.id, folder, cur.revision, [a for a in cur.attendees if a.id != "a_9"])
    assert json.loads(redact.removed_names_path(folder).read_text(encoding="utf-8")) == ["가상열둘"]
    # 글 문서에 없는 사람을 지우면 이름을 남기지 않는다
    # 띄어 쓴 꼴('가 상 육')로 시나리오에 든 사람도 남기고, 글 문서에 없는 사람은 남기지 않는다
    cur = rs.read(folder)
    cur.attendees.append(Attendee(id="a_8", name="가상스물"))
    privacy.roster_path(folder).write_text(cur.model_dump_json(), encoding="utf-8")
    cur = rs.read(folder)
    rs.save_screen(event.id, folder, cur.revision, [a for a in cur.attendees if a.id not in ("a_3", "a_8")])
    assert json.loads(redact.removed_names_path(folder).read_text(encoding="utf-8")) == ["가상열둘", "가상육"]
    service.run_purge(event, folder, pg.ALL_SCOPES, pg.CONFIRM_PHRASE, store=store)
    assert "가상열둘" not in doc.read_text(encoding="utf-8")
    assert not redact.removed_names_path(folder).exists()
    assert "가 상 육" not in (folder / "outputs" / "scenario" / "document.md").read_text(encoding="utf-8")


def test_contact_purge_clears_tombstone_key_hashes(ev):
    """연락처를 지우면 (성명·전화) HMAC이 든 묘비 키도 지운다(후보 6)."""
    store, event, folder = ev
    cur = rs.read(folder)
    rs.save_screen(event.id, folder, cur.revision, [a for a in cur.attendees if a.id != "a_2"])
    assert rs.read(folder).removed[-1].key_hashes
    service.run_purge(event, folder, [pg.SCOPE_CONTACT], pg.CONFIRM_PHRASE, store=store)
    stones = rs.read(folder).removed
    assert stones and all(not t.key_hashes for t in stones)
    assert stones[-1].source_keys is not None


def test_expired_retained_scans_can_be_purged(ev):
    """보존 기간이 끝난 증빙 스캔본은 따로 지울 수 있고, 전체 삭제는 보존본을 건드리지 않는다(후보 8)."""
    from datetime import date
    store, event, folder = ev
    item = retention.store_signin_scan(folder, "x.pdf", b"%PDF scan", completed_on=date(2020, 1, 10))
    today = date(2026, 12, 20)
    assert item.retain_until is not None and item.retain_until <= today
    its = {i.scope: i for i in pg.items(folder, today=today)}
    assert its[pg.SCOPE_RETAINED_EXPIRED].files == 1
    service.run_purge(event, folder, pg.ALL_SCOPES, pg.CONFIRM_PHRASE, store=store)
    assert (privacy.retained_dir(folder) / item.path).exists()           # 전체 삭제는 보존본 유지
    out = service.run_purge(event, folder, [pg.SCOPE_RETAINED_EXPIRED], pg.CONFIRM_PHRASE, store=store,
                            now=datetime(2026, 12, 20, 9, tzinfo=timezone.utc))
    assert out.counts[pg.SCOPE_RETAINED_EXPIRED] == 1
    assert not (privacy.retained_dir(folder) / item.path).exists()
    assert (privacy.retained_dir(folder) / "signin" / "signin_x.pdf").exists()   # 완결일 모르는 것은 둔다
    assert service.alerts(event, folder, today) == [] or all("보존" not in a for a in service.alerts(event, folder, today))


def test_staging_cleared_while_running_and_on_purge(tmp_path):
    """앱을 켜 둔 동안 24시간 지난 사본은 쓰기 전에 지우고, 개인정보 삭제는 그 행사의 사본을 지운다(후보 3)."""
    import os
    from app.roster import importer
    root = tmp_path / "cache"
    a = importer.stage(root, "e_1", "성명\n가상01\n".encode(), ".csv")
    b = importer.stage(root, "e_2", "성명\n가상02\n".encode(), ".csv")
    d = importer.staging_root(root)
    old = time.time() - importer.STAGING_MAX_AGE_S - 10
    for p in d.glob(f"{a}.*"):
        os.utime(p, (old, old))
    with pytest.raises(importer.ImportNotFound):
        importer.load_staged(root, "e_1", a)
    assert not list(d.glob(f"{a}.*"))
    c = importer.stage(root, "e_1", "성명\n가상03\n".encode(), ".csv")
    assert importer.discard_event(root, "e_1") == 1
    assert not list(d.glob(f"{c}.*")) and list(d.glob(f"{b}.*"))


async def test_privacy_purge_api_discards_staging(tmp_path, monkeypatch):
    import httpx
    from app.main import HEADER, create_app
    from app.modules.registry import ENV_MODULES
    from app.roster import importer
    monkeypatch.setenv(ENV_MODULES, "roster")
    cfg = tmp_path / "cfg"
    (tmp_path / "events").mkdir()
    app = create_app(config_dir=cfg, token="test-token-0123456789")
    app.state.roster_staging_dir = tmp_path / "cache"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765",
                                 headers={HEADER: "test-token-0123456789"}) as client:
        r = await client.put("/api/settings", json={"events_root": str(tmp_path / "events")})
        assert r.status_code == 200, r.text
        r = await client.post("/api/events", json={
            "title": "가상 공유회", "kind": "공유회", "purpose": "성과 공유",
            "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
            "venue": {"name": "가상관 101호", "kind": "강의실"},
            "audience": {"description": "교직원", "capacity": 40}})
        assert r.status_code in (200, 201), r.text
        eid = r.json()["event"]["id"]
        iid = importer.stage(tmp_path / "cache", eid, "성명\n가상01\n".encode(), ".csv")
        r = await client.post(f"/api/events/{eid}/privacy/purge",
                              json={"scopes": [pg.SCOPE_CONTACT], "confirm": pg.CONFIRM_PHRASE})
        assert r.status_code == 200, r.text
        assert not list(importer.staging_root(tmp_path / "cache").glob(f"{iid}.*"))


# ---- 명단 가져오기(후보 9·10·11·12·13·14·15) --------------------------------------------------

from app.roster import columns as cols  # noqa: E402
from app.roster import importer as imp  # noqa: E402
from app.contracts import RosterImportCommit  # noqa: E402

SALT = b"s" * 32


def _csv(text: str) -> imp.Parsed:
    return imp.parse(text.encode("utf-8"), ".csv", None, None)


def _commit(roster: RosterFile, parsed: imp.Parsed) -> RosterFile:
    req = RosterImportCommit(mapping=parsed.mapping, base_revision=roster.revision)
    out = imp.commit(roster, parsed, SALT, req, now=NOW)
    return out.model_copy(update={"revision": roster.revision + 1})


def test_collect_refusal_drops_contact_and_plate():
    """수집·이용 미동의면 연락처·차량번호를 저장하지 않고 연락·주차업체도 미동의로 본다(후보 9)."""
    p = _csv("성명,개인정보 수집 동의,안내 연락 동의,휴대전화,차량번호\n"
             "가상01,미동의,동의,010-0000-0001,12가3456\n가상02,동의,동의,010-0000-0002,\n")
    r = _commit(RosterFile(), p)
    a1 = next(a for a in r.attendees if a.name == "가상01")
    assert a1.phone == "" and a1.car_plate == ""
    assert a1.consent_for("연락") == "미동의" and a1.consent_for("주차업체") == "미동의"
    from app.roster import checks as rchecks
    msgs = [f.message for f in rchecks.check_roster(r)]
    assert any("수집·이용 미동의" in m for m in msgs)
    a1.phone = "010-0000-0001"                 # 근거를 적고 남긴 경우에도 안내 받는 사람에는 들지 않는다
    from app.notice import recipients
    assert a1.consent_for("연락") == "미동의"
    assert hasattr(recipients, "split")


def test_same_name_same_affiliation_rows_swapped_keep_ids():
    """타임스탬프 없는 파일에서 같은 소속 동명이인의 행 순서만 바뀌어도 id가 뒤바뀌지 않는다(후보 10)."""
    r = _commit(RosterFile(), _csv("성명,소속,휴대전화\n가상01,가상기관,010-0000-0001\n가상01,가상기관,010-0000-0002\n"))
    ids = {a.phone: a.id for a in r.attendees}
    r2 = _commit(r, _csv("성명,소속,휴대전화\n가상01,가상기관,010-0000-0002\n가상01,가상기관,010-0000-0001\n"))
    assert {a.phone: a.id for a in r2.attendees} == ids and len(r2.attendees) == 2


def test_tombstone_of_namesake_does_not_swallow_living_person():
    """같은 소속 동명이인 중 한 명만 지우면 남은 사람의 행은 '지운 사람'으로 빠지지 않는다(후보 11)."""
    r = _commit(RosterFile(), _csv("성명,소속,휴대전화\n가상01,가상기관,010-0000-0001\n가상01,가상기관,010-0000-0002\n"))
    keep = [a for a in r.attendees if a.phone.endswith("0001")]
    r = rs.apply_screen_save(r, keep, SALT, now=NOW)
    plan = imp.preview(r, _csv("성명,소속,휴대전화\n가상01,가상기관,010-0000-0001\n가상01,가상기관,010-0000-0002\n"),
                       SALT, "i_0000000000000000").merge
    assert plan.removed_again == [3] and plan.missing_in_file == 0


def _xlsx(build) -> bytes:
    import io
    from openpyxl import Workbook
    wb = Workbook()
    build(wb.active)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_vertically_merged_two_row_header():
    """성명·소속·비고는 세로 병합, '연락처'만 아래로 나뉜 머리 2줄(후보 12)."""
    def build(ws):
        ws["A1"], ws["B1"], ws["C1"], ws["E1"] = "성명", "소속", "연락처", "비고"
        ws["C2"], ws["D2"] = "휴대폰", "사무실"
        for rng in ("A1:A2", "B1:B2", "C1:D1", "E1:E2"):
            ws.merge_cells(rng)
        ws.append(["가상07", "가상기관", "010-0000-0007", "052-000-0000", ""])
    p = imp.parse(_xlsx(build), ".xlsx", None, None)
    assert p.mapping.header_row == 2 and p.mapping.header_rows == 2
    assert [r.values.get("name") for r in p.rows] == ["가상07"]
    assert p.rows[0].values.get("phone") == "010-0000-0007"


@pytest.mark.parametrize("upper,lower,field", [
    ("참석자 정보", "소속", "affiliation"), ("참석자 정보", "직위", "position"),
    ("차량 및 연락처", "휴대전화", "phone"), ("차량 및 연락처", "차량번호", "car_plate"),
    ("영문", "성명", "name_en"), ("차량", "번호", "car_plate"), ("", "성명", "name"),
])
def test_lower_header_wins_over_upper_words(upper, lower, field):
    """머리 2줄은 아래 머리를 먼저 본다(후보 13)."""
    assert cols.field_for_parts(upper, lower) == field


def test_title_row_with_date_cell_keeps_lower_fields():
    def build(ws):
        ws["A1"] = "가상행사 참석자 명단"
        ws.merge_cells("A1:D1")
        ws["E1"] = "2026-11-01 기준"
        ws.append(["성명", "소속", "직위", "휴대전화", "비고"])
        ws.append(["가상01", "가상기관", "팀장", "010-0000-0001", ""])
    p = imp.parse(_xlsx(build), ".xlsx", None, None)
    got = {v for v in p.mapping.columns.values() if v != cols.DROP}
    assert {"name", "affiliation", "position", "phone"} <= got


def test_numeric_area_phone_is_not_student_id():
    """숫자 서식 지역번호(앞 0 빠짐)는 학번으로 버리지 않고 0을 되살린다(후보 14)."""
    def build(ws):
        ws.append(["성명", "소속", "전화"])
        ws.append(["가상01", "가상기관", 522590000])
        ws.append(["가상02", "가상기관", 222590000])
    p = imp.parse(_xlsx(build), ".xlsx", None, None)
    assert "phone" in p.mapping.columns.values()
    assert [r.values.get("phone") for r in p.rows] == ["052-259-0000", "02-2259-0000"]
    assert cols.value_drop_reason(["12345601", "12345602"]) == "학번 형태"       # 학번 꼴은 그대로 버림


def test_remembered_mapping_keeps_duplicate_headers(tmp_path):
    """머리 이름이 같은 두 열의 대응을 따로 기억한다(후보 15)."""
    raw = "성명,전화,전화\n가상05,010-0000-0005,052-000-0000\n".encode()
    p = imp.parse(raw, ".csv", None, tmp_path)
    m = p.mapping.model_copy(update={"columns": {"1": "name", "2": "phone", "3": "note"}})
    cols.remember(tmp_path, m, p.columns)
    p2 = imp.parse(raw, ".csv", None, tmp_path)
    assert p2.remembered and p2.mapping.columns == {"1": "name", "2": "phone", "3": "note"}
    assert p2.rows[0].values.get("phone") == "010-0000-0005"


# ---- 커밋 전 훅(후보 4·7) --------------------------------------------------------------------

def _hook():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "scripts" / "pii_precommit.py"
    spec = importlib.util.spec_from_file_location("pii_precommit_review", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _real_mobile() -> str:
    return "010-" + "38" + "42-" + "19" + "57"                 # 조각으로 이어 만든다(이 파일이 훅에 걸리지 않게)


def test_hook_scans_utf16_text_and_xlsx():
    hook = _hook()
    raw = ("성명\t휴대전화\n가상01\t" + _real_mobile() + "\n").encode("utf-16")
    found = hook.scan_blob("data/roster.txt", raw)
    assert found and found[0][2] == "전화"
    def build(ws):
        ws.append(["성명", "휴대전화"])
        ws.append(["가상01", _real_mobile()])
        ws.append(["가상02", int("10" + "3842" + "1958")])          # 숫자 서식(앞 0 빠짐)
    found = hook.scan_blob("data/roster.xlsx", _xlsx(build))
    assert [k for _, _, k, _ in found] == ["전화", "전화"]
    assert hook.scan_blob("data/roster.xls", b"\xd0\xcf\x11\xe0")[0][2] == hook.UNREADABLE
    # 지어낸 값(010-0000-xxxx)만 든 fixtures 엑셀은 통과
    def ok(ws):
        ws.append(["성명", "휴대전화"])
        ws.append(["가상01", "010-0000-0001"])
    assert hook.scan_blob("backend/tests/fixtures/x.xlsx", _xlsx(ok)) == []
    assert hook.scan_blob("img.png", b"\x89PNG\x00\x00") is None


def test_hook_catches_spaced_and_hyphenated_plates():
    hook = _hook()
    plate = "47" + "나"
    for text in (plate + "-2981", "47 나 " + "2981", plate + " 2981"):
        assert [k for k, _ in hook.scan_line("docs/x.md", "차량: " + text)] == ["차량번호"], text
    assert hook.scan_line("docs/x.md", "참석 40명 5000원") == []


# ---- 인쇄(후보 22·23·27·28) -------------------------------------------------------------------

def test_page_box_from_css():
    from app.printing.html_pdf import page_box_px
    w, h = page_box_px("<style>@page{size:210mm 297mm;margin:14mm 12mm 16mm 12mm;}</style>")
    assert abs(w - (210 - 24) * 96 / 25.4) < 1 and abs(h - (297 - 30) * 96 / 25.4) < 1
    assert page_box_px("<style>@page{size:420mm 297mm;margin:0}</style>")[0] == int(420 * 96 / 25.4)
    assert page_box_px("<p>없음</p>") is None


def test_signin_long_affiliation_is_fitted(tmp_path):
    """서명부 %칸의 글자 맞춤을 인쇄 폭으로 잰다 — 긴 소속이 잘리지 않고 줄어든다(후보 22)."""
    from app.exporter.pdf import find_browser
    from app.printing.html_pdf import PrintJob, render_many
    from app.printing.fit import FIT_JS
    browser = find_browser()
    if not browser.ok:
        pytest.skip(f"PDF 인쇄 브라우저 없음: {browser.detail}")
    long_aff = "가상대학교 가상공과대학 가상공학부 가상학과"
    html = ("<!doctype html><html><head><meta charset='utf-8'><style>"
            "@page{size:210mm 297mm;margin:14mm 12mm 16mm 12mm}html,body{margin:0}"
            "table{width:100%;table-layout:fixed;border-collapse:collapse}td{border:1px solid #000;overflow:hidden}"
            ".fit{display:inline-block;white-space:nowrap}</style></head><body><table><colgroup>"
            "<col style='width:10%'><col style='width:30%'><col style='width:60%'></colgroup>"
            f"<tr><td>1</td><td data-fit-box><span class='fit' data-min='0.7' data-fit-id='a:aff'>{long_aff}</span></td>"
            f"<td></td></tr></table><script>{FIT_JS}</script></body></html>")
    (res,) = render_many([PrintJob(html=html, out_pdf=tmp_path / "x.pdf", title="x", evaluate="window.__fit()",
                                   require_fonts=False)], browser=browser)
    fit = {f["id"]: f for f in res.fit}
    assert fit["a:aff"]["font_ratio"] < 1 or fit["a:aff"]["scale_x"] < 1


def test_checklist_wraps_instead_of_ellipsis(tmp_path):
    from print_support import make_event
    from app.printing import nameplate as npl
    from app.printing.nameplate import checklist_html
    from app.contracts import NameplateInputs, RosterSnapshot
    ev = make_event(tmp_path)[1]
    people = [Attendee(id="a_1", name="Alexandra Gasang-Example", affiliation="Visiting Scholar, Example Institute")]

    class F:
        stack = "sans-serif"

        @staticmethod
        def css():
            return ""
    snap = RosterSnapshot(roster_revision=1, printed={"a_1": NOW})
    html = checklist_html(ev, people, NameplateInputs(), F(), snap, set(), at=NOW)
    assert "ellipsis" not in html and "white-space:normal" in html
    assert f"{NOW:%H:%M}" in html and "<br>" in html
    assert npl is not None


def test_custom_low_plate_rows_fit_height():
    from app.contracts import NameplateInputs
    from app.printing import nameplate as npl
    inputs = NameplateInputs(layout="custom", custom_w_mm=150, custom_h_mm=25, bilingual=True)
    geo = npl.geometry(inputs)

    class F:
        stack = "sans-serif"

        @staticmethod
        def css():
            return ""
    import re as _re
    css = npl._css(geo, F(), title=True, en=True)
    size = {k: float(v) for k, v in _re.findall(r"\.(ttl|sub|main|en)\{font-size:([\d.]+)mm", css)}
    need = sum(size.values()) * 1.15 + 3 * geo.face_h * 0.025
    assert need <= geo.face_h * 0.8 + 0.05
    # 표준 A4 3단 명패는 그대로(줄이지 않음)
    std = npl._css(npl.geometry(NameplateInputs()), F(), title=True, en=True)
    assert f"font-size:{npl.geometry(NameplateInputs()).face_h * 0.40:.2f}mm" in std


async def test_print_job_value_error_message_has_no_class_name(tmp_path, monkeypatch):
    from app.jobs.manager import JobManager
    from app.llm.queue import ProviderQueue
    from app.printing.html_pdf import PrintError
    m = JobManager(queue=ProviderQueue(), dependency_resolver=lambda mid: [])

    async def body(ctx):
        raise PrintError("명패 대상이 0명입니다.")
    v = m.submit("e_x", "nameplate", body, provider=None, kind="print", depends_on=[])
    await m.drain(timeout=10)
    err = m.get(v.id).error or ""
    assert err == "명패 대상이 0명입니다." and "PrintError" not in err


# ---- 자리배치(후보 21·24·25·26) ----------------------------------------------------------------

from app.seating import layouts, suggest, svg as seat_svg  # noqa: E402


@pytest.mark.parametrize("kind,seats", [("meeting_round", 40), ("meeting_round", 24), ("meeting_rect", 40),
                                        ("meeting_rect", 30)])
def test_meeting_top_seat_below_stage_and_inside_view(kind, seats):
    plan = layouts.template(layouts.SeatingTemplateRequest(kind=kind, seats=seats))
    bw, bh = seat_svg._box_size(plan)
    x0, y0, w, h = (float(v) for v in seat_svg.view_box(plan, bw, bh).split())
    top = min(s.y_mm for s in plan.seats)
    assert top - bh / 2 >= 20                  # '무 대' 띠(y 6~20) 아래
    for s in plan.seats:
        assert y0 <= s.y_mm - bh / 2 and s.y_mm + bh / 2 <= y0 + h
        assert x0 <= s.x_mm - bw / 2 and s.x_mm + bw / 2 <= x0 + w


def test_view_box_includes_seats_above_canvas_and_row_labels():
    plan = layouts.template(layouts.SeatingTemplateRequest(kind="stage", per_row=11))
    bw, bh = seat_svg._box_size(plan)
    x0 = float(seat_svg.view_box(plan, bw, bh).split()[0])
    label_end = min(s.x_mm for s in plan.seats) - bw / 2 - 3
    assert x0 <= label_end - 18                # '단상 1열'(글자 약 15mm)이 그림 안
    old = plan.model_copy(deep=True)
    old.seats[0].y_mm = -60
    assert float(seat_svg.view_box(old, bw, bh).split()[1]) <= -60 - bh / 2


def test_keep_pinned_does_not_fill_empty_pinned_seat():
    plan = layouts.template(layouts.SeatingTemplateRequest(kind="meeting_round", seats=4))
    first = layouts.priority_seats(plan)[0]
    first.pinned = True
    people = [Attendee(id=f"a_test0000000{i}", name=f"가상{i:02d}") for i in range(1, 4)]
    out = suggest.suggest(plan, people)
    assert first.id not in out.assignments and len(out.assignments) == 3
    vip = Attendee(id="a_test00000009", name="가상09", category="내빈", precedence=1)
    out2 = suggest.suggest(out, [*people, vip])
    assert first.id not in out2.assignments
    assert out2.assignments[layouts.priority_seats(out2)[1].id] == vip.id


def test_print_svg_has_no_pin_marks():
    plan = layouts.template(layouts.SeatingTemplateRequest(kind="meeting_round", seats=4))
    plan.seats[0].pinned = True
    assert "stroke-dasharray" not in seat_svg.build_svg(plan, {}, names=True)
    assert "stroke-dasharray" not in seat_svg.build_svg(plan, {}, names=False)
    assert "stroke-dasharray" in seat_svg.build_svg(plan, {}, edit_marks=True)
