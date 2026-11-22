"""2단계 사실·품질·서식 규칙(docs/stage2-design.md 6-1·6-2). 문서를 고치지 않고 항목만 낸다.

facts.check_document가 bundle(양식 묶음 options)을 받았을 때 부른다.
- 항목 기호 계층·순서(주의) — 3-1-26 제12조. 프로필 numbering이 켜졌을 때만
- 금액 한글 병기(누락 주의, 값 다름 오류) — 묶음 money_hangul이 그 모듈에 켜졌을 때만
- 진행 시각 순서(오류), 대본 순서(주의)
- 오전·오후 일치, 외국 문자, 주최·주관 표기, 어림 인원, 상투구, [확인 필요] 개수(주의)
- 남은 고정 블록 표식(오류)
- 말로 쓴 시각이 행사·진행 시각에 없음('근거 없는 시각', 주의), 대본 멘트의 '15시 30분'·'15:30'(주의)
- 말로 쓴 시간 길이('15분 후'·'1시간 동안')가 진행표 시각으로 잰 길이와 다름('시간 길이', 주의 — 시나리오·보도자료)
- 보도자료 시각 표기('오후 2시 10분' 꼴, 주의), 보도자료 금액('보도자료 금액', 주의)
- 계획서·장소 □·ㅇ 항목 줄 길이('항목 줄 길이', 주의), '본교 ○○대학교' 겹침('기관명 겹침', 주의)
- 장소 기한(주의) — 기한 계산은 장소 규칙(venue_rules)이 하므로 venue_deadline_findings로 따로 둔다
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, time

from app.checks.budget import calc_expression
from app.checks.facts import _MONEY, _PEOPLE, _SG, _label, _norm, money_value
from app.checks.format_rules import _Collector, excerpt, find_dates
from app.checks.hangul_num import HANGUL_AMOUNT, parse_hangul_number
from app.contracts import BundleOptions, CheckOptions, Finding
from app.events.schema import Event

# ---- 항목 기호 ------------------------------------------------------------------

GANADA = "가나다라마바사아자차카타파하"
_MARKERS: dict[str, re.Pattern[str]] = {
    "1.": re.compile(r"(\d{1,2})\.(?![\d.,])"),
    "가.": re.compile(rf"([{GANADA}])\.(?=\s)"),
    "1)": re.compile(r"(\d{1,2})\)"),
    "가)": re.compile(rf"([{GANADA}])\)"),
    "(1)": re.compile(r"\((\d{1,2})\)"),
    "(가)": re.compile(rf"\(([{GANADA}])\)"),
    "①": re.compile(r"([①-⑳])"),
    "㉮": re.compile(r"([㉮-㉻])"),
}
_ATTACH_HEAD = re.compile(r"^[\s>*_]*붙\s*임\s*(?:(\d{1,2})\.)?")


def _marker_index(token: str, ch: str) -> int:
    if token in ("1.", "1)", "(1)"):
        return int(ch)
    if token in ("가.", "가)", "(가)"):
        return GANADA.index(ch) + 1
    if token == "①":
        return ord(ch) - ord("①") + 1
    return ord(ch) - ord("㉮") + 1


def _line_marker(line: str, numbering: list[str]) -> tuple[int, str, int] | None:
    """줄 머리의 항목 기호 → (단계, 기호 꼴, 번호). 기호가 아니면 None."""
    s = line.lstrip()
    if not s or s.startswith(("#", "|")):
        return None
    for token in numbering:
        pat = _MARKERS.get(token)
        if pat is None:
            continue
        m = pat.match(s)
        if not m:
            continue
        if token == "1.":
            ds = find_dates(s)
            if ds and ds[0].start == 0:   # '2026. 3. 1.' '3. 18.(목)'는 날짜
                return None
        return numbering.index(token), token, _marker_index(token, m.group(1))
    return None


def check_numbering(lines: list[str], numbering: list[str], col: _Collector) -> None:
    """1.→가.→1)→가)→(1)→(가)→①→㉮. 단계 건너뜀·같은 단계 순서 어긋남은 주의.
    Markdown 제목은 검사에서 빼고 문맥을 새로 시작한다(제목 아래 첫 기호의 단계는 자유)."""
    stack: list[list[int]] = []     # [단계, 마지막 번호]

    def warn(no: int, line: str, msg: str) -> None:
        col.add(("항목 기호", no, 0), Finding(
            level="주의", kind="항목 기호", message=msg, excerpt=excerpt(line), line=no,
        ))

    for no, line in enumerate(lines, start=1):
        s = line.lstrip()
        if s.startswith("#"):
            stack = []
            continue
        am = _ATTACH_HEAD.match(line)
        if am:   # 붙임 목록은 따로 센다
            stack = [[0, int(am.group(1))]] if am.group(1) else []
            continue
        mk = _line_marker(line, numbering)
        if mk is None:
            continue
        level, token, idx = mk
        if not stack or level < stack[0][0]:
            stack = [[level, idx]]
            continue
        top = stack[-1][0]
        if level > top:
            if level != top + 1:
                warn(no, line, f"항목 기호 단계를 건너뛰었습니다: '{numbering[top]}' 다음에는 "
                               f"'{numbering[top + 1]}' 단계가 옵니다('{token}').")
            elif idx != 1:
                warn(no, line, f"'{token}' 단계가 첫 번호로 시작하지 않습니다.")
            stack.append([level, idx])
            continue
        while stack and stack[-1][0] > level:
            stack.pop()
        if stack and stack[-1][0] == level:
            if idx != stack[-1][1] + 1:
                warn(no, line, f"같은 단계 항목 번호가 순서대로가 아닙니다(앞 번호 {stack[-1][1]} 다음 {idx}).")
            stack[-1][1] = idx
        else:   # 문맥에 없던 중간 단계 — 새로 쌓는다
            stack.append([level, idx])


# 줄머리 특수기호 후보. '※'(참고)와 Markdown 목록 '*'·'+'는 기호로 보지 않는다.
_BULLET_CANDIDATES = "□■○●◎◦•▪▫◆◇▶▷►▸★☆→ㅇㆍ·-–—"


def check_bullets(lines: list[str], allowed: list[str], col: _Collector) -> None:
    """줄머리 특수기호가 묶음 bullets_allowed에 없으면 주의(설계 6-1 항목 기호 행)."""
    ok = {a.strip() for a in allowed if a.strip()}
    for no, line in enumerate(lines, start=1):
        s = line.lstrip()
        if not s or s[0] not in _BULLET_CANDIDATES or s[0] in ok:
            continue
        if s[0] in "-–—" and (s.startswith("---") or s.strip("-–— ") == ""):
            continue   # 가로줄·표 구분선
        if s[0] == "ㅇ" and len(s) > 1 and not s[1].isspace():
            continue   # 'ㅇ'으로 시작하는 낱말이 아니라 기호로 쓴 'ㅇ '만
        col.add(("항목 기호", no, 1), Finding(
            level="주의", kind="항목 기호",
            message=f"줄머리 기호 '{s[0]}'는 이 양식 묶음에서 쓰지 않는 기호입니다"
                    f"(허용: {' '.join(sorted(ok)) or '없음'}).",
            excerpt=excerpt(line), line=no,
        ))


# ---- 금액 한글 병기 ---------------------------------------------------------------

def check_money_hangul(lines: list[str], in_tables: bool, col: _Collector) -> None:
    for no, line in enumerate(lines, start=1):
        if line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith("|") and not in_tables:
            continue
        expr = calc_expression(line)
        for m in _MONEY.finditer(line):
            if expr and expr[2][0] <= m.start() < expr[2][1]:
                continue   # 산출근거 곱셈식 안의 단가
            v = money_value(m.group(1))
            if v == 0:
                continue
            h = HANGUL_AMOUNT.match(line, m.end())
            if h is None:
                h = HANGUL_AMOUNT.match(line, m.end() + 1) if line[m.end():m.end() + 1] == " " else None
            if h is None:
                col.add(("금액 한글", no, m.start()), Finding(
                    level="주의", kind="금액 한글",
                    message=f"금액 {v:,}원 뒤에 한글 병기(예: '(금{_hangul(v)}원)')가 없습니다.",
                    excerpt=excerpt(line, m.start(), m.end()), line=no,
                ))
                continue
            hv = parse_hangul_number(h.group(1))
            if hv is not None and hv != v:
                col.add(("금액 한글", no, m.start()), Finding(
                    level="오류", kind="금액 한글",
                    message=f"숫자 {v:,}원과 한글 병기 값 {hv:,}원이 다릅니다.",
                    excerpt=excerpt(line, m.start(), h.end()), line=no,
                ))


_H_DIGITS = "영일이삼사오육칠팔구"


def _hangul(n: int) -> str:
    """예시 문구용 숫자 → 한글('이십팔만'). 일십·일백·일천의 '일'은 뺀다."""
    if n == 0:
        return "영"
    out = ""
    for big_unit, big in ((10**12, "조"), (10**8, "억"), (10**4, "만"), (1, "")):
        part, n = divmod(n, big_unit)
        if not part:
            continue
        s = ""
        for unit, name in ((1000, "천"), (100, "백"), (10, "십"), (1, "")):
            d, part = divmod(part, unit)
            if d:
                s += ("" if d == 1 and name else _H_DIGITS[d]) + name
        out += s + big
    return out


# ---- 진행 시각 순서 ---------------------------------------------------------------

_HHMM = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")


def _time_col(header: list[str]) -> int | None:
    for j, h in enumerate(header):
        n = _norm(h)
        if n.startswith(("시각", "시간")) and "소요" not in n:
            return j
    return None


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _window(event: Event) -> tuple[int, int | None] | None:
    """진행표 시각이 들어가야 할 범위(분). 여러 날 행사는 None(보지 않음)."""
    if event.ends_at and event.ends_at.date() != event.start_date:
        return None
    lo = _minutes(event.starts_at.time())
    hi = _minutes(event.ends_at.time()) if event.ends_at else None
    for p in event.program:
        s = _hhmm_minutes(p.start)
        e = _hhmm_minutes(p.end)
        if s is not None:
            lo = min(lo, s)
        if hi is not None:
            for v in (s, e):
                if v is not None:
                    hi = max(hi, v)
    return lo, hi


def _hhmm_minutes(text: str | None) -> int | None:
    """'HH:MM'을 분으로. 비었거나 읽을 수 없으면 None(그 값은 범위에 넣지 않는다)."""
    if not text:
        return None
    m = _HHMM.search(text)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def check_program_times(lines: list[str], tables: list[dict], event: Event, col: _Collector) -> None:
    win = _window(event)
    for t in tables:
        tc = _time_col(t["header"])
        if tc is None:
            continue
        prev: int | None = None
        for no, cells in t["rows"]:
            if tc >= len(cells):
                continue
            m = _HHMM.search(cells[tc])
            if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
                continue
            v = int(m.group(1)) * 60 + int(m.group(2))
            line = lines[no - 1]
            if prev is not None and v < prev:
                col.add(("시각 순서", no, 0), Finding(
                    level="오류", kind="시각 순서",
                    message=f"진행 시각 {m.group(0)}이(가) 앞 행보다 이릅니다.",
                    excerpt=excerpt(line), line=no,
                ))
            elif win is not None and (v < win[0] or (win[1] is not None and v > win[1])):
                col.add(("시각 순서", no, 0), Finding(
                    level="오류", kind="시각 순서",
                    message=f"진행 시각 {m.group(0)}이(가) 행사 시간 밖입니다.",
                    excerpt=excerpt(line), line=no,
                ))
            prev = v if prev is None else max(prev, v)


def check_script_order(lines: list[str], tables: list[dict], event: Event, col: _Collector) -> None:
    """사회자 대본 표('멘트' 열)의 순서가 진행표(program) 순서와 같은지. 다르면 주의."""
    titles = [_norm(p.title) for p in event.program]
    if len(titles) < 2:
        return
    for t in tables:
        header = [_norm(h) for h in t["header"]]
        if not any("멘트" in h for h in header):
            continue
        oc = next((j for j, h in enumerate(header) if "순서" in h), 0)
        best = -1
        for no, cells in t["rows"]:
            cell = _label(cells[oc]) if oc < len(cells) else ""
            if len(cell) < 2:
                continue
            idx = next((i for i, ti in enumerate(titles)
                        if len(ti) >= 2 and (ti in cell or cell in ti)), None)
            if idx is None:
                continue
            if idx < best:
                col.add(("시각 순서", no, 1), Finding(
                    level="주의", kind="시각 순서",
                    message=f"대본 순서 '{cells[oc].strip()}'가 진행표 순서와 다릅니다.",
                    excerpt=excerpt(lines[no - 1]), line=no,
                ))
            best = max(best, idx)


# ---- 오전·오후 -------------------------------------------------------------------

_AMPM = re.compile(r"(오전|오후)(?:\s*(\d{1,2})\s*(?::\s*\d{2}|시))?")


def _period(t: time) -> str:
    return "오전" if t.hour < 12 else "오후"


def _event_periods(event: Event) -> set[str]:
    if event.ends_at and event.ends_at.date() != event.start_date:
        return {"오전", "오후"}
    ps = {_period(event.starts_at.time())}
    if event.ends_at:
        end = event.ends_at.time()
        ps.add("오후" if end.hour > 12 or (end.hour == 12 and end.minute > 0) else _period(end))
        if ps == {"오전"} and end.hour >= 12:
            ps.add("오후")
    return ps


def check_ampm(lines: list[str], event: Event, col: _Collector) -> None:
    periods = _event_periods(event)
    for no, line in enumerate(lines, start=1):
        if "오전" in line and "오후" in line:
            continue   # '오전·오후' 함께 쓴 줄은 판단하지 않는다
        # 다른 날 이야기(준비 일정 등)인 줄은 행사 시간대와 견주지 않는다
        other_day = any((d.month, d.day) != (event.start_date.month, event.start_date.day)
                        or (d.year is not None and d.year != event.start_date.year)
                        for d in find_dates(line))
        if other_day:
            continue
        for m in _AMPM.finditer(line):
            word, hour = m.group(1), m.group(2)
            if hour is not None and word == "오전" and int(hour) >= 13:
                msg = f"'오전'인데 시각이 {hour}시입니다."
            elif word not in periods:
                span = event.starts_at.strftime("%H:%M")
                if event.ends_at and event.ends_at.date() == event.start_date:
                    span += "~" + event.ends_at.strftime("%H:%M")
                msg = f"행사는 {'·'.join(sorted(periods))}({span})인데 '{word}' 표현이 있습니다."
            else:
                continue
            col.add(("오전·오후", no, m.start()), Finding(
                level="주의", kind="오전·오후", message=msg,
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# ---- 외국 문자 -------------------------------------------------------------------

# 한자·가나·키릴. 가나 범위에서 가운뎃점 '・'(U+30FB)·장음 'ー'(U+30FC)는 뺀다 — '주최・주관'처럼 구분점으로 쓴다
_FOREIGN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30fa\u30fd-\u30ff\u0400-\u04ff]+")
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|'[^']*'|‘[^’]*’|「[^」]*」|『[^』]*』")
FOREIGN_ALLOWED: tuple[str, ...] = ()   # 고유명사 예외(필요하면 추가)


def check_foreign(lines: list[str], col: _Collector, allowed: tuple[str, ...] = FOREIGN_ALLOWED) -> None:
    for no, line in enumerate(lines, start=1):
        masked = _QUOTED.sub(lambda m: " " * len(m.group(0)), line)   # 인용 안은 보지 않는다
        for a in allowed:
            masked = masked.replace(a, " " * len(a))
        m = _FOREIGN.search(masked)
        if m:
            col.add(("외국 문자", no, 0), Finding(
                level="주의", kind="외국 문자",
                message=f"한글 문서에 한자·가나·키릴 문자 '{m.group(0)}'가 섞였습니다.",
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# ---- 주최·주관 -------------------------------------------------------------------

_ORG_LABEL = re.compile(
    r"((?:공동\s*)?(?:주최|주관)(?:\s*[·/ㆍ,]\s*(?:공동\s*)?(?:주최|주관))*)\s*(?:기관)?\s*[:：]\s*(.+)"
)
_ORG_SPLIT = re.compile(r"\s*(?:[,、·ㆍ/]|\s및\s|\s와\s|\s과\s)\s*")
_ORG_END = re.compile(r"\s*(?:[|)]|\s/\s|,\s*(?:공동\s*)?(?:주최|주관|후원))")


def _entities(value: str) -> list[str]:
    value = _ORG_END.split(value)[0]
    out = []
    for e in _ORG_SPLIT.split(value):
        e = re.sub(r"\(.*?\)", "", e).strip(" *_`.")
        e = e.removeprefix("울산대학교").strip()
        if e:
            out.append(e)
    return out


def _org_match(entity: str, name: str) -> bool:
    a, b = _norm(entity), _norm(name)
    return len(a) >= 2 and len(b) >= 2 and (a in b or b in a)


def check_organizer(lines: list[str], tables: list[dict], event: Event, col: _Collector) -> None:
    dept = event.organizer.department.strip()
    co = [c for c in event.organizer.co_hosts if c.strip()]
    if not dept and not co:
        return
    found: list[tuple[int, str, str, str]] = []    # (줄, 원문 줄, 이름표, 값)
    for no, line in enumerate(lines, start=1):
        if line.lstrip().startswith("|"):
            continue
        for m in _ORG_LABEL.finditer(line):
            found.append((no, line, m.group(1), m.group(2)))
    for t in tables:
        for no, cells in t["rows"]:
            for j, c in enumerate(cells[:-1]):
                lab = _label(c)
                if re.fullmatch(r"(?:공동)?(?:주최|주관)(?:[·/ㆍ,](?:공동)?(?:주최|주관))*", lab):
                    found.append((no, lines[no - 1], lab, cells[j + 1]))
    for no, line, label, value in found:
        is_co = "공동" in label
        for ent in _entities(value):
            is_dept = bool(dept) and _org_match(ent, dept)
            is_co_host = any(_org_match(ent, c) for c in co)
            msg = None
            if not is_dept and not is_co_host:
                msg = f"'{label}'의 '{ent}'이(가) 행사 기본정보의 주최·공동주관에 없습니다."
            elif not is_co and is_co_host and not is_dept:
                msg = f"공동주관 기관 '{ent}'을(를) '{label}'(으)로 썼습니다."
            if msg:
                col.add(("주최·주관", no, ent), Finding(
                    level="주의", kind="주최·주관", message=msg, excerpt=excerpt(line), line=no,
                ))


# ---- 어림 인원 -------------------------------------------------------------------

_APPROX = re.compile(
    r"약\s*(\d{1,3}(?:,\d{3})+|\d+)\s*명"
    r"|(\d{1,3}(?:,\d{3})+|\d+)\s*여\s*명"
    r"|(\d{1,3}(?:,\d{3})+|\d+)\s*명\s*(?:내외|안팎|가량|정도)"
)
_PEOPLE_CTX = ("참석", "인원", "정원", "대상", "참가")


def check_approx_people(lines: list[str], event: Event, col: _Collector,
                        extra_people: Iterable[int] = ()) -> set[tuple[int, int]]:
    """'약 N명'·'N여명'·'N명 내외'. 어림말 자체는 허용하고 숫자가 정원(과 7단계 허용 인원)과 다를 때만 주의.
    돌려주는 (줄, 숫자 위치)는 1단계 '인원' 검사가 다시 걸지 않게 한다."""
    from app.checks.facts import people_allowed, people_message

    allowed = people_allowed(event, extra_people)
    spans: set[tuple[int, int]] = set()
    for no, line in enumerate(lines, start=1):
        for m in _APPROX.finditer(line):
            g = next(i for i in (1, 2, 3) if m.group(i))
            spans.add((no, m.start(g)))
            pm = _PEOPLE.match(line, m.start(g))
            if pm:
                spans.add((no, pm.start()))
            if not allowed:
                continue
            around = line[max(0, m.start() - 12):m.end() + 12]
            if not any(k in around for k in _PEOPLE_CTX):
                continue
            n = int(m.group(g).replace(",", ""))
            if n not in allowed:
                col.add(("어림 인원", no, m.start()), Finding(
                    level="주의", kind="어림 인원",
                    message=people_message(n, event, allowed, approx=m.group(0)),
                    excerpt=excerpt(line, m.start(), m.end()), line=no,
                ))
    return spans


# ---- 상투구·확인 필요·고정 블록 ------------------------------------------------------

DEFAULT_BANNED: tuple[str, ...] = (
    "무궁한 발전", "무궁한 번영", "건승을 기원", "건승하시기", "평안하시기", "노고에 감사",
)


def check_phrases(lines: list[str], phrases: list[str] | tuple[str, ...], col: _Collector) -> None:
    targets = [(p, _norm(p)) for p in phrases if _norm(p)]
    for no, line in enumerate(lines, start=1):
        flat = _norm(line)
        for p, pn in targets:
            if pn in flat:
                col.add(("상투구", no, pn), Finding(
                    level="주의", kind="상투구",
                    message=f"상투적 인사말 '{p}'은(는) 빼는 것이 좋습니다.",
                    excerpt=excerpt(line), line=no,
                ))


# 표식 괄호로 쓴 꼴(〔확인 필요: 발표자〕)도 잡는다 — 사용자가 직접 고친 원고에도 남을 수 있다
_CONFIRM = re.compile(r"\[\s*확인\s*필요[^\]\n]*\]|〔\s*확인\s*필요[^〕\n]*〕")


# 코드가 일부러 비워 두는 자리 — 무엇을 보면 되는지 따로 안내한다(prompting/values.py의 기본값)
_CONFIRM_HINTS = {
    "추진 일정": "일정표에 남은 할 일이 없어 이 자리를 비워 두었습니다. 행사 화면의 일정표에서 할 일과 진행 상태를 "
               "확인한 뒤 [다시 만들기]를 누르거나, 원고에 직접 적으세요.",
}


def confirm_message(mark: str) -> str:
    """'[확인 필요: …]' 자리 안내. 누가 넣었는지(AI·앱)는 말하지 않고, 무엇을 할지만 알린다."""
    what = re.sub(r"^[\[〔]\s*확인\s*필요\s*[:：]?\s*|\s*[\]〕]$", "", mark).strip()
    hint = _CONFIRM_HINTS.get(what)
    if hint:
        return f"'{mark}' 자리가 남아 있습니다. {hint}"
    target = f"'{what}' 내용을" if what else "이 자리를"
    return (f"'{mark}' 자리가 남아 있습니다. {target} 확인해 직접 채우거나 그 표시를 지우세요. "
            "그대로 두면 내보낸 파일에도 인쇄됩니다.")


def check_confirm_needed(lines: list[str], col: _Collector) -> None:
    for no, line in enumerate(lines, start=1):
        for m in _CONFIRM.finditer(line):
            col.add(("확인 필요", no, m.start()), Finding(
                level="주의", kind="확인 필요",
                message=confirm_message(m.group(0)),
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# 표식 정의는 I 단위(app.blocks.markers) 하나를 쓴다 — 내보내기(F)의 남은 표식 검사와 같은 기준.
# 〔쪽나눔〕은 내보내기 지시 표식이라 넣지 않는다(2-3). 꼴이 틀린 표식(〔내빈 1〕 등)도 같은 오류로 잡는다.

def check_block_marks(lines: list[str], col: _Collector) -> None:
    from app.blocks.fill import malformed_hint
    from app.blocks.markers import MARKER_RE, PAGE_BREAK_KEY, spec_of

    for no, line in enumerate(lines, start=1):
        for m in MARKER_RE.finditer(line):
            key = m.group(1)
            if key == PAGE_BREAK_KEY:
                continue
            if spec_of(key) is not None:
                msg = f"고정 블록 표식 {m.group(0)}이(가) 채워지지 않고 남았습니다(빠졌거나 중복)."
            else:
                hint = malformed_hint(key)
                if not hint:
                    continue
                msg = f"고정 블록 표식 {m.group(0)}의 꼴이 잘못되었습니다. {hint}."
            col.add(("고정 블록", no, m.start()), Finding(
                level="오류", kind="고정 블록", message=msg,
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# ---- 보도자료 시각 표기 --------------------------------------------------------------
# 보도자료는 '오후 2시 10분' 꼴로 통일한다(종단 확인 2026-11-16: '14시 10분'·'60분간'이 섞였다).
# 보도자료 프로필은 time_scope='none'이라 1단계 24시각제 검사가 돌지 않으므로 여기서 본다.

_CLOCK_WORD = re.compile(r"(?<![\d.:])(\d{1,2})\s*시(?!간|각|대|점|경|즈음)(?:\s*(\d{1,2})\s*분(?!간))?")
# '1시간 10분간'은 '10분간'만 집지 않고 통째로 집는다(종단 확인 2026-11-16 2차).
# '3시간 동안'·'30분 동안'도 같은 길이 표현이다(종단 확인 2026-11-16 3차). 숫자가 없는 '간'·'동안'은 거른다.
# '간' 뒤에 낱말이 이어지면('20분 간격', '10분 간담회') 길이가 아니다
_NOT_DURATION_GAN = r"(?![격담식단략섭판])"
_DURATION_MIN = re.compile(
    r"(?<![\d.:])(?:\d{1,2}\s*시간(?:\s*반)?\s*)?(?:\d{1,3}\s*분\s*)?(?:간" + _NOT_DURATION_GAN + r"|동안)")
_PERIOD_BEFORE = re.compile(r"(오전|오후|낮|밤|새벽|저녁|아침)\s*$")
# '오후 2시부터 3시까지'·'오후 2시~4시 30분'의 뒤 시각 — 앞 시각에 오전·오후가 있으면 그대로 둔다
_RANGE_TAIL = re.compile(r"(?:오전|오후)\s*\d{1,2}\s*시(?:\s*\d{1,2}\s*분)?\s*(?:부터|~|∼|-|–|에서)\s*$")


def press_profile(options: CheckOptions, module_id: str | None) -> bool:
    return module_id == "press" or options.profile.date_style == "press"


def check_press_times(lines: list[str], col: _Collector) -> None:
    """'14시 10분'(24시각제 낱말), 오전·오후 없는 '2시', '14:10', '60분간'은 주의. 표 줄은 보지 않는다."""
    def warn(no: int, line: str, start: int, end: int, msg: str) -> None:
        col.add(("시각 표기", no, start), Finding(
            level="주의", kind="시각 표기", message=msg, excerpt=excerpt(line, start, end), line=no,
        ))

    for no, line in enumerate(lines, start=1):
        if line.lstrip().startswith("|"):
            continue
        for m in _CLOCK_WORD.finditer(line):
            h = int(m.group(1))
            if h > 23:
                continue
            if h >= 13:
                mins = f" {int(m.group(2))}분" if m.group(2) and int(m.group(2)) else ""
                warn(no, line, m.start(), m.end(),
                     f"보도자료 시각은 '오후 {h - 12}시{mins}' 꼴로 씁니다('{m.group(0).strip()}' 대신).")
            elif not (_PERIOD_BEFORE.search(line[max(0, m.start() - 6):m.start()])
                      or _RANGE_TAIL.search(line[max(0, m.start() - 24):m.start()])):
                warn(no, line, m.start(), m.end(),
                     f"보도자료 시각 '{m.group(0).strip()}'에 오전·오후를 붙입니다(예: '오후 2시 10분').")
        for m in _HHMM.finditer(line):
            h, mi = int(m.group(1)), int(m.group(2))
            if h > 23 or mi > 59:
                continue
            word = "오전" if h < 12 else "오후"
            h12 = h if h <= 12 else h - 12
            want = f"{word} {h12 or 12}시" + (f" {mi}분" if mi else "")
            warn(no, line, m.start(), m.end(), f"보도자료 시각은 '{want}' 꼴로 씁니다('{m.group(0)}' 대신).")
        for m in _DURATION_MIN.finditer(line):
            if not any(ch.isdigit() for ch in m.group(0)):
                continue
            warn(no, line, m.start(), m.end(),
                 f"'{m.group(0)}' 대신 '오후 2시부터 3시까지'처럼 시각 범위로 씁니다.")


# ---- 말로 쓴 시각의 근거 ---------------------------------------------------------------
# 종단 확인(2026-11-16 2차): 보도자료가 13:10~15:40 발표를 '오후 1시 10분부터 2시 40분까지'로 썼는데
# 아무 검사도 잡지 못했다. 기사체·대본 멘트처럼 말로 쓴 시각('오후 2시 10분', '3시 반')이
# 행사 시작·끝이나 진행 순서의 시각 어디에도 없으면 주의로 알린다(날짜의 '근거 없는 날짜'와 같은 수준).
# 종류는 '근거 없는 시각'(예전에는 '시각 순서'를 빌려 썼다).

_SPOKEN_CLOCK = re.compile(
    r"(?:(오전|오후|낮|밤|저녁|새벽|아침)\s*)?(?<![\d.:])(\d{1,2})\s*시"
    r"(?!간|각|대|점|경|즈음|작|설|상|행|청|민|험|장|기|도)(?:\s*(\d{1,2})\s*분|\s*(반))?"
)
_AM_WORDS = ("오전", "새벽", "아침")
_PM_WORDS = ("오후", "저녁", "밤")


def _allowed_clock_minutes(event: Event) -> set[int]:
    out = {_minutes(event.starts_at.time())}
    if event.ends_at is not None and event.ends_at.date() == event.start_date:
        out.add(_minutes(event.ends_at.time()))
    for p in event.program:
        for v in (_hhmm_minutes(p.start), _hhmm_minutes(p.end)):
            if v is not None:
                out.add(v)
    return out


def _spoken_candidates(word: str | None, h: int, mins: int) -> set[int]:
    """말로 쓴 시각이 가리킬 수 있는 하루 중 분. 오전·오후가 없으면 두 쪽 다 본다."""
    if word in _AM_WORDS:
        hours = {h % 12}
    elif word in _PM_WORDS:
        hours = {h % 12 + 12}
    elif word == "낮":
        hours = {h, h % 12 + 12}
    else:
        hours = {h} if h > 12 else {h, h % 12 + 12}
    return {hh * 60 + mins for hh in hours if hh <= 23}


def check_spoken_clock(lines: list[str], event: Event, col: _Collector) -> None:
    """말로 쓴 시각이 행사·진행 시각에 없으면 주의. 여러 날 행사, 다른 날 이야기 줄은 보지 않는다."""
    if event.ends_at and event.ends_at.date() != event.start_date:
        return
    allowed = _allowed_clock_minutes(event)
    for no, line in enumerate(lines, start=1):
        if any((d.month, d.day) != (event.start_date.month, event.start_date.day)
               or (d.year is not None and d.year != event.start_date.year)
               for d in find_dates(line)):
            continue
        for m in _SPOKEN_CLOCK.finditer(line):
            h = int(m.group(2))
            mins = 30 if m.group(4) else int(m.group(3) or 0)
            if h > 23 or mins > 59:
                continue
            if _spoken_candidates(m.group(1), h, mins) & allowed:
                continue
            col.add(("근거 없는 시각", no, m.start()), Finding(
                level="주의", kind="근거 없는 시각",
                message=f"'{m.group(0).strip()}'은(는) 행사 시작·끝이나 진행 순서에 없는 시각입니다. "
                        f"진행표 시각과 맞는지 확인합니다.",
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# ---- 대본 멘트 시각 표기 -----------------------------------------------------------------
# 대본 멘트는 '오후 3시 30분'처럼 말로 쓴다(지침 common/style.md). 시나리오 프로필은 time_scope='tables'라
# 대본 표를 보지 않으므로 '15시 30분'·'15:30'이 섞여도 잡지 못했다(종단 확인 2026-11-16 2차).

def check_script_times(lines: list[str], tables: list[dict], col: _Collector) -> None:
    for t in tables:
        header = [_norm(h) for h in t["header"]]
        mc = next((j for j, h in enumerate(header) if "멘트" in h), None)
        if mc is None:
            continue
        for no, cells in t["rows"]:
            if mc >= len(cells):
                continue
            text = cells[mc]
            line = lines[no - 1]
            found: list[tuple[str, str]] = []
            for m in _CLOCK_WORD.finditer(text):
                h = int(m.group(1))
                if 13 <= h <= 23:
                    mins = f" {int(m.group(2))}분" if m.group(2) and int(m.group(2)) else ""
                    found.append((m.group(0).strip(), f"오후 {h - 12}시{mins}"))
            for m in _HHMM.finditer(text):
                h, mi = int(m.group(1)), int(m.group(2))
                if h > 23 or mi > 59:
                    continue
                h12 = h if h <= 12 else h - 12
                found.append((m.group(0), f"{'오전' if h < 12 else '오후'} {h12 or 12}시" + (f" {mi}분" if mi else "")))
            for got, want in found:
                s = line.find(got)
                col.add(("시각 표기", no, f"멘트{s}{got}"), Finding(
                    level="주의", kind="시각 표기",
                    message=f"대본 멘트의 시각은 말로 '{want}'처럼 씁니다('{got}' 대신).",
                    excerpt=excerpt(line, max(s, 0), max(s, 0) + len(got)), line=no,
                ))


# ---- 항목 줄 길이 ------------------------------------------------------------------
# 계획서·장소 정리표의 □·ㅇ 항목 한 줄 기준(지침 common/style.md 보고서체와 같은 값).
# 내보내기(HWPX) 줄넘침 경고를 만들면 이 값을 같이 쓴다.
ITEM_LINE_MAX = 40
# □ 항목은 내보내기(kordoc 보고서·계획서 프리셋)에서 너비(display_len) 32부터 두 줄로 꺾인다 — 31.5까지 한 줄
# (종단 확인 2026-11-16 2차: 34·32짜리 '□ 사용 목적' 줄이 검사는 통과하고 내보내기에서 줄넘침 경고).
# kordoc은 ㅇ 항목에는 줄넘침 경고를 내지 않아 ㅇ은 재지 못했다 — ㅇ은 예전 값(40)을 둔다.
BOX_LINE_MAX = 31
_BOX_HEADS = ("□", "■")
ITEM_LINE_MODULES = ("plan", "venue")
_ITEM_HEAD = re.compile(r"^\s*(□|■|ㅇ|○|◦)\s+")


def display_len(text: str) -> float:
    """한글 문서에서 차지하는 대략 너비(전각 1, 반각 영문·숫자·공백·기호 0.5)."""
    return sum(0.5 if ord(ch) < 0x1100 else 1 for ch in text)


def check_item_length(lines: list[str], col: _Collector, limit: int = ITEM_LINE_MAX,
                      box_limit: int = BOX_LINE_MAX) -> None:
    for no, line in enumerate(lines, start=1):
        m = _ITEM_HEAD.match(line)
        if not m:
            continue
        body = line[m.end():].rstrip()
        width = display_len(body)
        box = m.group(1) in _BOX_HEADS
        cap = box_limit if box else limit
        if (width >= cap + 1) if box else (width > cap):   # □는 반각 하나(0.5)까지 봐준다
            col.add(("항목 줄 길이", no, 0), Finding(
                level="주의", kind="항목 줄 길이",
                message=f"'{m.group(1)}' 항목 한 줄이 약 {round(width)}자로 깁니다({cap}자 이내 권장). "
                        f"줄여 쓰거나 두 항목으로 나눕니다.",
                excerpt=excerpt(line), line=no,
            ))


# ---- 겹친 학교·기관 이름 ------------------------------------------------------------
# '본교'와 학교 이름을 겹쳐 쓴 곳: '본교 예시대학교', '본교의 예시대학교', '본교(예시대학교)', '본교인 예시대학교'.
# '본교 대학교육혁신원'·'본교 대학교수학습센터'·'본교 대학교류협력처'처럼 '대학교육·대학교수·대학교류…'로
# 이어지는 기관 이름은 겹침이 아니다. '본교의 자매대학교'·'본교 교류대학교'처럼 다른 학교를 가리키는 말
# (_OTHER_SCHOOL로 끝나는 수식어)도 겹침이 아니다.
_SCHOOL_DUP = re.compile(r"본교\s*(?:의|인)?\s*[(（]?\s*(?P<name>[가-힣A-Za-z]{1,12})?대학교(?![육수류])")
_OTHER_SCHOOL = ("자매", "교류", "협정", "협력", "파트너", "해외", "외국", "국외", "국내", "타", "다른", "상대",
                 "방문", "초청", "참여", "참가", "공동", "연합", "인근", "주변", "지역", "회원")


def check_school_name(lines: list[str], col: _Collector) -> None:
    """'본교 ○○대학교'처럼 '본교'와 학교(기관) 이름을 겹쳐 쓴 곳(주의)."""
    for no, line in enumerate(lines, start=1):
        for m in _SCHOOL_DUP.finditer(line):
            if (m.group("name") or "").endswith(_OTHER_SCHOOL):
                continue
            col.add(("기관명 겹침", no, m.start()), Finding(
                level="주의", kind="기관명 겹침",
                message=f"'{m.group(0)}'는 '본교'와 학교 이름이 겹칩니다. '본교' 또는 학교 이름 하나만 씁니다.",
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# ---- 말로 쓴 시간 길이 ----------------------------------------------------------------
# 종단 확인(2026-11-16 3차): 대본이 '15분 후인 오후 3시 40분'처럼 시각은 맞게 쓰고 길이를 잘못 셌다.
# 'N분 후·N분 뒤·N분간·N분 동안·N시간 동안·1시간 10분간·한 시간 동안'의 길이가 행사 시작·끝과 진행 순서
# 시각 사이 어느 간격과도 같지 않으면 주의로 알린다. 'N분 전'(준비·입장 안내)은 진행표 밖 시각이라 보지 않는다.
DURATION_MODULES = ("scenario", "press")
_CLOCK_BEFORE = re.compile(r"\d\s*시\s*$")
_KO_HOURS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_SPOKEN_DURATION = re.compile(
    r"(?:(?:(?<![\d.:])(?P<h>\d{1,2})|(?<![가-힣])(?P<hk>한|두|세|네|다섯))\s*시간(?:\s*(?P<half>반))?\s*)?"
    r"(?:(?<![\d.:])(?P<m>\d{1,3})\s*분\s*)?"
    r"(?P<suf>간" + _NOT_DURATION_GAN + r"|동안|후|뒤)"
)
# 팀당·1인당 발표 시간처럼 진행표 간격이 아닌 단위 길이를 말하는 줄(길이 '간·동안'은 보지 않는다)
_PER_UNIT = re.compile(r"각\s*(?:팀|발표자|조|사람|연사|참가자)|팀당|인당|조당|명당|씩")


def _duration_minutes(m: re.Match[str]) -> int | None:
    """'1시간 10분간' → 70, '한 시간 반 동안' → 90. 숫자가 없는 '간'·'후' 따위는 None."""
    hours = int(m.group("h")) if m.group("h") else _KO_HOURS.get(m.group("hk") or "")
    if hours is None and m.group("m") is None:
        return None
    total = (hours or 0) * 60 + (30 if m.group("half") else 0) + int(m.group("m") or 0)
    return total or None


def duration_text(minutes: int) -> str:
    h, mi = divmod(minutes, 60)
    return " ".join(x for x in ((f"{h}시간" if h else ""), (f"{mi}분" if mi else "")) if x)


def _allowed_durations(event: Event) -> set[int]:
    """행사 시작·끝과 진행 순서 시각 중 두 시각 사이 간격(분). 시각이 둘 미만이면 빈 집합."""
    pts = sorted(_allowed_clock_minutes(event))
    return {b - a for i, a in enumerate(pts) for b in pts[i + 1:] if b > a}


def check_spoken_durations(lines: list[str], event: Event, col: _Collector, *, after_only: bool = False) -> None:
    """말로 쓴 시간 길이가 진행표 시각으로 잰 길이와 다르면 주의(종류 '시간 길이').
    여러 날 행사, 다른 날 이야기 줄은 보지 않는다.

    'N분간·N분 동안'(길이)은 진행표의 가장 짧은 간격보다 짧거나('1분간 묵념', '3분간 질의응답') 팀당·1인당처럼
    단위 길이를 말하는 줄이면 보지 않는다 — 진행표 두 시각 사이 간격이 아니라 그 안의 단위 길이다.
    'N분 후·뒤'는 시각을 가리키므로 늘 본다. after_only면 '후·뒤'만 본다(보도자료는 '간·동안'을
    '시각 표기'가 이미 알린다 — 같은 구절에 주의가 두 번 나오지 않게)."""
    if event.ends_at and event.ends_at.date() != event.start_date:
        return
    allowed = _allowed_durations(event)
    if not allowed:
        return
    shortest = min(allowed)
    for no, line in enumerate(lines, start=1):
        if any((d.month, d.day) != (event.start_date.month, event.start_date.day)
               or (d.year is not None and d.year != event.start_date.year)
               for d in find_dates(line)):
            continue
        for m in _SPOKEN_DURATION.finditer(line):
            n = _duration_minutes(m)
            if n is None or n in allowed:
                continue
            if m.group("suf") not in ("후", "뒤"):
                if after_only or n < shortest or _PER_UNIT.search(line):
                    continue
            if m.group("m") and not (m.group("h") or m.group("hk")) and _CLOCK_BEFORE.search(line, 0, m.start()):
                continue   # '오후 3시 30분 후'의 '30분'은 시각의 분이다
            col.add(("시간 길이", no, m.start()), Finding(
                level="주의", kind="시간 길이",
                message=f"'{m.group(0).strip()}'({duration_text(n)})은(는) 진행표 시각으로 잰 길이와 맞지 않습니다. "
                        f"길이를 계산해 쓰지 말고 진행표의 시각(예: '오후 3시 40분에')으로 씁니다.",
                excerpt=excerpt(line, m.start(), m.end()), line=no,
            ))


# ---- 보도자료 금액 ----------------------------------------------------------------------
# 종단 확인(2026-11-16 3차): 보도자료에 예산 금액이 들어갔다. 보도자료에는 예산·금액을 쓰지 않는다.
# 공개하는 시상금(경진대회 상금, 사후형 주요 결과에 적힌 금액)은 allowed로 받아 뺀다.
# '원' 없이 쓴 억 단위 금액('1억 규모', '1억 5천만 규모'). 뒤에 수량 단위가 오면('1억 명') 금액이 아니다.
_COUNT_UNITS = r"명|건|개|회|번|가구|세대|마리|그루|권|톤|뷰|표|달러|엔|위안|유로|km|㎞|평|송이|켤레|주"
_BARE_EOK = re.compile(
    rf"(?<![\d,.]){_SG}\s*억(?:\s*{_SG}\s*만)?(?!\s*(?:\d|원|{_COUNT_UNITS}))")


def check_press_money(lines: list[str], col: _Collector, allowed: set[int] | frozenset[int] = frozenset()) -> None:
    for no, line in enumerate(lines, start=1):
        spans: list[tuple[int, int, int]] = []
        for m in _MONEY.finditer(line):
            spans.append((m.start(), m.end(), money_value(m.group(1))))
        for m in _BARE_EOK.finditer(line):
            if not any(s <= m.start() < e for s, e, _ in spans):
                spans.append((m.start(), m.end(), money_value(m.group(0))))
        for s, e, v in spans:
            if v == 0 or v in allowed:
                continue
            col.add(("보도자료 금액", no, s), Finding(
                level="주의", kind="보도자료 금액",
                message=f"보도자료에 금액 '{line[s:e].strip()}'이(가) 있습니다. 예산·금액은 쓰지 않습니다"
                        f"(공개하는 시상금만 예외).",
                excerpt=excerpt(line, s, e), line=no,
            ))


# ---- 장소 기한 -------------------------------------------------------------------

def venue_deadline_findings(deadline: date, today: date, label: str = "장소 사용 신청") -> list[Finding]:
    """신청 기한이 지났거나 3일 안이면 주의. 기한 계산은 장소 규칙(venue_rules)이 한다."""
    left = (deadline - today).days
    when = f"{deadline.year}. {deadline.month}. {deadline.day}."
    if left < 0:
        msg = f"{label} 기한({when})이 지났습니다. 관리부서에 바로 확인합니다."
    elif left <= 3:
        msg = f"{label} 기한({when})까지 {left}일 남았습니다." if left else f"오늘({when})이 {label} 기한입니다."
    else:
        return []
    return [Finding(level="주의", kind="장소 기한", message=msg)]


# ---- 묶음 -----------------------------------------------------------------------

def money_hangul_on(bundle: BundleOptions, module_id: str | None) -> bool:
    return bool(module_id) and bool(bundle.money_hangul.get(module_id, False))


def check_quality(
    lines: list[str], tables: list[dict], event: Event, options: CheckOptions,
    bundle: BundleOptions, module_id: str | None, col: _Collector,
    extra_amounts: Iterable[int] = (),
) -> None:
    prof = options.profile
    if options.check_format_rules and prof.numbering:
        check_numbering(lines, list(bundle.numbering), col)
        check_bullets(lines, list(bundle.bullets_allowed), col)
    if money_hangul_on(bundle, module_id):
        check_money_hangul(lines, bool(bundle.money_hangul.get("in_tables", False)), col)
    check_program_times(lines, tables, event, col)
    check_script_order(lines, tables, event, col)
    check_ampm(lines, event, col)
    check_foreign(lines, col)
    check_organizer(lines, tables, event, col)
    check_phrases(lines, bundle.banned_phrases or DEFAULT_BANNED, col)
    check_confirm_needed(lines, col)
    check_block_marks(lines, col)
    check_school_name(lines, col)
    if press_profile(options, module_id):
        check_press_times(lines, col)
    if module_id == "press":
        check_press_money(lines, col, set(extra_amounts))
    if module_id in DURATION_MODULES:
        check_spoken_durations(lines, event, col, after_only=press_profile(options, module_id))
    check_spoken_clock(lines, event, col)
    check_script_times(lines, tables, col)
    if module_id in ITEM_LINE_MODULES:
        check_item_length(lines, col)
