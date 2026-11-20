"""바뀜 판정(app.changes) 시험 — 인터페이스(changes·changes_all·record_output·refillable)만 거친다
(docs/changes-design.md 6장, decisions.md 5장 '바뀜 표시').

글 문서·인쇄 명단(명패·서명부·자리배치, run_print → record_output 길)·안내 문자 수신자. 값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app import changes as ch
from app.changes import doc as ch_doc
from app.contracts import Attendee, ChangeItem, ExportRecord, RosterFile
from app.docs import api as docs_api
from app.docs import store as ds
from app.events import artifacts
from app.events.schema import Budget, BudgetItem, EventInput, Venue
from app.events.store import EventStore

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING
from test_stage7_docmachine import fake_report  # noqa: F401 — 픽스처(결과보고 시험 지침)

KST = timezone(timedelta(hours=9))
OLD_NOTE = "예전에 만든 문서라 표만 채울지 알 수 없어요. 표를 채운 뒤 검사가 옛 값을 짚으면 다시 만드세요"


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


def _commit(event, folder, mid: str, md: str = "# 문서\n", *, prose: bool = True, **kw):
    snap = ds.take_snapshot(event, folder, mid)
    if not prose:
        snap = snap.model_copy(update={"prose_hashes": {}})
    ds.commit_generation(event, folder, mid, ds.GenerationDraft(markdown=md, snapshot=snap, **kw))


# ---- 진입점 -------------------------------------------------------------------------

def test_no_artifact_parking_and_unknown(ev):
    event, folder = ev
    assert ch.changes(event, folder, "plan") == ch.Changes()
    assert ch.changes(event, folder, "parking") == ch.Changes()
    with pytest.raises(ch.UnknownModule):
        ch.changes(event, folder, "없는모듈")
    with pytest.raises(ch.UnknownModule):
        ch.changes_all(event, folder, ["plan", "없는모듈"])


# ---- 1. 종류당 한 줄, 칸마다 처방이 갈리면 두 단추 ----------------------------------------------

def test_one_line_per_kind_with_partial_refill(store, ev):
    """행사명(AI 서술에도 나감) + 예산 항목 이름(예산 표에만 나감 — 합계·재원 그대로) → 한 줄."""
    event, folder = ev
    _commit(event, folder, "plan")
    new = store.update(event.id, make_input(
        title="가상 연구성과 공유회(변경)",
        budget=Budget(source="가상사업비", items=[BudgetItem(name="다과·음료비", unit_price=5000, quantity=40,
                                                          unit="명")])), event.revision)
    got = ch.changes(new, folder, "plan")
    assert got.items == [ChangeItem(kind="기본정보", text="기본정보 바뀜(행사명, 예산)", remedy="regenerate")]
    assert got.remedies == ["regenerate", "refill"]
    assert got.partial == {"refill": "예산만"}
    assert got.note is None and got.people == {}


def test_card_and_doc_view_draw_same_items(store, ev):
    event, folder = ev
    _commit(event, folder, "plan")
    ds.record_export(event, folder, "plan", ExportRecord(format="hwpx", file="exports/a.hwpx", from_sha256="0" * 64,
                                                         bundle_id="example-default", at=datetime.now(KST)))
    new = store.update(event.id, make_input(venue=Venue(name="다른관 202호")), event.revision)
    card = next(v for v in artifacts.list_artifacts(new, folder) if v.module_id == "plan")
    view = docs_api.build_view(None, new, folder, "plan")
    assert card.changes == view.changes == ch.changes(new, folder, "plan")
    assert ch.changes_all(new, folder, ["plan"]) == {"plan": view.changes}
    texts = [c.text for c in view.changes.items]
    assert texts == ["기본정보 바뀜(장소)", "내보낸 파일 오래됨(HWPX)"]
    assert view.changes.remedies == ["regenerate", "reexport"]


# ---- 4. 결과보고: 내보낸 파일만 오래됨 → 다시 내보내기만 -------------------------------------------

def test_report_only_export_stale_is_reexport(ev):
    event, folder = ev
    _commit(event, folder, "report", "# 결과보고\n")
    ds.record_export(event, folder, "report", ExportRecord(format="pdf", file="exports/r.pdf", from_sha256="0" * 64,
                                                           bundle_id="example-default", at=datetime.now(KST)))
    got = ch.changes(event, folder, "report")
    assert got.items == [ChangeItem(kind="내보낸 파일", text="내보낸 파일 오래됨(PDF)", remedy="reexport")]
    assert got.remedies == ["reexport"] and got.partial == {} and got.note is None


def test_report_purged_roster_has_no_roster_item(ev):
    """개인정보 삭제 뒤 결과보고는 명단 항목이 없다."""
    from app import privacy
    event, folder = ev
    _commit(event, folder, "report", "# 결과보고\n")
    meta = ds.read_meta(folder, "report")
    meta.field_hashes["@roster"] = "옛해시"
    ds._write_meta(folder, meta)
    (folder / "outputs" / "attendance_counts.json").write_text("{}", encoding="utf-8")
    assert not privacy.roster_path(folder).exists()
    assert [c.kind for c in ch.changes(event, folder, "report").items] == []


# ---- 5. refillable = 실제로 꺼지는 키, 안내 문안엔 refill 없음, 옛 문서 -----------------------------------

def test_old_meta_two_buttons_and_note(store, ev):
    event, folder = ev
    _commit(event, folder, "plan", prose=False)
    new = store.update(event.id, make_input(venue=Venue(name="다른관 202호")), event.revision)
    got = ch.changes(new, folder, "plan")
    assert got.items == [ChangeItem(kind="기본정보", text="기본정보 바뀜(장소)", remedy="regenerate")]
    assert got.remedies == ["regenerate", "refill"] and got.partial == {}
    assert got.note == OLD_NOTE
    assert ch_doc.refillable(new, folder, ds.read_meta(folder, "plan"), "plan") == {}


def test_notice_has_no_refill(ev, monkeypatch):
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "notice")
    event, folder = ev
    _commit(event, folder, "notice", "# 안내\n", block_hashes={"안내:사실": "a"})
    monkeypatch.setitem(ch_doc.BLOCK_HASHERS, "notice", lambda e, f: {"안내:사실": "b"})
    got = ch.changes(event, folder, "notice")
    assert [(c.kind, c.remedy) for c in got.items] == [("고정 블록", "regenerate")]
    assert "refill" not in got.remedies and got.note is None
    assert ch_doc.refillable(event, folder, ds.read_meta(folder, "notice"), "notice") == {}


def test_block_hasher_error_drops_only_that_item(store, ev, monkeypatch):
    event, folder = ev
    _commit(event, folder, "plan", block_hashes={"표:개요": "a"})

    def boom(e, f):
        raise RuntimeError("가짜 오류")

    monkeypatch.setitem(ch_doc.BLOCK_HASHERS, "plan", boom)
    new = store.update(event.id, make_input(venue=Venue(name="다른관 202호")), event.revision)
    assert [c.kind for c in ch.changes(new, folder, "plan").items] == ["기본정보"]


def test_broken_roster_is_one_item_without_remedy(ev):
    from app import privacy
    event, folder = ev
    _commit(event, folder, "scenario", "# 시나리오\n")
    meta = ds.read_meta(folder, "scenario")
    meta.field_hashes["@roster"] = "옛해시"
    ds._write_meta(folder, meta)
    privacy.roster_path(folder).parent.mkdir(parents=True, exist_ok=True)
    privacy.roster_path(folder).write_text("{", encoding="utf-8")
    got = ch.changes(event, folder, "scenario")
    assert [(c.kind, c.remedy) for c in got.items] == [("명단", None)]


async def test_refillable_matches_refill_result(env):
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    ev = (await env.client.get(f"/api/events/{eid}")).json()["event"]
    data = {k: ev[k] for k in ("title", "kind", "purpose", "summary", "starts_at", "ends_at", "venue", "audience",
                               "organizer", "program", "budget", "template_bundle", "modules", "notes")}
    data["title"] = "2026 가상 연구성과 공유회(변경)"
    data["budget"]["items"][0]["name"] = "다과·음료비"          # 합계·재원은 그대로 — 예산 표에만 나온다
    r = await env.client.put(f"/api/events/{eid}", json={"revision": ev["revision"], "data": data})
    assert r.status_code == 200, r.text

    event, name = EventStore(env.root).get(eid)
    folder = env.root / name
    keys = ch_doc.refillable(event, folder, ds.read_meta(folder, "plan"), "plan")
    assert set(keys) == {"budget"}

    before = (await env.doc(eid, "plan"))["changes"]
    assert before["items"][0] == {"kind": "기본정보", "text": "기본정보 바뀜(행사명, 예산)", "remedy": "regenerate"}
    assert before["remedies"][:2] == ["regenerate", "refill"] and "예산" in before["partial"]["refill"]

    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    body = r.json()
    assert r.status_code == 200 and body["cleared_fields"] == sorted(keys)
    after = body["doc"]["changes"]
    assert after["items"] == [{"kind": "기본정보", "text": "기본정보 바뀜(행사명)", "remedy": "regenerate"}]
    assert after["remedies"] == ["regenerate"] and after["partial"] == {}
    cards = (await env.client.get(f"/api/events/{eid}/artifacts")).json()
    assert next(c for c in cards if c["module_id"] == "plan")["changes"] == after


# ---- record_output --------------------------------------------------------------------------

def test_record_output_rejects_modules_without_roster_and_unknown_people(ev):
    from app.roster import store as rs
    event, folder = ev
    with pytest.raises(ValueError):
        ch.record_output(event, folder, "plan", [], at=datetime.now(KST))
    people = [Attendee(id="a_1", name="가상01", affiliation="가상대", position="교수"),
              Attendee(id="a_2", name="가상02", affiliation="가상대", position="팀장")]
    from app.printing import rosterdata as rd
    rd.write_roster(folder, RosterFile(attendees=people))
    with pytest.raises(ValueError):
        ch.record_output(event, folder, "signin_paper", ["a_9"], at=datetime.now(KST))
    with pytest.raises(ValueError):
        ch.record_output(event, folder, "notice", ["a_1"], at=datetime.now(KST))          # 안내는 묶음이 있어야
    h = ch.record_output(event, folder, "signin_paper", ["a_1"], at=datetime.now(KST))
    salt = rs.read_salt(folder)
    from app.roster import hashing
    assert h == hashing.roster_hash(salt, people[:1], hashing.fields_for("signin_paper"))
    # 출력이 읽은 사본(Attendee)을 주면 그 값을 적는다 — 디스크 명단과 달라도
    copy = people[1].model_copy(update={"position": "출력 때 직위"})
    assert ch.record_output(event, folder, "signin_paper", [copy], at=datetime.now(KST)) == \
        hashing.roster_hash(salt, [copy], hashing.fields_for("signin_paper"))


def test_changes_is_read_only(ev):
    """읽기는 salt도 만들지 않는다."""
    from app.roster import store as rs
    event, folder = ev
    _commit(event, folder, "scenario", "# 시나리오\n")
    ch.changes(event, folder, "scenario")
    ch.changes_all(event, folder, ["scenario", "plan"])
    assert rs.read_salt(folder) is None


# ---- 종류별 문구(옛 test_docstore 바뀜 판정 시험을 옮김) ---------------------------------------------

def test_kinds_inputs_artifacts_fields_text(store, ev):
    event, folder = ev
    ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 계획 1\n"))
    ds.save_inputs(event, folder, "venue", {"equipment": [{"department": "가상팀", "request": "마이크"}]})
    _commit(event, folder, "coop_letter", "# 공문\n")
    assert ch.changes(event, folder, "coop_letter") == ch.Changes()

    ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 계획 2\n"))     # 앞선 산출물
    ds.save_inputs(event, folder, "venue", {"equipment": [{"department": "가상팀", "request": "빔프로젝터"}]})
    ds.save_inputs(event, folder, "coop_letter", {"reply_method": "메일"})                    # 자기 입력
    new = store.update(event.id, make_input(venue=Venue(name="다른관 202호")), event.revision)
    got = ch.changes(new, folder, "coop_letter")
    assert [(c.kind, c.text, c.remedy) for c in got.items] == [
        ("기본정보", "기본정보 바뀜(장소)", "regenerate"),
        ("문서별 입력", "문서별 입력 바뀜(이 문서, 장소 확보)", "regenerate"),
        ("앞선 산출물", "앞선 산출물 바뀜(계획서(안))", "regenerate"),
    ]
    assert got.remedies == ["regenerate"] and got.note is None


def test_artifact_created_later(ev):
    event, folder = ev
    _commit(event, folder, "press", "# 보도\n")
    ds.commit_generation(event, folder, "plan", ds.GenerationDraft(markdown="# 계획\n"))
    assert [c.text for c in ch.changes(event, folder, "press").items] == ["앞선 산출물 바뀜(계획서(안))"]


def test_bundle_blocks_exports_through_hooks(ev, monkeypatch):
    event, folder = ev
    _commit(event, folder, "plan", "# 계획\n", block_hashes={"표:진행": "aaa", "표:예산": "bbb"},
            info={"bundle_id": event.template_bundle, "bundle_sha256": "s1"})
    sha = ds.current_sha(folder, "plan")
    ds.record_export(event, folder, "plan", ExportRecord(format="hwpx", file="exports/a.hwpx", from_sha256=sha,
                                                         bundle_id="example-default", at=datetime.now(KST)))
    monkeypatch.setattr(ch_doc, "BUNDLE_HASHER", lambda b: "s1")
    monkeypatch.setitem(ch_doc.BLOCK_HASHERS, "plan", lambda e, f: {"표:진행": "aaa", "표:예산": "bbb"})
    assert ch.changes(event, folder, "plan") == ch.Changes()

    monkeypatch.setattr(ch_doc, "BUNDLE_HASHER", lambda b: "s2")
    monkeypatch.setitem(ch_doc.BLOCK_HASHERS, "plan", lambda e, f: {"표:진행": "zzz", "표:예산": "bbb"})
    ds.save_doc(event, folder, "plan", "# 고침\n", sha, checker=lambda *a: [])
    got = ch.changes(event, folder, "plan")
    assert [(c.kind, c.text, c.remedy) for c in got.items] == [
        ("양식 묶음", "양식 묶음 바뀜", "regenerate"),
        ("고정 블록", "고정 블록 바뀜(진행표)", "refill"),
        ("내보낸 파일", "내보낸 파일 오래됨(HWPX)", "reexport"),
    ]
    assert got.remedies == ["regenerate", "refill", "reexport"] and got.partial == {}


# =============================================================================
# 인쇄 명단(명패·서명부·자리배치) — 출력 대상 기준, 사람별 마지막 출력 값과 비교(설계 6장 1~3)
# =============================================================================

UNKNOWN_TEXT = "명단 판정 못 함 — 한 번 다시 출력하면 사람별로 봅니다"


@pytest.fixture
def printing(monkeypatch):
    """run_print를 브라우저·글꼴 없이 돌린다(파일은 가짜 PDF). 판정은 진짜 run_print → record_output 길을 탄다."""
    from app.contracts import PrintResult
    from app.printing import fonts
    from app.printing import service as psvc

    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "nameplate,signin_paper,seating,notice")
    font = fonts.FontChoice(label="가상 글꼴", faces=[], sha256="f" * 64)
    monkeypatch.setattr(psvc, "_font", lambda s: font)

    def render(jobs, *, browser=None, **kw):
        for j in jobs:
            j.out_pdf.write_bytes(b"%PDF-1.4 fake")
        return [PrintResult(pdf=str(j.out_pdf)) for j in jobs]

    monkeypatch.setattr(psvc, "render_many", render)

    def run(event, folder, module_id, **req):
        from app.contracts import PrintRequest, Settings
        return psvc.run_print(event, folder, module_id, PrintRequest(**req), Settings())
    return run


def _people(n_vip: int, n_plain: int) -> list[Attendee]:
    vip = [Attendee(id=f"a_v{i:02d}", name=f"가상내빈{i:02d}", affiliation="가상기관", position="원장", category="내빈",
                    precedence=i, attendance="참석") for i in range(1, n_vip + 1)]
    plain = [Attendee(id=f"a_p{i:02d}", name=f"가상{i:02d}", affiliation="가상대", position="교수", category="참석자",
                      attendance="참석") for i in range(1, n_plain + 1)]
    return vip + plain


def _save_roster(folder, people: list[Attendee], revision: int = 1) -> None:
    from app.printing import rosterdata as rd
    rd.write_roster(folder, RosterFile(revision=revision, attendees=people))


def _edit(people: list[Attendee], aid: str, **kw) -> list[Attendee]:
    return [a.model_copy(update=kw) if a.id == aid else a for a in people]


def _print_view(event, folder, mid):
    from app.printing import api as print_api
    return print_api.build_view(None, event, folder, mid)


def _card(event, folder, mid):
    return next(v for v in artifacts.list_artifacts(event, folder) if v.module_id == mid)


def test_signin_card_and_screen_draw_same_two_lines(store, ev, printing):
    """설계 6장 1: 서명부 행사명·장소 변경 + 1명 직위 → 카드 = 화면, 같은 두 줄, 중복·이중 문구 없음."""
    event, folder = ev
    people = _people(2, 5)
    _save_roster(folder, people)
    printing(event, folder, "signin_paper")
    assert ch.changes(event, folder, "signin_paper") == ch.Changes()

    new = store.update(event.id, make_input(title="가상 연구성과 공유회(변경)", venue=Venue(name="다른관 202호")),
                       event.revision)
    _save_roster(folder, _edit(people, "a_p01", position="부교수"), revision=2)
    got = ch.changes(new, folder, "signin_paper")
    assert [(c.kind, c.text, c.remedy) for c in got.items] == [
        ("기본정보", "기본정보 바뀜(행사명, 장소)", "reprint"),
        ("명단", "명단 바뀜(1명 직위)", "reprint"),
    ]
    assert got.remedies == ["reprint"] and got.partial == {} and got.people == {"a_p01": ["바뀜"]}
    view = _print_view(new, folder, "signin_paper")
    assert _card(new, folder, "signin_paper").changes == view.changes == got
    assert ch.changes_all(new, folder, ["signin_paper"]) == {"signin_paper": got}
    assert not any(f.kind == "명단 바뀜" for f in view.findings)           # 띠와 같은 말을 검사에 또 쓰지 않는다


def test_non_target_edit_is_not_roster_change(ev, printing):
    """설계 6장 2: 명패 대상이 아닌 1명만 고침 → 명단 항목 없음(옛 카드는 전원 기준이라 '40명 추가')."""
    event, folder = ev
    people = _people(3, 40)
    _save_roster(folder, people)
    printing(event, folder, "nameplate")
    people = _edit(_edit(people, "a_p07", position="명예교수"), "a_v01", phone="010-0000-0001")  # 명패가 안 읽는 칸
    _save_roster(folder, people, revision=2)
    assert ch.changes(event, folder, "nameplate") == ch.Changes()
    card = _card(event, folder, "nameplate")
    assert card.changes == ch.Changes()
    assert _print_view(event, folder, "nameplate").changes == ch.Changes()


def test_nameplate_partial_reprint_and_gone(ev, printing):
    """설계 6장 3: 명패 3명 바뀜 → 1명 다시 뽑기(partial) → 2명만 남음. 대상에서 빠진 내빈은 '빠짐', 전체 출력은 비움."""
    event, folder = ev
    people = _people(5, 2)
    _save_roster(folder, people)
    printing(event, folder, "nameplate")
    for aid in ("a_v01", "a_v02", "a_v03"):
        people = _edit(people, aid, position="처장")
    _save_roster(folder, people, revision=2)
    got = ch.changes(event, folder, "nameplate")
    assert [c.text for c in got.items] == ["명단 바뀜(3명 직위)"]
    assert got.people == {"a_v01": ["바뀜"], "a_v02": ["바뀜"], "a_v03": ["바뀜"]}

    printing(event, folder, "nameplate", only_ids=["a_v02"])
    got = ch.changes(event, folder, "nameplate")
    assert got.people == {"a_v01": ["바뀜"], "a_v03": ["바뀜"]}
    assert [c.text for c in got.items] == ["명단 바뀜(2명 직위)"]

    people = _edit(people, "a_v05", category="참석자")                   # 대상에서 빠짐
    people.append(Attendee(id="a_v09", name="가상내빈09", position="관장", category="내빈", precedence=9))
    _save_roster(folder, people, revision=3)
    got = ch.changes(event, folder, "nameplate")
    assert got.items == [ChangeItem(kind="명단", text="명단 바뀜(1명 추가, 1명 빠짐, 2명 직위)", remedy="reprint")]
    assert got.people == {"a_v01": ["바뀜"], "a_v03": ["바뀜"], "a_v05": ["빠짐"], "a_v09": ["추가"]}
    view = _print_view(event, folder, "nameplate")
    assert view.changes == got
    marks = {f.kind for f in view.findings}
    assert {"명패 누락", "명단 바뀜"} <= marks                              # 대조표 줄 표시(옛 화면)는 그대로

    printing(event, folder, "nameplate")                                 # 전체 출력 = 기록 교체
    assert ch.changes(event, folder, "nameplate") == ch.Changes()


def test_seating_judges_seated_people_only(ev, printing):
    from app.seating import store as sstore
    from app.seating.layouts import SeatingTemplateRequest, template
    event, folder = ev
    people = _people(2, 3)
    _save_roster(folder, people)
    plan = template(SeatingTemplateRequest(kind="stage", per_row=4))
    plan.assignments = {plan.seats[0].id: "a_v01", plan.seats[1].id: "a_p01"}
    plan = sstore.save_plan(event.id, folder, plan)
    printing(event, folder, "seating")
    assert ch.changes(event, folder, "seating") == ch.Changes()

    _save_roster(folder, _edit(people, "a_p02", position="명예교수"), revision=2)    # 앉히지 않은 사람
    assert ch.changes(event, folder, "seating") == ch.Changes()
    people = _edit(_edit(people, "a_p02", position="명예교수"), "a_p01", affiliation="다른대")
    _save_roster(folder, people, revision=3)
    got = ch.changes(event, folder, "seating")
    assert [c.text for c in got.items] == ["명단 바뀜(1명 소속)"] and got.people == {"a_p01": ["바뀜"]}

    plan.assignments[plan.seats[2].id] = "a_p03"                          # 배치를 고침
    sstore.save_plan(event.id, folder, plan)
    got = ch.changes(event, folder, "seating")
    assert [(c.kind, c.text) for c in got.items] == [("문서별 입력", "자리배치 바뀜(출력 뒤 배치를 고침)"),
                                                      ("명단", "명단 바뀜(1명 추가, 1명 소속)")]
    assert got.remedies == ["reprint"]


def test_old_or_broken_snapshot_cannot_judge(ev, printing):
    from app import privacy
    event, folder = ev
    _save_roster(folder, _people(2, 3))
    printing(event, folder, "signin_paper")
    snap = privacy.roster_snapshot_path(folder, "signin_paper")
    snap.unlink()
    want = [ChangeItem(kind="판정 못 함", text=UNKNOWN_TEXT, remedy="reprint")]
    assert ch.changes(event, folder, "signin_paper").items == want
    snap.write_text("{깨짐", encoding="utf-8")
    got = ch.changes(event, folder, "signin_paper")
    assert got.items == want and got.people == {} and got.remedies == ["reprint"]
    assert _card(event, folder, "signin_paper").changes == got
    printing(event, folder, "signin_paper")                              # 한 번 다시 출력하면 사람별로 본다
    assert ch.changes(event, folder, "signin_paper") == ch.Changes()
    privacy.roster_salt_path(folder).unlink()                            # salt가 지워짐(행사 뒤 삭제 등)
    assert ch.changes(event, folder, "signin_paper").items == want


def test_print_export_hash_is_printed_people(ev, printing):
    """ExportRecord.from_sha256 = record_output이 돌려준 출력 대상 해시. 전원 '@roster' 기록은 남기지 않는다."""
    from app.printing import store as pst
    event, folder = ev
    _save_roster(folder, _people(2, 3))
    printing(event, folder, "nameplate")
    meta = pst.read_meta(folder, "nameplate")
    assert "@roster" not in meta.field_hashes
    h = ch.record_output(event, folder, "nameplate", ["a_v01", "a_v02"], at=datetime.now(KST))
    assert meta.exports[-1].from_sha256 == h


def test_scenario_roster_sees_linked_guests_only(ev):
    """글 문서(시나리오) 명단: 연결된 내빈만, 소개 순서는 따로(옛 test_roster_merge 시험을 옮김)."""
    from app.roster import store as rs
    event, folder = ev
    people = [Attendee(id="a_1", name="가상01", category="내빈", guest_no=1, precedence=1, position="교수"),
              Attendee(id="a_2", name="가상02", category="내빈", guest_no=2, precedence=2, position="팀장"),
              Attendee(id="a_3", name="가상03", phone="010-0000-0003")]           # 연결 안 됨
    r = rs.write(event.id, folder, RosterFile(attendees=people), 0)
    _commit(event, folder, "scenario", "# 시나리오\n")
    assert ch.changes(event, folder, "scenario") == ch.Changes()
    r = rs.write(event.id, folder, r.model_copy(update={"attendees": _edit(r.attendees, "a_3", position="아무")}),
                 r.revision)
    assert ch.changes(event, folder, "scenario") == ch.Changes()
    r = rs.write(event.id, folder, r.model_copy(update={"attendees": _edit(r.attendees, "a_1", name="가상11")}),
                 r.revision)
    assert [c.text for c in ch.changes(event, folder, "scenario").items] == ["명단 바뀜"]
    swapped = _edit(_edit(r.attendees, "a_1", precedence=2), "a_2", precedence=1)
    rs.write(event.id, folder, r.model_copy(update={"attendees": swapped}), r.revision)
    assert [c.text for c in ch.changes(event, folder, "scenario").items] == ["명단 바뀜(소개 순서)"]


# =============================================================================
# 안내 문자 — 그때 내보낸 수신자 묶음 기준(batch = 내보내기 파일)
# =============================================================================

def test_notice_send_judges_exported_recipients(ev, printing):
    from app.contracts import Profile, RecipientsQuery
    from app.notice import service as nsvc
    from app.notice.models import NoticeExportRequest
    event, folder = ev
    people = [Attendee(id=f"a_{i}", name=f"가상{i:02d}", phone=f"010-0000-{i:04d}", attendance="참석",
                       category="참석자", consent={"연락": "동의"}) for i in range(1, 4)]
    _save_roster(folder, people)
    now = datetime(2026, 12, 1, 10, 0, tzinfo=KST)
    req = NoticeExportRequest(query=RecipientsQuery(attendee_ids=["a_1", "a_2"]), channel="문자",
                              custom_line="가상 안내입니다")
    res = nsvc.export_csv(event, folder, req, Profile(), now)
    assert ch.changes(event, folder, "notice", batch=res.file) == ch.Changes()
    assert ch.changes(event, folder, "notice") == ch.Changes()

    people = _edit(people, "a_3", phone="010-0000-9999")                  # 받는 사람이 아님
    _save_roster(folder, people, revision=2)
    assert ch.changes(event, folder, "notice", batch=res.file) == ch.Changes()

    people = [a for a in _edit(people, "a_1", phone="010-0000-8888") if a.id != "a_2"]   # 1명 바뀜, 1명 지움
    _save_roster(folder, people, revision=3)
    got = ch.changes(event, folder, "notice", batch=res.file)
    assert got.items == [ChangeItem(kind="받는 사람", text="받는 사람 바뀜(1명 빠짐, 1명 전화)", remedy=None)]
    assert got.people == {"a_1": ["바뀜"], "a_2": ["빠짐"]}
    card = ch.changes(event, folder, "notice")                            # 채널·대상군별 마지막 내보내기
    assert [c.text for c in card.items] == ["받는 사람 바뀜(문자 고른 사람)"] and card.people == got.people
    view = nsvc.notice_view(event, folder, now)
    assert view.exports[0].change == got.items[0]


def test_notice_send_old_export_cannot_judge(ev, printing):
    import json as _json
    from app.notice import service as nsvc
    event, folder = ev
    _save_roster(folder, [Attendee(id="a_1", name="가상01", phone="010-0000-0001")])
    nsvc.out_dir(folder).mkdir(parents=True, exist_ok=True)
    nsvc.log_path(folder).write_text(_json.dumps({
        "at": "2026-12-01T10:00:00+09:00", "channel": "문자", "attendee_ids": ["a_1"],
        "file": "안내_문자_2026-12-01_01.csv", "roster_hash": "0" * 16}) + "\n", encoding="utf-8")
    want = [ChangeItem(kind="판정 못 함", text="받는 사람 판정 못 함 — 한 번 다시 내보내면 사람별로 봅니다", remedy=None)]
    assert ch.changes(event, folder, "notice", batch="안내_문자_2026-12-01_01.csv").items == want
    assert ch.changes(event, folder, "notice").items == want


# =============================================================================
# 코드 part(결과보고 기안 본문) — 그 화면의 처방은 그 화면에서 실제로 꺼지는 것만(설계 7장 '코드 part')
# =============================================================================

async def test_code_part_band_offers_only_what_its_screen_clears(env, fake_report):
    from test_stage7_docmachine import _plan_doc, new_report, script_report
    script_report(env)
    eid, folder = await new_report(env, "사업단", parts=["main", "approval_body"])
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 첫 판\n")
    await env.run(eid, "report")
    await _plan_doc(env, eid, "# 가상 계획서\n\nㅇ 둘째 판(표에만 영향)\n")
    main = (await env.doc(eid, "report"))["changes"]
    assert [(c["kind"], c["remedy"]) for c in main["items"]] == [("앞선 산출물", "refill")]   # main 화면은 표 다시 채우기
    ab = (await env.doc(eid, "report", "approval_body"))["changes"]
    assert [(c["kind"], c["text"], c["remedy"]) for c in ab["items"]] == [
        ("앞선 산출물", "앞선 산출물 바뀜(계획서(안))", "regenerate")]
    assert ab["remedies"] == ["regenerate"] and ab["partial"] == {}
    # 그 화면의 [표 다시 채우기](코드 part만)는 이 항목을 끄지 못한다 — 그래서 처방으로 내지 않는다
    r = await env.client.post(f"/api/events/{eid}/docs/report/refill", json={"part": "approval_body"})
    assert r.status_code == 200, r.text
    assert (await env.doc(eid, "report", "approval_body"))["changes"]["items"] == ab["items"]
    # [다시 만들기](켜진 부분 모두 만들기)는 끈다
    await env.run(eid, "report")
    assert (await env.doc(eid, "report", "approval_body"))["changes"]["items"] == []


def test_notice_view_reads_roster_and_log_once_for_all_batches(ev, printing, monkeypatch):
    """내보내기 기록 줄이 여럿이어도 명단·salt·기록 파일은 한 번씩만 읽는다(changes_batches)."""
    from app.changes import _roster
    from app.contracts import Profile, RecipientsQuery
    from app.notice import service as nsvc
    from app.notice.models import NoticeExportRequest
    event, folder = ev
    people = [Attendee(id=f"a_{i}", name=f"가상{i:02d}", phone=f"010-0000-{i:04d}", attendance="참석",
                       category="참석자", consent={"연락": "동의"}) for i in range(1, 4)]
    _save_roster(folder, people)
    files = []
    for n, ids in enumerate((["a_1"], ["a_2"], ["a_3"])):
        req = NoticeExportRequest(query=RecipientsQuery(attendee_ids=ids), channel="문자", custom_line="가상 안내입니다")
        files.append(nsvc.export_csv(event, folder, req, Profile(), datetime(2026, 12, 1, 10, n, tzinfo=KST)).file)
    _save_roster(folder, _edit(people, "a_2", phone="010-0000-7777"), revision=2)

    got = ch.changes_batches(event, folder, files)
    assert got == {f: ch.changes(event, folder, "notice", batch=f) for f in files}
    assert [bool(got[f].items) for f in files] == [False, True, False]

    made, logs = [], []
    real_reads, real_log = _roster.Reads, nsvc.read_log
    monkeypatch.setattr(_roster, "Reads", lambda f: made.append(f) or real_reads(f))
    monkeypatch.setattr(nsvc, "read_log", lambda f: logs.append(f) or real_log(f))
    view = nsvc.notice_view(event, folder, datetime(2026, 12, 1, 11, 0, tzinfo=KST))
    assert [e.change.text if e.change else None for e in view.exports] == [None, "받는 사람 바뀜(1명 전화)", None]
    assert len(made) == 1 and len(logs) == 2      # 화면이 한 번, 판정이 한 번 — 기록 줄 수와 무관


def test_nameplate_partial_reprint_keeps_field_change(store, ev, printing):
    """[고른 n명 다시 뽑기] 뒤에도 다시 뽑지 않은 명패에 옛 기본정보가 남으므로 기본정보 항목은 남는다. 전체 출력은 끈다."""
    event, folder = ev
    people = _people(3, 0)
    _save_roster(folder, people)
    printing(event, folder, "nameplate")
    new = store.update(event.id, make_input(title="가상 연구성과 공유회 2부"), event.revision)
    want = ChangeItem(kind="기본정보", text="기본정보 바뀜(행사명)", remedy="reprint")
    assert ch.changes(new, folder, "nameplate").items == [want]
    printing(new, folder, "nameplate", only_ids=["a_v02"])
    assert ch.changes(new, folder, "nameplate").items == [want]
    printing(new, folder, "nameplate")
    assert ch.changes(new, folder, "nameplate") == ch.Changes()
