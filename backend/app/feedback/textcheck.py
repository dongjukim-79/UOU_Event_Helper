"""기능 요청 글 검사 공용 조각(docs/stage7-design.md 5-3, S8·S11·S12·S14).

보내기 전 검사(동료 PC)·AI 요약 재검사·이슈 초안/관리자 답 게이트가 같은 정규식을 쓴다 — 한쪽은 막고
다른 쪽은 놓치는 일이 없게 한 곳에 둔다. 전화·메일·주민번호·카드·차량번호 형태는 `app.privacy.patterns`를 그대로 쓴다.

- 학번꼴: 8자리 `19|20` 시작 숫자. **유효한 YYYYMMDD 날짜는 뺀다**(오류 신고에 날짜·파일 이름이 흔하다, 5-3).
- 회차꼴: `제N회 …(세미나|공유회|…)` — 실제 행사명일 가능성.
- 경칭 꼴: '한글 2~4자 + 님·선생님·학생·교수…'. 이름 부분만 '○○○'로 바꿀 수 있게 위치를 돌려준다.
- 가림 기호 꼴: `[이름1]`·`[전화1]`·`[학번]`·`[행사명]`·`[이름?]` 등 — 이슈에 남으면 안 된다(옛 분석 결과·사람이 쓴 글).
  AI 요청 가림은 2026-11-20 D4로 없앴지만 이슈 게이트(AI와 무관)는 이 꼴을 계속 막는다.
- 원문 조각 대조: 공백을 뺀 연속 20자 이상 일치(이슈 게이트·관리자 답 게이트가 같은 함수).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.privacy.name_match import name_pattern
from app.pipeline.names import NOT_NAMES, TITLES
from app.privacy.patterns import PATTERNS

Level = Literal["block", "warn"]
EXCERPT_PAD = 12
FRAGMENT_MIN = 20                # 원문 조각 대조 — 공백 제외 연속 글자 수
REDACT = "○○○"


class Hit(BaseModel):
    """검사에 걸린 곳 하나. excerpt는 앞뒤 몇 글자(이 PC 화면에만 — 로그·파일에 쓰지 않는다)."""
    kind: str
    level: Level
    start: int
    end: int
    excerpt: str = ""
    field: str = "text"
    replace_with: str | None = None     # 경칭 꼴 경고: 확인하면 [start:end]를 이 값으로 바꿔 보낸다


def excerpt(text: str, start: int, end: int, pad: int = EXCERPT_PAD) -> str:
    a, b = max(0, start - pad), min(len(text), end + pad)
    s = text[a:b].replace("\n", " ")
    return ("…" if a > 0 else "") + s + ("…" if b < len(text) else "")


def hit(kind: str, level: Level, text: str, start: int, end: int, *, field: str = "text",
        replace_with: str | None = None) -> Hit:
    return Hit(kind=kind, level=level, start=start, end=end, excerpt=excerpt(text, start, end), field=field,
               replace_with=replace_with)


# ---- 형태 ------------------------------------------------------------------------------------

STUDENT_ID_RE = re.compile(r"(?<![0-9])(?:19|20)[0-9]{6}(?![0-9])")
_EVENT_WORDS = ("세미나", "공유회", "설명회", "워크숍", "워크샵", "포럼", "심포지엄", "학술대회", "경진대회", "대회", "축제",
                "간담회", "특강", "캠프", "박람회", "토론회", "발표회", "교육", "연수", "총회", "행사", "콘퍼런스", "컨퍼런스")
ROUND_EVENT_RE = re.compile(r"제\s?[0-9]{1,3}\s?회\s?[^\n]{0,20}?(?:" + "|".join(_EVENT_WORDS) + ")")
_URL_TLDS = ("com|net|org|kr|io|dev|app|co|me|info|xyz|ly|site|link|example|test|invalid|local|edu|gov|ru|su|cn|jp|uk|de|fr|"
             "to|sh|gg|cc|tv|ws|tk|ml|ga|cf|gq|top|biz|club|online|store|shop|ai|us|in|ir|kp|pw|onion|icu|cyou|"
             "live|world|today|click|space|website|tech|cloud|page|lol|vip|win|bid|loan|work|fun|one|pro|mobi|name|eu|ca|au|nz|ch|"
             "nl|be|se|no|fi|it|es|pl|ua|by|kz|vn|th|ph|id|my|sg|hk|tw|br|ar|mx|za|ng")
URL_RE = re.compile(
    # 스킴이 있는 꼴(javascript:·data: 포함)
    r"(?i)(?:\b(?:https?|hxxps?|ftp|sftp|ssh|file|wss?|git|smb|javascript|vbscript|data|mailto)://?[^\s<>\"']*"
    r"|\b(?:javascript|vbscript|data|mailto):[^\s<>\"']+"
    r"|\bwww\.[^\s<>\"']+"
    # IP 주소(포트·경로 포함)
    r"|(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[0-9]{1,5})?(?:/[^\s<>\"']*)?"
    # 도메인(한글 도메인 포함) + 경로: TLD 목록과 상관없이 'x.y/…'·'x.y:포트/…'는 주소로 본다(파일 이름 'app.py'만으로는 걸지 않는다)
    r"|(?<![\w.-])[^\W_][\w-]{0,62}(?:\.[^\W_][\w-]{0,62})*\.[a-z]{2,24}(?::[0-9]{1,5})?/[^\s<>\"']*"
    # 정해진 TLD로 끝나는 도메인(경로 없어도)
    r"|(?<![\w.-])[^\W_][\w-]{0,62}(?:\.[^\W_][\w-]{0,62})*\.(?:" + _URL_TLDS + r")(?![a-z0-9-])(?::[0-9]{1,5})?)")   # 뒤에 조사가 붙어도(evil.ru에서) 건다
MASK_TOKEN_RE = re.compile(r"\[(?:이름|전화|메일|차량|학번|행사명|주민번호|카드)[0-9]{0,4}\??\]")

# 경칭(긴 것 먼저). 2단계 직위 목록(TITLES)에 학생·님·씨를 더한다
_HONOR_EXTRA = ("선생님", "교수님", "박사님", "팀장님", "과장님", "처장님", "원장님", "실장님", "센터장님", "단장님",
                "학장님", "총장님", "주무관님", "조교님", "강사님", "님", "학생", "씨")
HONORIFICS = tuple(sorted(set(TITLES) | set(_HONOR_EXTRA), key=len, reverse=True))
_PARTICLES = "께가이은는을를의도와과에랑만"
_HONOR_RE = re.compile(r"(?<![가-힣])([가-힣]{2,4})\s?(" + "|".join(map(re.escape, HONORIFICS)) + r")"
                       r"(?=$|[^가-힣]|[" + _PARTICLES + r"])")
# 경칭 앞에 와도 이름이 아닌 말(2단계 NOT_NAMES + 요청 글에 흔한 말)
_NOT_NAMES = set(NOT_NAMES) | {
    "관리자", "담당자", "사용자", "참석자", "신청자", "발표자", "요청자", "작성자", "운영자", "교직원", "참가자", "수강생",
    "대학원", "대학원생", "학부생", "재학생", "졸업생", "신입생", "유학생", "외국인", "참가", "참여", "신청", "대상",
    "일부", "여러", "다른", "어떤", "저희", "직원", "동료", "선배", "후배", "지도", "담임", "전공", "일반", "방문",
    "행사", "명단", "명패", "출석", "수강", "졸업", "재학", "신입", "유학", "강의", "모집", "참석자분", "고객",
}
_HONOR_SET = set(HONORIFICS) | {h.removesuffix("님") for h in HONORIFICS}   # '선생님'의 '선생'+'님'을 이름으로 보지 않게
_ORG_ENDINGS = ("학과", "팀", "처", "본부", "센터", "단", "실", "대학", "학교", "연구소", "학부", "과")


def _valid_ymd(s: str) -> bool:
    try:
        date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        return True
    except ValueError:
        return False


# ---- 정규화 -------------------------------------------------------------------------------------

_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"
_URL_DOTS = "\u3002\uff61\uff0e\u2024\ufe52"     # 전각·반각 마침표 꼴 — 주소 판정에서만 '.'로 본다


def _drop(ch: str) -> bool:
    """보이지 않는 서식 문자(Cf: U+200B~U+200F·U+2060·U+FEFF·방향 바꿈 등)와 제어문자(줄바꿈·탭 빼고)."""
    cat = unicodedata.category(ch)
    return cat == "Cf" or (cat == "Cc" and ch not in "\n\t")


def clean_for_send(text: str) -> str:
    """보낼 글 정규화. 요청함 Code.gs의 cleanText_(NFC + 제어문자·폭 없는 문자·방향 바꿈 문자 지움 + 앞뒤 공백)보다
    넓게(모든 Cf) 지운 뒤 NFC로 합친다 — 검사한 글과 시트에 저장되는 글이 같아야 쪼개 둔 이름·번호가 시트에서 다시
    합쳐지지 않는다(S8). 지운 뒤 NFC이므로 GAS가 다시 정리해도 바뀌지 않는다."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = "".join(ch for ch in t if not _drop(ch))
    return unicodedata.normalize("NFC", t).strip()


