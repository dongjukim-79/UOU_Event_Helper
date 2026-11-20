"""만족도조사(survey) — 문항 틀·응답 원본·집계·통계·출력(docs/stage5-design.md 3-3·6-4, 질문 24~27).

AI는 주관식 요약 하나뿐이고(app/attendee/survey_summarize.py), 나머지는 모두 코드다.

자리(질문 25):
- 응답 원본(주관식 포함)  private/survey/responses.json      SurveyResponsesFile — 개인정보로 다룬다(삭제 범위 private/survey)
- 요약 초안(사람 확정 전) private/survey/summary_draft.json   AI가 쓴 글(가림 뒤 결과지만 확정 전이라 private)
- 집계                    outputs/survey/summary.json         contracts.SurveySummary — **주관식 원문 없음**. 7단계 report·retro가 읽는다
- 표·그래프               outputs/survey/exports/             XLSX(문항별 표·빈도표·소속 구분별), Markdown 표, 막대 그래프 SVG·PNG
- 주관식 원문 표          private/outputs/survey/             XLSX('개인정보 포함 가능' 표시)

문항 id 규칙(웹 앱 Code.gs QID_SURVEY_RE `^[st][0-9]{1,2}$`, 가져온 응답 검증 validate.py):
- 5점 척도(scale5)는 `s1`…, 주관식(text)·하나 고르기(choice)는 `t1`…. validate.py가 `s` 열 값을 1~5로만 받으므로
  고르기 문항에 `s` id를 주면 가져올 때 격리된다 — 그래서 고르기도 `t`를 쓴다(input_findings가 오류로 잡는다).
- 낮게 고르면 이유 칸(low_reason)은 척도 문항만. 답 열은 `why_<id>`.

척도 값(3-3): 저장 값은 늘 1=가장 부정, 5=가장 긍정. 화면 라벨은 동의형(agree)·만족형(satisfy) 중 고른다.
라벨 세트·배치 방향을 바꿔도 값 방향은 하나다.

집계(질문 27):
- 문항별 n·평균·표준편차(표본, n−1)·1~5 빈도. 전체 평균 mean5 = 척도 문항 평균의 평균(5점 만점).
- 100점 환산: mean_over_5 = 평균 ÷ 5 × 100(기본), linear_1_5 = (평균 − 1) ÷ 4 × 100. 쓴 식을 score100_formula에 남긴다.
- 소속 구분별 {n, mean}(응답별 척도 평균의 평균). 응답 3명 미만 구분은 '3명 미만 구분'으로 합치고, 합쳐도 3명 미만이면 숨긴다.
- 응답률 = 응답 수 ÷ 출석자 수(명단 checked_in=True). 출석 반영 전(모두 None)이면 None.
- 반올림: 평균·표준편차 소수 둘째 자리, 100점 환산 첫째 자리, 응답률 셋째 자리(비율 0~1). 목표 달성은 반올림한 평균으로 판정.
  7단계(docs/stage7-design.md 1-3, 질문 22): 모두 **사사오입**(app.numbers.round_half_up, 0.8125 → 0.813). 응답률은
  읽을 때마다 다시 내므로(with_current_attendees) 바로 바뀌고, 평균·100점은 다시 집계할 때부터 바뀐다.

메타 요약(7단계 P-5, 질문 16): 다른 모듈(report·retro)은 reads_artifacts로 artifact_summary(folder) →
contracts.SurveyArtifactSummary만 읽는다(디스패처 app.artifacts_meta.read_artifact_meta). 주관식 원문·개별 응답·소속
구분별 값은 없다. summary_sha256은 집계 시각(computed_at)·검사(findings)·경고(warnings)를 뺀 해시다.
"""
from __future__ import annotations

import hashlib
import html
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.contracts import (RID_RE, Finding, FindingKind, FindingLevel, GroupStat, RosterFile, SurveyArtifactSummary,
                           SurveyInputs, SurveyQuestion, SurveyQuestionRank, SurveyQuestionStat, SurveySummary,
                           SurveyWarning)
from app.events.schema import Event
from app.numbers import ratio, round_half_up, to_decimal
from app.privacy import private_outputs_dir, survey_dir, survey_responses_path
from app.privacy.patterns import EMAIL_RE, PHONE_AREA_RE, PHONE_INTL_RE, PHONE_MOBILE_RE
from app.settings import write_atomic

MODULE = "survey"
INPUTS_FILE = "inputs.json"
SUMMARY_FILE = "summary.json"
EXPORTS_DIR = "exports"
DRAFT_FILE = "summary_draft.json"

# ---- 라벨 세트(값 1 → 5) ---------------------------------------------------------------------
LABEL_SETS: dict[str, tuple[str, str, str, str, str]] = {
    "agree": ("전혀 그렇지 않다", "그렇지 않다", "보통이다", "그렇다", "매우 그렇다"),
    "satisfy": ("매우 불만족", "불만족", "보통", "만족", "매우 만족"),
}

# ---- 문항 틀(질문 24) -------------------------------------------------------------------------
# 행사·세미나 기본 7문항: 척도 6 + ⑦ 주관식 두 칸
EVENT7: tuple[tuple[str, str], ...] = (
    ("scale5", "전반적으로 만족한다"),
    ("scale5", "내용이 행사 목적에 맞았다"),
    ("scale5", "내용 수준이 적절했다"),
    ("scale5", "사전 안내가 충분했다"),
    ("scale5", "장소와 진행 방식이 적절했다"),
    ("scale5", "다음에도 참여하거나 다른 사람에게 추천하겠다"),
    ("text", "좋았던 점"),
    ("text", "개선할 점"),
)
# 사업단형: 영역 묶음 + 종합 1문항. 0~100 종합 문항은 문항 종류(scale5·choice·text)에 없어 5점 종합 문항과
# 100점 환산으로 대신한다(구현 차이, 설계 3-3 끝).
UNIT_AREA: tuple[tuple[str, str, str], ...] = (
    ("프로그램 내용", "scale5", "프로그램 내용이 사업 목적에 맞았다"),
    ("프로그램 내용", "scale5", "프로그램 내용 수준이 적절했다"),
    ("운영", "scale5", "일정과 시간 운영이 적절했다"),
    ("운영", "scale5", "사전 안내와 현장 안내가 충분했다"),
    ("성과", "scale5", "역량 향상에 도움이 되었다"),
    ("성과", "scale5", "다음에도 이 사업의 프로그램에 참여하겠다"),
    ("종합", "scale5", "이 프로그램에 전반적으로 만족한다"),
    ("", "text", "좋았던 점"),
    ("", "text", "개선할 점"),
)
# 문항 은행 key → (종류, 문구)
BANK: dict[str, tuple[str, str]] = {
    "difficulty": ("scale5", "내용의 난이도가 적절했다"),
    "time": ("scale5", "행사 시간(길이)이 적절했다"),
    "material": ("scale5", "발표 자료·자료집이 도움이 되었다"),
    "qa": ("scale5", "질의응답과 소통 기회가 충분했다"),
    "venue": ("scale5", "장소 접근성과 시설이 편리했다"),
    "food": ("scale5", "다과·식사가 만족스러웠다"),
    "staff": ("scale5", "운영 인력의 안내가 친절했다"),
    "apply": ("scale5", "업무·연구·학업에 활용할 수 있겠다"),
    "next_topic": ("text", "앞으로 다루었으면 하는 주제"),
}
SESSION_GROUP = "세션"
MAX_QUESTIONS = 60          # 웹 앱 surveyQuestions_ 상한
WARN_QUESTIONS = 30         # 6-4 주의
LABEL_MAX = 120

# 세션별 문항(식순에서): 발표·세션으로 보는 행과 빼는 행
_SESSION_WORDS = re.compile(r"발표|강연|특강|강의|세션|토론|기조|주제|사례|워크숍|패널|실습|설명회|세미나|토크|대담|시연")
_SKIP_WORDS = re.compile(r"개회|폐회|개막|폐막|휴식|등록|접수|식사|오찬|만찬|중식|석식|다과|사진|기념촬영|인사|축사|환영사|"
                         r"격려사|시상|안내|이동|국민의례|내빈 소개|마무리")

# 주관식 문항 문구가 이름·연락처를 묻는 것처럼 보이는 낱말(6-4 주의, 익명 조사)
_ASKS_PERSONAL = re.compile(r"성명|이름|성함|연락처|전화|휴대폰|핸드폰|이메일|메일 주소|메일주소|학번|사번|주소")

# ---- 경고 기준(질문 27, 6-4) -----------------------------------------------------------------
MIN_RESPONSES = 5
MIN_RATE = 0.30
GROUP_MIN = 3
SMALL_GROUP_KEY = "3명 미만 구분"
NO_GROUP_KEY = "구분 안 함"
BURST_PER_MINUTE = 10       # 같은 1분 안 응답 수가 이 이상이면 정보
STRAIGHT_MIN_SCALES = 3     # 같은 값 반복 판정에 필요한 척도 답 수
STRAIGHT_RATIO = 0.5        # 모든 척도 같은 값 응답 비율이 이 이상이면 정보(응답 5건 이상일 때)

Formula = Literal["mean_over_5", "linear_1_5"]
FORMULA_TEXT: dict[str, str] = {"mean_over_5": "평균 ÷ 5 × 100", "linear_1_5": "(평균 − 1) ÷ 4 × 100"}

TEXT_MAX = 1000
GROUP_MAX = 40


class SurveyError(ValueError):
    """만족도 처리 오류(화면에 그대로 보일 한국어). findings가 있으면 함께 보인다(값은 넣지 않는다)."""

    def __init__(self, message: str, findings: list[Finding] | None = None):
        super().__init__(message)
        self.findings = findings or []


