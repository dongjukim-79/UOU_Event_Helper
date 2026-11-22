"""모듈 등록부 — 계획된 모든 모듈을 단계와 함께 선언한다(구현 전 모듈 포함).

일정 업무는 docs/stage1-design.md 8장 표를 각 모듈 선언에 나눠 담았다.
사람이 하는 업무(앱이 할 일이 없음)는 schedule 모듈에 human_only=True로 둔다.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from datetime import date

from app.contracts import CheckOptions, CheckProfile
from app.events.schema import Event
from app.modules.manifest import ModuleManifest, ScheduleTask

# 2026-11-21 대표 결정(docs/mcp-design.md 12장 2, decisions.md 3장): 2단계(글 문서)를 모든 사용자에게 공개했다.
# 3단계부터는 아래 플래그·설정의 '미리 써 보기 모듈'로만 연다.
IMPLEMENTED_STAGE = 2

# 개발 중 모듈별 공개 플래그(docs/stage2-design.md 9장). 쉼표로 모듈 id를 나열하면
# IMPLEMENTED_STAGE보다 뒤 단계 모듈도 그 모듈만 연다. 예: UOU_EVENT_HELPER_MODULES=budget_table,plan
# 6종을 모두 확인하면 IMPLEMENTED_STAGE를 2로 올리고 이 플래그는 비운다.
ENV_MODULES = "UOU_EVENT_HELPER_MODULES"


def enabled_flags() -> set[str]:
    """환경변수로 미리 연 모듈 id. 매번 읽는다(시험·재시작 없이 바꿀 수 있게)."""
    raw = os.environ.get(ENV_MODULES, "")
    return {part.strip() for part in raw.split(",") if part.strip()}


# 보류 목록(docs/stage7-design.md 9-2): 단계가 올라가도 닫혀 있는 모듈. 미리 써 보기(9-4)·플래그로만 열린다.
# 보류는 그 커밋 메시지와 decisions.md에 이유를 적는다. 예: 3단계 주차(실차 시험 전) → frozenset({"parking"})
HELD_MODULES: frozenset[str] = frozenset()

# '미리 써 보기 모듈'(Settings.preview_modules, 9-4). 등록부는 설정 파일을 읽지 않으므로 settings.save와 앱 시작이
# set_preview_modules로 알린다(한 PC 한 사용자 앱이라 프로세스 전역 값). 환경변수 플래그와 합집합이다
_preview: frozenset[str] = frozenset()


def set_preview_modules(ids) -> None:
    """설정의 '미리 써 보기 모듈'을 등록부에 알린다. 등록부에 없는 id는 버린다."""
    global _preview
    _preview = frozenset(i for i in (ids or ()) if isinstance(i, str) and i in _BY_ID)


def preview_modules() -> frozenset[str]:
    return _preview


def stage_exempt(m: ModuleManifest) -> bool:
    """단계 공개의 예외(질문 6-1 (a)): 앱 전역(scope='app') 모듈 — 기능 요청 탭(AI·개인정보 없음)과 요청함
    (관리 열쇠가 있어야 가져오기·분석·답 쓰기가 되므로 함께 열어도 해가 없다, 9-4). 보류 목록에 들면 예외가 아니다."""
    return m.scope == "app" and m.id not in HELD_MODULES


def is_enabled(m: ModuleManifest) -> bool:
    if m.id in enabled_flags() or m.id in _preview:
        return True
    if m.id in HELD_MODULES:
        return False
    return m.stage <= IMPLEMENTED_STAGE or stage_exempt(m)


def is_preview(m: ModuleManifest) -> bool:
    """공개 단계 밖인데 '미리 써 보기'·플래그로 열렸는가(설정 화면 표시용)."""
    opened_by_stage = (m.stage <= IMPLEMENTED_STAGE and m.id not in HELD_MODULES) or stage_exempt(m)
    return is_enabled(m) and not opened_by_stage


_T = ScheduleTask

# ---- 2단계 문서별 검사 설정 (docs/stage2-design.md 3장·6-3) ----------------------
# 계획서·예산표·장소 정리표: report — '끝.'은 묶음 require_end_mark를 따르므로 기본은 안 봄.
_REPORT = CheckProfile(end_mark=False)
_OFFICIAL = CheckProfile()
_PRESS = CheckProfile(date_style="press", time_scope="none", end_mark=False, numbering=False)
_SCENARIO = CheckProfile(date_scope="tables", time_scope="tables", end_mark=False, numbering=False)
# 3단계 안내 문안(docs/stage3-design.md 6-6): '끝.'·항목 기호는 보지 않는다. 문자에서 연도 생략 허용은
# 안내(E) 갈래가 검사 쪽에서 더한다
_MESSAGE = CheckProfile(end_mark=False, numbering=False)

# ---- 3단계 명단 필드(Attendee 필드 이름) — 모듈이 읽는 필드만 @roster 해시에 넣는다(2-6) ----
_NAMEPLATE_FIELDS = ["name", "name_en", "affiliation", "position", "category", "attendance",
                     "nameplate", "plate_text", "precedence"]
_SIGNIN_FIELDS = ["name", "affiliation", "position", "attendance", "precedence"]
_SEATING_FIELDS = ["name", "affiliation", "position", "category", "attendance", "precedence", "tags"]
_PARKING_FIELDS = ["car_plate", "attendance"]
# 시나리오는 명단과 연결된 행(guest_no 있음)만 본다(2-7)
_SCENARIO_FIELDS = ["name", "affiliation", "position", "precedence", "intro_group", "category"]
# 안내 받는 사람 목록의 바뀜 — 문안 카드가 아니라 내보내기 기록에만 붙인다(3-5 '바뀜'). 그래서
# notice.roster_fields는 비워 두고 이 목록은 안내(E) 갈래가 내보내기 기록에 쓴다
NOTICE_RECIPIENT_FIELDS = ["category", "tags", "attendance", "phone", "email", "seat", "consent"]
# 5단계 전자서명: 서명부와 같은 필드 + 출석 여부(docs/stage5-design.md 7-1)
_ESIGN_FIELDS = [*_SIGNIN_FIELDS, "checked_in"]


def _check(facts: list[str], profile: CheckProfile) -> CheckOptions:
    return CheckOptions(required_facts=facts, require_end_mark=profile.end_mark, profile=profile)

MODULES: list[ModuleManifest] = [
    # ---- 1단계 -------------------------------------------------------------
    ModuleManifest(
        id="schedule", name="D-day 일정표", stage=1,
        description="행사일 기준으로 할 일과 기한을 보여준다. 주말·공휴일은 앞 평일로 당긴다.",
        requires=["starts_at"], uses=["kind", "audience.external"],
        uses_llm=False,
        schedule=[
            _T(key="basic_info", title="행사 기본정보 확정", offset_days=-45, human_only=True,
               note="같은 종류 지난 회고의 '다음에 바꿀 점'을 행사 화면 '지난 회고' 카드에서 확인"),
            _T(key="internal_approval", title="내부결재 상신", offset_days=-35, human_only=True,
               depends_on=["plan_draft"], note="전자결재 상신은 사람이 한다"),
            _T(key="rehearsal", title="리허설·최종 점검", offset_days=-1, human_only=True,
               depends_on=["scenario"]),
            # 7단계(docs/stage7-design.md 2-7·7장): 결과보고 결재가 끝난 것을 확인한 뒤(result_report_submit)
            _T(key="privacy_purge", title="개인정보 파기 확인", offset_days=14, human_only=True,
               # 명단을 다루는 모듈(ROSTER_MODULES)이 열린 행사에서만 일정표에 보인다(template.shown_on_event)
               for_modules=["roster", "nameplate", "signin_paper", "seating", "parking", "notice",
                            "recruit_page", "esign", "survey"],
               depends_on=["result_report", "result_report_submit"],
               note="개인정보 화면에서 확인한다. '정산 완료'를 표시하면 그날 + 5일, 표시가 없으면 D+19가 기한이다. "
                    "지출 증빙으로 쓴 서명 스캔본은 회계 기록으로 남긴다. "
                    "영수증·증빙 원본은 사람이 지우기 전까지 남는다 — 필요 없는 원본은 영수증 화면에서 확인해 지운다. "
                    "결과보고 결재가 끝난 것을 확인한 뒤 지운다(반려되면 명단 붙임을 다시 만들 수 없다). "
                    "사진은 결재 첨부 여부에 따라 이 화면에서 남김/지움을 고른다"),
            # ---- 7단계 사람 업무 (docs/stage7-design.md 7장) ----
            _T(key="result_report_submit", title="결과보고 상신·결재 완료 확인", offset_days=14, human_only=True,
               depends_on=["result_report"],
               note="기안 본문을 전자결재에 붙여 직접 상신한다. 결재선은 부서 위임전결 기준. "
                    "결재가 끝나면 완료로 표시한다(개인정보 파기·사진 정리의 기준)"),
            # ---- 3단계 사람 업무 (docs/stage3-design.md 8장) ----
            _T(key="notice_send", title="참석자 안내 발송", offset_days=-2, human_only=True,
               depends_on=["notice"], note="발송은 사람이 한다. 메일은 숨은 참조로 보낸다"),
            _T(key="notice_dayof", title="당일 재안내(선택)", offset_days=0, human_only=True,
               depends_on=["notice_send"], note="필요 없으면 이 행사에서 뺀다"),
            _T(key="checkin_reflect", title="당일 출석 반영", offset_days=1, human_only=True,
               depends_on=["event_day"], related_modules=["esign"],
               note="명단 화면에서 서명부를 보고 출석 체크·현장 추가자 입력. 전자서명을 받았으면 서명 가져오기 → "
                    "후보 확인 → 반영. 실제 참석 인원을 결과보고·사후 보도자료에 쓴다"),
            # 시작 D+1·마감 D+5(행사 종료일 기준, 2-9 기한 ①). 업무 날짜는 마감일이다
            _T(key="privacy_contact_purge", title="차량번호·연락처 파기", offset_days=5, human_only=True,
               for_modules=["roster", "nameplate", "signin_paper", "seating", "parking", "notice",
                            "recruit_page", "esign", "survey"],
               note="개인정보 화면에서 지운다. 행사 다음 날(D+1)부터 지울 수 있고 D+5까지 지워야 한다"),
            # ---- 5단계 사람 업무 (docs/stage5-design.md 8장) ----
            # 3단계 privacy_contact_purge(D+5)·privacy_purge(D+14) 사이. 삭제 기한 자체는 웹 앱이 지킨다(질문 9)
            _T(key="webapp_purge_check", title="구글 쪽 원본 삭제 확인", offset_days=9, human_only=True,
               depends_on=["recruit_close", "checkin_reflect", "survey_close"],
               note="개인정보 화면에서 모집·서명·만족도의 구글 쪽 남은 응답이 0건인지, 웹 앱의 기한 만료 삭제 기록을 "
                    "받아 왔는지 확인한다. 웹 앱을 쓰지 않은 행사는 건너뛴다"),
            # ---- 4단계 사람 업무 (docs/stage4-design.md 8장) ----
            # 편람 '게시 D-5', 업체가 설치한 뒤 알려 준다
            _T(key="banner_install", title="현수막·배너 게시 확인", offset_days=-5, human_only=True,
               depends_on=["banner_order"], note="업체 설치 뒤 게시 위치·문구를 확인한다"),
            # 옥외광고물법 제8조② 기간이 끝나면 신속히 철거. 필요 없는 행사는 뺀다
            _T(key="banner_remove", title="현수막·배너 철거 확인(선택)", offset_days=1, human_only=True,
               depends_on=["banner_install"], note="게시 기간이 끝나면 철거한다. 필요 없으면 이 행사에서 뺀다"),
        ],
    ),
    # ---- 2단계: 글 문서 ------------------------------------------------------
    ModuleManifest(
        id="plan", name="계획서(안)", stage=2,
        description="행사 계획서(안)을 쓴다. 예산표가 있으면 가져다 쓴다.",
        requires=["title", "starts_at", "venue.name", "purpose"],
        uses=["summary", "ends_at", "program", "budget", "audience", "organizer"],
        reads_artifacts=["budget_table"], uses_llm=True,
        doc_kind="report", review_rewrite=True, temperature=0.3, max_tokens=3000,
        review_temperature=0.1, rewrite_temperature=0.3,
        check=_check(["title", "date", "time", "venue", "capacity", "budget_total"], _REPORT),
        # 내부결재 기안 본문(3-1): official 프로필, 예산 합계·일시 대조. 검토·재작성은 하지 않는다
        sub_checks={"approval_body": _check(["title", "date", "budget_total"], _OFFICIAL)},
        schedule=[
            _T(key="plan_draft", title="계획(안) 작성·예산표", offset_days=-40, module="plan",
               depends_on=["basic_info"], note="예산표 모듈과 함께"),
        ],
    ),
    ModuleManifest(
        id="budget_table", name="행사 예산표", stage=2,
        description="항목·단가·수량·금액 표. 합계는 앱이 자동으로 계산하고 AI는 항목 초안만 제안한다.",
        # 항목이 비어 있어도 연다 — AI가 항목 초안을 제안한다(결정 24). 문서 자체는 코드가 만든다.
        requires=["title"], uses=["budget", "audience.capacity"],
        uses_llm=True,
        doc_kind="table", temperature=0.2, max_tokens=1500,   # 온도·토큰은 항목 제안용
        check=_check(["title", "budget_total"], _REPORT),
    ),
    ModuleManifest(
        id="coop_letter", name="협조 공문", stage=2,
        description="관련 부서에 보낼 협조 공문 초안을 쓴다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["ends_at", "purpose", "organizer", "audience"],
        reads_artifacts=["plan"], uses_llm=True,
        reads_inputs=["venue"],   # 장소 확보 inputs.json의 장비 요청만 — 바뀜 판정·선행 대기 대상이 아니다(3-3, 7-4)
        doc_kind="official", review_rewrite=True, temperature=0.3, max_tokens=1500,
        review_temperature=0.1, rewrite_temperature=0.3,
        check=_check(["title", "date", "time", "venue", "capacity"], _OFFICIAL),
        schedule=[
            _T(key="coop_letter", title="협조 공문 발송", offset_days=-28, module="coop_letter",
               depends_on=["internal_approval"]),
        ],
    ),
    ModuleManifest(
        id="venue", name="장소 확보", stage=2,
        description="장소 신청 6항목 정리표와 협조 공문 초안, 신청 기한 알림. 예약 화면 입력은 사람이 한다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["ends_at", "venue", "audience.capacity", "audience.external", "organizer"],
        uses_llm=True,
        # 정리표(report)가 본체다. 뒤에 붙는 공문 초안 구획은 sub_checks['letter'](official)로 검사한다(3-4).
        doc_kind="report", temperature=0.3, max_tokens=1500,
        check=_check(["title", "date", "time", "venue", "capacity"], _REPORT),
        sub_checks={"letter": _check(["title", "date", "time", "venue"], _OFFICIAL)},
        schedule=[
            # D-30은 규정 기한이 아니라 장소를 먼저 잡기 위한 권장 시점이다.
            _T(key="venue_request", title="장소 확보 신청 (일찍 예약 권장)", offset_days=-30, module="venue",
               depends_on=["internal_approval"],
               note="규정 기한은 D-7이다. 인기 장소는 일찍 예약해 둔다."),
            # 교직원 신청 기준: 해송홀 7일 전(3-1-16 제4조), 학생회관 7일 전(3-1-21 제4조),
            # 체육관 1주일 전(3-1-17 제10조). 1개월 전은 대외 기관·단체가 사용자일 때만이다.
            _T(key="venue_deadline", title="장소 신청 기한 (해송홀·학생회관 7일 전, 체육관 1주일 전)",
               offset_days=-7, module="venue",
               note="교직원 신청 기준. 대외 기관·단체가 직접 신청할 때만 학생회관·체육관이 1개월 전이다."),
        ],
    ),
    ModuleManifest(
        id="scenario", name="행사 시나리오", stage=2,
        description="사회자 대본과 진행 순서를 쓴다.",
        requires=["title", "starts_at", "program"],
        uses=["ends_at", "venue.name", "organizer"],
        reads_artifacts=["plan"], uses_llm=True,
        roster_fields=_SCENARIO_FIELDS,   # 명단은 작업 depends_on 대상이 아니다(reads_artifacts는 그대로)
        doc_kind="scenario", temperature=0.5, max_tokens=6000, timeout_s=300,
        check=_check(["title", "date", "venue"], _SCENARIO),
        schedule=[
            _T(key="scenario", title="행사 시나리오 작성", offset_days=-10, module="scenario"),
        ],
    ),
    ModuleManifest(
        id="press", name="보도자료", stage=2,
        description="행사 보도자료를 쓴다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["purpose", "summary", "program", "organizer", "audience"],
        # 7단계(질문 15): report를 뺐다 — 사전형에 '결과보고 바뀜'·선행 대기가 붙지 않게. 사후형은 같은 사실 원천(출석)을 읽는다
        reads_artifacts=["plan"], uses_llm=True,
        doc_kind="press", review_rewrite=True, temperature=0.5, max_tokens=1500,
        review_temperature=0.1, rewrite_temperature=0.35,
        check=_check(["title", "date", "venue", "organizer"], _PRESS),
    ),
    # ---- 3단계: 명단에서 나오는 것 ----------------------------------------------
    ModuleManifest(
        id="roster", name="참석자 명단", stage=3,
        description="응답 파일(엑셀 등)이나 모집 페이지에서 명단을 가져와 정리한다.",
        requires=["title"], uses=["audience.capacity"],
        handles_personal_data=True, uses_llm=False,   # 열 대응은 동의어 규칙 + 사용자 확인(질문 7)
        screen="roster",
        schedule=[
            _T(key="recruit_close", title="모집 마감·명단 정리", offset_days=-7, module="roster",
               related_modules=["recruit_page"], depends_on=["recruit_open"],
               note="모집 페이지를 썼으면 응답 가져오기 → 명단 확정 → 구글 쪽 원본 삭제"),
        ],
    ),
    ModuleManifest(
        id="nameplate", name="명패", stage=3,
        description="명단에서 명패를 만든다.",
        requires=["title"], uses=["organizer"],
        reads_artifacts=["roster"], handles_personal_data=True,
        screen="print", roster_fields=_NAMEPLATE_FIELDS,
        schedule=[
            _T(key="print_materials", title="명패·자리배치·서명부 출력", offset_days=-3,
               module="nameplate", related_modules=["signin_paper", "seating"],
               depends_on=["recruit_close"], note="자리배치·서명부 모듈과 함께"),
        ],
    ),
    ModuleManifest(
        id="signin_paper", name="서명부(종이)", stage=3,
        description="출력용 종이 서명부를 만든다.",
        requires=["title", "starts_at"], uses=["venue.name", "organizer"],
        reads_artifacts=["roster"], handles_personal_data=True,
        screen="print", roster_fields=_SIGNIN_FIELDS,
    ),
    ModuleManifest(
        id="seating", name="자리배치", stage=3,
        description="장소와 명단으로 자리배치도를 만든다.",
        requires=["venue.name"], uses=["venue", "audience.capacity"],
        reads_artifacts=["roster"], handles_personal_data=True,
        screen="seating", roster_fields=_SEATING_FIELDS,
    ),
    ModuleManifest(
        id="parking", name="주차등록", stage=3,
        description="모은 차량번호를 주차 할인 사이트에 자동으로 등록한다. AI를 쓰지 않는다.",
        requires=["starts_at"], uses=["ends_at"],
        reads_artifacts=["roster"], handles_personal_data=True, uses_llm=False,
        screen="parking", roster_fields=_PARKING_FIELDS,
        schedule=[
            # key는 그대로 두어 이미 있는 행사의 schedule.json 상태가 읽힌다(8장)
            _T(key="parking", title="차량번호 확정", offset_days=-2, module="parking",
               depends_on=["recruit_close"], note="주차 화면에서 등록 대상을 확정한다"),
            # 입차한 차량만 검색되므로 행사 당일 입차 뒤 등록한다(질문 22). 주말이어도 행사일 그대로
            _T(key="parking_run", title="주차 등록 실행(입차 후)", offset_days=0, module="parking",
               depends_on=["parking"]),
        ],
    ),
    ModuleManifest(
        id="notice", name="참석자 안내 메일·문자", stage=3,
        description="참석자 안내 메일·문자 문안을 쓴다. 발송은 사람이 한다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["ends_at", "venue", "program"],
        reads_artifacts=["roster"], handles_personal_data=True, uses_llm=True,
        # 2단계 문서 기계를 쓴다(질문 25). 검토·재작성 없음, 코드 검사만. AI에는 명단 값이 가지 않는다
        doc_kind="message", screen="doc", temperature=0.4, max_tokens=1200,
        check=_check(["title", "date", "time", "venue"], _MESSAGE),
        schedule=[
            _T(key="notice", title="참석자 안내 문안 준비", offset_days=-5, module="notice",
               depends_on=["recruit_close"]),
        ],
    ),
    # ---- 4단계: 홍보물 (docs/stage4-design.md 1-3·3장·8장) -----------------------------
    # 넷 모두 screen="promo"(한 화면을 탭으로 나눔), doc_kind 없음 — 저장은 app.promo.store(2-1).
    # 개인정보 없음(handles_personal_data=False). 표시판·슬라이드는 AI를 쓰지 않는다(질문 25·27).
    # 바뀜 판정 근거(requires·uses·reads_artifacts)는 3장 각 모듈 '바뀜' 줄과 같다. 포스터 program은 식순을
    # 넣을 때만, 표시판 program은 시간 줄을 쓸 때만 근거에 넣는다(app.promo.store.take_snapshot)
    ModuleManifest(
        id="poster", name="포스터", stage=4,
        description="포스터 시안을 여러 개 만들고, 대표 시안을 A4·A3·16:9 등으로 바꿔 출력한다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["ends_at", "summary", "program", "audience", "organizer"],
        reads_artifacts=["plan"], uses_llm=True,
        screen="promo", temperature=0.8,   # 시안이라 0.8(2-7). 최대 토큰은 PromoSettings.max_tokens
        schedule=[
            # key는 그대로 두어 이미 있는 행사의 schedule.json 상태가 읽힌다(8장). 포스터를 대표로 고르면 '진행 중'
            _T(key="promo", title="홍보 포스터 시안 확정", offset_days=-25, module="poster",
               related_modules=["banner"], depends_on=["plan_draft", "recruit_page_setup", "event_page_setup"],
               note="포스터 대표 시안을 고른다. 모집 QR 주소(구글폼 등)를 먼저 정해 둔다"),
        ],
    ),
    ModuleManifest(
        id="banner", name="현수막·배너", stage=4,
        description="현수막·배너 시안과 발주 지시서를 만든다. 보내는 것은 사람이 한다.",
        # X배너(tall 틀)는 식순 시각·대상(정원)·포스터 입력의 문의처·모집 QR을 인쇄한다 — 바뀜 근거에 넣는다
        # (포스터 입력은 promo.store.take_snapshot이 '@inputs:poster'로 넣는다, 검토 2026-11-17)
        requires=["title", "starts_at", "venue.name"], uses=["ends_at", "organizer", "program", "audience"],
        reads_artifacts=["poster"], uses_llm=True,   # 포스터가 없을 때·'이 판형만 AI 시안'(질문 9)
        screen="promo", temperature=0.8,
        schedule=[
            # 발주(D-20)보다 앞에 견적 근거가 되도록 둔다(질문 31). 시안은 만들지 않는다
            _T(key="banner_items", title="현수막·배너 품목 정하기", offset_days=-30, module="banner",
               note="품목·치수·수량·설치 위치만 정한다(시안 없음). 업체 견적 근거가 된다"),
            # 편람(2014) 현수막 시안 D-20. 지시서를 내보내면 '진행 중', 모든 품목이 '확정'이면 완료 후보
            _T(key="banner_order", title="현수막·배너 발주 의뢰", offset_days=-20, module="banner",
               depends_on=["promo", "banner_items"],
               note="발주 지시서·메일 본문을 만들어 업체에 보낸다. 보내는 것은 사람이 한다. "
                    "인쇄비 집행 절차(예산 확인)를 마쳤는지 확인"),
        ],
    ),
    ModuleManifest(
        id="signage", name="안내 표시판", stage=4,
        description="행사장 안내 표시판(입구·방향·등록 데스크 등)을 A4·A3로 출력한다. AI를 쓰지 않는다.",
        requires=["title", "venue.name"], uses=["starts_at", "program"],
        reads_artifacts=["poster"], uses_llm=False,
        screen="promo",
        schedule=[
            # 3단계 출력 업무(print_materials, D-3)와 같은 날. 편람 '피켓 D-3'
            _T(key="signage_print", title="안내 표시판 출력", offset_days=-3, module="signage",
               depends_on=["promo"]),
        ],
    ),
    ModuleManifest(
        id="slides", name="진행 슬라이드", stage=4,
        description="식전 대기·표지·식순·발표자 소개·QR 화면 슬라이드(16:9)를 만든다. AI를 쓰지 않는다.",
        requires=["title", "starts_at"], uses=["program", "venue.name", "organizer"],
        reads_artifacts=["poster", "scenario"], uses_llm=False,
        screen="promo",
        schedule=[
            _T(key="slides_prepare", title="진행 슬라이드 준비", offset_days=-2, module="slides",
               depends_on=["scenario"], note="리허설(D-1) 전에 발표장 PC에서 열어 본다"),
        ],
    ),
    # ---- 5단계: 참석자가 여는 페이지 ---------------------------------------------
    # 세 모듈 모두 사용자 구글 계정의 Apps Script 웹 앱 한 개를 쓴다(결정 33, 울산대는 M365라 부서 전용 gmail).
    # 화면은 /events/:id/pages/:module(screen 'attendee', docs/stage5-design.md 7-3)
    ModuleManifest(
        id="recruit_page", name="모집 페이지", stage=5,
        description="참석자 모집(참가 신청) 웹 페이지를 구글에 올리고 응답을 명단으로 가져온다. AI를 쓰지 않는다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["ends_at", "summary", "audience", "program", "organizer"],
        handles_personal_data=True, uses_llm=False,   # 질문 23: 페이지 내용은 사실과 고정 문항뿐(결정 15)
        screen="attendee",
        schedule=[
            # 포스터 시안 확정(D-25)보다 하루 앞 — 포스터 QR에 이 주소가 들어간다
            _T(key="recruit_page_setup", title="모집 페이지 만들기·시험 신청", offset_days=-26,
               module="recruit_page", depends_on=["plan_draft"],
               note="포스터 QR에 이 주소가 들어간다. 페이지를 올린 뒤 시험 신청 1건을 가져와 확인한다"),
            _T(key="recruit_open", title="참석자 모집 시작", offset_days=-21, module="recruit_page",
               depends_on=["promo"],
               note="모집 페이지 [접수 열기]. 웹 앱을 쓰지 않으면 폼 주소(구글폼 등)를 포스터 시안(D-25) 전에 정한다"),
        ],
    ),
    # 행사 소개 페이지(docs/event-page-design.md 10장): 포스터·현수막 QR이 가리키는 곳(E2). 개인정보 없음 — 명단을
    # 읽지 않고, 이름 공개를 켜지 않으면 발표자 이름도 싣지 않는다(8장). AI는 소개글 초안만(E4, 사람이 확인)
    ModuleManifest(
        id="event_page", name="행사 소개 페이지", stage=5,
        description="포스터 QR로 여는 행사 안내 페이지를 구글에 올리거나 파일로 내보낸다. "
                    "날짜·장소 같은 사실은 행사 정보에서 그대로 넣고, 소개글만 AI 초안을 사람이 확인한다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["ends_at", "kind", "purpose", "summary", "venue", "audience", "program", "organizer"],
        reads_artifacts=["recruit_page", "poster", "notice", "plan"],
        handles_personal_data=False, uses_llm=True,
        screen="attendee",
        schedule=[
            # 모집 페이지 만들기와 같은 날 — 포스터 시안 확정(D-25)의 QR이 이 주소를 가리킨다(6-4)
            _T(key="event_page_setup", title="행사 소개 페이지 만들기", offset_days=-26, module="event_page",
               related_modules=["recruit_page", "poster"],
               note="소개글을 확인하고 [페이지 올리기] 뒤 휴대폰으로 열어 본다. 포스터 QR이 이 주소를 가리킨다"),
        ],
    ),
    ModuleManifest(
        id="esign", name="전자서명부", stage=5,
        description="행사 당일 휴대전화 손서명을 받고 명단과 대조해 출석 반영·서명 넣은 서명부를 낸다. "
                    "종이 서명부도 함께 둔다. AI를 쓰지 않는다.",
        requires=["title", "starts_at"], uses=["venue.name", "ends_at", "organizer"],
        # 서명 이미지는 어떤 공급자에도 보내지 않는다(2-11) — AI를 쓰지 않는 모듈이라 요청 자체가 없다
        reads_artifacts=["roster"], handles_personal_data=True, uses_llm=False,
        screen="attendee", roster_fields=_ESIGN_FIELDS,
        schedule=[
            # 3단계 print_materials(D-3)와 같은 날
            _T(key="esign_prepare", title="전자서명 준비(접수대 QR·서명 링크)", offset_days=-3, module="esign",
               depends_on=["recruit_close"],
               note="접수대 QR을 출력한다. 개인 링크면 안내 문안(D-5)에 〔서명 링크〕 칸을 확인한다. 종이 서명부도 함께"),
            _T(key="event_day", title="행사 진행, 서명 받기", offset_days=0, module="esign",
               note="공용 서명 QR은 시작 30분 전부터 열린다"),
        ],
    ),
    ModuleManifest(
        id="survey", name="만족도조사", stage=5,
        description="만족도조사 페이지와 문항을 만들고 응답을 집계한다. 주관식 요약만 AI(선택).",
        requires=["title", "starts_at"], uses=["program", "purpose", "ends_at"],
        reads_artifacts=["roster"], uses_llm=True,
        # 질문 25·26: 주관식에 이름이 섞일 수 있어 원본은 개인정보(private/survey/)
        handles_personal_data=True,
        screen="attendee",
        schedule=[
            _T(key="survey", title="만족도조사 열기·안내", offset_days=1, module="survey",
               note="폐회 때 QR, 다음 날 안내 문안 링크"),
            # 기본 마감(종료 + 7일) 다음 날
            _T(key="survey_close", title="만족도 응답 가져오기·집계", offset_days=8, module="survey",
               depends_on=["survey"], note="집계를 저장하면 구글 쪽 원본을 지운다"),
        ],
    ),
    # ---- 6단계: 영수증 인식 (docs/stage6-design.md 1-4·8장). 2026-11-20 대표 지시로 회계는 영수증 인식만 남겼다 ----
    # screen="accounting"(영수증 화면). AI는 영수증 인식(이미지 입력 — 모든 공급자, 2026-11-20 D3·D5)뿐이다
    ModuleManifest(
        id="receipts", name="영수증 인식", stage=6,
        description="영수증·거래명세서·세금계산서 사진이나 PDF에서 AI가 금액·날짜를 읽고 앱이 맞는지 검사한다. "
                    "사람이 원본 옆에서 확인한다.",
        requires=[], uses=["budget", "starts_at", "ends_at"],
        handles_personal_data=True, uses_llm=True,
        screen="accounting",
        schedule=[
            _T(key="receipts_collect", title="영수증·증빙 올리기", offset_days=2, module="receipts",
               depends_on=["event_day"],
               note="거래명세서·종이 세금계산서·카드전표·인쇄물·물품 사진을 올리고 원본 옆에서 확인"),
        ],
    ),
    # ---- 7단계: 마무리 (docs/stage7-design.md 1-3·6-1·7장) ------------------------------------
    ModuleManifest(
        id="report", name="결과보고", stage=7,
        description="행사 결과보고서(상세·1장 요약)와 결과보고 내부결재 기안 본문을 쓴다. "
                    "표와 숫자는 앱이 출석·만족도·집행·회고 기록에서 그대로 넣는다.",
        requires=["title", "starts_at", "venue.name"],
        uses=["purpose", "summary", "program", "budget", "audience"],
        # 모두 메타만 읽는다(2-1). receipts는 확정 수·합계(집행 표는 예산표 합계와 확정 영수증 합).
        # esign·signin_paper·poster는 넣지 않는다 — [사실] 탭이 메타를 읽어 보이기만(바뀜·선행 대기 없음)
        reads_artifacts=["plan", "survey", "retro", "receipts"],
        reads_inputs=["press"],        # 결과 문구 [보도자료에서 가져오기](질문 15)
        uses_llm=True,
        doc_kind="report", review_rewrite=True, temperature=0.3, review_temperature=0.1, rewrite_temperature=0.3,
        max_tokens=3000,
        check=_check(["title", "date", "venue"], _REPORT),
        sub_checks={"summary": _check(["title", "date", "venue"], _REPORT),
                    "approval_body": _check(["title", "date"], _OFFICIAL)},
        roster_fields=["checked_in", "attendance", "category"],
        # 사진은 어떤 공급자로도 보내지 않는다(S3) — 결과보고 지침 조립(report.prompt)은 사진을 싣지 않는다
        schedule=[
            # 선행은 알림만(질문 12)
            _T(key="result_report", title="결과보고", offset_days=14, module="report",
               depends_on=["retro_finalize", "receipts_collect", "survey_close", "checkin_reflect"],
               note="D+14는 앱 기본값이다(규정상 학교 공통 기한 없음). 사업단 행사는 사업단 지침의 기한을 확인해 "
                    "날짜를 옮긴다. 회고 정리보다 앞당기면 결과보고 화면에서 회고를 함께 확정할 수 있다"),
        ],
    ),
    ModuleManifest(
        id="retro", name="회고 기록", stage=7,
        description="잘된 점·아쉬운 점·다음에 바꿀 점을 항목으로 기록하고 다음 행사로 이어받는다.",
        requires=["title"], uses=["starts_at", "program"],
        reads_artifacts=["survey", "receipts"],   # 메타만(사실 카드)
        uses_llm=True,                 # AI 제안 1회(질문 27). 붙여 넣은 의견 원문은 보내지 않음
        handles_personal_data=True,    # 붙여 넣은 의견(private/retro/) — 결정 37 삭제 흐름
        screen="retro",
        schedule=[
            # key 'retro'는 그대로 두어 이미 있는 행사의 schedule.json 상태가 읽힌다
            _T(key="retro", title="회고 메모", offset_days=3, module="retro", depends_on=["checkin_reflect"],
               note="기억이 생생할 때 잘된 점·아쉬운 점·다음에 바꿀 점을 적는다. 사람 이름 대신 역할로"),
            _T(key="retro_finalize", title="회고 정리", offset_days=9, module="retro",
               depends_on=["retro", "survey_close", "receipts_collect"],
               note="만족도·비용이 들어온 뒤 제안을 받아 확정한다. 확정본만 결과보고가 읽는다"),
        ],
    ),
    ModuleManifest(
        id="feature_request", name="기능추가 요청", stage=7,
        description="필요한 기능·불편한 점을 관리자 요청함으로 보내고 처리 상태를 본다. 따로 가입할 필요는 없다.",
        # 1.8 [AI로 정리]가 AI를 쓴다(원문만 보내기는 AI 없이도 됨) — 설정의 문서별 AI에서 따로 고를 수 있게
        uses_llm=True, scope="app",   # 단계 공개의 예외(질문 6-1 (a)) — registry.stage_exempt
    ),
    ModuleManifest(
        id="feature_inbox", name="요청함(관리자)", stage=7,
        description="동료가 보낸 기능 요청을 가져와 AI로 분석하고 상태·답을 정한다. "
                    "채택한 요청은 개발 할 일 초안으로 만들고, 등록은 사람이 한다.",
        # 관리 열쇠(frinbox:default)가 있는 PC에서만 쓴다(S15)
        uses_llm=True, handles_personal_data=True,
        scope="app",
    ),
]

_BY_ID: dict[str, ModuleManifest] = {m.id: m for m in MODULES}

# 모듈 id → 근거 날짜 공급 함수(docs/stage2-design.md 2-4). (행사, 문서별 입력 dict) → 문서에 나와도 되는 날짜.
# 사실 대조 check_document(extra_dates=...)에 넘긴다. 선언 데이터(ModuleManifest)와 섞지 않으려고 따로 둔다.
# 채우는 것은 E(검사 확장) 단위다.
FactDates = Callable[[Event, dict], list[date]]
from app.checks.fact_dates import TABLE as _FACT_DATES_TABLE  # noqa: E402 — registry를 import하지 않음(순환 없음)
FACT_DATES: dict[str, FactDates] = dict(_FACT_DATES_TABLE)


def get(module_id: str | None) -> ModuleManifest | None:
    if module_id is None:
        return None
    return _BY_ID.get(module_id)


def all_modules() -> list[ModuleManifest]:
    return list(MODULES)


def enabled_modules() -> list[ModuleManifest]:
    """지금 열린 모듈(IMPLEMENTED_STAGE 이하 + 공개 플래그)."""
    return [m for m in MODULES if is_enabled(m)]


# ---- 행사 종류별 기본 문서 구성(docs/decisions.md 41, 2026-11-22 대표 피드백) ---------------
# 새 행사에서 종류를 고르면 '만들 문서 고르기'를 이 표대로 미리 체크한다(사용자가 직접 바꾼 체크는 덮지 않는다).
# 종류를 고르지 않았거나 표에 없는 종류면 BASE_DEFAULT_MODULES. 열리지 않은(공개 전) 모듈은 화면이 거른다.
# 표는 여기 하나뿐이다 — 프런트는 GET /api/modules/kind-defaults로 받아 쓴다(못 받으면 BASE만, eventFormLogic.ts).
BASE_DEFAULT_MODULES: tuple[str, ...] = ("schedule", "plan", "budget_table")
KIND_DEFAULT_MODULES: dict[str, tuple[str, ...]] = {
    "세미나": ("schedule", "plan", "budget_table", "venue", "scenario", "press",
              "roster", "nameplate", "signin_paper", "notice", "poster", "banner", "slides",
              "recruit_page", "event_page", "survey", "receipts", "report", "retro"),
    # 특강: 연사 한 명의 강연 — 명패(연사)·모집·소개 페이지·만족도, 강사료 영수증
    "특강": ("schedule", "plan", "budget_table", "venue", "scenario",
            "roster", "nameplate", "signin_paper", "notice", "poster", "slides",
            "recruit_page", "event_page", "survey", "receipts", "report", "retro"),
    "공유회": ("schedule", "plan", "budget_table", "venue", "scenario",
              "roster", "signin_paper", "notice", "poster", "slides",
              "event_page", "survey", "report", "retro"),
    "경진대회": ("schedule", "plan", "budget_table", "venue", "coop_letter", "scenario", "press",
                "roster", "nameplate", "signin_paper", "notice", "poster", "banner", "signage", "slides",
                "recruit_page", "event_page", "survey", "receipts", "report", "retro"),
    "설명회": ("schedule", "plan", "budget_table", "venue", "scenario",
              "roster", "signin_paper", "notice", "poster", "slides",
              "recruit_page", "event_page", "survey", "report", "retro"),
    "워크숍": ("schedule", "plan", "budget_table", "venue", "scenario",
              "roster", "nameplate", "signin_paper", "seating", "notice", "slides",
              "survey", "receipts", "report", "retro"),
}


def kind_default_modules(kind: str | None) -> tuple[str, ...]:
    """행사 종류의 기본 문서 구성. 모르는 종류·'기타'·None이면 기본(계획서·예산표·일정표)."""
    return KIND_DEFAULT_MODULES.get(kind or "", BASE_DEFAULT_MODULES)


# ---- 3단계: 명단을 쓰는 모듈(docs/stage3-design.md 1-2·7-2) ----------------------------
# 명단·개인정보 API는 '모듈'이 하나가 아니라 이 모듈들이 함께 쓰는 바탕이다. 그래서 이 가운데 하나라도
# 열리면 명단(/roster)·개인정보(/privacy) API를 연다 — 명패만 열고 명단을 못 채우는 일이 없게.
# 5단계: 모집·전자서명·만족도만 열어도 명단·삭제 화면이 열려야 한다(docs/stage5-design.md 1-3)
ROSTER_MODULES: tuple[str, ...] = ("roster", "nameplate", "signin_paper", "seating", "parking", "notice",
                                   "recruit_page", "esign", "survey")

# ---- 5단계: 참석자 페이지 모듈(docs/stage5-design.md 7-2) ---------------------------------
ATTENDEE_PAGE_MODULES: tuple[str, ...] = ("recruit_page", "esign", "survey", "event_page")
# 산출물 읽기 계약(2-11): 다른 모듈이 reads_artifacts로 이 모듈을 읽으면 메타만 받는다.
# esign → attendee.esign.artifact_summary()(건수·증빙 여부·파일 경로·기록표 해시). 서명 이미지·성명·소속 없음
# 6단계(docs/stage6-design.md 1-4·2-6): 서명부·영수증도 메타 요약만 — accounting.meta.read_artifact_meta가
# 공용 디스패처다. 요약의 summary_sha256이 artifact_hashes(바뀜 판정)에 들어간다(docs/store.artifact_sha)
# 7단계(docs/stage7-design.md 1-3·2-1, 질문 16): 만족도·회고도 메타 요약만(SurveyArtifactSummary·RetroArtifactSummary).
# 디스패처는 중립 자리 app.artifacts_meta.read_artifact_meta로 옮겼다(accounting.meta는 다시 내보내기)
META_ONLY_ARTIFACTS: frozenset[str] = frozenset({"esign", "signin_paper", "receipts", "survey", "retro"})

# ---- 6단계: 회계 모듈(docs/stage6-design.md 7-2) ---------------------------------------
# 2026-11-20 대표 지시: 회계 모듈은 영수증 인식 하나만 남았다
ACCOUNTING_MODULES: tuple[str, ...] = ("receipts",)


def attendee_pages_enabled() -> bool:
    """설정 경로(/api/attendee-pages/*)가 열렸는가(5단계 모듈 가운데 하나라도 열림, 7-2)."""
    return any(is_enabled(_BY_ID[mid]) for mid in ATTENDEE_PAGE_MODULES)


def roster_enabled() -> bool:
    """명단·개인정보 API가 열렸는가(ROSTER_MODULES 가운데 하나라도 열림)."""
    return any(is_enabled(_BY_ID[mid]) for mid in ROSTER_MODULES)


def require_enabled(module_id: str, message: str = "아직 열리지 않은 모듈입니다.") -> ModuleManifest:
    """3단계 API가 모듈이 열리지 않았으면 404 not_found를 낸다(IMPLEMENTED_STAGE·UOU_EVENT_HELPER_MODULES).

    module_id '@roster'는 roster_enabled()로 판정한다. 열렸으면 그 모듈 선언(@roster면 roster)을 돌려준다.
    """
    from app.api.deps import ApiError   # api → registry 순환을 피해 늦게 부른다
    if module_id == "@roster":
        if not roster_enabled():
            raise ApiError(404, "not_found", message)
        return _BY_ID["roster"]
    m = get(module_id)
    if m is None or not is_enabled(m):
        raise ApiError(404, "not_found", message)
    return m
