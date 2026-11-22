"""AI 작업 화면 — JSON으로 답하는 요청(가져오기·검토·예산 제안 등)의 원문 대신 쉬운 요약 줄을 보인다.

AI가 쓰는 글(text 델타)을 받아 두었다가, 끝난 "칸": "값" 짝이 나올 때마다 한 줄씩 요약한다.
- "title": {"value": "…"} 처럼 칸 안에 value가 있으면 바깥 칸 이름으로 읽는다.
- 코드값(s1, high, ai …)·근거·출처 같은 칸은 보이지 않는다.
- 이름표가 없는 칸도 보이지 않는다(개발자 말이 새지 않게). 진행 시간은 화면 위 진행 줄이 보인다.
결과 해석은 기존 경로(parse_output)가 그대로 하고, 이것은 화면 글만 만든다.
"""
from __future__ import annotations

import json
import re

from app.llm.progress import ConsoleWriter

LABELS: dict[str, str] = {
    # 행사 기본정보(가져오기)
    "title": "행사명", "kind": "종류", "date": "날짜", "end_date": "끝나는 날", "start_time": "시작 시각",
    "end_time": "끝나는 시각", "purpose": "목적", "venue.name": "장소", "venue.kind": "장소 종류",
    "venue.map_url": "지도 주소", "audience.description": "대상", "audience.capacity": "인원",
    "audience.external": "외부 참석", "organizer.department": "주관 부서", "organizer.co_hosts": "공동 주관",
    "budget_source": "재원", "notes": "메모", "note": "메모",
    # 프로그램·예산 행
    "topic": "발표 주제", "owner": "담당", "affiliation": "소속", "section": "구분",
    "name": "항목", "category": "비목", "unit_price": "단가", "quantity": "수량", "unit": "단위",
    "basis": "산출 근거", "rationale": "이유",
    # 검토·요약·분석
    "summary": "요약", "comment": "의견", "feedback": "의견", "message": "알림", "severity": "중요도",
    "target": "대상", "score": "점수", "approved": "통과",
    "doc_type": "문서 종류",
}
# 표 안의 칸은 표에 맞는 이름으로
ROW_LABELS: dict[tuple[str, str], str] = {
    ("program", "title"): "프로그램", ("budget_extra", "name"): "예산 항목", ("items", "name"): "예산 항목",
    ("needs_decision", "message"): "정해야 할 것", ("needs_decision", "field"): "정해야 할 것",
}
# 줄로 보이지 않는 칸(근거·출처·코드값)
HIDE = {"source", "evidence", "confidence", "method", "field", "row", "id", "doc_types", "start", "end"}
# 바깥 칸 안의 '값' 자리
VALUE_KEYS = {"value"}
_CODE = re.compile(r"^(s\d+|high|medium|low|ai|rule|prior|null|true|false)$", re.I)
_PAIR = re.compile(r'"([A-Za-z_][\w.]*)"\s*:\s*(\{|\[|"((?:[^"\\]|\\.)*)"|-?\d+(?:\.\d+)?|true|false|null)')
_MAX_VALUE = 80
_SEVERITY = {"high": "높음", "medium": "보통", "low": "낮음", "error": "오류", "warning": "주의", "info": "참고"}


def looks_json(text: str) -> bool:
    s = text.lstrip()
    return s[:1] in ("{", "[", "`")


def _show(v: str) -> str:
    v = " ".join(v.split())
    return v if len(v) <= _MAX_VALUE else v[:_MAX_VALUE] + "…"


class JsonDigest:
    """text 델타를 받아 요약 줄을 writer에 쓴다."""

    def __init__(self, w: ConsoleWriter) -> None:
        self.w = w
        self.buf = ""
        self.pos = 0
        self.parent: str | None = None
        self.list_key: str | None = None
        self.count = 0
        self.seen: set[tuple[str, str]] = set()
        self._announced = False

    def text(self, delta: str) -> None:
        if not delta:
            return
        self.buf += delta
        if not self._announced:
            self._announced = True
            self.w.line("AI가 찾은 내용을 정리하고 있습니다:")
        for m in _PAIR.finditer(self.buf, self.pos):
            # 문자열 값이 아직 덜 왔으면(닫는 따옴표 전) 다음 델타에서 다시 본다
            self.pos = m.end()
            key, raw, sval = m.group(1), m.group(2), m.group(3)
            if raw == "[":
                self.list_key, self.parent = key, None
                continue
            if raw == "{":
                self.parent = key
                if key in LABELS:          # 행사 칸이 다시 시작되면 표(프로그램·예산) 안이 아니다
                    self.list_key = None
                continue
            name = self.parent if key in VALUE_KEYS and self.parent else key
            if key in HIDE or name in HIDE:
                continue
            label = ROW_LABELS.get((self.list_key or "", name)) or LABELS.get(name)
            if label is None:
                continue
            if sval is not None:
                try:
                    val = json.loads(f'"{sval}"')
                except ValueError:
                    val = sval
            else:
                val = raw
            if val in ("null", "") or _CODE.match(str(val)) and name not in ("approved", "severity"):
                continue
            if name == "severity":
                val = _SEVERITY.get(str(val).lower(), val)
            if name == "approved":
                val = "예" if raw == "true" else "아니오"
            pair = (label, str(val))
            if pair in self.seen:
                continue
            self.seen.add(pair)
            self.count += 1
            self.w.line(f"· {label}: {_show(str(val))}")
        # 글자 수 같은 진행 줄은 따로 찍지 않는다(요약 줄 사이에 끼어 어지럽다) — 경과 시간은 위 진행 줄에 보인다

    def end(self) -> None:
        if self._announced:
            self.w.line(f"정리를 마쳤습니다 — 찾은 내용 {self.count}개")


class DigestWriter:
    """writer를 감싸 text 델타만 요약으로 바꾼다(나머지는 그대로 넘긴다).

    force=True(JSON으로 답하라고 한 요청)면 처음부터 요약, 아니면 글이 JSON처럼 시작할 때만 요약한다.
    """

    def __init__(self, w: ConsoleWriter, *, force: bool) -> None:
        self._w = w
        self._force = force
        self._mode: bool | None = True if force else None
        self._pending = ""
        self._digest = JsonDigest(w)

    def __getattr__(self, name: str):
        return getattr(self._w, name)

    def text(self, delta: str) -> None:
        if self._mode is None:
            self._pending += delta
            if not self._pending.strip():
                return
            self._mode = looks_json(self._pending)
            delta, self._pending = self._pending, ""
        if self._mode:
            self._digest.text(delta)
        else:
            self._w.text(delta)

    def end(self) -> None:
        if self._mode is None and self._pending:
            self._w.text(self._pending)
            self._pending = ""
        if self._mode:
            self._digest.end()
        else:
            self._w.end()
