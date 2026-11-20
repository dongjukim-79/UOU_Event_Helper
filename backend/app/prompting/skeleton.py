"""출력 골격 — 기본 골격 읽기, 양식 묶음 골격 덮어쓰기 검사, 표식 위치(docs/stage2-design.md 2-3, 4-1, 4-3).

결정 19의 예외: 양식 묶음(skeleton/<모듈>.md)은 **절 제목·순서만** 바꿀 수 있다. 그래서 덮어쓰기 골격에는
다음 줄만 둘 수 있다: 제목 줄(`#`), 표식만 있는 줄, 빈 줄, 구획 줄, 기본 골격에 있는 줄(앞뒤 공백 무시)을
글자 그대로 옮긴 줄. 지침 문장을 새로 넣는 길은 막는다. 제목 줄 안에 표식을 두거나, 〔기안 전문〕을 두거나,
코드가 채우는 고정 줄(자리표시자가 든 줄: 붙임·관련·회신·사실 줄 등)을 지우는 것도 막는다.
〔쪽나눔〕은 내보내기 지시 표식이라 표식만 있는 줄로 둘 수 있다(여러 번 가능).

필수 표식은 기본 골격에서 뽑는다. 실제로 쓰일 수 있는 구획 조합마다(예: 세미나 + 기대효과) 따로 견주므로,
덮어쓰기 골격도 같은 구획 키 아래에 표식·고정 줄을 둬야 한다(구획 밖으로 옮기거나 다른 구획에 또 두면 거부).
표 표식(〔표:…〕)은 위에 제목 줄이 있어야 한다 — 표식이 빠졌을 때 코드가 그 제목 바로 아래에 끼워 넣기
때문이다(I 고정 블록 단위).
"""
from __future__ import annotations

import re

from app.blocks.markers import PAGE_BREAK as _BLOCK_PAGE_BREAK
from app.blocks.markers import spec_of as _spec_of

from app.prompting.template import (
    PromptError, check_braces, is_section_line, placeholders, prompt_exists, read_prompt, section_keys, select_sections,
)

MARKER_RE = re.compile(r"〔([^〔〕\n]{1,40})〕")
# 〔쪽나눔〕과 반복 허용 여부는 I 단위의 표식 정의(app.blocks.markers)를 따른다
PAGE_BREAK = _BLOCK_PAGE_BREAK        # 내보내기 지시 표식 — 고정 블록이 아니다
APPROVAL_LEAD = "〔기안 전문〕"     # 계획서 초안 끝의 내부결재 기안 전문 줄(골격 밖, review.split_approval_lead)
TABLE_PREFIX = "표:"
# 대본에서 여러 번 나와도 되는 표식(2-3)
REPEATABLE_PREFIXES = ("내빈:", "소속:", "사회자")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(\S.*)$")
MAX_HEADING_LEN = 80

# AI가 쓰는 문서 중 출력 골격이 있는 모듈(예산표 문서는 전부 코드가 만든다)
SKELETON_MODULES = ("plan", "coop_letter", "venue", "scenario", "press",
                    "report", "report_summary")   # 7단계 결과보고 상세·1장 요약(지침 열쇠)
# 하나만 켜지는 구획 키 머리(조합을 셀 때 '하나 또는 없음'). 결과보고 프로필(profile:기본 …)도 그렇다
EXCLUSIVE_PREFIXES = ("kind:", "profile:")


class SkeletonError(PromptError):
    def __init__(self, module_id: str, problems: list[str]):
        self.module_id = module_id
        self.problems = problems
        super().__init__(f"골격을 쓸 수 없습니다({module_id}): " + " / ".join(problems))


def has_skeleton(module_id: str) -> bool:
    return module_id in SKELETON_MODULES and prompt_exists(f"{module_id}/skeleton.md")


def default_skeleton(module_id: str) -> str:
    """기본 골격 원문(구획 줄 포함). 묶음 화면의 '골격 보기'와 덮어쓰기 견본으로 쓴다."""
    if module_id not in SKELETON_MODULES:
        raise PromptError(f"출력 골격이 없는 문서입니다: {module_id}")
    return read_prompt(f"{module_id}/skeleton.md")


