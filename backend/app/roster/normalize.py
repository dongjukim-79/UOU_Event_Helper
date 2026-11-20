"""명단 값 정규화(docs/stage3-design.md 2-4 '정규화').

형태 판정은 검사와 같은 정규식(app.privacy.patterns)을 쓴다. 정규화하지 못한 값은 원형을 남기고
검사(6-1 '명단 형식')가 알린다 — 단, 차량번호 칸에 숫자가 없는 말('없음', '차 없어요')은 빈 값이다.
"""
from __future__ import annotations

import re

from app.privacy import patterns
from app.privacy.patterns import EMAIL_RE, extract_plate

_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-z]")
_WS = re.compile(r"\s+")

MOBILE_DIGITS = re.compile(r"^01[016789]\d{7,8}$")
PHONE_FULL = re.compile(r"^(?:01[016789]-\d{3,4}-\d{4}|02-\d{3,4}-\d{4}|0[3-7]\d-\d{3,4}-\d{4})$")


def text(v) -> str:
    """칸 값 → 앞뒤 공백 없는 문자열. 줄바꿈·연속 공백은 한 칸으로."""
    if v is None:
        return ""
    return _WS.sub(" ", str(v)).strip()


def name(v) -> str:
    """성명. 한글 이름(라틴 문자 없음)은 공백을 모두 없앤다. 영문은 공백 한 칸으로 남긴다(roster-io 1-3)."""
    s = text(v)
    if _HANGUL.search(s) and not _LATIN.search(s):
        return _WS.sub("", s)
    return s


def name_en(v) -> str:
    return text(v)


def is_hangul_name(s: str) -> bool:
    return bool(s) and bool(_HANGUL.search(s)) and not _LATIN.search(s)


def phone_digits(v) -> str:
    """전화 값의 숫자. +82 국제 형식은 0으로, 엑셀이 앞 0을 뗀 10자리 '10…'은 0을 되살린다."""
    s = text(v)
    if not s:
        return ""
    d = re.sub(r"\D", "", s)
    if s.startswith("+82") or (d.startswith("82") and len(d) in (11, 12, 13)):
        rest = d[2:]
        d = rest if rest.startswith("0") else "0" + rest
    if len(d) == 10 and d.startswith("10"):
        d = "0" + d
    elif re.fullmatch(r"2[2-9]\d{6,7}|(?:[3-6][1-5]|70)[2-9]\d{6,7}", d):
        # 숫자 서식 칸이 앞 0을 뗀 지역번호(522590000 → 052-259-0000, 22590000 → 02-259-0000).
        # 국번 첫 숫자가 0·1이면 전화가 아니다(학번 '2026…'과 가른다)
        d = "0" + d
    return d


def phone(v) -> str:
    """전화 → '010-xxxx-xxxx'·'052-xxx-xxxx'·'02-xxxx-xxxx'. 알 수 없는 꼴이면 원형(검사가 알림)."""
    s = text(v)
    if not s:
        return ""
    d = phone_digits(s)
    if MOBILE_DIGITS.match(d):
        return f"{d[:3]}-{d[3:-4]}-{d[-4:]}"
    if re.fullmatch(r"02\d{7,8}", d):
        return f"02-{d[2:-4]}-{d[-4:]}"
    if re.fullmatch(r"0[3-7]\d\d{7,8}", d):
        return f"{d[:3]}-{d[3:-4]}-{d[-4:]}"
    return s


def phone_ok(v: str) -> bool:
    return bool(PHONE_FULL.match(v or ""))


def email(v) -> str:
    return text(v).replace(" ", "").lower()


def email_ok(v: str) -> bool:
    return bool(EMAIL_RE.fullmatch(v or ""))


def car_plate(v) -> str:
    """차량번호 → 'NN가NNNN'(지역명·공백·하이픈 제거). 숫자가 없는 말은 빈 값, 꼴이 틀리면 원형."""
    s = text(v)
    if not s:
        return ""
    p = extract_plate(s)
    if p:
        return p
    if not re.search(r"\d", s):
        return ""   # '없음', '차 없어요', '해당 없음'
    return re.sub(r"\s", "", s)


plate_ok = patterns.plate_ok   # 주차 대상과 같은 판정(app.privacy.patterns)


# ---- 선택지 값 -------------------------------------------------------------------

def _key(v) -> str:
    return re.sub(r"[\s.·()\[\]]", "", text(v)).lower()


_CATEGORY = [
    ("내빈", ("내빈", "귀빈", "vip", "초청")),
    ("발표자", ("발표자", "발표", "연사", "강연자", "강사", "토론자", "좌장", "패널")),
    ("스태프", ("스태프", "staff", "진행요원", "운영요원", "운영진", "진행")),
    ("참석자", ("참석자", "일반", "청중", "참가자", "참석")),
]


def category(v) -> str | None:
    k = _key(v)
    if not k:
        return None
    for value, words in _CATEGORY:
        if any(w in k for w in words):
            return value
    return None


def intro_group(v) -> str | None:
    k = _key(v)
    if not k:
        return None
    if any(w in k for w in ("본교", "학내", "교내", "내부")):
        return "본교"
    if any(w in k for w in ("외부", "학외", "교외", "대외")):
        return "외부"
    if "발표" in k:
        return "발표자"
    if "없음" in k:
        return "없음"
    return None


_NEG_SUB = ("불참", "미참", "아니", "안함", "안합", "않", "못", "거부", "미동의", "비동의", "불가")
_NEG_EXACT = ("n", "x", "no", "false", "0", "×", "✕")
_POS_SUB = ("참석", "참가", "동의", "참여", "가능")
_POS_EXACT = ("y", "o", "yes", "true", "1", "v", "예", "네", "✓", "✔", "○", "◯")


def _yes_no(v) -> bool | None:
    """예·아니오 꼴 응답. 부정 낱말이 먼저 걸린다('동의하지 않습니다' → 아니오, '불참' → 아니오)."""
    k = _key(v)
    if not k:
        return None
    if k in _NEG_EXACT or any(w in k for w in _NEG_SUB):
        return False
    if k in _POS_EXACT or any(w in k for w in _POS_SUB):
        return True
    return None


def attendance(v) -> str:
    yn = _yes_no(v)
    return "미정" if yn is None else ("참석" if yn else "불참")


def consent(v) -> str:
    """동의 문항 응답 → 동의 / 미동의 / 모름. '동의하지 않습니다'처럼 부정이 먼저 걸린다."""
    yn = _yes_no(v)
    return "모름" if yn is None else ("동의" if yn else "미동의")


def precedence(v) -> int | None:
    s = text(v)
    m = re.fullmatch(r"(\d{1,4})(?:\.0+)?", s)
    if not m:
        return None
    n = int(m.group(1))
    return n if n >= 1 else None


def tags(v) -> list[str]:
    s = text(v)
    if not s:
        return []
    return [t.strip() for t in re.split(r"[,;/·]", s) if t.strip()]


def guess_intro_group(cat: str, affiliation: str) -> str:
    """시나리오 소개 그룹 미리 채우기(2-7, 추정 규칙): 발표자 → 발표자, 소속이 '울산대학교'로 시작 → 본교, 아니면 외부."""
    if cat == "발표자":
        return "발표자"
    if (affiliation or "").replace(" ", "").startswith("울산대학교"):
        return "본교"
    return "외부"