def _view(text: str, *, url: bool = False) -> tuple[str, list[int]]:
    """형태 판정용 글과 각 글자의 원래 위치. 보이지 않는 문자를 빼고, 글자마다 NFKC(전각 숫자 → ASCII),
    대시류 → '-', 줄바꿈 아닌 공백류(NBSP·전각 공백·탭) → ' '. url=True면 마침표 꼴도 '.'로 본다."""
    chars: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text or ""):
        if _drop(ch):
            continue
        for c in unicodedata.normalize("NFKC", ch):
            if c in _DASHES:
                c = "-"
            elif c != "\n" and c.isspace():
                c = " "
            elif url and c in _URL_DOTS:
                c = "."
            chars.append(c)
            idx.append(i)
    return "".join(chars), idx


def _mapped(spans: Iterable[tuple[int, int]], idx: list[int]) -> list[tuple[int, int]]:
    return [(idx[s], idx[e - 1] + 1) for s, e in spans if e > s]


def invisible_spans(text: str) -> list[tuple[int, int]]:
    """보이지 않는 서식 문자·제어문자 위치(이슈 초안·AI 요약 게이트 — 원문 조각을 숨겨 내보내지 못하게)."""
    return [(i, i + 1) for i, ch in enumerate(text or "") if _drop(ch)]