# =============================================================================
# 문항 틀
# =============================================================================

def _q(kind: str, label: str, *, group: str = "", source: str = "template", options: Sequence[str] = (),
       low_reason: bool = False) -> SurveyQuestion:
    return SurveyQuestion(id="", kind=kind, label=label[:LABEL_MAX], group=group, options=list(options),
                          low_reason=low_reason and kind == "scale5", source=source)


def is_session_row(title: str, topic: str = "", section: str = "") -> bool:
    """식순 한 행이 발표·세션인가(세션별 문항을 만들 행). 주제가 있으면 발표 행으로 본다."""
    if topic.strip():
        return True
    t = f"{title} {section}"
    if _SKIP_WORDS.search(title or ""):
        return False
    return bool(_SESSION_WORDS.search(t))


def session_questions(event: Event, *, presenter: bool = False) -> list[SurveyQuestion]:
    """식순(program)의 발표·세션 행마다 척도 1문항(질문 24). 발표자 이름은 기본으로 넣지 않는다.

    문구는 '{세션 제목} 세션이 유익했다'. 세션 제목은 주제(topic)가 있으면 주제, 없으면 순서 이름(title).
    presenter=True일 때만 '({발표자})'를 붙인다 — 사람 이름이 웹 앱 문항(국외 보관)으로 나가므로 기본 끔.
    """
    out: list[SurveyQuestion] = []
    seen: set[str] = set()
    for p in event.program:
        if not is_session_row(p.title, p.topic, p.section):
            continue
        name = re.sub(r"\s+", " ", (p.topic or p.title or "")).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if presenter and p.owner.strip():
            name = f"{name}({p.owner.strip()})"
        label = f"'{name[:80]}' 세션이 유익했다"
        out.append(_q("scale5", label, group=SESSION_GROUP, source="program"))
    return out


def bank_questions(keys: Iterable[str]) -> list[SurveyQuestion]:
    out = []
    for k in keys:
        if k not in BANK:
            raise SurveyError(f"문항 은행에 없는 문항입니다: {k}")
        kind, label = BANK[k]
        out.append(_q(kind, label, source="template"))
    return out


def template_questions(template: str) -> list[SurveyQuestion]:
    if template == "event7":
        return [_q(k, label) for k, label in EVENT7]
    if template == "unit_area":
        return [_q(k, label, group=g) for g, k, label in UNIT_AREA]
    if template == "custom":
        return []
    raise SurveyError(f"모르는 문항 틀입니다: {template}")


def assign_ids(questions: Iterable[SurveyQuestion]) -> list[SurveyQuestion]:
    """id를 규칙대로 다시 매긴다: 척도는 s1…, 주관식·고르기는 t1…(질문 순서대로). 척도 문항이 아니면 low_reason을 끈다."""
    s = t = 0
    out: list[SurveyQuestion] = []
    for q in questions:
        if q.kind == "scale5":
            s += 1
            qid = f"s{s}"
        else:
            t += 1
            qid = f"t{t}"
        out.append(q.model_copy(update={"id": qid, "low_reason": q.low_reason and q.kind == "scale5"}))
    return out


def build_questions(event: Event, template: str = "event7", *, session: bool = False, presenter: bool = False,
                    bank: Iterable[str] = ()) -> list[SurveyQuestion]:
    """틀 + (선택) 세션별 문항 + 문항 은행. 척도 문항 뒤·주관식 앞에 세션·은행 척도 문항을 끼운다."""
    base = template_questions(template)
    extra = (session_questions(event, presenter=presenter) if session else []) + bank_questions(bank)
    scales = [q for q in base if q.kind == "scale5"] + [q for q in extra if q.kind == "scale5"]
    others = [q for q in base if q.kind != "scale5"] + [q for q in extra if q.kind != "scale5"]
    return assign_ids(scales + others)


def default_inputs(event: Event, *, template: str = "event7", session: bool = False) -> SurveyInputs:
    return SurveyInputs(template=template, session_questions=session,
                        questions=build_questions(event, template, session=session))


def input_findings(inputs: SurveyInputs) -> list[Finding]:
    """문항 검사(6-4 첫 두 줄 + id 규칙). 척도 0개·문항 30개 초과는 config.gate_findings도 본다(올리기 관문)."""
    out: list[Finding] = []
    qs = inputs.questions
    if not [q for q in qs if q.kind == "scale5"]:
        out.append(Finding(level="오류", kind="응답 형식", message="척도(5점) 문항이 없습니다."))
    if len(qs) > MAX_QUESTIONS:
        out.append(Finding(level="오류", kind="응답 형식", message=f"문항이 {MAX_QUESTIONS}개를 넘어 웹 앱에 올릴 수 없습니다."))
    elif len(qs) > WARN_QUESTIONS:
        out.append(Finding(level="주의", kind="응답 형식", message=f"문항이 {WARN_QUESTIONS}개를 넘습니다. 응답률이 떨어질 수 있습니다."))
    ids = [q.id for q in qs]
    bad_id = [q for q in qs if not re.fullmatch(r"s\d{1,2}" if q.kind == "scale5" else r"t\d{1,2}", q.id or "")]
    if bad_id or len(set(ids)) != len(ids):
        out.append(Finding(level="오류", kind="응답 형식",
                           message="문항 번호가 규칙(척도 s1…, 주관식·고르기 t1…, 겹침 없음)과 다릅니다. [번호 다시 매기기]를 누르세요."))
    for q in qs:
        if q.kind == "choice" and not [o for o in q.options if o.strip()]:
            out.append(Finding(level="오류", kind="응답 형식", message=f"고르기 문항 '{q.label[:30]}'에 선택지가 없습니다."))
        if q.kind in ("text", "choice") and _ASKS_PERSONAL.search(q.label):
            out.append(Finding(level="주의", kind="응답 형식",
                               message=f"문항 '{q.label[:30]}'이 이름·연락처를 묻는 것처럼 보입니다. 익명 조사이니 묻지 마세요."))
    if not [g for g in inputs.groups if g.strip()]:
        out.append(Finding(level="주의", kind="응답 형식", message="소속 구분 선택지가 없습니다. 구분별 결과를 낼 수 없습니다."))
    return out


def scale_label(label_set: str, value: int) -> str:
    return LABEL_SETS[label_set][value - 1]


# =============================================================================
# 응답 원본(private/survey/responses.json)
# =============================================================================

Answer = int | str


class SurveyResponse(BaseModel):
    """응답 한 건. rid는 웹 앱 접수 번호(RID_RE) 또는 파일 행에서 지은 같은 꼴의 값('f' + 해시 21자)."""
    rid: str = Field(pattern=RID_RE.pattern)
    source: Literal["webapp", "file"] = "webapp"
    seq: int | None = None
    at: datetime | None = None
    group: str = Field(default="", max_length=GROUP_MAX)
    answers: dict[str, Answer] = Field(default_factory=dict)   # s*→1~5, t*·why_s*→글


class SurveyImportRecord(BaseModel):
    """가져오기 한 번의 기록(값 없음)."""
    at: datetime
    source: Literal["webapp", "file"]
    added: int = 0
    duplicates: int = 0
    quarantined: int = 0
    test_rows: int = 0


class SurveyResponsesFile(BaseModel):
    version: int = 1
    page_id: str = ""
    responses: list[SurveyResponse] = Field(default_factory=list)
    imports: list[SurveyImportRecord] = Field(default_factory=list)


def read_responses(folder: Path) -> SurveyResponsesFile:
    path = survey_responses_path(folder)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return SurveyResponsesFile()
    except (OSError, UnicodeDecodeError) as e:
        raise SurveyError("만족도 응답 파일(private/survey/responses.json)을 읽을 수 없습니다") from e
    try:
        return SurveyResponsesFile.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise SurveyError("만족도 응답 파일(private/survey/responses.json)이 손상됐습니다") from e


def write_responses(folder: Path, data: SurveyResponsesFile) -> None:
    path = survey_responses_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, data.model_dump_json(indent=1) + "\n", mode=0o600)


def merge_responses(folder: Path, new: Iterable[SurveyResponse], *, source: Literal["webapp", "file"], now: datetime,
                    quarantined: int = 0, test_rows: int = 0, page_id: str = "") -> SurveyImportRecord:
    """새 응답을 rid로 겹침 없이 더한다(같은 rid는 처음 것을 둔다). 가져오기 기록을 남긴다."""
    data = read_responses(folder)
    have = {r.rid for r in data.responses}
    added = dups = 0
    for r in new:
        if r.rid in have:
            dups += 1
            continue
        have.add(r.rid)
        data.responses.append(r)
        added += 1
    rec = SurveyImportRecord(at=now, source=source, added=added, duplicates=dups, quarantined=quarantined,
                             test_rows=test_rows)
    data.imports.append(rec)
    if page_id and not data.page_id:
        data.page_id = page_id
    write_responses(folder, data)
    return rec


