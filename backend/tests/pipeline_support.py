"""파이프라인 시험 도구 — 대본 공급자(ScriptedProvider)와 지어낸 예시 행사 2건.

ScriptedProvider는 test_llm.py의 FakeProvider·make_provider monkeypatch 틀을 따른다. 요청마다 모듈 id와
단계(draft/review/rewrite/suggest)를 알아내 미리 정한 응답을 돌려준다.
- script[(모듈, 단계)]: 문자열, 문자열 목록(차례로 씀), 또는 요청을 받아 문자열을 돌려주는 함수
- 없으면 기본 응답: 초안은 지침의 출력 골격에서 `<…>` 자리만 정해진 문장으로 채운 원고(표식은 그대로),
  검토는 통과 JSON, 재작성은 받은 원고 그대로, 제안은 고정 항목.
값은 모두 지어낸 것이다(가상 학교·가상 부서·가상 번호).
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date

from app.llm.base import GenRequest, GenResult, ProviderError

_SKELETON_RE = re.compile(r"## 출력 골격\n\n[^\n]*\n\n(?P<sk>.*?)\n\n## (?:대본 )?쓰는 법", re.S)
_HOLE_RE = re.compile(r"<(?!!--)([^<>\n]+)>")
_DRAFT_IN_REWRITE = re.compile(r"## 원고\n\n(?P<d>.*?)\n\n## 고칠 점", re.S)

TODAY = date(2026, 11, 2)

APPROVED = json.dumps({"approved": True, "score": 90, "feedback": [], "summary": "통과"}, ensure_ascii=False)
NOT_APPROVED = json.dumps({"approved": False, "score": 60, "feedback": [
    {"severity": "고칠 것", "target": "전문", "comment": "전문을 한 문장으로 줄일 것"}], "summary": "고칠 점 있음"},
    ensure_ascii=False)
SUGGEST = json.dumps({"items": [
    {"name": "다과비", "unit_price": 9000, "quantity": 40, "unit": "명", "note": "", "category": "회의비",
     "basis": "참석자 1인 1식"},
    {"name": "현수막", "unit_price": 50000, "quantity": 1, "unit": "개", "note": "", "category": "", "basis": ""},
    {"name": "자료집 인쇄", "unit_price": 3000, "quantity": 40, "unit": "부", "note": "", "category": "",
     "basis": ""},
], "rationale": "인원과 진행 순서로 셀 수 있는 항목만 제안함."}, ensure_ascii=False)


def stage_of(req: GenRequest) -> str:
    schema = req.json_schema or {}
    props = schema.get("properties", {}) if isinstance(schema, dict) else {}
    if "approved" in props:
        return "review"
    if "items" in props:
        return "suggest"
    if "## 고칠 점" in (req.messages[-1].content if req.messages else ""):
        return "rewrite"
    return "draft"


_FACT_RE = re.compile(r"^\| (?P<k>[^|]+?) \| (?P<v>[^|]+?) \|$", re.M)


def facts_of(req: GenRequest) -> dict[str, str]:
    """사용자 메시지 '행사 사실' 표(항목 | 값)."""
    text = req.messages[-1].content if req.messages else ""
    return {m.group("k"): m.group("v") for m in _FACT_RE.finditer(text)}


def _fill_hole(hole: str, *, scenario_guests: bool, facts: dict[str, str]) -> str:
    h = hole.strip()
    title, when, where = facts.get("행사명", "행사"), facts.get("일시", ""), facts.get("장소", "")
    if "리드" in h:
        dept = facts.get("주관 부서", "가상대학교")
        return f"가상대학교 {dept}는 {when} {where}에서 {title}을(를) 개최한다."
    if h.startswith("할 일:"):
        return h[len("할 일:"):].strip()
    if "진행 순서마다" in h:
        rows = ["| 개회 | 〔사회자〕입니다. 지금부터 행사를 시작하겠습니다. | (배경음 끔) |"]
        if scenario_guests:
            rows.append("| 인사말씀 | 〔내빈:1〕님께서 인사말씀을 해 주시겠습니다. | (단상 조명) |")
        rows.append("| 폐회 | 이상으로 행사를 모두 마치겠습니다. 감사합니다. | (배경음 켬) |")
        return "\n".join(rows)
    table = [
        ("전문", "구성원이 성과를 나누고 협업을 넓히고자 행사를 개최하고자 함"),
        ("도입", "위 호와 관련하여 행사를 아래와 같이 개최하고자 하오니 협조하여 주시기 바랍니다."),
        ("요약", "행사장 운영에 필요한 사항 협조"),
        ("행사 목적을 담은", "행사 발표와 토론을 위한 장소 사용임"),
        ("무엇을 하는지", "발표와 토론을 진행함"),
        ("사용 목적", "행사 발표와 토론을 위한 장소 사용임"),
        ("개조식", "ㅇ 행사 사실에 따라 운영함"),
        ("헤드라인", "가상대학교, 구성원 행사 연다"),
        ("부제", "발표와 토론으로 교류 넓혀"),
        ("본문", "이번 행사는 구성원이 함께 성과를 나누는 자리다."),
        ("인용", "[확인 필요: 인용문]"),
        ("사진", "사진1. 행사 안내 장면"),
    ]
    for key, text in table:
        if key in h:
            return text
    return "행사 사실에 따라 운영함"


def auto_draft(req: GenRequest) -> str:
    m = _SKELETON_RE.search(req.system)
    if not m:
        raise AssertionError("지침에서 출력 골격을 찾지 못했습니다")
    guests = "내빈:1" in (req.messages[-1].content if req.messages else "")
    facts = facts_of(req)
    text = _HOLE_RE.sub(lambda x: _fill_hole(x.group(1), scenario_guests=guests, facts=facts), m.group("sk"))
    if req.module_id == "plan":
        text += "\n\n〔기안 전문〕 행사를 아래와 같이 개최하고자 하오니 결재하여 주시기 바랍니다."
    return text


def auto_rewrite(req: GenRequest) -> str:
    m = _DRAFT_IN_REWRITE.search(req.messages[-1].content)
    return m.group("d") if m else ""


Reply = str | list[str] | Callable[[GenRequest], str]


class ScriptedProvider:
    """미리 정한 응답을 돌려주고 받은 요청을 모두 기록한다(log에 (모듈, 단계, 요청))."""

    def __init__(self, config, script: dict[tuple[str, str], Reply], log: list, gates: dict | None = None):
        self.config = config
        self.script = script
        self.log = log
        self.gates = gates if gates is not None else {}

    async def generate(self, req: GenRequest) -> GenResult:
        stage = stage_of(req)
        self.log.append((req.module_id, stage, req, self.config.id))
        gate = self.gates.get((req.module_id, stage))
        if gate is not None:          # 시험이 작업을 붙잡아 둘 때(asyncio.Event)
            await gate.wait()
        reply = self.script.get((req.module_id, stage))
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if callable(reply):
            text = reply(req)
        elif isinstance(reply, str):
            text = reply
        elif stage == "draft":
            text = auto_draft(req)
        elif stage == "review":
            text = APPROVED
        elif stage == "rewrite":
            text = auto_rewrite(req)
        else:
            text = SUGGEST
        parsed = None
        if req.json_schema is not None:
            try:
                parsed = json.loads(text)
            except ValueError as e:
                # 실제 공급자처럼 JSON을 찾지 못하면 ProviderError(openai_compat.finish → extract_json)
                raise ProviderError("응답에서 JSON을 찾지 못했습니다") from e
        return GenResult(text=text, parsed=parsed, model="scripted")

    async def check(self):
        raise AssertionError


# ---- 지어낸 예시 행사 2건 ---------------------------------------------------------------

SHARING = {
    "title": "2026 가상 연구성과 공유회", "kind": "공유회", "purpose": "학내 연구성과 공유와 협업 과제 발굴",
    "summary": "분야별 성과 발표와 토론",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T16:30:00+09:00",
    "venue": {"name": "가상관 101호 세미나실", "kind": "강의실"},
    "audience": {"description": "교직원·대학원생", "capacity": 40},
    "organizer": {"department": "가상연구지원팀", "co_hosts": ["가상공학연구소"]},
    "program": [
        {"start": "14:00", "end": "14:10", "title": "개회·인사말씀", "owner": "가나다", "section": "1부"},
        {"start": "14:10", "end": "15:10", "title": "성과 발표", "owner": "라마바", "section": "1부",
         "affiliation": "가상공학과", "topic": "가상 소재 연구 성과"},
        {"start": "15:10", "end": "15:20", "title": "휴식", "section": "휴식"},
        {"start": "15:20", "end": "16:20", "title": "토론", "owner": "사아자", "section": "2부"},
        {"start": "16:20", "end": "16:30", "title": "폐회", "section": "2부"},
    ],
    "budget": {"source": "가상사업비", "items": [
        {"name": "다과비", "unit_price": 5000, "quantity": 40, "unit": "명", "category": "회의비"},
        {"name": "자료집 인쇄", "unit_price": 4000, "quantity": 40, "unit": "부", "category": "인쇄비"},
    ]},
}

CONTEST = {
    "title": "2026 가상 창의설계 경진대회", "kind": "경진대회", "purpose": "학생 창의설계 역량 강화",
    "summary": "팀별 설계 발표와 심사, 시상",
    "starts_at": "2026-12-11T13:00:00+09:00", "ends_at": "2026-12-11T17:00:00+09:00",
    "venue": {"name": "해송홀", "kind": "해송홀"},
    "audience": {"description": "재학생", "capacity": 120},
    "organizer": {"department": "가상교육혁신팀"},
    "program": [
        {"start": "13:00", "end": "13:10", "title": "개회", "section": "1부"},
        {"start": "13:10", "end": "15:30", "title": "팀별 발표", "owner": "차카타", "section": "1부"},
        {"start": "15:30", "end": "16:30", "title": "심사", "section": "2부"},
        {"start": "16:30", "end": "17:00", "title": "시상·폐회", "owner": "파하가", "section": "2부"},
    ],
    "budget": {"source": "가상혁신사업비", "items": [
        {"name": "시상금", "unit_price": 300000, "quantity": 3, "unit": "팀"},
        {"name": "다과비", "unit_price": 5000, "quantity": 120, "unit": "명"},
    ]},
}

# 문서별 입력(지어낸 값)
INPUTS = {
    "공유회": {
        "plan": {"attachments": [{"name": "발표 자료", "count": 1}], "operation_period": "",
                 "main_content": ""},
        "budget_table": {"funding_detail": "가상연구처 / 일반회계 / 회의비"},
        "coop_letter": {"approval_ref": "가상연구지원팀-101(2026. 11. 2.)", "recipients": ["가상시설팀"],
                        "requests": [{"department": "가상시설팀", "request": "행사장 의자 40석 배치"}],
                        "reply_due": "2026-11-20", "reply_method": "전자우편"},
        "venue": {"applicant_role": "직원", "equipment": []},
        "scenario": {"national_ceremony": "없음", "mc": {"affiliation": "가상연구지원팀", "position": "팀원"},
                     "guests": [{"no": 1, "affiliation": "가상대학교", "position": "연구처장", "group": "본교",
                                 "rank": 1, "role": "인사말씀"}]},
        "press": {"mode": "사전", "release_date": "2026-11-27"},
    },
    "경진대회": {
        "plan": {"awards": [{"name": "대상", "teams": 1, "prize": 300000},
                            {"name": "우수상", "teams": 2, "prize": 300000}]},
        "budget_table": {"funding_detail": "가상교육혁신팀 / 일반회계 / 행사비"},
        "coop_letter": {"approval_ref": "", "requests": [], "reply_method": "전화"},
        "venue": {"applicant_role": "학생", "equipment": [{"department": "가상시설팀", "request": "무선 마이크 2대"}]},
        "scenario": {"mc": {"affiliation": "가상교육혁신팀", "position": "직원"}},
        "press": {"mode": "사전"},
    },
}

NAMES = {
    "공유회": {"guests": {"1": "하나둘"}, "mc": "셋넷다", "mask": ["여섯일"]},
    "경진대회": {"guests": {}, "mc": "일곱여", "mask": []},
}
