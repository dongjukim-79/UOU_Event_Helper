"""안내 문안 'message' 프로필 규칙(docs/stage3-design.md 6-6) — 문서 하나만 보고 알 수 있는 것.

check_module_document가 doc_kind='message' 모듈(안내 문안)에 덧붙여 부른다. 나머지 규칙은 기존 검사 그대로다:
필수 사실(행사명·일시·시각·장소), 날짜 서식(연도 없는 '12. 4.(금)'은 원래 보지 않는다 — 문자에서 연도 생략 허용),
'끝.'·항목 기호는 _MESSAGE 프로필이 끈다, '[확인 필요]' 주의, 남은 고정 블록 표식.

여기서 보는 것:
- 문자 길이: 문자 구획의 공통 문안이 단문 90바이트·장문 2,000바이트를 넘음(받는 사람 칸은 최대 길이로 셈) — 주의
- 끼움 칸: 좌석 줄을 켠 대상군인데 문안에 〔좌석〕이 없음(주의), 받는 사람 칸·고정 블록이 아닌 〔…〕가 남음(오류)

명단을 봐야 하는 규칙(받는 사람 0명 '받는 사람 없음', 좌석 미확정 '끼움 칸')은 문서 검사가 아니라
안내 화면·내보내기(app.notice)가 센다 — 저장된 대조 결과는 명단이 바뀌어도 다시 돌지 않기 때문이다.
알림 문구에 이름·연락처 값을 넣지 않는다.
"""
from __future__ import annotations

from pydantic import BaseModel

from app.contracts import Finding, NoticeInputs

# 〔좌석〕을 셀 때 쓰는 최대 길이(명단 없이 문서만 볼 때). 예: '가열 12번'
SEAT_PLACEHOLDER = "가가가가가"
# 〔받는분〕(문자에는 쓰지 않지만 사용자가 넣었을 때) 최대 길이: '가가가가 님,'
RECIPIENT_PLACEHOLDER = "가가가가 님,"


def _inputs(inputs: dict | BaseModel | None) -> NoticeInputs:
    if isinstance(inputs, NoticeInputs):
        return inputs
    if isinstance(inputs, BaseModel):
        return NoticeInputs.model_validate(inputs.model_dump())
    try:
        return NoticeInputs.model_validate(inputs or {})
    except ValueError:
        return NoticeInputs()


def _sms_finding(label: str, n: int, line: int) -> Finding | None:
    from app.notice.text import SMS_LONG_BYTES, SMS_SHORT_BYTES

    if n > SMS_LONG_BYTES:
        msg = (f"'{label}' 문자가 장문 한도 {SMS_LONG_BYTES:,}바이트를 넘습니다({n:,}바이트). "
               "나눠 보내거나 줄이세요.")
    elif n > SMS_SHORT_BYTES:
        msg = (f"'{label}' 문자가 단문 {SMS_SHORT_BYTES}바이트를 넘어 장문(LMS)으로 보내집니다({n:,}바이트).")
    else:
        return None
    return Finding(level="주의", kind="문자 길이", message=msg, line=line)


def message_findings(markdown: str, inputs: dict | BaseModel | None = None, *,
                     seat_text: str = SEAT_PLACEHOLDER) -> list[Finding]:
    """안내 문안 원고(경계 주석이 있어도 됨)의 프로필 규칙 결과."""
    from app.blocks.markers import spec_of
    from app.notice.prompt import MAIL, RECIPIENT, SEAT, SMS, audience_label
    from app.notice.text import find_section, leftover_marks, parse_sections, sms_bytes

    inp = _inputs(inputs)
    sections = parse_sections(markdown)
    out: list[Finding] = []
    for s in sections:
        if s.channel == SMS:
            text = s.body.replace(SEAT, seat_text).replace(RECIPIENT, RECIPIENT_PLACEHOLDER)
            f = _sms_finding(s.label, sms_bytes(text), s.line)
            if f is not None:
                out.append(f)
        for mark in leftover_marks(s.subject + "\n" + s.body):
            key = mark[1:-1]
            if mark in (RECIPIENT, SEAT) or spec_of(key) is not None:
                continue   # 받는 사람 칸은 내보낼 때 채운다. 고정 블록 표식은 '고정 블록' 검사가 알린다
            out.append(Finding(level="오류", kind="끼움 칸", line=s.line, excerpt=mark,
                               message=f"'{s.label}' {s.channel} 문안에 코드가 채우지 못하는 표식 {mark}이(가) "
                                       "있습니다. 지우거나 글로 바꾸세요."))
    for a in inp.audiences:
        if not a.include_seat:
            continue
        for ch in (SMS, MAIL):
            if ch not in a.channels:
                continue
            s = find_section(sections, a, ch)
            if s is not None and not s.has_seat:
                out.append(Finding(level="주의", kind="끼움 칸", line=s.line,
                                   message=f"'{audience_label(a)}' {ch} 문안에 좌석 칸 {SEAT}이 없습니다. "
                                           "좌석을 안내하려면 '좌석: 〔좌석〕' 줄을 두세요."))
    return out
