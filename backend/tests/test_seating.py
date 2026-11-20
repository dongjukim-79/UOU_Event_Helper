"""자리배치 시험 — docs/stage3-design.md 3-3·6-4, 9장 '자리배치'. 값은 모두 지어낸 것이다."""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest

from app.contracts import PrintRequest, SeatingPlan, Settings
from app.exporter.pdf import find_browser, pdf_page_boxes
from app.printing import fonts
from app.printing import store as pst
from app.printing.service import run_print
from app.seating import checks as seat_checks
from app.seating import store as sstore
from app.seating.layouts import (
    LayoutError, SeatingTemplateRequest, _alternate_line, _alternate_ring, priority_seats, rebuild, template,
)
from app.seating.suggest import suggest
from app.seating.svg import build_svg
from print_support import make_event, person, sample_people, write_roster


def _by_code(plan: SeatingPlan) -> dict[str, str]:
    seats = {s.id: s.code for s in plan.seats}
    return {seats[k]: v for k, v in plan.assignments.items()}


def _x(plan: SeatingPlan, code: str) -> float:
    return next(s.x_mm for s in plan.seats if s.code == code)


# ---- 배치 틀·순서 -----------------------------------------------------------------------

def test_line_order_center_then_stage_right_is_drawing_left():
    assert _alternate_line(5) == [2, 1, 3, 0, 4]          # 1 중앙, 2 그림 왼쪽(단상 기준 오른쪽), 3 그림 오른쪽 …
    assert _alternate_line(4) == [1, 2, 0, 3]             # 짝수: 중앙 두 자리 중 그림 왼쪽이 1번
    assert _alternate_ring(6) == [0, 5, 1, 4, 2, 3]       # 원형: 맨 위 → 그림 왼쪽 이웃 → 오른쪽 이웃


def test_stage_template_positions():
    plan = template(SeatingTemplateRequest(kind="stage", rows=2, per_row=5))
    assert [t.label for t in plan.tables] == ["단상 1열", "단상 2열"]
    assert len(plan.seats) == 10
    assert _x(plan, "단상-1") == 210 and _x(plan, "단상-2") < 210 < _x(plan, "단상-3")
    assert _x(plan, "단상-4") < _x(plan, "단상-2") and _x(plan, "단상-5") > _x(plan, "단상-3")
    row2 = next(t for t in plan.tables if t.id == "stage2")
    row1 = next(t for t in plan.tables if t.id == "stage1")
    assert row2.y_mm < row1.y_mm                          # 2열은 무대 안쪽(그림 위)
    assert [s.code for s in priority_seats(plan)][:6] == ["단상-1", "단상-2", "단상-3", "단상-4", "단상-5", "단상2-1"]


def test_banquet_table_priority_center_then_drawing_left():
    plan = template(SeatingTemplateRequest(kind="banquet", tables=6, per_table=8, head_seats=5))
    tabs = {t.label: t for t in plan.tables}
    assert list(tabs)[0] == "HEAD TABLE"
    assert tabs["No.1"].x_mm == 210 and tabs["No.2"].x_mm < 210 < tabs["No.3"].x_mm
    assert tabs["No.1"].y_mm == tabs["No.2"].y_mm < tabs["No.4"].y_mm            # 앞줄 먼저
    order = [s.code for s in priority_seats(plan)]
    assert order[:6] == ["H-1", "H-2", "H-3", "H-4", "H-5", "T1-1"]
    assert len(plan.seats) == 5 + 6 * 8


@pytest.mark.parametrize("kind", ["meeting_round", "meeting_rect", "meeting_u"])
def test_meeting_templates(kind):
    plan = template(SeatingTemplateRequest(kind=kind, seats=10))
    assert len(plan.seats) == 10 and len({s.code for s in plan.seats}) == 10
    first = next(s for s in plan.seats if s.order == 1)
    assert first.y_mm == min(s.y_mm for s in plan.seats)          # 1번은 무대 쪽(맨 위)


def test_theater_rejected_question_19():
    with pytest.raises(LayoutError, match="질문 19"):
        template(SeatingTemplateRequest(kind="theater"))


def test_rebuild_keeps_pinned_and_drops_removed_seats():
    plan = template(SeatingTemplateRequest(kind="stage", per_row=5))
    plan.seats[0].pinned = True
    plan.assignments = {plan.seats[0].id: "a_x", "stage1-5": "a_y"}
    plan.tables[0].seats = 3
    out = rebuild(plan)
    assert len(out.seats) == 3 and out.seats[0].pinned
    assert out.assignments == {plan.seats[0].id: "a_x"}           # 없어진 5번 좌석 배정은 지움


# ---- 자동 배치 제안 ----------------------------------------------------------------------