def student_id_spans(text: str) -> list[tuple[int, int]]:
    v, idx = _view(text)
    return _mapped((m.span() for m in STUDENT_ID_RE.finditer(v) if not _valid_ymd(m.group(0))), idx)


def round_event_spans(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in ROUND_EVENT_RE.finditer(text or "")]


def url_spans(text: str) -> list[tuple[int, int]]:
    v, idx = _view(text, url=True)
    return _mapped((m.span() for m in URL_RE.finditer(v)), idx)


def mask_token_spans(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in MASK_TOKEN_RE.finditer(text or "")]


def honorific_name_spans(text: str) -> list[tuple[int, int]]:
    """'이름 + 경칭' 꼴의 **이름 부분** 위치. 경칭 자체는 남긴다(○○○ 님)."""
    out = []
    for m in _HONOR_RE.finditer(text or ""):
        name = m.group(1)
        if name in _NOT_NAMES or name == REDACT or name in _HONOR_SET:
            continue
        if len(name) >= 3 and name.endswith(_ORG_ENDINGS):
            continue
        out.append(m.span(1))
    return out


def shape_spans(text: str) -> list[tuple[str, int, int]]:
    """`privacy.patterns` 형태(주민번호·카드·메일·전화·차량)의 (종류, 시작, 끝). 겹치면 앞의 것만."""
    found: list[tuple[str, int, int]] = []
    taken: list[tuple[int, int]] = []
    v, idx = _view(text)          # 전각 숫자·NBSP·en dash·보이지 않는 문자로 피하지 못하게(위치는 원래 글 기준)
    for kind, rx in PATTERNS:
        for m in rx.finditer(v):
            if m.end() <= m.start():
                continue
            s, e = idx[m.start()], idx[m.end() - 1] + 1
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            found.append((kind, s, e))
    return sorted(found, key=lambda x: x[1])


