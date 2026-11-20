"""인쇄 화면 검사(docs/stage3-design.md 6-2·6-3·6-4).

알림 문구에 이름·연락처를 넣지 않는다. 위치는 '명패 대상 3번째', 좌석 코드처럼 쓴다.
검사는 화면을 열 때마다 지금 명단·입력·마지막 출력 기록으로 다시 센다. 바뀜 항목(띠·카드 문구)은 app.changes가
내고, 명패 대조표 줄 표시(누락·바뀜)도 같은 사람별 비교(app.changes.printing.person_marks)를 쓴다.
"""
from __future__ import annotations

from pathlib import Path

from app.checks.facts import check_document
from app.contracts import CheckOptions, CheckProfile, Finding, NameplateInputs, RosterFile, SigninInputs
from app.events.schema import Event
from app.printing import nameplate as np_mod
from app.printing.store import PrintMeta

# 서명부 머리 대조: 행사명·일시(요일)·장소. 머리만 넣으므로 '끝.'·항목 기호는 보지 않는다
_HEAD_CHECK = CheckOptions(required_facts=["title", "date", "venue"], require_end_mark=False,
                           profile=CheckProfile(end_mark=False, numbering=False))
_HEAD_KINDS = {"필수 사실 누락", "요일", "날짜 표기", "시각 표기", "근거 없는 날짜"}


def _ordinals(idx: list[int], n: int = 10) -> str:
    s = "·".join(str(i) for i in idx[:n])
    return s + (f" 외 {len(idx) - n}명" if len(idx) > n else "")


# ---- 6-2 명패 ------------------------------------------------------------------------------

def nameplate_findings(folder: Path, roster: RosterFile, inputs: NameplateInputs, meta: PrintMeta | None
                       ) -> list[Finding]:
    out: list[Finding] = []
    people = np_mod.targets(roster.attendees, inputs)
    if not people:
        out.append(Finding(level="오류", kind="명패 누락", message="명패 대상이 0명입니다. 명단의 구분·명패 여부를 확인하세요."))
        return out
    pos = {a.id: i for i, a in enumerate(people, start=1)}
    blank = [pos[a.id] for a in people if np_mod.plate_text(a, inputs) == "직위" and not a.position.strip()]
    if blank:
        out.append(Finding(level="오류", kind="명단 빈칸",
                           message=f"'직위만' 명패인데 직위가 비었습니다(명패 대상 {_ordinals(blank)}번째)."))
    from app.changes.printing import person_marks
    got = person_marks(folder, "nameplate", people) if meta is not None else None
    if got is None:
        out.append(Finding(level="오류", kind="명패 누락", message=f"명패를 아직 출력하지 않았습니다(대상 {len(people)}명)."))
        return out
    marks = got[0]
    changed_ids = {i for i, m in marks.items() if "바뀜" in m}
    missing = [pos[i] for i, m in marks.items() if "추가" in m]
    if missing:
        out.append(Finding(level="오류", kind="명패 누락",
                           message=f"명패 대상 {_ordinals(missing)}번째({len(missing)}명)가 출력 기록에 없습니다. "
                                   "[한 장 다시 뽑기]로 출력하세요."))
    changed = [pos[i] for i in changed_ids]
    if changed:
        out.append(Finding(level="주의", kind="명단 바뀜",
                           message=f"출력 뒤 명단이 바뀐 명패가 있습니다(명패 대상 {_ordinals(changed)}번째). "
                                   "대조표의 '다시 뽑기 필요'를 확인하세요."))
    squeezed = [pos[i] for i, k in meta.squeezed.items()
                if i in pos and k < np_mod.SQUEEZE_WARN and i not in changed_ids]
    if squeezed:
        out.append(Finding(level="주의", kind="글자 압축",
                           message=f"이름이 가로로 {np_mod.SQUEEZE_WARN}배보다 많이 눌렸습니다(명패 대상 "
                                   f"{_ordinals(sorted(squeezed))}번째). 가로 판형이나 '직위만' 문안을 권합니다."))
    if inputs.font_sha256 and meta.font_sha256 and inputs.font_sha256 != meta.font_sha256:
        out.append(Finding(level="주의", kind="글꼴 다름",
                           message="마지막 출력 글꼴이 처음 출력한 글꼴 파일과 다릅니다. 추가로 뽑은 명패의 글꼴이 "
                                   "달라 보일 수 있습니다."))
    return out


# ---- 6-3 서명부 -----------------------------------------------------------------------------

def signin_findings(event: Event, roster: RosterFile, inputs: SigninInputs, meta: PrintMeta | None) -> list[Finding]:
    out: list[Finding] = []
    if meta is not None and meta.head_markdown:
        for f in check_document(meta.head_markdown, event, _HEAD_CHECK):
            if f.kind in _HEAD_KINDS:
                out.append(f.model_copy(update={"message": "서명부 머리: " + f.message}))
    if meta is not None:
        expect = sum(1 for a in roster.attendees if a.attendance != "불참")
        if not inputs.include_absent and meta.printed_count != expect:
            out.append(Finding(level="주의", kind="인원",
                               message=f"마지막 출력 인원 {meta.printed_count}명이 지금 명단의 참석·미정 {expect}명과 "
                                       "다릅니다. 다시 출력하세요."))
    ev = inputs.evidence
    if ev is not None and not ev.scan_files:
        out.append(Finding(level="주의", kind="증빙",
                           message="지출 증빙으로 표시했는데 서명 받은 스캔본이 없습니다. 스캔본을 올리거나 "
                                   "'앱에는 보존 안 함'을 고르세요."))
    return out
