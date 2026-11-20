"""회고 저장 검사 S6·S7(docs/stage7-design.md 4장·5-2, 3-2-3·3-2-9).

회고 항목·장소/업체 메모는 private/ 밖(outputs/retro/)에 남고 개인정보 삭제 대상이 아니다 — 다음 행사가 읽어야
하기 때문이다. 그래서 저장할 때(메모·확정 모두) 이름·연락처가 들어가지 못하게 막는다.

| 무엇 | 수준 | 종류 |
|---|---|---|
| 명단·names.json·program.owner·프로필 이름 사전 일치 | 오류(저장 막음) | 이름 |
| 전화·이메일·주민번호·카드번호·차량번호·사업자번호 형태 | 오류(저장 막음) | 개인정보 형태 |
| '성 + 직위·경칭'('김 교수'), '이름 + 직위'('가상일 팀장') 꼴 | 주의(저장은 됨) | 이름 |

붙여 넣은 의견(private/retro/pasted.json)에도 같은 검사를 건다. 메시지에는 걸린 값을 넣지 않는다(화면·로그에 남지 않게).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from app.contracts import Finding
from app.privacy.name_match import name_pattern
from app.pipeline.names import NOT_NAMES, TITLES, find_candidates
from app.privacy.patterns import (
    CAR_RE, CARD_RE, EMAIL_RE, PHONE_AREA_RE, PHONE_BARE_RE, PHONE_INTL_RE, PHONE_MOBILE_RE, RRN_RE,
)

# 사업자등록번호 꼴(3-2-5자리). 영수증 쪽은 체크섬까지 보지만 회고 메모는 꼴만으로 막는다(S7 — 업체 정보 저장 안 함)
BIZ_NO_RE = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{5}(?![\d-])")

# 흔한 한 글자 성(경칭 꼴 '김 교수'·'박 팀장님' 주의용). 주의일 뿐이므로 넓게 둔다
_SURNAMES = ("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방"
             "공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경")
_SURNAME_TITLE_RE = re.compile(
    r"(?<![가-힣])([" + _SURNAMES + r"])\s?(" + "|".join(sorted(TITLES, key=len, reverse=True)) + r")")

_CONTACT = [
    (PHONE_MOBILE_RE, "전화번호"), (PHONE_AREA_RE, "전화번호"), (PHONE_INTL_RE, "전화번호"), (PHONE_BARE_RE, "전화번호"),
    (EMAIL_RE, "이메일"), (RRN_RE, "주민등록번호"), (CARD_RE, "카드번호"), (CAR_RE, "차량번호"), (BIZ_NO_RE, "사업자번호"),
]

ROLE_NOTICE = "사람 이름 대신 역할(사회자·접수 담당)로 적어 주세요."


def norm(text: str) -> str:
    """NFC·줄바꿈 정리. 저장 전에 늘 지난다."""
    return unicodedata.normalize("NFC", (text or "").replace("\r\n", "\n").replace("\r", "\n")).strip()


def text_findings(text: str, names: Iterable[str], where: str) -> list[Finding]:
    """글 하나의 S6·S7 검사. where는 화면 문구('잘된 점 3번째' 등) — 값은 넣지 않는다."""
    t = norm(text)
    if not t:
        return []
    out: list[Finding] = []
    pat = name_pattern(n for n in names if n and len(n.strip()) >= 2)
    if pat is not None and pat.search(t):
        out.append(Finding(level="오류", kind="이름",
                           message=f"{where}에 명단·행사 관련 사람 이름이 있습니다. {ROLE_NOTICE}"))
    seen: set[str] = set()
    for rx, label in _CONTACT:
        if label not in seen and rx.search(t):
            seen.add(label)
            out.append(Finding(level="오류", kind="개인정보 형태",
                               message=f"{where}에 {label} 형태가 있습니다. 지운 뒤 저장하세요."))
    if not any(f.kind == "이름" for f in out):
        honor = bool(_SURNAME_TITLE_RE.search(t)) or bool(
            [c for c in find_candidates([("", t)]) if c.name not in NOT_NAMES])
        if honor:
            out.append(Finding(level="주의", kind="이름",
                               message=f"{where}에 사람 이름처럼 보이는 말(성·이름 + 직위)이 있습니다. {ROLE_NOTICE}"))
    return out


def errors(findings: Iterable[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == "오류"]