def test_suggest_stage_vips_by_precedence():
    people = sample_people()
    plan = suggest(template(SeatingTemplateRequest(kind="stage", per_row=7)), people)
    got = _by_code(plan)
    assert got["단상-1"] == "a_test00000001" and got["단상-2"] == "a_test00000002" and got["단상-3"] == "a_test00000003"
    assert "a_test00000014" not in got.values()                   # 불참
    assert set(got.values()) == {f"a_test0000000{i}" for i in range(1, 7)}   # 단상에는 내빈·발표자만


def test_suggest_without_precedence_is_ganada():
    people = [person(i, category="내빈", name=n) for i, n in enumerate(["가상다", "가상가", "가상나"], start=1)]
    plan = suggest(template(SeatingTemplateRequest(kind="stage", per_row=3)), people)
    got = _by_code(plan)
    names = {a.id: a.name for a in people}
    assert [names[got[c]] for c in ("단상-1", "단상-2", "단상-3")] == ["가상가", "가상나", "가상다"]


def test_suggest_banquet_staff_last_and_modes():
    people = sample_people()
    base = template(SeatingTemplateRequest(kind="banquet", tables=2, per_table=6, head_seats=3))
    plan = suggest(base, people)
    order = [plan.assignments.get(s.id) for s in priority_seats(plan)]
    placed = [x for x in order if x]
    assert placed[0] == "a_test00000001" and placed[-1] == "a_test00000013"     # 스태프는 맨 뒤
    # 손으로 옮긴 좌석(고정)은 keep_pinned·fill_empty에서 그대로, all에서는 다시
    pin_seat = next(s for s in plan.seats if s.code == "T2-6")
    plan.assignments = {k: v for k, v in plan.assignments.items() if v != "a_test00000001"}
    plan.assignments[pin_seat.id] = "a_test00000001"
    pin_seat.pinned = True
    again = suggest(plan, people, "keep_pinned")
    assert again.assignments[pin_seat.id] == "a_test00000001"
    assert list(again.assignments.values()).count("a_test00000001") == 1
    assert _by_code(again)["H-1"] == "a_test00000002"
    # 미배정만 채우기: 지금 배정 유지 + 새 사람만
    people.append(person(30, category="내빈", precedence=1))
    fill = suggest(again, people, "fill_empty")
    assert {k: v for k, v in fill.assignments.items() if k in again.assignments} == again.assignments
    assert "a_test00000030" in fill.assignments.values()
    allm = suggest(again, people, "all")
    assert _by_code(allm)["H-1"] in ("a_test00000001", "a_test00000030") and not any(s.pinned for s in allm.seats)


# ---- 검사 ------------------------------------------------------------------------------

def test_checks_shortage_missing_duplicate_stage_limit_and_precedence():
    people = sample_people()
    plan = template(SeatingTemplateRequest(kind="stage", per_row=3))
    kinds = {f.kind: f for f in seat_checks.check(plan, people)}
    assert kinds["좌석 부족"].level == "오류" and "좌석 미배정" in kinds
    plan = suggest(template(SeatingTemplateRequest(kind="stage", per_row=15)), people)
    kinds = {f.kind for f in seat_checks.check(plan, people)}
    assert "단상 인원" in kinds and "좌석 부족" not in kinds and "좌석 미배정" not in kinds
    # 한 사람이 두 좌석 → 좌석 중복(오류)
    s = plan.seats
    plan.assignments[s[-1].id] = plan.assignments[s[0].id]
    dup = [f for f in seat_checks.check(plan, people) if f.kind == "좌석 중복"]
    assert dup and dup[0].level == "오류"
    # 서열 배치(정보): 1번과 2번을 맞바꿈
    plan = suggest(template(SeatingTemplateRequest(kind="stage", per_row=7)), people)
    a, b = plan.seats[0].id, plan.seats[1].id
    plan.assignments[a], plan.assignments[b] = plan.assignments[b], plan.assignments[a]
    msgs = [f for f in seat_checks.check(plan, people) if f.kind == "서열 배치"]
    assert msgs and msgs[0].level == "주의" and "단상-1" in msgs[0].message
    # 불참이 됐는데 좌석이 남음
    people[0].attendance = "불참"
    gone = [f for f in seat_checks.check(plan, people) if f.kind == "좌석 미배정"]
    assert any("불참" in f.message for f in gone)
    assert all("가상" not in f.message for f in seat_checks.check(plan, people))


# ---- 저장·확정 --------------------------------------------------------------------------

