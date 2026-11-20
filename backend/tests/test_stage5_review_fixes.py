"""5단계 검토 결함 회귀 시험(2026-11-18). 값은 모두 지어낸 것이다(가상NN·example.com).

웹 앱(Code.gs) 쪽 결함은 node 하네스 backend/tests/gas/test_review.js가 맡고, 여기는 로컬 쪽:
대기자 연락처 파기·파기 기록 순서·전자서명 가져오기 meta·관리 열쇠 읽기 오류·주관식 가림 순서·만족도 파일 재가져오기·
웹 앱 신청 취소 행·성명+소속만 맞은 새 접수·구분 평균 3명 규칙·담당자 대조 대표·응답률 분모·자동 상한 바뀜 판정·
공개 토큰 교체 실패·기존 열쇠 덮어쓰기·확인 전 운영 기록·작업 취소 쓰기 관문·웹 앱 저장 공간·프런트 고침.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app import privacy
from app import secrets as secret_store
from app.attendee import esign, pages, survey as sv, survey_summarize as ss, webapp
from app.contracts import (AttendeePageSettings, EsignInputs, EsignRecord, EsignRecordsFile, SurveyInputs,
                           SurveyQuestion, WaitlistEntry, WaitlistFile)
from app.jobs.manager import JobManager
from app.privacy import purge as pg

# 공통 페이지 시험의 가짜 웹 앱·메모리 키체인·앱을 그대로 쓴다(시험 함수는 가져오지 않음)
from tests.test_stage5_pages import KEY, Fake, _event, app, client, fake, mem_keyring  # noqa: F401

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 18, 10, tzinfo=KST)
FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"


# =============================================================================
# 대기자 연락처 파기(후보 8·16)·파기 기록 순서(후보 10)
# =============================================================================

def _waitlist(folder: Path) -> None:
    from app.attendee import recruit
    recruit.write_waitlist(folder, WaitlistFile(entries=[WaitlistEntry(
        root="Rid0000000000000000002", wl_no=1, received_at=NOW,
        values={"name": "가상대기", "phone": "010-0000-0004", "email": "w@example.com", "car_plate": "12가3456"})]))


def test_contact_purge_clears_waitlist_values_and_counts(tmp_path):
    from app.attendee import recruit
    _waitlist(tmp_path)
    items = {i.scope: i for i in pg.items(tmp_path)}
    assert items[pg.SCOPE_CONTACT].records == 1 and items[pg.SCOPE_CAR].records == 1, "대기자 값도 파기 대상 건수에"
    out = pg.purge(tmp_path, [pg.SCOPE_CONTACT, pg.SCOPE_CAR])
    assert out.counts[pg.SCOPE_CONTACT] == 2 and out.counts[pg.SCOPE_CAR] == 1
    assert recruit.read_waitlist(tmp_path).entries[0].values == {"name": "가상대기"}
    assert pg.contact_done(out.record.scopes)


def test_promote_after_contact_purge_does_not_restore_contact(tmp_path):
    """파기 뒤 [명단으로 올리기]가 지운 연락처를 명단에 되살리지 않는다(값이 남아 있지 않음)."""
    from app.attendee import recruit
    _waitlist(tmp_path)
    pg.purge(tmp_path, [pg.SCOPE_CONTACT, pg.SCOPE_CAR])
    raw = privacy.waitlist_path(tmp_path).read_text(encoding="utf-8")
    assert "010-0000-0004" not in raw and "w@example.com" not in raw and "12가3456" not in raw
    assert recruit._clean_waitlist_values(recruit.read_waitlist(tmp_path).entries[0].values) == {"name": "가상대기"}


def test_purge_record_matches_what_was_cleared_when_docs_fail(tmp_path, monkeypatch):
    """앞 범위(outputs:names)가 실패하면 연락처 칸도 손대지 않는다 — 삭제 기록과 실제가 맞다."""
    p = privacy.roster_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"format": 1, "revision": 1, "attendees": [
        {"id": "a_000000000001", "name": "가상일", "phone": "010-0000-0001"}]}, ensure_ascii=False), encoding="utf-8")

    def boom(folder):
        raise OSError("가짜 디스크 오류")

    monkeypatch.setattr(pg.redact, "apply", boom)
    with pytest.raises(OSError):
        pg.purge(tmp_path, [pg.SCOPE_DOCS, pg.SCOPE_CAR, pg.SCOPE_CONTACT])
    assert "010-0000-0001" in p.read_text(encoding="utf-8"), "실패한 앞 범위 뒤의 칸은 그대로"
    rec = pg.read_records(tmp_path)[-1]
    assert rec.scopes == [] and rec.incomplete == [pg.SCOPE_DOCS]


# =============================================================================
# 전자서명 가져오기 meta(후보 9)·관리 열쇠 읽기 오류(후보 30)
# =============================================================================

@pytest.mark.parametrize("fails", [True, False])
async def test_esign_pull_job_writes_purge_error_and_remote_count(client, app, monkeypatch, fails):
    from tests.test_stage5_esign import FakeClient, base_people, roster, row
    eid, folder = await _event(client, app)
    from app.printing import rosterdata
    rosterdata.write_roster(folder, roster(base_people(), revision=1))
    esign.write_inputs(folder, EsignInputs(page_id="pabc123def", status="open"))
    m = pages.read_meta(folder, "esign")
    m.remote_count = 30
    pages.write_meta(folder, "esign", m)
    fk = FakeClient([row(1, "가상01")], purge_fails=fails)
    monkeypatch.setattr(webapp, "WebappClient", lambda url, key, transport=None: fk)
    r = await client.post(f"/api/events/{eid}/pages/esign/pull", json={})
    assert r.status_code == 202, r.text
    from app.jobs.api import manager_for
    await manager_for(app).drain(timeout=10)
    meta = pages.read_meta(folder, "esign")
    assert meta.last_pulled_at is not None
    view = (await client.get(f"/api/events/{eid}/pages/esign")).json()
    warn = any("구글 쪽 원본을 지우지 못했습니다" in f["message"] for f in view["findings"])
    if fails:
        assert meta.last_purge_error and warn and meta.remote_count == 30
    else:
        assert not meta.last_purge_error and not warn and meta.remote_count == 0


async def test_esign_key_read_error_is_not_reported_as_missing(client, app, monkeypatch):
    from app.attendee import esign_api
    eid, folder = await _event(client, app)
    esign.write_inputs(folder, EsignInputs(page_id="pabc123def", status="open", personal_links=True))

    def broken(name):
        raise secret_store.SecretStoreError("가짜 잠김")

    monkeypatch.setattr(secret_store, "get_secret", broken)
    r = await client.get(f"/api/events/{eid}/pages/esign/personal-links")
    assert r.status_code == 409 and r.json()["code"] == "webapp_key"
    assert "읽지 못했습니다" in r.json()["error"] and "만들거나 넣으세요" not in r.json()["error"]
    assert esign_api.KEY_READ_FAILED in r.json()["error"]


# =============================================================================
# 주관식 가림 순서(후보 11)
# =============================================================================

def test_build_messages_masks_before_truncating():
    from app.llm.masking import Masker
    m = Masker(["가상인물"])
    phone_tail = "가" * 287 + " 연락 01012345678"
    name_tail = "나" * 296 + " 가상인물님"
    out = ss.build_messages([("t1", phone_tail), ("t1", name_tail)], {"t1": "의견"}, m)
    assert "010123456" not in out and "가상인" not in out
    m.assert_clean(out)
    body = [ln for ln in out.splitlines() if ln[:2] in ("1.", "2.")]
    assert all(len(ln.split(". ", 1)[1]) <= ss.ITEM_MAX for ln in body)


# =============================================================================
# 만족도 파일 재가져오기(후보 12)·구분 평균(후보 14)·응답률 분모(후보 17)
# =============================================================================

def _csv(n: int, extra: str = "") -> bytes:
    return ("타임스탬프,전반 만족\n" + "".join(f"2026-11-17 10:0{i},5\n" for i in range(n)) + extra).encode()


def test_survey_file_reimport_of_grown_form_adds_only_new(tmp_path):
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족")])
    for n in (3, 4):
        have = {r.rid for r in sv.read_responses(tmp_path).responses}
        pv, rows = sv.file_preview(_csv(n), ".csv", inp, "i_0000000000000000", None, have)
        sv.merge_responses(tmp_path, rows.responses, source="file", now=NOW)
        if n == 4:
            assert any("이미 가져온 응답 3건" in f.message for f in pv.findings)
    assert len(sv.read_responses(tmp_path).responses) == 4
    # 같은 내용 두 줄(다른 사람)은 둘 다 든다
    pv, rows = sv.file_preview(_csv(0, "2026-11-17 11:00,4\n2026-11-17 11:00,4\n"), ".csv", inp, "i_0000000000000001")
    assert len({r.rid for r in rows.responses}) == 2


def test_group_mean_hidden_when_fewer_than_three_scored():
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족"),
                                  SurveyQuestion(id="t1", kind="text", label="의견")])

    def r(i, ans, g):
        return sv.SurveyResponse(rid=f"Rid{i:019d}", source="webapp", at=NOW, group=g, answers=ans)

    rs = [r(1, {"s1": 1}, "기관"), r(2, {"t1": "가상의견"}, "기관"), r(3, {"t1": "가상의견2"}, "기관")] + \
        [r(10 + i, {"s1": 5}, "학생") for i in range(3)]
    by, _ = sv.group_stats(inp, rs)
    assert by["기관"].n == 3 and by["기관"].mean is None, "한 사람의 점수가 드러나지 않게"
    assert by["학생"].mean == 5.0


def test_saved_summary_follows_current_attendance():
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족")])
    rs = [sv.SurveyResponse(rid=f"Rid{i:019d}", source="webapp", at=NOW, answers={"s1": 4}) for i in range(12)]
    saved = sv.compute_summary(inp, rs, now=NOW, attendees=None)
    assert saved.response_rate is None and any("출석 반영 뒤" in f.message for f in saved.findings)
    cur = sv.with_current_attendees(saved, 40)
    assert cur.attendees == 40 and cur.response_rate == 0.3
    assert not any("출석 반영 뒤" in f.message for f in cur.findings)
    assert sv.with_current_attendees(saved, None) is saved


async def test_get_summary_and_report_use_current_attendance(client, app):
    eid, folder = await _event(client, app)
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족")])
    sv.write_summary(folder, sv.compute_summary(inp, [sv.SurveyResponse(rid=f"Rid{i:019d}", source="webapp", at=NOW,
                                                                        answers={"s1": 4}) for i in range(10)],
                                                now=NOW, attendees=None))
    p = privacy.roster_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"format": 1, "revision": 1, "attendees": [
        {"id": f"a_{i:012d}", "name": f"가상{i:02d}", "checked_in": True} for i in range(20)]}, ensure_ascii=False),
        encoding="utf-8")
    got = (await client.get(f"/api/events/{eid}/pages/survey/summary")).json()
    assert got["attendees"] == 20 and got["response_rate"] == 0.5
    assert sv.report_summary(folder).response_rate == 0.5


# =============================================================================
# 전자서명 담당자 대조 대표(후보 16 esign)
# =============================================================================

def test_staff_matched_earlier_record_is_the_representative():
    from app.contracts import Attendee
    a = Attendee(id="a_000000000001", name="가상일", affiliation="가상과")

    def rec(n, name, minute):
        return EsignRecord(rid=f"Rid{n:019d}", root=f"Rid{n:019d}", access="shared", name=name, affiliation="",
                           signed_at=datetime(2026, 11, 17, 10, minute, tzinfo=timezone.utc), png_sha256=f"{n:064x}",
                           png_file=f"sig_Rid{n:019d}.png", match="check")

    recs = EsignRecordsFile(page_id="pabc123456", records=[rec(1, "가상 일오타", 0), rec(2, "가상일", 5)])
    esign.rematch(recs, [a])
    r1 = recs.records[0]
    r1.attendee_id, r1.match, r1.match_method = a.id, "matched", "staff"
    esign.rematch(recs, [a])
    assert len(esign.representatives(recs)) == 1
    assert [(r.match, r.match_method) for r in recs.records] == [("matched", "staff"), ("dup", "auto")]


# =============================================================================
# 자동 상한 바뀜 판정(후보 18)·공개 토큰 교체 실패(후보 19)·확인 전 운영 기록(후보 23)
# =============================================================================

def _roster(folder: Path, n: int) -> None:
    p = privacy.roster_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"format": 1, "revision": 1, "attendees": [
        {"id": f"a_{i:012d}", "name": f"가상{i:02d}"} for i in range(n)]}, ensure_ascii=False), encoding="utf-8")


async def test_auto_max_change_from_one_more_person_is_not_stale(client, app, fake):
    eid, folder = await _event(client, app)
    _roster(folder, 40)
    await client.post(f"/api/events/{eid}/pages/esign/publish")
    assert pages.read_meta(folder, "esign").published_max == 110
    _roster(folder, 41)
    assert (await client.get(f"/api/events/{eid}/pages/esign")).json()["changes"]["items"] == []
    _roster(folder, 80)          # 올린 상한(110)의 2/3를 넘게 늘면 다시 올리기
    ch = (await client.get(f"/api/events/{eid}/pages/esign")).json()["changes"]
    assert [i["text"] for i in ch["items"]] == ["올린 페이지 바뀜(접수 설정)"] and ch["remedies"] == ["republish"]
    cards = (await client.get(f"/api/events/{eid}/artifacts")).json()
    assert next(c["changes"] for c in cards if c["module_id"] == "esign") == ch


async def test_rotate_keeps_old_token_when_publish_fails(client, app, fake):
    eid, folder = await _event(client, app)
    v1 = (await client.post(f"/api/events/{eid}/pages/esign/publish")).json()
    before = pages.read_inputs(folder, "esign").tokens
    orig = fake.handle

    def mismatch(b):
        out = orig(b)
        if b["op"] == "ping":
            out = {**out, "script_version": out["script_version"] + 1}
        return out

    fake.handle = mismatch
    r = await client.post(f"/api/events/{eid}/pages/esign/rotate", json={"access": "sign"})
    assert r.status_code == 409 and r.json()["code"] == "webapp_version"
    assert pages.read_inputs(folder, "esign").tokens == before
    assert (await client.get(f"/api/events/{eid}/pages/esign")).json()["links"]["sign"] == v1["links"]["sign"]
    fake.handle = orig
    v2 = (await client.post(f"/api/events/{eid}/pages/esign/rotate", json={"access": "sign"})).json()
    assert v2["links"]["sign"] != v1["links"]["sign"]


def test_recruit_rotate_keeps_old_token_when_gate_blocks(tmp_path, monkeypatch):
    from app.attendee import recruit
    from app.contracts import RecruitPageInputs
    cur = RecruitPageInputs(status="open", page_id="pabc123456")
    recruit.write_inputs(tmp_path, cur)

    def blocked(*a, transform=None, **kw):
        transform(recruit.read_inputs(tmp_path))       # 바꿈을 만들기만 하고 올리기는 실패
        raise recruit.RecruitError("마감이 지났습니다.", status=409, code="page_gate")

    monkeypatch.setattr(recruit, "publish", blocked)
    with pytest.raises(recruit.RecruitError):
        recruit.rotate(object(), tmp_path, AttendeePageSettings(), object())   # type: ignore[arg-type]
    assert recruit.read_inputs(tmp_path).tokens == cur.tokens


async def test_open_without_privacy_ack_is_recorded(client, app, fake):
    eid, folder = await _event(client, app)
    await client.post(f"/api/events/{eid}/pages/esign/publish")
    inp = pages.read_inputs(folder, "esign").model_copy(update={"test_checked_at": NOW})
    pages.write_inputs(folder, "esign", inp)
    r = await client.put(f"/api/events/{eid}/pages/esign/status", json={"status": "open"})
    assert r.status_code == 200, r.text
    assert len(pages.read_meta(folder, "esign").unconfirmed_opens) == 1
    assert any("확인 전 운영" in f["message"] for f in r.json()["findings"])


# =============================================================================
# 기존 열쇠 덮어쓰기(후보 20)·연결 시험 key_ok·저장 공간·주소 끝 빗금(후보 6·22·28)
# =============================================================================

async def test_import_key_does_not_silently_overwrite(client, app, fake):
    other = "W" * 43
    r = await client.post("/api/attendee-pages/key/import", json={"key": other})
    assert r.status_code == 409 and r.json()["code"] == "webapp_key"
    assert secret_store.get_secret(secret_store.webapp_key()) == KEY
    # 바꾸기를 확인해도 웹 앱이 그 열쇠를 거절하면 저장하지 않는다
    orig = fake.handle
    fake.handle = lambda b: {"ok": False, "code": "forbidden"} if b.get("key") != KEY else orig(b)
    r = await client.post("/api/attendee-pages/key/import", json={"key": other, "replace": True})
    assert r.status_code == 200 and r.json()["saved"] is False and r.json()["check"]["key_ok"] is False
    assert secret_store.get_secret(secret_store.webapp_key()) == KEY
    # 같은 값 다시 넣기는 그대로 된다
    r = await client.post("/api/attendee-pages/key/import", json={"key": KEY})
    assert r.status_code == 200 and r.json()["saved"] is True and r.json()["check"]["key_ok"] is True


def test_quota_code_and_ping_storage_warning():
    with pytest.raises(webapp.WebappError) as e:
        webapp._decode(json.dumps({"ok": False, "code": "quota"}).encode(), "application/json")
    assert "500KB" in e.value.message and e.value.server_code == "quota"
    ping = webapp.PingResult.model_validate({"app": "uou-event-helper", "script_version": 1, "prop_bytes": 450_000,
                                             "prop_quota": 512_000, "prop_full": False})
    assert ping.prop_bytes == 450_000


def test_trailing_slash_exec_is_normalized():
    u = "https://script.google.com/macros/s/AKfycbx" + "P" * 65 + "/exec"
    assert webapp.normalize_url_for_save(u + "/") == u


# =============================================================================
# 작업 취소 쓰기 관문(후보 24)
# =============================================================================

async def test_cancel_before_commit_writes_nothing_and_after_commit_is_ignored():
    m = JobManager()
    gate = asyncio.Event()
    went: list[bool] = []

    async def body(job):
        gate.set()
        await asyncio.sleep(0.2)
        went.append(job.begin_commit())
        return "쓴 결과"

    v = m.submit("ev_x", "survey", body, kind="attendee_page", initial_state="running", depends_on=[])
    await gate.wait()
    m.cancel(v.id)
    await m.drain(timeout=5)
    assert m.get(v.id).state == "cancelled"

    gate2 = asyncio.Event()

    async def body2(job):
        assert job.begin_commit() is True
        gate2.set()
        await asyncio.to_thread(lambda: __import__("time").sleep(0.2))
        return {"added": 1}

    v2 = m.submit("ev_y", "survey", body2, kind="attendee_page", initial_state="running", depends_on=[])
    await gate2.wait()
    m.cancel(v2.id)                       # 쓰기를 시작한 작업은 끝까지 간다
    await m.drain(timeout=5)
    assert m.get(v2.id).state == "done"


def test_pull_checks_cancel_each_page_and_commit_gate(tmp_path):
    from app.attendee.recruit import PullCancelled
    from tests.test_stage5_esign import FakeClient, base_people, roster, row
    c = FakeClient([row(i, f"가상{i:02d}") for i in range(1, 6)])
    calls = {"n": 0}

    def cancelled():
        calls["n"] += 1
        return calls["n"] > 1             # 첫 쪽만 받고 취소

    with pytest.raises(PullCancelled):
        esign.pull(tmp_path, c, roster(base_people()), page_id="pabc123def", after_seq=0, limit=2, cancelled=cancelled)
    assert len(c.calls) == 1, "취소한 뒤 남은 쪽을 받지 않음"
    with pytest.raises(PullCancelled):
        esign.pull(tmp_path, FakeClient([row(1, "가상01")]), roster(base_people()), page_id="pabc123def", after_seq=0,
                   commit=lambda: False)
    assert not esign.load_records(tmp_path).records


# =============================================================================
# 프런트 고침(후보 21·22·25·26·27·29) — 프런트 시험 도구가 없어 원본 글로 대조
# =============================================================================

def _src(rel: str) -> str:
    return (FRONT / rel).read_text(encoding="utf-8")


def test_frontend_editors_resync_after_server_writes():
    common = _src("pages/stage5/common.tsx")
    assert "inputsSeq" in common and "setInputsSeq" in common
    assert "state.inputsSeq" in _src("pages/stage5/EsignPage.tsx") and "state.inputsSeq" in _src("pages/stage5/SurveyPage.tsx")
    assert "inputsSeq" in _src("pages/stage5/RecruitPage.tsx") and "serverSeq" in _src("pages/stage5/commonB.tsx")


def test_frontend_setup_wizard_and_check_panel():
    wiz = _src("pages/stage5/AttendeeSettingsPage.tsx")
    assert "c.key_ok === false" in wiz, "열쇠 불일치를 스크립트 탓으로 돌리지 않음"
    assert "c.url_kind === 'workspace'" in wiz, "Workspace 주소도 설치 끝"
    assert "isModuleClosed(e)" in wiz
    card = _src("pages/stage5/WebappSettingsCard.tsx")
    assert "replaceOpen" in card and "importWebappKey(value, replace)" in card
    assert "draft.webapp_url ?? '').trim() !== (base.webapp_url ?? '').trim()" in card, "고친 주소는 저장 뒤 시험"


def test_frontend_narrow_screen_and_stage_label():
    frame = _src("pages/stage5/PageFrame.tsx")
    assert "s5-narrow-lock" in frame and "useWideScreen()" in frame and "narrowEditableTabs" in frame
    assert "narrowEditableTabs={['records']}" in _src("pages/stage5/EsignPage.tsx")
    assert "stage={5}" in frame and "{stage}단계 모듈" in _src("pages/stage3/common.tsx")
