"""행사별 주차 기록(docs/stage3-design.md 4-4)과 대상 고르기·검사(3-4, 6-5).

<행사 폴더>/private/parking/
  targets.json            ParkingTargets(확정한 등록 대상)
  registered.json         이 행사에서 성공한 차량 — 런처와 같은 모양 {정규화 번호: {plate, discount, time}}
  runs.jsonl              실행마다 ParkingRunSummary 한 줄(번호판 없음)
  runs/<run_id>.jsonl     결과 저널. 첫 줄은 백엔드가 쓰는 대응표(index → target id), 그 뒤는 래퍼가 쓰는 result 줄

런처의 전역 data/registered.json은 읽지도 쓰지도 않는다(decisions.md 5장).
쓰기는 모두 artifact_lock(event_id, '@parking') 안에서 한다(호출하는 쪽이 쥔다).
"""
from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.contracts import (Finding, ParkingRunRequest, ParkingRunSummary, ParkingStatus, ParkingTarget,
                           ParkingTargets, RosterFile)
from app.events.store import atomic_write_text, now_kst
from app.privacy import parking_dir, parking_registered_path, parking_runs_path, parking_targets_path
from app.privacy import patterns
from app.privacy.patterns import extract_plate

RUNS_SUBDIR = "runs"
_RUN_ID_RE = re.compile(r"^r_[0-9A-Za-z_]{6,64}$")
CHECK_STATUSES: frozenset[str] = frozenset({"fail", "ambiguous", "check"})   # 현장 확인 목록


def norm_plate(plate: str) -> str:
    """런처 normPlate와 같다(공백·하이픈 제거) — registered.json 키."""
    return re.sub(r"[\s\-]", "", plate or "")


plate_ok = patterns.plate_ok   # 명단 검사와 같은 판정(app.privacy.patterns)


def normalize_plate(raw: str) -> str:
    """번호판 본체로 정규화. 본체가 없으면 공백·하이픈만 지운 값(형식 오류로 남긴다)."""
    return extract_plate(raw) or norm_plate(raw)


def new_target_id() -> str:
    return "p_" + secrets.token_hex(6)


def new_run_id() -> str:
    return "r_" + now_kst().strftime("%Y%m%dT%H%M%S") + "_" + secrets.token_hex(3)


def runs_dir(folder: Path) -> Path:
    return parking_dir(folder) / RUNS_SUBDIR


def journal_path(folder: Path, run_id: str) -> Path:
    if not _RUN_ID_RE.match(run_id):
        raise ValueError(f"실행 id 형식이 아닙니다: {run_id!r}")
    return runs_dir(folder) / f"{run_id}.jsonl"


# ---- 읽기·쓰기 --------------------------------------------------------------------

def read_targets(folder: Path) -> ParkingTargets:
    p = parking_targets_path(folder)
    if not p.is_file():
        return ParkingTargets()
    return ParkingTargets.model_validate_json(p.read_text(encoding="utf-8"))


def write_targets(folder: Path, t: ParkingTargets) -> None:
    atomic_write_text(parking_targets_path(folder), t.model_dump_json(indent=2) + "\n")


def read_registered(folder: Path) -> dict[str, dict]:
    p = parking_registered_path(folder)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def add_registered(folder: Path, plate: str, discount: str, at: datetime | None = None) -> None:
    """성공 한 대를 바로 기록한다(앱이 꺼져도 남게)."""
    reg = read_registered(folder)
    key = norm_plate(plate)
    if key in reg:
        return
    reg[key] = {"plate": plate, "discount": discount, "time": (at or now_kst()).isoformat()}
    atomic_write_text(parking_registered_path(folder), json.dumps(reg, ensure_ascii=False, indent=2) + "\n")


def read_runs(folder: Path) -> list[ParkingRunSummary]:
    p = parking_runs_path(folder)
    if not p.is_file():
        return []
    out: list[ParkingRunSummary] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(ParkingRunSummary.model_validate_json(line))
        except ValueError:
            continue   # 반쪽 줄(쓰다 끊김)은 건너뛴다
    return out