def test_save_cas_and_confirm_writes_roster_seat(tmp_path):
    store, event, folder = make_event(tmp_path)
    people = sample_people()
    write_roster(folder, people, revision=5)
    plan = template(SeatingTemplateRequest(kind="stage", per_row=7))
    saved = sstore.save_plan(event.id, folder, plan)
    assert saved.revision == 1
    with pytest.raises(sstore.SeatingConflict):
        sstore.save_plan(event.id, folder, plan)                  # 옛 revision 0
    saved = sstore.save_plan(event.id, folder, suggest(saved, people))
    roster, changed = sstore.confirm(event.id, folder, base_revision=saved.revision, roster_revision=5)
    seats = {a.id: a.seat for a in roster.attendees}
    assert seats["a_test00000001"] == "단상-1" and seats["a_test00000007"] == ""
    assert roster.revision == 6 and len(changed) == 6
    assert all(a.seat_changed_at is not None for a in roster.attendees if a.seat)
    # 두 사람을 맞바꿔 다시 확정 → 바뀐 좌석 2곳만, 바뀐 사람만 seat_changed_at 갱신
    plan2 = sstore.read_plan(folder)
    a, b = plan2.seats[0].id, plan2.seats[1].id
    plan2.assignments[a], plan2.assignments[b] = plan2.assignments[b], plan2.assignments[a]
    plan2 = sstore.save_plan(event.id, folder, plan2)
    before = {x.id: x.seat_changed_at for x in roster.attendees}
    later = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
    roster2, changed2 = sstore.confirm(event.id, folder, base_revision=plan2.revision, at=later)
    assert changed2 == ["단상-1", "단상-2"]
    moved = [x.id for x in roster2.attendees if x.seat_changed_at != before[x.id]]
    assert sorted(moved) == ["a_test00000001", "a_test00000002"]
    # 명단 revision이 다르면 409
    with pytest.raises(sstore.SeatingConflict):
        sstore.confirm(event.id, folder, base_revision=sstore.read_plan(folder).revision, roster_revision=1)


def test_save_rejects_unknown_attendee(tmp_path):
    store, event, folder = make_event(tmp_path)
    write_roster(folder, sample_people())
    plan = template(SeatingTemplateRequest(kind="stage", per_row=3))
    plan.assignments = {plan.seats[0].id: "a_없는사람"}
    with pytest.raises(ValueError, match="명단에 없는"):
        sstore.save_plan(event.id, folder, plan)


# ---- 그림·출력 ---------------------------------------------------------------------------

def test_svg_audience_view_and_public_codes_only():
    people = sample_people()
    plan = suggest(template(SeatingTemplateRequest(kind="stage", per_row=5)), people)
    svg = build_svg(plan, {a.id: a for a in people})
    assert "무 대" in svg and "객석에서 본 그림" in svg and "가상01" in svg
    assert 'class="fit"' in svg and "textLength" not in svg       # 넘칠 때만 압축(인쇄 때 스크립트가 붙임)
    pub = build_svg(plan, {a.id: a for a in people}, names=False)
    assert "가상01" not in pub and "단상-1" in pub
    # 그림 왼쪽이 2번(단상 기준 오른쪽)
    xs = {m.group(2): float(m.group(1)) for m in re.finditer(r'<text x="([\d.]+)" y="[\d.]+" font-size="3.6" '
                                                            r'text-anchor="middle" fill="#000">(단상-\d)</text>', pub)}
    assert xs["단상-2"] < xs["단상-1"] < xs["단상-3"]


def test_seating_print_pdfs(tmp_path):
    b = find_browser()
    if not b.ok:
        pytest.skip("PDF 인쇄 브라우저 없음")
    try:
        fonts.resolve(Settings())
    except fonts.FontNotFound as e:
        pytest.skip(str(e))
    store, event, folder = make_event(tmp_path)
    people = sample_people()
    write_roster(folder, people)
    with pytest.raises(Exception, match="배치 틀"):
        run_print(event, folder, "seating", PrintRequest(), Settings(), browser=b)
    plan = sstore.save_plan(event.id, folder, template(SeatingTemplateRequest(kind="banquet", tables=6, per_table=8)))
    sstore.save_plan(event.id, folder, suggest(plan, people))
    out = run_print(event, folder, "seating", PrintRequest(), Settings(), browser=b)
    assert out.files == ["자리배치도_2026-12-04_01.pdf", "자리배치도_공개용_2026-12-04_01.pdf", "좌석표_2026-12-04_01.pdf"]
    d = pst.files_dir(folder, "seating")
    assert pdf_page_boxes(d / out.files[0]) == [(pytest.approx(1191, abs=1), pytest.approx(842, abs=1))]   # A3 가로
    fit = {f["id"]: f for f in out.fit}
    assert fit["a_test00000001:name"]["scale_x"] == 1                       # 짧은 이름은 늘리지 않는다
    assert fit["a_test00000004:name"]["scale_x"] < 1                        # 긴 이름만 압축
    meta = pst.read_meta(folder, "seating")
    assert meta.source_revision == sstore.read_plan(folder).revision and meta.printed_count == 13
    from app import changes as ch
    assert ch.changes(event, folder, "seating") == ch.Changes()          # 앉힌 13명을 사람별로 적었다
