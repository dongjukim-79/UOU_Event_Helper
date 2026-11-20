"""어댑터가 낸 판정 조각(Hit)을 바뀜 항목으로 마무리한다(docs/changes-design.md 3장 `_finish`, 4장 규칙).

- 종류당 한 줄. 한 종류 안에서 조각마다 처방이 갈리면 항목 처방은 전부 푸는(무거운) 것, 일부만 푸는 처방은
  remedies 뒤에 두고 partial에 무엇이 풀리는지 짧게 적는다.
- 모듈이 할 수 없는 처방은 올린다(표 다시 채우기 → 다시 만들기). 올릴 곳이 없으면 그 조각은 처방 없음.
- 정렬: 항목은 무거운 처방 순 → 종류 선언 순(처방 없음은 뒤). remedies는 무거운 순.
"""
from __future__ import annotations

import typing
from dataclasses import dataclass

from app.contracts import ChangeItem, ChangeKind, Changes, Remedy

# 무거운 처방 → 가벼운 처방
# 다시 올리기(참석자 페이지)는 다시 출력 다음 — 한 모듈이 둘을 함께 갖지 않아 순서는 띠 단추 정렬에만 쓴다(11-4)
REMEDY_ORDER: tuple[Remedy, ...] = ("regenerate", "reprint", "republish", "refill", "reexport")
KIND_ORDER: tuple[str, ...] = typing.get_args(ChangeKind)
# 모듈이 못 하는 처방을 올릴 곳(그 처방이 푸는 것을 더 무거운 처방도 푼다)
_LIFT: dict[str, Remedy] = {"refill": "regenerate"}

OLD_DOC_NOTE = "예전에 만든 문서라 표만 채울지 알 수 없어요. 표를 채운 뒤 검사가 옛 값을 짚으면 다시 만드세요"
# 옛 문서에서 표 다시 채우기로 풀릴지 알 수 없는 종류(prose 기록이 근거인 것)
_OLD_DOC_KINDS = {"기본정보", "문서별 입력", "앞선 산출물", "명단"}


@dataclass(frozen=True)
class Hit:
    """판정 조각 하나 — 바뀐 칸·파일·블록 하나."""
    kind: ChangeKind
    name: str                    # 문구 괄호 안 이름(명단·판정 못 함은 완성 문구)
    remedy: Remedy | None        # 이 조각을 푸는 가장 가벼운 처방
    short: str | None = None     # partial 문구에 쓸 이름(없으면 name)
    whole: bool = False          # name이 완성 문구(종류 머리를 붙이지 않음 — 예: '자리배치 바뀜(출력 뒤 배치를 고침)')


def _lift(r: Remedy | None, can: frozenset[str]) -> Remedy | None:
    while r is not None and r not in can:
        r = _LIFT.get(r)
    return r


def _weight(r: Remedy | None) -> int:
    return REMEDY_ORDER.index(r) if r is not None else len(REMEDY_ORDER)


def _join(names: list[str]) -> str:
    return ", ".join(dict.fromkeys(names))


def _text(kind: str, hits: list[Hit]) -> str:
    rest = [h for h in hits if not h.whole]
    parts = ([_kind_text(kind, rest)] if rest else []) + [h.name for h in hits if h.whole]
    return " · ".join(dict.fromkeys(parts))


def _kind_text(kind: str, hits: list[Hit]) -> str:
    names = [h.name for h in hits]
    if kind == "기본정보":
        return f"기본정보 바뀜({_join(names)})"
    if kind == "문서별 입력":
        return "문서별 입력 바뀜" if names == ["이 문서"] else f"문서별 입력 바뀜({_join(names)})"
    if kind == "앞선 산출물":
        return f"앞선 산출물 바뀜({_join(names)})"
    if kind == "양식 묶음":
        return "양식 묶음 바뀜"
    if kind == "고정 블록":
        return f"고정 블록 바뀜({_join(names)})"
    if kind == "내보낸 파일":
        return f"내보낸 파일 오래됨({_join(names)})"
    if kind == "올린 페이지":
        return f"올린 페이지 바뀜({_join(names)})"   # 옛 meta(부분 해시 없음)는 어댑터가 whole로 '올린 페이지 바뀜'
    return " · ".join(dict.fromkeys(names))   # 명단·받는 사람·판정 못 함: 어댑터가 완성 문구를 낸다


def finish(hits: list[Hit], can: frozenset[str], *, old_doc: bool = False,
           people: dict[str, list] | None = None) -> Changes:
    """조각 → Changes. old_doc: prose 기록이 없는 옛 글 문서(두 단추 + 안내)."""
    groups: dict[str, list[tuple[Hit, Remedy | None]]] = {}
    for h in hits:
        groups.setdefault(h.kind, []).append((h, _lift(h.remedy, can)))
    rows: list[tuple[ChangeItem, list[tuple[Hit, Remedy | None]]]] = []
    for kind in KIND_ORDER:
        g = groups.get(kind)
        if not g:
            continue
        given = [r for _, r in g if r is not None]
        remedy = min(given, key=_weight) if given else None
        rows.append((ChangeItem(kind=kind, text=_text(kind, [h for h, _ in g]), remedy=remedy), g))
    rows.sort(key=lambda row: (_weight(row[0].remedy), KIND_ORDER.index(row[0].kind)))

    weak = {r for item, g in rows for _, r in g if r is not None and r != item.remedy}
    remedies = {item.remedy for item, _ in rows if item.remedy is not None} | weak
    partial: dict[Remedy, str] = {}
    for r in sorted(weak, key=_weight):
        names = [h.short or h.name for _, g in rows for h, hr in g if hr == r]
        partial[r] = _join(names) + "만"
    note = None
    if old_doc and "refill" in can and any(item.kind in _OLD_DOC_KINDS and item.remedy == "regenerate"
                                           for item, _ in rows):
        remedies.add("refill")
        note = OLD_DOC_NOTE
    return Changes(items=[item for item, _ in rows], remedies=sorted(remedies, key=_weight), partial=partial,
                   note=note, people=dict(people or {}))
