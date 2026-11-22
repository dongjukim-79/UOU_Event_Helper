"""양식 묶음 미리보기(대표 피드백 3.1) — AI 없이, 지어낸 예시 원고를 이 묶음의 견본·서식 규칙으로 그린다.

- 예시 원고는 exporter/samples.py의 가상 행사(가상 연구성과 공유회)를 바탕으로, 묶음 options가 바꾸는 자리
  (개요 모양·금액 한글 병기·합계 행 위치)만 코드로 다시 만든다. 실제 행사 값·개인정보는 쓰지 않는다.
- 그리는 길은 실제 내보내기와 같다: export_document(hwpx) → kordoc render svg. 공문은 본문 다음에 붙임도 그린다.
- 저장하지 않는다. 화면이 보낸 '저장 전 값'(options·공문 두문)과 올린 견본(정제본, 임시 폴더)으로만 그린다.
- node(kordoc) 실행은 한 번에 하나. 새 요청이 오면 기다리던 이전 요청은 그리지 않고 끝낸다(Superseded).
  이미 돌고 있는 kordoc 단계는 끝까지 가지만, 다음 단계(검증·렌더)로 넘어가기 전에 멈춘다.
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from app.blocks.generators import budget_table, md_table
from app.blocks.money import money_hangul_on, money_text
from app.contracts import BundleOptions, OfficialHead
from app.events.schema import BudgetItem
from app.exporter.kordoc import ExporterError, Kordoc
from app.exporter.markdown import ExportPrepError
from app.exporter.samples import PAGEBREAK

MAX_PAGES = 8                    # 화면에 보내는 쪽 수 상한(본문+붙임)
CACHE_MAX = 24                   # 최근 미리보기 기억(같은 조합을 다시 고르면 바로 보인다)

# 미리보기 탭 — (모듈 id, 화면 이름). 결과보고·안내문 같은 나머지 문서는 아직 예시 원고가 없다.
PREVIEW_KINDS: list[tuple[str, str]] = [
    ("plan", "계획서"),
    ("budget_table", "예산표"),
    ("coop_letter", "협조 공문"),
    ("venue", "장소 확보"),
    ("scenario", "시나리오"),
    ("press", "보도자료"),
    ("report", "결과보고"),
]
PREVIEW_MODULES = {m for m, _ in PREVIEW_KINDS}

DOC_KIND = {"plan": "report", "budget_table": "table", "coop_letter": "official", "venue": "report",
            "scenario": "scenario", "press": "press", "report": "report"}


class PreviewError(Exception):
    """화면에 그대로 보여 줄 쉬운 한국어."""


class Superseded(Exception):
    """더 새 미리보기 요청이 들어와 이 요청은 그리지 않았다."""


# ---- 예시 원고 ------------------------------------------------------------------------

TITLE = "2027학년도 가상 연구성과 공유회"
ITEMS = [
    BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명"),
    BudgetItem(name="현수막 제작", unit_price=60000, quantity=2, unit="개", note="실내·실외"),
    BudgetItem(name="자료집 인쇄", unit_price=4000, quantity=40, unit="부"),
    BudgetItem(name="발표 사례금", unit_price=150000, quantity=4, unit="명"),
]
TOTAL = sum(i.amount for i in ITEMS)
SOURCE = "가상 연구지원 사업비"

PROGRAM = """| 시각 | 분 | 순서 | 담당 | 비고 |
|---|---|---|---|---|
| 14:00 | 10 | 개회 및 인사말씀 | 가상연구지원팀 | 마이크 2 |
| 14:10 | 80 | 성과 발표(4팀) | 발표자 | 화면 |
| 15:30 | 20 | 휴식 | | 다과 |
| 15:50 | 60 | 토론·네트워킹 | 사회자 | |
| 16:50 | 10 | 폐회 | 가상연구지원팀 | |"""


def _overview(options: BundleOptions, module_id: str) -> str:
    """개요 — 묶음 overview_style(2열 표 / 개조식 줄)과 금액 한글 병기를 따른다(blocks.generators.overview_block과 같은 꼴)."""
    def rows(hangul: bool) -> list[tuple[str, str]]:
        return [
            ("행사명", TITLE),
            ("일시", "2027. 3. 18.(목) 14:00~17:00"),
            ("장소", "가상관 101호 세미나실"),
            ("대상", "교직원·대학원생"),
            ("인원", "40명"),
            ("주최", "가상연구처"),
            ("소요 예산", money_text(TOTAL, hangul) + f"(재원: {SOURCE})"),
        ]
    if options.overview_style == "lines":
        hangul = money_hangul_on(options.money_hangul, module_id, in_table=False)
        return "\n".join(f"ㅇ {k}: {v}" for k, v in rows(hangul))
    hangul = money_hangul_on(options.money_hangul, module_id, in_table=True)
    return md_table(["구분", "내용"], [[k, v] for k, v in rows(hangul)])


def _budget(options: BundleOptions) -> str:
    return budget_table(ITEMS, total_row=options.total_row,
                        money_hangul_in_table=bool(options.money_hangul.get("in_tables", False)), source=SOURCE)


def _plan(o: BundleOptions) -> str:
    return f"""# {TITLE} 계획(안)

