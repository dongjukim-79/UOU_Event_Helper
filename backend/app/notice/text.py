"""안내 문안 읽기·채우기 — 문서에서 대상군·채널별 구획을 찾아 공통 문안과 받는 사람별 문안을 만든다.

문서(outputs/notice/document.md)는 2단계 문서 기계가 저장한 그대로다(경계 주석 포함, 사용자가 고쳤을 수 있다).
구획 제목은 app.notice.prompt.heading 꼴('## 문자 — 일반 참석자')이다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.blocks.fill import strip_boundaries
from app.contracts import NoticeAudience, NoticeInputs
from app.notice.prompt import MAIL, RECIPIENT, SEAT, SMS, audience_label

SECTION_RE = re.compile(r"^\s{0,3}##\s*(문자|메일)\s*[—–\-:]\s*(.+?)\s*$")
_ANY_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_SUBJECT_RE = re.compile(r"^\s*제목\s*[:：]\s*(.*)$")
_LEFT_RE = re.compile(r"〔[^〔〕\n]{1,20}〕")
SEAT_MISSING = "[확인 필요: 좌석]"

# 통신사 단문·장문 기준(추정: 일반 관례). 한글 등 ASCII 밖 글자는 2바이트로 센다
SMS_SHORT_BYTES = 90
SMS_LONG_BYTES = 2000


@dataclass
class MessageSection:
    channel: str            # '문자' | '메일'
    label: str              # 제목의 대상군 이름
    line: int               # 제목 줄(1부터, 원고 기준)
    body: str               # 제목 다음 줄부터 다음 제목 전까지(경계 주석 벗김, 앞뒤 빈 줄 없음). 메일은 '제목:' 줄 뺌
    subject: str = ""       # 메일 제목

    @property
    def personalized(self) -> bool:
        """받는 사람별 칸이 있는지(〔받는분〕·〔좌석〕). 있으면 받는 사람별 CSV가 필요하다."""
        return has_fill(self.body) or has_fill(self.subject)

    @property
    def has_seat(self) -> bool:
        return SEAT in self.body


def has_fill(text: str) -> bool:
    return RECIPIENT in text or SEAT in text


def _clean(markdown: str) -> str:
    return strip_boundaries(markdown.replace("\r\n", "\n")).replace("\\.", ".").replace("\\~", "~")


def parse_sections(markdown: str) -> list[MessageSection]:
    """문서의 '## 문자 — …'·'## 메일 — …' 구획. 줄 번호는 원고 기준이다(경계 주석 줄을 지우기 전 번호)."""
    raw_lines = markdown.replace("\r\n", "\n").split("\n")
    starts: list[tuple[int, str, str]] = []
    heads: list[int] = []
    for i, line in enumerate(raw_lines):
        if _ANY_HEADING.match(line):
            heads.append(i)
        m = SECTION_RE.match(line)
        if m:
            starts.append((i, m.group(1), m.group(2)))
    out: list[MessageSection] = []
    for i, channel, label in starts:
        end = next((h for h in heads if h > i), len(raw_lines))
        body = _clean("\n".join(raw_lines[i + 1:end])).strip("\n")
        subject = ""
        if channel == MAIL:
            lines = body.split("\n")
            for j, ln in enumerate(lines):
                if not ln.strip():
                    continue
                m = _SUBJECT_RE.match(ln)
                if m:
                    subject = m.group(1).strip()
                    body = "\n".join(lines[:j] + lines[j + 1:]).strip("\n")
                break
        out.append(MessageSection(channel=channel, label=label.strip(), line=i + 1,
                                  body=_squeeze(body), subject=subject))
    return out


def _squeeze(text: str) -> str:
    """빈 줄이 둘 이상 이어지면 하나로(블록 끼우기가 앞뒤에 빈 줄을 둔다)."""
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")


def find_section(sections: list[MessageSection], audience: NoticeAudience, channel: str) -> MessageSection | None:
    """대상군·채널의 구획. 제목의 대상군 이름(또는 key)이 같은 첫 구획."""
    names = {audience_label(audience), audience.key}
    for s in sections:
        if s.channel == channel and s.label in names:
            return s
    return None


def audience_of(inputs: NoticeInputs, key: str) -> NoticeAudience | None:
    return next((a for a in inputs.audiences if a.key == key), None)


# ---- 채우기 ------------------------------------------------------------------------

def _drop_recipient(text: str) -> str:
    """공통 문안: 〔받는분〕을 지운다('〔받는분〕 안녕하세요.' → '안녕하세요.')."""
    text = re.sub(re.escape(RECIPIENT) + r"[ \t]*,?[ \t]*", "", text)
    return text


def section_text(section: MessageSection) -> str:
    """구획 문안 전체(메일은 '제목:' 줄 포함). 받는 사람별 칸은 그대로 둔다."""
    if section.channel == MAIL and section.subject:
        return f"제목: {section.subject}\n\n{section.body}"
    return section.body


def common_text(section: MessageSection) -> str:
    """단체 발송용 공통 문안(평문). 〔받는분〕은 지운다. 〔좌석〕은 남는다(사람마다 달라 단체 발송 불가)."""
    return _drop_recipient(section_text(section))


def fill_text(text: str, name: str, seat: str) -> str:
    """받는 사람 한 명의 완성 문안. 이름이 없으면 〔받는분〕을 지우고, 좌석이 없으면 '[확인 필요: 좌석]'."""
    if name.strip():
        who = name.strip().replace("\\", "\\\\")
        text = re.sub(re.escape(RECIPIENT) + r",?", f"{who} 님,", text)
    else:
        text = _drop_recipient(text)
    return text.replace(SEAT, seat.strip() or SEAT_MISSING)


def leftover_marks(text: str) -> list[str]:
    """채운 뒤에도 남은 〔…〕 표식(끼움 칸)."""
    return list(dict.fromkeys(m.group(0) for m in _LEFT_RE.finditer(text)))


def sms_bytes(text: str) -> int:
    """문자 바이트 수(통신사 관례: ASCII 1바이트, 그 밖 2바이트). 줄바꿈도 센다."""
    return sum(1 if ord(c) < 128 else 2 for c in text.replace("\r\n", "\n"))


def custom_text(title: str, line: str, contact: str, channel: str) -> str:
    """골라 보내기의 공통 짧은 문안(코드 틀 + 사용자 한 줄, AI 없음)."""
    body = f"[{title} 안내]\n{' '.join(line.split())}\n문의: {contact}"
    if channel == MAIL:
        return f"제목: [{title}] 안내\n\n{body}"
    return body


__all__ = [
    "MessageSection", "SECTION_RE", "SMS", "MAIL", "SMS_SHORT_BYTES", "SMS_LONG_BYTES", "SEAT_MISSING",
    "parse_sections", "find_section", "audience_of", "section_text", "common_text", "fill_text", "leftover_marks",
    "sms_bytes", "has_fill", "custom_text",
]
