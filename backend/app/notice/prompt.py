"""안내 문안 지침 값 — 대상군별 출력 골격과 '행사 사실' 묶음(docs/stage3-design.md 3-5).

골격은 대상군(NoticeInputs.audiences) 수와 채널(문자·메일)에 따라 달라지므로 파일이 아니라 코드가 만든다
(prompting.assembler.CODE_SKELETON_MODULES). AI에게 가는 것은 행사 사실·대상군 이름·부탁 사항 요점뿐이다.
**명단 값(이름·연락처·좌석)은 넣지 않는다.** 받는 사람 칸은 표식(〔받는분〕·〔좌석〕)으로만 둔다.
"""
from __future__ import annotations

from collections.abc import Sequence

from app.contracts import NoticeAudience, NoticeInputs
from app.events.schema import Event

# 받는 사람별 칸 — 고정 블록이 아니다. 문안에 표식으로 남고, 내보낼 때 사람마다 코드가 채운다(app.notice.text)
RECIPIENT = "〔받는분〕"
SEAT = "〔좌석〕"

# 고정 블록 표식(app.blocks.markers, 모두 repeatable)
FACTS = "〔안내:사실〕"
SEAT_LINE = "〔안내:좌석〕"
PARKING = "〔안내:주차〕"
CONTACT = "〔안내:문의〕"
SENDER = "〔안내:발신〕"

SMS = "문자"
MAIL = "메일"
DOC_SUFFIX = "참석자 안내 문안"


def _plain(text: str) -> str:
    """골격에 넣는 사용자 글(행사명·대상군 이름)에서 표식 괄호·줄바꿈을 지운다(가짜 표식 방지)."""
    return " ".join((text or "").replace("〔", "[").replace("〕", "]").split())


def audience_label(a: NoticeAudience) -> str:
    return _plain(a.label) or _plain(a.key)


def heading(channel: str, a: NoticeAudience) -> str:
    """구획 제목 — 문서를 다시 읽을 때(app.notice.text.parse_sections) 이 꼴로 찾는다."""
    return f"## {channel} — {audience_label(a)}"


def _sms_part(title: str, a: NoticeAudience) -> list[str]:
    lines = [heading(SMS, a), "", f"[{title} 안내]",
             "<인사 1문장>",
             f"<대상 안내 1문장: '{audience_label(a)}'에게 무엇을 안내하는지>",
             FACTS]
    if a.include_seat:
        lines += [f"좌석: {SEAT}", SEAT_LINE]
    if a.include_parking:
        lines.append(PARKING)
    lines += ["<부탁 사항 1~3줄>", f"문의: {CONTACT}"]
    return lines


def _mail_part(title: str, a: NoticeAudience) -> list[str]:
    lines = [heading(MAIL, a), "", f"제목: [{title}] 행사 안내",
             f"{RECIPIENT} 안녕하세요. 울산대학교 {SENDER}입니다.",
             "<본문 도입 1~2문장>",
             FACTS]
    if a.include_seat:
        lines += [f"좌석: {SEAT}", SEAT_LINE]
    if a.include_parking:
        lines.append(PARKING)
    lines += ["<부탁 사항 1~3줄>", "감사합니다.", f"{SENDER} 드림."]
    return lines


def build_skeleton(event: Event, inputs: NoticeInputs) -> str:
    """대상군마다 문자·메일 한 쌍(그 대상군이 켠 채널만). 대상군이 없으면 '일반 참석자' 하나로 둔다."""
    title = _plain(event.title)
    out: list[str] = [f"# {title} {DOC_SUFFIX}"]
    audiences = list(inputs.audiences) or [NoticeAudience(key="general", label="일반 참석자")]
    for a in audiences:
        for ch in (SMS, MAIL):
            if ch not in a.channels:
                continue
            out.append("")
            out += _sms_part(title, a) if ch == SMS else _mail_part(title, a)
    return "\n".join(out)


def _audience_rows(audiences: Sequence[NoticeAudience]) -> list[list[str]]:
    rows = []
    for a in audiences:
        who = ", ".join([*a.categories, *(f"표지 '{t}'" for t in a.tags)]) or "사용자가 고른 사람"
        rows.append([audience_label(a), who, "·".join(a.channels) or "없음",
                     "예" if a.include_seat else "아니오", "예" if a.include_parking else "아니오"])
    return rows


def notice_prompt_values(event: Event, inputs: NoticeInputs | None,
                         base_rows: list[tuple[str, object]]) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """(추가 자리표시자 값, '행사 사실' 묶음). prompting.values.build_values가 부른다."""
    from app.prompting.values import fact_table, md_table   # 늦게 불러 순환 import를 피한다

    inp = inputs if isinstance(inputs, NoticeInputs) else NoticeInputs.model_validate(inputs or {})
    audiences = list(inp.audiences) or [NoticeAudience(key="general", label="일반 참석자")]
    rows = list(base_rows)
    if inp.arrive_by:
        rows.append(("도착 시각", f"{inp.arrive_by}까지"))
    if inp.address.strip():
        rows.append(("주소", _plain(inp.address)))
    if inp.parking_note.strip():
        rows.append(("주차 안내", _plain(inp.parking_note)))
    requests = "\n".join(f"- {_plain(r)}" for r in inp.requests if r.strip()) or "없음"
    blocks = [
        ("행사 기본 사실", fact_table(rows)),
        ("안내 대상군", md_table(("대상군", "누구", "채널", "좌석 줄", "주차 줄"), _audience_rows(audiences))),
        ("부탁 사항 요점", requests),
    ]
    return {"skeleton": build_skeleton(event, inp)}, blocks