학내 연구성과를 구성원과 나누고 분야 간 협업 과제를 발굴하고자 아래와 같이 공유회를 개최하고자 함.

## 1. 행사 개요

{_overview(o, "plan")}

## 2. 세부 진행

{PROGRAM}

## 3. 소요 예산

{_budget(o)}

## 4. 행정사항(추진 일정)

- 2027. 2. 4.(목) 내부결재 상신
- 2027. 3. 11.(목) 장소 사용 신청 마감
- 2027. 3. 17.(수) 리허설·최종 점검

붙임  1. 세부 일정표 1부.
"""


def _budget_doc(o: BundleOptions) -> str:
    return f"# {TITLE} 예산표\n\n{_budget(o)}\n"


def _coop(o: BundleOptions) -> str:
    hangul = money_hangul_on(o.money_hangul, "coop_letter", in_table=False)
    end = "  끝." if o.require_end_mark.get("coop_letter", True) else ""
    return f"""수신  수신자 참조
제목  {TITLE} 개최에 따른 업무 협조 요청

1. 관련: 가상연구지원팀-123(2027. 2. 10.), "{TITLE} 계획(안)"
2. 위 호와 관련하여 {TITLE}를 아래와 같이 개최하고자 하오니 업무에 협조하여 주시기 바랍니다.
   가. 행사명: {TITLE}
   나. 일시: 2027. 3. 18.(목) 14:00~17:00
   다. 장소: 가상관 101호 세미나실
   라. 참석 인원: 40명
   마. 소요 예산: {money_text(TOTAL, hangul)}
   바. 협조 요청 사항: 붙임 1 참고
3. 회신: 2027. 3. 4.(목)까지 전자우편

붙임  1. 부서별 업무 협조 요청 내용 1부.
      2. {TITLE} 계획(안) 1부.{end}

--- 붙임 1 (별도 파일) ---

<!-- block:협조 sha=4e5f6a -->
| 연번 | 부서 | 요청 내용 | 기한 | 회신 방법 |
|---|---|---|---|---|
| 1 | 가상시설팀 | 의자 40개·탁자 10개 배치 | 2027. 3. 17. | 전자우편 |
| 2 | 가상정보팀 | 무선 마이크 2개·빔프로젝터 점검 | 2027. 3. 17. | 전화 |
| 3 | 가상홍보팀 | 행사 사진 촬영 | 2027. 3. 18. | 전자우편 |
<!-- /block -->
"""


def _venue(o: BundleOptions) -> str:
    return f"""# 가상관 101호 세미나실 사용 신청 내용

□ 사용 목적: {TITLE} 개최
□ 사용 내용: 연구성과 발표와 토론을 진행함

| 구분 | 내용 |
|---|---|
| 시설 | 가상관 101호 세미나실 |
| 사용 일시 | 2027. 3. 18.(목) 13:00~17:30 |
| 관리부서 | 가상시설팀 |
| 신청 기한 | 2027. 3. 11.(목) |

## 협조 공문 초안

수신  가상시설팀장
제목  {TITLE} 개최에 따른 가상관 101호 세미나실 사용 협조 요청

1. {TITLE}를 아래와 같이 개최하고자 하오니 장소 사용에 협조하여 주시기 바랍니다.
  가. 행사명: {TITLE}
  나. 사용 일시: 2027. 3. 18.(목) 13:00~17:30
  다. 사용 장소: 가상관 101호 세미나실
  라. 참석 대상·인원: 교직원·대학원생 40명
  마. 사용 목적: {TITLE} 개최  끝.