def from_validated(validated, inputs: SurveyInputs) -> tuple[list[SurveyResponse], int]:
    """웹 앱 export 한 쪽(validate.ValidatedExport, kind='survey') → 응답 목록과 시험 행 수.

    시험 행(test=1)은 집계에서 빼므로 돌려주지 않는다(질문 22). 지금 올라 있는 문항에 없는 열은 버린다.
    """
    if getattr(validated, "kind", None) != "survey":
        raise SurveyError("만족도 응답이 아닙니다")
    kinds = {q.id: q.kind for q in inputs.questions}
    out: list[SurveyResponse] = []
    tests = 0
    for row in validated.rows:
        if row.test:
            tests += 1
            continue
        answers: dict[str, Answer] = {}
        for col, v in row.values.items():
            if not v:
                continue
            if re.fullmatch(r"s\d{1,2}", col) and kinds.get(col) == "scale5":
                answers[col] = int(v)
            elif re.fullmatch(r"why_s\d{1,2}", col) and kinds.get(col[4:]) == "scale5":
                answers[col] = v[:TEXT_MAX]
            elif re.fullmatch(r"t\d{1,2}", col) and col in kinds:
                answers[col] = v[:TEXT_MAX]
        out.append(SurveyResponse(rid=row.rid, source="webapp", seq=row.seq, at=row.at,
                                  group=row.values.get("group", "")[:GROUP_MAX], answers=answers))
    return out, tests


def ingest_webapp(folder: Path, event: Event, inputs: SurveyInputs, pages: Iterable[Any], *, now: datetime,
                  attendees: int | None | Literal["roster"] = "roster",
                  write_summary: bool = True) -> tuple[SurveySummary, list[str], int]:
    """웹 앱에서 가져온 쪽들(validate.ValidatedExport, kind='survey')을 응답 원본에 더하고 집계를 다시 낸다.

    pull 작업(통합 갈래)이 부른다. 돌려주는 것: (집계, 구글 쪽에서 지울 rid 목록, 시험 행 수).
    지울 rid는 검증을 지난 행 전부(시험 행·이미 가져온 겹친 행 포함)다. 격리된 행('형식 오류')은 로컬에 없으므로
    지우지 않는다(사람이 확인하거나 삭제 기한에 웹 앱이 지운다, 2-9).
    """
    pages = list(pages)
    new: list[SurveyResponse] = []
    purge: list[str] = []
    tests = quarantined = 0
    for page in pages:
        rows, t = from_validated(page, inputs)
        new += rows
        tests += t
        quarantined += len(page.quarantined)
        purge += [r.rid for r in page.rows]
    merge_responses(folder, new, source="webapp", now=now, quarantined=quarantined, test_rows=tests,
                    page_id=inputs.page_id)
    summary = refresh_summary(folder, event, inputs, now=now, attendees=attendees, write=write_summary)
    return summary, list(dict.fromkeys(purge)), tests


# =============================================================================
# 집계
# =============================================================================

def count_attendees(roster: RosterFile | None) -> int | None:
    """응답률 분모: 명단에서 checked_in=True인 사람 수. 출석 반영 전(모두 None)이면 None."""
    if roster is None or not roster.attendees:
        return None
    if all(a.checked_in is None for a in roster.attendees):
        return None
    return sum(1 for a in roster.attendees if a.checked_in is True)


def score100(mean5: float | None, formula: str) -> float | None:
    """100점 환산(질문 27). 십진으로 계산해 사사오입(질문 22) — (3.01 − 1) ÷ 4 × 100 = 50.25 → 50.3."""
    if formula not in ("mean_over_5", "linear_1_5"):
        raise SurveyError(f"모르는 100점 환산식입니다: {formula}")
    m = to_decimal(mean5)
    if m is None:
        return None
    v = m / 5 * 100 if formula == "mean_over_5" else (m - 1) / 4 * 100
    return round_half_up(v, 1)


def _scale_values(r: SurveyResponse, scale_ids: Sequence[str]) -> list[int]:
    out = []
    for qid in scale_ids:
        v = r.answers.get(qid)
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 5:
            out.append(v)
    return out


def _r(v: float | None, nd: int) -> float | None:
    """사사오입(질문 22 — 파이썬 round는 은행가 반올림이라 0.8125가 0.812가 된다)."""
    return round_half_up(v, nd)


def question_stats(inputs: SurveyInputs, responses: Sequence[SurveyResponse]) -> list[SurveyQuestionStat]:
    out: list[SurveyQuestionStat] = []
    for q in inputs.questions:
        if q.kind == "scale5":
            vals = [v for r in responses if isinstance(v := r.answers.get(q.id), int) and 1 <= v <= 5]
            freq = [sum(1 for v in vals if v == k) for k in range(1, 6)]
            why = sum(1 for r in responses if isinstance(r.answers.get(f"why_{q.id}"), str) and r.answers[f"why_{q.id}"].strip())
            out.append(SurveyQuestionStat(id=q.id, n=len(vals), mean=_r(statistics.fmean(vals), 2) if vals else None,
                                          sd=_r(statistics.stdev(vals), 2) if len(vals) >= 2 else None,
                                          freq=freq, text_count=why))
        elif q.kind == "choice":
            vals = [r.answers.get(q.id) for r in responses if isinstance(r.answers.get(q.id), str)]
            freq = [sum(1 for v in vals if v == o) for o in q.options]
            out.append(SurveyQuestionStat(id=q.id, n=sum(freq), freq=freq))
        else:
            texts = [r for r in responses if isinstance(r.answers.get(q.id), str) and r.answers[q.id].strip()]
            out.append(SurveyQuestionStat(id=q.id, n=len(texts), text_count=len(texts)))
    return out


def _mean5(inputs: SurveyInputs, responses: Sequence[SurveyResponse]) -> float | None:
    """전체 평균 = 척도 문항 평균의 평균(반올림 전 값으로)."""
    means = []
    for q in inputs.questions:
        if q.kind != "scale5":
            continue
        vals = [v for r in responses if isinstance(v := r.answers.get(q.id), int) and 1 <= v <= 5]
        if vals:
            means.append(statistics.fmean(vals))
    return statistics.fmean(means) if means else None


def group_stats(inputs: SurveyInputs, responses: Sequence[SurveyResponse]) -> tuple[dict[str, GroupStat], int]:
    """소속 구분별 {n, mean}. 3명 미만 구분은 합치고, 합쳐도 3명 미만이면 숨긴다. (결과, 숨긴 응답 수)."""
    scale_ids = [q.id for q in inputs.questions if q.kind == "scale5"]
    per: dict[str, list[float]] = {}
    for r in responses:
        key = (r.group or "").strip() or NO_GROUP_KEY
        vals = _scale_values(r, scale_ids)
        per.setdefault(key, [])
        if vals:
            per[key].append(statistics.fmean(vals))
    counts = Counter(((r.group or "").strip() or NO_GROUP_KEY) for r in responses)
    out: dict[str, GroupStat] = {}
    small_n = 0
    small_means: list[float] = []
    for key in sorted(counts, key=lambda k: (_group_order(inputs, k), k)):
        n = counts[key]
        if n < GROUP_MIN:
            small_n += n
            small_means += per.get(key, [])
            continue
        m = per.get(key, [])
        out[key] = GroupStat(n=n, mean=_group_mean(m))
    hidden = 0
    if small_n >= GROUP_MIN:
        out[SMALL_GROUP_KEY] = GroupStat(n=small_n, mean=_group_mean(small_means))
    else:
        hidden = small_n
    return out, hidden


def _group_mean(means: list[float]) -> float | None:
    """구분 평균. 응답 수(n)가 3명 이상이어도 척도에 답한 사람이 3명 미만이면 평균을 내지 않는다 — 1~2명의 점수가
    그대로 드러난다."""
    return _r(statistics.fmean(means), 2) if len(means) >= GROUP_MIN else None


def _group_order(inputs: SurveyInputs, key: str) -> int:
    try:
        return inputs.groups.index(key)
    except ValueError:
        return len(inputs.groups) + (1 if key == NO_GROUP_KEY else 0)


def _has_contact_shape(text: str) -> bool:
    return any(p.search(text or "") for p in (EMAIL_RE, PHONE_MOBILE_RE, PHONE_AREA_RE, PHONE_INTL_RE))


def text_answers(inputs: SurveyInputs, responses: Sequence[SurveyResponse]) -> list[tuple[str, str]]:
    """(문항 id, 글) — 주관식·낮은 점수 이유. 화면 원문 목록과 요약 입력이 같은 것을 쓴다."""
    out: list[tuple[str, str]] = []
    for q in inputs.questions:
        if q.kind == "text":
            out += [(q.id, r.answers[q.id]) for r in responses
                    if isinstance(r.answers.get(q.id), str) and r.answers[q.id].strip()]
        elif q.kind == "scale5" and q.low_reason:
            k = f"why_{q.id}"
            out += [(k, r.answers[k]) for r in responses if isinstance(r.answers.get(k), str) and r.answers[k].strip()]
    return out


def attendance_findings(n: int, attendees: int | None) -> list[Finding]:
    """응답률(분모 = 출석자 수)에 달린 검사. 출석 반영이 바뀌면 저장한 집계에서 이것만 바꿔 끼운다."""
    out: list[Finding] = []
    rate = (n / attendees) if attendees else None
    if attendees is None:
        out.append(Finding(level="정보", kind="응답 적음", message="당일 출석 반영 뒤 응답률이 나옵니다(응답률 분모는 출석자 수)."))
    if n > (attendees or 0) and attendees is not None:
        out.append(Finding(level="주의", kind="응답 적음",
                           message=f"응답 수({n}건)가 출석자 수({attendees}명)보다 많습니다. 부풀리기 의심 — 결과보고에 쓰기 전에 확인하세요."))
    if n < MIN_RESPONSES or (rate is not None and rate < MIN_RATE):
        out.append(Finding(level="주의", kind="응답 적음", message="주의: 응답이 적어 결과보고 지표로 쓰기 어렵습니다"
                           f"(응답 {n}건{'' if rate is None else f', 응답률 {ratio(n * 100, attendees, 1):.1f}%'}; 기준 {MIN_RESPONSES}건·{int(MIN_RATE * 100)}%)."))
    return out


