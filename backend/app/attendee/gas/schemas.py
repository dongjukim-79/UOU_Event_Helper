"""웹 앱 `op=export` 열 스키마 — 판별 표(docs/stage5-design.md 4-1·6-5, 질문 29).

`export` 응답은 `{ok, schema_version, columns, rows, next_seq}`이다(로컬 app/attendee/webapp.ExportPage, extra 금지).
로컬은 `schema_version`이 여기 있는 판이고 `columns`가 **그 판의 그 종류** 열 목록과 같을 때만 받는다(R15). 옛 판은
지우지 않고 읽기 전용으로 남긴다 — 문항·동의 열을 더하는 판 변경은 새 판 번호를 붙여 아래에 더한다.
(이 표가 원천이다. 로컬 검증 app/attendee/validate.py의 EXPORT_COLUMNS·SURVEY_V1_HEAD/TAIL은 여기서 읽는다.)

값 표현(schema_version 1):
- 모든 칸은 문자열이다(시트 탭은 일반 텍스트 서식 '@'). 웹 앱이 수식 무력화로 붙인 `'`는 떼지 않는다(6-5).
- 참·거짓 칸(`test`·`cancel`·`waitlist`·`consent_*`·`age14`)은 '1'·'0', 해당 없음은 ''.
- `seq`·`wl_no`·`link_v`·`sig_len`은 10진 숫자 문자열.
- `at`은 웹 앱 서버 시각 ISO 8601(UTC, 'Z').
- 신청 `sub_events`는 고른 부대행사 이름의 JSON 배열, `q1..q5`는 고르기(choice)면 선택지 글, 여럿 고르기(multi)면
  JSON 배열, 짧은 글(short)이면 글. `attendance`는 '참석'·'불참', 취소 행은 ''.
- 서명 `access`는 'shared'·'personal'·'kiosk'(contracts.EsignRecord.access), `sig_png`는 data URL(with_sig=false면 열 없음).
- 만족도: 시트에는 `answers` JSON 한 칸으로 두고(문항이 바뀌어도 탭 머리가 그대로), export가 **지금 올라 있는 문항
  순서대로** 가운데 열(`s1`·`t1`…, low_reason 문항 뒤에 `why_<id>`)로 펼친다. 척도는 '1'~'5', 답하지 않은 칸은 ''.
- `dedupe`는 같은 사람 판정 HMAC 앞 16자들(공백으로 구분). 이름 평문 키는 없다.
"""
from __future__ import annotations

import re
from typing import Literal

Kind = Literal["apply", "sign", "survey"]

COLUMNS: dict[int, dict[str, tuple[str, ...]]] = {
    1: {
        "apply": (
            "rid", "seq", "root", "sid", "at", "test", "supersedes", "cancel", "waitlist", "wl_no", "dedupe",
            "name", "affiliation", "position", "phone", "email", "car_plate", "attendance", "sub_events",
            "q1", "q2", "q3", "q4", "q5",
            "consent_collect", "consent_contact", "consent_parking", "consent_abroad", "age14", "consent_version",
        ),
        "sign": (
            "rid", "seq", "root", "sid", "at", "test", "supersedes", "access", "ref", "link_v", "dedupe",
            "name", "affiliation", "position", "sig_png", "sig_len", "consent_abroad", "age14", "consent_version",
        ),
        # 시트 탭 머리. export는 answers 자리에 문항 열을 펼친다(SURVEY_HEAD + 문항 열 + SURVEY_TAIL)
        "survey": ("rid", "seq", "sid", "at", "test", "group", "answers", "consent_version"),
    },
}
SURVEY_HEAD: dict[int, tuple[str, ...]] = {1: ("rid", "seq", "sid", "at", "test", "group")}
SURVEY_TAIL: dict[int, tuple[str, ...]] = {1: ("consent_version",)}
SURVEY_MID_RE = re.compile(r"^(?:s\d{1,2}|t\d{1,2}|why_s\d{1,2})$")

KNOWN_SCHEMAS = frozenset(COLUMNS)
SIG_COLUMN = "sig_png"


def columns(schema_version: int, kind: str, *, with_sig: bool = True) -> tuple[str, ...]:
    """그 판·종류의 시트 탭 열 목록. 모르는 판·종류는 KeyError."""
    cols = COLUMNS[schema_version][kind]
    return cols if with_sig else tuple(c for c in cols if c != SIG_COLUMN)


def survey_export_columns(schema_version: int, question_ids: list[str], low_reason: set[str] | frozenset[str] = frozenset()) -> tuple[str, ...]:
    """만족도 export 열: 머리 + 문항 열(low_reason 문항 뒤 why_<id>) + 꼬리."""
    mid: list[str] = []
    for q in question_ids:
        mid.append(q)
        if q in low_reason:
            mid.append("why_" + q)
    return SURVEY_HEAD[schema_version] + tuple(mid) + SURVEY_TAIL[schema_version]


def matches(schema_version: object, kind: str, cols: object, *, with_sig: bool = True) -> bool:
    """export 응답의 (schema_version, columns)가 아는 판의 그 종류 스키마와 맞는가(만족도는 가운데 열 모양만 본다)."""
    if not isinstance(schema_version, int) or isinstance(schema_version, bool) or schema_version not in COLUMNS:
        return False
    if kind not in COLUMNS[schema_version] or not isinstance(cols, list) or not all(isinstance(c, str) for c in cols):
        return False
    if kind == "survey":
        head, tail = SURVEY_HEAD[schema_version], SURVEY_TAIL[schema_version]
        if len(cols) < len(head) + len(tail) or tuple(cols[:len(head)]) != head or tuple(cols[len(cols) - len(tail):]) != tail:
            return False
        mid = cols[len(head):len(cols) - len(tail)]
        return len(set(mid)) == len(mid) and all(SURVEY_MID_RE.fullmatch(c) for c in mid)
    return tuple(cols) == columns(schema_version, kind, with_sig=with_sig)