def markers_in(text: str) -> list[str]:
    """글에 나오는 고정 블록 표식(나온 순서, 중복 포함). 〔쪽나눔〕·〔기안 전문〕은 뺀다."""
    out = []
    for m in MARKER_RE.finditer(text):
        full = m.group(0)
        if full in (PAGE_BREAK, APPROVAL_LEAD):
            continue
        out.append(full)
    return out


def is_repeatable(marker: str) -> bool:
    spec = _spec_of(marker.strip("〔〕"))
    return spec.repeatable if spec is not None else marker.strip("〔〕").startswith(REPEATABLE_PREFIXES)


def is_table_marker(marker: str) -> bool:
    return marker.strip("〔〕").startswith(TABLE_PREFIX)


def _uniq(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def required_markers(module_id: str, sections: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """고른 구획에서 기본 골격이 요구하는 표식(중복 없음, 나온 순서)."""
    return _uniq(markers_in(select_sections(default_skeleton(module_id), sections)))


def skeleton_anchors(text: str) -> dict[str, str | None]:
    """표식 → 바로 위(가장 가까운 앞) 제목 줄의 글(# 뺌). 제목이 없으면 None. 첫 등장 기준.

    구획 줄은 이미 골라 낸 글을 넘긴다(select_sections 뒤). I 단위가 빠진 표식을 끼울 자리를 찾을 때 쓴다.
    """
    anchors: dict[str, str | None] = {}
    heading: str | None = None
    for line in text.splitlines():
        h = HEADING_RE.match(line)
        if h:
            heading = h.group(2).strip()
            continue
        for marker in markers_in(line):
            anchors.setdefault(marker, heading)
    return anchors


MAX_SCENARIOS = 1024


def _scenarios(default: str) -> list[frozenset[str]]:
    """견줄 구획 조합 — 실제로 쓰일 수 있는 키 묶음 전부.

    `kind:…` 키는 하나만(또는 없음), `X`와 `no_X`는 둘 중 하나(또는 없음), 나머지 키는 켜고 끔을 모두 섞는다.
    조합이 너무 많으면(MAX_SCENARIOS 넘음) 구획 없음·키 하나씩·모든 키(묶음마다 첫 선택지)로 줄인다.
    """
    keys = sorted(section_keys(default))
    groups: list[list[str | None]] = []
    for prefix in EXCLUSIVE_PREFIXES:
        kinds = [k for k in keys if k.startswith(prefix)]
        if kinds:
            groups.append([None, *kinds])
    rest = [k for k in keys if not k.startswith(EXCLUSIVE_PREFIXES)]
    paired: set[str] = set()
    for k in rest:
        if k in paired:
            continue
        neg = f"no_{k}"
        if neg in rest:
            groups.append([None, k, neg])
            paired.update({k, neg})
        else:
            groups.append([None, k])
            paired.add(k)
    total = 1
    for g in groups:
        total *= len(g)
    if total > MAX_SCENARIOS:
        out = [frozenset()] + [frozenset({k}) for k in keys]
        out.append(frozenset(g[1] for g in groups if len(g) > 1))   # type: ignore[misc]
        return out
    combos: list[frozenset[str]] = [frozenset()]
    for g in groups:
        combos = [c | ({opt} if opt else set()) for c in combos for opt in g]
    return combos


def _marker_only(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not MARKER_RE.sub("", stripped).strip()


def _fixed_lines(text: str) -> list[str]:
    """코드가 값을 채우는 고정 줄(자리표시자가 든 제목 아닌 줄, 앞뒤 공백 무시)."""
    out = []
    for ln in text.splitlines():
        if ln.strip() and not is_section_line(ln) and not HEADING_RE.match(ln) and placeholders(ln):
            out.append(ln.strip())
    return _uniq(out)


def validate_skeleton(module_id: str, text: str) -> list[str]:
    """양식 묶음 골격 덮어쓰기를 검사한다. 문제 목록을 돌려준다(빈 목록이면 저장해도 됨).

    G(양식 묶음) 단위가 등록·저장 때 부른다(문제가 있으면 422로 저장을 막음). 통과한 골격은
    render_skeleton·assemble에서 오류 없이 쓸 수 있어야 한다.
    """
    if module_id not in SKELETON_MODULES:
        return [f"'{module_id}' 문서는 출력 골격을 덮어쓸 수 없습니다"]
    if not text.strip():
        return ["골격이 비어 있습니다"]
    default = default_skeleton(module_id)
    problems: list[str] = []
    seen_problems: set[str] = set()

    def add(p: str, cond: str = "") -> None:
        # 같은 문제는 조건이 달라도 한 번만(처음 걸린 조건으로) 알린다 — 422 메시지가 조합 수만큼 불어나지 않게
        if p not in seen_problems:
            seen_problems.add(p)
            problems.append(p + cond)

    # 0) 자리표시자 형식 — 생성 때 render가 멈추는 '{{' 오타·한글 이름을 저장 때 미리 잡는다
    try:
        check_braces(text, "골격")
    except PromptError as e:
        add(str(e))

    # 1) 줄 종류 — 절 제목·순서만 바꿀 수 있다
    default_lines = {ln.strip() for ln in default.splitlines() if ln.strip() and not is_section_line(ln)}
    default_keys = section_keys(default)
    for no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if is_section_line(line):
            try:
                unknown = section_keys(line) - default_keys
            except PromptError as e:
                add(f"{no}번째 줄: {e}")
                continue
            if unknown:
                add(f"{no}번째 줄: 기본 골격에 없는 구획 키입니다 — {', '.join(sorted(unknown))}")
            continue
        if APPROVAL_LEAD in line:
            add(f"{no}번째 줄: {APPROVAL_LEAD}은(는) 골격에 둘 수 없습니다(지침이 원고 맨 끝에만 쓰게 함)")
            continue
        h = HEADING_RE.match(line)
        if h:
            if len(h.group(2)) > MAX_HEADING_LEN:
                add(f"{no}번째 줄: 제목이 너무 깁니다({MAX_HEADING_LEN}자 이내)")
            if MARKER_RE.search(h.group(2)) and stripped not in default_lines:
                add(f"{no}번째 줄: 제목 줄 안에 표식을 둘 수 없습니다 — 표식은 제목 아래 따로 한 줄로 둡니다")
            continue
        if _marker_only(line) or stripped in default_lines:
            continue
        add(f"{no}번째 줄: 절 제목·순서만 바꿀 수 있습니다 — 기본 골격에 없는 줄 '{stripped[:40]}'")

    # 2) 자리표시자 — 기본 골격에 있는 것만
    extra_ph = set(placeholders(text)) - set(placeholders(default))
    if extra_ph:
        add(f"기본 골격에 없는 자리표시자입니다: {', '.join(sorted(extra_ph))}")

    # 3) 구획 조합마다: 필수 표식·고정 줄이 있고, 그 조합의 기본 골격에 없는 표식·자리표시자가 없고,
    #    중복 표식이 없고, 표 표식 위에 제목이 있는지
    known = set(markers_in(default))
    for sel in _scenarios(default):
        cond = f" (조건: {', '.join(sorted(sel))})" if sel else ""
        want_text = select_sections(default, sel)
        want = _uniq(markers_in(want_text))
        got_text = select_sections(text, sel)
        got = markers_in(got_text)
        for marker in want:
            if marker not in got:
                add(f"필수 표식 {marker}이(가) 빠졌습니다", cond)
        for marker in _uniq(got):
            if marker not in known:
                add(f"기본 골격에 없는 표식입니다: {marker}")
            elif marker not in want:
                add(f"표식 {marker}을(를) 기본 골격과 다른 구획에 두었습니다", cond)
            elif got.count(marker) > 1 and not is_repeatable(marker):
                add(f"표식 {marker}이(가) 두 번 이상 나옵니다", cond)
        got_lines = {ln.strip() for ln in got_text.splitlines()}
        for fixed in _fixed_lines(want_text):
            if fixed not in got_lines:
                add(f"코드가 채우는 고정 줄 '{fixed[:40]}'이(가) 빠졌습니다", cond)
        misplaced = set(placeholders(got_text)) - set(placeholders(want_text))
        if misplaced:
            add(f"자리표시자 {', '.join(sorted(misplaced))}을(를) 기본 골격과 다른 구획에 두었습니다", cond)
        for marker, heading in skeleton_anchors(got_text).items():
            if is_table_marker(marker) and heading is None:
                add(f"표식 {marker} 위에 절 제목이 없습니다", cond)
    return problems


def check_skeleton(module_id: str, text: str) -> None:
    """validate_skeleton에 문제가 있으면 SkeletonError."""
    problems = validate_skeleton(module_id, text)
    if problems:
        raise SkeletonError(module_id, problems)