def dict_spans(text: str, words: Iterable[str]) -> list[tuple[int, int]]:
    """이름 사전 일치(명단 지우기와 같은 규칙 — 한글 이름은 글자 사이 공백 하나까지 같은 이름)."""
    rx = name_pattern(words)
    if rx is None or not text:
        return []
    v, idx = _view(text)
    return _mapped((m.span() for m in rx.finditer(v)), idx)


def _wordch(ch: str) -> bool:
    return bool(ch) and ch.isascii() and (ch.isalnum() or ch in "_-")


def literal_spans(text: str, words: Iterable[str], *, min_len: int = 2) -> list[tuple[int, int]]:
    """그대로 일치(라벨·주소·행사명). 영문은 대소문자 무시, 앞뒤가 영숫자·'_'·'-'가 아니어야 한다."""
    out = []
    low = (text or "").lower()
    for w in {w.strip() for w in words if w and len(w.strip()) >= min_len}:
        wl = w.lower()
        start = 0
        while True:
            i = low.find(wl, start)
            if i < 0:
                break
            j = i + len(wl)
            before = low[i - 1] if i > 0 else ""
            after = low[j] if j < len(low) else ""
            if not _wordch(before) and not _wordch(after):
                out.append((i, j))
            start = i + 1
    return sorted(out)


# ---- 원문 조각 대조 ---------------------------------------------------------------------------

def _squeeze(text: str) -> tuple[str, list[int]]:
    """공백·보이지 않는 서식 문자(Cf)를 뺀 글(NFKC)과 각 글자의 원래 위치(U+200B·U+2060을 끼워 피하지 못하게)."""
    chars: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text or ""):
        if ch.isspace() or _drop(ch):
            continue
        for c in unicodedata.normalize("NFKC", ch):
            if not c.isspace() and not _drop(c):
                chars.append(c)
                idx.append(i)
    return "".join(chars), idx


def fragment_spans(text: str, originals: Iterable[str], n: int = FRAGMENT_MIN) -> list[tuple[int, int]]:
    """text 안에서 원문들과 공백 제외 연속 n자 이상 같은 구간(원래 위치). 이슈 게이트·관리자 답 게이트가 같이 쓴다."""
    s, idx = _squeeze(text)
    if len(s) < n:
        return []
    grams: set[str] = set()
    for o in originals:
        os_, _ = _squeeze(o)
        for i in range(len(os_) - n + 1):
            grams.add(os_[i:i + n])
    if not grams:
        return []
    out: list[tuple[int, int]] = []
    i = 0
    while i <= len(s) - n:
        if s[i:i + n] in grams:
            j = i + n
            while j < len(s) and s[j - n + 1:j + 1] in grams:
                j += 1
            out.append((idx[i], idx[j - 1] + 1))
            i = j
        else:
            i += 1
    return out


def apply_replacements(text: str, hits: Iterable[Hit]) -> str:
    """replace_with가 있는 걸린 곳을 뒤에서부터 바꾼다(겹치면 앞의 것만)."""
    spans = sorted({(h.start, h.end, h.replace_with) for h in hits if h.replace_with is not None}, reverse=True)
    out = text
    last = len(text) + 1
    for s, e, rep in spans:
        if e > last:
            continue
        out = out[:s] + rep + out[e:]
        last = s
    return out