def summary_findings(inputs: SurveyInputs, responses: Sequence[SurveyResponse], attendees: int | None,
                     hidden_groups: int, by_group: dict[str, GroupStat],
                     imports: Sequence[SurveyImportRecord] = ()) -> list[Finding]:
    """6-4 집계 검사. 메시지에 응답 값·글은 넣지 않는다(건수만)."""
    out: list[Finding] = []

    def add(level: FindingLevel, kind: FindingKind, msg: str) -> None:
        out.append(Finding(level=level, kind=kind, message=msg))

    n = len(responses)
    out += attendance_findings(n, attendees)
    small = [k for k, g in by_group.items() if k == SMALL_GROUP_KEY]
    if small or hidden_groups:
        add("정보", "응답 적음", "응답 3명 미만인 소속 구분은 평균을 내지 않고 합쳤습니다"
            + (f"(합쳐도 3명 미만이라 {hidden_groups}건은 구분별 표에서 숨김)." if hidden_groups else "."))
    # 몰림·같은 값(정보)
    minutes = Counter(r.at.astimezone(timezone.utc).strftime("%Y%m%d%H%M") for r in responses if r.at is not None)
    peak = max(minutes.values(), default=0)
    if peak >= BURST_PER_MINUTE:
        add("정보", "확인 필요", f"같은 1분 안에 응답 {peak}건이 몰렸습니다. 폐회 직후라면 자연스럽지만, 아니라면 확인하세요.")
    scale_ids = [q.id for q in inputs.questions if q.kind == "scale5"]
    eligible = [v for r in responses if len(v := _scale_values(r, scale_ids)) >= STRAIGHT_MIN_SCALES]
    straight = sum(1 for v in eligible if len(set(v)) == 1)
    if n >= MIN_RESPONSES and eligible and straight / len(eligible) >= STRAIGHT_RATIO:
        add("정보", "확인 필요", f"모든 척도 문항에 같은 값을 고른 응답이 {straight}건({straight / len(eligible) * 100:.0f}%)입니다.")
    contact = sum(1 for _, t in text_answers(inputs, responses) if _has_contact_shape(t))
    if contact:
        add("주의", "확인 필요", f"주관식 원문 {contact}건에 전화·이메일 형태가 있습니다. 요약 전에 가리고, 원문 표는 개인정보로 다루세요.")
    q_bad = sum(i.quarantined for i in imports)
    if q_bad:
        add("주의", "응답 형식", f"형식이 맞지 않아 따로 둔 응답이 모두 {q_bad}건 있습니다(척도 값 1~5 밖 등).")
    return out


def compute_summary(inputs: SurveyInputs, responses: Sequence[SurveyResponse], *, now: datetime,
                    attendees: int | None, formula: Formula = "mean_over_5", free_text_summary: str = "",
                    imports: Sequence[SurveyImportRecord] = ()) -> SurveySummary:
    responses = list(responses)
    n = len(responses)
    m5 = _mean5(inputs, responses)
    mean5 = _r(m5, 2)
    by_group, hidden = group_stats(inputs, responses)
    rate = ratio(n, attendees, 3)
    target_met = (mean5 >= inputs.target_score) if (inputs.target_score is not None and mean5 is not None) else None
    return SurveySummary(
        computed_at=now, responses=n, attendees=attendees, response_rate=rate, mean5=mean5,
        score100=score100(mean5, formula), score100_formula=formula, by_group=by_group,
        questions=question_stats(inputs, responses), target_met=target_met, free_text_summary=free_text_summary,
        findings=summary_findings(inputs, responses, attendees, hidden, by_group, imports))


# ---- 파일 ---------------------------------------------------------------------------------

def outputs_dir(folder: Path) -> Path:
    return Path(folder) / "outputs" / MODULE


def inputs_path(folder: Path) -> Path:
    return outputs_dir(folder) / INPUTS_FILE


def summary_path(folder: Path) -> Path:
    return outputs_dir(folder) / SUMMARY_FILE


def exports_dir(folder: Path) -> Path:
    return outputs_dir(folder) / EXPORTS_DIR


def draft_path(folder: Path) -> Path:
    return survey_dir(folder) / DRAFT_FILE


def read_inputs(folder: Path) -> SurveyInputs:
    """outputs/survey/inputs.json. 없으면 기본값(문항 없음 — 화면이 default_inputs로 제안)."""
    try:
        raw = inputs_path(folder).read_text(encoding="utf-8")
    except FileNotFoundError:
        return SurveyInputs()
    except (OSError, UnicodeDecodeError) as e:
        raise SurveyError("만족도 입력 파일을 읽을 수 없습니다") from e
    try:
        return SurveyInputs.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise SurveyError("만족도 입력 파일(outputs/survey/inputs.json)이 손상됐습니다") from e


def read_summary(folder: Path) -> SurveySummary | None:
    try:
        raw = summary_path(folder).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise SurveyError("만족도 집계 파일을 읽을 수 없습니다") from e
    try:
        return SurveySummary.model_validate_json(raw)
    except (ValueError, ValidationError) as e:
        raise SurveyError("만족도 집계 파일(outputs/survey/summary.json)이 손상됐습니다") from e


def write_summary(folder: Path, summary: SurveySummary) -> None:
    path = summary_path(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, summary.model_dump_json(indent=2) + "\n")


def roster_attendees(folder: Path) -> int | None:
    """응답률 분모. 명단이 있으면 명단에서 센다. 7단계 P-8(docs/stage7-design.md 2-3): 명단 파일이 없으면
    (개인정보 삭제 뒤) 비개인 집계 outputs/attendance_counts.json의 출석 수를 쓴다 — 삭제가 응답률을 지우지 않게."""
    from app.roster import counts as attendance_counts
    from app.roster import store as roster_store
    roster = roster_store.read_optional(folder)
    if roster is None:
        return attendance_counts.checked_in(folder)
    return count_attendees(roster)


def refresh_summary(folder: Path, event: Event, inputs: SurveyInputs | None = None, *, now: datetime,
                    attendees: int | None | Literal["roster"] = "roster", formula: Formula | None = None,
                    write: bool = True) -> SurveySummary:
    """응답 원본 + 지금 문항 + 명단 출석 수로 집계를 다시 낸다. 앞 집계의 환산식·확정 요약은 이어 쓴다."""
    inputs = inputs if inputs is not None else read_inputs(folder)
    data = read_responses(folder)
    prev = read_summary(folder)
    att = roster_attendees(folder) if attendees == "roster" else attendees
    s = compute_summary(inputs, data.responses, now=now, attendees=att,
                        formula=formula or (prev.score100_formula if prev else "mean_over_5"),
                        free_text_summary=prev.free_text_summary if prev else "", imports=data.imports)
    if write:
        write_summary(folder, s)
    return s


def with_current_attendees(saved: SurveySummary, attendees: int | None) -> SurveySummary:
    """저장한 집계의 응답률 분모만 지금 출석 수로 바꾼다(응답 원본을 지운 뒤에도 쓸 수 있게 응답 통계는 그대로).

    응답률은 저장값이 아니라 여기서 늘 다시 낸다 — 반올림 규칙이 바뀌면(질문 22) 저장한 집계도 읽을 때 바로 맞는다.
    """
    rate = ratio(saved.responses, attendees, 3)
    if saved.attendees == attendees:
        return saved if saved.response_rate == rate else saved.model_copy(update={"response_rate": rate})
    old = {(f.level, f.kind, f.message) for f in attendance_findings(saved.responses, saved.attendees)}
    rest = [f for f in saved.findings if (f.level, f.kind, f.message) not in old]
    return saved.model_copy(update={"attendees": attendees, "response_rate": rate,
                                    "findings": attendance_findings(saved.responses, attendees) + rest})


def current_summary(folder: Path) -> SurveySummary | None:
    """저장한 집계 + 지금 명단 출석 수(응답을 가져온 뒤 출석 반영이 바뀌어도 응답률이 맞게)."""
    saved = read_summary(folder)
    if saved is None:
        return None
    try:
        att = roster_attendees(folder)
    except Exception:      # noqa: BLE001 — 명단을 못 읽으면 저장한 값 그대로
        return saved
    return with_current_attendees(saved, att)


def report_summary(folder: Path) -> SurveySummary | None:
    """7단계(report·retro, 외부 모델 허용 기본값)가 읽는 통계 계약. summary.json + 지금 출석 수로 맞춘 응답률
    (주관식 원문 없음, 2-11).

    3명 미만 구분 평균은 by_group에 없다. free_text_summary는 확정 때 이름·연락처 검사를 지난 글뿐이다.
    """
    return current_summary(folder)


# =============================================================================
# 메타 요약(7단계 P-5, docs/stage7-design.md 2-1·6-1, 질문 9·16)
# =============================================================================

RANK_TOP = 2        # 문항 상대 구분: 높음 2·낮음 2(질문 9)


