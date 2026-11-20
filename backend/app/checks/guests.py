"""시나리오 내빈 표식 검사(종단 확인 2026-11-16) — 표식이 남은 원고에서만 돈다.

검사용 사본·저장 검사(check_module_document)는 블록을 끼운 뒤라 〔내빈:n〕이 이름으로 바뀌어 있어
어느 내빈인지 알 수 없다. 그래서 이 검사는 **표식 원고**(AI가 쓴 글) 또는 **경계 주석이 있는 최종 원고**
(<!-- block:내빈:n sha=… -->…<!-- /block -->)를 받는다. 이름은 private에 있으므로 보지 않고,
표식 번호와 문서별 입력(ScenarioInputs.guests)의 역할만으로 판단한다. 알림 문구에도 이름을 넣지 않는다.

- 역할(인사말씀·축사)이 있는 내빈의 표식이 그 역할 멘트 근처(같은 표 행, 표 밖이면 앞뒤 한 줄)에
  없으면 '주의'. 표식이 아예 없으면 그것도 '주의'.
- '〔내빈:n〕께서'처럼 표식 뒤 '님'이 빠진 높임은 '주의'.
- 표식 바로 앞 낱말이 기관 이름처럼 보이면(…대학교·…시청·…재단·…센터 등) '주의'(질문 6). 표식이 소속을 이미
  담아 소속이 두 번 나오고, 외부 공급자에는 소속을 보내지 않으므로(〔소속:n〕 표식) AI가 지어낸 값일 수 있다.
  남은 〔소속:n〕(끼움 실패)·번호 없는 〔소속〕은 고정 블록 검사(blocks.fill.check_blocks)가 '오류'로 잡는다.
  내빈 입력의 직위와 같은 낱말('책임연구원')은 소속으로 보지 않는다.
- 〔소속:n〕 바로 뒤 같은 말마디의 같은 번호 〔내빈:n〕(소속 두 번)은 '주의'.

호출: marker_findings(module_id, raw_markdown, inputs). 다른 모듈은 빈 목록.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

from pydantic import BaseModel

from app.contracts import Finding, ScenarioInputs

# 표식 원고의 〔내빈:n〕, 또는 최종 원고의 경계 주석 여는 줄(그 뒤 이름은 닫는 주석까지)
_GUEST_REF = re.compile(
    r"〔내빈:(?P<a>\d+)〕"
    r"|<!-- block:내빈:(?P<b>\d+) sha=[0-9a-f]+ -->.*?<!-- /block -->"
)

# 역할 → 멘트·순서 칸에서 그 역할로 볼 낱말
ROLE_WORDS: dict[str, tuple[str, ...]] = {
    "인사말씀": ("인사말씀", "인사 말씀", "인사말", "환영사", "환영 인사"),
    "축사": ("축사",),
}

_HONORIFIC_MISSING = re.compile(r"\s*께서")

# 기관 이름으로 볼 끝말(질문 6). 한 글자 끝말(…과·…부·…원·…시)은 '총장님과'·'일부'처럼 거짓 양성이 많아 뺀다
_ORG_SUFFIXES = (
    "대학교", "대학원", "대학", "학교", "학과", "학부", "교육청", "시청", "도청", "구청", "군청", "광역시", "특별시",
    "위원회", "의회", "공단", "공사", "재단", "협회", "학회", "연구소", "연구원", "진흥원", "개발원", "사업단",
    "센터", "본부", "기관", "병원", "은행", "그룹", "법인", "기업", "주식회사", "㈜",
)
# 끝말이 기관 같아도 직위로 쓰는 말('…연구원'). 내빈 입력의 직위와 같은 낱말도 소속으로 보지 않는다(적대적 검토 2026-11-17)
_POSITION_WORDS = frozenset({"연구원", "책임연구원", "선임연구원", "수석연구원", "전임연구원", "주임연구원",
                             "위촉연구원", "박사후연구원", "객원연구원", "초빙연구원"})
_LAST_WORD = re.compile(r"(\S+)\s+$")
# 소속 표식(표식 원고) 또는 소속 블록(최종 원고)
_AFFIL_REF = re.compile(
    r"〔소속:(?P<a>\d+)〕"
    r"|<!-- block:소속:(?P<b>\d+) sha=[0-9a-f]+ -->.*?<!-- /block -->"
)
# 소속 표식과 같은 번호 내빈 표식 사이가 한 말마디로 이어진 것으로 볼 최대 글자 수·끊는 글자
_AFFIL_GAP_MAX = 20
_SENTENCE_BREAK = re.compile(r"[.?!。|\n]")
_WORD_TRIM = "\"'“”‘’(「『[ "


def _no(m: re.Match[str]) -> int:
    return int(m.group("a") or m.group("b"))


def _scenario_inputs(inputs: BaseModel | Mapping | None) -> ScenarioInputs:
    if inputs is None:
        return ScenarioInputs()
    if isinstance(inputs, ScenarioInputs):
        return inputs
    if isinstance(inputs, BaseModel):
        return ScenarioInputs.model_validate(inputs.model_dump())
    return ScenarioInputs.model_validate(dict(inputs))


def _strip_refs(line: str) -> str:
    """역할 낱말을 찾을 때 경계 주석 안 이름(사람 이름에 '축사'가 들어갈 리는 없지만)을 뺀다."""
    return _GUEST_REF.sub(" ", line)


def check_guest_roles(markdown: str, inputs: BaseModel | Mapping | None) -> list[Finding]:
    inp = _scenario_inputs(inputs)
    targets = [g for g in inp.guests if g.role in ROLE_WORDS]
    if not targets:
        return []
    lines = markdown.split("\n")
    refs: dict[int, list[int]] = {}
    for i, line in enumerate(lines):
        for m in _GUEST_REF.finditer(line):
            refs.setdefault(_no(m), []).append(i)
    out: list[Finding] = []
    for g in targets:
        who = f"내빈 {g.no}번" + (f"({g.position})" if g.position else "")
        words = ROLE_WORDS[g.role]
        where = refs.get(g.no, [])
        if not where:
            out.append(Finding(
                level="주의", kind="내빈",
                message=f"{who}의 역할은 '{g.role}'인데 대본에 이 내빈 표식이 없습니다. "
                        f"{g.role} 순서 행을 넣습니다(진행 순서에 없으면 내빈 소개 다음).",
            ))
            continue

        def near(i: int) -> bool:
            if lines[i].lstrip().startswith("|"):
                span = [i]                      # 표 행은 그 행 안에서만 본다
            else:
                span = [j for j in (i - 1, i, i + 1) if 0 <= j < len(lines)]
            return any(w in _strip_refs(lines[j]) for j in span for w in words)

        if not any(near(i) for i in where):
            out.append(Finding(
                level="주의", kind="내빈",
                message=f"{who}의 역할은 '{g.role}'인데 그 표식 가까이에 {g.role} 멘트가 없습니다. "
                        f"\"(표식)님께서 {g.role}을 해 주시겠습니다.\" 행을 둡니다"
                        f"(진행 순서에 없으면 내빈 소개 다음).",
                line=where[0] + 1,
            ))
    return out


def check_guest_honorific(markdown: str) -> list[Finding]:
    """표식 바로 뒤 '께서'(님 빠짐)."""
    out: list[Finding] = []
    for i, line in enumerate(markdown.split("\n")):
        for m in _GUEST_REF.finditer(line):
            if _HONORIFIC_MISSING.match(line, m.end()):
                out.append(Finding(
                    level="주의", kind="내빈",
                    message=f"내빈 {_no(m)}번 표식 뒤에 '님'이 빠졌습니다. '…님께서'로 씁니다.",
                    excerpt=f"〔내빈:{_no(m)}〕께서", line=i + 1,
                ))
    return out


def _org_like(word: str, positions: frozenset[str] = frozenset()) -> bool:
    w = word.strip(_WORD_TRIM)
    if w.endswith("의") and len(w) > 2:
        w = w[:-1]
    if w in _POSITION_WORDS or w in positions:
        return False
    return len(w) >= 2 and w != "본교" and w.endswith(_ORG_SUFFIXES)


def check_affiliation_before_marker(markdown: str, inputs: BaseModel | Mapping | None = None) -> list[Finding]:
    """내빈 표식 바로 앞(띄어 쓴 한 낱말)에 기관 이름처럼 보이는 말 — 소속 겹침이거나 지어낸 소속.
    내빈 입력의 직위와 같은 낱말('책임연구원')은 소속으로 보지 않는다."""
    positions = frozenset(g.position.strip() for g in _scenario_inputs(inputs).guests if g.position.strip())
    out: list[Finding] = []
    for i, line in enumerate(markdown.split("\n")):
        for m in _GUEST_REF.finditer(line):
            w = _LAST_WORD.search(line[: m.start()])
            if not w or not _org_like(w.group(1), positions):
                continue
            out.append(Finding(
                level="주의", kind="내빈",
                message=f"내빈 {_no(m)}번 표식 바로 앞에 소속으로 보이는 말이 있습니다. 표식이 소속·직위·이름을 "
                        "채우므로 앞에 소속을 쓰지 않습니다(소속이 두 번 나오거나, 소속을 받지 않은 AI가 지어낸 값일 수 "
                        "있습니다).",
                excerpt=w.group(1).strip(_WORD_TRIM)[:40], line=i + 1,
            ))
    return out


def check_affiliation_then_guest(markdown: str) -> list[Finding]:
    """〔소속:n〕 뒤 같은 말마디에 같은 번호 〔내빈:n〕 — 내빈 표식이 소속을 이미 담아 소속이 두 번 나온다.
    생성 직후 '〔소속:n〕 (직위|의) 〔내빈:n〕'은 줄이지만(pipeline.generate.fold_affiliation_markers), 사이에 말이 더
    끼면('〔소속:1〕에서 오신 〔내빈:1〕님') 줄이지 못한다(적대적 검토 2026-11-17)."""
    out: list[Finding] = []
    for i, line in enumerate(markdown.split("\n")):
        for a in _AFFIL_REF.finditer(line):
            no = int(a.group("a") or a.group("b"))
            for g in _GUEST_REF.finditer(line, a.end()):
                gap = line[a.end(): g.start()]
                if len(gap) > _AFFIL_GAP_MAX or _SENTENCE_BREAK.search(gap):
                    break
                if _no(g) == no:
                    out.append(Finding(
                        level="주의", kind="내빈",
                        message=f"내빈 {no}번의 소속 표식 바로 뒤에 같은 내빈 표식이 있어 소속이 두 번 나옵니다. "
                                "내빈 표식이 소속·직위·이름을 채우므로 소속 표식을 지웁니다.",
                        line=i + 1,
                    ))
                    break
    return out


def marker_findings(module_id: str, markdown: str, inputs: BaseModel | Mapping | None = None) -> list[Finding]:
    """표식이 남은 원고(또는 경계 주석이 있는 최종 원고)에서만 할 수 있는 검사. 해당 없는 모듈은 빈 목록."""
    if module_id != "scenario":
        return []
    return (check_guest_roles(markdown, inputs) + check_guest_honorific(markdown)
            + check_affiliation_before_marker(markdown, inputs) + check_affiliation_then_guest(markdown))