def append_run(folder: Path, summary: ParkingRunSummary) -> None:
    p = parking_runs_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(summary.model_dump_json() + "\n")
        f.flush()
        os.fsync(f.fileno())


def read_roster(folder: Path) -> RosterFile | None:
    """명단(명단 갈래 roster.store.read_optional). 없거나 깨졌으면 None — 주차 화면은 명단 없이도
    실행 기록을 보여야 하고, 명단 값은 밖으로 나가지 않으므로 멈추지 않는다(명단 화면이 손상을 알린다)."""
    from app.roster import store as rs
    try:
        return rs.read_optional(folder)
    except rs.RosterInvalid:
        return None


# ---- 저널 ------------------------------------------------------------------------

def start_journal(folder: Path, run_id: str, target_ids: list[str], discount: str, started_at: datetime) -> Path:
    """실행 시작 때 대응표를 첫 줄로 쓴다(번호판 없음). 래퍼가 그 뒤에 result 줄을 덧붙인다."""
    p = journal_path(folder, run_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    head = {"type": "map", "run_id": run_id, "started_at": started_at.isoformat(), "discount": discount,
            "targets": target_ids}
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(head, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return p


@dataclass
class Journal:
    run_id: str
    started_at: datetime
    discount: str
    targets: list[str]
    results: dict[int, dict] = field(default_factory=dict)   # index → result 줄
    end: dict | None = None                                    # 래퍼의 끝 표시 줄(type 'end'). 없으면 갑자기 끝남

    def statuses(self) -> dict[str, ParkingStatus]:
        out: dict[str, ParkingStatus] = {}
        for i, r in self.results.items():
            if 0 <= i < len(self.targets) and r.get("status") in ("success", "notfound", "ambiguous", "fail"):
                out[self.targets[i]] = r["status"]
        return out

    def next_index(self) -> int | None:
        """결과가 없는 대상 중 '진행 중이던' 한 대(마지막 결과 다음). 다 끝났거나, 래퍼가 차량 경계에서 끝났다고
        적었으면(끝 표시 boundary — 취소·stdin EOF·반복 전 오류) None: 그 다음 차량은 시작하지 않았다."""
        if self.end is not None and self.end.get("boundary") is True:
            return None
        nxt = (max(self.results) + 1) if self.results else 0
        return nxt if nxt < len(self.targets) else None


def read_journal(path: Path) -> Journal | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not lines:
        return None
    try:
        head = json.loads(lines[0])
        j = Journal(run_id=str(head["run_id"]), started_at=datetime.fromisoformat(head["started_at"]),
                    discount=str(head.get("discount") or ""), targets=[str(x) for x in head.get("targets") or []])
    except (ValueError, KeyError, TypeError):
        return None
    for line in lines[1:]:
        try:
            r = json.loads(line)
        except ValueError:
            continue   # 마지막 반쪽 줄
        if isinstance(r, dict) and r.get("type") == "result" and isinstance(r.get("index"), int):
            j.results.setdefault(r["index"], r)   # 같은 index가 두 번이면 처음 것
        elif isinstance(r, dict) and r.get("type") == "end" and j.end is None:
            j.end = r
    return j


def count(statuses: dict[str, ParkingStatus]) -> dict[ParkingStatus, int]:
    out: dict[ParkingStatus, int] = {}
    for s in statuses.values():
        out[s] = out.get(s, 0) + 1
    return out


def reconcile(folder: Path, *, active_runs: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """끝 기록(runs.jsonl)이 없는 저널로 기록을 맞춘다(4-4). 맞춘 실행 id를 돌려준다.

    결과가 없는 대상 중 저널의 마지막 결과 다음 한 대는 '확인 필요'(check). 성공은 registered.json에 더한다.
    지금 이 앱에서 돌고 있는 실행(active_runs)은 건드리지 않는다. 호출하는 쪽이 '@parking' 잠금을 쥔다.
    """
    d = runs_dir(folder)
    if not d.is_dir():
        return []
    done = {r.id for r in read_runs(folder)}
    targets = {t.id: t for t in read_targets(folder).targets}
    fixed: list[str] = []
    for p in sorted(d.glob("r_*.jsonl")):
        run_id = p.stem
        if run_id in done or run_id in active_runs:
            continue
        j = read_journal(p)
        if j is None or j.run_id != run_id:
            continue
        statuses = j.statuses()
        nxt = j.next_index()
        if nxt is not None:
            statuses[j.targets[nxt]] = "check"
        for tid, st in statuses.items():
            if st == "success" and tid in targets:
                add_registered(folder, targets[tid].plate, j.discount)
        append_run(folder, ParkingRunSummary(
            id=run_id, started_at=j.started_at, finished_at=None, discount=j.discount,
            statuses=statuses, counts=count(statuses), unfinished=True))
        fixed.append(run_id)
    return fixed


# ---- 상태·고르기 ------------------------------------------------------------------

def last_status(runs: list[ParkingRunSummary]) -> dict[str, ParkingStatus]:
    out: dict[str, ParkingStatus] = {}
    for r in runs:                      # 파일 순서 = 시간 순서
        out.update(r.statuses)
    return out


def active_targets(t: ParkingTargets) -> list[ParkingTarget]:
    """실행 후보: 제외 안 함 + 형식 정상 + 같은 번호는 처음 것만(엔진은 중복 제거를 하지 않는다)."""
    seen: set[str] = set()
    out: list[ParkingTarget] = []
    for x in t.targets:
        if x.excluded or not plate_ok(x.plate):
            continue
        key = norm_plate(x.plate)
        if key in seen:
            continue
        seen.add(key)
        out.append(x)
    return out


class NothingToRun(ValueError):
    """고른 범위에 등록할 차량이 없다."""


def roster_blocked(x: ParkingTarget, roster: RosterFile | None) -> str | None:
    """명단과 이어진 대상이 지금 명단 기준으로 등록하면 안 되는 이유(없으면 None).

    확정한 targets.json은 사본이라 명단에서 동의를 철회하거나(화면·다시 가져오기) 사람을 지우거나 불참·차량번호를
    바꿔도 그대로 남는다. 실행 직전에 명단을 다시 보아 그런 대상은 빼고 '명단 바뀜'으로 다시 확정하게 한다.
    동의 '모름'은 사람이 확인하고 넣은 대상(메모 '동의 확인…')만 허용한다(targets_from_roster와 같은 규칙).
    """
    if not x.attendee_id:
        return None                        # 수동 추가(운영 차량 등)
    a = {p.id: p for p in roster.attendees}.get(x.attendee_id) if roster is not None else None
    if a is None:
        return "명단에 없음"
    if a.attendance == "불참":
        return "불참"
    consent = a.consent_for("주차업체")
    if consent == "미동의" or (consent == "모름" and not x.note.startswith("동의 확인")):
        return "동의 없음"
    if extract_plate(a.car_plate) != x.plate:
        return "차량번호 바뀜"
    return None


_NO_ROSTER_CHECK = object()


def select(t: ParkingTargets, req: ParkingRunRequest, runs: list[ParkingRunSummary],
           registered: dict[str, dict], roster=_NO_ROSTER_CHECK) -> list[ParkingTarget]:
    """실행할 대상(3-4). retry는 notfound만 — fail·ambiguous·check는 사람이 고른 selected로만 다시 돈다.
    명단과 이어진 대상은 지금 명단으로 다시 보아(roster_blocked) 동의 철회·삭제·불참·번호 바뀜이면 뺀다."""
    last = last_status(runs)
    reg = set(registered)
    if roster is not _NO_ROSTER_CHECK:     # 명단을 넘기면(None = 명단 없음·깨짐) 명단과 이어진 대상을 다시 본다
        t = t.model_copy(update={"targets": [x for x in t.targets if roster_blocked(x, roster) is None]})
    cands = active_targets(t)
    if req.scope == "pending":
        picked = [x for x in cands if x.id not in last]
    elif req.scope == "retry":
        picked = [x for x in cands if last.get(x.id) == "notfound"]
    else:
        wanted = set(req.target_ids)
        picked = [x for x in cands if x.id in wanted]
    if not req.reregister:
        picked = [x for x in picked if norm_plate(x.plate) not in reg]
    if not picked:
        raise NothingToRun("등록할 차량이 없습니다 — 범위를 바꾸거나 대상을 확인하세요.")
    return picked


# ---- 명단에서 대상 만들기 ---------------------------------------------------------

def consent_unknown_count(roster: RosterFile | None) -> int:
    """차량번호가 있고 불참이 아닌데 주차 업체 입력 동의가 '모름'인 사람 수(화면 '동의 확인 안 됨 n명')."""
    return sum(1 for a in (roster.attendees if roster else [])
               if a.car_plate and a.attendance != "불참" and a.consent_for("주차업체") == "모름")


def targets_from_roster(roster: RosterFile | None, current: ParkingTargets) -> tuple[ParkingTargets, list[Finding]]:
    """명단에서 대상 제안(저장하지 않음, 3-4 1번).

    차량번호가 있고 + 불참이 아니고 + 주차 업체 입력 동의가 '동의'인 사람. 형식이 아니면 넣지 않고 주의.
    이미 있는 대상의 id·제외 표시·메모는 유지하고, 수동 추가(명단에 없는 차량)와 사람이 골라 넣은 대상도 남긴다.
    """
    findings: list[Finding] = []
    by_attendee = {x.attendee_id: x for x in current.targets if x.attendee_id}
    out: list[ParkingTarget] = []
    unknown = refused = bad = 0
    for a in (roster.attendees if roster else []):
        if not a.car_plate or a.attendance == "불참":
            continue
        consent = a.consent_for("주차업체")
        old = by_attendee.get(a.id)
        if consent != "동의":
            if consent == "모름":
                unknown += 1
            else:
                refused += 1
            if old is not None and old.note.startswith("동의 확인"):
                out.append(old)            # 사람이 확인하고 넣은 대상은 그대로
            continue
        plate = extract_plate(a.car_plate)
        if not plate:
            bad += 1
            continue
        if old is not None and old.plate == plate:
            out.append(old)
        elif old is not None:
            # 번호가 바뀌면 새 대상(새 id) — 실행 기록·상태는 대상 id로 묶이므로 옛 번호의 '성공'을 물려받지 않게
            out.append(old.model_copy(update={"id": new_target_id(), "plate": plate}))
        else:
            out.append(ParkingTarget(id=new_target_id(), plate=plate, attendee_id=a.id))
    # 수동 추가(운영 차량 등)는 그대로 남긴다. 명단에서 빠졌거나 불참이 된 사람의 대상은 뺀다
    out += [x for x in current.targets if x.attendee_id is None]
    if unknown:
        findings.append(Finding(level="주의", kind="동의",
                                message=f"동의 확인 안 됨 {unknown}명 — 주차 업체 입력 동의가 '동의'인 사람만 기본 대상입니다. "
                                        "확인했으면 한 사람씩 골라 넣으세요."))
    if refused:
        findings.append(Finding(level="주의", kind="동의",
                                message=f"주차 업체 입력 미동의 {refused}명은 대상에서 뺐습니다."))
    if bad:
        findings.append(Finding(level="주의", kind="차량번호 형식",
                                message=f"차량번호 형식이 아닌 {bad}명은 대상에 넣지 않았습니다. 명단에서 고치세요."))
    return ParkingTargets(revision=current.revision, confirmed_at=current.confirmed_at, targets=out), findings


def normalize_targets(t: ParkingTargets, previous: ParkingTargets | None = None) -> ParkingTargets:
    """저장 전 정리: 번호 정규화, 빈 id에 새 id, 같은 id 겹침 막기.
    previous(저장돼 있던 대상)와 id가 같은데 번호가 바뀌었으면 새 id를 준다 — 옛 번호의 실행 상태를 물려받지 않게."""
    before = {x.id: normalize_plate(x.plate) for x in previous.targets} if previous is not None else {}
    seen: set[str] = set()
    out: list[ParkingTarget] = []
    for x in t.targets:
        plate = normalize_plate(x.plate)
        tid = x.id if x.id and re.fullmatch(r"p_[0-9A-Za-z]{4,32}", x.id) and x.id not in seen else new_target_id()
        if tid in before and before[tid] != plate:
            tid = new_target_id()
        seen.add(tid)
        out.append(x.model_copy(update={"id": tid, "plate": plate, "note": x.note[:200]}))
    return t.model_copy(update={"targets": out})


def roster_changed(t: ParkingTargets, roster: RosterFile | None) -> bool:
    """대상 확정 뒤 명단의 차량번호·참석·동의가 바뀌었는가(새로 대상이 될 사람 포함)."""
    if t.confirmed_at is None or roster is None:
        return False
    people = {a.id: a for a in roster.attendees}
    linked = {x.attendee_id: x for x in t.targets if x.attendee_id}
    for aid, x in linked.items():
        if roster_blocked(x, roster) is not None:      # 삭제·불참·번호 바뀜·동의 철회
            return True
    for a in roster.attendees:
        if (a.id not in linked and a.attendance != "불참" and a.consent_for("주차업체") == "동의"
                and extract_plate(a.car_plate)):
            return True
    return False


def findings_for(t: ParkingTargets, roster: RosterFile | None, runs: list[ParkingRunSummary],
                 engine_sha: str | None, verified: bool | None) -> list[Finding]:
    """6-5 주차 검사. 번호판 값은 문구에 넣지 않는다(개수와 뒤 4자리까지만)."""
    out: list[Finding] = []
    bad = [x for x in t.targets if not x.excluded and not plate_ok(x.plate)]
    if bad:
        out.append(Finding(level="주의", kind="차량번호 형식",
                           message=f"형식이 아닌 번호 {len(bad)}건은 등록에서 빠집니다."))
    seen: dict[str, int] = {}
    for x in t.targets:
        if x.excluded or not plate_ok(x.plate):
            continue
        k = norm_plate(x.plate)
        seen[k] = seen.get(k, 0) + 1
    dup = sum(n - 1 for n in seen.values() if n > 1)
    if dup:
        out.append(Finding(level="주의", kind="중복 후보",
                           message=f"같은 번호 {dup}건이 겹쳐 하나만 등록합니다."))
    people = {a.id: a for a in roster.attendees} if roster else {}
    no_consent = 0
    for x in t.targets:
        if x.excluded or not x.attendee_id:
            continue
        a = people.get(x.attendee_id)
        if a is not None and a.consent_for("주차업체") != "동의":
            no_consent += 1
    if no_consent:
        out.append(Finding(level="주의", kind="동의",
                           message=f"동의 없음 {no_consent}명: 업체 시스템 입력 근거를 확인하세요."))
    blocked = sum(1 for x in t.targets if not x.excluded and x.attendee_id and roster_blocked(x, roster))
    if blocked:
        out.append(Finding(level="주의", kind="명단 바뀜",
                           message=f"명단과 맞지 않는 대상 {blocked}명(삭제·불참·차량번호 바뀜·동의 없음)은 등록에서 빠집니다. "
                                   "[명단에서 대상 만들기]로 다시 확정하세요."))
    last = last_status(runs)
    ids = {x.id for x in t.targets}
    fails = sum(1 for k, v in last.items() if k in ids and v == "fail")
    unsure = sum(1 for k, v in last.items() if k in ids and v in ("ambiguous", "check"))
    if fails:
        out.append(Finding(level="주의", kind="현장 확인",
                           message=f"실패 {fails}대는 할인이 이미 적용됐을 수 있습니다. nicepark 화면에서 확인한 뒤 골라서 다시 하세요."))
    if unsure:
        out.append(Finding(level="주의", kind="현장 확인",
                           message=f"확인 필요 {unsure}대 — 자동으로 다시 하지 않습니다. 현장에서 확인한 뒤 골라서 다시 하세요."))
    if engine_sha and verified is False:
        out.append(Finding(level="주의", kind="엔진 판",
                           message="주차 엔진 판이 검증 목록에 없습니다. 소량으로 먼저 확인하세요."))
    return out