def question_ranks(summary: SurveySummary, inputs: SurveyInputs) -> list[SurveyQuestionRank]:
    """척도 문항별 평균과 **코드가 계산한 상대 구분**(높음·중간·낮음). AI에는 label·group만 준다(질문 9 (a)).

    - 평균이 있는 척도 문항을 평균으로 줄 세워 위 k개를 '높음', 아래 k개를 '낮음'으로 한다(k = min(2, 문항 수 // 2)).
    - 경계에 같은 평균이 걸치면(예: 높음 둘째와 중간 첫째가 같음) 그 값의 문항은 모두 '중간'으로 둔다 — 같은 점수를
      한쪽만 '높음'이라 부르지 않게. 모든 평균이 같으면 모두 '중간'.
    - 평균이 없는 문항(응답 0)은 '중간'. 문항 순서는 문항 틀(inputs) 순서, 틀에서 빠진 집계 문항은 집계 순서로 뒤에.
    """
    label = {q.id: q.label for q in inputs.questions}
    kinds = {q.id: q.kind for q in inputs.questions}
    order = {q.id: i for i, q in enumerate(inputs.questions)}
    stats = [st for st in summary.questions if kinds.get(st.id, "scale5" if st.id.startswith("s") else "") == "scale5"]
    stats.sort(key=lambda st: order.get(st.id, len(order) + summary.questions.index(st)))
    rated = [st for st in stats if st.mean is not None]
    k = min(RANK_TOP, len(rated) // 2)
    high: set[str] = set()
    low: set[str] = set()
    if k:
        desc = sorted(rated, key=lambda st: -st.mean)   # 안정 정렬: 같은 평균은 문항 순서
        top, rest_h = desc[:k], desc[k:]
        high = {st.id for st in top if st.mean > max(r.mean for r in rest_h)}
        asc = sorted(rated, key=lambda st: st.mean)
        bottom, rest_l = asc[:k], asc[k:]
        low = {st.id for st in bottom if st.mean < min(r.mean for r in rest_l)} - high
    return [SurveyQuestionRank(id=st.id, label=label.get(st.id, st.id), mean=st.mean,
                               group="높음" if st.id in high else "낮음" if st.id in low else "중간")
            for st in stats]


def summary_warnings(summary: SurveySummary) -> list[SurveyWarning]:
    """5단계 경고 승계(2-3, 5단계 설계 344·561행): 응답 수 > 출석 = '부풀리기 의심', 응답 < 5 또는 응답률 < 30% = '응답 적음'."""
    out: list[SurveyWarning] = []
    n, att = summary.responses, summary.attendees
    if att is not None and n > att:
        out.append("부풀리기 의심")
    rate = (n / att) if att else None
    if n < MIN_RESPONSES or (rate is not None and rate < MIN_RATE):
        out.append("응답 적음")
    return out


def artifact_summary(folder: Path) -> SurveyArtifactSummary:
    """reads_artifacts로 만족도를 읽는 모듈(report·retro)에 주는 메타 요약(app.artifacts_meta.read_artifact_meta가 부른다).

    원천은 report_summary(folder)(= summary.json + 지금 출석 수로 다시 낸 응답률)와 문항 틀(이름·목표 점수).
    - 집계가 없으면 빈 요약(summary_sha256=None — 결과보고 '만족도 없음').
    - 집계 파일이 깨졌으면 빈 요약 + 원래 바이트 해시(바뀜은 알 수 있게).
    - 문항 틀이 깨졌으면 기본 틀로 본다(문항 이름은 id, 목표 점수 없음) — 집계는 그대로 낸다.
    - 목표 달성(target_met)은 지금 문항 틀의 목표 점수와 집계 5점 평균으로 다시 판정한다(목표를 나중에 고쳐도 맞게).
    - 해시: computed_at·findings는 요약에 없고, warnings는 해시 밖(app.artifacts_meta.HASH_EXCLUDE). 같은 응답으로
      다시 집계하면 해시가 같고, 응답이 늘거나 출석 수가 바뀌어 응답률이 바뀌면 해시가 바뀐다.
    """
    from app.artifacts_meta import broken_digest, read_bytes, with_digest
    folder = Path(folder)
    raw = read_bytes(summary_path(folder))
    if raw is None:
        return SurveyArtifactSummary()
    try:
        s = report_summary(folder)
    except SurveyError:
        return broken_digest(SurveyArtifactSummary(), raw)
    if s is None:
        return SurveyArtifactSummary()
    try:
        inputs = read_inputs(folder)
    except SurveyError:
        inputs = SurveyInputs()
    return with_digest(SurveyArtifactSummary(
        responses=s.responses, attendees=s.attendees, response_rate=s.response_rate, mean5=s.mean5,
        score100=s.score100, score100_formula=s.score100_formula, target_score=inputs.target_score,
        target_met=(s.mean5 >= inputs.target_score) if (inputs.target_score is not None and s.mean5 is not None) else None, questions=question_ranks(s, inputs), free_text_summary=s.free_text_summary,
        warnings=summary_warnings(s)))


# =============================================================================
# 주관식 요약 확정(질문 26, 6-4 마지막에서 둘째 줄)
# =============================================================================

def summary_leak_findings(text: str, names: Iterable[str]) -> list[Finding]:
    """확정하려는 요약에 명단 이름·전화·이메일 형태가 있으면 오류(값은 메시지에 넣지 않는다)."""
    from app.llm.masking import name_pattern
    out: list[Finding] = []
    pat = name_pattern(n for n in names if n and len(n.strip()) >= 2)
    if pat is not None and pat.search(text or ""):
        out.append(Finding(level="오류", kind="확인 필요", message="요약에 명단·행사 관련 사람 이름이 있습니다. 지운 뒤 확정하세요."))
    if any(p.search(text or "") for p in (PHONE_MOBILE_RE, PHONE_AREA_RE, PHONE_INTL_RE)):
        out.append(Finding(level="오류", kind="확인 필요", message="요약에 전화번호 형태가 있습니다. 지운 뒤 확정하세요."))
    if EMAIL_RE.search(text or ""):
        out.append(Finding(level="오류", kind="확인 필요", message="요약에 이메일 형태가 있습니다. 지운 뒤 확정하세요."))
    return out


SUMMARY_MAX = 1500


def confirm_free_text(folder: Path, event: Event, text: str, names: Iterable[str], *, now: datetime) -> SurveySummary:
    """사람이 고친 요약을 확정해 summary.json에 넣는다. 이름·연락처 형태가 있으면 SurveyError(저장 안 함)."""
    text = unicodedata.normalize("NFC", (text or "").replace("\r\n", "\n")).strip()
    if len(text) > SUMMARY_MAX:
        raise SurveyError(f"요약이 {SUMMARY_MAX}자를 넘습니다.")
    bad = summary_leak_findings(text, names)
    if bad:
        raise SurveyError("요약에 이름·연락처가 남아 있어 확정하지 않았습니다.", bad)
    s = read_summary(folder) or refresh_summary(folder, event, now=now, write=False)
    s = s.model_copy(update={"free_text_summary": text})
    write_summary(folder, s)
    return s


def summary_names(event: Event, folder: Path) -> list[str]:
    """확정 검사·요약 가림에 쓰는 이름 사전(2단계 가림 사전 + 명단 이름, pipeline.names.mask_names)."""
    from app.docs.store import read_names
    from app.pipeline.names import mask_names
    from app.roster import store as roster_store
    return mask_names(event, read_names(folder), roster_store.read_optional(folder))


# =============================================================================
# 파일 가져오기(결정 34 — 구글폼·네이버폼·종이 설문 입력 CSV·XLSX)
# =============================================================================

DROP = "버림"
GROUP_TARGET = "group"
AT_TARGET = "at"
_CIRCLED = {"①": 1, "②": 2, "③": 3, "④": 4, "⑤": 5}
_GROUP_HEADS = ("소속구분", "응답자구분", "구분", "소속", "신분")
_AT_HEADS = ("타임스탬프", "timestamp", "제출시각", "제출일시", "응답일시", "응답시간", "제출시간")
_NORM = re.compile(r"[\s_·.()\[\]{}/\-:?？!,'\"<>~①-⑳0-9]")


class FileColumn(BaseModel):
    key: str                                    # 열 key(엑셀 A·B…, CSV 1·2…)
    label: str                                  # 머리 글
    samples: list[str] = Field(default_factory=list)   # 앞 몇 행 값(로컬 화면 전용, 20자)


class FileQuarantine(BaseModel):
    row: int                                    # 파일 행 번호(1부터)
    column: str                                 # 열 key
    reason: str                                 # '척도 값 1~5 밖' 등(값은 넣지 않는다)


class SurveyImportPreview(BaseModel):
    """POST …/pages/survey/import(·/preview) 응답. 원본은 행사 폴더 밖 staging(3단계와 같은 곳, 24시간)."""
    import_id: str
    sheets: list[str]
    sheet: str
    header_row: int
    columns: list[FileColumn]
    mapping: dict[str, str]                     # 열 key → 문항 id | 'group' | 'at' | '버림'
    rows: int                                   # 데이터 행 수(빈 행 제외)
    valid: int
    quarantined: list[FileQuarantine] = Field(default_factory=list)
    dropped_answers: int = 0                    # 고르기 선택지 밖 등으로 버린 답 수(행은 남김)
    unmapped_questions: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class SurveyImportMapping(BaseModel):
    mapping: dict[str, str] = Field(default_factory=dict)   # 비우면 다시 추정
    sheet: str | None = None
    header_row: int | None = Field(default=None, ge=1, le=50)


def _norm(s: str) -> str:
    return _NORM.sub("", unicodedata.normalize("NFKC", s or "")).lower()


def guess_mapping(labels: Sequence[tuple[str, str]], inputs: SurveyInputs) -> dict[str, str]:
    """(열 key, 머리 글) → 대응 추정. 머리 글이 문항 문구와 같거나 서로 품으면 그 문항(4자 이상), 소속·구분 → group,
    타임스탬프 → at, 나머지는 '버림'(이름·연락처 같은 열은 저장하지 않는다)."""
    out: dict[str, str] = {}
    used: set[str] = set()
    qnorm = [(q.id, _norm(q.label)) for q in inputs.questions]
    for key, label in labels:
        h = _norm(label)
        target = DROP
        if h:
            exact = [qid for qid, ql in qnorm if ql and ql == h and qid not in used]
            part = [qid for qid, ql in qnorm if len(ql) >= 4 and len(h) >= 4 and (ql in h or h in ql) and qid not in used]
            if exact or part:
                target = (exact or part)[0]
            elif any(w in h for w in _AT_HEADS) and AT_TARGET not in used:
                target = AT_TARGET
            elif any(_norm(w) in h for w in _GROUP_HEADS) and GROUP_TARGET not in used and len(h) <= 12:
                target = GROUP_TARGET
        if target != DROP:
            used.add(target)
        out[key] = target
    return out


def check_mapping(mapping: dict[str, str], keys: Iterable[str], inputs: SurveyInputs) -> dict[str, str]:
    keys = list(keys)
    valid = {q.id for q in inputs.questions} | {GROUP_TARGET, AT_TARGET, DROP}
    seen: set[str] = set()
    out: dict[str, str] = {}
    for k in keys:
        t = mapping.get(k, DROP)
        if t not in valid:
            raise SurveyError("열 대응에 없는 문항이 있습니다. 문항을 바꿨다면 대응을 다시 고르세요.")
        if t != DROP:
            if t in seen:
                raise SurveyError("한 문항에 열 두 개를 대응할 수 없습니다.")
            seen.add(t)
        out[k] = t
    unknown = set(mapping) - set(keys)
    if unknown:
        raise SurveyError("파일에 없는 열이 대응에 있습니다.")
    return out


def parse_scale(value: str) -> int | None | Literal[False]:
    """척도 칸 값 → 1~5. 빈 칸은 None, 읽을 수 없거나 범위 밖이면 False."""
    v = unicodedata.normalize("NFKC", (value or "")).strip()
    if not v:
        return None
    if value.strip() in _CIRCLED:
        return _CIRCLED[value.strip()]
    v2 = v.removesuffix("점").strip()
    if re.fullmatch(r"\d+(?:\.0+)?", v2):
        n = int(float(v2))
        return n if 1 <= n <= 5 else False
    flat = re.sub(r"\s+", "", v)
    for labels in LABEL_SETS.values():
        for i, lab in enumerate(labels):
            if re.sub(r"\s+", "", lab) == flat:
                return i + 1
    m = re.match(r"^([1-5])\s*[.)\-:]\s*\S", v)       # '5. 매우 그렇다'
    if m:
        return int(m.group(1))
    return False


def _parse_at(v: str) -> datetime | None:
    s = (v or "").strip()
    if not s:
        return None
    s = re.sub(r"\s*(오전|오후)\s*", lambda m: " " + m.group(1) + " ", s)
    for cand in (s, s.replace(". ", "-").replace(".", "-")):
        try:
            dt = datetime.fromisoformat(cand.replace("Z", "+00:00"))
            break
        except ValueError:
            dt = None
    if dt is None:
        m = re.match(r"^(\d{4})[.\-/]\s*(\d{1,2})[.\-/]\s*(\d{1,2})\.?\s*(오전|오후)?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
        if not m:
            return None
        y, mo, d, ap, hh, mm, ss = m.groups()
        h = int(hh)
        if ap == "오후" and h < 12:
            h += 12
        if ap == "오전" and h == 12:
            h = 0
        try:
            dt = datetime(int(y), int(mo), int(d), h, int(mm), int(ss or 0))
        except ValueError:
            return None
    if dt.tzinfo is None:
        from app.api.deps import SEOUL
        dt = dt.replace(tzinfo=SEOUL)
    return dt


@dataclass
class FileRows:
    responses: list[SurveyResponse] = field(default_factory=list)
    quarantined: list[FileQuarantine] = field(default_factory=list)
    dropped_answers: int = 0
    rows: int = 0


def _clean(value: str, limit: int) -> str:
    from app.attendee.validate import clean_text
    return clean_text(value)[:limit].strip()


def file_rows(grid: list[list[str]], header_row: int, mapping: dict[str, str], keys: Sequence[str],
              inputs: SurveyInputs, file_sha: str) -> FileRows:
    """격자 → 응답. 척도 값이 1~5 밖이면 그 행을 격리한다(6-4 오류). rid는 행 내용(모든 칸)과 그 내용이 이 파일에서
    몇 번째로 나왔는지로 짓는다 — 같은 폼을 응답이 늘어난 뒤 다시 내려받아 가져와도 앞서 가져온 행은 같은 rid라
    겹쳐 더하지 않는다(행 번호·파일 해시로 지으면 파일이 바뀔 때마다 모두 새 응답이 된다). file_sha는 쓰지 않는다."""
    qkind = {q.id: q for q in inputs.questions}
    out = FileRows()
    seen: dict[str, int] = {}
    for idx in range(header_row, len(grid)):
        row = grid[idx]
        if not any((c or "").strip() for c in row):
            continue
        out.rows += 1
        rownum = idx + 1
        answers: dict[str, Answer] = {}
        group = ""
        at = None
        bad: FileQuarantine | None = None
        for ci, key in enumerate(keys):
            target = mapping.get(key, DROP)
            cell = row[ci] if ci < len(row) else ""
            if target == DROP:
                continue
            if target == GROUP_TARGET:
                group = _clean(cell, GROUP_MAX)
                continue
            if target == AT_TARGET:
                at = _parse_at(cell)
                continue
            q = qkind[target]
            if q.kind == "scale5":
                v = parse_scale(cell)
                if v is False:
                    bad = FileQuarantine(row=rownum, column=key, reason="척도 값 1~5 밖")
                    break
                if v is not None:
                    answers[q.id] = v
            elif q.kind == "choice":
                t = _clean(cell, 40)
                if t and t in q.options:
                    answers[q.id] = t
                elif t:
                    out.dropped_answers += 1
            else:
                t = _clean(cell, TEXT_MAX)
                if t:
                    answers[q.id] = t
        if bad is not None:
            out.quarantined.append(bad)
            continue
        content = "\x1f".join(re.sub(r"\s+", " ", (c or "")).strip() for c in row).rstrip("\x1f")
        nth = seen.get(content, 0)
        seen[content] = nth + 1
        rid = "f" + hashlib.sha256(f"{content}\x1e{nth}".encode("utf-8")).hexdigest()[:21]
        out.responses.append(SurveyResponse(rid=rid, source="file", at=at, group=group, answers=answers))
    return out


def file_preview(raw: bytes, ext: str, inputs: SurveyInputs, import_id: str,
                 req: SurveyImportMapping | None = None,
                 have: set[str] | None = None) -> tuple[SurveyImportPreview, FileRows]:
    """have: 이미 가져온 응답 rid(겹침 안내용)."""
    from app.roster import reader
    req = req or SurveyImportMapping()
    try:
        kind = reader.file_kind(ext)
        if kind == "webapp":
            raise reader.ImportFormatError("만족도 파일은 .xlsx·.csv·.tsv·.txt만 올릴 수 있습니다.")
        wb = reader.read(raw, ext)
    except reader.ImportFormatError as e:
        raise SurveyError(str(e)) from e
    sheet, grid = wb.grid(req.sheet)
    if not grid:
        raise SurveyError("파일에 표가 없습니다.")
    header_row = req.header_row or 1
    if header_row > len(grid):
        raise SurveyError("머리 행 번호가 표 밖입니다.")
    head = grid[header_row - 1]
    keys = [reader.column_key(i, wb.kind) for i in range(len(head))]
    labels = [(keys[i], head[i]) for i in range(len(head))]
    mapping = check_mapping(req.mapping, keys, inputs) if req.mapping else guess_mapping(labels, inputs)
    sha = hashlib.sha256(raw).hexdigest()
    rows = file_rows(grid, header_row, mapping, keys, inputs, sha)
    cols = [FileColumn(key=k, label=lab[:60],
                       samples=[(r[i] if i < len(r) else "")[:20] for r in grid[header_row:header_row + 3]])
            for i, (k, lab) in enumerate(labels)]
    mapped = set(mapping.values())
    unmapped = [q.id for q in inputs.questions if q.id not in mapped]
    findings: list[Finding] = []
    if rows.quarantined:
        findings.append(Finding(level="오류", kind="응답 형식",
                                message=f"척도 값이 1~5 밖인 {len(rows.quarantined)}행을 따로 두었습니다(가져오지 않음)."))
    if rows.dropped_answers:
        findings.append(Finding(level="주의", kind="응답 형식",
                                message=f"선택지에 없는 답 {rows.dropped_answers}개를 버렸습니다(행은 가져옴)."))
    if unmapped:
        findings.append(Finding(level="정보", kind="응답 형식", message=f"대응하지 않은 문항 {len(unmapped)}개는 빈 답으로 둡니다."))
    dup = sum(1 for r in rows.responses if r.rid in (have or set()))
    if dup:
        findings.append(Finding(level="정보", kind="응답 형식",
                                message=f"이미 가져온 응답 {dup}건은 겹치므로 빼고, 새 응답 {len(rows.responses) - dup}건만 더합니다."))
    return SurveyImportPreview(import_id=import_id, sheets=wb.sheets, sheet=sheet, header_row=header_row,
                               columns=cols, mapping=mapping, rows=rows.rows, valid=len(rows.responses),
                               quarantined=rows.quarantined, dropped_answers=rows.dropped_answers,
                               unmapped_questions=unmapped, findings=findings), rows


# =============================================================================
# 출력(표·그래프) — 코드
# =============================================================================

def _fmt(v: float | None, nd: int = 2) -> str:
    return "—" if v is None else f"{v:.{nd}f}"


def markdown_table(summary: SurveySummary, inputs: SurveyInputs, event: Event | None = None) -> str:
    """결과보고 붙여넣기용 Markdown 표(원문 없음)."""
    labels = {q.id: q for q in inputs.questions}
    lines: list[str] = []
    title = f"{event.title} 만족도조사 결과" if event else "만족도조사 결과"
    lines.append(f"## {title}")
    lines.append("")
    rate = "—" if summary.response_rate is None else f"{summary.response_rate * 100:.1f}%"
    att = "—" if summary.attendees is None else f"{summary.attendees}명"
    lines.append(f"- 응답 {summary.responses}건 / 출석 {att} (응답률 {rate})")
    lines.append(f"- 전체 평균 {_fmt(summary.mean5)}점(5점 만점), 100점 환산 {_fmt(summary.score100, 1)}점"
                 f"(환산식: {FORMULA_TEXT[summary.score100_formula]})")
    if summary.target_met is not None and inputs.target_score is not None:
        lines.append(f"- 목표 {inputs.target_score:.2f}점 {'달성' if summary.target_met else '미달'}")
    lines.append("")
    lines.append("| 번호 | 문항 | 응답 수 | 평균 | 표준편차 | ① | ② | ③ | ④ | ⑤ |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    no = 0
    for st in summary.questions:
        q = labels.get(st.id)
        if q is None or q.kind != "scale5":
            continue
        no += 1
        f = (st.freq + [0] * 5)[:5]
        lines.append(f"| {no} | {_md(q.label)} | {st.n} | {_fmt(st.mean)} | {_fmt(st.sd)} | "
                     + " | ".join(str(x) for x in f) + " |")
    lines.append("")
    lines.append(f"척도: 1 = {LABEL_SETS[inputs.label_set][0]}, 5 = {LABEL_SETS[inputs.label_set][4]}")
    if summary.by_group:
        lines.append("")
        lines.append("| 소속 구분 | 응답 수 | 평균 |")
        lines.append("|---|---:|---:|")
        for k, g in summary.by_group.items():
            lines.append(f"| {_md(k)} | {g.n} | {_fmt(g.mean)} |")
        lines.append("")
        lines.append("응답 3명 미만인 구분은 평균을 내지 않고 합쳤습니다(합쳐도 3명 미만이면 뺌).")
    if summary.free_text_summary:
        lines.append("")
        lines.append("### 주관식 요약")
        lines.append("")
        lines.append(summary.free_text_summary)
    return "\n".join(lines) + "\n"


def _md(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def write_xlsx(path: Path, summary: SurveySummary, inputs: SurveyInputs) -> None:
    """집계 XLSX(문항별 표·빈도표·소속 구분별). 글 칸은 textsafe.set_text_cell(R18), 숫자는 숫자로."""
    from openpyxl import Workbook

    from app.textsafe import set_text_cell
    wb = Workbook()
    ws = wb.active
    ws.title = "요약"
    rows: list[tuple[str, Any]] = [
        ("응답 수", summary.responses), ("출석자 수", summary.attendees),
        ("응답률(%)", None if summary.response_rate is None else round_half_up(to_decimal(summary.response_rate) * 100, 1)),
        ("전체 평균(5점)", summary.mean5), ("100점 환산", summary.score100),
        ("환산식", FORMULA_TEXT[summary.score100_formula]),
        ("목표 달성", None if summary.target_met is None else ("달성" if summary.target_met else "미달")),
    ]
    for i, (k, v) in enumerate(rows, start=1):
        set_text_cell(ws.cell(row=i, column=1), k)
        _put(ws.cell(row=i, column=2), v)
    labels = {q.id: q for q in inputs.questions}
    ws2 = wb.create_sheet("문항별")
    head = ["번호", "문항", "영역", "응답 수", "평균", "표준편차"] + [f"{k}점" for k in range(1, 6)] + [f"{k}점 비율(%)" for k in range(1, 6)]
    for c, h in enumerate(head, start=1):
        set_text_cell(ws2.cell(row=1, column=c), h)
    r = 2
    for st in summary.questions:
        q = labels.get(st.id)
        if q is None or q.kind != "scale5":
            continue
        f = (st.freq + [0] * 5)[:5]
        vals: list[Any] = [st.id, q.label, q.group, st.n, st.mean, st.sd, *f,
                           *[ratio(x * 100, st.n, 1) for x in f]]
        for c, v in enumerate(vals, start=1):
            _put(ws2.cell(row=r, column=c), v)
        r += 1
    choices = [(labels[st.id], st) for st in summary.questions if st.id in labels and labels[st.id].kind == "choice"]
    if choices:
        ws4 = wb.create_sheet("고르기 문항")
        r = 1
        for q, st in choices:
            set_text_cell(ws4.cell(row=r, column=1), q.label)
            r += 1
            for o, n in zip(q.options, st.freq):
                set_text_cell(ws4.cell(row=r, column=1), o)
                ws4.cell(row=r, column=2).value = n
                r += 1
            r += 1
    ws3 = wb.create_sheet("소속 구분별")
    for c, h in enumerate(("소속 구분", "응답 수", "평균"), start=1):
        set_text_cell(ws3.cell(row=1, column=c), h)
    for i, (k, g) in enumerate(summary.by_group.items(), start=2):
        set_text_cell(ws3.cell(row=i, column=1), k)
        ws3.cell(row=i, column=2).value = g.n
        _put(ws3.cell(row=i, column=3), g.mean)
    set_text_cell(ws3.cell(row=len(summary.by_group) + 3, column=1),
                  "응답 3명 미만 구분은 평균을 내지 않고 합쳤습니다(합쳐도 3명 미만이면 뺌).")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    wb.save(tmp)
    tmp.replace(path)


def _put(cell, v: Any) -> None:
    from app.textsafe import set_text_cell
    if v is None:
        cell.value = None
    elif isinstance(v, bool):
        set_text_cell(cell, "예" if v else "아니오")
    elif isinstance(v, int | float):
        cell.value = v
    else:
        set_text_cell(cell, v)


def write_raw_xlsx(path: Path, inputs: SurveyInputs, responses: Sequence[SurveyResponse]) -> None:
    """주관식 원문 표(private/outputs/survey/). 첫 행에 '개인정보 포함 가능' 표시. 모든 글 칸은 수식 무력화."""
    from openpyxl import Workbook

    from app.textsafe import set_text_cell
    wb = Workbook()
    ws = wb.active
    ws.title = "주관식 원문"
    set_text_cell(ws.cell(row=1, column=1), "개인정보 포함 가능 — 주관식에 이름·연락처가 섞일 수 있습니다. 행사 개인정보와 같이 파기하세요.")
    for c, h in enumerate(("문항 번호", "문항", "소속 구분", "응답"), start=1):
        set_text_cell(ws.cell(row=2, column=c), h)
    labels = {q.id: q.label for q in inputs.questions}
    row = 3
    for r in responses:
        for qid, text in text_answers(inputs, [r]):
            label = labels.get(qid) or (labels.get(qid[4:], "") + " — 낮게 고른 이유")
            for c, v in enumerate((qid, label, r.group, text), start=1):
                set_text_cell(ws.cell(row=row, column=c), v)
            row += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    wb.save(tmp)
    tmp.replace(path)


CHART_W = 720
_BAR_COLORS = ("#c8553d", "#e9a23b", "#b8b8b8", "#6c9bd2", "#2f5d9c")   # 1 → 5


def _svg_text(s: str) -> str:
    return html.escape(s or "", quote=True)


def _short(label: str, n: int = 26) -> str:
    return label if len(label) <= n else label[:n - 1] + "…"


def chart_means_svg(summary: SurveySummary, inputs: SurveyInputs) -> str:
    """문항별 평균 막대(가로, 0~5)."""
    labels = {q.id: q for q in inputs.questions}
    items = [(labels[st.id].label, st.mean) for st in summary.questions
             if st.id in labels and labels[st.id].kind == "scale5"]
    row_h, top, left, right = 34, 48, 300, 60
    h = top + row_h * max(1, len(items)) + 30
    plot = CHART_W - left - right
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{CHART_W}" height="{h}" viewBox="0 0 {CHART_W} {h}" '
             f'font-family="UEH Chart, sans-serif">',
             f'<rect width="{CHART_W}" height="{h}" fill="#ffffff"/>',
             f'<text x="16" y="28" font-size="18" font-weight="700" fill="#222">문항별 평균(5점 만점)</text>']
    for k in range(0, 6):
        x = left + plot * k / 5
        parts.append(f'<line x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" y2="{h - 26}" stroke="#e3e3e3"/>')
        parts.append(f'<text x="{x:.1f}" y="{h - 10}" font-size="12" fill="#666" text-anchor="middle">{k}</text>')
    for i, (label, mean) in enumerate(items):
        y = top + row_h * i
        parts.append(f'<text x="{left - 10}" y="{y + 20}" font-size="13" fill="#222" text-anchor="end">'
                     f'{_svg_text(_short(label))}</text>')
        if mean is not None:
            w = plot * mean / 5
            parts.append(f'<rect x="{left}" y="{y + 6}" width="{w:.1f}" height="20" fill="#2f5d9c" rx="2"/>')
            parts.append(f'<text x="{left + w + 6:.1f}" y="{y + 21}" font-size="13" fill="#222">{mean:.2f}</text>')
    parts.append("</svg>")
    return "".join(parts)


def chart_freq_svg(summary: SurveySummary, inputs: SurveyInputs) -> str:
    """문항별 응답 분포(100% 누적 가로 막대, 1 → 5)."""
    labels = {q.id: q for q in inputs.questions}
    items = [(labels[st.id].label, st.freq, st.n) for st in summary.questions
             if st.id in labels and labels[st.id].kind == "scale5"]
    row_h, top, left, right = 34, 74, 300, 30
    h = top + row_h * max(1, len(items)) + 16
    plot = CHART_W - left - right
    ls = LABEL_SETS[inputs.label_set]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{CHART_W}" height="{h}" viewBox="0 0 {CHART_W} {h}" '
             f'font-family="UEH Chart, sans-serif">',
             f'<rect width="{CHART_W}" height="{h}" fill="#ffffff"/>',
             f'<text x="16" y="28" font-size="18" font-weight="700" fill="#222">문항별 응답 분포</text>']
    lx = 16
    for k in range(5):
        parts.append(f'<rect x="{lx}" y="42" width="12" height="12" fill="{_BAR_COLORS[k]}"/>')
        parts.append(f'<text x="{lx + 16}" y="53" font-size="12" fill="#444">{k + 1} {_svg_text(ls[k])}</text>')
        lx += 22 + 12 * len(ls[k]) + 14
    for i, (label, freq, n) in enumerate(items):
        y = top + row_h * i
        parts.append(f'<text x="{left - 10}" y="{y + 20}" font-size="13" fill="#222" text-anchor="end">'
                     f'{_svg_text(_short(label))}</text>')
        x = float(left)
        for k, c in enumerate((freq + [0] * 5)[:5]):
            if not n or not c:
                continue
            w = plot * c / n
            parts.append(f'<rect x="{x:.1f}" y="{y + 6}" width="{w:.1f}" height="20" fill="{_BAR_COLORS[k]}"/>')
            if w >= 28:
                parts.append(f'<text x="{x + w / 2:.1f}" y="{y + 21}" font-size="11" fill="#fff" text-anchor="middle">'
                             f'{c / n * 100:.0f}%</text>')
            x += w
    parts.append("</svg>")
    return "".join(parts)


def charts(summary: SurveySummary, inputs: SurveyInputs) -> dict[str, str]:
    return {"means": chart_means_svg(summary, inputs), "freq": chart_freq_svg(summary, inputs)}


def render_pngs(svgs: dict[str, str], out_dir: Path, *, timeout_ms: int = 30_000) -> list[Path]:
    """SVG → PNG(헤드리스 Chromium, 4단계·3단계 인쇄와 같은 브라우저 찾기). 외부 요청은 막는다.

    동기 함수 — API는 asyncio.to_thread로 부른다. 브라우저가 없으면 SurveyError.
    """
    import tempfile

    from app.exporter.pdf import find_browser
    from app.printing.fonts import BUNDLED_DIR
    info = find_browser()
    if not info.ok:
        raise SurveyError("그래프 PNG를 만들 브라우저가 없습니다. SVG 파일을 쓰세요.")
    font = BUNDLED_DIR / "Pretendard-Regular.ttf"
    bold = BUNDLED_DIR / "Pretendard-Bold.ttf"
    face = ""
    if font.is_file():
        face += f"@font-face{{font-family:'UEH Chart';src:url('{font.as_uri()}');font-weight:400}}"
    if bold.is_file():
        face += f"@font-face{{font-family:'UEH Chart';src:url('{bold.as_uri()}');font-weight:700}}"
    out: list[Path] = []
    from playwright.sync_api import sync_playwright
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="uou_survey_") as tmp_name, sync_playwright() as p:
        tmp = Path(tmp_name).resolve()      # 맥 /var → /private/var: 요청 거르개와 같은 꼴로
        kw = {} if info.how == "playwright-chromium" else {"channel": info.how}
        browser = p.chromium.launch(**kw)
        try:
            page = browser.new_page(device_scale_factor=2)
            app_files = tmp.as_uri()
            fonts_dir = BUNDLED_DIR.resolve().as_uri()

            def _route(route):
                url = route.request.url
                if url.startswith(app_files) or url.startswith(fonts_dir):
                    return route.continue_()
                return route.abort()
            page.route("**/*", _route)
            for name, svg in svgs.items():
                src = tmp / f"{name}.html"
                src.write_text(f"<!doctype html><html><head><meta charset='utf-8'><style>{face}"
                               "html,body{margin:0;padding:0;background:#fff}</style></head><body>"
                               f"{svg}</body></html>", encoding="utf-8")
                page.goto(src.as_uri(), timeout=timeout_ms)
                page.evaluate("document.fonts.ready.then(() => true)")
                target = out_dir / f"{name}.png"
                part = target.with_name(f".{target.name}.part")
                page.locator("svg").first.screenshot(path=str(part), type="png", timeout=timeout_ms)
                part.replace(target)
                out.append(target)
        finally:
            browser.close()
    return out


class SurveyExportResult(BaseModel):
    files: list[str] = Field(default_factory=list)          # 행사 폴더 기준 상대 경로
    private_files: list[str] = Field(default_factory=list)  # 개인정보 포함 가능(원문 표)
    findings: list[Finding] = Field(default_factory=list)


ExportFormat = Literal["xlsx", "md", "svg", "png", "raw"]


def export(folder: Path, event: Event, formats: Sequence[str], *, png_renderer=None) -> SurveyExportResult:
    """저장한 집계(summary.json)로 표·그래프를 낸다. 집계가 없으면 SurveyError."""
    summary = read_summary(folder)
    if summary is None:
        raise SurveyError("집계가 아직 없습니다. 응답을 가져오거나 [집계 저장]을 먼저 누르세요.")
    inputs = read_inputs(folder)
    out = SurveyExportResult()
    ex = exports_dir(folder)
    ex.mkdir(parents=True, exist_ok=True)
    rel = lambda p: p.relative_to(folder).as_posix()   # noqa: E731
    if "xlsx" in formats:
        p = ex / "survey_summary.xlsx"
        write_xlsx(p, summary, inputs)
        out.files.append(rel(p))
    if "md" in formats:
        p = ex / "survey_summary.md"
        write_atomic(p, markdown_table(summary, inputs, event))
        out.files.append(rel(p))
    svgs = charts(summary, inputs)
    if "svg" in formats or "png" in formats:
        for name, svg in svgs.items():
            p = ex / f"chart_{name}.svg"
            write_atomic(p, svg)
            out.files.append(rel(p))
    if "png" in formats:
        try:
            pngs = (png_renderer or render_pngs)({f"chart_{k}": v for k, v in svgs.items()}, ex)
            out.files += [rel(p) for p in pngs]
        except SurveyError as e:
            out.findings.append(Finding(level="주의", kind="확인 필요", message=str(e)))
    if "raw" in formats:
        data = read_responses(folder)
        p = private_outputs_dir(folder, MODULE) / "survey_free_text.xlsx"
        write_raw_xlsx(p, inputs, data.responses)
        out.private_files.append(rel(p))
    return out


def resolve_export(folder: Path, name: str) -> Path:
    """내보낸 파일 이름 → 경로(outputs/survey/exports/ 안만, 경로 탈출 차단)."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,80}", name or "") or ".." in name:
        raise FileNotFoundError(name)
    base = exports_dir(folder).resolve()
    p = (base / name).resolve()
    if not p.is_relative_to(base) or not p.is_file():
        raise FileNotFoundError(name)
    return p


# ---- 원문 목록(화면) --------------------------------------------------------------------

class FreeTextItem(BaseModel):
    text: str
    group: str = ""
    contact_shape: bool = False                 # 전화·이메일 형태(6-4 주의 — 화면 표시)


class FreeTextBlock(BaseModel):
    id: str                                     # t1 · why_s1
    label: str
    items: list[FreeTextItem] = Field(default_factory=list)


class FreeTextView(BaseModel):
    """GET …/pages/survey/free-text — 원문 목록(늘 보인다, 질문 26)과 요약 초안·확정본. 로컬 화면 전용."""
    blocks: list[FreeTextBlock] = Field(default_factory=list)
    draft: str = ""
    draft_at: datetime | None = None
    masked_counts: dict[str, int] = Field(default_factory=dict)
    confirmed: str = ""


def free_text_view(folder: Path) -> FreeTextView:
    inputs = read_inputs(folder)
    data = read_responses(folder)
    labels = {q.id: q.label for q in inputs.questions}
    blocks: dict[str, FreeTextBlock] = {}
    for r in data.responses:
        for qid, text in text_answers(inputs, [r]):
            if qid not in blocks:
                label = labels.get(qid) or (labels.get(qid[4:], "") + " — 낮게 고른 이유")
                blocks[qid] = FreeTextBlock(id=qid, label=label)
            blocks[qid].items.append(FreeTextItem(text=text, group=r.group, contact_shape=_has_contact_shape(text)))
    order = {q.id: i for i, q in enumerate(inputs.questions)}
    out = sorted(blocks.values(), key=lambda b: (order.get(b.id.removeprefix("why_"), 999), b.id))
    draft = read_draft(folder)
    s = read_summary(folder)
    return FreeTextView(blocks=out, draft=draft.text if draft else "", draft_at=draft.at if draft else None,
                        masked_counts=draft.masked_counts if draft else {}, confirmed=s.free_text_summary if s else "")


class SummaryDraft(BaseModel):
    at: datetime
    text: str
    provider_id: str = ""
    masked_counts: dict[str, int] = Field(default_factory=dict)
    responses: int = 0


def read_draft(folder: Path) -> SummaryDraft | None:
    try:
        return SummaryDraft.model_validate_json(draft_path(folder).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError):
        return None


def write_draft(folder: Path, draft: SummaryDraft) -> None:
    p = draft_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(p, draft.model_dump_json(indent=2) + "\n", mode=0o600)
