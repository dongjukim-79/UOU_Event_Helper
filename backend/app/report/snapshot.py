"""결과보고 확정 — 실적 한 줄 스냅샷(outputs/report/snapshot.json)과 CSV 한 줄(docs/stage7-design.md 3-1-9, 질문 18).

- [결과보고 확정]을 누르면 그 시점의 사실 묶음에서 ReportSnapshot을 남긴다. 다시 확정하면 덮고 이전 판은
  snapshot.history.jsonl에 한 줄씩 남긴다. 이름·연락처는 없다(계약 모델에 칸이 없다).
- [실적 한 줄 내보내기]는 머리 한국어 CSV 한 줄. 칸은 textsafe.neutralize_formula로 수식 문자를 무력화한다.
- 전년 대비: 같은 PC의 다른 행사 폴더(같은 상위 폴더) 가운데 previous_event_id의 snapshot.json을 읽는다.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from pydantic import ValidationError

from app.contracts import ReportInputs, ReportSnapshot
from app.events.schema import Event
from app.events.store import atomic_write_text, now_kst

SNAPSHOT_FILE = "snapshot.json"
HISTORY_FILE = "snapshot.history.jsonl"

CSV_COLUMNS: list[tuple[str, str]] = [
    ("event_id", "행사 id"), ("title", "행사명"), ("date", "일자"), ("venue", "장소"), ("kind", "유형"),
    ("profile", "프로필"), ("applied", "신청"), ("checked_in", "출석"), ("by_role", "역할 구분별 출석"),
    ("responses", "만족도 응답 수"), ("response_rate", "응답률(%)"), ("mean5", "5점 평균"), ("score100", "100점 환산"),
    ("target_score", "목표 점수"), ("survey_warning", "만족도 경고"), ("targets", "정량 목표"),
    ("org_count", "참여기관 수"), ("press_count", "언론보도 건수"), ("spend_amount", "집행액(원)"),
    ("spend_rate", "집행률(%)"), ("results_count", "결과물 수"), ("photos", "사진 수"), ("finalized_at", "확정 시각"),
]


def report_dir(folder: Path) -> Path:
    return Path(folder) / "outputs" / "report"


def read(folder: Path) -> ReportSnapshot | None:
    try:
        return ReportSnapshot.model_validate_json((report_dir(folder) / SNAPSHOT_FILE).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError, ValidationError):
        return None


def build(event: Event, folder: Path, inputs: ReportInputs) -> ReportSnapshot:
    from app.report.facts import build_facts
    f = build_facts(event, folder, inputs)
    a, s, sp = f.attendance, f.survey, f.spend
    return ReportSnapshot(
        event_id=event.id, title=event.title, date=event.start_date, venue=event.venue.name, kind=event.kind,
        profile=inputs.profile, applied=a.applied, checked_in=a.used, by_role=dict(a.by_role),
        responses=s.responses if s else None, response_rate=s.response_rate if s else None,
        mean5=s.mean5 if s else None, score100=s.score100 if s else None,
        target_score=s.target_score if s else None, survey_warning=bool(s and s.warnings),
        targets=list(inputs.targets), org_count=inputs.org_count, press_count=inputs.press_count,
        spend_amount=sp.receipts_total, spend_rate=sp.rate, results_count=len(inputs.results),
        photos=sum(1 for p in inputs.photos if p.use_in_report), finalized_at=now_kst(),
    )


def finalize(event: Event, folder: Path, inputs: ReportInputs) -> ReportSnapshot:
    """스냅샷을 쓴다. 이미 있으면 이전 판을 이력 파일에 한 줄 더한다."""
    snap = build(event, folder, inputs)
    d = report_dir(folder)
    d.mkdir(parents=True, exist_ok=True)
    old = read(folder)
    if old is not None:
        with open(d / HISTORY_FILE, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(old.model_dump_json() + "\n")
    atomic_write_text(d / SNAPSHOT_FILE, snap.model_dump_json(indent=2) + "\n")
    return snap


def history(folder: Path) -> list[ReportSnapshot]:
    out = []
    try:
        lines = (report_dir(folder) / HISTORY_FILE).read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return []
    for ln in lines:
        try:
            out.append(ReportSnapshot.model_validate_json(ln))
        except (ValueError, ValidationError):
            continue
    return out


def _pct(v: float | None) -> str:
    from app.numbers import round_half_up
    return "" if v is None else f"{round_half_up(v * 100, 1):.1f}"


def _value(snap: ReportSnapshot, key: str) -> str:
    v = getattr(snap, key)
    if key in ("response_rate", "spend_rate"):
        return _pct(v)
    if key == "by_role":
        return " · ".join(f"{k} {n}" for k, n in v.items())
    if key == "targets":
        return " · ".join(f"{t.label} {t.target}" + (f"(실적 {t.actual})" if t.actual else "") for t in v)
    if key == "survey_warning":
        return "있음" if v else ""
    if key == "finalized_at":
        return v.strftime("%Y-%m-%d %H:%M")
    return "" if v is None else str(v)


def csv_line(snap: ReportSnapshot) -> str:
    """머리 한 줄 + 값 한 줄(UTF-8 BOM은 호출자가 붙인다). 모든 칸 수식 무력화."""
    from app.textsafe import neutralize_formula
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([h for _, h in CSV_COLUMNS])
    w.writerow([neutralize_formula(_value(snap, k)) for k, _ in CSV_COLUMNS])
    return buf.getvalue()


def find_event_folder(near: Path, event_id: str) -> Path | None:
    """같은 상위 폴더(행사 저장소 뿌리)에서 event.json의 id가 event_id인 폴더."""
    root = Path(near).parent
    try:
        children = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return None
    for child in children:
        try:
            raw = json.loads((child / "event.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and raw.get("id") == event_id:
            return child
    return None


def previous_snapshot(inp: ReportInputs, folder: Path | None = None) -> ReportSnapshot | None:
    if not inp.previous_event_id or folder is None:
        return None
    other = find_event_folder(folder, inp.previous_event_id)
    if other is None or other.resolve() == Path(folder).resolve():
        return None
    return read(other)
