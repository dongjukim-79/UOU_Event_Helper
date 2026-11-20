"""모듈 선언 형식. 화면·일정표·모델 라우터가 모두 이 선언을 읽는다."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.contracts import Attendee, CheckOptions

# 3단계: 'message'(참석자 안내 문안, docs/stage3-design.md 3-5) — 2단계 문서 기계를 그대로 쓴다
DocKind = Literal["report", "official", "press", "scenario", "table", "message"]
# 모듈 화면 종류(7-3). doc = 2단계 문서 화면, roster = 명단, print = 인쇄(명패·서명부), seating, parking,
# promo = 4단계 홍보물 화면(포스터·현수막·표시판·슬라이드를 탭으로 나눠 씀, docs/stage4-design.md 7-3)
# attendee = 5단계 참석자 페이지 화면(모집·전자서명·만족도를 :module로 고름, docs/stage5-design.md 7-3)
# accounting = 6단계 회계 화면(영수증 인식, docs/stage6-design.md 7-3)
# retro = 7단계 회고 화면(사실 카드·사람 항목·제안함, docs/stage7-design.md 6-3)
ModuleScreen = Literal["doc", "roster", "print", "seating", "parking", "promo", "attendee", "accounting", "retro"]
# 7단계(docs/stage7-design.md 6-1, 질문 34): app = 행사와 무관한 앱 전역 모듈(기능 요청·요청함). 행사 화면 모듈 목록·
# 일정에서 빠지고 상단 메뉴로 연다. 작업은 '@global'
ModuleScope = Literal["event", "app"]


class ScheduleTask(BaseModel):
    key: str                      # 행사 안에서 유일한 업무 키
    title: str
    offset_days: int              # 행사 시작일 기준 (음수 = 이전)
    module: str | None = None     # 연결 모듈 id (사람 업무면 None)
    depends_on: list[str] = Field(default_factory=list)  # 선행 업무 key — 알림만, 막지 않음
    human_only: bool = False      # 앱이 할 일이 없는 업무 (내부결재 상신 등)
    kinds: list[str] | None = None  # 특정 행사 종류에만 (None이면 전부)
    note: str = ""
    # 3단계: '진행 중' 올리기에 함께 보는 모듈(docs/stage3-design.md 8장). module 또는 이 목록의 모듈 중
    # 하나라도 산출물을 만들면 '진행 중'이 된다. 예: D-3 출력 업무 = 명패 + 서명부·자리배치
    related_modules: list[str] = Field(default_factory=list)

    def touches(self, module_id: str) -> bool:
        """이 업무가 그 모듈과 이어졌는지(연결 모듈 또는 함께 보는 모듈)."""
        return self.module == module_id or module_id in self.related_modules


class ModuleManifest(BaseModel):
    id: str
    name: str
    stage: int                                      # 릴리스 단계 (1~7)
    description: str = ""
    requires: list[str] = Field(default_factory=list)          # event 필드 경로 — 없으면 생성 불가
    uses: list[str] = Field(default_factory=list)              # event 필드 경로 — 바뀌면 '기본정보 바뀜'
    reads_artifacts: list[str] = Field(default_factory=list)   # 다른 모듈 id — 있으면 씀
    external_model_allowed: bool = True
    handles_personal_data: bool = False
    uses_llm: bool = False
    schedule: list[ScheduleTask] = Field(default_factory=list)
    # ---- 2단계: 문서 생성 선언 (docs/stage2-design.md 7-1). 모두 기본값 ----
    doc_kind: DocKind | None = None                 # 문서 꼴. None이면 글 문서가 아님
    review_rewrite: bool = False                    # AI 검토·재작성 단계(plan·coop_letter·press만)
    # inputs.json만 읽는 다른 모듈(현재본 document.md는 읽지 않음). reads_artifacts와 달리
    # artifact_hashes(바뀜 판정)·작업 depends_on(선행 대기) 대상이 아니다. 예: 협조 공문 → 장소 확보의 장비 요청
    reads_inputs: list[str] = Field(default_factory=list)
    check: CheckOptions | None = None               # 본문 사실 대조·서식 검사 설정. None이면 검사 기본값
    # 부속 산출물·구획별 검사 설정. 키: 'approval_body'(계획서의 내부결재 기안 본문),
    # 'letter'(장소 확보의 협조 공문 초안 구획). 없는 키는 check를 쓴다
    sub_checks: dict[str, CheckOptions] = Field(default_factory=dict)
    temperature: float | None = Field(default=None, ge=0)           # 초안 온도. None이면 공급자 기본
    review_temperature: float | None = Field(default=None, ge=0)    # 검토 온도(review_rewrite일 때)
    rewrite_temperature: float | None = Field(default=None, ge=0)   # 재작성 온도. None이면 초안 온도
    max_tokens: int | None = Field(default=None, gt=0)              # None이면 GenRequest 기본
    timeout_s: float | None = Field(default=None, gt=0)             # 요청 단위 시간 제한 → GenRequest.timeout_s
    # 근거 날짜 공급 함수(fact_dates)는 선언 데이터와 섞지 않게 registry.FACT_DATES 표에 둔다.
    # ---- 3단계: 명단에서 나오는 것 (docs/stage3-design.md 7-1). 모두 기본값 ----
    screen: ModuleScreen | None = None              # 화면 종류. None이고 doc_kind가 있으면 'doc'으로 채운다
    # 이 모듈이 읽는 명단 필드(Attendee 필드 이름). meta.field_hashes['@roster']에 이 필드만 모아
    # 행사별 비밀값을 섞은 해시를 적는다(2-6). 비면 명단 바뀜을 보지 않는다
    roster_fields: list[str] = Field(default_factory=list)
    # ---- 6단계: 공급자 경계 (docs/stage6-design.md 1-4·2-6, 질문 24). 모두 기본값 ----
    # 이미지 부분(llm.base.ImagePart)이 든 요청을 외부 공급자로 보내도 되는가. False면 라우터가 작업 시작 전 거부(S9)
    external_images_allowed: bool = False
    # 글 요청도 온프레미스 공급자만(receipts — 영수증 글의 대표자·주소는 가림이 못 찾는다, S9)
    onprem_only: bool = False
    # ---- 7단계 (docs/stage7-design.md 6-1, 기본값) ----
    scope: ModuleScope = "event"

    @model_validator(mode="after")
    def _defaults_3(self) -> "ModuleManifest":
        if self.screen is None and self.doc_kind is not None:
            self.screen = "doc"
        if self.onprem_only and self.external_model_allowed and self.external_images_allowed:
            raise ValueError("onprem_only 모듈은 외부 이미지 전송을 허용할 수 없습니다")
        if self.scope == "app" and self.schedule:
            raise ValueError("앱 전역(scope='app') 모듈에는 행사 일정 업무를 둘 수 없습니다")
        unknown = [f for f in self.roster_fields if f not in Attendee.model_fields]
        if unknown:
            raise ValueError(f"roster_fields에 명단(Attendee)에 없는 필드가 있습니다: {unknown}")
        return self

    @property
    def implemented(self) -> bool:
        from app.modules.registry import is_enabled
        return is_enabled(self)
