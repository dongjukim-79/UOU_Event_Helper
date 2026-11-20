"""명단 검사(docs/stage3-design.md 6-1). 고치지 않고 알리기만 한다. 문구에 이름·연락처 값을 넣지 않는다
— 위치는 '명단 12행'(화면 표의 순서, 1부터)으로 쓴다.

직위 사전은 사용자 설정 폴더 positions.json(사용자가 등록하는 목록)이다. 비어 있으면 '비정형 직위'를 보지 않는다.
    [{"label": "총장", "aliases": ["…"], "rank": 1}, …]
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from app.contracts import Finding, RosterFile
from app.events.schema import Event
from app.privacy.patterns import looks_like_account, looks_like_rrn, looks_like_student_id
from app.roster import normalize as nz

POSITIONS_FILE = "positions.json"
MAX_PER_KIND = 50


def load_positions(config_dir: Path | None) -> set[str]:
    """직위 사전의 표기·같은 뜻 표기(공백 없앤 형). 파일이 없거나 깨졌으면 빈 집합."""
    if config_dir is None:
        return set()
    try:
        data = json.loads((Path(config_dir) / POSITIONS_FILE).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return set()
    out: set[str] = set()
    for item in data if isinstance(data, list) else []:
        if isinstance(item, str):
            out.add(item.replace(" ", ""))
        elif isinstance(item, dict):
            for v in [item.get("label"), *(item.get("aliases") or [])]:
                if isinstance(v, str) and v.strip():
                    out.add(v.replace(" ", ""))
    return out


def _f(level, kind, message, line=None) -> Finding:
    return Finding(level=level, kind=kind, message=message, line=line)


def _sensitive_form(v: str) -> str | None:
    v = (v or "").strip()
    if not v:
        return None
    if looks_like_rrn(v):
        return "주민등록번호"
    for token in v.replace(",", " ").split():
        if looks_like_rrn(token):
            return "주민등록번호"
        digits = token.replace("-", "")
        if digits.isdigit() and not nz.MOBILE_DIGITS.match(nz.phone_digits(token)):
            if looks_like_account(token):
                return "계좌번호"
            if looks_like_student_id(token):
                return "학번"
    return None


def check_roster(roster: RosterFile, event: Event | None = None, positions: set[str] | None = None) -> list[Finding]:
    out: list[Finding] = []
    people = roster.attendees
    retain = {s.id for s in roster.sources if s.retain_basis.strip()}

    # 형식(주의)·민감 형태(오류)
    for i, a in enumerate(people, start=1):
        bad = []
        if a.phone and not nz.phone_ok(a.phone):
            bad.append("전화")
        if a.email and not nz.email_ok(a.email):
            bad.append("이메일")
        if a.car_plate and not nz.plate_ok(a.car_plate):
            bad.append("차량번호")
        if bad:
            out.append(_f("주의", "명단 형식", f"명단 {i}행: {'·'.join(bad)} 형식이 맞지 않습니다.", i))
        for label, v in (("비고", a.note), *(("표지", t) for t in a.tags)):
            form = _sensitive_form(v)
            if form:
                out.append(_f("오류", "명단 형식",
                              f"명단 {i}행: {label}에 {form} 형태 값이 있습니다. 저장하지 않는 정보이니 지워 주세요.", i))
                break

    # 중복 후보: (성명, 전화)·(성명, 이메일)·차량번호
    keys: dict[tuple, list[int]] = defaultdict(list)
    for i, a in enumerate(people, start=1):
        d = nz.phone_digits(a.phone)
        if d:
            keys[("p", a.name, d)].append(i)
        if a.email:
            keys[("e", a.name, a.email.lower())].append(i)
        if a.car_plate:
            keys[("c", a.car_plate)].append(i)
    dup_pairs: set[frozenset] = set()
    for k, rows in keys.items():
        if len(rows) < 2:
            continue
        dup_pairs.add(frozenset(rows))
        what = "차량번호" if k[0] == "c" else ("성명·전화" if k[0] == "p" else "성명·이메일")
        out.append(_f("주의", "중복 후보", f"명단 {', '.join(map(str, rows))}행의 {what}가 같습니다.", rows[0]))

    # 동명이인: 성명만 같고 소속·연락처가 다름
    by_name: dict[str, list[int]] = defaultdict(list)
    for i, a in enumerate(people, start=1):
        by_name[a.name].append(i)
    for name, rows in by_name.items():
        if len(rows) < 2 or frozenset(rows) in dup_pairs:
            continue
        group = [people[r - 1] for r in rows]
        sigs = {(g.affiliation, nz.phone_digits(g.phone), g.email.lower()) for g in group}
        if len(sigs) > 1:
            out.append(_f("주의", "동명이인",
                          f"명단 {', '.join(map(str, rows))}행의 성명이 같고 소속·연락처가 다릅니다. 같은 사람인지 확인하세요.",
                          rows[0]))

    # 정원
    cap = event.audience.capacity if event is not None and event.audience is not None else None
    if cap:
        n = sum(1 for a in people if a.attendance in ("참석", "미정"))
        if n > cap:
            out.append(_f("주의", "정원", f"참석·미정 인원 {n}명이 정원 {cap}명을 넘습니다."))

    for i, a in enumerate(people, start=1):
        # 내빈·발표자 빈칸
        if a.category in ("내빈", "발표자"):
            miss = [x for x, v in (("소속", a.affiliation), ("직위", a.position)) if not v]
            if miss:
                out.append(_f("주의", "명단 빈칸", f"명단 {i}행({a.category}): {'·'.join(miss)}이(가) 비었습니다.", i))
        # 동의
        if a.consent.get("수집") == "미동의":
            out.append(_f("주의", "동의", f"명단 {i}행: 개인정보 수집·이용 미동의입니다. 명단에 둘 근거를 확인하세요"
                                          "(연락처·차량번호는 저장하지 않고 안내·주차에서 뺍니다).", i))
        if not (set(a.sources) & retain):
            if a.consent_for("연락") == "미동의" and (a.phone or a.email):
                out.append(_f("주의", "동의", f"명단 {i}행: 연락 미동의인데 연락처가 있습니다.", i))
            if a.consent_for("주차업체") == "미동의" and a.car_plate:
                out.append(_f("주의", "동의", f"명단 {i}행: 주차업체 입력 미동의인데 차량번호가 있습니다.", i))
        # 비정형 직위(사전이 있을 때만)
        if positions and a.position and a.position.replace(" ", "") not in positions:
            out.append(_f("주의", "비정형 직위", f"명단 {i}행: 직위가 직위 사전에 없습니다.", i))

    # 같은 종류가 너무 많으면 줄인다(화면 판이 넘치지 않게)
    counted: dict[str, int] = defaultdict(int)
    trimmed: list[Finding] = []
    for f in out:
        counted[f.kind] += 1
        if counted[f.kind] <= MAX_PER_KIND:
            trimmed.append(f)
    for kind, n in counted.items():
        if n > MAX_PER_KIND:
            trimmed.append(_f("주의", kind, f"같은 종류 알림 {n - MAX_PER_KIND}건을 더 줄였습니다."))
    return trimmed
