"""행사 이름 사전과 이름 후보 찾기(docs/stage2-design.md 2-3 '개인정보').

2026-11-20 대표 결정 D4로 AI 요청 가림(router.generate의 names)과 생성 전 이름 후보 확인(422 mask_check)은 없앴다.
여기 남은 것은 AI와 무관한 개인정보 장치가 쓰는 도구다:
- 이름 사전(mask_names): program.owner, organizer.co_hosts, 내빈·사회자 이름(private/names.json), 행사별 이름 사전
  (names.json의 mask), 3단계 참석자 명단의 성명·영문 성명. 만족도 확정 검사·회고 검사 등이 쓴다.
- 이름 후보(find_candidates): '한글 2~4자 + 직위' 꼴. 회고 기록 검사가 쓴다.
- scrub·secret_values: 재작성 지시에 넣는 코드 검사 문구에서 이름·연락처 값을 지운다. 가림 목적이 아니라
  품질 장치다 — 이름은 코드가 표식(〔내빈:n〕 등)으로 끼우므로, 지시에 실제 이름이 들어가면 AI가 표식 대신
  이름을 본문에 직접 쓰게 된다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pydantic import BaseModel

from app.contracts import PrivateNames, RosterFile, Settings
from app.events.schema import Event
from app.privacy.name_match import name_pattern

# 직위·호칭(긴 것 먼저). 이름 바로 뒤(공백 0~1칸)에 오면 후보로 본다
TITLES = (
    "부총장", "총장", "부학장", "학장", "부처장", "처장", "부원장", "원장", "센터장", "소장", "단장", "위원장",
    "이사장", "회장", "학과장", "팀장", "실장", "과장", "부장", "차장", "국장", "대리", "주임", "주무관", "사무관",
    "명예교수", "석좌교수", "부교수", "조교수", "겸임교수", "초빙교수", "교수", "강사", "박사", "연구원", "선생님",
    "선생", "조교", "변호사", "대표",
)
# 이름처럼 보여도 이름이 아닌 말(부서·직위 앞에 흔히 오는 말)
NOT_NAMES = {
    "담당", "해당", "소속", "참석", "본교", "우리", "각각", "모든", "전체", "외부", "내부", "학내", "학외", "초청",
    "가상", "신임", "전임", "비전임", "명예", "객원", "책임", "선임", "수석", "담당자", "관계", "주관", "주최",
    # 부서 이름 앞부분('연구처장'·'교무처장'·'학생팀장' 같은 직위 한 단어)
    "연구", "교무", "학생", "기획", "총무", "입학", "산학", "국제", "대외", "정보", "시설", "예산", "재무", "인사",
    "교육", "학술", "홍보", "학사", "대학", "본부", "사무", "행정", "도서", "의료", "평생", "취업", "창업", "생활",
    "복지", "교학", "학부", "학과", "연구소", "사업", "센터", "운영", "지원", "혁신",
}
# 부서·기관 이름의 끝(3자 이상일 때만 본다 — '가상학과 교수'의 '가상학과')
_ORG_ENDINGS = ("학과", "팀", "처", "본부", "센터", "단", "실", "대학", "학교", "연구소")
_CAND_RE = re.compile(r"(?<![가-힣])([가-힣]{2,4})\s?(" + "|".join(TITLES) + r")")
EXCERPT = 40


class NameCandidate(BaseModel):
    name: str                  # 후보 이름
    title: str                 # 뒤에 붙은 직위
    source: str                # 어디서 찾았는지(화면 문구)
    excerpt: str = ""          # 앞뒤 글


def mask_names(event: Event, names: PrivateNames, roster: RosterFile | None = None) -> list[str]:
    """행사 이름 사전. 빈 값·중복은 뺀다.

    roster(3단계 명단)를 주면 성명(한글은 공백 없앤 형)과 영문 성명(원형)을 더한다(stage3-design 2-5).
    호출처는 app.roster.store.read_optional(행사 폴더)로 읽어 넘긴다 — 빠뜨리면 그 경로에는 명단 이름이 안 들어간다.
    """
    out: list[str] = []
    out += [p.owner for p in event.program]
    out += list(event.organizer.co_hosts)
    out += list(names.guests.values())
    out.append(names.mc)
    out += list(names.mask)
    if roster is not None:
        for a in roster.attendees:
            out += [a.name, a.name_en]
    return list(dict.fromkeys(n.strip() for n in out if n and n.strip()))


def find_candidates(texts: Iterable[tuple[str, str]], known: Iterable[str] = ()) -> list[NameCandidate]:
    """(출처, 글) 목록에서 이름 후보. known(이름 사전·프로필 이름)에 있는 이름은 뺀다."""
    known_set = {k.strip() for k in known if k and k.strip()}
    seen: set[str] = set()
    out: list[NameCandidate] = []
    for source, text in texts:
        for m in _CAND_RE.finditer(text or ""):
            name, title = m.group(1), m.group(2)
            if name in NOT_NAMES or name in known_set or any(name.endswith(t) for t in TITLES) \
                    or (len(name) >= 3 and name.endswith(_ORG_ENDINGS)):
                continue
            if name in seen:
                continue
            seen.add(name)
            s, e = max(0, m.start() - EXCERPT // 2), min(len(text), m.end() + EXCERPT // 2)
            out.append(NameCandidate(name=name, title=title, source=source,
                                     excerpt=text[s:e].replace("\n", " ").strip()))
    return out


def scrub(text: str, values: Iterable[str]) -> str:
    """검사 문구 등을 AI에게 보내기 전에 이름·연락처 값을 지운다(위치만 남긴다).

    명단 지우기와 같은 정규식(privacy.name_match.name_pattern)을 써서 띄어 쓴 한글 이름('가 상 육')도 지운다.
    """
    pat = name_pattern(v for v in values if v and len(v.strip()) >= 2)
    return pat.sub("○○", text) if pat is not None else text


def secret_values(event: Event, names: PrivateNames, settings: Settings,
                  roster: RosterFile | None = None) -> list[str]:
    """AI에게 보내지 않을 값(이름·연락처). roster를 주면 명단 이름도 든다."""
    p = settings.profile
    return mask_names(event, names, roster) + [v for v in (p.name, p.phone, p.email) if v]
