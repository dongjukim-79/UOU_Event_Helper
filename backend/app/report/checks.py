"""결과보고 전용 검사(docs/stage7-design.md 5-1, S2·S6) — 2단계 사실 대조(결정 16)에 더한다.

docs.store.default_checker·pipeline.generate.check_copy가 pipeline.ext.CHECKS['report']로 부른다.
- 블록(〔표:…〕 자리에 코드가 끼운 내용)은 서술이 아니다. 경계 주석 안 줄은 비우고(줄 번호 유지) 서술 줄만 본다.
  생성 중 검사는 표식 원고(블록이 아직 표식)로 돈다.
- '이름'은 문서 전체(블록 포함)를 본다 — 명단·names.json·진행표 담당 칸(직위·부서로 확인되지 않은 값) 사전 일치 = 오류.
  찾은 이름은 메시지에 넣지 않는다(재작성 지시로 AI에 가지 않게 — 위치만, S1).
- 절 단위 시제: '개선 사항'(프로필별 이름) 칸 밖의 앞으로의 표현 / 칸 안의 완료형. 어림이다(추정 — 낱말 겹침도 같음).

save_problems는 [입력] 탭 저장 검사(S6): 사람 입력 칸(결과물·변경 사유·질의응답·표지·캡션·고침 사유·목표)에
명단 이름 사전 일치·전화·이메일·차량번호·사업자번호·주민번호 형태가 있으면 저장을 막는다. '성 + 직위·경칭' 꼴은 주의만
(save_warnings — 화면이 보여 줄 뿐 막지 않는다).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from app.contracts import Finding, ReportInputs
from app.events.schema import Event

# ---- 낱말 목록(질문 11 — 앱 기본 + 묶음 options.report_banned_words로 더하기만) -----------------------
EVAL_WORDS = ("저조", "우수", "양호", "성공적", "긍정적", "전원", "대부분", "매우 만족", "큰 호응", "성황")
EFFECT_WORDS = ("강화", "제고", "향상", "기여", "안정화", "효율", "도모", "활성화")
FUTURE_RE = re.compile(r"(할\s*계획|계획임|계획이다|예정|기대(?:됨|된다|함|하)|할\s*것임|추진할|도모할|개선할|마련할)")
DONE_END_RE = re.compile(r"(하였음|했음|하였다|했다|완료함|실시함|진행함|발송함|운영함|마련함|개선함|시행함|"
                         r"되었음|됐음|되었다)\s*[.。]?\s*$")
NEXT_OK_RE = re.compile(r"(계획임|계획이다|예정임|예정이다|검토 예정|예정)\s*[.。]?\s*$")
APPROX_RE = re.compile(r"(약\s*\d[\d,]*\s*명|\d[\d,]*\s*여\s*명)")
OUTSIDE_FACT_RE = re.compile(r"(잔액|불참률|불참\s*인원|미응답(?:\s*수|률)?|남은\s*예산|미집행액)")
NUM_UNIT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(명|점|%|퍼센트|원|건)")
BULLET_RE = re.compile(r"^\s*(ㅇ|◎|○|-|·|ㆍ)\s*")
BOX_RE = re.compile(r"^\s*□\s*(.*?)\s*$")
HEAD_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
TABLE_RE = re.compile(r"^\s*\|")
NUM_HEAD_RE = re.compile(r"^\s*(?:[0-9]{1,2}[.)]|[가-하][.)]|\([0-9가-하]{1,2}\))\s")   # '1.'·'가.'·'1)'·'(가)' 꼴 소제목
TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]+")
_ENDINGS = ("으로써", "으로서", "에서는", "에게서", "까지", "부터", "에서", "으로", "에게", "하여", "하고", "하며",
            "했음", "하였음", "함", "임", "을", "를", "이", "가", "은", "는", "에", "의", "로", "과", "와", "도", "만")
GENERIC = {"계획", "예정", "검토", "행사", "참석자", "참석", "운영", "개선", "진행", "실시", "결과", "보고", "관련",
           "사항", "내용", "위한", "통해", "대한", "필요", "다음", "이번", "향후", "추진", "마련", "확대", "강화"}
OX_MAX = 40
BOX_MAX = 30


def _stem(tok: str) -> str:
    for e in _ENDINGS:
        if len(tok) > len(e) + 1 and tok.endswith(e):
            return tok[: -len(e)]
    return tok


def stems(text: str) -> set[str]:
    out = set()
    for t in TOKEN_RE.findall(text or ""):
        s = _stem(t)
        if len(s) >= 2 and not s.isdigit() and s not in GENERIC:
            out.add(s)
    return out


def overlaps(line: str, sources: set[str]) -> bool:
    """낱말 겹침(어림): 줄의 어간과 근거 어간이 같거나, 앞 2글자가 같으면 겹친 것으로 본다."""
    mine = stems(line)
    if mine & sources:
        return True
    heads = {s[:2] for s in sources if len(s) >= 2}
    return any(s[:2] in heads for s in mine if len(s) >= 2)


def _inputs(inputs) -> ReportInputs:
    from app.report.facts import _inputs as f
    try:
        return f(inputs)
    except Exception:      # noqa: BLE001
        return ReportInputs()


def prose_lines(markdown: str) -> list[str]:
    """경계 주석(<!-- block:… -->…<!-- /block -->) 안을 비운 줄 목록(줄 번호 유지). 표 줄·그림 줄도 비운다."""
    from app.blocks.fill import parse_boundaries
    text = markdown
    spans = parse_boundaries(text).spans if "<!-- block:" in text else []
    chars = list(text)
    for sp in spans:
        for i in range(sp.start, sp.end):
            if chars[i] != "\n":
                chars[i] = " "
    out = []
    for ln in "".join(chars).split("\n"):
        if TABLE_RE.match(ln) or ln.strip().startswith("![") or (
                "〔" in ln and not re.sub(r"〔[^〔〕\n]{1,20}〕", "", ln).strip()):
            out.append("")
        else:
            out.append(ln)
    return out


def zones(lines: list[str], next_labels: Iterable[str]) -> list[str]:
    """줄마다 칸 이름 — '전문'(첫 ## 앞), '□ 소제목' 이름, 또는 '## 절' 이름."""
    nl = set(next_labels)
    cur = "전문"
    head = "전문"
    out = []
    for ln in lines:
        h = HEAD_RE.match(ln)
        if h:
            title = h.group(1).strip()
            if ln.lstrip().startswith("# ") and not ln.lstrip().startswith("##"):
                cur = head = "전문"
            else:
                cur = head = re.sub(r"^\d+\.\s*", "", title)
            out.append("@head")
            continue
        b = BOX_RE.match(ln)
        if b:
            cur = b.group(1)
            out.append("@box")
            continue
        out.append("@next" if cur in nl else cur)
    return out


def _f(level: str, kind: str, message: str, line: int | None = None, excerpt: str = "") -> Finding:
    return Finding(level=level, kind=kind, message=message, line=line, excerpt=excerpt[:80])  # type: ignore[arg-type]


def name_dictionary(event: Event, folder: Path | None, facts=None) -> set[str]:
    from app.report import facts as rf
    x = getattr(facts, "x", None)
    names: set[str] = set()
    if x is not None:
        names |= set(x.roster_names) | set(x.owner_names)
    elif folder is not None:
        _, _, roster_names = rf._counts(folder)
        names |= set(roster_names) | set(rf.private_names(folder))
    return {n.strip() for n in names if n and len(n.strip()) >= 2}


def _num_key(n: str) -> str:
    """'4.50' → '4.5', '83.0' → '83' — 점수·비율 비교용."""
    return n.rstrip("0").rstrip(".") if "." in n else n


def _table_numbers(f) -> set[str]:
    from app.numbers import round_half_up
    a, s, sp = f.attendance, f.survey, f.spend
    vals: set[str] = set()

    def add(v):
        if v is None:
            return
        if isinstance(v, float):
            vals.add(f"{v:.2f}".rstrip("0").rstrip("."))
            vals.add(f"{v:.1f}")
        else:
            vals.add(str(int(v)))
    for v in (a.applied, a.checked_in, a.used, a.capacity, a.walk_in or None, *a.by_role.values(),
              sp.receipts_total or None, sp.budget_total or None):
        add(v)
    for r in (a.rate, sp.rate, s.response_rate if s else None):
        if r is not None:
            add(round_half_up(r * 100, 1))
    if s is not None:
        for v in (s.responses, s.mean5, s.score100, *(q.mean for q in s.questions)):
            add(v)
    return vals


def report_findings(event: Event, folder: Path | None, part: str, markdown: str, inputs=None,
                    facts=None, options=None) -> list[Finding]:
    """5-1 표의 결과보고 전용 검사. part는 'main'·'summary'·'approval_body'."""
    from app.report import facts as rf
    from app.report.prompt import HEADINGS, NEXT_LABELS, _retro_lists
    inp = _inputs(inputs)
    if facts is None and folder is not None:
        facts = rf.build_facts(event, folder, inp)
    from app.contracts import ReportFacts
    if facts is not None and not isinstance(facts, ReportFacts):
        facts = None
    found: list[Finding] = []
    raw_lines = markdown.split("\n")

    # 이름(S2) — 문서 전체. 찾은 이름은 메시지에 넣지 않는다
    for name in sorted(name_dictionary(event, folder, facts), key=len, reverse=True):
        for i, ln in enumerate(raw_lines, 1):
            if name in ln:
                found.append(_f("오류", "이름", "명단·이름 사전에 있는 사람 이름이 들어 있습니다 — 직위·역할로 바꾸세요"
                                "(결과보고는 이름 없이 남겨야 개인정보 삭제 뒤에도 그대로입니다)", i))
                break
    if part == "approval_body" or facts is None:
        return _dedup(found)

    lines = prose_lines(markdown)
    zs = zones(lines, NEXT_LABELS)
    good, bad, nxt = _retro_lists(facts)
    free = facts.survey.free_text_summary if facts.survey is not None else ""
    src_next = stems(" ".join(nxt) + " " + free)
    # 만족도 문항 이름도 근거다 — 지침이 문항 이름·상대 구분(높음·낮음)을 주고 해석을 쓰게 한다(질문 9).
    # 7단계 E2E에서 찾음: '○○ 문항이 상대적으로 높음' 줄이 '근거 없는 성과'로 걸렸다
    q_labels = [q.label for q in facts.survey.questions] if facts.survey is not None else []
    src_any = stems(" ".join([*good, *bad, *nxt, free, *(r.text for r in inp.results), *q_labels,
                              *(p.title for p in event.program), *(p.topic for p in event.program)]))
    words = list(EVAL_WORDS) + [w for w in getattr(options, "report_banned_words", []) or [] if w]
    exempt_nums = {m.group(1).replace(",", "") for t in [*good, *bad, *nxt, free, *(r.text for r in inp.results)]
                   for m in NUM_UNIT_RE.finditer(t)}
    table_nums = _table_numbers(facts) - exempt_nums
    # 점수·비율 허용 값(7단계 E2E에서 찾음 — 서술에 지어낸 '만족도 4.9점'·'98%'가 어떤 검사에도 걸리지 않았다):
    # 표 숫자 + 회고·결과물 + 정량 목표(목표·실적 칸) + 척도 이름(5점 평균·100점 환산) + 목표 점수
    score_ok = _table_numbers(facts) | exempt_nums | {"5", "100"} | {
        m.group(1).replace(",", "") for tg in inp.targets for t in (tg.target, tg.actual or "")
        for m in NUM_UNIT_RE.finditer(t)}
    if facts.survey is not None and facts.survey.target_score is not None:
        ts = float(facts.survey.target_score)
        score_ok |= {f"{ts:.2f}".rstrip("0").rstrip("."), f"{ts:.1f}"}
    purpose = re.sub(r"\s+", "", event.purpose or "")
    approx_ok = inp.profile == "국가R&D"
    retro_seen: dict[str, str] = {}

    for i, (ln, zone) in enumerate(zip(lines, zs), 1):
        text = ln.strip()
        if not text or zone in ("@head", "@box") or "[확인 필요" in text:
            continue
        body = BULLET_RE.sub("", text)
        bullet = bool(BULLET_RE.match(text))
        heading_like = bool(NUM_HEAD_RE.match(text)) or text.startswith(("※", "붙임", "<!--"))
        # 기호 없는 문장도 항목처럼 본다(AI가 ㅇ를 빼고 써도 성과·길이 검사를 피하지 못하게). 전문은 문장이 정상
        is_item = bullet or (not heading_like and zone != "전문")
        if is_item and not bullet:
            found.append(_f("주의", "항목 기호", "항목 기호(ㅇ) 없이 쓴 문장입니다 — 개조식(ㅇ …)으로 쓰세요", i, body))
        # 표 숫자 재기재(오류)
        for m in NUM_UNIT_RE.finditer(body):
            n = m.group(1).replace(",", "")
            if n in table_nums:
                found.append(_f("오류", "표 숫자 재기재", "표에 있는 숫자를 본문 문장에 다시 썼습니다 — 숫자는 표가 보여 줍니다",
                                i, m.group(0)))
                break
        for m in NUM_UNIT_RE.finditer(body):
            n = m.group(1).replace(",", "")
            if m.group(2) in ("점", "%", "퍼센트") and n not in score_ok and _num_key(n) not in score_ok:
                found.append(_f("오류", "인원", "사실 묶음에 없는 점수·비율을 썼습니다 — 만족도·출석률·집행률은 표의 값만 씁니다",
                                i, m.group(0)))
                break
        if OUTSIDE_FACT_RE.search(body):
            found.append(_f("오류", "인원", "사실 묶음에 없는 값(잔액·불참률·미응답 수 등)을 썼습니다 — 지우세요", i, body))
        # 시제(절 단위)
        clauses = [c for c in re.split(r"[,，;]|(?<=[함임음])\s+(?=\S)", body) if c.strip()]
        if zone == "@next":
            if any(DONE_END_RE.search(c.strip()) and not NEXT_OK_RE.search(c.strip()) for c in clauses):
                found.append(_f("주의", "시제", "개선 사항은 '~할 계획임' 또는 '~ 검토 예정'으로 씁니다(이미 한 일처럼 쓰임)", i, body))
            if src_next and not overlaps(body, src_next):
                found.append(_f("주의", "근거 없는 개선", "회고 '다음에 바꿀 점'·주관식 요약과 겹치는 낱말이 없습니다 — "
                                "새 대책을 지어내지 않았는지 확인하세요", i, body))
            elif not src_next:
                found.append(_f("주의", "근거 없는 개선", "개선 사항의 근거(회고·주관식 요약)가 없습니다", i, body))
        elif zone != "전문" and FUTURE_RE.search(body):
            found.append(_f("주의", "시제", "개선 사항 칸 밖에서는 이미 한 일을 과거형으로 씁니다(앞으로의 표현)", i, body))
        # 평가어·효과 서술어
        hit = [w for w in words if w in body]
        if hit:
            found.append(_f("주의", "평가어", f"평가어 '{hit[0]}'을(를) 쓰지 않습니다 — 사실만 씁니다", i, body))
        # 근거 없는 성과(주요 내용·성과·잘된 점·아쉬운 점)
        if zone not in ("전문", "@next") and is_item:
            effect_end = any(re.search(rf"{w}\S{{0,3}}\s*[.。]?\s*$", body) for w in EFFECT_WORDS)
            if effect_end or (src_any and not overlaps(body, src_any)):
                found.append(_f("주의", "근거 없는 성과", "회고·주관식 요약·결과물·진행 순서에 근거가 없거나 효과로 끝나는 "
                                "줄입니다 — 한 일만 쓰세요", i, body))
        # 목적을 성과로
        if zone != "전문" and len(purpose) >= 8:
            flat = re.sub(r"\s+", "", body)
            if any(purpose[k:k + 8] in flat for k in range(0, len(purpose) - 7)):
                found.append(_f("주의", "목적을 성과로", "행사 목적 문구를 전문 밖에서 다시 썼습니다 — 목적을 이룬 성과처럼 "
                                "쓰지 않습니다", i, body))
        # 길이
        if is_item and len(body.replace(" ", "")) > OX_MAX:
            found.append(_f("주의", "항목 기호", f"ㅇ 줄이 {OX_MAX}자를 넘습니다 — 줄이거나 두 줄로 나누세요", i, body))
        # 어림말
        if not approx_ok and facts.attendance.checked_in is not None and APPROX_RE.search(body):
            found.append(_f("주의", "어림 인원", "출석이 반영됐으므로 '약 N명'·'N여 명' 대신 표의 실제 수를 따릅니다", i, body))
        # 회고 줄 되풀이(참고)
        for t in [*good, *bad, *nxt]:
            if len(t) >= 6 and (t in body or (stems(t) and stems(t) <= stems(body))):
                prev = retro_seen.get(t)
                if prev is not None and prev != zone:
                    found.append(_f("정보", "상투구", "같은 회고 줄을 두 절 이상에서 되풀이했습니다", i, body))
                retro_seen.setdefault(t, zone)
    for i, ln in enumerate(raw_lines, 1):
        b = BOX_RE.match(ln)
        if b and len(b.group(1).replace(" ", "")) > BOX_MAX:
            found.append(_f("주의", "항목 기호", f"□ 줄이 {BOX_MAX}자를 넘습니다", i, ln.strip()))
    found += doc_level(event, inp, facts, part)
    return _dedup(found)


def doc_level(event: Event, inp: ReportInputs, facts, part: str) -> list[Finding]:
    """줄이 없는 문서 수준 주의 — 만족도 경고·필수 붙임·국가R&D 사진 촬영일."""
    out: list[Finding] = []
    s = facts.survey
    if s is not None:
        if "부풀리기 의심" in s.warnings:
            out.append(_f("주의", "만족도 경고", "만족도 응답 수가 출석 수보다 많습니다(부풀리기 의심) — 결과보고에 쓰기 전에 "
                          "확인하세요"))
        if "응답 적음" in s.warnings:
            out.append(_f("주의", "만족도 경고", "만족도 응답이 적습니다(5건 미만 또는 응답률 30% 미만)"))
    if part == "main" or "main" not in inp.effective_parts():
        for m in facts.missing_required:
            out.append(_f("주의", "필수 붙임", f"{inp.profile} 결과보고 내부결재 필수 붙임 누락: {m}"))
    if inp.profile == "국가R&D":
        for p in inp.photos:
            if p.use_in_report and (p.taken_on is None or p.taken_on != event.start_date):
                out.append(_f("주의", "근거 없는 날짜", "국가R&D 실적 증빙은 사진에서 행사 날짜가 확인돼야 합니다 — 촬영일이 "
                              "비었거나 행사일과 다른 사진이 있습니다(앱이 적은 촬영일은 증빙이 아닙니다)"))
                break
    return out


def _dedup(found: list[Finding]) -> list[Finding]:
    seen = set()
    out = []
    for f in found:
        k = (f.kind, f.line, f.message)
        if k in seen:
            continue
        seen.add(k)
        out.append(f)
    return sorted(out, key=lambda f: (f.line is not None, f.line or 0))


def checker(event: Event, folder: Path, part: str, markdown: str, inputs=None) -> list[Finding]:
    """pipeline.ext.CHECKS['report']."""
    from app.docs import store as ds
    opts = ds._bundle_options(event)
    return report_findings(event, folder, part, markdown, inputs, options=opts)


def check_fp(event: Event, folder: Path):
    """검사 지문 재료 — 회고 항목·주관식 요약·이름 사전(해시)·필수 붙임. 이 값이 바뀌면 저장된 대조 결과를 다시 쓰지 않는다."""
    import hashlib
    from app.report import facts as rf
    from app.report.prompt import _retro_lists
    inp = rf._read_inputs(folder)
    f = rf.build_facts(event, folder, inp)
    names = hashlib.sha256("\n".join(sorted(name_dictionary(event, folder, f))).encode("utf-8")).hexdigest()
    return {"retro": list(_retro_lists(f)), "free": f.survey.free_text_summary if f.survey else "",
            "names": names, "missing": f.missing_required, "warn": list(f.survey.warnings) if f.survey else [],
            "rate": [f.attendance.rate, f.spend.rate, f.survey.response_rate if f.survey else None],
            "means": [f.survey.mean5, f.survey.score100] if f.survey else None}


# ---- 저장 검사(S6) -------------------------------------------------------------------------------

HONORIFIC_RE = re.compile(r"(?<![가-힣])[김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부가복태목형피두감호계종빈]"
                          r"\s?(?:교수|총장|원장|처장|단장|팀장|과장|부장|실장|센터장|학장|선생|대표|님|씨|박사|연구원|위원장)")


def human_texts(inp: ReportInputs) -> list[tuple[str, str]]:
    out = [("결과물", r.text) for r in inp.results]
    out += [("변경 사유", c.reason) for c in inp.changes] + [("변경 전 값", c.before) for c in inp.changes]
    out += [("질의응답 요지", q) for q in inp.qna] + [(f"표지 '{k}'", v) for k, v in inp.sign_block.items()]
    out += [("사진 캡션", p.caption) for p in inp.photos] + [("출석 고침 사유", inp.attendance_note)]
    out += [("정량 목표", f"{t.label} {t.target} {t.actual or ''}") for t in inp.targets]
    return [(k, v) for k, v in out if v and v.strip()]


def _pii(text: str) -> str | None:
    from app.privacy import patterns as pt
    if pt.EMAIL_RE.search(text):
        return "이메일"
    if any(r.search(text) for r in (pt.PHONE_INTL_RE, pt.PHONE_MOBILE_RE, pt.PHONE_AREA_RE, pt.PHONE_BARE_RE)):
        return "전화번호"
    if pt.RRN_RE.search(text) or pt.RRN_BARE_RE.search(text):
        return "주민등록번호"
    if pt.CAR_RE.search(text):
        return "차량번호"
    if re.search(r"(?<!\d)\d{3}-\d{2}-\d{5}(?!\d)", text):
        return "사업자번호"
    if pt.has_card_number(text):
        return "카드번호"
    return None


def save_problems(event: Event, folder: Path, inp: ReportInputs) -> list[str]:
    """[입력] 저장을 막는 문제(S6·S2). 이름은 메시지에 넣지 않는다."""
    names = name_dictionary(event, folder)
    out: list[str] = []
    for where, text in human_texts(inp):
        if any(n in text for n in names):
            out.append(f"{where}에 명단·이름 사전의 사람 이름이 있습니다 — 직위·팀·소속으로 바꾸세요")
        kind = _pii(text)
        if kind:
            out.append(f"{where}에 {kind} 형태가 있습니다 — 지우세요")
    return list(dict.fromkeys(out))


def save_warnings(inp: ReportInputs) -> list[str]:
    """'성 + 직위·경칭' 꼴(주의만)."""
    return list(dict.fromkeys(f"{where}에 '성 + 직위' 꼴 이름이 있는 것 같습니다 — 직위로만 쓰세요"
                              for where, text in human_texts(inp) if HONORIFIC_RE.search(text)))


def save_check(event: Event, folder: Path, value) -> list[str]:
    """pipeline.ext.SAVE_CHECK['report']."""
    inp = value if isinstance(value, ReportInputs) else _inputs(value)
    return save_problems(event, folder, inp)
