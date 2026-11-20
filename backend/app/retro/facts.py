"""회고 사실 카드 — 코드가 계산한다. AI 없음, 사람은 고치지 못한다(docs/stage7-design.md 3-2-2).

| 카드 | id | 원천 |
|---|---|---|
| 일정 지연 | `S-<업무 key>` | schedule.json + planner.plan. 끝낸 날(`done_on`)·기한·늦은 일수, 직접 옮긴 업무는 '원래 D-n → 옮긴 D-m', 안 끝난 업무 '미완료(n일 지남)', 건너뛴 업무. 늦은 순. 제때 끝낸 수·완료일 기록 없는 수는 한 줄씩(`S-ontime`·`S-norecord`) |
| 일찍 끝낸 업무 | `E-<업무 key>` | 기한보다 7일 이상 먼저 끝낸 업무 |
| 출석 | `A1` | 명단(없으면 비개인 집계 outputs/attendance_counts.json — 2-3). 수만 |
| 만족도 | `Q1`~`Q4` | 만족도 메타(artifacts_meta) — 응답 수·응답률·평균·100점·목표, 낮은 문항 2개, 사람 확정 주관식 요약 |
| 비용 | `B1`, `B-cat-<비목 이름 해시 8자>` | 예산표 합계 vs 확정 영수증 합(차이·집행률), 비목별 예산(질문 13 — 영수증에는 비목 칸이 없다) |
| 홍보물 | `P-<품목 id>` | 현수막·배너 품목의 지금 상태(상태 바뀐 날짜는 4단계가 저장하지 않는다 — 구현 차이) |
| 이어받기 | `C1` | 지난 회고에서 바꾸기로 한 것의 처리 수(carry.json) |

늦은 일수는 **원래 기한**(등록부 오프셋·회고 오프셋 적용 값을 주말·공휴일로 옮긴 날) 기준이다. 사람이 날짜를 직접
옮긴 업무도 원래 기한과 비교하고, 글에 옮긴 날을 함께 적는다(옮긴 것 자체가 회고 재료다).
명단은 수만, 영수증은 합만(상호 없음), 현수막은 품목 이름·상태만 들어간다. id는 업무 key·품목 id로 정해 다시 계산해도
같은 줄은 같은 id다(제안·항목의 근거 id가 흔들리지 않게).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from app.contracts import RetroFactLine, ScheduleFile
from app.events.schema import Event
from app.numbers import ratio, round_half_up
from app.schedule.planner import due_date, plan

EARLY_DAYS = 7
FREE_TEXT_MAX = 400


def d_label(offset: int) -> str:
    if offset == 0:
        return "D-day"
    return f"D{offset:+d}"


def won(n: int) -> str:
    return f"{n:,}원"


def _pct(r: float | None) -> str | None:
    """비율(0~1) → 'NN.N'(사사오입)."""
    if r is None:
        return None
    v = round_half_up(r * 100, 1)
    return None if v is None else f"{v:g}"


# ---- 일정 -----------------------------------------------------------------------------

def schedule_lines(event: Event, sf: ScheduleFile, today: date, holiday_set: set[date]) -> list[RetroFactLine]:
    view = plan(event, sf, today, holiday_set)
    start = event.start_date
    late_lines: list[tuple[int, RetroFactLine]] = []
    skipped: list[RetroFactLine] = []
    early: list[tuple[int, RetroFactLine]] = []
    ontime = norecord = 0
    for p in view.tasks:
        state = sf.tasks.get(p.key)
        original = due_date(p.nominal, p.offset_days, holiday_set) if p.manual else p.due
        who = "사람 업무" if p.human_only else "모듈 업무"
        head = f"{p.title}({d_label(p.offset_days)}, {who})"
        moved = f", 원래 {d_label(p.offset_days)} → 옮긴 {d_label((p.due - start).days)}" if p.manual else ""
        if p.status == "완료":
            done_on = state.done_on if state is not None else None
            if done_on is None:
                norecord += 1
                continue
            late = (done_on - original).days
            if late > 0:
                late_lines.append((late, RetroFactLine(
                    id=f"S-{p.key}", card="schedule", task_key=p.key, late_days=late,
                    text=f"{head}: 기한 {original.isoformat()}, 끝낸 날 {done_on.isoformat()} — {late}일 늦음{moved}")))
            elif late <= -EARLY_DAYS:
                early.append((-late, RetroFactLine(
                    id=f"E-{p.key}", card="early", task_key=p.key, late_days=late,
                    text=f"{head}: 기한 {original.isoformat()}, 끝낸 날 {done_on.isoformat()} — "
                         f"기한보다 {-late}일 일찍 끝냄")))
            else:
                ontime += 1
        elif p.status == "건너뜀":
            skipped.append(RetroFactLine(id=f"S-{p.key}", card="schedule", task_key=p.key,
                                         text=f"{head}: 건너뜀{moved}"))
        elif original < today:
            late = (today - original).days
            late_lines.append((late, RetroFactLine(
                id=f"S-{p.key}", card="schedule", task_key=p.key, late_days=late,
                text=f"{head}: 기한 {original.isoformat()}, 아직 미완료({late}일 지남){moved}")))
    out = [ln for _, ln in sorted(late_lines, key=lambda x: -x[0])] + skipped
    if ontime:
        out.append(RetroFactLine(id="S-ontime", card="schedule", text=f"기한 안에 끝낸 업무 {ontime}건"))
    if norecord:
        out.append(RetroFactLine(id="S-norecord", card="schedule",
                                 text=f"완료로 표시됐지만 끝낸 날 기록이 없는 업무 {norecord}건(완료일 기록 없음)"))
    out += [ln for _, ln in sorted(early, key=lambda x: -x[0])]
    return out


# ---- 출석 -----------------------------------------------------------------------------

def attendance_counts(folder: Path):
    """명단이 있으면 명단, 없으면(개인정보 삭제 뒤 등) 비개인 집계 파일(2-3). 둘 다 없으면 None."""
    from app.roster import counts
    from app.roster import store as roster_store
    try:
        roster = roster_store.read_optional(folder)
    except Exception:      # noqa: BLE001 — 깨진 명단이면 집계 파일로 대신한다
        roster = None
    if roster is not None:
        return counts.compute(roster)
    return counts.read(folder)


def attendance_lines(folder: Path) -> list[RetroFactLine]:
    c = attendance_counts(folder)
    if c is None or c.applied is None:
        return [RetroFactLine(id="A1", card="attendance", text="출석: 명단 기록 없음")]
    if c.checked_in is None:
        return [RetroFactLine(id="A1", card="attendance",
                              text=f"출석: 신청 {c.applied}명, 당일 출석 반영 전(반영 뒤 다시 계산)")]
    rate = ratio(c.checked_in * 100, c.applied, 1)
    rate_s = f", 출석률 {rate:g}%" if rate is not None else ""
    walk = f"(현장 추가 {c.walk_in}명 포함)" if c.walk_in else ""
    return [RetroFactLine(id="A1", card="attendance",
                          text=f"출석: 신청 {c.applied}명, 출석 {c.checked_in}명{walk}{rate_s}")]


# ---- 만족도 ---------------------------------------------------------------------------

def _meta(folder: Path, module_id: str):
    from app.artifacts_meta import read_artifact_meta
    try:
        return read_artifact_meta(folder, module_id)
    except Exception:      # noqa: BLE001 — 한 원천이 깨져도 다른 카드는 뜬다
        return None


def survey_lines(folder: Path) -> list[RetroFactLine]:
    s = _meta(folder, "survey")
    if s is None or s.summary_sha256 is None or not s.responses:
        return []
    parts = [f"만족도: 응답 {s.responses}건"]
    pct = _pct(s.response_rate)
    if pct is not None:
        parts[0] += f"(응답률 {pct}%)"
    if s.mean5 is not None:
        parts.append(f"5점 평균 {s.mean5:g}")
    if s.score100 is not None:
        parts.append(f"100점 환산 {s.score100:g}")
    if s.target_score is not None and s.target_met is not None:
        parts.append(f"목표 {s.target_score:g}점 {'달성' if s.target_met else '미달'}")
    if "부풀리기 의심" in s.warnings:
        parts.append("주의: 응답 수가 출석보다 많음(부풀리기 의심)")
    if "응답 적음" in s.warnings:
        parts.append("주의: 응답이 적음")
    out = [RetroFactLine(id="Q1", card="survey", text=", ".join(parts))]
    low = sorted((q for q in s.questions if q.mean is not None), key=lambda q: (q.mean, q.id))[:2]
    for i, q in enumerate(low, start=2):
        out.append(RetroFactLine(id=f"Q{i}", card="survey", text=f"낮은 문항: '{q.label}' 평균 {q.mean:g}"))
    if s.free_text_summary.strip():
        text = " ".join(x.strip() for x in s.free_text_summary.splitlines() if x.strip())[:FREE_TEXT_MAX]
        out.append(RetroFactLine(id="Q4", card="survey", text=f"주관식 요약(사람 확정): {text}"))
    return out


# ---- 비용 -----------------------------------------------------------------------------

def budget_by_category(event: Event) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in event.budget.items:
        cat = it.category.strip() or "비목 없음"
        out[cat] = out.get(cat, 0) + it.unit_price * it.quantity
    return out


def spend_lines(event: Event, folder: Path) -> list[RetroFactLine]:
    budget = sum(i.unit_price * i.quantity for i in event.budget.items)
    r = _meta(folder, "receipts")
    out: list[RetroFactLine] = []
    if r is not None and r.confirmed:
        spent = r.confirmed_total
        rate = _pct(ratio(spent, budget, 4)) if budget else None
        text = (f"비용: 예산 합계 {won(budget)}, 확정 영수증 {r.confirmed}건 합계 {won(spent)}"
                f" — 차이 {won(budget - spent)}" + (f", 집행률 {rate}%" if rate is not None else ""))
        out.append(RetroFactLine(id="B1", card="spend", text=text))
    elif budget:
        out.append(RetroFactLine(id="B1", card="spend", text=f"비용: 예산 합계 {won(budget)}, 확정한 영수증 없음"))
    cats = budget_by_category(event)
    if any(c != "비목 없음" for c in cats):
        for cat in sorted(cats):
            out.append(RetroFactLine(id=cat_line_id(cat), card="spend",
                                     text=f"비목 '{cat}': 예산 {won(cats[cat])}"))
    return out


def cat_line_id(cat: str) -> str:
    """비목 줄 id — 비목 이름에서 정한다(정렬 순번이 아님). 비목이 더해지거나 빠져도 같은 비목은 같은 id라
    메모 상태에서 저장한 근거 id가 다른 비목을 가리키지 않는다."""
    import hashlib
    return "B-cat-" + hashlib.sha256(cat.strip().encode("utf-8")).hexdigest()[:8]


# ---- 홍보물 ---------------------------------------------------------------------------

def promo_lines(folder: Path) -> list[RetroFactLine]:
    from app.promo import store as promo_store
    try:
        if not (promo_store.artifact_dir(folder, "banner") / promo_store.INPUTS_FILE).is_file():
            return []
        inputs = promo_store.read_inputs(folder, "banner")
    except Exception:      # noqa: BLE001
        return []
    return [RetroFactLine(id=f"P-{it.id}", card="promo",
                          text=f"현수막·배너 '{it.kind}' {it.w_mm}×{it.h_mm}mm {it.qty}개: 지금 상태 '{it.status}'")
            for it in inputs.items]


# ---- 이어받기 -------------------------------------------------------------------------

def carry_line(counts: dict[str, int] | None) -> list[RetroFactLine]:
    """counts = {'total', '반영함', '일정 업무로', '해당 없음', '안 봄'} — carry.carry_counts가 만든다."""
    if not counts or not counts.get("total"):
        return []
    return [RetroFactLine(id="C1", card="carry",
                          text=f"지난 회고에서 바꾸기로 한 것 {counts['total']}개: 반영함 {counts.get('반영함', 0)}, "
                               f"일정 업무로 {counts.get('일정 업무로', 0)}, 해당 없음 {counts.get('해당 없음', 0)}, "
                               f"안 봄 {counts.get('안 봄', 0)}")]


def build(event: Event, folder: Path, sf: ScheduleFile, today: date, holiday_set: Iterable[date],
          *, carry_counts: dict[str, int] | None = None) -> list[RetroFactLine]:
    hol = set(holiday_set)
    return (schedule_lines(event, sf, today, hol) + attendance_lines(folder) + survey_lines(folder)
            + spend_lines(event, folder) + promo_lines(folder) + carry_line(carry_counts))


def fact_ids(facts: Iterable[RetroFactLine]) -> set[str]:
    return {f.id for f in facts}


def offset_of(line: RetroFactLine) -> int | None:
    """일정 줄의 기준 오프셋(D-n). 글에서 읽는다 — 줄 머리 '(D-28, …)'."""
    m = re.search(r"\((D-day|D[+-]\d+),", line.text)
    if not m:
        return None
    return 0 if m.group(1) == "D-day" else int(m.group(1)[1:])