"""


def _press(o: BundleOptions) -> str:
    return f"""# 가상대학교, 연구성과 공유회 열어
## 분야 간 협업 과제 발굴 나서

가상대학교 가상연구처는 3월 18일 가상관 101호 세미나실에서 {TITLE}를 열었다고 밝혔다.

이번 공유회에는 교직원과 대학원생 40여 명이 참석해 연구팀 4곳의 성과 발표를 듣고 협업 방안을 논의했다.

가상연구처장은 "분야를 넘어선 대화가 새로운 연구의 출발점이 되기를 바란다"고 말했다.

※ 추가취재: 가상연구지원팀 000-0000
※ 사진설명: 공유회 발표 장면(자료 사진)
"""


def _report(o: BundleOptions) -> str:
    spent = TOTAL - 80000
    hangul = money_hangul_on(o.money_hangul, "report", in_table=False)
    return f"""# {TITLE} 결과보고

학내 연구성과를 나누고 협업 과제를 발굴하고자 개최한 {TITLE}의 결과를 아래와 같이 보고하고자 함.

## 1. 행사 개요

{_overview(o, "report")}

## 2. 추진 내용

{PROGRAM}

□ 주요 내용
ㅇ 연구팀 4곳이 성과를 발표하고 질의응답을 진행함
ㅇ 분야 간 협업 과제 후보 3건을 도출함

## 3. 참석 현황

| 구분 | 계획 | 참석 |
|---|---|---|
| 교직원 | 20명 | 18명 |
| 대학원생 | 20명 | 21명 |
| 합계 | 40명 | 39명 |

## 4. 예산 집행

