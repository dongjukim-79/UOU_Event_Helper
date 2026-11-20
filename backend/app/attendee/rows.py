"""웹 앱 신청 응답 → 3단계 명단 가져오기 격자(docs/stage5-design.md 2-7 ①~⑦).

입력은 validate.validate_export를 지난 신청(apply) 쪽들이다. 결과 WebappConversion의 import_file
(contracts.WebappImportFile)을 staging `<id>.webapp.json`으로 두면 roster/reader.read_webapp이 Workbook으로 읽고,
3단계 미리보기·확정이 같은 import id로 이어진다. 곁 결과(짧은 글·대기자·동의 메타)는 확정 때만 쓴다.

① test 행을 뺀다 ② cancel이면 참석여부 '불참' ③ sub_events와 to_tag 고르기 문항 답을 대상군(tags) 한 칸으로
④ 짧은 글 문항을 격자에서 떼어 extras(root → {문항 id: 글})로 ⑤ waitlist 행을 떼어 대기 목록으로
⑥ root를 row_ids(→ Row.source_row_id)로, consent_abroad·age14·consent_version은 consent_meta로(명단 필드 아님)
⑦ 열 머리는 3단계 화면의 한국어 이름.

웹 앱 칸 약속(app/attendee/gas/schemas.py): sub_events·multi 문항 값은 JSON 배열 글(Code.gs). '|'·','로 이은 글도
받는다. 동의 칸은 '1'·'0'(Code.gs, roster.normalize.consent가 동의·미동의로 읽음 — '동의'·'미동의' 글도 받음),
시험·취소·대기는 '1'(또는 true). 같은 root의 여러 행은 seq가 큰 것(마지막 재제출)만 남긴다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.attendee.validate import ValidatedExport, ValidRow
from app.contracts import RecruitQuestion, WaitlistEntry, WebappImportFile

# 웹 앱 열 key → 3단계 화면 한국어 머리(columns.guess_mapping이 그대로 알아보는 이름)
KOREAN_HEADERS: dict[str, str] = {
    "at": "제출일시",
    "name": "성명",
    "affiliation": "소속",
    "position": "직위",
    "phone": "휴대전화",
    "email": "이메일",
    "car_plate": "차량번호",
    "attendance": "참석여부",
    "tags": "대상군",
    "consent_collect": "개인정보 수집·이용 동의",
    "consent_contact": "안내 연락 동의",
    "consent_parking": "주차 관리 업체 제공 동의",
}
GRID_KEYS: tuple[str, ...] = tuple(KOREAN_HEADERS)
# 웹 앱 열 key → RosterField 고정 대응(columns.guess_mapping의 kind='webapp' 주입용, 2-7)
FIXED_MAPPING: dict[str, str] = {
    KOREAN_HEADERS["at"]: "timestamp",
    **{KOREAN_HEADERS[k]: k for k in GRID_KEYS if k not in ("at",)},
}
_SPLIT = re.compile(r"[|,]")


@dataclass
class WebappConversion:
    import_file: WebappImportFile
    extras: dict[str, dict[str, str]] = field(default_factory=dict)        # root → {q id: 짧은 글}
    waitlist: list[WaitlistEntry] = field(default_factory=list)
    consent_meta: dict[str, dict[str, str]] = field(default_factory=dict)  # root → {consent_abroad, age14, consent_version}
    test_rows: int = 0
    cancelled: int = 0
    cancel_roots: list[str] = field(default_factory=list)                 # 신청 취소로 끝난 root(대기 목록에서 뺄 것)
    superseded: int = 0


def _parts(v: str) -> list[str]:
    """여럿 고른 값 → 목록. 웹 앱은 JSON 배열 글('["오찬"]')로 내보낸다(통합 대조에서 찾은 차이). 이은 글도 받는다."""
    s = (v or "").strip()
    if s.startswith("["):
        try:
            arr = json.loads(s)
        except ValueError:
            arr = None
        if isinstance(arr, list):
            return [str(x).strip() for x in arr if isinstance(x, (str, int, float)) and str(x).strip()]
    return [p.strip() for p in _SPLIT.split(s) if p.strip()]


def _flag(v: str) -> bool:
    return (v or "").strip().lower() in ("1", "true", "y", "yes")


def _root(r: ValidRow) -> str:
    return r.root or r.rid


def webapp_to_import(pages: list[ValidatedExport], *, page_id: str, questions: list[RecruitQuestion],
                     sub_events: list[str] | None = None) -> WebappConversion:
    rows: list[ValidRow] = []
    next_seq = 0
    for p in pages:
        if p.kind != "apply":
            raise ValueError("신청 응답만 명단 가져오기로 바꿉니다")
        rows += p.rows
        next_seq = max(next_seq, p.next_seq)
    conv = WebappConversion(import_file=WebappImportFile(page_id=page_id, columns=[KOREAN_HEADERS[k] for k in GRID_KEYS],
                                                         next_seq=next_seq))
    # 같은 사람(root)은 마지막 접수만
    latest: dict[str, ValidRow] = {}
    for r in rows:
        if r.test:
            conv.test_rows += 1
            continue
        k = _root(r)
        if k in latest:
            conv.superseded += 1
            if r.seq < latest[k].seq:
                continue
        latest[k] = r
    qmap = {q.id: q for q in questions}
    sub_ok = set(sub_events or [])
    grid: list[list[str]] = []
    ids: list[str | None] = []
    for r in sorted(latest.values(), key=lambda x: x.seq):
        v = r.values
        root = _root(r)
        tags: list[str] = [s for s in _parts(v.get("sub_events", "")) if not sub_ok or s in sub_ok]
        extra: dict[str, str] = {}
        for qid, q in qmap.items():
            ans = v.get(qid, "")
            if not ans:
                continue
            if q.kind == "short":
                extra[qid] = ans
            elif q.to_tag:
                tags += [a for a in _parts(ans) if not q.options or a in q.options]
        if extra:
            conv.extras[root] = extra
        conv.consent_meta[root] = {k: v.get(k, "") for k in ("consent_abroad", "age14", "consent_version")}
        attendance = v.get("attendance", "")
        if _flag(v.get("cancel", "")):
            attendance = "불참"
            conv.cancelled += 1
            conv.cancel_roots.append(root)
        cells = {**{k: v.get(k, "") for k in GRID_KEYS}, "attendance": attendance,
                 "tags": ", ".join(dict.fromkeys(tags)), "at": r.at.isoformat()}
        if _flag(v.get("waitlist", "")):
            wl = v.get("wl_no", "")
            conv.waitlist.append(WaitlistEntry(root=root, wl_no=int(wl) if wl.isdigit() else 0, received_at=r.at,
                                               values={k: cells[k] for k in GRID_KEYS if k != "at" and cells[k]}))
            continue
        grid.append([cells[k] for k in GRID_KEYS])
        ids.append(root)
    conv.import_file = conv.import_file.model_copy(update={
        "rows": grid, "row_ids": ids,
        "meta": {"cancel_check": conv.cancelled, "waitlist": len(conv.waitlist), "test_rows": conv.test_rows}})
    WebappImportFile.model_validate(conv.import_file.model_dump())   # 모양 검사(R19 포함)
    return conv
