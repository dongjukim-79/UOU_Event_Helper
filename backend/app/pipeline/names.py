"""가림 이름 전달과 이름 후보 확인(docs/stage2-design.md 2-3 '개인정보').

- 가림 사전(router.generate의 names): program.owner, organizer.co_hosts, 내빈·사회자 이름(private/names.json),
  행사별 가림 사전(names.json의 mask), 3단계 참석자 명단(private/roster/roster.json)의 성명·영문 성명.
  프로필 이름은 라우터가 더한다. 전화·이메일·차량번호는 형태로 가린다.
- 이름 후보: 외부 공급자로 보내기 전에 지침에 들어갈 수 있는 글(묶음 추가 지침·골격, 이번 요청 추가 지침, 문서별
  입력의 문자열, 행사 기본정보의 문자열 칸 전부 — 목적·개요·참석 대상·장소·주관 부서·진행 순서·예산 항목·메모)에서
  '한글 2~4자 + 직위' 꼴을 찾아 화면에서 확인받는다(가림 사전에 넣기 / 그대로 보내기). 직위만 담는 칸(position)은 뺀다.
  가림 사전에 이미 있는 이름은 가려지므로 후보에서 뺀다. 온프레미스 공급자는 가리지 않는다(router).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from app.contracts import PrivateNames, RosterFile, Settings
from app.events.schema import Event
from app.llm.masking import name_pattern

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
# 직위만 담는 칸 — '연구처장'처럼 직위 한 단어라 이름 후보로 보지 않는다
_TITLE_FIELDS = ("position",)
_CAND_RE = re.compile(r"(?<![가-힣])([가-힣]{2,4})\s?(" + "|".join(TITLES) + r")")
EXCERPT = 40


class NameCandidate(BaseModel):
    name: str                  # 후보 이름
    title: str                 # 뒤에 붙은 직위
    source: str                # 어디서 찾았는지(화면 문구)
    excerpt: str = ""          # 앞뒤 글


def mask_names(event: Event, names: PrivateNames, roster: RosterFile | None = None) -> list[str]:
    """router.generate(names=…)에 넘길 가림 사전. 빈 값·중복은 뺀다.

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


def _strings(v: Any, path: str = "") -> Iterable[tuple[str, str]]:
    if isinstance(v, str):
        yield path, v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from _strings(x, f"{path}.{k}" if path else str(k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from _strings(x, f"{path}[{i}]")
    elif isinstance(v, BaseModel):
        yield from _strings(v.model_dump(mode="json"), path)


def find_candidates(texts: Iterable[tuple[str, str]], known: Iterable[str] = ()) -> list[NameCandidate]:
    """(출처, 글) 목록에서 이름 후보. known(가림 사전·프로필 이름)에 있는 이름은 뺀다."""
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


def free_texts(event: Event, *, module_id: str, inputs: Any, related: dict[str, Any] | None = None,
               bundle_guide: str = "", skeleton: str | None = None,
               extra_instruction: str = "") -> list[tuple[str, str]]:
    """이름 후보를 찾을 자유 입력란."""
    out: list[tuple[str, str]] = []
    if extra_instruction:
        out.append(("이번 요청 추가 지침", extra_instruction))
    if bundle_guide:
        out.append(("양식 묶음 추가 지침", bundle_guide))
    if skeleton:
        out.append(("양식 묶음 골격", skeleton))
    for path, s in _strings(inputs):
        if not path.endswith(_TITLE_FIELDS):
            out.append((f"문서별 입력({path})", s))
    for mid, inp in (related or {}).items():
        for path, s in _strings(inp):
            if not path.endswith(_TITLE_FIELDS):
                out.append((f"{mid} 문서별 입력({path})", s))
    out += event_texts(event)
    return out


# 기본정보에서 이름 후보를 찾지 않는 칸(식별자·날짜·선택지·주소). 나머지 문자열 칸은 모두 지침 조립에 들어갈 수 있다
_EVENT_SKIP = {"id", "schema_version", "revision", "kind", "starts_at", "ends_at", "created_at", "updated_at",
               "template_bundle", "modules"}
_EVENT_SKIP_LEAF = {"start", "end", "kind", "map_url", "unit"}
_EVENT_LABELS = {
    "title": "행사명", "purpose": "행사 목적", "summary": "행사 개요", "notes": "행사 메모",
    "venue.name": "장소", "audience.description": "참석 대상", "organizer.department": "주관 부서",
    "budget.source": "예산 재원",
}
_PROGRAM_LABELS = {"title": "순서", "topic": "주제", "note": "비고", "affiliation": "소속", "section": "구획",
                   "owner": "담당"}
_BUDGET_LABELS = {"name": "항목", "note": "비고", "category": "비목", "basis": "산출근거"}
_ITEM_RE = re.compile(r"^(program|budget\.items|organizer\.co_hosts)\[(\d+)\](?:\.(\w+))?$")


def event_texts(event: Event) -> list[tuple[str, str]]:
    """행사 기본정보의 문자열 칸 전부(지침 조립 build_values에 들어갈 수 있는 칸). 직위만 담는 칸은 뺀다."""
    data = event.model_dump(mode="json", exclude=_EVENT_SKIP)
    out: list[tuple[str, str]] = []
    for path, s in _strings(data):
        if not s or not s.strip():
            continue
        leaf = path.rsplit(".", 1)[-1]
        if leaf in _EVENT_SKIP_LEAF or path.endswith(_TITLE_FIELDS):
            continue
        out.append((_event_label(path), s))
    return out


def _event_label(path: str) -> str:
    if path in _EVENT_LABELS:
        return _EVENT_LABELS[path]
    m = _ITEM_RE.match(path)
    if m:
        group, idx, leaf = m.group(1), int(m.group(2)) + 1, m.group(3) or ""
        if group == "program":
            return f"진행 순서 {idx} {_PROGRAM_LABELS.get(leaf, leaf)}"
        if group == "budget.items":
            return f"예산 항목 {idx} {_BUDGET_LABELS.get(leaf, leaf)}"
        return f"공동 주최 {idx}"
    return f"기본정보({path})"


def scrub(text: str, values: Iterable[str]) -> str:
    """검사 문구 등을 AI에게 보내기 전에 이름·연락처 값을 지운다(위치만 남긴다).

    가림(Masker)과 같은 정규식(llm.masking.name_pattern)을 써서 본문에 띄어 쓴 한글 이름('가 상 육')도 지운다.
    """
    pat = name_pattern(v for v in values if v and len(v.strip()) >= 2)
    return pat.sub("○○", text) if pat is not None else text


def secret_values(event: Event, names: PrivateNames, settings: Settings,
                  roster: RosterFile | None = None) -> list[str]:
    """AI에게 보내지 않을 값(이름·연락처). roster를 주면 명단 이름도 든다."""
    p = settings.profile
    return mask_names(event, names, roster) + [v for v in (p.name, p.phone, p.email) if v]
