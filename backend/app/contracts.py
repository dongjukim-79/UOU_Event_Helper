"""영역 사이의 계약 — 설정, 일정, 산출물, 사실 대조, API 응답 형태.

여러 사람이 동시에 구현하므로 이 파일의 이름·필드를 바꾸지 않는다. 바꿔야 하면 먼저 합의한다.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.events.schema import BudgetItem, Event
from app.llm.base import ProviderConfig, default_provider_config

# ---- 설정 (settings.json, 비밀값 없음) --------------------------------------

class Profile(BaseModel):
    name: str = ""
    department: str = ""
    phone: str = ""
    email: str = ""


class EngineSettings(BaseModel):
    # 옛 칸(1단계, 읽는 코드 없었음). 읽을 때 parking_engine_dir로 옮기고 비운다(docs/stage3-design.md 1-3).
    parking_engine_path: str | None = None
    # ---- 3단계 (모두 기본값) ----
    parking_engine_dir: str | None = None       # Parking 루트(래퍼가 <dir>/automation/nicepark.js를 부른다)
    parking_base_url: str = "https://npdc-i.nicepark.co.kr/"
    parking_headless: bool = True

    @model_validator(mode="before")
    @classmethod
    def _move_engine_path(cls, data):
        """옛 parking_engine_path가 nicepark.js 경로면 두 단계 위(Parking 루트), 폴더면 그대로 engine_dir로."""
        if not isinstance(data, dict):
            return data
        old = data.get("parking_engine_path")
        if old and not data.get("parking_engine_dir"):
            data = dict(data)
            raw = str(old).strip()
            if raw.lower().endswith(".js"):
                # <root>/automation/nicepark.js → <root>. 윈도우 경로(드라이브 문자·역슬래시)는 윈도우 규칙으로 자른다
                windows = "\\" in raw or (len(raw) > 1 and raw[1] == ":")
                path = PureWindowsPath(raw) if windows else PurePosixPath(raw)
                root = path.parent.parent
                data["parking_engine_dir"] = str(root) if str(root) not in ("", ".") else None
            else:
                data["parking_engine_dir"] = raw
            data["parking_engine_path"] = None
        return data


class ExporterSettings(BaseModel):
    """HWPX·PDF 내보내기 설정(docs/stage2-design.md 5-3). Chromium 점검 결과는 저장하지 않는다."""
    node_path: str | None = None                # None이면 PATH의 node
    font_dirs: list[str] = Field(default_factory=list)   # 사용자 PC에 설치된 글꼴 폴더(기본 비움)


class PromoSettings(BaseModel):
    """4단계 홍보물 설정(docs/stage4-design.md 7-1). 모두 기본값 — 1~3단계 settings.json도 그대로 읽힌다.

    판형별 값(min_pt·qr_min·safe_mm)은 덮어쓰기 표다. 키는 판형 id('a4_p' 등, PROMO_FORMATS) 또는 판형 갈래
    ('banner' = 가로·세로 현수막, 'xbanner' = X배너·가로등 배너·입간판). 비면 PromoFormat에 적힌 기본값을 쓴다.
    단위는 그 판형의 단위를 따른다(mm 판형: min_pt는 pt, qr_min·safe_mm는 mm / px 판형: px).
    """
    png_max_pixels: int = Field(default=18_000_000, gt=0)   # 한 번 찍는 PNG 화소 상한(질문 35, 4-4)
    variant_keep: int = Field(default=12, ge=1)             # 행사·모듈당 보관하는 시안(생성본) 수(2-1)
    max_tokens: int = Field(default=9_000, gt=0)            # 시안 요청 최대 토큰(2-7, 실측 최대 5,961의 약 1.5배)
    min_pt: dict[str, float] = Field(default_factory=dict)   # 글자 하한 덮어쓰기(6-2, 모두 추정 — 설정값)
    qr_min: dict[str, float] = Field(default_factory=dict)   # QR 최소 한 변 덮어쓰기(2-4)
    safe_mm: dict[str, float] = Field(default_factory=dict)  # 안전 여백 덮어쓰기(3-2 'X배너 30mm(설정값)')
    qr_min_module_px: float = Field(default=6, gt=0)        # 화면 판형 QR 모듈 하한(2-4, 6-4)
    fit_floor: float = Field(default=0.5, gt=0, le=1)       # 맞춤 고리 --fs-scale 하한(4-3)
    # 앱 밖으로 나가는 파일의 글꼴(질문 10 확정 (b) — 2026-11-17). brand = 윤고딕(파일이 없으면 앱 동봉 Pretendard),
    # pretendard = 업체·배포 파일만 Pretendard(fonts.resolve(include_brand=False))
    vendor_font: Literal["pretendard", "brand"] = "brand"
    post_approval: str = ""                     # 교내 게시 승인처(부서 설정, 질문 22). 비면 지시서에 [확인 필요]


# 설정 파일 판 번호. 2 = 2026-11-20 LLM 설정 개편(D9) — 이보다 낮은(또는 칸이 없는) 파일을 읽으면
# LLM 설정(providers·default_provider·module_providers·precise_provider)을 버리고 기본(클로드 CLI)으로 바꿔
# 저장한다(app.settings.load). 프로필·연동 등 LLM 밖 설정은 그대로 둔다.
SETTINGS_SCHEMA_VERSION = 2


class Settings(BaseModel):
    schema_version: int = SETTINGS_SCHEMA_VERSION
    events_root: str | None = None              # None이면 처음 실행 화면
    profile: Profile = Field(default_factory=Profile)
    # 기본은 구독 CLI '클로드' 하나(D1·D9). 코덱스·제미나이 CLI는 대등한 선택지, API 형태는 고급·옵션(D2)
    providers: list[ProviderConfig] = Field(default_factory=lambda: [default_provider_config()])
    default_provider: str | None = "claude"
    module_providers: dict[str, str] = Field(default_factory=dict)  # 모듈 id → 공급자 id(자동 넘김 없음)
    engines: EngineSettings = Field(default_factory=EngineSettings)
    holidays_extra: list[date] = Field(default_factory=list)
    brand_font_dir: str | None = None           # 학교 서체(윤고딕) 폴더. None이면 저장소의 Claude_Design_MD_UOU/UOU_CI_font
    # ---- 2단계 (모두 기본값 — 1단계 settings.json도 그대로 읽힌다) ----
    default_bundle: str = "example-default"     # 새 행사의 template_bundle 기본값
    exporter: ExporterSettings = Field(default_factory=ExporterSettings)
    # ---- 4단계 (기본값 — 옛 settings.json도 그대로 읽힌다) ----
    promo: PromoSettings = Field(default_factory=PromoSettings)
    # ---- 5단계 (docs/stage5-design.md 7-1, 기본값 — 옛 settings.json도 그대로 읽힌다) ----
    attendee_pages: AttendeePageSettings = Field(default_factory=lambda: AttendeePageSettings())
    # ---- 6단계 (docs/stage6-design.md 7-1, 기본값 — 옛 settings.json도 그대로 읽힌다) ----
    accounting: AccountingSettings = Field(default_factory=lambda: AccountingSettings())
    # ---- 7단계 (docs/stage7-design.md 6-1·6-5·9-4, 기본값 — 옛 settings.json도 그대로 읽힌다) ----
    feature_requests: FeatureRequestSettings = Field(default_factory=lambda: FeatureRequestSettings())
    # '미리 써 보기 모듈'(9-4): 공개 전(IMPLEMENTED_STAGE 밖) 모듈을 이 PC에서만 연다. 환경변수 플래그와 합집합.
    # 비밀이 아니다. registry.set_preview_modules로 등록부에 알린다(settings.save·앱 시작)
    preview_modules: list[str] = Field(default_factory=list)
    # 지난 회고 후보로 더 볼 공유 폴더(3-2-6). 가져온 회고는 설정 폴더 retro_library/
    retro_library_paths: list[str] = Field(default_factory=list)


# ---- 일정 ------------------------------------------------------------------

TaskStatus = Literal["예정", "진행 중", "완료", "건너뜀"]


class TaskState(BaseModel):
    """schedule.json에 저장되는 업무별 상태."""
    status: TaskStatus = "예정"
    manual_date: date | None = None      # 사용자가 직접 옮긴 날짜 (행사일이 바뀌어도 유지)
    memo: str = ""
    removed: bool = False                # 이 행사에서 뺀 기본 업무
    # ---- 7단계 (docs/stage7-design.md 1-3·3-2-2·3-2-7, 기본값 — 옛 schedule.json도 그대로 읽힌다) ----
    # 완료·건너뜀이 된 날(서울 날짜). 예정·진행 중으로 되돌리면 지운다. 사람이 고칠 수 있다(SchedulePatch.done_on)
    done_on: date | None = None
    # 회고의 오프셋 조정 제안을 사람이 [적용]한 값. 있으면 등록부 기본 offset_days 대신 쓴다(행사일이 바뀌면 따라감)
    offset_override: int | None = Field(default=None, ge=-365, le=365)


class CustomTask(BaseModel):
    """사용자가 이 행사에만 추가한 업무."""
    key: str
    title: str
    offset_days: int
    module: str | None = None
    human_only: bool = True


class ScheduleFile(BaseModel):
    tasks: dict[str, TaskState] = Field(default_factory=dict)
    custom: list[CustomTask] = Field(default_factory=list)


class PlannedTask(BaseModel):
    """화면에 나가는 계산된 업무."""
    key: str
    title: str
    offset_days: int
    due: date                     # 주말·공휴일이면 옮긴 날짜: 행사 전 업무는 앞 평일, 행사 뒤 업무는 다음 평일,
                                  # 행사 당일 업무는 행사일 그대로 (manual_date가 있으면 그것)
    nominal: date                 # 옮기기 전 날짜
    shifted: bool                 # 주말·공휴일 때문에 옮겨졌는지
    manual: bool                  # 사용자가 직접 날짜를 정했는지
    status: TaskStatus
    module: str | None
    module_name: str | None
    human_only: bool
    depends_on: list[str]
    blocked_by: list[str]         # 완료되지 않은 선행 업무 key (알림용)
    overdue: bool                 # due < 오늘 이고 완료·건너뜀이 아님
    is_today: bool
    memo: str
    custom: bool
    # 6단계(docs/stage6-design.md 8장): 연결 모듈이 낸 하위 상태('n/N 저장' 등)와 완료 후보. 상태를 바꾸지는 않는다
    progress: str | None = None
    done_hint: bool = False
    # ---- 7단계 (docs/stage7-design.md 1-3, 기본값) ----
    done_on: date | None = None          # TaskState.done_on 그대로
    offset_override: int | None = None   # 있으면 offset_days가 이 값이다(default_offset_days = 등록부 기본값)
    default_offset_days: int | None = None
    # 행사를 만든 날보다 기한이 앞선(만들 때 이미 지난) 끝나지 않은 업무. 기한 지남(overdue)으로 세지 않고
    # 화면이 '만들기 전에 지난 업무'로 묶어 한꺼번에 완료·건너뜀으로 표시하게 한다
    before_created: bool = False


class RemovedTask(BaseModel):
    """이 행사에서 뺀 업무 — 화면에서 다시 넣을 수 있게 key와 제목만."""
    key: str
    title: str


class ScheduleView(BaseModel):
    event_id: str
    today: date
    d_day: int                    # 행사일 - 오늘 (양수 = 남은 날)
    tasks: list[PlannedTask]      # due 순
    focus: list[str]              # 오늘 할 일 + 기한 지남 key (화면 맨 위)
    removed: list[RemovedTask] = Field(default_factory=list)   # 뺀 업무
    # 이 행사에서 고르지 않았거나 아직 공개 전인 모듈의 업무(행사 화면 일정표에서 숨김, 상태는 schedule.json에 남음)
    hidden: list[RemovedTask] = Field(default_factory=list)
    uncovered_years: list[int] = Field(default_factory=list)   # 업무 날짜 중 내장 공휴일 목록에 없는 연도


class ScheduleBulkPatch(BaseModel):
    """여러 업무를 한 번에 완료·건너뜀으로(만들기 전에 지난 업무 묶음)."""
    keys: list[str] = Field(min_length=1)
    status: TaskStatus


class SchedulePatch(BaseModel):
    status: TaskStatus | None = None
    manual_date: date | None = None
    clear_manual_date: bool = False
    memo: str | None = None
    removed: bool | None = None
    # ---- 7단계 (docs/stage7-design.md 1-3, 기본값 — 옛 호출 그대로) ----
    done_on: date | None = None          # 끝낸 날을 사람이 고침(완료·건너뜀 업무만 — 아니면 422)
    offset_override: int | None = Field(default=None, ge=-365, le=365)   # 오프셋 제안 [적용]
    clear_offset_override: bool = False  # 등록부 기본 오프셋으로 되돌림


# ---- 산출물 ----------------------------------------------------------------

class PlanFacts(BaseModel):
    """계획서 meta에 남기는 계획 당시 일시·장소·정원 평문 스냅샷(7단계 P-9, docs/stage7-design.md 1-3·2-1).

    개인정보가 아니다. 계획서 생성본을 채택할 때와 내보낼 때 찍는다. 옛 계획서(이 칸 없음)는 None —
    결과보고 '변경사항'은 바뀐 칸 목록 + 사람이 쓰는 변경 전 값으로 대신한다(3-1-3 〔표:변경〕).
    """
    date: date
    start: str | None = None             # "HH:MM"
    end: str | None = None
    venue: str = ""
    capacity: int | None = None
    at: datetime                         # 찍은 시각


class ArtifactMeta(BaseModel):
    """outputs/<모듈 id>/meta.json"""
    module_id: str
    created_at: datetime
    files: list[str]
    field_hashes: dict[str, str]          # 필드 경로 → 값 해시 (만들 때)
    provider_id: str | None = None
    model: str | None = None
    # ---- 2단계 (모두 기본값 — 옛 meta.json도 읽힌다) ----
    current_file: str = "document.md"
    generated_sha256: str | None = None   # 현재 채택된 생성본 해시. 현재본 해시는 저장하지 않고 읽을 때 디스크에서 계산
    generations: list[GenerationRecord] = Field(default_factory=list)
    artifact_hashes: dict[str, str] = Field(default_factory=dict)   # reads_artifacts 모듈 id → 만들 때 그 현재본 해시
    block_hashes: dict[str, str] = Field(default_factory=dict)      # 고정 블록 표식 → 원천 값 해시
    findings: list[Finding] = Field(default_factory=list)
    checked_sha256: str | None = None     # findings를 만든 원고 해시
    exports: list[ExportRecord] = Field(default_factory=list)
    # ---- 2단계 산출물 저장소 보조 필드(app.docs.store) — 계약에 두어 1단계 write_meta로 써도 사라지지 않게 ----
    latest_generation: str | None = None                  # 마지막으로 들어온 생성본 id(채택 여부와 무관)
    latest_part_sha: dict[str, str] = Field(default_factory=dict)    # 그 생성본의 part → 해시
    dismissed_generations: list[str] = Field(default_factory=list)   # "새 초안 버리기"한 생성본
    parts: dict[str, ArtifactPartState] = Field(default_factory=dict)  # main 밖 part(approval_body 등)의 상태
    check_fingerprint: str | None = None  # main findings를 낸 검사 입력(행사·문서별 입력·근거 날짜)의 지문
    # 필드 경로 → 그 필드 중 AI 서술(지침 '행사 사실')에 들어간 부분의 해시(만들 때). '표 다시 채우기'가
    # 이 값이 지금과 같은 필드(바뀐 곳이 고정 블록에만 나오는 필드)의 '기본정보 바뀜'을 끈다(2-7)
    prose_hashes: dict[str, str] = Field(default_factory=dict)
    # 고치지 않은 생성본에 '표 다시 채우기'만 한 원고의 해시. 이 원고는 '직접 고침'으로 보지 않는다.
    # 새 생성본을 채택하면 지운다
    refilled_sha256: str | None = None
    # ---- 7단계 (docs/stage7-design.md 1-3, 2단계 계약의 작은 변경 — 옛 meta.json은 None) ----
    plan_facts: PlanFacts | None = None   # 계획서(plan)만. 생성본 채택·내보내기 때 그 행사 값


class ArtifactPartState(BaseModel):
    """부속 산출물(approval_body 등)의 채택·검사 상태. main은 ArtifactMeta 필드를 그대로 쓴다."""
    generated_sha256: str | None = None
    refilled_sha256: str | None = None    # main의 refilled_sha256과 같은 뜻
    findings: list[Finding] = Field(default_factory=list)
    checked_sha256: str | None = None
    check_fingerprint: str | None = None
    # ---- 7단계 P-10: AI가 쓰는 두 번째 part(결과보고 1장 요약, docs/stage7-design.md 1-3·3-1-5 — 질문 7-1) ----
    # part 단위로 생성·채택하므로 바뀜 판정 근거·고정 블록 해시·검토 기록을 part마다 둔다. 계획서 기안 본문처럼
    # 코드가 만드는 part는 비워 두고 main 값을 쓴다(own_meta=False — 옛 meta.json 그대로)
    own_meta: bool = False
    generation_id: str | None = None      # 이 part를 채택한 생성본 id(부분만 다시 만든 생성본일 수 있다)
    field_hashes: dict[str, str] = Field(default_factory=dict)
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    prose_hashes: dict[str, str] = Field(default_factory=dict)
    block_hashes: dict[str, str] = Field(default_factory=dict)
    review: list["ReviewNote"] = Field(default_factory=list)
    review_failed: bool = False
    rewrite_rounds: int = 0
    rejected_rewrite: bool = False


class PrivateNames(BaseModel):
    """<행사 폴더>/private/names.json — 고정 블록 칸에 끼울 이름과 행사별 이름 사전. AI 요청에는 쓰지 않는다."""
    guests: dict[int, str] = Field(default_factory=dict)   # 〔내빈:no〕 → 이름
    mc: str = ""                                           # 〔사회자〕 이름
    # 행사별 이름 사전(사용자가 더하는 이름). 2026-11-20 D4로 AI 가림은 없앴고, 기능 요청 내보내기 전 검사·
    # 결과보고 사실 검사처럼 AI와 무관한 개인정보 검사가 쓴다. 칸 이름은 옛 파일과 맞추려고 그대로 둔다
    mask: list[str] = Field(default_factory=list)


# ---- 바뀜 항목(docs/changes-design.md 2장, decisions.md 5장 '바뀜 표시') ----------------------

# 표 다시 채우기 / 다시 만들기 / 다시 내보내기 / 다시 출력 / 다시 올리기(참석자 페이지, docs/changes-design.md 11-4)
Remedy = Literal["refill", "regenerate", "reexport", "reprint", "republish"]
ChangeKind = Literal["기본정보", "문서별 입력", "앞선 산출물", "양식 묶음", "고정 블록",
                     "내보낸 파일", "명단", "받는 사람", "올린 페이지", "판정 못 함"]
PersonMark = Literal["추가", "빠짐", "바뀜"]


class ChangeItem(BaseModel):
    """바뀜 항목 하나. 카드·모듈 화면 띠가 text를 그대로 그린다."""
    kind: ChangeKind
    text: str                                # 완성 문구
    remedy: Remedy | None = None             # 이 항목을 모두 끄는 처방(모듈이 할 수 있는 것 중). 없으면 None


class Changes(BaseModel):
    """한 모듈(한 part)의 바뀜 — app.changes.changes()가 완성해 낸다."""
    items: list[ChangeItem] = Field(default_factory=list)   # 종류당 하나. 무거운 처방 순 → 종류 선언 순
    remedies: list[Remedy] = Field(default_factory=list)    # 띠 단추. 무거운 순(전부 푸는 것 앞, 일부만 푸는 것 뒤)
    partial: dict[Remedy, str] = Field(default_factory=dict)  # 약한 처방이 무엇을 푸는지(예: refill → '장소만')
    note: str | None = None                                 # 옛 문서 안내 한 줄 등
    people: dict[str, list[PersonMark]] = Field(default_factory=dict)  # 사람 id → 표시(출력 대상 기준, 이름 없음)


class ArtifactView(BaseModel):
    module_id: str
    module_name: str
    created_at: datetime
    files: list[str]
    changes: Changes = Field(default_factory=Changes)   # 바뀜 항목(app.changes.changes_all) — 카드가 그대로 그린다
    # ---- 2단계 ----
    user_edited: bool = False             # 현재본이 생성본과 다름
    has_newer_generation: bool = False    # 현재본보다 새 생성본이 있음(사용자 수정본 보호로 채택 안 됨)
    finding_counts: dict[str, int] = Field(default_factory=dict)   # {"오류": n, "주의": m}


# ---- 사실 대조 ---------------------------------------------------------------

# 4단계: '정보'(docs/stage4-design.md 6장 — 지운 외부 자원 수, 빈 공간, 모집 QR 없음 등). 화면은 주의보다 약하게 띄운다
FindingLevel = Literal["오류", "주의", "정보"]
FindingKind = Literal[
    "필수 사실 누락", "요일", "근거 없는 날짜", "금액", "표 합계", "인원", "남은 기호",
    "날짜 표기", "시각 표기", "끝 표시",
    # ---- 2단계 (docs/stage2-design.md 6장) ----
    "항목 기호", "예산 계산", "단가 한도", "금액 한글", "시각 순서", "오전·오후", "외국 문자",
    "주최·주관", "어림 인원", "상투구", "확인 필요", "고정 블록", "장소 기한",
    "회신 기한",        # 협조 공문 회신·요청 기한이 오늘보다 앞섬/행사일보다 뒤(화면에 보낼 때 오늘 기준으로 덧붙임)
    # ---- 2단계 마무리: 기존 종류를 빌려 쓰던 검사를 따로 센다(옛 값은 그대로 두어 저장된 결과도 읽힌다) ----
    "근거 없는 시각",   # 말로 쓴 시각이 행사·진행 시각에 없음(예전 '시각 순서')
    "시간 길이",        # 'N분 후·N분간·N시간 동안'이 진행표 시각으로 잰 길이와 다름
    "내빈",             # 내빈 역할 순서·표식 뒤 '님'(예전 '고정 블록'·'상투구')
    "기관명 겹침",      # '본교 ○○대학교'(예전 '상투구')
    "항목 줄 길이",     # □·ㅇ 항목 한 줄이 김(예전 '항목 기호')
    "보도자료 금액",    # 보도자료에 예산 금액
    # ---- 3단계 (docs/stage3-design.md 6장) ----
    "명단 형식",        # 전화·이메일·차량번호 형태 오류, 비고·표지에 주민번호·계좌·학번 형태(6-1)
    "중복 후보",        # (성명, 전화)·(성명, 이메일)·차량번호가 같은 행(6-1·6-5)
    "동명이인",         # 성명만 같고 소속·연락처가 다름
    "정원",             # 참석·미정 인원이 audience.capacity 초과
    "명단 빈칸",        # 내빈·발표자의 소속·직위가 빔, '직위만' 명패인데 직위 빔
    "동의",             # 미동의인데 값이 있음, 주차 대상에 동의 없는 사람
    "비정형 직위",      # 직위 사전(positions.json)에 없는 직위 — 사전이 비면 돌리지 않음
    "명패 누락",        # 명패 대상인데 누적 출력 기록에 없음, 대상 0명
    "글자 압축",        # 가로 압축 0.75배 미만
    "글꼴 다름",        # 처음 출력과 글꼴 파일 해시가 다름
    "증빙",             # 증빙 표시했는데 서명 스캔본 없음
    "좌석 미배정",      # 참석·미정인데 좌석 없음 / 좌석은 있는데 명단에서 빠짐
    "좌석 중복",        # 한 좌석에 두 사람
    "단상 인원",        # 단상 한 줄이 묶음 상한 초과
    "서열 배치",        # 손으로 옮긴 배치가 중앙 기준 교차 규칙과 어긋남(정보)
    "좌석 부족",        # 좌석 수 < 참석 인원
    "차량번호 형식",    # 주차 대상 번호가 형식이 아님(대상에서 빠짐)
    "엔진 판",          # 주차 엔진 해시가 검증 목록에 없음
    "현장 확인",        # 주차 결과 fail·ambiguous
    "문자 길이",        # 단문 90·장문 2,000바이트 초과
    "끼움 칸",          # 남은 받는 사람 칸 표식, 좌석 칸이 있는데 좌석 미확정
    "받는 사람 없음",   # 받는 사람 0명인 대상군
    "명단 바뀜",        # 출력 뒤 그 모듈이 읽는 명단 필드(roster_fields)가 바뀜
    # ---- 4단계 홍보물 (docs/stage4-design.md 6장) ----
    "넘침",             # 판 밖·잘림·넘친 글·조상에 잘림·쪽 넘침(6-2)
    "겹침",             # 블록 사이 글자·그림 겹침, 가림, 투명 글(6-2·6-3)
    "안전 여백",        # 안전 여백·금지 구역(keepout) 침범(6-2)
    "글자 크기",        # 계산된 글자 크기가 판형 하한 미만(6-2)
    "줄바꿈",           # 어절 중간 줄바꿈(6-2)
    "슬롯",             # data-slot·data-role 수, 숨은 슬롯, 의사 요소 글(6-2·6-4)
    "빈 공간",          # 빈 공간 휴리스틱(정보, 6-2)
    "대비",             # WCAG 대비 미달(6-3)
    "토큰",             # 토큰 밖 색·글꼴·글자 크기·절대 길이, 테마 허용 짝 밖, 그라디언트(6-3)
    "바탕색",           # 교외 게시 품목 바탕 적·흑 계열(6-3)
    "로고",             # 시그니처 대체·크기·형 혼용·짙은 바탕(6-4)
    "QR",               # QR 크기·모듈·여백·주소(6-4)
    "외부 자원",        # 정제기가 지운 외부 참조·렌더 중 막은 요청(6-5)
    "애니메이션",       # @keyframes·animation·transition(6-5)
    "금지 요소",        # filter·backdrop-filter 등(6-5)
    "글꼴 대체",        # 글자별 글꼴 대체, 업체 PDF의 Type 3(6-5)
    "화소",             # PNG 화소 상한·빈 결과(6-5)
    "표식",             # 남은·중복 {{표식}}, 표식 밖 숫자·날짜(6-1)
    "교명",             # 영문 교명·영문 기관명처럼 보이는 문구(6-1)
    "문의처",           # 휴대전화·개인 메일 형태 문의처(6-1)
    "게시 기간",        # 게시 30일 초과, 철거 빈칸(6-6)
    "지시서 빈칸",      # 발주 지시서 품목·확인 빈칸(6-6)
    "지시서 일정",      # 시안 회신·확정·설치 순서 오류(6-6)
    "규격",             # 지주 이용 현수막 조례 규격(정보, 6-6)
    # ---- 5단계 참석자 페이지 (docs/stage5-design.md 6장) ----
    "웹 앱",            # 배포 주소 형식·도달·접근 수준·열쇠(6-1)
    "판",               # Code.gs·Page.html 판·시간대가 앱 기대와 다름(6-1)
    "국외 보관",        # 국외 보관 고지 5항목·이전받는 자 연락처 빠짐(6-2)
    "접수 기간",        # 시간 창·마감·삭제 기한 순서(6-2·6-3)
    "시험 제출",        # 시험 제출 확인 전 접수 열기(질문 22)
    "서명 대조",        # 확인 필요·명단 외·중복 서명(6-3)
    "서명 형식",        # 서명 PNG 검증 실패(6-5)
    "서명 재사용",      # 같은 서명 이미지 해시가 여러 사람(6-3)
    "응답 적음",        # 만족도 응답 적음·응답 수 > 출석자 수(6-4)
    "응답 형식",        # 가져온 웹 앱 응답 형식 오류·접수 번호 형식(R19, 6-5)
    "QR 토큰",          # 서명·현장 토큰이 든 주소를 홍보물 QR에(R12, 6-6)
    "날짜 섞임",        # 행사 소개 글(소개글·한 줄 요약·식순)에 날짜 — 정보 칸이 따로 싣는다(event-page-design 4-2)
    "시각 섞임",        # 〃 시각
    "장소 섞임",        # 〃 장소
    "연락처 섞임",      # 〃 전화·메일
    "요일 섞임",        # 〃 요일
    "금액 섞임",        # 〃 금액(…원)
    "인원 섞임",        # 〃 인원(…명·선착순)
    "행사명 섞임",      # 〃 행사명(지금 소개글 검사는 행사명을 보지 않지만 이름표를 맞춰 둔다)
    # ---- 6단계 회계 (docs/stage6-design.md 6장) ----
    "쪼개기",           # 같은 날·같은 가맹점 영수증 여러 건(6-3)
    "카드 사용",        # 주말·공휴일·자정 이후 법인카드, 카드 사용 사유(6-3)
    "영수증 필수값",    # 증빙 종류·합계·거래일·공급자 사업자번호 없음(6-3, 재실측 R2)
    "사업자번호",       # 사업자번호 체크섬(6-3)
    "공급받는자",       # 공급자 번호가 기관 번호와 같음·공급받는자가 법인(6-3, 질문 30)
    "영수증 합계",      # 합계 ≠ 공급가+부가세(+봉사료), 품목 합, 부가세 10%(6-3)
    "거래일",           # 거래일 창 밖(재실측 R3: 오류)(6-3)
    "승인번호",         # 승인번호 형식(숫자만 세어, 재실측 R4)(6-3)
    "영수증 중복",      # 같은 (승인번호, 합계) 또는 (사업자번호, 거래일, 합계)(6-3)
    "적격증빙",         # 간이영수증·배달앱·기타, 현금영수증 용도, 부가세 없는 카드전표(6-3)
    "개인카드",         # 개인카드 사유서·실물 전표·명세서(6-3·6-4)
    "지급용 영수증",    # 주민번호 칸이 있는 지급용 영수증 — 인식·저장 거부(S11)
    "영수증 파일",      # HEIC·스캔 PDF·형식(6-3)
    # ---- 7단계 마무리 (docs/stage7-design.md 5장) ----
    "표 숫자 재기재",   # 표식 자리(〔표:…〕) 숫자를 본문 문장에 다시 씀(5-1)
    "시제",             # '개선 사항' 밖 예정 표현 / 안의 완료형(5-1)
    "평가어",           # 평가어·효과 서술어 목록(5-1, 질문 11)
    "근거 없는 개선",   # 개선 줄이 확정 회고·주관식 요약과 낱말이 겹치지 않음(5-1)
    "근거 없는 성과",   # 주요 내용·성과·잘된/아쉬운 점 줄의 근거 없음·효과 서술어로 끝남(5-1)
    "목적을 성과로",    # event.purpose 문구 재사용(5-1)
    "만족도 경고",      # 응답 수 > 출석(부풀리기 의심)·응답 적음(5-1, 2-3)
    "필수 붙임",        # 프로필 필수 붙임 누락(5-1, 3-1-2)
    "요약 쪽수",        # 1장 요약 내보내기 2쪽 이상(5-1, 3-1-8)
    "이름",             # 명단·names.json·program.owner 이름 사전 일치(S2·S6)
    "근거와 다른 숫자", # 회고 AI 제안 문장 숫자가 근거 줄에 없음(5-2)
    "개인정보 형태",    # 회고·결과보고 사람 칸·기능 요청 본문의 전화·메일·주민번호·카드·차량번호 형태(S6~S8, 5-3)
    "이슈 초안",        # 이슈 초안·관리자 답 게이트(원문 조각·라벨·URL·셸 메타문자, S12·S14, 5-3)
]


class Finding(BaseModel):
    level: FindingLevel
    kind: FindingKind
    message: str                   # 한국어 설명
    excerpt: str = ""              # 문서에서 걸린 부분 (최대 80자)
    line: int | None = None        # 1부터


class CheckProfile(BaseModel):
    """문서 종류별 서식 프로필(docs/stage2-design.md 6-3). 기본값은 1단계 동작과 같다."""
    date_style: Literal["strict", "press"] = "strict"    # press: '3월 19일(금)' 기사체도 허용
    date_scope: Literal["all", "tables", "none"] = "all" # date_style을 엄격히 볼 범위(시나리오는 진행표 표 안만 — 대본 구어체 날짜는 안 봄)
    time_scope: Literal["all", "tables", "none"] = "all" # 24시각제를 볼 범위(시나리오는 진행표 표 안만)
    end_mark: bool = True                                 # '끝.' 관련 검사
    numbering: bool = True                                # 항목 기호 계층 검사


class CheckOptions(BaseModel):
    required_facts: list[str] = Field(default_factory=lambda: ["title", "date", "venue"])
    # 'title' | 'date' | 'time' | 'venue' | 'capacity' | 'budget_total' | 'organizer'(2단계)
    check_format_rules: bool = True
    require_end_mark: bool = True   # '끝.' 표시 요구
    profile: CheckProfile = Field(default_factory=CheckProfile)


# ---- API 응답 ----------------------------------------------------------------

class SkippedFolder(BaseModel):
    """행사 목록에서 읽지 못해 뺀 폴더(A0). 조용히 사라지지 않게 이유와 함께 알린다."""
    folder: str                    # 행사 루트 기준 폴더 이름
    reason: str                    # 한국어 이유
    needs_update: bool = False     # 더 새 schema_version — "앱 업데이트 필요"


class EventSummary(BaseModel):
    id: str
    title: str
    kind: str
    starts_at: datetime
    d_day: int
    folder: str                    # 행사 루트 기준 폴더 이름
    next_task: str | None          # 가장 이른 미완료 업무 제목
    # 현재본보다 새 생성본(새 초안)이 있는 글 문서 이름(MCP 커넥터·다시 만들기가 남긴 것 — 목록에서 찾게)
    new_drafts: list[str] = Field(default_factory=list)


class EventListView(BaseModel):
    """GET /api/events 응답."""
    events: list[EventSummary]
    skipped: list[SkippedFolder] = Field(default_factory=list)


class EventDetail(BaseModel):
    event: Event
    derived: dict
    folder: str


class ModuleView(BaseModel):
    id: str
    name: str
    stage: int
    description: str
    implemented: bool
    handles_personal_data: bool
    uses_llm: bool
    provider_id: str | None        # 실제로 쓰일 공급자 (모듈별 지정 또는 전역 기본)
    # ---- 3단계 (모두 기본값) — 프런트가 DOC_MODULES 하드코딩 대신 이 값으로 화면을 고른다(7-3) ----
    doc_kind: str | None = None    # ModuleManifest.doc_kind. 있으면 2단계 문서 화면
    screen: str | None = None      # ModuleManifest.screen: doc·roster·print·seating·parking·promo(4단계). None이면 화면 없음
    # ---- 7단계 (기본값) — 'app'이면 행사 화면 모듈 목록·일정에서 빠지고 상단 메뉴로 연다(docs/stage7-design.md 6-1) ----
    scope: Literal["event", "app"] = "event"
    preview: bool = False          # '미리 써 보기 모듈'(Settings.preview_modules)로 열렸는지(공개 단계 밖, 9-4)
    env_flag: bool = False         # 환경변수 UOU_EVENT_HELPER_MODULES로 열렸는지 — 설정 화면 체크로는 닫을 수 없다


class SettingsView(BaseModel):
    settings: Settings
    secrets_present: dict[str, bool]   # 공급자 id → 키 저장 여부
    needs_setup: bool                  # events_root 미설정


class ErrorBody(BaseModel):
    error: str                     # 한국어 메시지
    code: str                      # 'revision_conflict' | 'not_found' | 'invalid' | 'provider' | 'forbidden'
                                   # A0: 'needs_update'(더 새 앱이 저장한 행사를 id로 엶, 409)
                                   # 2단계: 'doc_conflict' | 'job' | 'exporter'
                                   #   | 'too_large'(413, 업로드 상한) | 'official_form'(422, 기안문 꼴 견본)
                                   # 3단계: 'roster_conflict'(409, 명단·좌석 revision 다름) | 'import_format'(422)
                                   #   | 'parking_busy'(409, 주차 전역 잠금) | 'engine'(422, 엔진·node·Chromium 없음)
                                   #   | 'purge_confirm'(422, 삭제 확인 문구 불일치)
                                   # 4단계(docs/stage4-design.md 7-1): 'promo_html'(422, 정제 뒤 main 없음·표식 전부 없음)
                                   #   | 'promo_no_variant'(409, 대표 시안 없이 판형 변환 요청)
                                   #   | 'promo_fact_leak'(422, 외부로 보낼 자유 글에 날짜·장소 등 사실 원문, 2-6)
                                   # 5단계(docs/stage5-design.md 7-1): 'webapp'(502, 웹 앱 도달·형식 오류)
                                   #   | 'webapp_access'(409, 로그인 HTML — 액세스가 '모든 사용자'가 아님)
                                   #   | 'webapp_version'(409, 스크립트 판 다름) | 'webapp_key'(409, 관리 열쇠 불일치·미설정)
                                   #   | 'qr_token'(422, 서명·현장 토큰 든 주소를 홍보물 QR에, R12)
                                   #   | 'page_gate'(409, 14세 미만·시험 미확인·고지 연락처 없음·재원 확인 없음)
                                   #   | 'page_too_large'(422, 웹 앱 속성 8,500바이트 초과)


# =============================================================================
# 2단계 계약 (docs/stage2-design.md 7-1). 모두 기본값을 두어 1단계 파일·응답과 호환된다.
# =============================================================================

# ---- 양식 묶음 ----------------------------------------------------------------

class VenueRule(BaseModel):
    """규정에 없는 시설(부서별 등록값)."""
    facility: str                       # 시설명(VenueInputs.facility 키)
    manager_dept: str = ""              # 관리부서 = 제출처
    lead_days: int | None = None        # 신청 기한 일수. None이면 D-7
    method: str = ""                    # 공문/예약 화면/전화 등
    via: str = ""                       # 경유


class CoopPreset(BaseModel):
    department: str
    request: str


def _default_money_hangul() -> dict[str, bool]:
    return {"coop_letter": True, "plan": True, "in_tables": False}


class BundleOptions(BaseModel):
    """양식 묶음 options.json — 규정에 없는 관행을 켜고 끄는 설정(4-1)."""
    numbering: list[str] = Field(default_factory=lambda: ["1.", "가.", "1)", "가)", "(1)", "(가)", "①", "㉮"])
    bullets_allowed: list[str] = Field(default_factory=lambda: ["□", "○", "ㅇ", "-", "ㆍ"])
    overview_style: Literal["table", "lines"] = "table"
    total_row: Literal["top", "bottom", "keep"] = "bottom"
    money_hangul: dict[str, bool] = Field(default_factory=_default_money_hangul)
    require_end_mark: dict[str, bool] = Field(default_factory=dict)   # 모듈 id → 덮어쓰기(기본: 공문 본문만 True)
    end_after_table: bool = True
    banned_phrases: list[str] = Field(default_factory=list)
    unit_limits: dict[str, int] = Field(default_factory=dict)         # 항목명/비목 → 1인당 상한(원). 6단계: 회의비 식사 한도는 분류 이름 키
    venue_rules_extra: list[VenueRule] = Field(default_factory=list)
    coop_presets: dict[str, list[CoopPreset]] = Field(default_factory=dict)  # 행사 kind → 기본 협조 요청
    font_fallback: str = "신명조"
    # 7단계(docs/stage7-design.md 5-1, 질문 11): 결과보고 평가어 — 앱 기본 목록에 더하기만(빼기 없음)
    report_banned_words: list[str] = Field(default_factory=list)


class OfficialHead(BaseModel):
    """official.json — 미리보기 두문만. 결문·이름·전화는 받지 않는다."""
    org: str = ""
    to_default: str = "수신자 참조"


class TemplateBundle(BaseModel):
    """bundle.json"""
    id: str
    name: str
    builtin: bool = False
    org_label: str = ""
    dept_label: str = ""
    funding_label: str = ""
    kordoc_version: str = ""
    kinds: list[str] = Field(default_factory=list)          # 견본이 있는 모듈 id
    options: BundleOptions = Field(default_factory=BundleOptions)
    created_at: datetime
    updated_at: datetime


class BundleView(BaseModel):
    id: str
    name: str
    builtin: bool
    kinds: list[str]
    guidance: list[str]                 # 추가 지침이 있는 모듈 id
    skeleton_overrides: list[str]
    missing_roles: dict[str, list[str]] # 모듈 id → 견본에 없는 역할
    has_official: bool
    sha256: str                         # 묶음 전체 해시(바뀜 판정)


# ---- 문서별 입력 (outputs/<모듈>/inputs.json) ----------------------------------

class Attachment(BaseModel):
    name: str
    count: int = 1


class CoopRequest(BaseModel):
    department: str
    request: str
    due: date | None = None
    reply_method: str = ""


class Award(BaseModel):
    """경진대회 시상 내역."""
    name: str                           # 상명
    teams: int = 1
    prize: int = 0                      # 상금(원)


PlanExtraSection = Literal["배경·목적", "고려사항", "기대효과"]


class PlanInputs(BaseModel):
    attachments: list[Attachment] = Field(default_factory=list)
    extra_sections: list[PlanExtraSection] = Field(default_factory=list)
    awards: list[Award] = Field(default_factory=list)
    operation_period: str = ""          # 내부결재 '운영기간'. 비면 행사 일시
    main_content: str = ""              # 내부결재 '주요내용'. 비면 program 요약


class CoopLetterInputs(BaseModel):
    approval_ref: str = ""              # 관련 내부결재 번호(날짜). 비면 그 줄을 비우고 주의
    recipients: list[str] = Field(default_factory=list)
    requests: list[CoopRequest] = Field(default_factory=list)
    reply_due: date | None = None
    reply_method: str = ""
    attachments: list[Attachment] = Field(default_factory=list)


ApplicantRole = Literal["전임교원", "비전임교원", "직원", "학생"]


class VenueInputs(BaseModel):
    facility: str | None = None         # None이면 event.venue.kind(VenueKind)에서 유도. 키는 VenueKind 값 또는 VenueRule.facility
    applicant_role: ApplicantRole = "직원"   # Profile에 신분 필드가 없어 기본값 직원
    external_org_user: bool = False
    setup_from: str | None = None       # HH:MM
    teardown_to: str | None = None
    equipment: list[CoopRequest] = Field(default_factory=list)   # 장비 요청의 유일한 입력처(협조 공문이 읽음)


class Guest(BaseModel):
    """내빈. 이름은 여기 없다: private/names.json의 같은 no."""
    no: int                             # 〔내빈:no〕
    affiliation: str = ""
    position: str = ""                  # 공식 직위
    group: str = ""                     # 외부 내빈/본교/발표자 등
    rank: int = 0                       # 그룹 안 소개 순위(높을수록 먼저)
    role: Literal["없음", "인사말씀", "축사"] = "없음"


class McInfo(BaseModel):
    """사회자. 이름은 private/names.json."""
    affiliation: str = ""
    position: str = ""


class ScenarioInputs(BaseModel):
    national_ceremony: Literal["없음", "약식", "정식"] = "없음"
    mc: McInfo = Field(default_factory=McInfo)
    guests: list[Guest] = Field(default_factory=list)   # 3단계 명단이 생기면 명단에서 가져옴


class PressResult(BaseModel):
    text: str                           # 예: "최우수상 ○○팀" — 실명은 넣지 않게 안내


class PressInputs(BaseModel):
    mode: Literal["사전", "사후"] = "사전"
    release_date: date | None = None
    actual_attendance: int | None = None   # 사후형 필수
    results: list[PressResult] = Field(default_factory=list)   # 사후형 필수(없으면 생성 막음)


class BudgetInputs(BaseModel):
    funding_detail: str = ""            # 예산부서·회계구분·계정과목(사용자 입력). 내부결재 기안 본문(3-1)이 씀


# 모듈 id → 문서별 입력 모델. 없는 모듈은 입력이 없다.
DOC_INPUTS: dict[str, type[BaseModel]] = {
    "plan": PlanInputs,
    "budget_table": BudgetInputs,
    "coop_letter": CoopLetterInputs,
    "venue": VenueInputs,
    "scenario": ScenarioInputs,
    "press": PressInputs,
}


# ---- 생성 작업 ----------------------------------------------------------------

JobState = Literal["blocked", "queued", "drafting", "checking", "reviewing", "rewriting",
                   "exporting", "done", "failed", "cancelled",
                   "running"]   # 3단계: 주차 래퍼 실행 중(인쇄는 exporting을 쓴다)

# 화면에 보이는 작업 갈래(JobView.kind). 작업 관리자 안의 세부 종류(generate·export 등)는 'doc'으로 묶는다.
# 4단계: 'promo' — 홍보물 시안 생성·말로 고치기·판형 AI 시안·출력(docs/stage4-design.md 7-4)
# 5단계: 'attendee_page' — 참석자 페이지 응답 가져오기·주관식 요약(docs/stage5-design.md 7-4)
# 6단계: 'accounting' — 영수증 인식(docs/stage6-design.md 7-4)
# 7단계: 'retro' — 회고 AI 제안 1회(행사 단위), 'feedback' — 기능 요청 분석(@global, 요청 1건당 호출 + 선택 묶기)
# (docs/stage7-design.md 6-4)
# 'event_import' — 새 행사 가져오기(event_id '@import', module_id = import id, docs/event-import-design.md 5-1)
JobKind = Literal["doc", "print", "parking", "parking_session", "promo", "attendee_page", "accounting",
                  "retro", "feedback", "event_import"]


class GenerateRequest(BaseModel):
    extra_instruction: str = ""         # 이번 요청에만 덧붙임(결정 19)
    rewrite_rounds: int | None = None   # None이면 모듈·공급자 설정(기본 1)
    replace_current: bool = False
    # ---- 7단계 (docs/stage7-design.md 3-1-5·6-1, 기본값 None = 지금 동작) ----
    # AI가 쓰는 part가 둘인 모듈(결과보고)에서 그 part만 다시 만든다. None = 켜진 AI part를 한 작업 안에서 차례로.
    # 다른 모듈에서 None이 아니면 422(pipeline/api)
    part: Literal["main", "summary"] | None = None


class JobConsole(BaseModel):
    """AI 작업 화면 — CLI가 내는 진행을 사람이 읽을 글로 모은 것(app.llm.progress). 로컬 화면에만 가고
    파일에 저장하지 않는다. lines는 최근 200줄·합계 약 3만 자까지(앞에서 버림), seq는 바뀔 때마다 오른다."""
    lines: list[str] = Field(default_factory=list)
    seq: int = 0


class JobView(BaseModel):
    id: str
    event_id: str
    module_id: str
    state: JobState                     # blocked = 선행 작업 대기. 선행 실패는 failed + error "선행 실패"
    step: str = ""                      # "검토 후 다시 쓰는 중 1/1"
    queue_position: int | None = None   # 앱 안 대기 순번(작업이 슬롯을 받기 전까지만)
    server_waiting: int | None = None   # OpenAI 호환 서버 /health live.waiting(서버 대기 n건), 지원 공급자만
    depends_on: list[str] = Field(default_factory=list)   # 선행 작업 id
    provider_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    generation_id: str | None = None
    # ---- 3단계 (기본값) ----
    # doc·print·parking·parking_session·promo(4단계). 행사와 무관한 주차 세션 작업은 event_id='@global'(app.privacy.GLOBAL_EVENT_ID),
    # module_id='parking'으로 내고, 화면은 GET /api/jobs/{id}로 폴링한다(7-4)
    kind: JobKind = "doc"
    # AI 작업 화면 — 공급자가 있는 작업(AI를 부르는 작업)만. 그 밖은 None
    console: JobConsole | None = None


# ---- 문서·검토 ----------------------------------------------------------------

class ReviewNote(BaseModel):
    """검토 JSON feedback[] 항목과 같은 모양(2-2)."""
    severity: Literal["고칠 것", "제안"]
    target: str = ""
    comment: str                        # 지침은 80자 이내, 스키마 maxLength 160, 화면에서 줄임


class GenerationRecord(BaseModel):
    id: str                             # 'g_' + 시각, 사용자판은 'u_' + 시각
    created_at: datetime
    # ai = AI가 쓴 생성본, code = AI 없이 코드가 전부 만든 생성본(행사 예산표 문서),
    # user = 채택·덮어쓰기 때 보존한 사용자 수정본(id 머리 'u_'와 같음),
    # external = 바깥 Claude(데스크톱·Claude Code MCP 커넥터)가 쓴 표식 원고에 앱이 블록을 끼우고 앱 공급자로
    # 검토·재작성을 거친 생성본(docs/mcp-design.md 12장 4). provider_id·model은 검토에 쓴 앱 공급자다
    kind: Literal["ai", "code", "user", "external"] = "ai"
    file: str                           # generations/<id>.md
    sha256: str
    provider_id: str | None = None
    model: str | None = None
    temperature: float | None = None
    rewrite_rounds: int = 0
    rejected_rewrite: bool = False      # 재작성본이 더 나빠 버렸는지(채택된 초안 기록과 버린 재작성본 기록 모두 참)
    discarded_rewrite: bool = False     # 이 기록 자체가 버린 재작성본(보관만, 채택 대상 아님) — 7단계 화면이 구분한다
    review: list[ReviewNote] = Field(default_factory=list)
    review_failed: bool = False
    bundle_id: str | None = None
    bundle_sha256: str | None = None
    elapsed_s: float = 0.0              # 전체(= queue_wait_s + llm_s + 코드 처리)
    queue_wait_s: float = 0.0           # 앱 안 대기
    llm_s: float = 0.0                  # AI 호출 시간 합(서버 쪽 대기 포함). 완료 조건 5의 기준
    # ---- MCP 커넥터(docs/mcp-design.md, 기본값 — 옛 meta.json도 그대로 읽힌다) ----
    author: str | None = None           # 원고를 쓴 쪽. kind external이면 'external:claude-mcp'
    note: str = ""                      # 바깥 작성자가 남긴 한 줄 메모(submit_draft note)


class ExportRecord(BaseModel):
    format: Literal["hwpx", "pdf", "txt"]   # txt = 전자결재 본문 평문
    # 붙임 1, 내부결재 기안 본문 구분. 7단계: summary = 결과보고 1장 요약(docs/stage7-design.md 1-3)
    role: Literal["main", "attachment", "approval_body", "summary"] = "main"
    file: str
    from_sha256: str
    bundle_id: str
    bundle_sha256: str | None = None
    kordoc_version: str = ""
    warnings: list[str] = Field(default_factory=list)
    at: datetime
    # ---- 7단계 (기본값) — kordoc 쪽별 SVG 장수(1장 요약 '요약 쪽수' 경고, 3-1-8). 못 재면 None ----
    pages: int | None = None


class DocView(BaseModel):
    module_id: str
    markdown: str
    sha256: str
    user_edited: bool
    has_newer_generation: bool
    findings: list[Finding]
    review: list[ReviewNote]
    generations: list[GenerationRecord]
    exports: list[ExportRecord]
    missing_requires: list[str]
    inputs: dict                        # 모듈별 *Inputs의 dict
    running_job: JobView | None = None
    # 장소 확보 문서만: 오늘 날짜 기준 장소 사용 신청 기한 주의(지났거나 3일 안). 날짜에 따라 바뀌어 저장하지 않고
    # 읽을 때마다 계산한다(app.docs.stale.venue_deadline_notice). 해당 없으면 None
    venue_deadline_notice: Finding | None = None
    changes: Changes = Field(default_factory=Changes)   # 바뀜 항목(app.changes.changes, part별) — 띠가 그대로 그린다
    # 화면 편집기(rhwp)에서 고친 편집본(HWPX, 결정 42). 있으면 findings는 편집본을 MD로 다시 읽어 검사한 결과다.
    # main part에만 있다. 모양은 app.docs.hwpx_edit.EditedView
    edited: EditedDoc | None = None


class EditedDoc(BaseModel):
    """DocView.edited — 편집본 상태(app.docs.hwpx_edit.EditedView와 같은 모양)."""
    sha256: str
    from_md_sha256: str | None = None
    saved_at: datetime
    draft_changed: bool = False       # 편집을 시작한 뒤 AI 초안(document.md)이 바뀜
    markdown: str = ""                # 편집본을 MD로 다시 읽은 글


class DocSave(BaseModel):
    markdown: str
    base_sha256: str


class ExportRequest(BaseModel):
    formats: list[Literal["hwpx", "pdf"]] = Field(default_factory=lambda: ["hwpx", "pdf"])
    bundle_id: str | None = None        # None이면 event.template_bundle
    # 7단계(결과보고 S5): 사람이 확인 창에서 확인한 항목. 'identifiable_photos' = 얼굴이 식별되는 사진이 든 내보내기
    confirmed: list[str] = Field(default_factory=list)


class BudgetSuggestion(BaseModel):
    items: list[BudgetItem]
    rationale: str = ""


# ArtifactMeta가 뒤에서 정의된 GenerationRecord·ExportRecord를 쓴다.
ArtifactMeta.model_rebuild()
ArtifactPartState.model_rebuild()   # 7단계: review가 뒤에 정의된 ReviewNote를 가리킨다


# =============================================================================
# 3단계 계약 (docs/stage3-design.md 7-1). 모두 기본값을 두어 1·2단계 파일·응답과 호환된다.
# event.json 스키마는 바꾸지 않는다 — 명단·좌석·차량은 행사 폴더 private/ 아래 따로 둔다(경로: app.privacy).
# =============================================================================

# ---- 명단 (private/roster/roster.json) -------------------------------------------

AttendeeCategory = Literal["내빈", "발표자", "참석자", "스태프"]
Attendance = Literal["미정", "참석", "불참"]
Consent = Literal["동의", "미동의", "모름"]
ConsentPurpose = Literal["수집", "연락", "주차업체"]      # 목적별 동의(2-3)
IntroGroup = Literal["외부", "본교", "발표자", "없음"]   # 시나리오 소개 그룹(2-7)
PlateText = Literal["성명+직위", "직위", "성명"]


class Attendee(BaseModel):
    id: str                                   # 'a_' + 임의 12자. 다시 가져와도 유지
    category: AttendeeCategory = "참석자"
    name: str
    name_en: str = ""
    affiliation: str = ""
    position: str = ""
    phone: str = ""                           # 정규화 '010-xxxx-xxxx'
    email: str = ""
    car_plate: str = ""                       # 정규화 'NN가NNNN'(app.privacy.patterns.extract_plate)
    seat: str = ""                            # 확정 좌석 코드(자리배치 확정 또는 가져온 열)
    seat_changed_at: datetime | None = None   # 좌석 확정으로 seat가 마지막으로 바뀐 시각(3-3·3-5 거르개)
    attendance: Attendance = "미정"           # 사전 참석 의사
    checked_in: bool | None = None            # 당일 실제 출석(2-10, 질문 11). None = 미확인
    intro_group: IntroGroup = "없음"          # 시나리오 소개 그룹
    precedence: int | None = Field(default=None, ge=1)   # 의전 순서(작을수록 앞). 사용자가 정함
    tags: list[str] = Field(default_factory=list)        # 대상군 표지('오찬' 등)
    nameplate: bool | None = None             # None = 구분 기본값(내빈·발표자 켬)
    plate_text: PlateText | None = None       # None = 묶음 기본값
    consent: dict[ConsentPurpose, Consent] = Field(default_factory=dict)   # 없는 목적 = '모름'
    guest_no: int | None = None               # 시나리오 〔내빈:n〕 연결. 다시 보내도 유지
    sources: list[str] = Field(default_factory=list)     # RosterSource.id
    source_keys: dict[str, str] = Field(default_factory=dict)  # 출처 id → 출처 행 키(재가져오기 병합 ①)
    # 출처 id → {필드: 마지막으로 가져온 파일 값의 HMAC 앞 16자}. edited 필드의 충돌 판정(2-4 규칙 2)
    source_values: dict[str, dict[str, str]] = Field(default_factory=dict)
    edited: list[str] = Field(default_factory=list)      # 화면에서 고친 필드 → 재가져오기가 덮어쓰지 않음
    note: str = ""

    def consent_for(self, purpose: ConsentPurpose) -> Consent:
        """목적별 동의. 적힌 값이 없으면 '모름'. '수집'(명단 수집·이용 전체)이 미동의면 연락·주차업체도 미동의로 본다
        (수집·이용에 동의하지 않은 사람의 연락처·차량번호를 안내·주차에 쓰지 않는다, 2-3)."""
        if purpose != "수집" and self.consent.get("수집") == "미동의":
            return "미동의"
        return self.consent.get(purpose, "모름")


RosterField = Literal["timestamp", "name", "name_en", "category", "intro_group", "affiliation",
                      "position", "phone", "email", "car_plate", "seat", "attendance", "precedence",
                      "tags", "consent_collect", "consent_contact", "consent_parking", "note"]
# 주민등록번호·생년월일·주소·계좌·학번 전용 필드는 없다. note·tags 같은 자유 문자열 칸으로 대응되는 것은
# 머리 이름(HeaderColumn.forced_drop)과 값 형태(HeaderColumn.value_drop)로 막는다(2-4 민감 열)

# 동의 열 필드 → 목적(2-4 동의 열)
CONSENT_FIELDS: dict[str, ConsentPurpose] = {
    "consent_collect": "수집", "consent_contact": "연락", "consent_parking": "주차업체",
}


class RosterTombstone(BaseModel):
    """화면에서 지운 사람. 값 없음(2-3, 2-4 규칙 6)."""
    removed_at: datetime
    source_keys: dict[str, str] = Field(default_factory=dict)   # 출처 id → 출처 행 키
    key_hashes: list[str] = Field(default_factory=list)          # (성명·전화)·(성명·이메일) 키의 HMAC


class RosterSource(BaseModel):
    """값 없음. 법 제20조 대응 출처 기록. 파일 이름은 남기지 않는다(확장자 종류만)."""
    id: str
    label: str = ""                           # 받은 곳(사용자 입력). 예: '대외협력팀 내빈 명단'
    received_on: date | None = None
    purpose: str = ""                         # 예: '명패·자리배치'
    retain_basis: str = ""                    # 미동의 값을 남길 때 사용자가 적은 다른 근거(2-4 동의 열)
    # manual = 화면에서 직접 넣음. 당일 현장 추가자도 manual(label '현장 서명부', 2-10)
    # 5단계: webapp = 웹 앱 조회로 가져옴(label '모집 페이지'·'전자서명', docs/stage5-design.md 2-7)
    file_kind: Literal["xlsx", "csv", "tsv", "manual", "webapp"]
    imported_at: datetime
    rows_read: int = 0
    added: int = 0
    updated: int = 0
    fields_used: list[RosterField] = Field(default_factory=list)
    columns_dropped: list[str] = Field(default_factory=list)   # 원본 머리 이름(값 아님)
    # ---- 5단계 (docs/stage5-design.md 2-7, 기본값) ----
    page_id: str | None = None                # 웹 앱 페이지 묶음 id(file_kind='webapp'일 때)
    last_seq: int | None = None               # 이 가져오기가 확정한 마지막 접수 일련번호(다음 after_seq)


class RosterFile(BaseModel):
    format: int = 1
    revision: int = 0                         # event.json revision과 같은 방식(다르면 409 roster_conflict)
    attendees: list[Attendee] = Field(default_factory=list)
    sources: list[RosterSource] = Field(default_factory=list)
    removed: list[RosterTombstone] = Field(default_factory=list)
    updated_at: datetime | None = None


class RosterSnapshot(BaseModel):
    """private/outputs/<모듈>/roster_snapshot.json(2-6, 6-2)."""
    roster_revision: int                      # 출력이 읽은 명단 revision
    printed: dict[str, datetime] = Field(default_factory=dict)          # attendee id → 마지막 출력 시각(누적)
    fields: dict[str, dict[str, str]] = Field(default_factory=dict)     # attendee id → {필드: HMAC 앞 16자}


class ColumnMapping(BaseModel):
    """사용자 설정 폴더 roster_mappings.json에 지문별로 저장."""
    fingerprint: str                          # 정규화 머리 이름 집합의 SHA-256
    sheet: str | None = None
    header_row: int = Field(default=1, ge=1)  # 1부터. 머리 2줄이면 아래 줄
    header_rows: Literal[1, 2] = 1
    columns: dict[str, RosterField | Literal["버림"]] = Field(default_factory=dict)  # 원본 열 key → 필드
    default_category: AttendeeCategory = "참석자"


class HeaderColumn(BaseModel):
    key: str                                  # 'A', 'B' … 또는 CSV 열 번호
    label: str                                # 합친 머리 이름
    samples: list[str] = Field(default_factory=list)   # 앞 5행. 화면 표시용, 저장·AI 전송 안 함
    forced_drop: bool = False                 # 민감 열 — 머리 이름(2-4)
    value_drop: str | None = None             # 민감 열 — 값 형태('주민번호 형태' 등). 있으면 '버림'으로 되돌림


class MergePlan(BaseModel):
    added: int = 0
    updated: int = 0
    category_changed: int = 0                 # 열에서 온 구분 값이 바뀐 행
    unchanged: int = 0
    conflicts: list[tuple[str, str]] = Field(default_factory=list)   # (attendee id, 필드). 파일 값이 새로 바뀐 것만
    missing_in_file: int = 0
    removed_again: list[int] = Field(default_factory=list)          # 지운 사람과 키가 맞는 파일 행 번호(기본 제외)
    skipped_rows: list[int] = Field(default_factory=list)
    duplicate_groups: int = 0


class RosterImportPreview(BaseModel):
    import_id: str
    file_kind: Literal["xlsx", "csv", "tsv", "webapp"]
    encoding: str | None = None
    sheets: list[str] = Field(default_factory=list)
    columns: list[HeaderColumn]
    mapping: ColumnMapping                    # 추정값 또는 기억한 대응
    mapping_remembered: bool = False
    row_count: int
    merge: MergePlan = Field(default_factory=MergePlan)
    findings: list[Finding] = Field(default_factory=list)
    # ---- 5단계 '확인 필요' 격리 수(docs/stage5-design.md 2-7, 기본값) ----
    contact_changed: int = 0                  # 재제출로 전화·이메일이 기존 값과 다름(질문 21)
    cancel_check: int = 0                     # '참석 취소' 재제출
    waitlist: int = 0                         # 정원 초과 대기자(명단 밖, 질문 20)


class RosterImportCommit(BaseModel):
    mapping: ColumnMapping
    source_label: str = ""
    received_on: date | None = None
    purpose: str = ""
    conflict_choice: dict[str, Literal["파일", "명단"]] = Field(default_factory=dict)  # 'a_x:position' → 고름
    restore_rows: list[int] = Field(default_factory=list)   # removed_again 중 되살릴 파일 행
    keep_unconsented: bool = False            # 미동의 값을 남김(retain_basis 필수, 2-4)
    retain_basis: str = ""
    base_revision: int


class RosterView(BaseModel):
    revision: int
    attendees: list[Attendee]
    sources: list[RosterSource]
    findings: list[Finding] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)   # 구분·참석 여부별 인원
    shared_folder_warning: bool = False       # 행사 루트가 동기화 폴더로 보임


class RosterSave(BaseModel):
    base_revision: int
    attendees: list[Attendee]


class CheckinRequest(BaseModel):
    """POST /api/events/{id}/roster/checkin — 당일 출석 반영(2-10)."""
    base_revision: int
    checked_in: dict[str, bool] = Field(default_factory=dict)   # attendee id → 출석 여부
    onsite: list[Attendee] = Field(default_factory=list)        # 현장 추가자(출처 '현장 서명부')
    # ---- 5단계 (docs/stage5-design.md 1-3·3-2, 기본값 — 3단계 호출 그대로) ----
    # esign이면 현장 추가자 출처를 file_kind='webapp'·label '전자서명'으로 만들고 EsignRecord.attendee_id를 갱신
    onsite_source: Literal["paper", "esign"] = "paper"
    onsite_rids: list[str | None] = Field(default_factory=list)  # onsite와 같은 순서의 서명 접수 번호(R19 형식)

    @model_validator(mode="after")
    def _check_onsite_rids(self) -> "CheckinRequest":
        if not self.onsite_rids:
            return self
        if len(self.onsite_rids) != len(self.onsite):
            raise ValueError("onsite_rids는 onsite와 길이가 같아야 합니다")
        if self.onsite_source != "esign" and any(r is not None for r in self.onsite_rids):
            raise ValueError("서명 접수 번호(onsite_rids)는 onsite_source가 'esign'일 때만 씁니다")
        bad = [r for r in self.onsite_rids if r is not None and not RID_RE.fullmatch(r)]
        if bad:
            raise ValueError("서명 접수 번호 형식이 아닙니다")   # 값은 메시지에 넣지 않는다(R19)
        return self


# ---- 인쇄 산출물 입력 (outputs/<모듈>/inputs.json — 이름 없음) -------------------

NameplateLayout = Literal["a4_tri_portrait", "a4_tri_landscape", "a4_tent", "custom"]


class NameplateInputs(BaseModel):
    layout: NameplateLayout = "a4_tri_portrait"
    custom_w_mm: float | None = Field(default=None, gt=0)
    custom_h_mm: float | None = Field(default=None, gt=0)
    show_event_title: bool = True
    bilingual: bool = False
    default_plate_text: PlateText = "성명+직위"
    include_attendees: bool = False           # 참석자 구분도 기본 대상에 넣음
    blanks: int = Field(default=2, ge=0, le=20)
    font_sha256: str | None = None            # 처음 출력 때 고정한 글꼴(앱이 씀)


class SigninEvidence(BaseModel):
    """증빙 표시(2-9). 서명 스캔본만 private/retained/signin/."""
    funding: str                              # 재원(사업명)
    marked_at: datetime
    scan_files: list[str] = Field(default_factory=list)   # 서명 받은 스캔본(미서명 출력 PDF는 넣지 않음)
    completed_on: date | None = None          # 결의(기록물 처리) 완결일 — 사람이 증빙 폼에 직접 넣는 값
    retain_until: date | None = None          # completed_on 다음 학년도 3월 1일 + 5년. completed_on 없으면 None
    # 6단계(docs/stage6-design.md 6-4, 질문 33): '앱에는 보존 안 함' — 종이 원본을 따로 보관한다(스캔본 없음이 정상)
    paper_only: bool = False


class SigninInputs(BaseModel):
    content_line: str = ""                    # '내용' 한 줄(R&D 10만 원 이하 대체 자료)
    extra_columns: list[Literal["비고", "영문"]] = Field(default_factory=list)
    blank_rows: int = Field(default=5, ge=0, le=50)
    order: Literal["명단 순", "소속별", "가나다"] = "명단 순"
    include_absent: bool = False
    notice_line: bool = True                  # 수집 고지 한 줄(질문 17)
    row_height_mm: float = Field(default=11, ge=7, le=20)
    formats: list[Literal["pdf", "hwpx"]] = Field(default_factory=lambda: ["pdf", "hwpx"])
    evidence: SigninEvidence | None = None


class PrintRequest(BaseModel):
    only_ids: list[str] | None = None         # 한 장(여럿) 다시 뽑기. 누적 출력 기록에 더함(6-2)
    blanks: int | None = Field(default=None, ge=0, le=20)


class PrintResult(BaseModel):
    """exporter.html_to_pdf 반환(5장)."""
    pdf: str
    fit: list[dict] = Field(default_factory=list)          # 칸 id·글자 크기 비율·가로 압축 비율
    fonts: list[str] = Field(default_factory=list)         # 실제 로드된 글꼴


class PrintView(BaseModel):
    """GET /api/events/{id}/print/{module}(7-2)."""
    files: list[str] = Field(default_factory=list)         # private/outputs/<모듈>/ 안 파일 이름
    findings: list[Finding] = Field(default_factory=list)
    last_export: datetime | None = None
    roster_revision: int | None = None                     # 마지막 출력이 읽은 명단 revision
    running_job: JobView | None = None
    changes: Changes = Field(default_factory=Changes)      # 바뀜 항목(app.changes) — people: 사람 id → 추가·빠짐·바뀜
    squeezed_ids: list[str] = Field(default_factory=list)  # 명패: 이름이 SQUEEZE_WARN보다 많이 눌린 대상(바뀐 사람 제외)


# 인쇄 모듈 id → 입력 모델(outputs/<모듈>/inputs.json). GET/PUT /api/events/{id}/print/{module}/inputs
PRINT_INPUTS: dict[str, type[BaseModel]] = {
    "nameplate": NameplateInputs,
    "signin_paper": SigninInputs,
}


# ---- 자리배치 (private/seating.json) ----------------------------------------------

SeatingKind = Literal["stage", "meeting_round", "meeting_rect", "meeting_u", "banquet", "theater"]


class SeatTable(BaseModel):
    id: str
    label: str                                # 'HEAD TABLE', 'No.2', '단상 1열'
    shape: Literal["row", "round", "rect", "u", "grid"]
    seats: int = Field(ge=1)
    x_mm: float = 0
    y_mm: float = 0


class Seat(BaseModel):
    id: str
    code: str                                 # 화면·좌석표에 쓰는 코드('단상-1', 'T2-3', 'B-22')
    table_id: str
    order: int                                # 이 테이블 안에서의 우선 순위(1 = 중앙)
    x_mm: float
    y_mm: float
    pinned: bool = False                      # 손으로 옮긴 배정 고정(자동 제안이 건드리지 않음)


class SeatingSuggestRequest(BaseModel):
    mode: Literal["keep_pinned", "fill_empty", "all"] = "keep_pinned"


class SeatingPlan(BaseModel):
    revision: int = 0
    kind: SeatingKind = "stage"
    paper: Literal["A4", "A3"] = "A3"
    tables: list[SeatTable] = Field(default_factory=list)
    seats: list[Seat] = Field(default_factory=list)
    assignments: dict[str, str] = Field(default_factory=dict)   # seat id → attendee id
    confirmed_at: datetime | None = None


class SeatingConfirmView(BaseModel):
    """POST /api/events/{id}/seating/confirm 응답(7-2). 바뀐 좌석은 코드만(이름 없음)."""
    roster: RosterView
    changed_seats: list[str] = Field(default_factory=list)


# ---- 주차 (private/parking/) -------------------------------------------------------

# check = 진행 중 끊김(앱이 붙임)
ParkingStatus = Literal["success", "notfound", "ambiguous", "fail", "check"]


class ParkingTarget(BaseModel):
    id: str                                   # 'p_' + 임의값
    plate: str                                # 정규화
    attendee_id: str | None = None            # 수동 추가면 None
    note: str = ""                            # 예: '동의 확인: 사용자'(6-5)
    excluded: bool = False


class ParkingTargets(BaseModel):
    revision: int = 0
    confirmed_at: datetime | None = None
    targets: list[ParkingTarget] = Field(default_factory=list)


class ParkingRunRequest(BaseModel):
    discount: str                             # 점검이 돌려준 DISCOUNTS 중 하나
    # pending = 결과 없음(미실행) 전부, retry = notfound만(클릭 전이 확실),
    # selected = 사람이 고른 것(fail·ambiguous·check는 이 경로로만 다시)
    scope: Literal["pending", "retry", "selected"] = "pending"
    target_ids: list[str] = Field(default_factory=list)
    headless: bool = True
    reregister: bool = False                  # 이미 성공한 차량도 다시


class ParkingRunSummary(BaseModel):
    """runs.jsonl 한 줄. 번호판 없음."""
    id: str
    started_at: datetime
    finished_at: datetime | None = None
    discount: str
    statuses: dict[str, ParkingStatus] = Field(default_factory=dict)   # target id → 상태
    counts: dict[ParkingStatus, int] = Field(default_factory=dict)
    engine_sha256: str = ""
    error_code: str | None = None             # login_failed·login_timeout·session_lost·…
    cancelled: bool = False
    unfinished: bool = False                  # 끝 기록 없이 저널로 맞춘 실행(4-4)


class ParkingView(BaseModel):
    targets: ParkingTargets = Field(default_factory=ParkingTargets)
    last_status: dict[str, ParkingStatus] = Field(default_factory=dict)   # target id → 마지막 상태
    registered: list[str] = Field(default_factory=list)                   # 성공한 target id
    runs: list[ParkingRunSummary] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    roster_changed: bool = False              # 대상 확정 뒤 명단 차량번호가 바뀜
    running_job: JobView | None = None
    # 명단에서 차량번호가 있고 불참이 아닌데 주차 업체 입력 동의가 '모름'인 사람 수(7-3 6번 '동의 확인 안 됨 n명').
    # 이름·번호는 담지 않는다(통합 때 추가)
    consent_unknown: int = 0


class ParkingCheck(BaseModel):
    node: str | None = None
    engine_found: bool = False
    engine_sha256: str | None = None
    engine_verified: bool = False
    discounts: list[str] = Field(default_factory=list)
    playwright: str | None = None
    chromium: bool = False
    session: bool = False
    account_saved: bool = False
    problems: list[str] = Field(default_factory=list)


class ParkingAccount(BaseModel):
    """PUT /api/parking/account. 보안 저장소 'nicepark:default'에 JSON {id, pw} 한 문자열로. 응답에 돌려주지 않는다."""
    id: str = Field(min_length=1)
    pw: str = Field(min_length=1)


# ---- 안내 문안 (outputs/notice/inputs.json) ---------------------------------------

class NoticeAudience(BaseModel):
    key: str
    label: str                                # '일반 참석자', '내빈·발표자', '오찬'
    categories: list[AttendeeCategory] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)          # 하나라도 맞으면 포함
    channels: list[Literal["문자", "메일"]] = Field(default_factory=lambda: ["문자", "메일"])
    include_seat: bool = False
    include_parking: bool = False


def _default_audiences() -> list[NoticeAudience]:
    """기본 대상군 4개(3-5, 질문 26). 넷째는 사용자 표지 대상군 — 표지를 적어야 받는 사람이 생긴다."""
    return [
        NoticeAudience(key="general", label="일반 참석자", categories=["참석자"]),
        NoticeAudience(key="vip", label="내빈·발표자", categories=["내빈", "발표자"]),
        NoticeAudience(key="staff", label="스태프", categories=["스태프"]),
        NoticeAudience(key="tagged", label="표지 대상군(예: 오찬)"),
    ]


class NoticeInputs(BaseModel):
    audiences: list[NoticeAudience] = Field(default_factory=_default_audiences)
    arrive_by: str | None = None              # HH:MM
    address: str = ""
    links: list[tuple[str, str]] = Field(default_factory=list)   # (이름, 주소): 배치도·주차 안내 등
    parking_note: str = ""                    # 예: '주차 공간이 협소하니 대중교통을 이용해 주십시오'
    requests: list[str] = Field(default_factory=list)            # 부탁 사항 요점(AI가 문장으로)


DOC_INPUTS["notice"] = NoticeInputs


class RecipientsQuery(BaseModel):
    """대상군 또는 골라 보내기(3-5). 고른 id가 길 수 있어 본문으로 받는다(개인정보를 URL에 넣지 않음)."""
    audience: str | None = None
    attendee_ids: list[str] = Field(default_factory=list)   # [선택한 사람에게 안내]
    filter: Literal["seat_changed_since", "onsite_added", "not_sent"] | None = None
    since: datetime | None = None             # seat_changed_since 기준(기본: 마지막 내보내기)


class RecipientsView(BaseModel):
    """화면 전용(로컬). 저장하지 않는다."""
    audience: str | None = None
    phones: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    excluded: dict[str, int] = Field(default_factory=dict)   # 사유별 제외 인원(불참·연락처 없음·형식 오류·연락 미동의)
    consent_unknown: int = 0                  # consent['연락'] 모름(목록에는 남김, 주의)
    personalized: bool = False                # 받는 사람별 칸이 있음 → CSV 필요


# ---- 개인정보 삭제 (log/) -----------------------------------------------------------

class PrivacyItem(BaseModel):
    # 'private/roster', 'roster:car_plate', 'roster:contact', 'private/parking', 'private/outputs',
    # 'private/seating', 'outputs:names'(이름이 끼워진 글 문서, 2-9) …
    scope: str
    label: str
    files: int = 0
    records: int = 0
    bytes: int = 0
    # 7단계(docs/stage7-design.md 2-7): 화면이 [전체 고르기]에 넣을지의 기본값. None = 따로 없음(넣음).
    # 'photos'는 결과보고 결재 완료 확인이 있으면 True(지움 권장), 없으면 False(남김 — 아직 결재에 붙이지 않았을 수 있음)
    suggest_delete: bool | None = None


class RetainedItem(BaseModel):
    path: str                                 # root 아래 상대 경로(기본 private/retained/ 아래)
    # 5단계: private/retained/esign/ 아래는 '전자서명부'(질문 17). 6단계: 최상위 receipts/ 원본은 '영수증·증빙'(2-7)
    kind: Literal["서명부", "전자서명부", "영수증·증빙"] = "서명부"
    basis: str                                # '지출 증빙(회계 기록) — 교내 3-1-26 제29조①5호 나목, 상위 법령 미확인(11-1)'
    completed_on: date | None = None          # 결의(기록물 처리) 완결일(사람 입력). 영수증 원본은 늘 None
    retain_until: date | None = None          # completed_on 없으면 None('완결일 입력 필요'). 영수증 원본은 늘 None
    # ---- 6단계 (docs/stage6-design.md 2-7, 기본값) ----
    # receipts = 행사 폴더 최상위 receipts/ 원본 — 전체 삭제·만료 삭제에 들지 않고 사람이 영수증 화면에서 지울 때까지 보존
    root: Literal["retained", "receipts"] = "retained"


class PrivacyState(BaseModel):
    """log/privacy.json"""
    contact_deadline: date | None = None      # 차량번호·연락처: 행사 종료일 + 5일(2-9 기한 ①)
    contact_purged_at: datetime | None = None
    settled_at: date | None = None            # '정산 완료' 표시일
    deadline: date | None = None              # settled_at + 5일. 표시 없으면 화면은 D+19를 안내(2-9 기한 ②)
    last_purge_at: datetime | None = None


class PrivacyView(BaseModel):
    state: PrivacyState = Field(default_factory=PrivacyState)
    items: list[PrivacyItem] = Field(default_factory=list)
    retained: list[RetainedItem] = Field(default_factory=list)
    shared_folder_warning: bool = False
    # ---- 삭제(F) 구현 때 더함(모두 기본값) ----
    confirm_phrase: str = ""                  # PurgeRequest.confirm에 그대로 넣을 확인 문구
    default_deadline: date | None = None      # 정산 표시가 없을 때 보이는 명단 기한(D+14 + 5일 = D+19)
    alerts: list[str] = Field(default_factory=list)       # 기한 지남·보존 만료 알림(값 없음)
    notes: list[str] = Field(default_factory=list)        # 확인 화면의 한계 문구(공유 폴더·직접 쳐 넣은 이름 등)
    deletions: list["DeletionRecord"] = Field(default_factory=list)   # 지난 삭제 기록(최근 것이 앞)
    # 5단계: 참석자 페이지 모듈 → 구글 쪽 남은 응답(마지막으로 본 값, None = 아직 세지 않음). 올린 적 없는 모듈은 없음
    remote_counts: dict[str, int | None] = Field(default_factory=dict)


class PurgeRequest(BaseModel):
    scopes: list[str] = Field(min_length=1)
    confirm: str                              # 화면이 보여 준 확인 문구를 그대로 입력


class DeletionRecord(BaseModel):
    """log/deletions.jsonl 한 줄. 값 없음."""
    at: datetime
    scopes: list[str]
    counts: dict[str, int] = Field(default_factory=dict)
    kept: list[str] = Field(default_factory=list)          # 보존 경로와 근거
    by_department: str = ""                   # 프로필 부서. 이름은 남기지 않음
    method: Literal["삭제"] = "삭제"
    # ---- 5단계 (docs/stage5-design.md 2-9, 기본값) ----
    incomplete: list[str] = Field(default_factory=list)    # 중간에 실패해 일부만 지웠을 수 있는 범위
    remote_trigger: Literal["confirm", "expired", "manual"] | None = None   # remote:webapp — 확정 직후·기한 만료·사람
    remaining: dict[str, int] = Field(default_factory=dict)   # remote:webapp — 종류별 구글 쪽 남은 응답 수


PrivacyView.model_rebuild()   # deletions가 뒤에 정의된 DeletionRecord를 가리킨다


# =============================================================================
# 4단계 계약 (docs/stage4-design.md 7-1). 모두 기본값을 두어 1~3단계 파일·응답과 호환된다.
# event.json 스키마는 바꾸지 않는다 — 문의처·QR 주소·문구·치수는 outputs/<모듈>/inputs.json에 둔다.
# 홍보물에는 개인정보가 없다(handles_personal_data=False) — private/ 밖 outputs/<모듈>/ 아래에 둔다(2-1).
# =============================================================================

# ---- 홍보물 공통 ------------------------------------------------------------------

PromoModule = Literal["poster", "banner", "signage", "slides"]
PROMO_MODULES: tuple[str, ...] = ("poster", "banner", "signage", "slides")
PromoFrame = Literal["portrait", "landscape", "tall", "strip"]

# 판형 틀 배정 경계(2-7 표). r = 긴 변 / 짧은 변. 경계값은 위쪽 구간이 갖는다(r = 1.6은 tall, r = 3.0은 strip)
FRAME_TALL_FROM = 1.6
FRAME_STRIP_FROM = 3.0
_FRAME_EPS = 1e-9


def frame_for(w: float, h: float) -> PromoFrame:
    """방향 + 비율로 틀 4종 중 정확히 하나를 고른다(2-7). 세로는 h ≥ w(정사각 포함)."""
    if w <= 0 or h <= 0:
        raise ValueError("판형 크기는 0보다 커야 합니다")
    if h >= w:
        return "tall" if h / w >= FRAME_TALL_FROM - _FRAME_EPS else "portrait"
    return "strip" if w / h >= FRAME_STRIP_FROM - _FRAME_EPS else "landscape"


class PromoFormat(BaseModel):
    """판형 — 코드가 정한다(AI는 @page를 쓰지 않는다)."""
    id: str                                   # 'a4_p','a4_l','a3_p','a3_l','w16x9','t9x16','custom_<n>'
    label: str                                # 'A4 세로' 등
    w: float
    h: float
    unit: Literal["mm", "px"]
    frame: PromoFrame                         # frame_for(w, h)와 같아야 한다
    final: bool                               # True=앱 최종(A4·A3·16:9·표시판), False=시안(현수막·배너, 결정 23)
    safe: float                               # 안전 여백(같은 단위)
    # 금지 구역(x, y, w, h — 같은 단위). X배너 네 모서리 아일렛 자리(3-2)
    keepout: list[tuple[float, float, float, float]] = Field(default_factory=list)
    min_pt: float                             # 글자 크기 하한(6-2, 설정값) = 토큰 바닥 --fs-floor(2-2). px 판형은 px
    qr_min: float                             # QR 최소 한 변(같은 단위)
    pdf_scale: float = 1.0                    # 가로·세로 현수막만 0.1, 배너·입간판 1.0(질문 17)

    @model_validator(mode="after")
    def _frame_matches(self) -> "PromoFormat":
        if self.frame != frame_for(self.w, self.h):
            raise ValueError(f"판형 {self.id}의 틀이 방향·비율과 맞지 않습니다: {self.frame}")
        return self


def _fmt(id: str, label: str, w: float, h: float, unit: Literal["mm", "px"], *, safe: float,
         min_pt: float, qr_min: float) -> PromoFormat:
    return PromoFormat(id=id, label=label, w=w, h=h, unit=unit, frame=frame_for(w, h), final=True,
                       safe=safe, min_pt=min_pt, qr_min=qr_min)


# 앱 최종 판형 6종(3-1). 안전 여백은 render-probe 값(A4 8mm·A3 10mm·화면 48px, 추정), 글자 하한은 6-2,
# QR 최소는 2-4(화면은 짧은 변 1080px의 30%). 현수막·배너 판형은 품목 치수로 자산(S) 갈래가 만든다
# (BANNER_PRESETS·PromoSettings 덮어쓰기). 모두 설정값으로 덮어쓸 수 있다(PromoSettings).
PROMO_FORMATS: dict[str, PromoFormat] = {f.id: f for f in (
    _fmt("a4_p", "A4 세로", 210, 297, "mm", safe=8, min_pt=8, qr_min=30),
    _fmt("a4_l", "A4 가로", 297, 210, "mm", safe=8, min_pt=8, qr_min=30),
    _fmt("a3_p", "A3 세로", 297, 420, "mm", safe=10, min_pt=10, qr_min=35),
    _fmt("a3_l", "A3 가로", 420, 297, "mm", safe=10, min_pt=10, qr_min=35),
    _fmt("w16x9", "16:9 화면", 1920, 1080, "px", safe=48, min_pt=24, qr_min=324),
    _fmt("t9x16", "9:16 화면", 1080, 1920, "px", safe=48, min_pt=24, qr_min=324),
)}


class PromoSignature(BaseModel):
    """고른 시그니처(2-3). inputs.json에 적어 시안·변환·재출력이 같은 파일을 쓴다."""
    file: str                                 # 'svg/applied/…svg' 또는 기본 로고(UOU_CI 기준 상대 경로)
    section: Literal["개편 후", "개편 전", "기본"]
    matched: Literal["exact", "user", "fallback"]
    white: Literal["none", "official", "box", "derived"] = "none"   # 질문 13 — box=흰 바탕 상자 위 원색(확정)


class PromoInputs(BaseModel):
    """outputs/poster/inputs.json(event.json 안 바꿈). 행사 사실(행사명·일시·장소·주최·대상)은 event.json에서 읽는다."""
    brief: str = ""                           # 행사 성격 한 줄 — 외부로 나가는 유일한 행사 설명(2-6, 질문 3)
    brief_confirmed: bool = False             # 제안값을 사용자가 확인했는가(False면 보내지 않음)
    headline: str = ""
    subtitle: str = ""
    apply_text: str = ""                      # 신청 방법·기한 한 줄
    contact: str = ""                         # 문의처(질문 23) — 형태 검사 대상
    qr_url: str | None = None
    signature: PromoSignature | None = None   # 비면 자동 고르기
    show_program: bool = True                 # 식순 넣기. 끄면 program이 바뀜 근거에서 빠진다(3-1 '바뀜')
    show_program_owner: bool = False
    variants: int = Field(default=3, ge=1, le=4)
    concept: str = ""                         # 사용자 콘셉트 지시(선택)
    formats: list[str] = Field(default_factory=lambda: ["a4_p", "a3_p", "w16x9"])


class PromoVariant(BaseModel):
    """시안 하나 = 생성본 하나(variants/<id>.html). 지우지 않고 보관한다(PromoSettings.variant_keep)."""
    id: str
    created_at: datetime
    file: str                                 # variants/<id>.html
    sha256: str
    concept: str
    origin: Literal["draft", "format_ai", "revise", "import"] = "draft"   # 질문 4·14·30
    for_format: str | None = None             # format_ai일 때 대상 판형
    provider_id: str | None = None
    model: str | None = None
    temperature: float | None = None
    rewrites: int = 0                         # 2-5 재작성 횟수(0·1)
    rewrite_reasons: list[str] = Field(default_factory=list)   # 2-5 표의 위반 종류(문구 없음)
    finish_reason: str | None = None          # 'length'면 잘림
    summary: dict[str, int] = Field(default_factory=dict)      # 대표 판형 검사 수(오류·주의·정보)


class PromoIssue(BaseModel):
    """측정 결과 한 건 — 문구 없음."""
    check: str                                # 'out_of_page','overlap',… (4-2)
    where: str                                # 'title', 'slot:qr', 'role:facts#2'
    value: float | None = None
    limit: float | None = None


class PromoFormatResult(BaseModel):
    """formats/<id>.<font>.json — 글꼴마다 따로(4-1 9번)."""
    format_id: str
    frame: PromoFrame
    font_sha256: str                          # 이 결과를 잰 글꼴
    source_sha256: str                        # 대표 시안(또는 format_variants 생성본) 현재본 해시
    variant_id: str | None = None             # 이 판형에 고정한 생성본(없으면 대표)
    fit_steps: int                            # 맞춤 고리 걸음 수(≤ 8)
    fs_scale: float                           # 최종 --fs-scale
    floor_hits: int = 0                       # 판형 글자 바닥에 닿은 글자 수
    issues: list[PromoIssue] = Field(default_factory=list)
    blocked_requests: int = 0
    fonts: dict[str, int] = Field(default_factory=dict)   # 글꼴 이름 → 글자 수(CDP)
    png_dpi: float | None = None
    png_retries: int = 0                      # 빈 결과로 다시 찍은 횟수(4-4)


class PromoExport(BaseModel):
    """홍보물 출력 기록(ExportRecord 대신 — 형식·판형이 다름)."""
    format: Literal["html", "png", "pdf", "zip", "txt"]
    format_id: str | None = None
    file: str
    from_sha256: str
    font_sha256: str
    at: datetime
    scale: float = 1.0
    warnings: list[str] = Field(default_factory=list)


class PromoMeta(ArtifactMeta):
    """outputs/<모듈>/meta.json — 모듈 카드·바뀜이 그대로 읽는다(ArtifactMeta 필드).

    generated_sha256(ArtifactMeta 필드)은 대표로 고를 때의 생성본 해시다. user_edited = sha(current.html) ≠ 이 값.
    """
    chosen_variant: str | None = None
    variants: list[PromoVariant] = Field(default_factory=list)
    format_variants: dict[str, str] = Field(default_factory=dict)          # format_id → vid('이 판형만 AI 시안', 2-1)
    overrides: dict[str, dict[str, str]] = Field(default_factory=dict)     # format_id → {'title#0': 글자}(질문 15)
    promo_exports: list[PromoExport] = Field(default_factory=list)
    format_results: list[str] = Field(default_factory=list)                # formats/<id>.<font>.json 목록
    finding_counts: dict[str, int] = Field(default_factory=dict)           # 모듈 카드용(오류·주의·정보) — stale.doc_flags가 읽는다


# ---- 현수막·배너 (outputs/banner/inputs.json, order.json) -------------------------------

BannerKind = Literal["가로 현수막", "세로 현수막", "X배너", "가로등 배너", "입간판", "포토존", "바닥 스티커", "기타"]
# 시안을 만드는 품목(질문 28). 나머지(포토존·바닥 스티커·기타)는 지시서 품목 행만
BANNER_DRAFT_KINDS: tuple[str, ...] = ("가로 현수막", "세로 현수막", "X배너", "가로등 배너", "입간판")
# 치수 프리셋(mm, 3-2). 자유 입력도 받는다
BANNER_PRESETS: tuple[tuple[str, int, int], ...] = (
    ("가로 현수막", 4000, 700), ("가로 현수막", 5000, 700), ("가로 현수막", 5000, 900), ("가로 현수막", 6000, 900),
    ("가로 현수막", 1200, 700),
    ("세로 현수막", 700, 4000), ("세로 현수막", 900, 5000),
    ("X배너", 600, 1800), ("X배너", 500, 1500),
    ("가로등 배너", 700, 1500),
    ("입간판", 3600, 1800),
)
BannerStatus = Literal["준비", "의뢰", "업체 시안 받음", "수정 요청", "확정", "설치", "철거"]
# 업체 시안 확인 4항목(3-2-1)
VENDOR_CHECKS: tuple[str, ...] = ("오탈자", "날짜요일", "수량", "사이즈")


class BannerItem(BaseModel):
    id: str
    kind: BannerKind
    w_mm: int = Field(gt=0)
    h_mm: int = Field(gt=0)
    qty: int = Field(default=1, ge=1)
    place: str = ""                           # 설치 위치
    outdoor: bool = False                     # 교외(옥외) 게시 — 바탕색 검사(6-3)
    mount: Literal["벽면", "지정게시대", "지주", "가림막", "실내"] = "벽면"   # 조례 제12조①1호 — 지주면 6-6 규격
    sides: Literal[1, 2] = 1
    finishing: list[str] = Field(default_factory=list)   # '열재단','아일렛','각목','큐방','로프','봉미싱'
    stand: Literal["없음", "실내", "실외 물통"] = "없음"
    install: bool = True                      # 설치 요청
    show_qr: bool = False                     # 질문 16
    variant_source: Literal["poster", "own"] = "poster"   # 질문 9
    variant_id: str | None = None             # own일 때 고른 생성본
    status: BannerStatus = "준비"
    vendor_checks: dict[str, bool] = Field(default_factory=dict)   # VENDOR_CHECKS 4항목(3-2-1)
    note: str = ""


class BannerInputs(BaseModel):
    items: list[BannerItem] = Field(default_factory=list)
    signature: PromoSignature | None = None
    variants: int = Field(default=3, ge=1, le=4)          # 포스터가 없을 때
    concept: str = ""


class OrderSheet(BaseModel):
    """outputs/banner/order.json — 발주 지시서 입력(3-2-1). 업체 이름·주소는 저장하지 않는다(질문 18)."""
    draft_due: date | None = None             # 시안 회신 희망일
    confirm_due: date | None = None
    install_on: date | None = None
    post_from: date | None = None             # 게시 기간(6-6)
    post_to: date | None = None
    remove_on: date | None = None             # 철거일
    remove_by: str = ""                       # 철거 책임(부서명)
    contact_line: str = ""                    # 담당 부서·연락(질문 23)
    sponsors: list[str] = Field(default_factory=list)   # 후원(주최·주관은 event.json)
    free_note: str = ""                       # "작년 형식 유지, 바뀌는 부분만"


# ---- 안내 표시판 (outputs/signage/inputs.json) ----------------------------------------

SignKind = Literal["입구", "화살표", "등록", "주차", "부대행사", "대기실", "화장실", "출입 제한", "자유"]
Arrow = Literal["", "←", "↑", "→", "↓", "↖", "↗", "↙", "↘"]


class SignItem(BaseModel):
    id: str
    kind: SignKind
    main: str                                 # 주제어(용도)
    sub: str = ""                             # 장소명 — '(체육관)'로 작게
    arrow: Arrow = ""
    format_id: Literal["a4_p", "a4_l", "a3_p", "a3_l"] = "a4_l"
    copies: int = Field(default=1, ge=1, le=50)
    show_title: bool = True
    show_time: bool = False                   # 켜면 program이 바뀜 근거에 들어간다(3-3 '바뀜')


class SignageInputs(BaseModel):
    items: list[SignItem] = Field(default_factory=list)
    signature: PromoSignature | None = None
    theme_from_poster: bool = True


# ---- 진행 슬라이드 (outputs/slides/inputs.json) ---------------------------------------

SlideKind = Literal["대기", "표지", "식순", "식순 강조", "발표자", "QR", "휴식", "자유", "폐회"]


class SlideSpec(BaseModel):
    id: str
    kind: SlideKind
    program_index: int | None = Field(default=None, ge=0)   # 식순 강조·발표자: event.program 순번(0부터)
    title: str = ""                           # 자유·휴식·폐회
    body: str = ""
    qr_url: str | None = None
    qr_label: str = ""
    show_owner: bool = True                   # 발표자 이름


class SlidesInputs(BaseModel):
    slides: list[SlideSpec] = Field(default_factory=list)   # 비면 기본 구성(대기·표지·식순·발표자들·QR·폐회)
    auto_highlight: bool = False              # 식순 줄마다 '식순 강조' 장 자동
    signature: PromoSignature | None = None
    theme_from_poster: bool = True


# 홍보물 모듈 id → 입력 모델(outputs/<모듈>/inputs.json). DOC_INPUTS·PRINT_INPUTS와 같은 자리
PROMO_INPUTS: dict[str, type[BaseModel]] = {
    "poster": PromoInputs,
    "banner": BannerInputs,
    "signage": SignageInputs,
    "slides": SlidesInputs,
}


# ---- 화면 응답 ---------------------------------------------------------------------------

class PromoRole(BaseModel):
    """문구 표 한 칸 — data-role 블록 안 글자 조각(텍스트 노드) 단위(2-1)."""
    role: str                                 # eyebrow·title·subtitle·facts·program·cta·host·deco
    index: int                                # 같은 role 블록 순번(0부터)
    part: int                                 # 블록 안 글자 조각 순번(0부터)
    text: str
    locked: bool = False                      # 표식(<span class="fact">) 조각 — 고칠 수 없음


class PromoView(BaseModel):
    """GET /api/events/{id}/promo/{module}(7-2)."""
    module: PromoModule
    inputs: dict                              # 모듈별 입력 모델(PROMO_INPUTS)의 dict
    variants: list[PromoVariant] = Field(default_factory=list)
    chosen_variant: str | None = None
    current_sha256: str | None = None
    user_edited: bool = False
    has_newer_generation: bool = False
    roles: list[PromoRole] = Field(default_factory=list)
    formats: list[PromoFormatResult] = Field(default_factory=list)
    files: list[PromoExport] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    changes: Changes = Field(default_factory=Changes)       # 바뀜 항목(app.changes.changes — 카드와 같은 판정)
    signature_candidates: list[PromoSignature] = Field(default_factory=list)
    running_job: JobView | None = None
    # 판형 고정 표·문구 덮어쓰기 표(meta.format_variants·overrides) — 화면이 다시 열려도 서버의 실제 고정을 보이게
    # (검토 2026-11-17: 없으면 화면이 이 세션 기억·마지막 출력으로 짐작해 실제 렌더와 달랐다)
    format_variants: dict[str, str] = Field(default_factory=dict)
    overrides: dict[str, dict[str, str]] = Field(default_factory=dict)
    # 포스터 판형 id → 그 판형의 지금 원고 해시(원고 + 판형 덮어쓰기, changes.promo.format_source_sha) — 판형 카드
    # '이전 출력' 배지가 바뀜 띠 '내보낸 파일 오래됨(판형)'과 같은 값으로 잰다(PNG.from_sha256과 비교)
    format_sources: dict[str, str] = Field(default_factory=dict)


# =============================================================================
# 5단계 계약 (docs/stage5-design.md 7-1). 모두 기본값을 두어 1~4단계 파일·응답과 호환된다.
# event.json 스키마는 바꾸지 않는다 — 페이지 설정은 outputs/<모듈>/inputs.json(개인정보 없음),
# 응답 원본·서명은 private/ 아래(3·4단계 관례). 관리 열쇠는 OS 보안 저장소 'webapp:default'(결정 36).
# =============================================================================

# 웹 앱이 돌려준 접수 번호(rid·root·supersedes) 형식(R19, 4-4). 이 형식을 지난 값만 파일 이름·기록 키·경로 인자로 쓴다
RID_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")
# 페이지 묶음 id('p' + 임의 9자, 2-1). 행사 폴더 id·행사명이 아니다
PAGE_ID_RE = re.compile(r"^p[A-Za-z0-9]{9}$")

# ---- 참석자 페이지 공통 ------------------------------------------------------------
PageKind = Literal["apply", "sign", "survey", "info"]          # info = 행사 소개(응답 없음, docs/event-page-design.md)
AccessKind = Literal["apply", "sign", "kiosk", "survey", "info"]  # 공개 토큰 종류(주소 p=a|s|k|v|i)
PageStatus = Literal["draft", "test", "open", "closed"]
# 참석자 페이지 모듈 id → 페이지 종류(웹 앱 시트 탭 a_/s_/v_)
ATTENDEE_PAGE_KIND: dict[str, PageKind] = {"recruit_page": "apply", "esign": "sign", "survey": "survey",
                                           "event_page": "info"}
# 응답을 받는 페이지 종류(시트 탭이 있음). info(행사 소개)는 응답이 없어 가져오기·지우기·건수 경로가 건너뛴다
RESPONSE_PAGE_KINDS: tuple[PageKind, ...] = ("apply", "sign", "survey")
# 공개 토큰 종류 → 주소 매개변수 p 값(2-1)
ACCESS_PARAM: dict[str, str] = {"apply": "a", "sign": "s", "kiosk": "k", "survey": "v", "info": "i"}


class AckRecord(BaseModel):
    """담당 부서 확인 기록. 사람 이름은 적지 않는다."""
    dept: str                                   # 확인해 준 부서
    on: date
    note: str = ""                              # 회신 요지(조건 등)


FundingKind = Literal["교비", "국가R&D", "사업단", "기타"]


class EvidenceAck(BaseModel):
    """전자서명부 증빙 인정 확인(재원 구분별, 질문 17)."""
    funding_kind: FundingKind
    ack: AckRecord


class AttendeePageSettings(BaseModel):
    """Settings.attendee_pages (기본값). 비밀값 없음 — 관리 열쇠는 보안 저장소 'webapp:default'."""
    webapp_url: str | None = None               # …/exec. 비밀 아님
    account_kind: Literal["dept", "personal", "workspace"] | None = None   # 질문 2. 주소·이름 아님
    google_contact: str = ""                    # 국외 보관 고지 '이전받는 자 연락처'(사용자가 확인해 넣음)
    privacy_ack: AckRecord | None = None        # 질문 3
    esign_evidence_acks: list[EvidenceAck] = Field(default_factory=list)   # 질문 17 (재원 구분별)
    rate_per_min: int = Field(default=60, ge=1, le=600)   # 질문 28 (웹 앱 설정으로 보냄)
    purge_trigger: bool = True                  # 질문 9: 시간 기반 트리거 사용


class WebappCheck(BaseModel):
    """GET /api/attendee-pages/check — 연결 시험 결과(2-4 걸음 6)."""
    url_kind: Literal["exec", "workspace", "dev", "other", "none"]
    key_saved: bool
    reachable: bool | None = None
    access: Literal["ok", "login_required", "not_json", "error"] | None = None
    script_version: int | None = None
    page_version: int | None = None
    expected_version: int
    expected_page_version: int
    code_sha_ok: bool | None = None
    page_sha_ok: bool | None = None             # 정보용(4-1)
    timezone_ok: bool | None = None             # 매니페스트 적용
    trigger_installed: bool | None = None       # 질문 9
    key_ok: bool | None = None                  # 웹 앱이 관리 열쇠를 받았나(False = ADMIN_KEY 불일치·없음, None = 못 봄)
    findings: list[Finding] = Field(default_factory=list)


class PageWindow(BaseModel):
    opens_at: datetime | None = None            # None = 모듈 기본값(질문 28)
    closes_at: datetime | None = None


class PrevToken(BaseModel):
    kind: AccessKind
    token: str                                  # 회전 유예 중인 옛 공개 토큰(비밀 아님)
    until: datetime


class PageCommon(BaseModel):
    """outputs/<모듈>/inputs.json 공통 (개인정보 없음)."""
    page_id: str = ""                           # 'p' + 임의 9자. 행사 폴더 id·행사명 아님
    status: PageStatus = "draft"
    window: PageWindow = Field(default_factory=PageWindow)
    max_responses: int | None = None            # None = 기본(질문 28)
    purge_by: datetime | None = None            # 구글 쪽 삭제 기한(동의 문구 ⓓ와 같은 값). None = 모듈 기본(2-9)
    test_checked_at: datetime | None = None     # 시험 제출을 가져와 확인한 시각(질문 22)
    consent_version: str = ""                   # 올린 동의·고지 문구 판
    tokens: dict[AccessKind, str] = Field(default_factory=dict)   # 공개 토큰 원문(비밀 아님, 2-3)
    prev_tokens: list[PrevToken] = Field(default_factory=list)
    last_seq: int = 0                           # 마지막으로 확정한 가져오기 커서(2-7)
    under14: bool = False                       # 행사 단위. 모집·전자서명이 같은 값(질문 5)


# ---- 모집 (outputs/recruit_page/inputs.json) ---------------------------------------
class RecruitQuestion(BaseModel):
    id: str                                     # q1..q5
    label: str = Field(max_length=60)
    kind: Literal["choice", "multi", "short"]
    options: list[str] = Field(default_factory=list, max_length=10)
    required: bool = False
    to_tag: bool = True                         # 고르기 답을 명단 tags로


class RecruitPageInputs(PageCommon):
    intro: str = Field(default="", max_length=200)
    attendance_mode: Literal["apply", "rsvp"] = "apply"
    capacity: int | None = None
    on_full: Literal["close", "waitlist"] = "close"            # 질문 20
    deadline: datetime | None = None
    ask_position: bool = True
    ask_phone: bool = True
    ask_email: bool = True
    ask_car: bool | None = None                 # None = 주차 모듈이 켜진 행사면 켬
    sub_events: list[str] = Field(default_factory=list, max_length=3)   # 부대행사(오찬 등) 참석 문항
    questions: list[RecruitQuestion] = Field(default_factory=list, max_length=5)


class WaitlistEntry(BaseModel):
    """private/roster/waitlist.json 한 줄 (명단 밖, 명단 삭제 범위 private/roster에 든다)."""
    root: str
    wl_no: int
    received_at: datetime
    values: dict[str, object]                   # 명단 필드 값(가져오기 변환 뒤)
    promoted_at: datetime | None = None         # [명단으로 올리기] 시각(질문 20)


class WaitlistFile(BaseModel):
    """private/roster/waitlist.json"""
    format: int = 1
    entries: list[WaitlistEntry] = Field(default_factory=list)


class WebappImportFile(BaseModel):
    """roster_staging/<import id>.bin에 둔 웹 앱 응답 변환본(확장자 종류 '.webapp.json', 2-7).

    attendee/rows.webapp_to_import가 시험 행 제거·취소·tags·짧은 글·대기자 분리를 마친 뒤 이 모양으로 쓰고,
    roster/reader.read가 검증해 Workbook(kind='webapp')으로 만든다. 업로드 경로는 이 종류를 받지 않는다.
    """
    format: Literal["uou-webapp-import"] = "uou-webapp-import"
    schema_version: Literal[1] = 1
    page_id: str
    kind: PageKind = "apply"
    columns: list[str] = Field(min_length=1, max_length=200)    # 한국어 머리(성명·소속·…)
    rows: list[list[str]] = Field(default_factory=list, max_length=20000)
    row_ids: list[str | None] = Field(default_factory=list)     # 행마다 최초 접수 번호 root(R19) → Row.source_row_id
    next_seq: int = 0                           # 확정하면 PageCommon.last_seq·RosterSource.last_seq가 될 값
    meta: dict[str, int] = Field(default_factory=dict)          # 격리 수 등(contact_changed·cancel_check·waitlist)

    @model_validator(mode="after")
    def _shape(self) -> "WebappImportFile":
        if not PAGE_ID_RE.fullmatch(self.page_id):
            raise ValueError("페이지 id 형식이 아닙니다")
        width = len(self.columns)
        if any(len(r) != width for r in self.rows):
            raise ValueError("행마다 칸 수가 머리 칸 수와 같아야 합니다")
        if self.row_ids and len(self.row_ids) != len(self.rows):
            raise ValueError("row_ids는 rows와 길이가 같아야 합니다")
        if any(r is not None and not RID_RE.fullmatch(r) for r in self.row_ids):
            raise ValueError("접수 번호 형식이 아닙니다")
        return self


# ---- 전자서명 (outputs/esign/inputs.json) ------------------------------------------
class EsignEvidence(BaseModel):
    """3단계 SigninEvidence와 같은 모양 + 재원 구분(질문 17·18)."""
    funding: str                                # 재원(사업명)
    funding_kind: FundingKind
    purpose: Literal["attendance_only", "evidence"] = "attendance_only"   # 질문 18
    marked_at: datetime | None = None
    completed_on: date | None = None            # 결의 완결일(사람 입력) → 보존 만료(list_retained 기본값)
    mixed_with_paper: bool = False              # 종이 스캔본과 함께 증빙(재무 담당이 혼합 인정한 경우만)


class EsignInputs(PageCommon):
    shared_qr: bool = True                      # 공용 서명 QR(질문 7)
    personal_links: bool = False
    link_version: int = Field(default=1, ge=1)  # 개인 링크 판(올리면 옛 링크 무효)
    link_expires_at: datetime | None = None     # None = 행사 종료 + 30분
    kiosk: bool = False
    kiosk_idle_sec: int = Field(default=120, ge=60, le=600)   # 입력 중 무입력 초기화(질문 12)
    allow_offlist: bool = True
    order: Literal["명단 순", "소속별", "가나다"] = "명단 순"   # SigninInputs.order와 같은 값
    include_absent: bool = False                # 서명한 사람은 이 값과 무관하게 넣는다
    time_column: bool = True                    # 서명 시각 열(key "signed_at", note 아님)
    staff_confirm: bool = True                  # 담당자 확인 칸
    row_height_mm: float = 11.0
    evidence: EsignEvidence | None = None       # 질문 17·18


EsignMatch = Literal["matched", "check", "offlist", "dup"]


class MatchChange(BaseModel):
    """대조 고침 이력(값은 id뿐)."""
    at: datetime
    from_id: str | None
    to_id: str | None
    match: EsignMatch


class EsignRecord(BaseModel):
    """private/esign/records.json 한 줄."""
    rid: str                                    # ^[A-Za-z0-9_-]{22}$ (R19)
    root: str
    supersedes: str | None = None
    access: Literal["shared", "personal", "kiosk"]
    ref: str | None = None                      # 개인 링크의 Attendee.id
    name: str                                   # 참석자가 입력한 원문(명단 값 아님)
    affiliation: str = ""                       # 입력 원문
    position: str = ""
    signed_at: datetime                         # 웹 앱 서버 시각
    png_sha256: str
    png_file: str                               # sig_<rid>.png
    match: EsignMatch
    match_method: Literal["auto", "staff"] = "auto"
    affiliation_differs: bool = False           # 이름 유일 일치인데 소속 표기가 다름
    attendee_id: str | None = None              # 대조 결과(사람이 고치면 바뀌고 history에 남음)
    history: list[MatchChange] = Field(default_factory=list)
    reflected: bool = False                     # checked_in 반영 여부

    @model_validator(mode="after")
    def _r19(self) -> "EsignRecord":
        # 구글 쪽 변조로 경로 탈출(../, :)이 들어오지 못하게 형식부터 본다(R19). 값은 메시지에 넣지 않는다
        for v in (self.rid, self.root, self.supersedes):
            if v is not None and not RID_RE.fullmatch(v):
                raise ValueError("접수 번호 형식이 아닙니다")
        if self.png_file != f"sig_{self.rid}.png":
            raise ValueError("서명 파일 이름은 sig_<접수 번호>.png여야 합니다")
        return self


class EsignRecordsFile(BaseModel):
    """private/esign/records.json"""
    format: int = 1
    page_id: str = ""
    records: list[EsignRecord] = Field(default_factory=list)
    last_seq: int = 0


class EsignPrint(BaseModel):
    """printing/signin.build_html의 esign 인자(메모리 안, 파일 아님)."""
    edition: Literal["work", "evidence"]        # 업무용(명단 전원) / 증빙용(서명한 행만)
    signatures: dict[str, bytes]                # attendee_id 또는 'offlist:<rid>' → 검증한 PNG
    signed_at: dict[str, datetime]
    entered_differs: set[str] = Field(default_factory=set)   # 입력값과 명단 값이 다른 행(※)
    window_text: str                            # "접수 {시작}~{끝}"
    time_column: bool = True                    # EsignInputs.time_column — 서명 시각 열(key 'signed_at')


class EsignArtifactSummary(BaseModel):
    """다른 모듈이 reads_artifacts로 'esign'을 읽을 때 받는 메타(2-11).

    서명 이미지·성명·소속·attendee id는 넣지 않는다 — 읽는 모듈이 외부 모델을 허용할 수 있으므로.
    """
    page_id: str = ""
    signed: int = 0                             # 서명 건수(재제출로 대체된 것 제외)
    matched: int = 0
    offlist: int = 0
    evidence: bool = False                      # 증빙용으로 표시했는가(purpose == 'evidence')
    funding_kind: FundingKind | None = None
    files: list[str] = Field(default_factory=list)   # private/retained/esign/<page_id>/ 아래 파일(행사 폴더 기준 상대 경로)
    records_sha256: str | None = None           # 기록표(records.json) 해시
    # ---- 6단계 (docs/stage6-design.md 7-1, 기본값) ----
    mixed_with_paper: bool = False              # EsignEvidence.mixed_with_paper(종이 스캔본과 함께 증빙)
    completed_on: date | None = None            # EsignEvidence.completed_on
    summary_sha256: str | None = None           # 이 요약(summary_sha256 칸 제외)의 해시 — artifact_hashes(바뀜 판정)


# ---- 만족도 (outputs/survey/inputs.json, summary.json) ------------------------------
class SurveyQuestion(BaseModel):
    id: str                                     # s1.., t1..
    kind: Literal["scale5", "choice", "text"]
    label: str = Field(max_length=120)
    group: str = ""                             # 영역(사업단형)·세션
    options: list[str] = Field(default_factory=list)
    low_reason: bool = False                    # ①② 고르면 이유 칸
    source: Literal["template", "program", "user"] = "template"


class SurveyInputs(PageCommon):
    template: Literal["event7", "unit_area", "custom"] = "event7"     # 질문 24
    label_set: Literal["agree", "satisfy"] = "agree"
    questions: list[SurveyQuestion] = Field(default_factory=list)
    session_questions: bool = False             # 식순에서 세션별 문항
    groups: list[str] = Field(default_factory=lambda: ["학생", "교직원", "기업", "기관", "기타"])
    target_score: float | None = None           # 5점 만점 목표(결과보고)


class SurveyQuestionStat(BaseModel):
    id: str
    n: int
    mean: float | None = None
    sd: float | None = None
    freq: list[int] = Field(default_factory=list)      # 1~5 각 건수
    text_count: int = 0                         # 주관식 응답 수(원문 없음)


class GroupStat(BaseModel):
    n: int
    mean: float | None = None                   # n < 3이면 None(3-3)


class SurveySummary(BaseModel):
    """outputs/survey/summary.json — 원문 없음."""
    computed_at: datetime
    responses: int
    attendees: int | None = None                # checked_in 수
    response_rate: float | None = None
    mean5: float | None = None
    score100: float | None = None
    score100_formula: Literal["mean_over_5", "linear_1_5"] = "mean_over_5"   # 질문 27
    by_group: dict[str, GroupStat] = Field(default_factory=dict)   # 3명 미만 구분은 합치거나 숨김
    questions: list[SurveyQuestionStat] = Field(default_factory=list)
    target_met: bool | None = None
    free_text_summary: str = ""                 # 사람이 확정한 요약(질문 26). 확정 때 이름·연락처 검사 오류면 저장 안 됨
    findings: list[Finding] = Field(default_factory=list)


# ---- 화면 응답 ---------------------------------------------------------------------
# ---- 행사 소개 페이지 (outputs/event_page/inputs.json, docs/event-page-design.md 4-1) -------------------
EventStatus = Literal["정상", "취소", "연기"]
QrTarget = Literal["webapp", "export"]
# 소개 페이지가 신청 버튼에 쓰는 신청 상태(웹 앱 applyState_·로컬 export가 같은 값을 쓴다, 6-5)
ApplyState = Literal["none", "before", "open", "waitlist", "full", "closed"]


class EventPageLink(BaseModel):
    name: str = Field(max_length=40)
    url: str = Field(max_length=300)            # https만(event_page.check_url)


class EventPageDirections(BaseModel):
    address: str = Field(default="", max_length=100)
    map_url: str = Field(default="", max_length=300)            # https만. 비면 venue.map_url
    parking: str = Field(default="", max_length=200)
    transit: str = Field(default="", max_length=200)
    arrive_by: str = Field(default="", max_length=40)
    bring: str = Field(default="", max_length=200)
    links: list[EventPageLink] = Field(default_factory=list, max_length=5)
    etc: str = Field(default="", max_length=300)


class EventPageNotice(BaseModel):
    date: date
    text: str = Field(max_length=120)


class EventPageInputs(PageCommon):
    """행사 소개 페이지 입력(개인정보 없음). PageCommon의 test_checked_at = [휴대폰으로 열어 봤습니다] 시각(6-2)."""
    headline: str = Field(default="", max_length=80)
    fee: str = Field(default="무료", max_length=40)
    apply_url: str = Field(default="", max_length=300)         # 외부 신청 주소(https만). 연결된 모집 페이지가 없을 때만
    event_status: EventStatus = "정상"
    status_note: str = Field(default="", max_length=80)
    intro: str = Field(default="", max_length=1200)            # 확인한 소개글
    intro_draft: str = Field(default="", max_length=4000)      # AI 초안(확인 전)
    intro_confirmed_at: datetime | None = None
    intro_source_hash: str = ""
    show_speaker_names: bool = False
    speaker_consent_at: datetime | None = None
    directions: EventPageDirections = Field(default_factory=EventPageDirections)
    directions_imported_sha: str = ""          # 마지막으로 가져온 안내 문안 값의 해시(어긋남 표시용)
    notices: list[EventPageNotice] = Field(default_factory=list, max_length=5)
    visible_until: datetime | None = None      # None = 종료 + 30일
    export_base_url: str = Field(default="", max_length=300)
    export_marker: str = ""                    # HTML 판 행사 표식(무작위, page_id 아님)
    export_verified_at: datetime | None = None
    qr_target: QrTarget = "webapp"
    noindex: bool = True


class EventPageMeta(BaseModel):
    """outputs/event_page/meta.json — 해시·시각·이미 공개된 일시·장소 문자열 사본(알림 초안용, 9장 예외)."""
    published_at: datetime | None = None
    config_sha256: str = ""
    config_parts: dict[str, str] = Field(default_factory=dict)
    published_when: str = ""
    published_where: str = ""
    exported_at: datetime | None = None
    export_sha256: str = ""
    export_parts: dict[str, str] = Field(default_factory=dict)
    exported_when: str = ""
    exported_where: str = ""
    export_dir: str = ""                       # outputs/event_page/export/ 아래 폴더 이름
    poster_qr: str = ""                        # 포스터 QR 연결 결과(filled·same·other·printed·external·none)


class EventPageView(BaseModel):
    """GET /api/events/{id}/pages/event_page"""
    module: str = "event_page"
    inputs: EventPageInputs
    status: PageStatus
    link: str | None = None                    # 웹 앱판 공개 주소(토큰 포함, 비밀 아님)
    export_link: str | None = None             # 확인한 HTML 판 주소
    qr_link: str | None = None                 # 포스터 QR이 가리킬 주소(qr_target 기준)
    poster_qr_url: str = ""                    # 지금 포스터 qr_url
    poster_qr_state: Literal["event_page", "stale", "recruit", "external", "empty", "other"] = "empty"
    printed: bool = False                      # 포스터 출력·현수막 발주 기록 있음(QR 자동 교체 안 함)
    recruit_linked: bool = False               # 이 행사 모집 페이지가 있음(page_id)
    apply_state: ApplyState = "none"           # 로컬이 아는 신청 상태(미리보기·HTML 판)
    published_at: datetime | None = None
    exported_at: datetime | None = None
    export_dir: str = ""                       # 마지막으로 내보낸 폴더 이름(행사 폴더 outputs/event_page/export/ 아래, 있을 때만)
    changes: Changes = Field(default_factory=Changes)
    export_changed: bool = False               # HTML 판이 지금 내용과 다름
    notice_suggestions: list[EventPageNotice] = Field(default_factory=list)   # 일시·장소 바뀜 알림 초안
    directions_differ: bool = False            # 안내 문안 값이 소개 페이지 값과 다름
    intro_stale: bool = False                  # 소개글 바탕 사실이 바뀜
    headline_suggestion: str = ""
    publish_gate: str | None = None
    findings: list[Finding] = Field(default_factory=list)
    running_job: str | None = None


class AttendeePageView(BaseModel):
    """GET /api/events/{id}/pages/{module}"""
    module: str
    inputs: dict                                # 모듈별 Inputs(ATTENDEE_PAGE_INPUTS)
    status: PageStatus
    links: dict[AccessKind, str] = Field(default_factory=dict)   # 공개 주소(토큰 포함, 비밀 아님)
    remote_count: int | None = None             # 구글 쪽 남은 응답(op=count)
    imported: int = 0
    last_pulled_at: datetime | None = None
    published_at: datetime | None = None
    changes: Changes = Field(default_factory=Changes)   # 바뀜 항목(app.changes.changes — 카드와 같은 판정)
    # 지금 [다시 올리기]가 공개 관문(409 page_gate)에 걸리면 그 첫 오류 문구 — 띠 처방 단추를 막고 title로 보인다
    publish_gate: str | None = None
    findings: list[Finding] = Field(default_factory=list)
    running_job: str | None = None


# 참석자 페이지 모듈 id → 입력 모델(outputs/<모듈>/inputs.json). DOC_INPUTS·PRINT_INPUTS·PROMO_INPUTS와 같은 자리
ATTENDEE_PAGE_INPUTS: dict[str, type[PageCommon]] = {
    "recruit_page": RecruitPageInputs,
    "esign": EsignInputs,
    "survey": SurveyInputs,
    "event_page": EventPageInputs,
}


# =============================================================================
# 6단계 계약 (docs/stage6-design.md 7-1, 2026-11-18 영수증 재실측 S1~S8 반영). 모두 기본값을 두어 1~5단계 파일·응답과
# 호환된다. event.json 스키마는 바꾸지 않는다 — 영수증 기록은 outputs/receipts/, 원본은 최상위 receipts/.
# 2026-11-20 대표 지시로 외부 회계 시스템 연동 계약(초안·기록·엔진 점검·지출 서류 준비)은 뺐다.
# =============================================================================

# ---- 회계 공통 ---------------------------------------------------------------------
class AccountingSettings(BaseModel):
    """Settings.accounting (기본값). 영수증 검사에 쓰는 값만. 옛 settings.json의 다른 칸은 읽을 때 버린다."""
    org_biz_nos: list[str] = Field(default_factory=list)   # 공급받는자 혼동 검사용 기관 사업자번호(질문 30, 숫자 10자리)
    receipt_window: tuple[int, int] = (-30, 7)   # 영수증 거래일 창(행사일 기준 일). 재실측 R3: 창 밖은 오류, 분류별 창과 합침

    @field_validator("org_biz_nos")
    @classmethod
    def _biz(cls, v: list[str]) -> list[str]:
        out = []
        for x in v:
            d = digits_only(x)
            if len(d) != 10:
                raise ValueError("기관 사업자번호는 숫자 10자리입니다")
            out.append(d)
        return out

    @model_validator(mode="after")
    def _windows(self) -> "AccountingSettings":
        lo, hi = self.receipt_window
        if lo > hi:
            raise ValueError("receipt_window의 앞 값이 뒤 값보다 클 수 없습니다")
        return self


def digits_only(value: str | None) -> str:
    """사업자번호·승인번호·카드 끝자리의 저장·검사·중복 키(재실측 S3·S4·R4). 모델은 하이픈을 붙여 돌려준다.
    ASCII 숫자만 남긴다(전각 숫자는 NFKC로 먼저 바꾼다)."""
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKC", value or "") if "0" <= ch <= "9")


# ---- 영수증 (outputs/receipts/records.json, 원본 receipts/) -------------------------------
# ReceiptRecord.kind(업로드 종류) — 영수증류 10종 + 인식하지 않는 증빙 원본 6종
EvidenceKind = Literal["card_slip", "tax_invoice_e", "tax_invoice_paper", "invoice", "transaction_statement",
                       "cash_receipt", "simple_receipt", "delivery_app", "payment_receipt", "other_receipt",
                       "photo", "minutes", "quote", "personal_card_reason", "card_statement", "other_doc"]
# 모델 출력용 증빙 종류(재실측 S1) — 업로드 종류 가운데 영수증류만. 모델에게 사진·회의록을 고르게 하지 않는다
ReceiptDocType = Literal["card_slip", "tax_invoice_e", "tax_invoice_paper", "invoice", "transaction_statement",
                         "cash_receipt", "simple_receipt", "delivery_app", "payment_receipt", "other_receipt"]
# 적격증빙 7종(재실측 R2 — '공급자 사업자번호 없음'을 오류로 보는 종류)
QUALIFIED_DOC_TYPES: frozenset[str] = frozenset({"card_slip", "tax_invoice_e", "tax_invoice_paper", "invoice",
                                                  "transaction_statement", "cash_receipt", "simple_receipt"})
RECEIPT_ID_RE = re.compile(r"^rc_[A-Za-z0-9_-]{6,32}$")
_DATE_RE = re.compile(r"^(\d{4})[-./](\d{1,2})[-./](\d{1,2})")
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")


class ReceiptLine(BaseModel):
    item: str = ""
    spec: str = ""                               # 규격 칸 값만('x 6'·'×6'·'6개'는 qty — 지시문 고정 문구, 재실측 S5)
    qty: int | None = None
    unit_price: int | None = None
    amount: int | None = None


class ReceiptExtract(BaseModel):
    """모델 구조화 출력(json_schema strict, RECEIPT_EXTRACT_SCHEMA)과 사람 확정 값. 모르면 null.

    재실측(2026-11-18) 반영: doc_type은 ReceiptDocType 10종(S1), 일시는 시간대 없는 날짜·시각 두 칸(S2 —
    date-time 형식은 '+09:00'·'Z'가 붙어 9시간 밀림), 사업자번호·승인번호는 원문 표기 그대로 두고 저장·검사·중복 키는
    digits_only()(S3·S4). card_last4는 어떤 값이 와도 끝 4자리 숫자만 남긴다(S10 — 앞자리는 계약에서 버린다).
    소지자·대표자 이름, 현금영수증 식별번호, 배달 주소·연락처 칸은 계약에 없다(2-7).
    """
    doc_type: ReceiptDocType | None = None
    merchant: str | None = None
    supplier_biz_no: str | None = None           # 공급자(가맹점) — 키는 digits_only, 10자리
    buyer_biz_no: str | None = None              # 공급받는자 — 기관 번호 혼동 검사(질문 30)
    issued_date: str | None = None               # 'YYYY-MM-DD'(시간대 없음)
    issued_time: str | None = None               # 'HH:MM' 또는 'HH:MM:SS', 안 보이면 None(재실측 S2 — time_known 대신)
    approval_no: str | None = None               # 키는 digits_only(카드 8자리 안팎·현금영수증 9자리 안팎·전자세금계산서 24자리)
    supply: int | None = None
    vat: int | None = None
    service_fee: int | None = None
    total: int | None = None
    card_last4: str | None = None                # 끝 4자리만(앞자리는 저장 전에 버림, S10)
    cash_receipt_purpose: Literal["expense", "deduction"] | None = None
    receipt_or_claim: Literal["receipt", "claim"] | None = None   # 영수/청구
    lines: list[ReceiptLine] = Field(default_factory=list)
    receiver_signed: bool | None = None          # 거래명세서 인수자 서명

    @field_validator("issued_date", mode="before")
    @classmethod
    def _date(cls, v):
        """'YYYY-MM-DD'로 맞춘다. 'YYYY.MM.DD'·'YYYY/MM/DD'·뒤에 붙은 시각은 받되 시간대 변환은 하지 않는다.
        날짜로 읽을 수 없으면 None(→ 필수값 없음 → 사람 입력)."""
        if v is None or isinstance(v, date):
            return v.isoformat() if isinstance(v, date) else None
        m = _DATE_RE.match(str(v).strip())
        if not m:
            return None
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None

    @field_validator("issued_time", mode="before")
    @classmethod
    def _time(cls, v):
        if v is None:
            return None
        m = _TIME_RE.match(str(v).strip())
        if not m:
            return None
        hh, mm, ss = int(m.group(1)), m.group(2), m.group(3)
        return f"{hh:02d}:{mm}" + (f":{ss}" if ss is not None else "")

    @field_validator("card_last4", mode="before")
    @classmethod
    def _last4(cls, v):
        if v is None:
            return None
        d = digits_only(str(v))
        return d[-4:] if len(d) >= 4 else None


# 모델에게 보내는 strict 스키마(재실측 S8 — 손으로 쓴 dict, SUMMARY_SCHEMA 관례). pydantic model_json_schema()를
# 그대로 보내지 않는다(전 칸 required·additionalProperties:false를 맞추지 않고 date-time 형식이 시간대를 붙임).
# ReceiptExtract와 칸 이름·enum이 같은지는 tests/test_stage6_contracts.py가 고정한다.
def _nullable(t: str, **extra) -> dict:
    return {"type": [t, "null"], **extra}


RECEIPT_EXTRACT_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "doc_type": {"type": ["string", "null"], "enum": [*ReceiptDocType.__args__, None]},
        "merchant": _nullable("string"),
        "supplier_biz_no": _nullable("string"),
        "buyer_biz_no": _nullable("string"),
        "issued_date": _nullable("string", description="YYYY-MM-DD"),
        "issued_time": _nullable("string", description="HH:MM 또는 HH:MM:SS. 보이지 않으면 null"),
        "approval_no": _nullable("string"),
        "supply": _nullable("integer"),
        "vat": _nullable("integer"),
        "service_fee": _nullable("integer"),
        "total": _nullable("integer"),
        "card_last4": _nullable("string", description="카드번호 끝 4자리 숫자만"),
        "cash_receipt_purpose": {"type": ["string", "null"], "enum": ["expense", "deduction", None]},
        "receipt_or_claim": {"type": ["string", "null"], "enum": ["receipt", "claim", None]},
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "item": {"type": "string"},
                    "spec": {"type": "string"},
                    "qty": _nullable("integer"),
                    "unit_price": _nullable("integer"),
                    "amount": _nullable("integer"),
                },
                "required": ["item", "spec", "qty", "unit_price", "amount"],
            },
        },
        "receiver_signed": _nullable("boolean"),
    },
    "required": ["doc_type", "merchant", "supplier_biz_no", "buyer_biz_no", "issued_date", "issued_time",
                 "approval_no", "supply", "vat", "service_fee", "total", "card_last4", "cash_receipt_purpose",
                 "receipt_or_claim", "lines", "receiver_signed"],
}

FieldState = Literal["ai", "ai_rejected", "user"]


class ReceiptRecord(BaseModel):
    id: str                                      # 'rc_…'
    file: str | None = None                      # 'receipts/rc_….jpg'(행사 폴더 기준). 원본을 지웠으면 None
    recog_file: str | None = None                # 인식용 파생본 'private/outputs/receipts/recog/rc_….jpg'(확정·제외 때 지움)
    sha256: str | None = None
    kind: EvidenceKind
    uploaded_at: datetime
    method: Literal["vision", "pdf_text", "manual", "none"] = "none"   # none = 사진·회의록 등 인식 안 함
    provider: str | None = None
    model: str | None = None
    elapsed_s: float | None = None
    extracted: ReceiptExtract | None = None      # 인식 원값(저장 전 형태 검사 뒤)
    confirmed: ReceiptExtract | None = None      # 사람이 확정한 값
    # 칸 이름 → 상태. 재실측 R1: 오류에 걸린 기록은 doc_type 말고 모든 칸이 ai_rejected(값은 extracted에만 남음)
    field_state: dict[str, FieldState] = Field(default_factory=dict)
    qualified: bool | None = None                # 적격증빙 여부(코드 판정)
    personal_card: bool = False                  # 사람이 표시
    status: Literal["uploaded", "recognized", "confirmed", "excluded"] = "uploaded"
    findings: list[Finding] = Field(default_factory=list)

    @model_validator(mode="after")
    def _paths(self) -> "ReceiptRecord":
        if not RECEIPT_ID_RE.fullmatch(self.id):
            raise ValueError("영수증 기록 id 형식이 아닙니다(rc_…)")
        if self.file is not None and not re.fullmatch(rf"receipts/{re.escape(self.id)}\.[a-z0-9]{{1,5}}", self.file):
            raise ValueError("원본 경로는 receipts/<rc_id>.<확장자>여야 합니다")
        if self.recog_file is not None and not re.fullmatch(
                rf"private/outputs/receipts/recog/{re.escape(self.id)}\.jpg", self.recog_file):
            raise ValueError("인식용 파생본 경로 형식이 아닙니다")
        bad = set(self.field_state) - set(ReceiptExtract.model_fields)
        if bad:
            raise ValueError(f"field_state에 모르는 칸이 있습니다: {sorted(bad)}")
        return self


class ReceiptRecordsFile(BaseModel):
    """outputs/receipts/records.json. 카드 앞자리·이름·전화·식별번호 없음(S10)."""
    format: int = 1
    records: list[ReceiptRecord] = Field(default_factory=list)


class ReceiptsInputs(BaseModel):
    pass                                         # 1차는 화면 설정 없음(설정은 AccountingSettings)


ACCOUNTING_INPUTS: dict[str, type[BaseModel]] = {"receipts": ReceiptsInputs}
AccountingModule = Literal["receipts"]


class AccountingView(BaseModel):
    module: AccountingModule
    inputs: dict
    inputs_sha256: str                           # CAS
    records: list[dict] = Field(default_factory=list)   # ReceiptRecord
    changed: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


# ---- 산출물 메타 요약(다른 모듈이 reads_artifacts로 읽을 때, 2-6) --------------------------
# accounting.meta.read_artifact_meta(folder, module_id)가 낸다. summary_sha256은 그 요약(summary_sha256 칸 제외)의
# 해시이고 docs/store.artifact_sha가 artifact_hashes(바뀜 판정)에 넣는다. 산출물이 하나도 없으면 None.
class SigninArtifactSummary(BaseModel):          # 3단계 서명부. 이름·서명 없음
    funding: str | None = None
    evidence: bool = False                       # 증빙 표시가 있음
    scan_count: int = 0
    paper_only: bool = False                     # '앱에는 보존 안 함'(종이 원본 별도 보관) 표시
    files: list[str] = Field(default_factory=list)       # 행사 폴더 기준 상대 경로(private/retained/signin/…)
    completed_on: date | None = None
    retain_until: date | None = None
    summary_sha256: str | None = None


class ReceiptsArtifactSummary(BaseModel):        # 상호·카드 끝자리·승인번호·사업자번호 없음
    count: int = 0
    confirmed: int = 0
    by_kind: dict[str, int] = Field(default_factory=dict)
    confirmed_total: int = 0
    summary_sha256: str | None = None


# =============================================================================
# 7단계 마무리 (docs/stage7-design.md 6-1 — 7단계 계약 변경 합의, 질문 1). 모두 기본값, event.json 스키마 불변
# =============================================================================

# ---- 비개인 출석 집계 (outputs/attendance_counts.json, 3단계 계약의 작은 변경 — P-8, 2-3) ----------------
class AttendanceCounts(BaseModel):
    """명단 저장·출석 반영 때마다 roster/counts.py가 쓰는 수만의 집계. 개인정보 삭제 대상이 아니다(private/ 밖).

    명단(private/roster/)이 지워진 뒤에도 결과보고·만족도 응답률·회고가 이 값으로 출석 수를 잇는다.
    """
    schema_version: Literal[1] = 1
    applied: int | None = None           # 신청(현장 추가 제외, 사전 불참 제외) 수. 명단이 비면 None
    checked_in: int | None = None        # 출석(checked_in=True) 수. 모두 미반영이면 None(0명과 구분)
    walk_in: int = 0                     # 현장 추가(출처 '현장 서명부'·'전자서명') 수
    by_role: dict[str, int] = Field(default_factory=dict)   # AttendeeCategory(내빈·발표자·참석자·스태프)별 출석 수
    computed_at: datetime


# ---- 7단계: 결과보고 (outputs/report/inputs.json, summary.md, approval.md, snapshot.json) ----------
ReportProfile = Literal["기본", "대학혁신", "사업단", "국가R&D"]   # FundingKind 교비·기타 → 기본, 대학혁신은 사람이 고름
ReportPart = Literal["main", "summary", "approval_body"]
# 프로필별 기본 part(질문 7). ReportInputs.parts가 None이면 이것
PROFILE_PARTS: dict[str, list[str]] = {
    "기본": ["summary", "approval_body"], "대학혁신": ["summary", "approval_body"],
    "사업단": ["summary", "main"], "국가R&D": ["main", "approval_body"],
}
# 프로필 필수 붙임(3-1-2). 명단은 '켬 제안'이고 빠지면 경고만
PROFILE_REQUIRED: dict[str, list[str]] = {
    "대학혁신": ["운영결과", "참가인원 및 명단", "사진", "참여자 만족도조사"],
    "사업단": [], "국가R&D": [], "기본": [],
}
# 명단 붙임 '켬 제안' 프로필(S4, 질문 20)
PROFILE_ROSTER_SUGGEST: frozenset[str] = frozenset({"대학혁신", "사업단", "국가R&D"})

ReportPhotoSlot = Literal["모집 안내", "행사장", "운영", "단체", "기타"]
REPORT_PHOTO_ID_RE = re.compile(r"^ph_[A-Za-z0-9]{8,24}$")


class ReportTarget(BaseModel):
    """정량 목표(사람 입력, 질문 17)."""
    label: str = Field(max_length=40)    # 예: "참여 인원", "결과물"
    target: str = Field(max_length=20)   # "60명 이상" — 문자열(단위 포함)
    actual: str | None = Field(default=None, max_length=20)   # None이면 코드가 사실에서 채울 수 있는 것만(참여 인원)


class ReportChange(BaseModel):
    """변경사항 사유 — 코드가 찾은 차이(plan_facts ↔ 지금 event)에 사람이 사유를 단다. AI로 보내지 않는다."""
    field: Literal["date", "time", "venue", "capacity", "program"]
    before: str = Field(default="", max_length=60)   # plan_facts가 없는 옛 계획서일 때만 사람이 씀
    reason: str = Field(default="", max_length=80)


class ReportPhoto(BaseModel):
    """행사 폴더 photos/<id>.jpg|png — 서버가 메타데이터(Exif·XMP·IPTC·주석)를 걷은 작성 사본(2-7, S3).
    사진은 어떤 공급자로도 보내지 않는다. 캡션은 사람이 쓰고 저장 때 이름 검사를 거친다(S2)."""
    id: str
    slot: ReportPhotoSlot = "기타"
    caption: str = Field(default="", max_length=40)
    taken_on: date | None = None         # EXIF 촬영일(브라우저가 재인코딩 전에 읽음) 또는 사람. 행사일로 자동 채우지 않음
    taken_on_source: Literal["exif", "human"] | None = None
    identifiable: bool = False           # 얼굴이 식별되는 근접 사진
    use_in_report: bool = True           # under14 행사의 identifiable 사진은 기본 False(S5)
    source: Literal["upload", "receipts", "poster"] = "upload"   # 영수증 저장소·4단계 대표 시안에서 온 사본

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not REPORT_PHOTO_ID_RE.fullmatch(v):
            raise ValueError("사진 id 형식이 아닙니다(ph_…)")
        return v


class ReportInputs(BaseModel):
    """결과보고 [입력] 탭(3-1-4). '↓ 사람 칸'은 AI로 보내지 않고 코드가 그대로 끼우며 저장 때 이름 검사(S1·S6)."""
    profile: ReportProfile = "기본"
    parts: list[ReportPart] | None = None   # None = PROFILE_PARTS[profile]
    attendance_override: int | None = Field(default=None, ge=0)
    attendance_note: str = Field(default="", max_length=60)
    population: int | None = Field(default=None, ge=0)   # 참여율 분모(대상 모집단 수)
    targets: list[ReportTarget] = Field(default_factory=list)
    results: list[PressResult] = Field(default_factory=list)   # 보도자료 사후형과 같은 꼴, [가져오기]. AI로 감(이름 검사)
    # ↓ 이 아래 사람 칸은 AI로 보내지 않고 코드가 끼움
    changes: list[ReportChange] = Field(default_factory=list)
    qna: list[str] = Field(default_factory=list)          # 국가R&D 질의응답 요지
    sign_block: dict[str, str] = Field(default_factory=dict)   # 사업단 표지: 신청인·사업단명 등
    previous_event_id: str | None = None    # 전년 대비(3-1-9)
    org_count: int | None = Field(default=None, ge=0)     # 참여기관(기업) 수
    press_count: int | None = Field(default=None, ge=0)   # 언론보도 건수
    roster_attachment: bool | None = None   # 명단 붙임(S4). None = 끔(PROFILE_ROSTER_SUGGEST는 '켬 제안' 띠)
    retro_use_memo: bool = False            # 회고가 메모 상태일 때 메모 항목으로 쓰기(사람 확인, 3-1-4)
    retro_skip: bool = False                # [회고 없이] — 메모 상태여도 회고 없이 쓴다(생성 전 확인을 끈다, 3-1-4)
    photos: list[ReportPhoto] = Field(default_factory=list)

    def effective_parts(self) -> list[str]:
        return list(self.parts) if self.parts is not None else list(PROFILE_PARTS[self.profile])


DOC_INPUTS["report"] = ReportInputs


# ---- 산출물 메타 요약(reads_artifacts로 읽을 때) — 만족도·회고 (P-5 갈래가 읽개를 만든다) -----------------
class SurveyQuestionRank(BaseModel):
    id: str
    label: str
    mean: float | None = None
    group: Literal["높음", "중간", "낮음"] = "중간"   # AI에는 label·group만(질문 9)


SurveyWarning = Literal["부풀리기 의심", "응답 적음"]


class SurveyArtifactSummary(BaseModel):
    """5단계 만족도 집계의 메타 요약. 주관식 원문·개별 응답·3명 미만 구분 없음(2-1)."""
    responses: int = 0
    attendees: int | None = None
    response_rate: float | None = None
    mean5: float | None = None
    score100: float | None = None
    score100_formula: str = "mean_over_5"
    target_score: float | None = None
    target_met: bool | None = None
    questions: list[SurveyQuestionRank] = Field(default_factory=list)
    free_text_summary: str = ""             # 사람이 확정한 주관식 요약만
    warnings: list[SurveyWarning] = Field(default_factory=list)   # 5단계 경고 승계(2-3) — 해시 밖
    summary_sha256: str | None = None       # computed_at·findings·warnings 제외하고 계산


class RetroArtifactSummary(BaseModel):
    """확정한 회고만(RetroRecord.state == '확정'). 원인 추정·조치·장소/업체 메모·붙여 넣은 의견·일정 지연 없음(2-4)."""
    finalized_at: datetime | None = None
    next_items: list[dict] = Field(default_factory=list)       # [{id, area, text}]
    good_for_report: list[dict] = Field(default_factory=list)  # [{id, text}]
    bad_for_report: list[dict] = Field(default_factory=list)
    summary_sha256: str | None = None


# ---- 결과보고 사실 묶음(app/report/facts.build_facts — 저장하지 않음, 스냅샷만 저장) --------------------
class FactAttendance(BaseModel):
    capacity: int | None = None
    applied: int | None = None
    checked_in: int | None = None        # None = 미반영
    walk_in: int = 0
    used: int | None = None              # 고침 값 또는 checked_in
    rate: float | None = None            # 코드 계산(사사오입, 질문 22)
    by_role: dict[str, int] = Field(default_factory=dict)   # 역할 구분(내빈·발표자·참석자·스태프)별
    source: Literal["roster", "counts_file", "override"] = "roster"   # counts_file = 개인정보 삭제 뒤 비개인 집계


class FactSpend(BaseModel):
    """집행 사실(2026-11-20 — 계획서 예산표와 확정 영수증 값만 쓴다)."""
    budget_total: int = 0                # 계획 예산(event.json 예산표 코드 합)
    receipts_total: int = 0              # 확정 영수증 합계(제외한 기록 빼고)
    receipts_confirmed: int = 0          # 확정 영수증 건수
    rate: float | None = None            # 확정 영수증 합 ÷ 계획 예산. 확정 영수증이 없거나 예산이 0이면 None
    by_category: dict[str, int] = Field(default_factory=dict)   # 비목 → 계획 예산(영수증에는 비목 칸이 없다, 질문 13)


ReportRetroState = Literal["확정", "메모", "없음"]


class ReportFacts(BaseModel):
    attendance: FactAttendance = Field(default_factory=FactAttendance)
    survey: SurveyArtifactSummary | None = None
    spend: FactSpend = Field(default_factory=FactSpend)
    retro: RetroArtifactSummary | None = None
    retro_state: ReportRetroState = "없음"
    changes_found: list[str] = Field(default_factory=list)
    sources: dict[str, str] = Field(default_factory=dict)   # 원천 상태 문구
    signin_files: int = 0                # 서명부 스캔·전자서명 PDF 수(명단 붙임 안내, 메타만)
    missing_required: list[str] = Field(default_factory=list)   # 프로필 필수 붙임 누락


class ReportSnapshot(BaseModel):
    """실적 한 줄(3-1-9) — outputs/report/snapshot.json. 결과보고 확정 때."""
    event_id: str
    title: str
    date: date
    venue: str = ""
    kind: str = ""
    profile: ReportProfile = "기본"
    applied: int | None = None
    checked_in: int | None = None
    by_role: dict[str, int] = Field(default_factory=dict)
    responses: int | None = None
    response_rate: float | None = None
    mean5: float | None = None
    score100: float | None = None
    target_score: float | None = None
    survey_warning: bool = False
    targets: list[ReportTarget] = Field(default_factory=list)
    org_count: int | None = None
    press_count: int | None = None
    spend_amount: int = 0                # 집행액(확정 영수증 합계). 옛 스냅샷의 resolved_amount는 읽을 때 버린다
    spend_rate: float | None = None
    results_count: int = 0
    photos: int = 0
    finalized_at: datetime


# ---- 회고 (outputs/retro/retro.json, carry.json) -------------------------------------------
# 붙여 넣은 의견은 private/retro/pasted.json(list[str]) — AI로 보내지 않음, 결정 37 삭제 흐름(private/other),
# 확정 때 지우기 기본(3-2-9)
RetroArea = Literal["일정", "장소", "홍보", "참석자", "진행", "준비물", "회계", "기타"]
RetroSection = Literal["good", "bad", "next"]
RETRO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class RetroDetail(BaseModel):
    """아쉬운 점 상세. 결과보고·다음 행사로 넘기지 않는다(2-4)."""
    situation: str = Field(default="", max_length=300)
    cause: str = Field(default="", max_length=300)        # 늘 (추정)
    action: str = Field(default="", max_length=300)
    prevention: str = Field(default="", max_length=300)


class RetroItem(BaseModel):
    id: str
    section: RetroSection
    area: RetroArea = "기타"
    text: str = Field(max_length=120)
    detail: RetroDetail | None = None
    sources: list[str] = Field(default_factory=list)      # 근거 사실 줄 id(RetroFactLine.id)
    origin: Literal["human", "ai"] = "human"
    for_report: bool = False             # next는 기본 True(값을 주지 않았을 때)

    @model_validator(mode="before")
    @classmethod
    def _next_for_report(cls, data):
        if isinstance(data, dict) and data.get("section") == "next" and "for_report" not in data:
            data = {**data, "for_report": True}
        return data

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not RETRO_ID_RE.fullmatch(v):
            raise ValueError("회고 항목 id 형식이 아닙니다")
        return v


class RetroFactLine(BaseModel):
    """사실 카드 한 줄(코드가 계산, AI 없음, 사람은 못 고침 — 3-2-2)."""
    id: str
    card: Literal["schedule", "early", "attendance", "survey", "spend", "promo", "carry"]
    text: str
    task_key: str | None = None
    late_days: int | None = None


class RetroSuggestion(BaseModel):
    """AI 엄격 JSON 한 항목(3-2-4). 사람이 [넣기]로 받으면 RetroItem(origin='ai')."""
    section: RetroSection
    area: RetroArea
    text: str = Field(max_length=120)
    sources: list[str]


class RetroRecord(BaseModel):
    """outputs/retro/retro.json — 항목 기록. 저장은 revision CAS(질문 31), 저장 검사 S6·S7."""
    schema_version: Literal[1] = 1
    state: Literal["메모", "확정"] = "메모"
    revision: int = 0
    facts: list[RetroFactLine] = Field(default_factory=list)
    facts_at: datetime | None = None
    items: list[RetroItem] = Field(default_factory=list)
    suggestions: list[RetroSuggestion] = Field(default_factory=list)
    venue_notes: list[dict] = Field(default_factory=list)    # [{venue, text}]
    vendor_notes: list[dict] = Field(default_factory=list)   # [{vendor_kind, text}] — 상호·연락처 칸 없음(S7)
    finalized_at: datetime | None = None
    updated_at: datetime | None = None


class RetroSave(BaseModel):
    """PUT /api/events/{id}/retro — base_revision이 저장된 revision과 다르면 409."""
    base_revision: int
    items: list[RetroItem] = Field(default_factory=list)
    venue_notes: list[dict] = Field(default_factory=list)
    vendor_notes: list[dict] = Field(default_factory=list)


class RetroExport(BaseModel):
    """.uouretro.json — 다른 PC로 넘기는 확정 회고(3-2-6). detail(원인 추정·조치)은 비움.
    파일의 키는 'schema'(BaseModel 속성과 겹쳐 schema_id 칸 + 별칭). 쓸 때 model_dump_json(by_alias=True)."""
    model_config = {"populate_by_name": True}
    schema_id: Literal["uouretro1"] = Field(default="uouretro1", alias="schema")
    kind: str
    title: str
    venue: str = ""
    date: date
    items: list[RetroItem] = Field(default_factory=list)
    venue_notes: list[dict] = Field(default_factory=list)
    vendor_notes: list[dict] = Field(default_factory=list)


class CarryState(BaseModel):
    """outputs/retro/carry.json 한 줄 — 출처 행사 id·항목 id만(3-2-6)."""
    from_event_id: str
    item_id: str
    state: Literal["반영함", "해당 없음", "일정 업무로"] | None = None
    task_key: str | None = None


class CarryFile(BaseModel):
    from_event_id: str | None = None
    items: list[CarryState] = Field(default_factory=list)


# ---- 기능 요청 (설정 폴더 feature_requests/, feature_inbox/) -----------------------------
FRKind = Literal["feature", "bug", "question"]
FRStatus = Literal["접수", "검토 중", "채택", "보류", "범위 밖", "답변", "중복", "반영됨"]
FR_FINAL_STATUSES: frozenset[str] = frozenset({"채택", "보류", "범위 밖", "답변", "중복", "반영됨"})
# ↑ 보관 기한 기준(결정 42·3-3-7): 요청함 시트 행은 + 90일 삭제, 관리자 PC 원문은 + 1년 비움.
# 아래는 '아직 할 일이 남은' 판정용(단계 공개 표의 열린 버그): 채택·보류는 끝나지 않은 일이다
FR_CLOSED_STATUSES: frozenset[str] = frozenset({"범위 밖", "답변", "중복", "반영됨"})
FR_ID_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")              # 요청함이 만드는 무작위 22자
FR_LABEL_RE = re.compile(r"^(?:admin|c[0-9]{2,4})$")      # 요청자 구분 번호(이름 대신)
FR_MODULE_HINT_RE = re.compile(r"^[a-z0-9_]{1,40}$")      # 요청함 submit 형식 검사. 등록부 대조는 가져오기에서


class FRContext(BaseModel):
    """상황 정보(코드가 짓고 미리보기 뒤 체크로 보냄). 행사 id·폴더 경로·오류 메시지 본문은 넣지 않는다(S17)."""
    app_version: str = Field(max_length=40)
    os: str = Field(max_length=40)
    route: str = Field(max_length=80)                       # 화면 경로 틀('/events/:id/docs/:module')
    module: str | None = Field(default=None, max_length=40)
    last_error_code: str | None = Field(default=None, max_length=40)


class FeatureRequestDraft(BaseModel):
    kind_user: FRKind
    module_hint: str | None = None
    text: str = Field(max_length=2000)
    context: FRContext | None = None

    @field_validator("module_hint")
    @classmethod
    def _hint(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not FR_MODULE_HINT_RE.fullmatch(v):
            raise ValueError("모듈 힌트 형식이 아닙니다")
        return v


class SentRequest(BaseModel):
    """동료 PC 설정 폴더 feature_requests/sent.json 한 건."""
    fr_id: str
    at: datetime
    text: str
    kind_user: FRKind
    status: FRStatus = "접수"
    reply: str = ""
    updated_at: datetime | None = None


class FRInboxRecord(BaseModel):
    """관리자 PC 설정 폴더 feature_inbox/requests.jsonl 한 줄."""
    fr_id: str
    seq: int = Field(ge=0)
    at: datetime
    label: str
    source: Literal["webapp", "file"]
    file_label: str | None = None        # 파일 가져오기에서 파일에 적힌 라벨(참고만, label은 관리자가 고름)
    kind_user: FRKind
    module_hint: str | None = None       # 등록부 id(가져오기에서 대조, 아니면 거부 — S19)
    text: str
    context: FRContext | None = None
    status: FRStatus = "접수"
    reply: str = ""
    final_at: datetime | None = None     # 최종 상태가 된 때 — + 1년 뒤 text·context 비움(3-3-7)
    reply_pushed: bool = False           # 저장 때 op=reply 성공 여부


class FRAnalysis(BaseModel):
    """AI 1건 결과(엄격 JSON, 3-3-4). 코드가 다시 검사한다(5-3)."""
    kind: Literal["feature", "bug", "question", "out_of_scope", "unclear"]
    module: str                          # 등록부 id 또는 "unknown"
    summary: str = Field(max_length=200)
    needs_clarification: bool = False
    clarification_question: str = Field(default="", max_length=200)
    difficulty: Literal["S", "M", "L", "unknown"] = "unknown"
    contains_personal_info: bool = False
    contains_instructions_to_ai: bool = False
    scope_note: str = Field(default="", max_length=200)


class FRGroup(BaseModel):
    """(선택 기능) 묶음 — 관리자가 [묶기]를 누를 때(질문 40)."""
    id: str
    title: str = Field(max_length=80)
    member_ids: list[str]
    relation: Literal["duplicate", "related"]
    code_score: int = 0
    ai_priority: str = ""
    ai_reason: str = ""
    confirmed: bool = False
    decision: Literal["채택", "보류", "범위 밖"] | None = None
    issue_no: int | None = None


class FeatureRequestSettings(BaseModel):
    """Settings.feature_requests(6-5). 비밀값(제출 토큰 frsubmit:default·관리 열쇠 frinbox:default)은 보안 저장소."""
    inbox_url: str | None = None         # 동료 PC — '요청 받는 곳 코드'에서
    label: str | None = None
    show_admin: bool = False             # 관리자 PC — 화면 묶음일 뿐 권한 경계가 아니다(S15)
    inbox_admin_url: str | None = None
    issue_repo: str | None = None        # 'owner/name' — 이슈 초안의 [gh 명령 복사]·[브라우저로 열기]


Settings.model_rebuild()   # attendee_pages·accounting·feature_requests가 뒤에 정의된 설정 모델을 가리킨다


# ---- 새 행사 가져오기 (docs/event-import-design.md) ----
# 5-2 모델(두 갈래 계약 — 이름·칸을 바꾸지 않는다). 화면 TS 타입은 frontend/src/api.ts 끝 덩어리.

ImportField = Literal[
    "title", "kind", "purpose", "summary", "date", "start_time", "end_date", "end_time",
    "venue.name", "venue.kind", "venue.map_url",
    "audience.description", "audience.capacity", "audience.external",
    "organizer.department", "organizer.co_hosts", "notes", "modules", "template_bundle",
]
ImportConfidence = Literal["high", "medium", "low"]
ImportMethod = Literal["ai", "rule", "prior"]          # AI가 읽음 / 코드 규칙 / 이전 행사 event.json
ImportSourceKind = Literal["hwp", "hwpx", "docx", "xlsx", "xls", "pptx", "pdf_text", "pdf_scan", "image",
                           "text", "prior_event"]
ImportSourceStatus = Literal["read", "partial", "skipped", "failed"]
ImportDocGuess = Literal["plan", "budget", "coop_letter", "venue", "scenario", "press", "notice", "report", "other"]


class ImportSource(BaseModel):
    id: str                                   # 's1'부터. 건너뛴 파일도 번호를 받는다
    path: str                                 # 상대 경로(표시용). zip 안이면 '자료.zip/안/파일.hwpx'
    name: str                                 # 파일 이름
    kind: ImportSourceKind | None = None      # 건너뛴 읽을 수 없는 형식이면 None
    status: ImportSourceStatus
    reason: str = ""                          # 쉬운 말: '파일이 너무 큽니다', '명단·영수증 폴더라 가져오지 않았습니다'
    chars: int = 0                            # 읽은 글 길이(자른 뒤)
    truncated: bool = False
    sent_to_ai: bool = False
    images_sent: int = 0                      # 그림·스캔 쪽 몇 장을 AI에 보냈나
    doc_guess: ImportDocGuess | None = None
    reusable: bool = False                    # 참고 자료로 남길 수 있음(읽은 글이 있음)


class ImportValue(BaseModel):
    field: ImportField
    value: str | int | bool | list[str]       # date 'YYYY-MM-DD', 시각 'HH:MM', capacity int, external bool,
                                              # co_hosts·modules list[str], 나머지 str
    source_id: str | None = None
    evidence: str = ""                        # ≤160자
    confidence: ImportConfidence = "medium"
    method: ImportMethod = "ai"


class ImportProgramRow(BaseModel):
    start: str = ""                           # 'HH:MM' 또는 ''(못 읽음)
    end: str = ""
    title: str
    owner: str = ""
    section: str = ""
    note: str = ""
    affiliation: str = ""
    topic: str = ""
    source_id: str | None = None
    evidence: str = ""
    confidence: ImportConfidence = "medium"
    method: ImportMethod = "ai"


class ImportBudgetRow(BaseModel):
    category: str = ""
    name: str
    unit_price: int = Field(ge=0)
    quantity: int = Field(ge=0)
    unit: str = ""
    basis: str = ""
    note: str = ""
    source_id: str | None = None
    evidence: str = ""
    confidence: ImportConfidence = "medium"
    method: ImportMethod = "rule"
    source_amount: int | None = None          # 자료의 금액 칸 값(비교용)
    warnings: list[str] = Field(default_factory=list)


class ImportBudgetSource(BaseModel):
    """재원 한 줄. ImportField에 재원 칸이 없어 ImportValue와 따로 둔다."""
    value: str
    source_id: str | None = None
    evidence: str = ""
    confidence: ImportConfidence = "medium"
    method: ImportMethod = "rule"


class ImportBudgetCheck(BaseModel):
    source_total: int | None = None
    computed_total: int
    ok: bool
    message: str = ""


ImportDecisionReason = Literal["missing", "old_date", "prior_date", "conflict", "low_confidence"]


class ImportDecision(BaseModel):
    key: ImportField | Literal["program", "budget", "other"]
    label: str                                # 화면 칸 이름: '날짜', '대상 인원'
    reason: ImportDecisionReason
    message: str                              # 쉬운 한 줄
    hint: str = ""                            # '자료에는 2026. 3. 19.(목)로 적혀 있었습니다'


class PriorScheduleMemo(BaseModel):
    task_key: str
    task_label: str
    memo: str
    offset_days: int | None = None            # 옛 직접 정한 날짜 − 옛 행사일. 없으면 None


class PriorEventExtras(BaseModel):
    title: str
    old_date_text: str                        # '2026. 3. 19.(목)'
    schedule_memos: list[PriorScheduleMemo] = Field(default_factory=list)
    inputs_modules: list[str] = Field(default_factory=list)   # 허용 키를 거른 inputs가 있는 모듈
    dropped_count: int = 0                    # 허용 목록 밖이라 버린 파일 수
    bundle_note: str = ""


class ImportResult(BaseModel):
    import_id: str
    mode: Literal["prior_event", "documents"]
    values: list[ImportValue] = Field(default_factory=list)
    program: list[ImportProgramRow] = Field(default_factory=list)
    budget_source: ImportBudgetSource | None = None   # 재원 — 화면은 budgetSource(f-source)에 넣는다
    budget: list[ImportBudgetRow] = Field(default_factory=list)
    budget_check: ImportBudgetCheck | None = None
    decisions: list[ImportDecision] = Field(default_factory=list)
    sources: list[ImportSource] = Field(default_factory=list)
    prior: PriorEventExtras | None = None
    ai_used: bool = False
    ai_error: str | None = None
    provider_id: str | None = None
    model: str | None = None
    warnings: list[str] = Field(default_factory=list)


class ImportStart(BaseModel):
    import_id: str
    job: JobView


class ImportSourceText(BaseModel):
    source_id: str
    name: str
    markdown: str
    truncated: bool = False


class ImportApply(BaseModel):
    import_id: str
    source_ids: list[str] = Field(default_factory=list)      # 참고 자료로 남길 것(reusable만)
    schedule_memos: bool = True                              # 지난 행사 업무 메모(빈 메모 칸에만)
    schedule_offsets: bool = False                           # 업무 날짜 간격도(새 행사일 + offset_days)
    inputs_modules: list[str] = Field(default_factory=list)  # 허용 키 inputs를 넣을 모듈(이미 inputs가 있으면 건너뜀)


class ReferenceDoc(BaseModel):
    id: str                                   # 'r_' + 임의 12자
    name: str
    doc_guess: ImportDocGuess | None = None
    chars: int = 0
    added_at: datetime
    use_in_drafts: bool = True
    origin: Literal["import", "prior_event"] = "import"


class ReferenceIndex(BaseModel):
    items: list[ReferenceDoc] = Field(default_factory=list)


class ImportApplyResult(BaseModel):
    references: list[ReferenceDoc] = Field(default_factory=list)
    schedule_memos: int = 0
    schedule_dates: int = 0
    inputs_saved: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# AI 구조화 출력(3-2, strict). 모든 키 required, 모르면 null. 값은 전부 문자열로 받고 코드(importer.merge)가 바꾼다
_IMPORT_FIELD: dict = {   # 한 칸
    "type": "object", "additionalProperties": False,
    "properties": {
        "value": {"type": ["string", "null"]},
        "source": {"type": ["string", "null"], "description": "자료 번호(s1 등)"},
        "evidence": {"type": "string", "description": "자료에서 그대로 옮긴 근거, 120자 이내. 없으면 빈 글"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["value", "source", "evidence", "confidence"],
}
AI_IMPORT_FIELDS = ("title", "kind", "purpose", "summary", "date", "start_time", "end_date", "end_time",
                    "venue.name", "venue.kind", "venue.map_url", "audience.description", "audience.capacity",
                    "audience.external", "organizer.department", "organizer.co_hosts", "notes")
_IMPORT_PROGRAM_KEYS = ("start", "end", "title", "owner", "section", "note", "affiliation", "topic",
                        "source", "evidence")
EVENT_IMPORT_SCHEMA: dict = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "fields": {"type": "object", "additionalProperties": False,
                   "properties": {k: _IMPORT_FIELD for k in AI_IMPORT_FIELDS},
                   "required": list(AI_IMPORT_FIELDS)},
        "program": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {k: {"type": "string"} for k in _IMPORT_PROGRAM_KEYS}
            | {"confidence": {"type": "string", "enum": ["high", "medium", "low"]}},
            "required": [*_IMPORT_PROGRAM_KEYS, "confidence"]}},
        "budget_source": _IMPORT_FIELD,
        # 코드가 뽑은 예산 행(번호 1부터)의 비목 이름만 정리한다. 금액은 건드리지 않는다
        "budget_categories": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"row": {"type": "integer"}, "category": {"type": "string"}},
            "required": ["row", "category"]}},
        # 코드가 표에서 못 뽑은 예산(글·그림 속)만. 금액은 원 단위 정수
        "budget_extra": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"category": {"type": "string"}, "name": {"type": "string"},
                           "unit_price": {"type": ["integer", "null"]}, "quantity": {"type": ["integer", "null"]},
                           "unit": {"type": "string"}, "basis": {"type": "string"}, "note": {"type": "string"},
                           "source": {"type": "string"}, "evidence": {"type": "string"},
                           "confidence": {"type": "string", "enum": ["high", "medium", "low"]}},
            "required": ["category", "name", "unit_price", "quantity", "unit", "basis", "note",
                         "source", "evidence", "confidence"]}},
        "doc_types": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"source": {"type": "string"},
                           "doc_type": {"type": "string", "enum": ["plan", "budget", "coop_letter", "venue", "scenario",
                                                                    "press", "notice", "report", "other"]}},
            "required": ["source", "doc_type"]}},
        "needs_decision": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"field": {"type": "string"}, "message": {"type": "string"}},
            "required": ["field", "message"]}},
    },
    "required": ["fields", "program", "budget_source", "budget_categories", "budget_extra", "doc_types",
                 "needs_decision"],
}