ㅇ 집행액: {money_text(spent, hangul)}(계획 대비 {spent * 100 // TOTAL}%)

## 5. 평가 및 개선

□ 잘된 점
ㅇ 발표 시간을 지켜 토론 시간이 충분했음

□ 다음에 바꿀 점
ㅇ 자료집을 행사 1주 전에 미리 나눌 계획임
"""


_BUILDERS = {
    "plan": _plan, "budget_table": _budget_doc, "coop_letter": _coop, "venue": _venue,
    "scenario": lambda o: PAGEBREAK, "press": _press, "report": _report,
}


def sample_markdown(module_id: str, options: BundleOptions | None = None) -> str:
    """이 모듈의 예시 원고(묶음 options 반영)."""
    b = _BUILDERS.get(module_id)
    if b is None:
        raise PreviewError("이 문서 종류는 아직 미리보기를 준비하지 않았습니다.")
    return b(options or BundleOptions())


# ---- 한 번에 하나 ------------------------------------------------------------------

_RUN_LOCK = threading.Lock()
_SEQ_LOCK = threading.Lock()
_latest = 0


def next_ticket() -> int:
    global _latest
    with _SEQ_LOCK:
        _latest += 1
        return _latest


def is_stale(ticket: int) -> bool:
    return ticket < _latest


class _TicketKordoc(Kordoc):
    """kordoc 단계마다 '더 새 요청이 왔는지' 보고, 왔으면 다음 node를 띄우지 않는다."""
    ticket: int = 0

    def run(self, args, **kw):   # type: ignore[override]
        if is_stale(self.ticket):
            raise Superseded()
        return super().run(args, **kw)


# ---- 기억 ----------------------------------------------------------------------

_CACHE: "OrderedDict[str, PreviewResult]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _cache_get(key: str) -> "PreviewResult | None":
    with _CACHE_LOCK:
        r = _CACHE.get(key)
        if r is not None:
            _CACHE.move_to_end(key)
        return r


def _cache_put(key: str, r: "PreviewResult") -> None:
    with _CACHE_LOCK:
        _CACHE[key] = r
        _CACHE.move_to_end(key)
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


# ---- 그리기 --------------------------------------------------------------------

@dataclass
class PreviewPage:
    part: str        # '본문' | '붙임'
    svg: str


@dataclass
class PreviewResult:
    module_id: str
    pages: list[PreviewPage]
    total_pages: int
    template: bool                   # 견본으로 그렸는가(아니면 기본 서식)
    warnings: list[str] = field(default_factory=list)
    cached: bool = False


def _key(module_id: str, md: str, options: BundleOptions, official: OfficialHead | None,
         template: bytes | None) -> str:
    h = hashlib.sha256()
    for part in (module_id, md, options.model_dump_json(), official.model_dump_json() if official else "",
                 hashlib.sha256(template).hexdigest() if template else ""):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


_TAG = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_.-]*\s*:\s*")


def _plain_warning(w: str) -> str:
    """kordoc 경고 앞의 영어 꼬리표('template: ' 등)를 뗀다 — 화면에는 한국어 문장만."""
    return _TAG.sub("", w, count=1).strip()


def _friendly(e: Exception) -> str:
    msg = str(e)
    if "Node" in msg or "설치" in msg:
        return "미리보기 도구가 이 PC에 준비되지 않아 그리지 못했습니다. 설정 > 내보내기 점검에서 확인하세요."
    if "시간" in msg or "초 안에" in msg:
        return "미리보기를 그리는 데 너무 오래 걸려 멈췄습니다. 잠시 뒤 다시 해 보세요."
    return "이 서식으로 미리보기를 그리지 못했습니다. 견본을 바꿨다면 다른 견본으로 해 보세요."


def render_preview(module_id: str, options: BundleOptions, *, official: OfficialHead | None = None,
                   template: bytes | None = None, node_path: str | None = None, ticket: int | None = None,
                   kordoc: Kordoc | None = None) -> PreviewResult:
    """예시 원고를 그린다. template은 정제한 견본 HWPX 바이트(없으면 기본 서식)."""
    from app.exporter.service import ExportOptions, export_document
    if module_id not in PREVIEW_MODULES:
        raise PreviewError("이 문서 종류는 아직 미리보기를 준비하지 않았습니다.")
    md = sample_markdown(module_id, options)
    key = _key(module_id, md, options, official, template)
    hit = _cache_get(key)
    if hit is not None:
        return PreviewResult(hit.module_id, hit.pages, hit.total_pages, hit.template, hit.warnings, cached=True)
    t = ticket if ticket is not None else next_ticket()
    with _RUN_LOCK:
        if is_stale(t):
            raise Superseded()
        try:
            base = kordoc or Kordoc.locate(node_path)
        except ExporterError as e:
            raise PreviewError(_friendly(e)) from e
        k = _TicketKordoc(node=base.node, node_dir=base.node_dir, timeout_s=min(base.timeout_s, 30.0))
        k.ticket = t
        with tempfile.TemporaryDirectory(prefix="ueh-preview-") as d:
            work = Path(d)
            tpl: Path | None = None
            if template:
                tpl = work / "template.hwpx"
                tpl.write_bytes(template)
            try:
                res = export_document(md, work / "out", ExportOptions(
                    module_id=module_id, stem="preview", doc_kind=DOC_KIND.get(module_id), formats=["hwpx"],
                    template=tpl, official=official, total_row=options.total_row,
                    font=options.font_fallback or "신명조", plaintext=False,
                ), kordoc=k)
                pages: list[PreviewPage] = []
                total = 0
                for role, part in (("main", "본문"), ("attachment", "붙임")):
                    for f in res.files:
                        if f.format != "hwpx" or f.role != role:
                            continue
                        if is_stale(t):
                            raise Superseded()
                        svgs = k.render_svg(f.path, work / f"pages_{role}")
                        total += len(svgs)
                        for p in svgs:
                            if len(pages) < MAX_PAGES:
                                pages.append(PreviewPage(part=part, svg=p.read_text(encoding="utf-8")))
                warnings = sorted({_plain_warning(w) for f in res.files for w in f.warnings})
            except Superseded:
                raise
            except (ExporterError, ExportPrepError, OSError, ValueError) as e:
                raise PreviewError(_friendly(e)) from e
    out = PreviewResult(module_id, pages, total, template is not None, warnings)
    _cache_put(key, out)
    return out


def result_json(r: PreviewResult) -> dict:
    return {"module_id": r.module_id, "pages": [{"part": p.part, "svg": p.svg} for p in r.pages],
            "total_pages": r.total_pages, "template": r.template, "warnings": r.warnings, "cached": r.cached}


def parse_options(raw: str | None, base: BundleOptions) -> BundleOptions:
    """multipart 칸의 options JSON(없으면 base)."""
    if not raw:
        return base
    try:
        return BundleOptions.model_validate(json.loads(raw))
    except Exception as e:
        raise PreviewError("서식 규칙 값을 읽지 못했습니다.") from e
