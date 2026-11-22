// 백엔드 계약(app/contracts.py, app/events/schema.py, app/llm/base.py)을 옮긴 타입과 fetch 래퍼.
// 날짜는 'YYYY-MM-DD', 일시는 시간대가 붙은 ISO 문자열로 주고받는다.

// ---- 행사 (events/schema.py) -------------------------------------------------

export const EVENT_KINDS = ['세미나', '특강', '공유회', '경진대회', '설명회', '워크숍', '기타'] as const
export type EventKind = (typeof EVENT_KINDS)[number]

export const VENUE_KINDS = ['강의실', '회의실', '강당', '해송홀', '학생회관', '체육관', '외부', '기타'] as const
export type VenueKind = (typeof VENUE_KINDS)[number]

export interface Venue {
  name: string
  kind: VenueKind
  map_url: string | null
}

export interface Audience {
  description: string
  capacity: number | null
  external: boolean
}

export interface Organizer {
  department: string
  co_hosts: string[]
}

// 스키마 2 필드(section·note·affiliation·topic, category·basis)는 옛 응답·새 행에 없을 수 있어 선택으로 둔다.
// 서버가 빈 문자열로 채운다. 화면에 없는 필드도 저장 때 그대로 넘긴다(EventFormPage).
export interface ProgramItem {
  start: string
  end: string | null
  title: string
  owner: string
  section?: string // 1부/2부·휴식 구획
  note?: string // 비고·큐: 준비물·음향·화면
  affiliation?: string // 발표 행의 소속
  topic?: string // 발표 행의 주제
}

export interface BudgetItem {
  name: string
  unit_price: number
  quantity: number
  unit: string
  note: string
  category?: string // 비목 — 있으면 예산표에 비목별 소계
  basis?: string // 산출근거 보충
}

export interface Budget {
  source: string
  items: BudgetItem[]
}

export interface EventInput {
  title: string
  kind: EventKind
  purpose: string
  summary: string
  starts_at: string
  ends_at: string | null
  venue: Venue
  audience: Audience
  organizer: Organizer
  program: ProgramItem[]
  budget: Budget
  // 새 행사에서 빼고 보내면 서버가 설정의 기본 묶음(default_bundle)을 넣는다
  template_bundle?: string
  modules: string[]
  notes: string
}

export interface Event extends EventInput {
  template_bundle: string
  schema_version: number
  id: string
  revision: number
  created_at: string
  updated_at: string
}

// ---- 공급자 (llm/base.py) ---------------------------------------------------

// 순서 = 화면에 보이는 순서. 구독 CLI 셋은 대등한 선택지(클로드가 기본, 자동 넘김 없음, D1),
// API 넷은 '고급·옵션'(D2). openai_compat는 OpenAI 호환 API 주소일 뿐 특정 서버를 뜻하지 않는다.
export const CLI_PROVIDER_KINDS = ['cli_claude', 'cli_codex', 'cli_gemini'] as const
export const API_PROVIDER_KINDS = ['api_anthropic', 'api_openai', 'api_gemini', 'openai_compat'] as const
export const PROVIDER_KINDS = [...CLI_PROVIDER_KINDS, ...API_PROVIDER_KINDS] as const
export type ProviderKind = (typeof PROVIDER_KINDS)[number]

export const PROVIDER_KIND_LABELS: Record<ProviderKind, string> = {
  cli_claude: '클로드 (기본 · 구독 계정)',
  cli_codex: '코덱스 (구독 계정)',
  cli_gemini: '제미나이 (구독 계정)',
  api_anthropic: 'Anthropic API 키',
  api_openai: 'OpenAI API 키',
  api_gemini: 'Gemini API 키',
  openai_compat: 'OpenAI 호환 API 주소',
}

export function isCliKind(kind: ProviderKind): boolean {
  return (CLI_PROVIDER_KINDS as readonly string[]).includes(kind)
}

// 기본 제한 시간(app/llm/base.py, D8) — CLI 300초, API 180초
export const DEFAULT_TIMEOUT_CLI_S = 300
export const DEFAULT_TIMEOUT_API_S = 180
export function defaultTimeoutFor(kind: ProviderKind): number {
  return isCliKind(kind) ? DEFAULT_TIMEOUT_CLI_S : DEFAULT_TIMEOUT_API_S
}

export interface ProviderConfig {
  id: string
  name: string
  kind: ProviderKind
  base_url: string | null
  model: string | null
  options: Record<string, unknown>
  concurrency: number
  timeout_s: number
}

/** [연결 시험]·처음 실행 점검 결과(app/llm/base.py ProviderStatus, D7). 앞 단계가 실패하면 뒤 칸은 null. */
export interface ProviderStatus {
  ok: boolean
  detail: string
  model: string | null
  elapsed_s: number | null
  kind?: string | null
  installed?: boolean | null // CLI 실행 파일이 있는가
  version?: string | null // CLI --version 첫 줄
  logged_in?: boolean | null // 짧은 실제 호출이 성공했는가(false = 로그인·인증 문제)
  guide?: string[] // 실패 때 설치·로그인 방법(한 줄씩)
  alternatives?: string[] // 실패 때 다른 CLI·API 선택지
}

/** 모델 선택칸의 선택지(app/llm/models.py). '기본(권장)'(값 비움)은 화면이 맨 위에 붙인다. */
export interface ModelOption {
  id: string
  label: string
  hint: string
}
export interface ModelList {
  kind: string
  models: ModelOption[]
  source: 'cli' | 'builtin' | 'api' | 'none'
  note: string
}

/** 위쪽 막대 AI 상태 칩(GET /api/ai/status) — 설정·마지막 연결 시험 기록·진행 중 작업 수만 본다. */
export interface AiStatus {
  state: 'ready' | 'check'
  detail: string
  provider_id: string | null
  provider_name: string | null
  last_check_at: string | null
  active_jobs: number
}

// ---- 설정 (contracts.py) ----------------------------------------------------

export interface Profile {
  name: string
  department: string
  phone: string
  email: string
}

export interface EngineSettings {
  parking_engine_path: string | null // 옛 칸 — 서버가 읽을 때 parking_engine_dir로 옮기고 비운다
  // 3단계 — 설정 > 주차(7-3 9). 화면은 ...draft로 보내 모르는 값도 지킨다
  parking_engine_dir?: string | null // Parking 루트(<dir>/automation/nicepark.js)
  parking_base_url?: string
  parking_headless?: boolean
}

export interface Settings {
  schema_version?: number // 설정 판(contracts.SETTINGS_SCHEMA_VERSION). 화면은 ...draft로 그대로 돌려보낸다
  events_root: string | null
  profile: Profile
  providers: ProviderConfig[]
  default_provider: string | null
  module_providers: Record<string, string>
  engines: EngineSettings
  holidays_extra: string[]
  brand_font_dir?: string | null
  // 2단계 — 화면이 ...draft로 보내므로 모르는 값도 PUT 때 사라지지 않는다
  default_bundle?: string
  exporter?: ExporterSettings
  // 4단계 — 홍보물 설정(stage4-design 7-1). 화면은 ...draft로 보내 모르는 값도 지킨다
  promo?: PromoSettings
  // 5단계 — 참석자 페이지 설정(stage5-design 7-1). 관리 열쇠는 여기 없다(보안 저장소)
  attendee_pages?: AttendeePageSettings
  // 6단계 — 회계 설정(stage6-design 7-1). 영수증 검사에 쓰는 값만
  accounting?: AccountingSettings
  // 7단계 — 기능 요청 연결·미리 써 보기 모듈·지난 회고 공유 폴더(stage7-design 6-5·9-4). 제출 토큰·관리 열쇠는 보안 저장소
  feature_requests?: FeatureRequestSettings
  preview_modules?: string[]
  retro_library_paths?: string[]
}

/** 7단계 기능 요청 설정(contracts.FeatureRequestSettings). 비밀값 없음. */
export interface FeatureRequestSettings {
  inbox_url: string | null // 동료 PC — '요청 받는 곳 코드'에서
  label: string | null
  show_admin: boolean // 관리자 PC — 화면 묶음일 뿐 권한 경계가 아니다
  inbox_admin_url: string | null
  issue_repo: string | null
}

/** 6단계 회계 설정(contracts.AccountingSettings). 비밀값 없음. */
export interface AccountingSettings {
  org_biz_nos: string[] // 기관 사업자번호(숫자 10자리)
  receipt_window: [number, number] // 영수증 거래일 창(행사일 기준 일)
}

export interface AckRecord {
  dept: string // 확인해 준 부서(사람 이름 없음)
  on: string
  note: string
}

export type FundingKind = '교비' | '국가R&D' | '사업단' | '기타'

export interface EvidenceAck {
  funding_kind: FundingKind
  ack: AckRecord
}

/** 5단계 참석자 페이지 설정(contracts.AttendeePageSettings). 비밀값 없음. */
export interface AttendeePageSettings {
  webapp_url: string | null // …/exec
  account_kind: 'dept' | 'personal' | 'workspace' | null
  google_contact: string // 국외 보관 고지 '이전받는 자 연락처'
  privacy_ack: AckRecord | null
  esign_evidence_acks: EvidenceAck[]
  rate_per_min: number // 1~600, 웹 앱 설정으로 보냄(분당 제출 상한)
  purge_trigger: boolean // 시간 기반 트리거로 삭제 기한 지키기(질문 9)
}

/** 옛 서버(5단계 전) 설정에는 attendee_pages가 없다 — 화면에서 고칠 때만 이 기본값(contracts 기본값)으로 채운다. */
export const DEFAULT_ATTENDEE_PAGE_SETTINGS: AttendeePageSettings = {
  webapp_url: null,
  account_kind: null,
  google_contact: '',
  privacy_ack: null,
  esign_evidence_acks: [],
  rate_per_min: 60,
  purge_trigger: true,
}

/**
 * 4단계 홍보물 설정(contracts.PromoSettings). 화면에서 고치는 것은 vendor_font·post_approval뿐이고
 * 나머지(판형별 덮어쓰기 표 등)는 settings.json에서 고친다 — 화면은 받은 값을 그대로 돌려보낸다.
 */
export interface PromoSettings {
  png_max_pixels: number
  variant_keep: number // 행사·모듈당 보관 시안 수
  max_tokens: number
  min_pt: Record<string, number> // 판형 id 또는 'banner'·'xbanner' → 글자 하한 덮어쓰기
  qr_min: Record<string, number>
  safe_mm: Record<string, number>
  qr_min_module_px: number
  fit_floor: number
  // 앱 밖으로 나가는 파일의 글꼴(질문 10 확정 (b)). brand = 윤고딕(파일이 없으면 앱 동봉 Pretendard)
  vendor_font: PromoVendorFont
  post_approval: string // 교내 게시 승인처(비면 지시서에 [확인 필요])
}

export const PROMO_VENDOR_FONTS = ['brand', 'pretendard'] as const
export type PromoVendorFont = (typeof PROMO_VENDOR_FONTS)[number]
export const PROMO_VENDOR_FONT_LABELS: Record<PromoVendorFont, string> = {
  brand: '학교 서체(윤고딕) — 파일이 없으면 Pretendard',
  pretendard: 'Pretendard(업체·배포 파일은 늘 Pretendard)',
}

export interface ExporterSettings {
  node_path: string | null
  font_dirs: string[]
}

export interface SettingsView {
  settings: Settings
  secrets_present: Record<string, boolean>
  needs_setup: boolean
}

// ---- 일정 ------------------------------------------------------------------

export const TASK_STATUSES = ['예정', '진행 중', '완료', '건너뜀'] as const
export type TaskStatus = (typeof TASK_STATUSES)[number]

export interface PlannedTask {
  key: string
  title: string
  offset_days: number
  due: string
  nominal: string
  shifted: boolean
  manual: boolean
  status: TaskStatus
  module: string | null
  module_name: string | null
  human_only: boolean
  depends_on: string[]
  blocked_by: string[]
  overdue: boolean
  is_today: boolean
  memo: string
  custom: boolean
  // 6단계: 연결 모듈의 하위 상태('n/N 저장' 등)와 완료 후보(상태는 사람이 바꾼다)
  progress?: string | null
  done_hint?: boolean
  // 7단계: 끝낸 날(완료·건너뜀이 된 날)과 회고 오프셋 제안 적용값(stage7-design 1-3)
  done_on?: string | null
  offset_override?: number | null
  default_offset_days?: number | null
  // 행사를 만든 날보다 기한이 앞선 끝나지 않은 업무 — 기한 지남으로 세지 않고 '만들기 전에 지난 업무'로 묶는다
  before_created?: boolean
}

export interface RemovedTask {
  key: string
  title: string
}

export interface ScheduleView {
  event_id: string
  today: string
  d_day: number
  tasks: PlannedTask[]
  focus: string[]
  removed: RemovedTask[]
  uncovered_years: number[]
  // 이 행사에서 고르지 않았거나 공개 전인 모듈의 업무(일정표에서 숨김, 적어 둔 상태는 남음)
  hidden?: RemovedTask[]
}

/** 지운 행사(행사 폴더 안 '지운 행사' 폴더로 옮긴 것). */
export interface TrashedEvent {
  folder: string
  title: string | null
  starts_at: string | null
}

export interface SchedulePatch {
  status?: TaskStatus | null
  manual_date?: string | null
  clear_manual_date?: boolean
  memo?: string | null
  removed?: boolean | null
  // 7단계(stage7-design 1-3): 끝낸 날 고치기(끝난 업무만), 오프셋 제안 [적용]·되돌리기
  done_on?: string | null
  offset_override?: number | null
  clear_offset_override?: boolean
}

// ---- 산출물·모듈·응답 ---------------------------------------------------------

// 바뀜 항목(docs/changes-design.md 2장) — 백엔드 app.changes가 종류·문구·처방을 완성해 낸다.
// 카드: components/changeLogic.cardText (항목 문구를 ' · '로 잇기, 처방 단추 없음). 모듈 화면 띠: components/ChangeBand
export type Remedy = 'refill' | 'regenerate' | 'reexport' | 'reprint' | 'republish'
export interface ChangeItem {
  kind: string
  text: string
  remedy: Remedy | null
}
export interface Changes {
  items: ChangeItem[]
  remedies: Remedy[]
  partial: Partial<Record<Remedy, string>>
  note: string | null
  people: Record<string, ('추가' | '빠짐' | '바뀜')[]>
}

export interface ArtifactView {
  module_id: string
  module_name: string
  created_at: string
  files: string[]
  changes: Changes // 바뀜 항목(app.changes.changes_all) — 카드는 cardText(changes)로 그대로 그린다
  // 2단계
  user_edited?: boolean
  has_newer_generation?: boolean
  finding_counts?: Record<string, number>
}

export interface EventSummary {
  id: string
  title: string
  kind: string
  starts_at: string
  d_day: number
  folder: string
  next_task: string | null
  /** 새 초안(현재본보다 새 생성본)이 있는 글 문서 이름 — 클로드 데스크톱 연결이 만든 초안 등. 행사 화면 카드에 '새 초안 있음'. */
  new_drafts?: string[]
}

/** 읽지 못해 목록에서 뺀 행사 폴더. needs_update면 더 새 앱이 저장한 행사다. */
export interface SkippedFolder {
  folder: string
  reason: string
  needs_update: boolean
}

export interface EventListView {
  events: EventSummary[]
  skipped: SkippedFolder[]
}

export interface EventDetail {
  event: Event
  derived: Record<string, unknown>
  folder: string
}

export interface ModuleView {
  id: string
  name: string
  stage: number
  description: string
  implemented: boolean
  handles_personal_data: boolean
  uses_llm: boolean
  provider_id: string | null
  // 3단계 — 프런트는 DOC_MODULES 하드코딩 대신 이 값으로 화면을 고른다(stage3-design 7-3 1·10)
  doc_kind?: string | null // 있으면 글 문서(2단계 문서 화면). 'message' = 안내 문안
  screen?: ModuleScreen | null // 없으면 화면 없음
  // 7단계 — 'app'이면 행사 화면 모듈 목록에서 빼고 상단 메뉴로 연다. preview = '미리 써 보기'로 열림(stage7-design 6-1·9-4)
  scope?: 'event' | 'app'
  preview?: boolean
  env_flag?: boolean // 환경변수(UOU_EVENT_HELPER_MODULES)로 열림 — 설정 체크로는 닫히지 않는다
}

/** ModuleView.screen 값. doc = 2단계 문서 화면. */
// promo = 4단계 홍보물, attendee = 5단계 참석자 페이지(모집·전자서명·만족도)
// accounting = 6단계 회계 화면(영수증 인식, :module로 고름, stage6-design 7-3)
export type ModuleScreen = 'doc' | 'roster' | 'print' | 'seating' | 'parking' | 'promo' | 'attendee' | 'accounting' | 'retro'

export interface ErrorBody {
  error: string
  code: string
}

// =============================================================================
// 2단계 — 글 문서 (contracts.py 2단계 계약, docs/api.py, pipeline/api.py, jobs/api.py,
// bundles/api.py·models.py, exporter/check.py, blocks/venue_rules.py)
// =============================================================================

// ---- 문서 모듈 -----------------------------------------------------------------

export const DOC_MODULES = ['budget_table', 'plan', 'venue', 'coop_letter', 'scenario', 'press'] as const
export type DocModuleId = (typeof DOC_MODULES)[number]

/** 화면 표시용 이름(서버 ModuleView.name이 있으면 그것을 우선한다). */
export const DOC_MODULE_LABELS: Record<DocModuleId, string> = {
  budget_table: '예산표',
  plan: '계획서',
  venue: '장소 확보',
  coop_letter: '협조 공문',
  scenario: '시나리오',
  press: '보도자료',
}

/** 'main' = document.md, 'approval_body' = 계획서·결과보고의 내부결재 기안 본문, 'summary' = 7단계 결과보고 1장 요약. */
export type DocPart = 'main' | 'approval_body' | 'summary'

// ---- 사실 대조·검토 -------------------------------------------------------------

export type FindingLevel = '오류' | '주의' | '정보' // 정보 = 4단계 홍보물(stage4-design 6장)
export type FindingKind =
  | '필수 사실 누락' | '요일' | '근거 없는 날짜' | '금액' | '표 합계' | '인원' | '남은 기호'
  | '날짜 표기' | '시각 표기' | '끝 표시'
  | '항목 기호' | '예산 계산' | '단가 한도' | '금액 한글' | '시각 순서' | '오전·오후' | '외국 문자'
  | '주최·주관' | '어림 인원' | '상투구' | '확인 필요' | '고정 블록' | '장소 기한' | '회신 기한'
  // 2단계 마무리 — 예전에는 위 종류를 빌려 썼다(저장된 옛 결과는 옛 이름 그대로 보인다)
  | '근거 없는 시각' | '시간 길이' | '내빈' | '기관명 겹침' | '항목 줄 길이' | '보도자료 금액'
  // 3단계(stage3-design 6장)
  | '명단 형식' | '중복 후보' | '동명이인' | '정원' | '명단 빈칸' | '동의' | '비정형 직위'
  | '명패 누락' | '글자 압축' | '글꼴 다름' | '증빙' | '좌석 미배정' | '좌석 중복' | '단상 인원'
  | '서열 배치' | '좌석 부족' | '차량번호 형식' | '엔진 판' | '현장 확인' | '문자 길이' | '끼움 칸'
  | '받는 사람 없음' | '명단 바뀜'
  // 4단계(stage4-design 6장)
  | '넘침' | '겹침' | '안전 여백' | '글자 크기' | '줄바꿈' | '슬롯' | '빈 공간' | '대비' | '토큰' | '바탕색'
  | '로고' | 'QR' | '외부 자원' | '애니메이션' | '금지 요소' | '글꼴 대체' | '화소' | '표식' | '교명' | '문의처'
  | '게시 기간' | '지시서 빈칸' | '지시서 일정' | '규격'
  // 5단계 참석자 페이지(stage5-design 6장)
  | '웹 앱' | '판' | '국외 보관' | '접수 기간' | '시험 제출' | '서명 대조' | '서명 형식' | '서명 재사용'
  | '응답 적음' | '응답 형식' | 'QR 토큰'
  // 행사 소개 글에 정보 칸 사실이 섞임(event-page-design 4-2)
  | '날짜 섞임' | '시각 섞임' | '장소 섞임' | '연락처 섞임' | '요일 섞임' | '금액 섞임' | '인원 섞임' | '행사명 섞임'
  // 6단계 회계(stage6-design 6장)
  | '쪼개기' | '카드 사용' | '영수증 필수값' | '사업자번호' | '공급받는자' | '영수증 합계' | '거래일' | '승인번호'
  | '영수증 중복' | '적격증빙' | '개인카드' | '지급용 영수증' | '영수증 파일'
  // 7단계 마무리(stage7-design 5장)
  | '표 숫자 재기재' | '시제' | '평가어' | '근거 없는 개선' | '근거 없는 성과' | '목적을 성과로' | '만족도 경고'
  | '필수 붙임' | '요약 쪽수' | '이름' | '근거와 다른 숫자' | '개인정보 형태' | '이슈 초안'

export interface Finding {
  level: FindingLevel
  kind: FindingKind
  message: string
  excerpt: string
  line: number | null // 1부터, 원고 줄 번호
}

export interface ReviewNote {
  severity: '고칠 것' | '제안'
  target: string
  comment: string
}

// ---- 생성본·내보내기 기록 ---------------------------------------------------------

export interface GenerationRecord {
  id: string // 'g_…' 생성본(AI 또는 코드), 'u_…' 보존한 사용자 수정본
  created_at: string
  // code = AI 없이 코드가 만든 생성본(행사 예산표). external = 바깥 Claude(데스크톱·Claude Code MCP 커넥터)가 쓴
  // 표식 원고에 앱이 블록을 끼우고 앱 공급자로 검토·재작성을 거친 생성본(docs/mcp-design.md 12장 4)
  kind: GenerationKind
  file: string
  sha256: string
  provider_id: string | null
  model: string | null
  temperature: number | null
  rewrite_rounds: number
  rejected_rewrite: boolean // 재작성본을 버린 생성(채택된 초안 기록에도 참)
  discarded_rewrite?: boolean // 이 기록 자체가 버린 재작성본(보관만)
  review: ReviewNote[]
  review_failed: boolean
  bundle_id: string | null
  bundle_sha256: string | null
  elapsed_s: number
  queue_wait_s: number
  llm_s: number
  // MCP 커넥터(기본값 — 옛 기록에는 없다). kind external이면 author 'external:claude-mcp', provider_id·model은 검토에 쓴 앱 공급자
  author?: string | null
  note?: string // 바깥 작성자가 남긴 한 줄 메모(submit_draft note)
}

export const GENERATION_KINDS = ['ai', 'code', 'user', 'external'] as const
export type GenerationKind = (typeof GENERATION_KINDS)[number]

export type ExportFormat = 'hwpx' | 'pdf' | 'txt' // txt = 전자결재 본문 평문
export type ExportRole = 'main' | 'attachment' | 'approval_body' | 'summary' // summary = 7단계 결과보고 1장 요약

export interface ExportRecord {
  format: ExportFormat
  role: ExportRole
  file: string // exports/ 안의 파일 이름 — docFileUrl()로 받는다
  from_sha256: string
  bundle_id: string
  bundle_sha256: string | null
  kordoc_version: string
  warnings: string[]
  at: string
  pages?: number | null // 7단계: 쪽 수(1장 요약 쪽수 경고)
}

// ---- MCP 커넥터 접근(설정 화면, app/api/mcp.py·app/mcp_access.py, docs/mcp-design.md 5-5·9장) ---------------

/** 커넥터 수준. off = 토큰 없음, read = 읽기만(기본), brief = + 작성 지침·저장 없는 검사, write = + 초안 저장(생성본으로만). */
export const MCP_LEVELS = ['off', 'read', 'brief', 'write'] as const
export type McpLevel = (typeof MCP_LEVELS)[number]

/** 등록 문구(화면에 보여 주고 복사만 한다 — 앱은 claude_desktop_config.json 등 사용자 설정 파일을 고치지 않는다). 비밀값 없음. */
export interface McpRegisterHint {
  command: string // 다리 실행 파일(같은 venv의 uou-event-helper-mcp)
  desktop_json: string // claude_desktop_config.json 파일 전체(파일이 없거나 비었을 때)
  desktop_entry: string // 이미 있는 mcpServers { } 안에 더할 "uou-event-helper" 한 항목
  desktop_config_path: string // 이 PC(OS)의 Claude 데스크톱 설정 파일 위치
  bridge_level: 'read' | 'draft' // 등록 문구의 다리 수준
  bridge_installed: boolean // 연결 다리(mcp 패키지·실행 파일)가 설치돼 있는가
  install_command: string // 연결 다리 설치 한 줄(이 PC의 절대 경로)
  platform: 'mac' | 'windows' | 'linux'
  claude_code: string // claude mcp add 한 줄
}

/** GET·PUT /api/mcp/access(브라우저 토큰 전용). 토큰 값은 내주지 않는다(다리는 session.json에서 읽는다). */
export interface McpAccessView {
  level: McpLevel
  enabled: boolean // MCP 토큰이 발급돼 있는가(off면 거짓)
  issued_at: string | null
  session_file: string | null // 다리가 읽는 session.json 위치
  levels: McpLevel[]
  external_modules: string[] // 바깥 초안을 받는 모듈(1차: coop_letter·plan)
  registration: McpRegisterHint
}

/** PUT /api/mcp/access 본문. 바꾸면 토큰을 새로 발급한다(옛 토큰은 바로 403). 같은 수준을 다시 보내면 재발급만. */
export interface McpAccessUpdate {
  level: McpLevel
}

// ---- 작업 ----------------------------------------------------------------------

export const JOB_STATES = [
  'blocked', 'queued', 'drafting', 'checking', 'reviewing', 'rewriting', 'exporting', 'done', 'failed', 'cancelled',
  'running', // 3단계: 주차 래퍼 실행 중(인쇄는 exporting)
] as const
export type JobState = (typeof JOB_STATES)[number]
export const TERMINAL_JOB_STATES: ReadonlySet<JobState> = new Set<JobState>(['done', 'failed', 'cancelled'])

export const JOB_STATE_LABELS: Record<JobState, string> = {
  blocked: '앞 문서를 기다리는 중',
  queued: '차례를 기다리는 중',
  drafting: '초안 쓰는 중',
  checking: '검사하는 중',
  reviewing: '검토하는 중',
  rewriting: '다시 쓰는 중',
  exporting: '내보내는 중',
  done: '끝',
  failed: '실패',
  cancelled: '취소됨',
  running: '실행 중',
}

/** JobView.kind — 화면에 보이는 작업 갈래(3단계). 옛 응답에 없으면 'doc'. */
// promo = 4단계 홍보물, attendee_page = 5단계 참석자 페이지 가져오기·주관식 요약
// 6단계: accounting = 영수증 인식(stage6-design 7-4)
export type JobKind = 'doc' | 'print' | 'parking' | 'parking_session' | 'promo' | 'attendee_page' | 'accounting'
  | 'retro' | 'feedback' // 7단계: 회고 AI 제안, 기능 요청 분석(@global)
  | 'event_import' // 새 행사 '자료에서 가져오기'(@import, docs/event-import-design.md)

export interface JobView {
  id: string
  event_id: string
  module_id: string // 문서 모듈 id 또는 'budget_suggest'
  state: JobState
  step: string // 화면 문구("검토 후 다시 쓰는 중 1/1")
  queue_position: number | null // queued일 때만
  server_waiting: number | null // OpenAI 호환 서버가 /health 대기 수를 줄 때만(drafting·reviewing·rewriting)
  depends_on: string[]
  provider_id: string | null
  started_at: string | null
  finished_at: string | null
  error: string | null // 선행 작업이 실패·취소되면 '선행 실패'
  generation_id: string | null
  // 3단계: doc·print·parking·parking_session. 주차 세션 작업은 event_id '@global'(행사별 목록에 안 나옴)
  kind?: JobKind
  // AI 작업 화면(CLI 진행 글) — AI를 부르는 작업만. 로컬 화면에만 오고 저장하지 않는다
  console?: JobConsole | null
}

/** JobView.console — 최근 200줄·약 3만 자. seq는 바뀔 때마다 오른다. */
export interface JobConsole {
  lines: string[]
  seq: number
}

export function isJobFinished(job: Pick<JobView, 'state'> | null | undefined): boolean {
  return !!job && TERMINAL_JOB_STATES.has(job.state)
}

/** 진행 표시 한 줄. step이 있으면 그것을 쓰고, 대기 순번·서버 대기를 덧붙인다. */
export function jobStatusText(job: JobView): string {
  // 끝난 작업의 step에는 마지막 단계('HWPX·PDF 만드는 중' 등)가 남아 있으므로 상태 이름을 쓴다.
  const terminal = TERMINAL_JOB_STATES.has(job.state)
  let text = (terminal ? JOB_STATE_LABELS[job.state] : job.step) || JOB_STATE_LABELS[job.state] || job.state
  if (job.state === 'queued' && job.queue_position != null) text += ` (앞에 ${job.queue_position}건)`
  if (job.server_waiting != null && job.server_waiting > 0) text += ` — 서버 대기 ${job.server_waiting}건`
  // 서버가 붙인 원문(' — 자세히: …', app/llm/cli.py DETAIL_SEP)은 한 줄 표시에서 뺀다 — 문서 화면은 접힌 '자세히'로 따로 보인다
  if (job.state === 'failed' && job.error) text += `: ${job.error.split(' — 자세히: ')[0].trim()}`
  return text
}

/** 행사 종류별 기본 문서 구성(GET /api/modules/kind-defaults). */
export interface KindDefaults {
  base: string[]
  kinds: Record<string, string[]>
}

/**
 * 상태 배지(끝남·실패·취소됨·진행) 옆에 붙이는 글. 끝난 작업은 배지가 이미 상태를 말하므로
 * 상태 이름('끝'·'실패'·'취소됨')을 다시 쓰지 않는다 — 실패면 까닭만, 끝남·취소됨이면 빈 글자.
 */
export function jobBadgeText(job: JobView): string {
  if (job.state === 'failed') return (job.error ?? '').split(' — 자세히: ')[0].trim()
  if (job.state === 'done' || job.state === 'cancelled') {
    const t = jobStatusText(job)
    return t === JOB_STATE_LABELS[job.state] ? '' : t
  }
  return jobStatusText(job)
}

// ---- 문서 ----------------------------------------------------------------------

export interface DocView {
  module_id: string
  markdown: string
  sha256: string // 저장할 때 base_sha256으로 돌려준다
  user_edited: boolean
  has_newer_generation: boolean
  findings: Finding[]
  review: ReviewNote[]
  generations: GenerationRecord[]
  exports: ExportRecord[]
  changes: Changes // 바뀜 항목(part별) — 띠(ChangeBand)가 그대로 그린다
  missing_requires: string[]
  inputs: Record<string, unknown> // 모듈별 *Inputs (아래 타입으로 좁혀 쓴다)
  running_job: JobView | null
  // 장소 사용 신청 기한 주의(오늘 날짜 기준, 저장값 아님). 백엔드는 장소 확보(venue) 문서에만
  // Finding({level:'주의', kind:'장소 기한', message})을 싣고 그 밖에는 null. 문자열도 받는다(venueDeadlineText).
  venue_deadline_notice?: string | VenueDeadlineNotice | null
  // 화면 편집기(rhwp)에서 고친 편집본(HWPX, 결정 42). 있으면 findings는 편집본을 다시 읽은 글을 검사한 결과
  edited?: EditedDoc | null
}

/** 편집본(HWPX) 상태. markdown은 편집본을 다시 읽은 글(검사 위치 찾기·[읽은 글 보기]용). */
export interface EditedDoc {
  sha256: string
  from_md_sha256: string | null
  saved_at: string
  draft_changed: boolean // 편집을 시작한 뒤 AI 초안이 바뀜(새로 만들기·채택·표 다시 채우기)
  markdown: string
}

/** 편집기에 띄울 HWPX. source: 'edited'(편집본) | 'draft'(초안에서 만든 것). sha: 편집본 해시 또는 초안 해시 */
export interface EditorFile {
  data: ArrayBuffer
  source: 'edited' | 'draft'
  sha: string
  fromMdSha: string | null
}

/** 문서가 지금 어느 판인지(내보낸 파일이 지금 것과 같은지 견줄 때). 편집본이 있으면 편집본 해시. */
export function currentDocSha(doc: Pick<DocView, 'sha256' | 'edited'>): string {
  return doc.edited?.sha256 || doc.sha256
}

export interface VenueDeadlineNotice {
  message: string
  deadline?: string | null // 'YYYY-MM-DD'
  days_left?: number | null // 남은 날(지났으면 음수)
  level?: string // '주의' | '오류' 등
}

/** 장소 기한 주의 문구. 없으면 null. */
export function venueDeadlineText(doc: Pick<DocView, 'venue_deadline_notice'>): string | null {
  const n = doc.venue_deadline_notice
  if (!n) return null
  if (typeof n === 'string') return n.trim() || null
  return n.message?.trim() || null
}

export interface DocSave {
  markdown: string
  base_sha256: string
}

export interface GenerationText {
  id: string
  part: DocPart
  markdown: string
  sha256: string
}

export interface PrivateNames {
  guests: Record<string, string> // 〔내빈:no〕 → 이름 (JSON 키는 문자열)
  mc: string
  mask: string[] // 행사별 이름 사전(옛 파일과 맞추려고 칸 이름은 그대로)
}

// ---- 문서별 입력 (outputs/<모듈>/inputs.json) ----------------------------------------

export interface Attachment {
  name: string
  count: number
}

export interface CoopRequest {
  department: string
  request: string
  due: string | null
  reply_method: string
}

export interface Award {
  name: string
  teams: number
  prize: number
}

export type PlanExtraSection = '배경·목적' | '고려사항' | '기대효과'

export interface PlanInputs {
  attachments: Attachment[]
  extra_sections: PlanExtraSection[]
  awards: Award[]
  operation_period: string
  main_content: string
}

export interface BudgetInputs {
  funding_detail: string
}

export interface CoopLetterInputs {
  approval_ref: string
  recipients: string[]
  requests: CoopRequest[]
  reply_due: string | null
  reply_method: string
  attachments: Attachment[]
}

export type ApplicantRole = '전임교원' | '비전임교원' | '직원' | '학생'

export interface VenueInputs {
  facility: string | null
  applicant_role: ApplicantRole
  external_org_user: boolean
  setup_from: string | null // HH:MM
  teardown_to: string | null
  equipment: CoopRequest[]
}

export interface Guest {
  no: number // 〔내빈:no〕
  affiliation: string
  position: string
  group: string
  rank: number
  role: '없음' | '인사말씀' | '축사'
}

export interface McInfo {
  affiliation: string
  position: string
}

export interface ScenarioInputs {
  national_ceremony: '없음' | '약식' | '정식'
  mc: McInfo
  guests: Guest[]
}

export interface PressResult {
  text: string
}

export interface PressInputs {
  mode: '사전' | '사후'
  release_date: string | null
  actual_attendance: number | null
  results: PressResult[]
}

export interface DocInputsMap {
  plan: PlanInputs
  budget_table: BudgetInputs
  coop_letter: CoopLetterInputs
  venue: VenueInputs
  scenario: ScenarioInputs
  press: PressInputs
}

// ---- 생성·다시 채우기 (pipeline/api.py) ---------------------------------------

export interface GenerateRequest {
  extra_instruction?: string // 이번 요청에만 덧붙임
  rewrite_rounds?: number | null // null·생략이면 공급자 설정(기본 1), 0~3
  replace_current?: boolean // 사용자가 고친 현재본도 바꾼다(고친 판은 사용자판으로 보존)
  part?: 'main' | 'summary' | null // 7단계 결과보고: 그 part만 다시 만들기(null = 켜진 AI part 차례로)
}

export interface RefillRequest {
  base_sha256?: string | null
  confirm?: boolean // 사용자가 블록 안을 고쳤어도 덮어쓴다
  // 7단계: 다시 채울 part — 'main'(기본, 기안 본문 함께), 결과보고 'summary'(1장 요약), 'approval_body'(기안 본문만)
  part?: DocPart
}

export interface RefillView {
  saved: boolean
  replaced: string[]
  needs_confirm: string[] // confirm=true로 다시 보내야 바뀌는 블록 key, 기안 본문이면 'approval_body'
  orphaned: string[]
  not_in_document: string[]
  regenerated?: boolean // 고치지 않은 예산표를 새 생성본(kind 'code')으로 다시 만듦
  parts_saved?: string[] // main 밖에서 바꿔 저장한 part('approval_body')
  cleared_fields?: string[] // 바뀜을 끈 필드 경로('기본정보') + '@inputs'·'@inputs:<모듈>'(문서별 입력)
  cleared_artifacts?: string[] // 7단계: '산출물 바뀜'을 끈 산출물 id('@roster' 포함)
  doc: DocView
}

export interface ExportRequest {
  formats?: Array<'hwpx' | 'pdf'> // 기본 둘 다
  bundle_id?: string | null // 생략이면 행사의 template_bundle
  // 7단계(결과보고 S5): 확인 창에서 사람이 확인한 항목. 'identifiable_photos' = 얼굴이 식별되는 사진이 든 내보내기
  confirmed?: ExportConfirm[]
}

export type ExportConfirm = 'identifiable_photos'

export interface GenerateAllRequest {
  modules?: DocModuleId[] | null // 생략이면 6종 모두
  extra_instruction?: string
}

export interface GenerateAllView {
  jobs: JobView[]
  skipped: Record<string, string> // 모듈 id → 건너뛴 이유
}

export interface SuggestRequest {
  extra_instruction?: string
}

export interface BudgetSuggestion {
  items: BudgetItem[]
  rationale: string
}

export interface TrialView {
  job: JobView
  module_id: string
  markdown: string
  exports: ExportRecord[]
  export_error: string | null
}

// ---- 양식 묶음 (contracts.py + bundles/models.py) -----------------------------------

export interface VenueRule {
  facility: string
  manager_dept: string
  lead_days: number | null
  method: string
  via: string
}

export interface CoopPreset {
  department: string
  request: string
}

export interface BundleOptions {
  numbering: string[]
  bullets_allowed: string[]
  overview_style: 'table' | 'lines'
  total_row: 'top' | 'bottom' | 'keep'
  money_hangul: Record<string, boolean>
  require_end_mark: Record<string, boolean>
  end_after_table: boolean
  banned_phrases: string[]
  unit_limits: Record<string, number>
  venue_rules_extra: VenueRule[]
  coop_presets: Record<string, CoopPreset[]>
  font_fallback: string
}

export interface OfficialHead {
  org: string
  to_default: string
}

export interface TemplateBundle {
  id: string
  name: string
  builtin: boolean
  org_label: string
  dept_label: string
  funding_label: string
  kordoc_version: string
  kinds: string[]
  options: BundleOptions
  created_at: string
  updated_at: string
}

export interface BundleView {
  id: string
  name: string
  builtin: boolean
  kinds: string[]
  guidance: string[]
  skeleton_overrides: string[]
  missing_roles: Record<string, string[]>
  has_official: boolean
  sha256: string
}

export interface BundleDetail {
  bundle: TemplateBundle
  official: OfficialHead | null
  view: BundleView
}

export interface BundleCreate {
  name: string
  from?: string | null // 복제할 묶음 id
}

/** 보낸 필드만 바뀐다. */
export interface BundleUpdate {
  name?: string
  org_label?: string
  dept_label?: string
  funding_label?: string
  options?: BundleOptions
  official?: OfficialHead
  clear_official?: boolean
}

export interface TextBody {
  text: string
}

export interface SkeletonView {
  module_id: string
  text: string
  default: string
  overridden: boolean
  locked_reason: string | null
}

export interface KindUploadResult {
  view: BundleView
  module_id: string
  missing_roles: string[]
  warnings: string[]
  dropped_files: string[]
  removed_elements: Record<string, number>
}

export interface BundleImportResult {
  view: BundleView
  warnings: string[]
}

// ---- 내보내기 점검·장소 규칙 ---------------------------------------------------------

export interface ToolStatus {
  ok: boolean
  version: string | null
  detail: string
}

export interface ExporterCheck {
  ok: boolean
  hwpx_ok: boolean
  pdf_ok: boolean
  node: ToolStatus
  kordoc: ToolStatus
  kordoc_expected: string
  playwright: ToolStatus
  chromium: ToolStatus
  messages: string[]
}

export interface VenueRuleRow {
  key: string
  name: string
  lead_label: string
  external: string
  via: Record<string, string> // 신분 → 경유('없음')
  submit_to: string
  basis: string
  notes: Record<string, string>
}

// =============================================================================
// 3단계 — 명단에서 나오는 것 (contracts.py 3단계 계약, roster/api.py, printing/api.py,
// seating/api.py·layouts.py, parking/api.py, notice/api.py·models.py, privacy/api.py)
// 명단 값이 오가는 응답은 화면에만 쓰고 localStorage·주소(URL)에 남기지 않는다.
// =============================================================================

// ---- 명단 (private/roster/roster.json) -----------------------------------------------

export const ATTENDEE_CATEGORIES = ['내빈', '발표자', '참석자', '스태프'] as const
export type AttendeeCategory = (typeof ATTENDEE_CATEGORIES)[number]
export const ATTENDANCES = ['미정', '참석', '불참'] as const
export type Attendance = (typeof ATTENDANCES)[number]
export const CONSENTS = ['동의', '미동의', '모름'] as const
export type Consent = (typeof CONSENTS)[number]
export const CONSENT_PURPOSES = ['수집', '연락', '주차업체'] as const
export type ConsentPurpose = (typeof CONSENT_PURPOSES)[number]
export const INTRO_GROUPS = ['외부', '본교', '발표자', '없음'] as const
export type IntroGroup = (typeof INTRO_GROUPS)[number]
export const PLATE_TEXTS = ['성명+직위', '직위', '성명'] as const
export type PlateText = (typeof PLATE_TEXTS)[number]

export interface Attendee {
  id: string // 'a_' + 임의 12자. 새 행은 서버가 정하지 않으므로 화면이 newId('a')로 만든다
  category: AttendeeCategory
  name: string
  name_en: string
  affiliation: string
  position: string
  phone: string // 정규화 '010-xxxx-xxxx'
  email: string
  car_plate: string // 정규화 'NN가NNNN'
  seat: string // 확정 좌석 코드
  seat_changed_at: string | null
  attendance: Attendance
  checked_in: boolean | null // 당일 실제 출석. null = 미확인
  intro_group: IntroGroup
  precedence: number | null // 의전 순서(작을수록 앞, 1부터)
  tags: string[]
  nameplate: boolean | null // null = 구분 기본값(내빈·발표자 켬)
  plate_text: PlateText | null // null = 묶음 기본값
  consent: Partial<Record<ConsentPurpose, Consent>> // 없는 목적 = '모름'
  guest_no: number | null // 시나리오 〔내빈:n〕 연결
  sources: string[]
  source_keys: Record<string, string>
  source_values: Record<string, Record<string, string>>
  edited: string[] // 서버가 채운다(PUT 때 고친 필드를 더함)
  note: string
}

export const ROSTER_FIELDS = [
  'timestamp', 'name', 'name_en', 'category', 'intro_group', 'affiliation', 'position', 'phone', 'email',
  'car_plate', 'seat', 'attendance', 'precedence', 'tags', 'consent_collect', 'consent_contact', 'consent_parking', 'note',
] as const
export type RosterField = (typeof ROSTER_FIELDS)[number]

/** 열 대응 고르기 칸의 표시 이름. '버림' = 저장하지 않음. */
export const ROSTER_FIELD_LABELS: Record<RosterField | '버림', string> = {
  timestamp: '응답 시각(쓰지 않음)',
  name: '성명',
  name_en: '영문 성명',
  category: '구분',
  intro_group: '소개 그룹',
  affiliation: '소속',
  position: '직위',
  phone: '전화',
  email: '이메일',
  car_plate: '차량번호',
  seat: '좌석',
  attendance: '참석 여부',
  precedence: '의전 순서',
  tags: '표지',
  consent_collect: '수집 동의',
  consent_contact: '연락 동의',
  consent_parking: '주차업체 제공 동의',
  note: '비고',
  버림: '저장하지 않음',
}

export interface RosterSource {
  id: string
  label: string
  received_on: string | null
  purpose: string
  retain_basis: string
  file_kind: 'xlsx' | 'csv' | 'tsv' | 'manual' | 'webapp' // webapp = 5단계 웹 앱 조회
  imported_at: string
  rows_read: number
  added: number
  updated: number
  fields_used: RosterField[]
  columns_dropped: string[]
  // 5단계(stage5-design 2-7)
  page_id?: string | null
  last_seq?: number | null
}

export interface RosterView {
  revision: number
  attendees: Attendee[]
  sources: RosterSource[]
  findings: Finding[]
  counts: Record<string, number> // 구분·참석 여부별 인원
  shared_folder_warning: boolean // 행사 루트가 동기화 폴더로 보임
}

export interface RosterSave {
  base_revision: number
  attendees: Attendee[]
}

export interface ColumnMapping {
  fingerprint: string
  sheet: string | null
  header_row: number // 1부터
  header_rows: 1 | 2
  columns: Record<string, RosterField | '버림'> // 원본 열 key → 필드
  default_category: AttendeeCategory
}

export interface HeaderColumn {
  key: string // 'A', 'B' … 또는 CSV 열 번호
  label: string
  samples: string[] // 앞 5행. 화면 표시용
  forced_drop: boolean // 민감 열 — 머리 이름
  value_drop: string | null // 민감 열 — 값 형태('주민번호 형태' 등)
}

export interface MergePlan {
  added: number
  updated: number
  category_changed: number
  unchanged: number
  conflicts: Array<[string, string]> // (attendee id, 필드). conflict_choice 키는 `${id}:${field}`
  missing_in_file: number
  removed_again: number[] // 지운 사람과 키가 맞는 파일 행 번호(기본 제외)
  skipped_rows: number[]
  duplicate_groups: number
}

export interface RosterImportPreview {
  import_id: string
  file_kind: 'xlsx' | 'csv' | 'tsv' | 'webapp'
  encoding: string | null
  sheets: string[]
  columns: HeaderColumn[]
  mapping: ColumnMapping // 추정값 또는 기억한 대응
  mapping_remembered: boolean
  row_count: number
  merge: MergePlan
  findings: Finding[]
  // 5단계 '확인 필요' 격리 수(stage5-design 2-7)
  contact_changed?: number
  cancel_check?: number
  waitlist?: number
}

export interface RosterImportCommit {
  mapping: ColumnMapping
  source_label?: string
  received_on?: string | null
  purpose?: string
  conflict_choice?: Record<string, '파일' | '명단'> // 'a_x:position' → 고름
  restore_rows?: number[]
  keep_unconsented?: boolean // true면 retain_basis 필수
  retain_basis?: string
  base_revision: number
}

/** 당일 출석 반영(2-10). onsite는 현장 추가자 — id는 서버가 새로 정한다. */
export interface CheckinRequest {
  base_revision: number
  checked_in: Record<string, boolean>
  onsite: Array<Partial<Attendee> & { name: string }>
  // 5단계: 명단 외 전자서명을 현장 추가할 때(stage5-design 3-2). 기본 'paper'
  onsite_source?: 'paper' | 'esign'
  onsite_rids?: Array<string | null> // onsite와 같은 순서의 서명 접수 번호
}

/** 5단계 전자서명 → 당일 출석 반영 화면(stage5-design 3-2, 질문 15). GET /api/events/{id}/pages/esign/checkin */
export interface EsignCheckinCandidate {
  attendee_id: string
  rid: string
  signed_at: string
  access: string
  affiliation_differs: boolean
  already_checked_in: boolean // 종이 쪽에서 이미 출석 → 양쪽 서명 주의
  reflected: boolean
}

export interface EsignOfflistSignature {
  rid: string
  name: string
  affiliation: string
  position: string
  signed_at: string
  match: string // offlist | check
  suggested_id: string | null
}

export interface EsignCheckinView {
  candidates: EsignCheckinCandidate[]
  offlist: EsignOfflistSignature[]
  both: number
  findings: Finding[]
}

// ---- 인쇄: 명패·서명부 (outputs/<모듈>/inputs.json) -------------------------------------

export const PRINT_MODULES = ['nameplate', 'signin_paper'] as const
export type PrintModuleId = (typeof PRINT_MODULES)[number]
/** PrintView를 읽을 수 있는 모듈(자리배치 출력도 /print/seating으로 본다). */
export type PrintViewModuleId = PrintModuleId | 'seating'

export const NAMEPLATE_LAYOUTS = ['a4_tri_portrait', 'a4_tri_landscape', 'a4_tent', 'custom'] as const
export type NameplateLayout = (typeof NAMEPLATE_LAYOUTS)[number]
export const NAMEPLATE_LAYOUT_LABELS: Record<NameplateLayout, string> = {
  a4_tri_portrait: 'A4 삼각(세로)',
  a4_tri_landscape: 'A4 삼각(가로)',
  a4_tent: 'A4 텐트(반 접기)',
  custom: '직접 크기',
}

export interface NameplateInputs {
  layout: NameplateLayout
  custom_w_mm: number | null
  custom_h_mm: number | null
  show_event_title: boolean
  bilingual: boolean
  default_plate_text: PlateText
  include_attendees: boolean
  blanks: number // 0~20
  font_sha256: string | null // 앱이 씀. 저장 때 서버가 지킨다(reset_font로만 비움)
}

export interface SigninEvidence {
  funding: string
  marked_at: string
  scan_files: string[]
  completed_on: string | null
  retain_until: string | null
  paper_only?: boolean // 6단계: '앱에는 보존 안 함'(종이 원본 별도 보관, stage6-design 6-4)
}

export interface SigninInputs {
  content_line: string
  extra_columns: Array<'비고' | '영문'>
  blank_rows: number // 0~50
  order: '명단 순' | '소속별' | '가나다'
  include_absent: boolean
  notice_line: boolean
  row_height_mm: number // 7~20
  formats: Array<'pdf' | 'hwpx'>
  evidence: SigninEvidence | null // 저장 때 서버가 지킨다(증빙 API로만 바뀜)
}

export interface PrintInputsMap {
  nameplate: NameplateInputs
  signin_paper: SigninInputs
}

export interface PrintRequest {
  only_ids?: string[] | null // 명패 한 장(여럿) 다시 뽑기
  blanks?: number | null
}

export interface PrintView {
  files: string[] // private/outputs/<모듈>/ 안 파일 이름 — printFileUrl()로 받는다
  findings: Finding[]
  last_export: string | null
  roster_revision: number | null
  running_job: JobView | null
  changes: Changes // 바뀜 항목 — people: 사람 id → 추가·빠짐·바뀜(출력 대상 기준)
  squeezed_ids: string[] // 명패: 이름이 많이 눌린 대상(바뀐 사람 제외)
}

export interface SigninEvidenceForm {
  funding: string // 재원(사업명), 필수
  completed_on?: string | null // YYYY-MM-DD
  file?: File | Blob | null // 서명 받은 스캔본(PDF·그림, 20MB)
}

// ---- 자리배치 (private/seating.json) --------------------------------------------------

export const SEATING_KINDS = ['stage', 'meeting_round', 'meeting_rect', 'meeting_u', 'banquet', 'theater'] as const
export type SeatingKind = (typeof SEATING_KINDS)[number]
export const SEATING_KIND_LABELS: Record<SeatingKind, string> = {
  stage: '단상',
  meeting_round: '회의(원탁)',
  meeting_rect: '회의(사각)',
  meeting_u: '회의(ㄷ자)',
  banquet: '연회(원탁 여럿)',
  theater: '강당(객석)',
}

export interface SeatTable {
  id: string
  label: string
  shape: 'row' | 'round' | 'rect' | 'u' | 'grid'
  seats: number
  x_mm: number
  y_mm: number
}

export interface Seat {
  id: string
  code: string // '단상-1', 'T2-3' …
  table_id: string
  order: number // 테이블 안 우선 순위(1 = 중앙)
  x_mm: number
  y_mm: number
  pinned: boolean // 손으로 옮긴 배정 고정
}

export interface SeatingPlan {
  revision: number
  kind: SeatingKind
  paper: 'A4' | 'A3'
  tables: SeatTable[]
  seats: Seat[]
  assignments: Record<string, string> // seat id → attendee id
  confirmed_at: string | null
}

export interface SeatingTemplateRequest {
  kind?: SeatingKind
  paper?: 'A4' | 'A3'
  rows?: number // 단상 줄 수 1~2
  per_row?: number // 단상 한 줄 좌석 1~30
  seats?: number // 회의 좌석 2~40
  tables?: number // 원탁 수 1~30
  per_table?: number // 원탁당 좌석 2~14
  head_seats?: number // 헤드테이블 좌석 0~20
}

export type SeatingSuggestMode = 'keep_pinned' | 'fill_empty' | 'all'
export const SEATING_SUGGEST_LABELS: Record<SeatingSuggestMode, string> = {
  keep_pinned: '고정 좌석은 두고 다시',
  fill_empty: '빈 좌석만 채우기',
  all: '전부 다시',
}

export interface SeatingConfirmRequest {
  base_revision: number // seating.json revision
  roster_revision?: number | null // 주면 명단 revision도 맞춘다(다르면 409)
}

export interface SeatingConfirmView {
  roster: RosterView
  changed_seats: string[] // 이전 확정과 다른 좌석 코드
}

// ---- 주차 (private/parking/) --------------------------------------------------------

export const PARKING_STATUSES = ['success', 'notfound', 'ambiguous', 'fail', 'check'] as const
export type ParkingStatus = (typeof PARKING_STATUSES)[number]
export const PARKING_STATUS_LABELS: Record<ParkingStatus, string> = {
  success: '등록됨',
  notfound: '입차 기록 없음',
  ambiguous: '여러 대 걸림(현장 확인)',
  fail: '실패(현장 확인)',
  check: '진행 중 끊김(확인 필요)',
}

export interface ParkingTarget {
  id: string // 'p_' + 임의값. 수동 추가는 화면이 newId('p')로
  plate: string
  attendee_id: string | null
  note: string
  excluded: boolean
}

export interface ParkingTargets {
  revision: number
  confirmed_at: string | null
  targets: ParkingTarget[]
}

export interface ParkingRunRequest {
  discount: string // ParkingCheck.discounts 중 하나
  scope?: 'pending' | 'retry' | 'selected' // pending = 미실행 전부, retry = notfound만, selected = 고른 것
  target_ids?: string[]
  headless?: boolean
  reregister?: boolean
}

export interface ParkingRunSummary {
  id: string
  started_at: string
  finished_at: string | null
  discount: string
  statuses: Record<string, ParkingStatus>
  counts: Partial<Record<ParkingStatus, number>>
  engine_sha256: string
  error_code: string | null // login_failed·login_timeout·session_lost …
  cancelled: boolean
  unfinished: boolean
}

export interface ParkingView {
  targets: ParkingTargets
  last_status: Record<string, ParkingStatus>
  registered: string[]
  runs: ParkingRunSummary[]
  findings: Finding[]
  roster_changed: boolean
  running_job: JobView | null
  consent_unknown: number // '동의 확인 안 됨 n명'
}

export interface ParkingCheck {
  node: string | null
  engine_found: boolean
  engine_sha256: string | null
  engine_verified: boolean
  discounts: string[]
  playwright: string | null
  chromium: boolean
  session: boolean
  account_saved: boolean
  problems: string[]
}

export interface ParkingAccount {
  id: string
  pw: string
}

// ---- 안내 문안 (notice) ----------------------------------------------------------------

export type NoticeChannel = '문자' | '메일'

export interface NoticeAudience {
  key: string
  label: string
  categories: AttendeeCategory[]
  tags: string[]
  channels: NoticeChannel[]
  include_seat: boolean
  include_parking: boolean
}

/** 문서 입력(outputs/notice/inputs.json). 저장은 2단계 문서 입력 경로(saveNoticeInputs). */
export interface NoticeInputs {
  audiences: NoticeAudience[]
  arrive_by: string | null // HH:MM
  address: string
  links: Array<[string, string]> // (이름, 주소)
  parking_note: string
  requests: string[]
}

export interface NoticeText {
  channel: NoticeChannel
  subject: string
  text: string
  personalized: boolean
  bytes: number | null // 문자만
}

export interface AudienceStatus {
  key: string
  label: string
  channels: NoticeChannel[]
  recipients: number
  excluded: Record<string, number>
  consent_unknown: number
  seat_missing: number
  texts: NoticeText[]
}

export interface NoticeExportSummary {
  at: string
  channel: NoticeChannel
  audience: string | null
  filter: string | null
  selected: boolean
  count: number
  file: string
  change: ChangeItem | null // 그때 내보낸 수신자 기준 바뀜 항목
}

export interface NoticeView {
  has_document: boolean
  audiences: AudienceStatus[]
  findings: Finding[]
  exports: NoticeExportSummary[]
  night: boolean // 21시~08시 '야간 발송 주의'
  roster_revision: number
}

export type RecipientsFilter = 'seat_changed_since' | 'onsite_added' | 'not_sent'

export interface RecipientsQuery {
  audience?: string | null
  attendee_ids?: string[] // [선택한 사람에게 안내]
  filter?: RecipientsFilter | null
  since?: string | null
}

/** 화면 전용. 저장하지 않는다. */
export interface RecipientsView {
  audience: string | null
  phones: string[]
  emails: string[]
  excluded: Record<string, number>
  consent_unknown: number
  personalized: boolean // 받는 사람별 칸 → CSV 필요
}

export interface NoticeExportRequest {
  query?: RecipientsQuery
  channel?: NoticeChannel
  text_audience?: string | null
  custom_line?: string // 공통 짧은 문안(500자)
}

export interface NoticeExportResult {
  file: string // noticeFileUrl()로 받는다
  count: number
  personalized: boolean
  excluded: Record<string, number>
  findings: Finding[]
  night: boolean
}

// ---- 개인정보 삭제 (log/) ---------------------------------------------------------------

export interface PrivacyItem {
  scope: string // 'private/roster', 'roster:car_plate', 'roster:contact', 'private/parking', 'outputs:names' …
  label: string
  files: number
  records: number
  bytes: number
  // 7단계: [전체 고르기] 기본값. 'photos'(결과보고 현장 사진 작성 사본)는 결재 완료 확인이 있으면 true, 없으면 false
  suggest_delete?: boolean | null
}

export interface RetainedItem {
  path: string // root 아래 상대 경로(기본 private/retained/ 아래)
  kind: '서명부' | '전자서명부' | '영수증·증빙'
  basis: string
  completed_on: string | null
  retain_until: string | null
  // 6단계(stage6-design 2-7): receipts = 행사 폴더 최상위 receipts/ 원본. 완결일·만료일은 늘 비어 있고,
  // 전체 삭제·만료 삭제에 들지 않는다 — 사람이 영수증 화면에서 지울 때까지 보존
  root?: 'retained' | 'receipts'
}

export interface PrivacyState {
  contact_deadline: string | null // 차량번호·연락처: 행사 종료일 + 5일
  contact_purged_at: string | null
  settled_at: string | null
  deadline: string | null // 정산 완료 + 5일
  last_purge_at: string | null
}

export interface DeletionRecord {
  at: string
  scopes: string[]
  counts: Record<string, number>
  kept: string[]
  by_department: string
  method: '삭제'
  // 5단계(stage5-design 2-9)
  incomplete?: string[] // 중간에 실패해 일부만 지웠을 수 있는 범위
  remote_trigger?: 'confirm' | 'expired' | 'manual' | null // remote:webapp 기록
  remaining?: Record<string, number> // remote:webapp — 종류별 구글 쪽 남은 응답 수
}

export interface PrivacyView {
  state: PrivacyState
  items: PrivacyItem[]
  retained: RetainedItem[]
  shared_folder_warning: boolean
  confirm_phrase: string // PurgeRequest.confirm에 그대로 넣을 문구
  default_deadline: string | null // 정산 표시가 없을 때의 명단 기한(D+19)
  alerts: string[]
  notes: string[]
  deletions: DeletionRecord[] // 최근 것이 앞
  remote_counts?: Record<string, number | null> // 5단계 — 모듈별 구글 쪽 남은 응답(마지막으로 본 값)
}

export interface SettledRequest {
  on?: string | null // 없으면 오늘
  clear?: boolean
}

export interface PurgeRequest {
  scopes: string[]
  confirm: string
}

export interface RetainedDate {
  path: string
  completed_on: string | null
}

// =============================================================================
// 4단계 — 홍보물(stage4-design 7-1·7-2). contracts.py 4단계 계약 + promo/*_api.py 응답 모델.
// 모듈마다 고정 경로다(공용 {module} 경로 없음, 슬라이드는 …/promo/slides/deck). 모듈이 닫혀 있으면 404.
// AI가 쓴 HTML은 화면에 띄우지 않는다(질문 33) — 미리보기는 서버가 그린 PNG·PDF만 쓴다.
// =============================================================================

// ---- 홍보물 공통 ------------------------------------------------------------------

export const PROMO_MODULES = ['poster', 'banner', 'signage', 'slides'] as const
export type PromoModule = (typeof PROMO_MODULES)[number]
export const PROMO_MODULE_LABELS: Record<PromoModule, string> = {
  poster: '포스터',
  banner: '현수막·배너',
  signage: '안내 표시판',
  slides: '진행 슬라이드',
}

export function isPromoModule(id: string | null | undefined): id is PromoModule {
  return !!id && (PROMO_MODULES as readonly string[]).includes(id)
}

export const PROMO_FRAMES = ['portrait', 'landscape', 'tall', 'strip'] as const
export type PromoFrame = (typeof PROMO_FRAMES)[number]

/** 앱 최종 판형 6종(contracts.PROMO_FORMATS). 현수막 품목 판형은 'item_<품목 id>'. */
export const PROMO_FORMAT_IDS = ['a4_p', 'a4_l', 'a3_p', 'a3_l', 'w16x9', 't9x16'] as const
export type PromoFormatId = (typeof PROMO_FORMAT_IDS)[number]
export const PROMO_FORMAT_LABELS: Record<PromoFormatId, string> = {
  a4_p: 'A4 세로',
  a4_l: 'A4 가로',
  a3_p: 'A3 세로',
  a3_l: 'A3 가로',
  w16x9: '16:9 화면',
  t9x16: '9:16 화면',
}

/** 판형 id → 화면 이름. 표시판의 '<판형>@<장id>'는 판형 이름 + 장 id, 모르는 id는 그대로. */
export function promoFormatLabel(fid: string | null | undefined): string {
  if (!fid) return ''
  const [base, sheet] = fid.split('@', 2)
  const label = (PROMO_FORMAT_LABELS as Record<string, string>)[base] ?? base
  return sheet ? `${label} · ${sheet}` : label
}

export interface PromoSignature {
  file: string // 'svg/applied/…svg' 또는 기본 로고(UOU_CI 기준 상대 경로)
  section: '개편 후' | '개편 전' | '기본'
  matched: 'exact' | 'user' | 'fallback'
  white: 'none' | 'official' | 'box' | 'derived'
}

/** outputs/poster/inputs.json. 행사 사실(행사명·일시·장소·주최·대상)은 event.json에서 읽는다. */
export interface PromoInputs {
  brief: string // 행사 성격 한 줄 — AI로 보내는 유일한 행사 설명(2-6)
  brief_confirmed: boolean // 제안값을 사용자가 확인했는가(아니면 시안 요청이 422)
  headline: string
  subtitle: string
  apply_text: string
  contact: string
  qr_url: string | null
  signature: PromoSignature | null // 비면 서버가 주관 부서로 자동 고름
  show_program: boolean
  show_program_owner: boolean
  variants: number // 1~4
  concept: string
  formats: string[]
}

export const PROMO_VARIANT_ORIGINS = ['draft', 'format_ai', 'revise', 'import'] as const
export type PromoVariantOrigin = (typeof PROMO_VARIANT_ORIGINS)[number]
export const PROMO_VARIANT_ORIGIN_LABELS: Record<PromoVariantOrigin, string> = {
  draft: '시안',
  format_ai: '판형 시안',
  revise: '말로 고친 시안',
  import: '이전 행사',
}

export interface PromoVariant {
  id: string
  created_at: string
  file: string
  sha256: string
  concept: string
  origin: PromoVariantOrigin
  for_format: string | null // format_ai·현수막 품목 시안의 대상 판형
  provider_id: string | null
  model: string | null
  temperature: number | null
  rewrites: number
  rewrite_reasons: string[]
  finish_reason: string | null // 'length'면 잘림
  summary: Record<string, number> // 대표 판형 검사 수(오류·주의·정보)
}

/** 측정 결과 한 건 — 문구 없음. */
export interface PromoIssue {
  check: string
  where: string
  value: number | null
  limit: number | null
}

export interface PromoFormatResult {
  format_id: string // 표시판은 '<판형>@<장id>', 현수막은 'item_<품목 id>'
  frame: PromoFrame
  font_sha256: string
  source_sha256: string
  variant_id: string | null // 이 판형에 고정한 시안(없으면 대표)
  fit_steps: number
  fs_scale: number
  floor_hits: number
  issues: PromoIssue[]
  blocked_requests: number
  fonts: Record<string, number>
  png_dpi: number | null
  png_retries: number
}

export type PromoExportFormat = 'html' | 'png' | 'pdf' | 'zip' | 'txt'

/** 홍보물 출력 기록. file은 exports/ 안 이름 — promoFileUrl()로 받는다. */
export interface PromoExport {
  format: PromoExportFormat
  format_id: string | null
  file: string
  from_sha256: string
  font_sha256: string
  at: string
  scale: number
  warnings: string[]
}

/** 문구 표 한 칸 — data-role 블록 안 글자 조각 단위. locked(사실 표식)는 고칠 수 없다. */
export interface PromoRole {
  role: string // eyebrow·title·subtitle·facts·program·cta·host·deco
  index: number
  part: number
  text: string
  locked: boolean
}

/** GET …/promo/<모듈>. inputs는 모듈별 입력(PromoInputs·BannerInputs·SignageInputs·SlidesInputs). */
export interface PromoView<I = Record<string, unknown>> {
  module: PromoModule
  inputs: I
  variants: PromoVariant[]
  chosen_variant: string | null
  current_sha256: string | null
  user_edited: boolean
  has_newer_generation: boolean
  roles: PromoRole[]
  formats: PromoFormatResult[]
  files: PromoExport[]
  findings: Finding[]
  changes: Changes // 바뀜 항목(행사 화면 카드와 같은 판정 — 띠가 그린다)
  signature_candidates: PromoSignature[]
  running_job: JobView | null
  /** 판형 고정 표(판형 id → 시안 id) — 서버가 실제로 렌더에 쓰는 고정 */
  format_variants?: Record<string, string>
  /** 판형별 문구 덮어쓰기 표(판형 id → {'cta#0': 글자}) */
  overrides?: Record<string, Record<string, string>>
  /** 포스터 판형 id → 그 판형의 지금 원고 해시(원고 + 판형 덮어쓰기). 판형 카드 '이전 출력' 배지가 PNG.from_sha256과
   *  견준다 — 띠 '내보낸 파일 오래됨(판형)'과 같은 값. 포스터가 아니면 빈 표 */
  format_sources: Record<string, string>
}

// ---- 포스터 요청·응답 (promo/poster_api.py) ----------------------------------------

export interface PromoVariantsRequest {
  count?: number | null // 1~4, 비면 inputs.variants
}

export interface PromoReviseRequest {
  request: string // 1~500자
}

export interface PromoChooseRequest {
  base_sha256?: string | null
  replace_current?: boolean // 사용자 수정본이 있으면 이때만 바꾸고 옛 것은 보존
}

/** GET …/poster/current — HTML 고치기 칸에 채울 원문(JSON 글자로만 받는다). */
export interface PromoCurrentSource {
  sha256: string
  html: string
}

export interface PromoCurrentRequest {
  base_sha256: string
  html: string // 40만 자 이내
}

export interface PromoRoleEdit {
  role: string
  index: number
  part: number
  text: string
}

export interface PromoRolesRequest {
  base_sha256: string
  roles: PromoRoleEdit[]
}

export interface PromoOverrideEdit {
  role: string // title·subtitle·eyebrow·cta만
  index: number
  text: string
}

export interface PromoOverridesRequest {
  roles: PromoOverrideEdit[]
}

export interface PromoRenderRequest {
  formats?: string[] | null // 비면 inputs.formats
  outputs?: Array<'pdf' | 'png' | 'html'>
}

export interface PromoFormatAiRequest {
}

export interface PromoFormatVariantRequest {
  vid: string | null // null이면 고정을 푼다
}

export interface PromoImportRequest {
  from_event_id: string
  with_variant?: boolean
}

/** 이전 행사 가져오기. inputs는 돌려주기만 하고 저장하지 않는다(화면이 확인 뒤 저장). */
export interface PromoImportView {
  inputs: Record<string, unknown>
  variant_id: string | null
  view: PromoView<PromoInputs>
}

export interface BriefSuggestion {
  brief: string
}

export interface SignatureList {
  exact: PromoSignature | null
  candidates: PromoSignature[]
  warning: string | null
}

// ---- 현수막·배너 (outputs/banner/inputs.json, order.json) ----------------------------

export const BANNER_KINDS = ['가로 현수막', '세로 현수막', 'X배너', '가로등 배너', '입간판', '포토존', '바닥 스티커', '기타'] as const
export type BannerKind = (typeof BANNER_KINDS)[number]
/** 시안을 만드는 품목(질문 28). 나머지는 지시서 품목 행만. */
export const BANNER_DRAFT_KINDS: readonly BannerKind[] = ['가로 현수막', '세로 현수막', 'X배너', '가로등 배너', '입간판']
export const BANNER_STATUSES = ['준비', '의뢰', '업체 시안 받음', '수정 요청', '확정', '설치', '철거'] as const
export type BannerStatus = (typeof BANNER_STATUSES)[number]
export const BANNER_MOUNTS = ['벽면', '지정게시대', '지주', '가림막', '실내'] as const
export type BannerMount = (typeof BANNER_MOUNTS)[number]
export const BANNER_FINISHING = ['열재단', '아일렛', '각목', '큐방', '로프', '봉미싱'] as const
export const BANNER_STANDS = ['없음', '실내', '실외 물통'] as const
export type BannerStand = (typeof BANNER_STANDS)[number]
/** 업체 시안 확인 4항목(3-2-1). */
export const VENDOR_CHECKS = ['오탈자', '날짜요일', '수량', '사이즈'] as const

export interface BannerItem {
  id: string // 'bi_…'. 새 품목은 화면이 newId('bi')로
  kind: BannerKind
  w_mm: number
  h_mm: number
  qty: number
  place: string
  outdoor: boolean // 교외(옥외) 게시
  mount: BannerMount
  sides: 1 | 2
  finishing: string[]
  stand: BannerStand
  install: boolean
  show_qr: boolean
  variant_source: 'poster' | 'own' // own = 품목 AI 시안 고정
  variant_id: string | null
  status: BannerStatus // 저장 때 서버가 디스크 값을 지킨다(상태 API로만 바뀜)
  vendor_checks: Record<string, boolean>
  note: string
}

export interface BannerInputs {
  items: BannerItem[]
  signature: PromoSignature | null
  variants: number
  concept: string
}

/** 품목 판형 id(promo/formats.item_format_id) — 판형 결과·고정 시안을 품목에 잇는다. */
export function bannerItemFormatId(item: Pick<BannerItem, 'id'>): string {
  return 'item_' + (item.id.replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 40) || 'x')
}

export function isBannerDraftKind(kind: string): boolean {
  return (BANNER_DRAFT_KINDS as readonly string[]).includes(kind)
}

export interface BannerPreset {
  kind: BannerKind
  w_mm: number
  h_mm: number
  label: string
}

/** GET /api/promo/banner/presets — 화면 고르기용 목록. */
export interface BannerPresetsView {
  presets: BannerPreset[]
  mounts: string[]
  finishing: string[]
  stands: string[]
  statuses: string[]
  vendor_checks: string[]
  draft_kinds: string[]
}

export interface BannerStatusRequest {
  status: BannerStatus
  vendor_checks?: Record<string, boolean> | null
}

export interface BannerRenderRequest {
  items?: string[] | null // 비면 시안 품목 전부
}

export interface BannerItemAiRequest {
  count?: number | null // 1~4, 기본 1
}

/** 업체 시안 확정 전 점검(문구 원고·사실·수량·치수 나란히). */
export interface BannerReview {
  item: BannerItem
  number: number
  size: string
  orientation: string
  qty: number
  facts: Array<{ label: string; value: string }> // 날짜는 요일까지
  manuscript: string[]
  manuscript_file: string | null
  checks: Record<string, boolean>
  required: string[]
  findings: Finding[]
}

/** outputs/banner/order.json — 발주 지시서 입력. 업체 이름·주소는 저장하지 않는다. */
export interface OrderSheet {
  draft_due: string | null // YYYY-MM-DD
  confirm_due: string | null
  install_on: string | null
  post_from: string | null
  post_to: string | null
  remove_on: string | null
  remove_by: string
  contact_line: string
  sponsors: string[]
  free_note: string
}

export interface OrderView {
  order: OrderSheet
  mail_text: string // 메일 본문 미리보기([메일 본문 복사])
  notices: string[]
  findings: Finding[]
  files: PromoExport[] // 마지막 지시서 출력(PDF·txt·zip)
  changed_items: string[] // 이번 내보내기로 '의뢰'가 된 품목 id
}

// ---- 안내 표시판 (outputs/signage/inputs.json) ----------------------------------------

export const SIGN_KINDS = ['입구', '화살표', '등록', '주차', '부대행사', '대기실', '화장실', '출입 제한', '자유'] as const
export type SignKind = (typeof SIGN_KINDS)[number]
export const ARROWS = ['', '←', '↑', '→', '↓', '↖', '↗', '↙', '↘'] as const
export type Arrow = (typeof ARROWS)[number]
export const SIGN_FORMAT_IDS = ['a4_p', 'a4_l', 'a3_p', 'a3_l'] as const
export type SignFormatId = (typeof SIGN_FORMAT_IDS)[number]

export interface SignItem {
  id: string
  kind: SignKind
  main: string // 주제어(용도)
  sub: string // 장소명 — '(체육관)'로 작게
  arrow: Arrow
  format_id: SignFormatId
  copies: number // 1~50
  show_title: boolean
  show_time: boolean
}

export interface SignageInputs {
  items: SignItem[]
  signature: PromoSignature | null
  theme_from_poster: boolean
}

export interface SignageRenderRequest {
  outputs?: Array<'pdf' | 'png'>
}

// ---- 진행 슬라이드 (outputs/slides/inputs.json) ----------------------------------------

export const SLIDE_KINDS = ['대기', '표지', '식순', '식순 강조', '발표자', 'QR', '휴식', '자유', '폐회'] as const
export type SlideKind = (typeof SLIDE_KINDS)[number]

export interface SlideSpec {
  id: string // 영문·숫자·_·- 64자(끌어서 순서 바꾸기의 열쇠)
  kind: SlideKind
  program_index: number | null // 식순 강조·발표자: event.program 순번(0부터)
  title: string
  body: string
  qr_url: string | null
  qr_label: string
  show_owner: boolean
}

export interface SlidesInputs {
  slides: SlideSpec[] // 비면 기본 구성
  auto_highlight: boolean
  signature: PromoSignature | null
  theme_from_poster: boolean
}

/** 화면의 장 목록 한 줄(문구 없음). png가 있으면 slidesPageUrl(id, n)로 본다. */
export interface SlidePage {
  n: number
  id: string
  kind: SlideKind
  label: string
  program_index: number | null
  png: string | null
  fit_steps: number | null
  fs_scale: number | null
}

export interface SlidesView extends PromoView<SlidesInputs> {
  pages: SlidePage[]
  cover_source: string // 'poster' | 'school'
  font_label: string
  script_sha256: string
}

// =============================================================================
// 5단계 — 참석자가 여는 페이지(모집 recruit_page·전자서명 esign·만족도 survey·행사 소개 event_page)
// (contracts.py 5단계 계약, api/attendee_pages.py, attendee/{api,recruit_api,esign_api,survey_api}.py,
//  stage5-design 7-1·7-2, 통합 보고의 최종 경로 표)
// 관리 열쇠 원문은 POST /api/attendee-pages/key 응답에 한 번만 온다(NewKeyView.key). 화면은 복사용으로만
// 상태에 잠깐 두고 지운다 — localStorage·주소(URL)·console에 남기지 않는다.
// =============================================================================

export const ATTENDEE_PAGE_MODULES = ['recruit_page', 'esign', 'survey', 'event_page'] as const
export type AttendeePageModule = (typeof ATTENDEE_PAGE_MODULES)[number]
export const ATTENDEE_PAGE_MODULE_LABELS: Record<AttendeePageModule, string> = {
  recruit_page: '참석자 모집',
  esign: '전자서명부',
  survey: '만족도조사',
  event_page: '행사 소개 페이지',
}
export function isAttendeePageModule(id: string | null | undefined): id is AttendeePageModule {
  return !!id && (ATTENDEE_PAGE_MODULES as readonly string[]).includes(id)
}

// info = 행사 소개(응답 없음, docs/event-page-design.md). 응답을 받는 종류는 RESPONSE_PAGE_KINDS
export const PAGE_KINDS = ['apply', 'sign', 'survey', 'info'] as const
export type PageKind = (typeof PAGE_KINDS)[number]
export const RESPONSE_PAGE_KINDS = ['apply', 'sign', 'survey'] as const
/** 공개 토큰 종류(주소 p=a|s|k|v|i). 토큰은 비밀이 아니다(QR에 들어간다). */
export const ACCESS_KINDS = ['apply', 'sign', 'kiosk', 'survey', 'info'] as const
export type AccessKind = (typeof ACCESS_KINDS)[number]
export const ACCESS_KIND_LABELS: Record<AccessKind, string> = {
  apply: '신청 페이지',
  sign: '공용 서명 QR',
  kiosk: '현장(태블릿) 모드',
  survey: '만족도 페이지',
  info: '행사 소개 페이지',
}
export const PAGE_STATUSES = ['draft', 'test', 'open', 'closed'] as const
export type PageStatus = (typeof PAGE_STATUSES)[number]
export const PAGE_STATUS_LABELS: Record<PageStatus, string> = {
  draft: '준비',
  test: '시험 중',
  open: '접수 중',
  closed: '닫힘',
}
export const FUNDING_KINDS = ['교비', '국가R&D', '사업단', '기타'] as const
export const WEBAPP_ACCOUNT_KINDS = ['dept', 'personal', 'workspace'] as const
export type WebappAccountKind = (typeof WEBAPP_ACCOUNT_KINDS)[number]
export const WEBAPP_ACCOUNT_KIND_LABELS: Record<WebappAccountKind, string> = {
  dept: '부서 업무 전용 gmail(권장)',
  personal: '개인 gmail',
  workspace: '학과 Google Workspace',
}

// ---- 설정·연결 시험 (api/attendee_pages.py) ----

/** GET /api/attendee-pages/check — 연결 시험 결과. */
export interface WebappCheck {
  url_kind: 'exec' | 'workspace' | 'dev' | 'other' | 'none'
  key_saved: boolean
  reachable: boolean | null
  access: 'ok' | 'login_required' | 'not_json' | 'error' | null
  script_version: number | null
  page_version: number | null
  expected_version: number
  expected_page_version: number
  code_sha_ok: boolean | null
  page_sha_ok: boolean | null
  timezone_ok: boolean | null
  trigger_installed: boolean | null
  /** 웹 앱이 관리 열쇠를 받았나(false = ADMIN_KEY 불일치·없음, null = 못 봄) */
  key_ok?: boolean | null
  findings: Finding[]
}

/** GET /api/attendee-pages/key — 저장 여부와 회전 영향(열쇠 원문 없음). */
export interface WebappKeyStatus {
  saved: boolean
  live_personal_events: number
  open_pages: number
}

export interface NewKeyRequest {
  rotate?: boolean
}

/** POST /api/attendee-pages/key 응답. key는 한 번만 오는 원문 — 화면은 복사 뒤 지운다. */
export interface NewKeyView {
  key: string
  rotated: boolean
  status: WebappKeyStatus
  message: string
}

export interface ImportKeyRequest {
  key: string
  /** 이미 다른 열쇠가 저장돼 있을 때 바꾸기를 확인함(없으면 409 webapp_key). 바꾸기 전에 새 값으로 연결 시험을 하고,
   *  웹 앱이 그 열쇠를 거절하면 저장하지 않는다(saved=false). */
  replace?: boolean
}

/** POST /api/attendee-pages/key/import 응답. 열쇠를 돌려주지 않는다. */
export interface ImportKeyView {
  saved: boolean
  check: WebappCheck
}

/** GET /api/attendee-pages/script — Code.gs·Page.html·appsscript.json 원문(비밀 없음). */
export interface ScriptView {
  files: Record<string, string>
  script_version: number
  page_version: number
}

// ---- 페이지 입력(outputs/<모듈>/inputs.json, 개인정보 없음) ----

export interface PageWindow {
  opens_at: string | null
  closes_at: string | null
}

export interface PrevToken {
  kind: AccessKind
  token: string
  until: string
}

export interface PageCommon {
  page_id: string
  status: PageStatus
  window: PageWindow
  max_responses: number | null
  purge_by: string | null
  test_checked_at: string | null
  consent_version: string
  tokens: Partial<Record<AccessKind, string>>
  prev_tokens: PrevToken[]
  last_seq: number
  under14: boolean
}

export const RECRUIT_QUESTION_KINDS = ['choice', 'multi', 'short'] as const
export type RecruitQuestionKind = (typeof RECRUIT_QUESTION_KINDS)[number]

export interface RecruitQuestion {
  id: string // q1..q5
  label: string // 60자 이하
  kind: RecruitQuestionKind
  options: string[] // 10개 이하
  required: boolean
  to_tag: boolean
}

export interface RecruitPageInputs extends PageCommon {
  intro: string // 200자 이하
  attendance_mode: 'apply' | 'rsvp'
  capacity: number | null
  on_full: 'close' | 'waitlist'
  deadline: string | null
  ask_position: boolean
  ask_phone: boolean
  ask_email: boolean
  ask_car: boolean | null // null = 주차 모듈이 켜진 행사면 켬
  sub_events: string[] // 3개 이하
  questions: RecruitQuestion[] // 5개 이하
}

export const ESIGN_MATCHES = ['matched', 'check', 'offlist', 'dup'] as const
export type EsignMatch = (typeof ESIGN_MATCHES)[number]
export const ESIGN_MATCH_LABELS: Record<EsignMatch, string> = {
  matched: '일치',
  check: '확인 필요',
  offlist: '명단 외',
  dup: '중복(앞 서명)',
}
export const ESIGN_ORDERS = ['명단 순', '소속별', '가나다'] as const

export interface EsignEvidence {
  funding: string
  funding_kind: FundingKind
  purpose: 'attendance_only' | 'evidence'
  marked_at: string | null
  completed_on: string | null
  mixed_with_paper: boolean
}

export interface EsignInputs extends PageCommon {
  shared_qr: boolean
  personal_links: boolean
  link_version: number
  link_expires_at: string | null
  kiosk: boolean
  kiosk_idle_sec: number // 60~600
  allow_offlist: boolean
  order: (typeof ESIGN_ORDERS)[number]
  include_absent: boolean
  time_column: boolean
  staff_confirm: boolean
  row_height_mm: number
  evidence: EsignEvidence | null
}

export const SURVEY_QUESTION_KINDS = ['scale5', 'choice', 'text'] as const
export type SurveyQuestionKind = (typeof SURVEY_QUESTION_KINDS)[number]
export const SURVEY_TEMPLATES = ['event7', 'unit_area', 'custom'] as const
export type SurveyTemplate = (typeof SURVEY_TEMPLATES)[number]
export const SURVEY_TEMPLATE_LABELS: Record<SurveyTemplate, string> = {
  event7: '행사 기본 7문항',
  unit_area: '사업단 영역형',
  custom: '직접 만들기',
}
export const SCORE100_FORMULAS = ['mean_over_5', 'linear_1_5'] as const
export type Score100Formula = (typeof SCORE100_FORMULAS)[number]
export const SCORE100_FORMULA_LABELS: Record<Score100Formula, string> = {
  mean_over_5: '평균 ÷ 5 × 100',
  linear_1_5: '(평균 − 1) ÷ 4 × 100',
}

export interface SurveyQuestion {
  id: string // s1.., t1..
  kind: SurveyQuestionKind
  label: string // 120자 이하
  group: string
  options: string[]
  low_reason: boolean
  source: 'template' | 'program' | 'user'
}

export interface SurveyInputs extends PageCommon {
  template: SurveyTemplate
  label_set: 'agree' | 'satisfy'
  questions: SurveyQuestion[]
  session_questions: boolean
  groups: string[]
  target_score: number | null
}

/** 모듈 id → 입력 모양. */
export interface AttendeeInputsMap {
  recruit_page: RecruitPageInputs
  esign: EsignInputs
  survey: SurveyInputs
  event_page: EventPageInputs
}

// ---- 공통 화면 응답 (attendee/api.py·recruit_api.py) ----

/** GET /api/events/{id}/pages/{module}. running_job은 작업 id(JobView 아님) — getJob으로 따라간다. */
export interface AttendeePageView {
  module: string
  inputs: Record<string, unknown> // 모듈별 Inputs — attendeeInputsOf()로 꺼낸다
  status: PageStatus
  links: Partial<Record<AccessKind, string>> // 공개 주소(토큰 포함, 비밀 아님)
  remote_count: number | null // 구글 쪽 남은 응답(마지막으로 본 값)
  imported: number
  last_pulled_at: string | null
  published_at: string | null
  changes: Changes // 바뀜 항목(행사 화면 카드와 같은 판정 — 띠가 그린다)
  publish_gate: string | null // [다시 올리기]가 공개 관문(409 page_gate)에 걸리면 그 첫 오류 문구 — 띠 단추를 막는다
  findings: Finding[]
  running_job: string | null
}

/** 모집 입력의 제안값(포스터 부제·마감·주차). 저장하지 않는다. */
export interface RecruitSuggestions {
  intro: string
  deadline: string | null
  ask_car: boolean
}

/** GET·PUT …/pages/recruit_page/inputs */
export interface RecruitInputsView {
  inputs: RecruitPageInputs
  sha256: string
  suggestions: RecruitSuggestions
}

/** GET·PUT …/pages/{esign|survey}/inputs. saved=false면 아직 저장 전 제안값(만족도 기본 문항 등). */
export interface AttendeeInputsView<T = Record<string, unknown>> {
  inputs: T
  sha256: string
  saved: boolean
}

/** PUT …/inputs 본문. base_sha256이 디스크와 다르면 409 conflict(CAS). */
export interface AttendeeInputsSave<T = Record<string, unknown>> {
  inputs: T
  base_sha256: string | null
}

export interface PageStatusRequest {
  status: PageStatus
}

/** POST …/rotate 본문. 모집은 {}(apply), 전자서명 {access: sign|kiosk} 또는 {link_version: true}, 만족도 {access: survey}. */
export interface PageRotateRequest {
  access?: 'sign' | 'kiosk' | 'survey' | null
  link_version?: boolean
}

/** POST …/purge-remote 본문. 전부 지우기는 confirm에 'DELETE <page_id>'. */
export interface PurgeRemoteRequest {
  rids?: string[]
  all?: boolean
  confirm?: string
}

/** applicable=false면 웹 앱을 쓰지 않은 행사(오류가 아니라 '해당 없음'). */
export interface PurgeRemoteView {
  applicable: boolean
  deleted: number
  remaining: number | null
}

/** 모집 주소를 포스터 QR 칸에 넣기 결과. filled 넣음 · same 이미 같음 · other 다른 주소가 있음(replace로 바꿈) · none 주소 없음. */
export interface PosterQrRequest {
  replace?: boolean
}
export interface PosterQrView {
  result: 'filled' | 'same' | 'other' | 'none'
}

// ---- 행사 소개 페이지 (contracts.py EventPage*, attendee/event_page_api.py, docs/event-page-design.md 4-1·10-1·부록 A) ----
// 응답을 받지 않는 페이지다(가져오기·남은 응답·구글 쪽 지우기 없음). 화면은 pages/stage5/EventInfoPage.tsx.

export const EVENT_STATUSES = ['정상', '취소', '연기'] as const
export type EventStatus = (typeof EVENT_STATUSES)[number]
/** 포스터 QR이 가리킬 판(6-4): 웹 앱판 · 확인한 HTML 판. */
export const QR_TARGETS = ['webapp', 'export'] as const
export type QrTarget = (typeof QR_TARGETS)[number]
/** 소개 페이지 신청 버튼이 쓰는 신청 상태(웹 앱 applyState_·로컬이 같은 값, 6-5). */
export const APPLY_STATES = ['none', 'before', 'open', 'waitlist', 'full', 'closed'] as const
export type ApplyState = (typeof APPLY_STATES)[number]
export const APPLY_STATE_LABELS: Record<ApplyState, string> = {
  none: '연결된 모집 없음',
  before: '신청 예정',
  open: '모집 중',
  waitlist: '대기 접수',
  full: '정원 마감',
  closed: '접수 마감',
}
/** 지금 포스터 QR 칸이 가리키는 곳. event_page = 지금 QR이 가리켜야 할 주소(qr_link)와 똑같음 ·
 *  stale = 소개 주소이긴 하지만 옛 주소(바꾸기 전)나 다른 판이라 qr_link와 다름. */
export const POSTER_QR_STATES = ['event_page', 'stale', 'recruit', 'external', 'empty', 'other'] as const
export type PosterQrState = (typeof POSTER_QR_STATES)[number]

export interface EventPageLink {
  name: string // 40자
  url: string // https만
}

export interface EventPageDirections {
  address: string // 100자
  map_url: string // https만. 비면 venue.map_url
  parking: string // 200자
  transit: string // 200자
  arrive_by: string // 40자 (예: '13:50까지 도착')
  bring: string // 200자
  links: EventPageLink[] // 5개 이하
  etc: string // 300자
}

export interface EventPageNotice {
  date: string // 'YYYY-MM-DD'
  text: string // 120자
}

/** outputs/event_page/inputs.json(개인정보 없음). test_checked_at = [휴대폰으로 열어 봤습니다] 시각(6-2). */
export interface EventPageInputs extends PageCommon {
  headline: string // 80자
  fee: string // 40자, 기본 '무료'
  apply_url: string // 외부 신청 주소(https만). 연결된 모집 페이지가 없을 때만
  event_status: EventStatus
  status_note: string // 80자
  intro: string // 확인한 소개글(1,200자) — [확인]으로만 바뀐다
  intro_draft: string // AI 초안·고치는 중(4,000자)
  intro_confirmed_at: string | null
  intro_source_hash: string
  show_speaker_names: boolean // 켜기는 POST …/speaker-consent로만(동의 확인)
  speaker_consent_at: string | null
  directions: EventPageDirections
  directions_imported_sha: string
  notices: EventPageNotice[] // 5개 이하
  visible_until: string | null // null = 종료 + 30일
  export_base_url: string // HTML 판을 올린 주소(https만)
  export_marker: string
  export_verified_at: string | null
  qr_target: QrTarget
  noindex: boolean
}

/** outputs/event_page/meta.json(화면은 직접 읽지 않는다 — 계약 대조용). */
export interface EventPageMeta {
  published_at: string | null
  config_sha256: string
  config_parts: Record<string, string>
  published_when: string
  published_where: string
  exported_at: string | null
  export_sha256: string
  export_parts: Record<string, string>
  exported_when: string
  exported_where: string
  export_dir: string
  poster_qr: string
}

/** GET /api/events/{id}/pages/event_page. 올리기·확인·공개·닫기·교체·확정 응답도 이 모양이다. */
export interface EventPageView {
  module: string
  inputs: EventPageInputs
  status: PageStatus
  link: string | null // 웹 앱판 공개 주소(토큰 포함, 비밀 아님)
  export_link: string | null // 확인한 HTML 판 주소
  qr_link: string | null // 포스터 QR이 가리킬 주소(qr_target 기준)
  poster_qr_url: string
  poster_qr_state: PosterQrState
  printed: boolean // 포스터 출력·현수막 발주 기록 있음(QR 자동 교체 안 함)
  recruit_linked: boolean
  apply_state: ApplyState
  published_at: string | null
  exported_at: string | null
  export_dir: string // 마지막으로 내보낸 HTML 판 폴더 이름(행사 폴더 안, 없으면 '')
  changes: Changes
  export_changed: boolean
  notice_suggestions: EventPageNotice[] // 일시·장소 바뀜 알림 초안 — [넣기]를 눌러야 들어간다
  directions_differ: boolean // 안내 문안 값이 소개 페이지 값과 다름
  intro_stale: boolean // 소개글 바탕 사실이 바뀜
  headline_suggestion: string
  publish_gate: string | null
  findings: Finding[]
  running_job: string | null
}

/** GET·PUT …/pages/event_page/inputs. PUT 본문은 AttendeeInputsSave<EventPageInputs>(base_sha256 CAS, 다르면 409 conflict). */
export interface EventPageInputsView {
  inputs: EventPageInputs
  sha256: string
}

/** POST …/intro/check — 저장 없이 검사(kind: 소개글·한 줄 요약). */
export interface EventIntroCheckRequest {
  text: string
  kind: 'intro' | 'headline'
}
export interface EventIntroCheckView {
  findings: Finding[]
}

/** POST …/intro/confirm — 검사를 통과한 글을 intro로 확정(걸리면 422, findings). */
export interface EventIntroConfirmRequest {
  text: string
}

/** POST …/speaker-consent — 이름 공개 켜기(동의를 받았다는 확인). */
export interface SpeakerConsentRequest {
  confirm: true
}

/** POST …/poster-qr. replace: 다른 주소가 있어도 바꿈. take_external: 포스터의 외부 신청 주소를 apply_url로 옮긴 뒤 바꿈(6-4). */
export interface EventPosterQrRequest {
  replace?: boolean
  take_external?: boolean
}
/** filled 넣음 · same 이미 같음 · other 다른 주소 · printed 인쇄·발주 뒤라 안 바꿈 · external 외부 신청 주소 · none 주소 없음. */
export interface EventPosterQrView {
  result: 'filled' | 'same' | 'other' | 'printed' | 'external' | 'none'
}

/** POST …/export/verify — 올린 주소를 한 번 열어 행사 표식을 맞춰 본다(바깥 접속 1회, 7-2). */
export interface EventExportVerifyRequest {
  url: string
}

export type EventPagePreviewView = 'mobile' | 'desktop'

/** GET …/intro/draft/{job_id} — 끝난 AI 초안 작업의 결과(초안 글과 그 글의 검사 결과). */
export interface IntroDraftResult {
  text: string
  findings: Finding[]
}

// ---- 모집: 가져오기·대기 (attendee/recruit.py) ----

/** GET …/pages/recruit_page/pull/{job_id}. 이어서 3단계 previewRosterImport·commitRosterImport(같은 import_id). */
export interface RecruitPullResult {
  import_id: string | null
  preview: RosterImportPreview | null
  fetched: number
  test_rows: number
  waitlist: number
  quarantined: number
  next_seq: number
  test_checked: boolean
  findings: Finding[]
}

export interface WaitlistEntry {
  root: string
  wl_no: number
  received_at: string
  values: Record<string, unknown> // 명단 필드 값(화면 상태에만)
  promoted_at: string | null
}

export interface WaitlistFile {
  format: number
  entries: WaitlistEntry[]
}

export interface WaitlistPromoteRequest {
  base_revision: number
}

// ---- 전자서명 (attendee/esign_api.py) ----

export interface MatchChange {
  at: string
  from_id: string | null
  to_id: string | null
  match: EsignMatch
}

/** 서명 기록 한 줄. 서명 그림은 esignSigUrl(rid)로 따로 본다. */
export interface EsignRecord {
  rid: string
  root: string
  supersedes: string | null
  access: 'shared' | 'personal' | 'kiosk'
  ref: string | null
  name: string // 참석자가 입력한 원문
  affiliation: string
  position: string
  signed_at: string
  png_sha256: string
  png_file: string
  match: EsignMatch
  match_method: 'auto' | 'staff'
  affiliation_differs: boolean
  attendee_id: string | null
  history: MatchChange[]
  reflected: boolean
}

/** GET …/pages/esign/records. counts: matched·check·offlist·dup·reflected. */
export interface EsignRecordsView {
  records: EsignRecord[]
  counts: Record<string, number>
  last_seq: number
  purpose: 'evidence' | 'attendance_only'
  desk_text: string
  files: string[] // private/outputs/esign/ PDF → esignFileUrl
  findings: Finding[]
  running_job: JobView | null
}

/** PUT …/pages/esign/records/{rid} 본문. 이전 값은 history에 쌓이고 match_method='staff'. */
export interface EsignMatchUpdate {
  attendee_id: string | null
  match: EsignMatch
}

/** POST …/pages/esign/pull, …/pages/survey/pull 본문. purge=true면 가져온 행을 구글 쪽에서 바로 지움(질문 8). */
export interface PagePullRequest {
  purge?: boolean
}

export interface EsignExportRequest {
  edition?: 'work' | 'evidence'
}

/** POST …/pages/esign/evidence 응답. */
export interface EsignEvidenceView {
  inputs: EsignInputs
  files: string[] // private/retained/ 기준
  warnings: string[]
  findings: Finding[]
}

/** GET …/pages/esign/links — 공용 QR·현장 모드 주소(비밀 아님)와 개인 링크 수. */
export interface EsignLinksView {
  links: Record<string, string>
  personal: boolean
  personal_count: number
  window_text: string
  purpose: 'evidence' | 'attendance_only'
  desk_text: string
}

/** GET …/pages/esign/personal-links — 명단 id → 개인 서명 링크(no-store). 화면 상태에만 둔다. */
export interface EsignPersonalLinksView {
  field: string // '〔서명 링크〕'
  links: Record<string, string>
}

// ---- 만족도 (attendee/survey.py·survey_api.py) ----

export interface SurveyQuestionStat {
  id: string
  n: number
  mean: number | null
  sd: number | null
  freq: number[] // 1~5 각 건수
  text_count: number
}

export interface GroupStat {
  n: number
  mean: number | null // n < 3이면 null
}

/** outputs/survey/summary.json — 원문 없음. */
export interface SurveySummary {
  computed_at: string
  responses: number
  attendees: number | null
  response_rate: number | null
  mean5: number | null
  score100: number | null
  score100_formula: Score100Formula
  by_group: Record<string, GroupStat>
  questions: SurveyQuestionStat[]
  target_met: boolean | null
  free_text_summary: string
  findings: Finding[]
}

/** GET …/pages/survey/pull/{job_id} — 값 없음(건수·집계만). */
export interface SurveyPullResult {
  fetched: number
  test_rows: number
  quarantined: number
  purged: number | null
  remaining: number | null
  purge_error: string
  next_seq: number
  test_checked: boolean
  summary: SurveySummary | null
  findings: Finding[]
}

/** GET …/pages/survey/template 질의. bank는 문항 은행 key 목록. */
export interface SurveyTemplateQuery {
  template?: SurveyTemplate
  session?: boolean
  presenter?: boolean
  bank?: string[]
}

/** GET …/pages/survey/bank — key → {kind, label}. */
export type SurveyBank = Record<string, { kind: SurveyQuestionKind; label: string }>

export interface SurveySummaryRequest {
  score100_formula?: Score100Formula | null
}

export interface FreeTextItem {
  text: string
  group: string
  contact_shape: boolean // 전화·이메일 형태(주의 표시)
}

export interface FreeTextBlock {
  id: string // t1 · why_s1
  label: string
  items: FreeTextItem[]
}

/** GET …/pages/survey/free-text — 원문·초안·확정본(로컬 화면 전용, no-store). */
export interface FreeTextView {
  blocks: FreeTextBlock[]
  draft: string
  draft_at: string | null
  confirmed: string
}

export interface FreeTextRequest {
  text: string
}

export interface FileColumn {
  key: string
  label: string
  samples: string[]
}

export interface FileQuarantine {
  row: number
  column: string
  reason: string
}

/** POST …/pages/survey/import(·/preview) 응답. mapping: 열 key → 문항 id | 'group' | 'at' | '버림'. */
export interface SurveyImportPreview {
  import_id: string
  sheets: string[]
  sheet: string
  header_row: number
  columns: FileColumn[]
  mapping: Record<string, string>
  rows: number
  valid: number
  quarantined: FileQuarantine[]
  dropped_answers: number
  unmapped_questions: string[]
  findings: Finding[]
}

export interface SurveyImportMapping {
  mapping?: Record<string, string> // 비우면 다시 추정
  sheet?: string | null
  header_row?: number | null
}

export const SURVEY_EXPORT_FORMATS = ['xlsx', 'md', 'svg', 'png', 'raw'] as const
export type SurveyExportFormat = (typeof SURVEY_EXPORT_FORMATS)[number]

export interface SurveyExportRequest {
  formats?: SurveyExportFormat[]
}

/** files는 행사 폴더 기준 상대 경로. private_files는 원문 표(개인정보 포함 가능). */
export interface SurveyExportResult {
  files: string[]
  private_files: string[]
  findings: Finding[]
}

// ---- 6단계 회계: 공통 (contracts.AccountingView, accounting/api.py) ------------------------------------
// stage6-design 7-1·7-2. 2026-11-20 대표 지시로 외부 회계 시스템 연동(초안 저장·지출 서류 준비·엔진 연동)은 뺐다 —
// 회계 모듈은 영수증 인식 하나다.

export const ACCOUNTING_MODULES = ['receipts'] as const
export type AccountingModule = (typeof ACCOUNTING_MODULES)[number]
export const ACCOUNTING_MODULE_LABELS: Record<AccountingModule, string> = {
  receipts: '영수증 인식',
}

export function isAccountingModule(id: string): id is AccountingModule {
  return (ACCOUNTING_MODULES as readonly string[]).includes(id)
}

/** 공통 회계 보기(contracts.AccountingView). records는 아래 ReceiptsView로 좁혀 쓴다. */
export interface AccountingView {
  module: AccountingModule
  inputs: Record<string, unknown>
  inputs_sha256: string // CAS
  records: unknown[]
  changed: string[]
  findings: Finding[]
}

/** GET …/{module}/inputs 응답. */
export interface AccountingInputsView<T = Record<string, unknown>> {
  inputs: T
  sha256: string
  saved: boolean
}

export interface AccountingInputsSave<T = Record<string, unknown>> {
  inputs: T
  base_sha256: string | null
}

// ---- 6단계 회계: 영수증 (contracts.Receipt*, accounting/receipts.py·receipts_api.py) ----------------

export const EVIDENCE_KINDS = [
  'card_slip', 'tax_invoice_e', 'tax_invoice_paper', 'invoice', 'transaction_statement', 'cash_receipt',
  'simple_receipt', 'delivery_app', 'payment_receipt', 'other_receipt',
  'photo', 'minutes', 'quote', 'personal_card_reason', 'card_statement', 'other_doc',
] as const
export type EvidenceKind = (typeof EVIDENCE_KINDS)[number]
/** 모델 출력용 증빙 종류 — 영수증류 10종(사진·회의록 등은 인식하지 않음). */
export const RECEIPT_DOC_TYPES = [
  'card_slip', 'tax_invoice_e', 'tax_invoice_paper', 'invoice', 'transaction_statement', 'cash_receipt',
  'simple_receipt', 'delivery_app', 'payment_receipt', 'other_receipt',
] as const
export type ReceiptDocType = (typeof RECEIPT_DOC_TYPES)[number]
export const EVIDENCE_KIND_LABELS: Record<EvidenceKind, string> = {
  card_slip: '카드 매출전표',
  tax_invoice_e: '전자세금계산서',
  tax_invoice_paper: '종이 세금계산서',
  invoice: '계산서',
  transaction_statement: '거래명세서',
  cash_receipt: '현금영수증',
  simple_receipt: '간이영수증',
  delivery_app: '배달앱 영수증',
  payment_receipt: '결제 영수증',
  other_receipt: '기타 영수증',
  photo: '사진(물품·행사)',
  minutes: '회의록',
  quote: '견적서',
  personal_card_reason: '개인카드 사용 사유서',
  card_statement: '카드 사용내역서',
  other_doc: '기타 서류',
}

export interface ReceiptLine {
  item: string
  spec: string
  qty: number | null
  unit_price: number | null
  amount: number | null
}

export interface ReceiptExtract {
  doc_type: ReceiptDocType | null
  merchant: string | null
  supplier_biz_no: string | null
  buyer_biz_no: string | null
  issued_date: string | null // 'YYYY-MM-DD'(시간대 없음)
  issued_time: string | null // 'HH:MM[:SS]'
  approval_no: string | null
  supply: number | null
  vat: number | null
  service_fee: number | null
  total: number | null
  card_last4: string | null // 끝 4자리만
  cash_receipt_purpose: 'expense' | 'deduction' | null
  receipt_or_claim: 'receipt' | 'claim' | null
  lines: ReceiptLine[]
  receiver_signed: boolean | null
}

export const FIELD_STATES = ['ai', 'ai_rejected', 'user'] as const
export type FieldState = (typeof FIELD_STATES)[number]
export const FIELD_STATE_LABELS: Record<FieldState, string> = {
  ai: '모델이 읽음',
  ai_rejected: '비움(사람 입력)',
  user: '사람',
}

export const RECEIPT_STATUSES = ['uploaded', 'recognized', 'confirmed', 'excluded'] as const
export type ReceiptStatus = (typeof RECEIPT_STATUSES)[number]
export const RECEIPT_STATUS_LABELS: Record<ReceiptStatus, string> = {
  uploaded: '올림',
  recognized: '인식함',
  confirmed: '확정',
  excluded: '제외',
}

export interface ReceiptRecord {
  id: string // 'rc_…'
  file: string | null // 원본을 지웠으면 null(기록은 남는다)
  recog_file: string | null
  sha256: string | null
  kind: EvidenceKind
  uploaded_at: string
  method: 'vision' | 'pdf_text' | 'manual' | 'none'
  provider: string | null
  model: string | null
  elapsed_s: number | null
  extracted: ReceiptExtract | null
  confirmed: ReceiptExtract | null
  field_state: Record<string, FieldState>
  qualified: boolean | null
  personal_card: boolean
  status: ReceiptStatus
  findings: Finding[]
}

/** POST …/receipts/files 응답. same_file = 같은 원본이 이미 있어 새로 저장하지 않은 기록 id. */
export interface ReceiptUploadResult {
  records: ReceiptRecord[]
  same_file: string[]
}

/** 올릴 원본 하나와 (사진이면) 브라우저가 만든 인식용 파생본 JPEG(긴 변 1,600px). */
export interface ReceiptUploadItem {
  file: File | Blob
  filename?: string
  recog?: Blob | null
}

export interface ReceiptRecognizeRequest {
  ids: string[]
}

export const RECEIPT_UPDATE_ACTIONS = ['save', 'confirm', 'exclude', 'reopen'] as const
export type ReceiptUpdateAction = (typeof RECEIPT_UPDATE_ACTIONS)[number]

/** PUT …/receipts/records/{rc_id} 본문. confirmed는 칸 일부만 보내도 된다. */
export interface ReceiptUpdate {
  action?: ReceiptUpdateAction
  confirmed?: Partial<ReceiptExtract> | null
  kind?: EvidenceKind | null
  personal_card?: boolean | null
  /** confirm 때: 검사에 걸려 비운 칸 가운데 사람이 '원본에 없음'으로 확인한 칸 */
  blank_ok?: (keyof ReceiptExtract)[]
}

/** 원본이 남아 있는 기록(GET …/receipts/originals). 기록 없는 receipts/ 파일은 status 'orphan'. 파일 이름·값은 없다. */
export interface ReceiptOriginal {
  id: string
  kind: string
  uploaded_at: string
  status: string
}

/** POST …/receipts/originals/delete 본문(사람 확인 뒤). 없는 id는 404, confirm이 없으면 422. */
export interface ReceiptOriginalsDeleteRequest {
  ids: string[]
  confirm: true
}

export interface ReceiptOriginalsDeleteView {
  deleted: number
}

/** GET …/accounting/receipts(records = ReceiptRecord). */
export interface ReceiptsView extends AccountingView {
  module: 'receipts'
  records: ReceiptRecord[]
}

/** 영수증 인식 작업이 내는 장별 결과(작업 결과는 화면이 기록을 다시 읽어 본다). */
export interface ReceiptRecognizeSummary {
  done: string[]
  rejected: string[]
  manual: string[]
  removed: string[]
  skipped: string[]
}

// =============================================================================
// 7단계 — 마무리: 결과보고·회고·기능 요청·요청함 (docs/stage7-design.md 6장, contracts.py '7단계 마무리',
// report/api.py, retro/api.py·carry.py, feedback/api.py·admin_api.py·precheck.py·colleague.py·inbox.py·report.py·issue.py)
// 화면 갈래 A(기능 요청 탭·요청함)와 B(회고·결과보고·지난 회고 카드)가 이 타입과 아래 api 호출만 쓴다.
// 요청 받는 곳 코드·제출 토큰·관리 열쇠는 이 층 밖(브라우저 저장소·주소·console)에 두지 않는다.
// =============================================================================

// ---- 결과보고 (report/api.py, contracts ReportInputs·ReportFacts·ReportSnapshot) ----------------------

export type ReportProfile = '기본' | '대학혁신' | '사업단' | '국가R&D'
export const REPORT_PROFILES: ReportProfile[] = ['기본', '대학혁신', '사업단', '국가R&D']
export type ReportPart = 'main' | 'summary' | 'approval_body'
export const REPORT_PARTS: ReportPart[] = ['main', 'summary', 'approval_body']
export const REPORT_PART_LABELS: Record<ReportPart, string> = { main: '상세', summary: '1장 요약', approval_body: '기안 본문' }
/** AI가 쓰는 part(생성 part 고르기). 기안 본문은 코드가 사실 묶음에서 짓는다(3-1-5). */
export const REPORT_AI_PARTS = ['main', 'summary'] as const
export type ReportAiPart = (typeof REPORT_AI_PARTS)[number]
/** 프로필별 기본 part(contracts.PROFILE_PARTS, 질문 7). ReportInputs.parts가 null이면 이것. */
export const REPORT_PROFILE_PARTS: Record<ReportProfile, ReportPart[]> = {
  기본: ['summary', 'approval_body'],
  대학혁신: ['summary', 'approval_body'],
  사업단: ['summary', 'main'],
  '국가R&D': ['main', 'approval_body'],
}
/** 명단 붙임 '켬 제안' 프로필(contracts.PROFILE_ROSTER_SUGGEST, S4). */
export const REPORT_ROSTER_SUGGEST: ReportProfile[] = ['대학혁신', '사업단', '국가R&D']
export type ReportPhotoSlot = '모집 안내' | '행사장' | '운영' | '단체' | '기타'
export const REPORT_PHOTO_SLOTS: ReportPhotoSlot[] = ['모집 안내', '행사장', '운영', '단체', '기타']
/** 사진 올리기 상한(3-1-6): 10MB, 긴 변 2,000px(브라우저가 다시 그린 JPEG). */
export const REPORT_PHOTO_MAX_BYTES = 10 * 1024 * 1024
export const REPORT_PHOTO_LONG_SIDE = 2000
export type ReportChangeField = 'date' | 'time' | 'venue' | 'capacity' | 'program'
export type ReportRetroState = '확정' | '메모' | '없음'

export interface ReportTarget {
  label: string
  target: string
  actual: string | null
}

export interface ReportChange {
  field: ReportChangeField
  before: string
  reason: string
}

export interface ReportPhoto {
  id: string
  slot: ReportPhotoSlot
  caption: string
  taken_on: string | null // EXIF 촬영일 또는 사람. 행사일로 자동 채우지 않음
  taken_on_source: 'exif' | 'human' | null
  identifiable: boolean // 얼굴이 식별되는 근접 사진
  use_in_report: boolean
  source: 'upload' | 'receipts' | 'poster'
}

/** 결과보고 [입력] 탭(contracts.ReportInputs). changes 아래 사람 칸은 AI로 가지 않는다. */
export interface ReportInputs {
  profile: ReportProfile
  parts: ReportPart[] | null
  attendance_override: number | null
  attendance_note: string
  population: number | null
  targets: ReportTarget[]
  results: PressResult[]
  changes: ReportChange[]
  qna: string[]
  sign_block: Record<string, string>
  previous_event_id: string | null
  org_count: number | null
  press_count: number | null
  roster_attachment: boolean | null
  retro_use_memo: boolean
  retro_skip?: boolean // [회고 없이] — 메모 상태여도 회고 없이 쓴다(생성 전 확인을 끈다)
  photos: ReportPhoto[]
}

export interface SurveyQuestionRank {
  id: string
  label: string
  mean: number | null
  group: '높음' | '중간' | '낮음'
}

export interface SurveyArtifactSummary {
  responses: number
  attendees: number | null
  response_rate: number | null
  mean5: number | null
  score100: number | null
  score100_formula: string
  target_score: number | null
  target_met: boolean | null
  questions: SurveyQuestionRank[]
  free_text_summary: string
  warnings: Array<'부풀리기 의심' | '응답 적음'>
  summary_sha256: string | null
}

export interface RetroArtifactSummary {
  finalized_at: string | null
  next_items: Array<{ id: string; area: string; text: string }>
  good_for_report: Array<{ id: string; text: string }>
  bad_for_report: Array<{ id: string; text: string }>
  summary_sha256: string | null
}

export interface FactAttendance {
  capacity: number | null
  applied: number | null
  checked_in: number | null // null = 미반영(0명과 다름)
  walk_in: number
  used: number | null
  rate: number | null
  by_role: Record<string, number>
  source: 'roster' | 'counts_file' | 'override'
}

export interface FactSpend {
  budget_total: number // 예산표(계획서) 합계
  receipts_total: number // 확정 영수증 합계 = 집행액
  receipts_confirmed: number // 확정 영수증 수
  rate: number | null // 확정 영수증 합 ÷ 예산표 합계
  by_category: Record<string, number> // 비목 → 계획 예산(영수증에는 비목 칸이 없다)
}

export interface ReportFacts {
  attendance: FactAttendance
  survey: SurveyArtifactSummary | null
  spend: FactSpend
  retro: RetroArtifactSummary | null
  retro_state: ReportRetroState
  changes_found: string[]
  sources: Record<string, string> // 원천 상태 문구
  signin_files: number
  missing_required: string[]
}

export interface ReportChangeRow {
  field: ReportChangeField // 서버는 계획 당시 값과 다른 칸만(ReportChange.field와 같은 값)
  label: string
  before: string | null // null = 옛 계획서(변경 전 값을 사람이 쓴다)
  after: string
}

/** GET …/report/facts (저장하지 않음). */
export interface ReportFactsView {
  facts: ReportFacts
  changes: ReportChangeRow[]
  roster_suggest: boolean
  retro_state: string
  save_warnings: string[]
  needs_confirm: string[] // 생성 전 확인 창(출석 미반영·부풀리기 의심·회고 메모)
  identifiable_photos: number // 내보내기 확인 창 '얼굴이 식별되는 사진 n장'(S5)
}

export interface ReportReceiptPhoto {
  id: string
  uploaded_at: string
}

export interface ReportPhotosView {
  photos: ReportPhoto[]
  receipt_photos: ReportReceiptPhoto[]
  under14: boolean
}

export interface ReportFromReceiptRequest {
  receipt_id: string
  slot: ReportPhotoSlot
}

/** 사진 올리기 칸(multipart). 원래 파일 이름은 보내지 않는다 — 이름은 서버가 짓는다. */
export interface ReportPhotoUpload {
  slot: ReportPhotoSlot
  identifiable: boolean
  taken_on: string | null
}

export interface ReportSnapshot {
  event_id: string
  title: string
  date: string
  venue: string
  kind: string
  profile: ReportProfile
  applied: number | null
  checked_in: number | null
  by_role: Record<string, number>
  responses: number | null
  response_rate: number | null
  mean5: number | null
  score100: number | null
  target_score: number | null
  survey_warning: boolean
  targets: ReportTarget[]
  org_count: number | null
  press_count: number | null
  spend_amount: number // 집행액(확정 영수증 합)
  spend_rate: number | null
  results_count: number
  photos: number
  finalized_at: string
}

export interface ReportSnapshotView {
  snapshot: ReportSnapshot | null
  history: number
}

// ---- 회고 (retro/api.py·carry.py, contracts RetroRecord …) -----------------------------------------------

export type RetroArea = '일정' | '장소' | '홍보' | '참석자' | '진행' | '준비물' | '회계' | '기타'
export const RETRO_AREAS: RetroArea[] = ['일정', '장소', '홍보', '참석자', '진행', '준비물', '회계', '기타']
export type RetroSection = 'good' | 'bad' | 'next'
export const RETRO_SECTIONS: RetroSection[] = ['good', 'bad', 'next']
export const RETRO_SECTION_LABELS: Record<RetroSection, string> = { good: '잘된 점', bad: '아쉬운 점', next: '다음에 바꿀 점' }
export type RetroFactCard = 'schedule' | 'early' | 'attendance' | 'survey' | 'spend' | 'promo' | 'carry'
export const RETRO_FACT_CARDS: RetroFactCard[] = ['schedule', 'early', 'attendance', 'survey', 'spend', 'promo', 'carry']
export const RETRO_FACT_CARD_LABELS: Record<RetroFactCard, string> = {
  schedule: '일정',
  early: '일찍 끝낸 업무',
  attendance: '출석',
  survey: '만족도',
  spend: '비용',
  promo: '홍보',
  carry: '지난 회고 이어받기',
}
export type RetroState = '메모' | '확정'
export type CarryChoice = '반영함' | '해당 없음' | '일정 업무로'
export const CARRY_CHOICES: CarryChoice[] = ['반영함', '해당 없음', '일정 업무로']
/** 회고 항목 id 형식(contracts.RETRO_ID_RE). 화면이 새 항목 id를 지을 때 지킨다. */
export const RETRO_ID_PATTERN = /^[A-Za-z0-9_-]{1,40}$/

export interface RetroDetail {
  situation: string
  cause: string // 늘 (추정)
  action: string
  prevention: string
}

export interface RetroItem {
  id: string
  section: RetroSection
  area: RetroArea
  text: string // 120자
  detail: RetroDetail | null
  sources: string[] // RetroFactLine.id
  origin: 'human' | 'ai'
  for_report: boolean
}

export interface RetroFactLine {
  id: string
  card: RetroFactCard
  text: string
  task_key: string | null
  late_days: number | null
}

export interface RetroSuggestion {
  section: RetroSection
  area: RetroArea
  text: string
  sources: string[]
}

export interface RetroVenueNote {
  venue: string
  text: string
}

/** 업체 메모 — 상호·연락처 칸이 없다(S7). */
export interface RetroVendorNote {
  vendor_kind: string
  text: string
}

export interface RetroRecord {
  schema_version: 1
  state: RetroState
  revision: number
  facts: RetroFactLine[]
  facts_at: string | null
  items: RetroItem[]
  suggestions: RetroSuggestion[]
  venue_notes: RetroVenueNote[]
  vendor_notes: RetroVendorNote[]
  finalized_at: string | null
  updated_at: string | null
}

/** PUT …/retro 본문. base_revision이 저장된 revision과 다르면 409 conflict. */
export interface RetroSave {
  base_revision: number
  items: RetroItem[]
  venue_notes: RetroVenueNote[]
  vendor_notes: RetroVendorNote[]
}

/** 마지막 AI 제안 결과(retro/suggest.py write_outcome). 값 없음 — 건수·문구만. */
export interface RetroSuggestOutcome {
  job_id: string
  at: string
  provider_id: string
  kept: number
  dropped_sources: number
  dropped_names: number
  dropped_dup: number
  unreadable: boolean
  message: string
}

/** GET·PUT …/retro (no-store). pasted는 이 PC 화면 전용 — AI로 가지 않는다. */
export interface RetroView {
  event_id: string
  record: RetroRecord
  facts: RetroFactLine[] // 메모: 지금 계산 / 확정: 확정 때 스냅샷
  facts_live: boolean
  pasted: string[]
  findings: Finding[]
  suggestion_findings: Finding[][]
  suggest_outcome: RetroSuggestOutcome | null
  running_job?: JobView | null // 진행 중인 AI 제안 작업 — 화면을 다시 열면 이어 붙는다
  role_notice: string
}

export interface RetroPastedSave {
  texts: string[]
}

export interface RetroPastedView {
  pasted: string[]
  findings: Finding[]
}

export interface RetroFinalizeRequest {
  base_revision?: number | null
  clear_pasted?: boolean // 기본 true(3-2-9)
}

export interface RetroSuggestStatus {
  job: JobView
  outcome: RetroSuggestOutcome | null
}

/** 지난 회고 후보(retro/carry.Candidate). id는 행사 id 또는 'lib:<해시16>'(가져온 회고). */
export interface RetroCandidate {
  id: string
  source: string // event | library
  title: string
  kind: string
  venue: string
  date: string
  next_count: number
  same_kind: boolean
  title_overlap: number
  same_venue: boolean
}

export interface CarryState {
  from_event_id: string
  item_id: string
  state: CarryChoice | null
  task_key: string | null
}

export interface CarryFile {
  from_event_id: string | null
  items: CarryState[]
}

export interface CarryItemView {
  item_id: string
  area: string
  text: string
  state: string | null
  task_key: string | null
  missing: boolean // 출처 회고에 이 항목이 없어짐
}

export interface VenueNoteView {
  venue: string
  text: string
  from_title: string
}

export interface CarryView {
  from_event_id: string | null
  source: RetroCandidate | null
  missing: boolean // 출처 회고를 찾지 못함('원본 없음')
  items: CarryItemView[]
  venue_notes: VenueNoteView[]
}

export interface CarryTaskRequest {
  offset_days: number
  title?: string | null
}

export interface OffsetSuggestion {
  task_key: string
  title: string
  late_days: number
  default_offset: number
  current_offset: number
  suggested_offset: number
  has_override: boolean
  message: string
}

/** 오프셋 제안. [적용]은 patchTask(…, {offset_override}) — 같은 PATCH /schedule/{key}. */
export interface OffsetView {
  from_event_id: string | null
  suggestions: OffsetSuggestion[]
  feature_request_drafts: string[] // 기능 요청 탭에 넘길 초안 글(사람이 보내기 전에 고침)
}

// ---- 기능 요청 탭 — 동료 (feedback/api.py·precheck.py·colleague.py) --------------------------------------

export type FRKind = 'feature' | 'bug' | 'question'
export const FR_KINDS: FRKind[] = ['feature', 'bug', 'question']
export const FR_KIND_LABELS: Record<FRKind, string> = { feature: '기능 추가', bug: '고장·오류', question: '질문' }
export type FRStatus = '접수' | '검토 중' | '채택' | '보류' | '범위 밖' | '답변' | '중복' | '반영됨'
export const FR_STATUSES: FRStatus[] = ['접수', '검토 중', '채택', '보류', '범위 밖', '답변', '중복', '반영됨']
/** 보관 기한 기준 최종 상태(contracts.FR_FINAL_STATUSES, 결정 42). */
export const FR_FINAL_STATUSES: FRStatus[] = ['채택', '보류', '범위 밖', '답변', '중복', '반영됨']
/** 할 일이 끝난 상태(contracts.FR_CLOSED_STATUSES) — 채택·보류는 아직 할 일이 남았다. */
export const FR_CLOSED_STATUSES: FRStatus[] = ['범위 밖', '답변', '중복', '반영됨']
/** 요청 본문 상한(contracts.FeatureRequestDraft.text). */
export const FR_TEXT_MAX = 2000
/** 요청자 구분 번호(contracts.FR_LABEL_RE) — 이름 대신. */
export const FR_LABEL_PATTERN = /^(?:admin|c[0-9]{2,4})$/

/** 상황 정보 — 코드가 짓고 미리보기 뒤 체크로 보낸다. 행사 id·폴더 경로·오류 메시지 본문은 없다(S17). */
export interface FRContext {
  app_version: string
  os: string
  route: string // 화면 경로 틀('/events/:id/docs/:module')
  module: string | null
  last_error_code: string | null
}

export interface SentRequest {
  fr_id: string
  at: string
  text: string
  kind_user: FRKind
  status: FRStatus
  reply: string
  updated_at: string | null
}

/** 연결 상태. 요청 받는 곳 코드·제출 토큰 원문은 오지 않는다(저장 여부만). */
export interface FRConnectionView {
  connected: boolean
  label: string | null
  url_kind: string // 'none' · 'exec' · 'workspace' · 'other'
  token_saved: boolean
  token_error: string | null
}

export interface FRModuleOption {
  id: string
  name: string
}

export interface RequestsView {
  connection: FRConnectionView
  notice: string
  consent_state: string // '동의 여부 확인 전 — 미리 알리고 씀'
  modules: FRModuleOption[]
  sent: SentRequest[]
  ai_available: boolean // [AI로 정리]를 보일까(기본 AI가 정해져 있음). 아니면 원문만 보낸다(1.8)
  refreshed: boolean
  refresh_error: string | null
  refresh_error_code: string | null
}

/** 쓰기 칸(feedback/precheck.DraftIn). route는 화면이 아는 지금 경로 — 서버가 틀로 바꾼다. */
export interface FRDraftIn {
  kind_user: FRKind | null // 고르지 않아도 된다(1.8) — 서버가 요청서 종류 추정 → 기능 추가 순으로 정한다
  module_hint?: string | null
  text: string // 사람이 쓴 원문
  organized?: FROrganized | null // [AI로 정리] 뒤 사람이 고친 요청서 — 원문과 함께 보낸다
  include_context?: boolean
  route?: string | null
  module?: string | null
  last_error_code?: string | null
  confirm_warnings?: boolean
  sid?: string | null // 시간 초과 뒤 다시 보내기 중복 막기(같은 값을 다시 보냄)
}

/** 검사에 걸린 곳 하나(feedback/textcheck.Hit). excerpt는 이 PC 화면에만. */
export interface FRHit {
  kind: string
  level: 'block' | 'warn'
  start: number
  end: number
  excerpt: string
  field: string
  replace_with: string | null // 경칭 꼴 경고: 확인하면 [start:end]를 이 값으로 바꿔 보낸다
}

export interface FRCheckView {
  ok: boolean
  blocked: boolean
  needs_confirm: boolean
  hits: FRHit[]
  text: string // 보낼 글 = 미리보기
  length: number
  context: FRContext | null
  notice: string
  consent_state: string
}

/** 요청서(정리본, feedback/organize.Organized). AI가 만들고 사람이 고친다. */
export interface FROrganized {
  title: string
  problem: string
  wish: string
  steps: string
  screen: string
  kind_guess: FRKind | null
}

export interface FROrganizeRequest {
  text: string
  kind_user?: FRKind | null
  module_hint?: string | null
}

export interface FROrganizeResult {
  organized: FROrganized
  provider_id: string
}

export interface FRSubmitResult {
  fr_id: string
  at: string
  dup: boolean
  text: string // 실제로 보낸 글
  sent: SentRequest[]
}

export interface FRFileExport {
  filename: string // .uoufr.json
  content: string
}

export interface FRConnectionBody {
  code: string | null // null·빈 글이면 연결 끊기
}

// ---- 요청함 — 관리자 (feedback/admin_api.py·inbox.py·report.py·issue.py) ---------------------------------

/** 관리 열쇠 유무·요청함 ping. 열쇠 원문은 오지 않는다. */
export interface InboxAdminCheck {
  key_saved: boolean
  key_error: string | null
  url_kind: string
  reachable: boolean | null
  version_ok: boolean | null
  script_version: number | null
  expected_version: number
  code_sha_ok: boolean | null
  trigger: boolean | null
  rows: number | null
  error: string | null
  error_code: string | null
  consent_state: string
  show_admin: boolean
  issue_repo: string | null
  ai_available: boolean
}

export interface InboxScriptView {
  files: Record<string, string> // Code.gs·appsscript.json
  script_version: number
  code_sha: string | null
}

export interface InboxNewKeyRequest {
  rotate: boolean
}

/** 새 관리 열쇠 — 응답에 한 번만(no-store). 화면은 부품 상태에만 잠깐 두고 지운다. */
export interface InboxNewKeyView {
  key: string
  rotated: boolean
  message: string
}

export interface InboxImportKeyRequest {
  key: string
  replace: boolean
}

export interface InboxImportKeyView {
  saved: boolean
  checked: boolean
  message: string
}

export interface InboxAdminSettingsBody {
  inbox_admin_url?: string | null
  issue_repo?: string | null
  show_admin?: boolean | null
}

export interface ColleagueView {
  label: string
  name: string // 관리자 PC 화면 전용(요청함·AI로 가지 않음)
  created_at: string
  revoked_at: string | null
  file_only?: boolean // 코드 없이 파일로만 받는 동료
  requests: number
}

export interface NewColleagueRequest {
  name: string
  label?: string | null // 비우면 다음 cNN. 관리자 자신은 'admin'
  replace?: boolean
  connect_self?: boolean // 이 PC 요청 탭에 바로 연결 — 코드를 응답에 싣지 않음
  file_only?: boolean // 코드 없이 등록(요청함 없이 파일로만 받는 동료 — 3-3-2 대체 경로)
}

/** 동료 코드 만들기 응답 — code는 한 번만(no-store). */
export interface NewColleagueView {
  colleague: ColleagueView
  code: string | null
  connected_self: boolean
  message: string
}

export interface InboxRejected {
  fr_id?: string
  reason?: string
}

export interface InboxPullResult {
  imported: number
  skipped: number
  rejected: InboxRejected[]
  cleared: number
  clear_pending: number
  clear_error: string | null
  warnings: string[]
  next_seq: number
}

export interface InboxImportFileRequest {
  content: string
  label: string // 관리자가 고른 동료(파일에 적힌 라벨은 참고만)
}

export interface InboxImportResult {
  imported: number
  skipped: number
  rejected: InboxRejected[]
  file_label: string | null
  label: string
}

export interface InboxAnalyzeRequest {
  cluster?: boolean // 묶기(선택, 질문 40)
  fr_ids?: string[] | null
  redo?: boolean
}

export interface InboxReportHead {
  first_at: string | null
  last_at: string | null
  total: number
  requesters: number
  sources: Record<string, number>
  analyzed: number
  analyzed_at: string | null
  provider_id: string
  open: number
  cluster_hint: string | null
}

/** 요청 표 한 줄. text(원문)는 글자로만 그린다(S18) — HTML 해석·자동 링크 없음. */
export interface InboxItemRow {
  fr_id: string
  at: string
  label: string
  source: string
  file_label: string | null
  kind_user: string
  ai_kind: string | null
  kind_mismatch: boolean
  module_hint: string | null
  ai_module: string | null
  summary: string
  summary_state: string // none · ok · summary_failed · failed · edited
  difficulty: string | null
  injection: boolean
  personal_info: boolean
  needs_clarification: boolean
  clarification_question: string
  scope_note: string
  verdict: string | null // 판별 추천 fix · review · hold · out_of_scope · duplicate — 관리자가 확정(1.8)
  verdict_reason: string
  verdict_by: string // 'ai' · 'code'(중복 추정) · ''
  has_organized: boolean // 보낸 사람이 AI로 정리한 요청서가 함께 옴
  status: string
  reply: string
  reply_pushed: boolean
  issue_no: number | null
  blocks_release: boolean
  text: string
  text_expired: boolean
  app_version: string | null
  route: string | null
  last_error_code: string | null
}

export interface InboxGroupRow {
  id: string
  title: string
  relation: string
  member_ids: string[]
  count: number
  requesters: number
  modules: string[]
  kinds: string[]
  code_score: number
  code_priority: string
  ai_priority: string
  ai_reason: string
  confirmed: boolean
  decision: string | null
  issue_no: number | null
}

export interface InboxWarnRow {
  fr_id: string
  kind: string // 주입 표시 · 요약 실패 · 분석 실패 · 종류 불일치
  detail: string
}

export interface InboxStageRow {
  stage: number
  open_bugs: number
  blocking: number
}

export interface InboxReportView {
  head: InboxReportHead
  items: InboxItemRow[]
  groups: InboxGroupRow[]
  groups_error: string
  warnings: InboxWarnRow[]
  questions: string[] // fr_id
  out_of_scope: string[] // fr_id
  stages: InboxStageRow[]
  ai_available: boolean
  running_job?: JobView | null // 진행 중인 분석 작업 — 화면을 다시 열면 이어 붙는다
}

export interface FRInboxRecord {
  fr_id: string
  seq: number
  at: string
  label: string
  source: 'webapp' | 'file'
  file_label: string | null
  kind_user: FRKind
  module_hint: string | null
  text: string
  context: FRContext | null
  status: FRStatus
  reply: string
  final_at: string | null
  reply_pushed: boolean
}

export interface InboxItemPatch {
  status?: FRStatus | null
  reply?: string | null
  issue_no?: number | null
  clear_issue_no?: boolean
  summary_edit?: string | null
  blocks_release?: boolean | null
}

/** 상태·답 저장(저장 = 보냄). 보내지 못하면 pushed=false·push_error. 게이트에 걸리면 422 gate(hits). */
export interface InboxItemSaved {
  record: FRInboxRecord
  pushed: boolean
  push_error: string | null
  hits: FRHit[]
}

export interface InboxPushResult {
  pushed: number
  left: number
  error: string | null
}

export type InboxGroupDecision = '채택' | '보류' | '범위 밖'
export const INBOX_GROUP_DECISIONS: InboxGroupDecision[] = ['채택', '보류', '범위 밖']

export interface InboxGroupPatch {
  title?: string | null
  confirmed?: boolean | null
  decision?: InboxGroupDecision | '' | null // ''이면 지움
  issue_no?: number | null
  clear_issue_no?: boolean
  merge_with?: string | null
  split_out?: string[] | null
}

export type IssueTarget = 'item' | 'group'

/** 이슈 초안(게이트 결과 포함). 채택한 것만 — 아니면 409 not_adopted. */
export interface IssueDraft {
  id: string
  target: IssueTarget
  title: string
  body: string
  label: string
  repo: string | null
  issue_no: number | null
  hits: FRHit[]
  blocked: boolean
  member_ids: string[]
}

export interface IssueDraftEdit {
  target: IssueTarget
  title?: string | null
  body?: string | null
}

/** 저장한 초안 파일 + 고정 문자열 명령(posix·powershell·web). 명령에는 파일 경로만 든다. 앱은 gh를 실행하지 않는다. */
export interface IssueSavedFiles {
  title_path: string
  body_path: string
  commands: Record<string, string>
}

export interface InboxBoxImportResult {
  requests: number
  colleagues: number
}

/** 7단계 화면이 가려 읽는 오류 코드(backend 실재 — test_stage7_frontend_contract가 대조). */
export const STAGE7_ERROR_CODES = [
  'precheck', 'precheck_confirm', 'frsubmit', 'frsubmit_key', 'frsubmit_rate', 'frsubmit_busy',
  'inbox_key', 'inbox_key_exists', 'inbox_url', 'frinbox', 'frinbox_key', 'frinbox_version', 'colleague_exists',
  'gate', 'not_adopted', 'box_exists', 'retro_unavailable', 'invalid_state', 'conflict', 'provider', 'confirm',
] as const
export type Stage7ErrorCode = (typeof STAGE7_ERROR_CODES)[number]

/** GET /api/setup/defaults — 이 PC의 기본 경로(전체 경로). */
export interface SetupDefaults {
  events_root: string
  documents_dir: string
  sep: string
}

/** 폴더 선택 창을 여는 목적(창 제목이 달라진다). */
export type PickFolderPurpose = 'events_root' | 'font' | 'retro_share' | 'other'

/** POST /api/system/pick-folder — 고르면 path, 닫으면 cancelled, 못 열면 error(쉬운 말). */
export interface PickFolderResult {
  path: string | null
  cancelled: boolean
  error?: string | null
}

/** POST /api/system/open-folder — 행사 폴더(eventId) 또는 허용 범위 안 폴더(path)를 파일 탐색기로 연다. */
// folder: 행사 폴더 바로 아래 폴더 이름(읽지 못한 행사 폴더)
export type OpenFolderTarget = { eventId: string } | { path: string } | { folder: string }

export interface OpenFolderResult {
  ok: boolean
  error?: string | null
}

// ---- fetch 래퍼 ---------------------------------------------------------------

export const SESSION_EXPIRED_MESSAGE =
  '접속 확인이 끊겼습니다. 앱을 켠 검은 창(터미널)에 나온 주소(http://127.0.0.1:…/auth?t=… 로 시작)를 복사해 브라우저 주소 칸에 붙여 넣어 여세요. 그 창을 닫았거나 앱을 껐다면 앱을 다시 실행하세요. 새 주소로 브라우저가 저절로 열립니다.'

/** 접속 확인(세션)이 끊긴 오류인가 — [다시 시도]로는 풀리지 않아 화면이 단추를 감춘다. */
export function isSessionExpired(e: unknown): boolean {
  return e instanceof ApiError && e.code === 'session_expired'
}

export class ApiError extends Error {
  status: number
  code: string
  // 오류 본문의 detail. 없으면 undefined.
  detail?: unknown
  // 오류 본문 최상위 findings(지적 목록). 없으면 undefined.
  findings?: Finding[]
  // 7단계: 오류 본문 원래 모양(요청 보내기 전 검사 422 precheck·409 precheck_confirm의 check, 요청함 게이트 422 gate의 hits).
  // 화면은 직접 읽지 말고 precheckOf·gateHitsOf로 꺼낸다. 이 값을 console·저장소에 남기지 않는다.
  body?: unknown
  constructor(message: string, status: number, code: string, detail?: unknown, findings?: Finding[], body?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
    this.findings = findings
    this.body = body
  }
}

function errorFromBody(status: number, body: unknown): ApiError {
  if (status === 403) {
    // 서버가 접속 확인(토큰) 실패에 reason 'session'을 붙인다 — 그때만 다시 여는 안내를 보인다.
    // 다른 403(내장 묶음 고치기, 다른 주소에서 온 요청 등)은 서버가 쓴 이유 글을 그대로 보인다.
    const b = body && typeof body === 'object' ? (body as { reason?: unknown; error?: unknown }) : null
    if (b?.reason === 'session' || !b || typeof b.error !== 'string') return new ApiError(SESSION_EXPIRED_MESSAGE, 403, 'session_expired')
    return new ApiError(b.error, 403, 'forbidden', undefined, undefined, body)
  }
  if (body && typeof body === 'object') {
    const b = body as Partial<ErrorBody> & { detail?: unknown; findings?: unknown }
    if (typeof b.error === 'string') {
      const findings = Array.isArray(b.findings) ? (b.findings as Finding[]) : undefined
      return new ApiError(b.error, status, b.code ?? 'error', b.detail, findings, body)
    }
    // FastAPI 기본 검증 오류 형태({detail: [...]})도 읽을 수 있게 한다.
    if (Array.isArray(b.detail)) {
      const msgs = b.detail
        .map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : ''))
        .filter(Boolean)
      return new ApiError(msgs.join(' / ') || '입력값을 확인하세요.', status, 'invalid')
    }
    if (typeof b.detail === 'string') return new ApiError(b.detail, status, 'error')
  }
  if (status === 409) return new ApiError('다른 곳에서 바뀌었습니다.', status, 'revision_conflict')
  if (status === 404) return new ApiError('찾을 수 없습니다.', status, 'not_found')
  return new ApiError(`요청을 처리하지 못했습니다 (${status}).`, status, 'error')
}

// body가 FormData면(파일 올리기) 그대로 보낸다 — Content-Type(multipart 경계)은 브라우저가 붙인다.
async function request<T>(method: string, path: string, body?: unknown, headers?: Record<string, string>): Promise<T> {
  let res: Response
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData
  try {
    res = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers: {
        Accept: 'application/json',
        ...(body !== undefined && !isForm ? { 'Content-Type': 'application/json' } : {}),
        ...headers,
      },
      body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('앱 서버에 연결하지 못했습니다. 실행 창이 켜져 있는지 확인하세요.', 0, 'network')
  }
  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (!res.ok) throw errorFromBody(res.status, data)
  return data as T
}

const enc = encodeURIComponent

export const api = {
  // 설정
  getSettings: () => request<SettingsView>('GET', '/api/settings'),
  // createRoot가 참이면 없는 행사 폴더를 만든 뒤 저장한다(설정 화면의 [폴더 만들고 저장]). 거짓이면 없을 때 422 folder_missing
  putSettings: (s: Settings, opts?: { createRoot?: boolean }) =>
    request<SettingsView>('PUT', opts?.createRoot ? '/api/settings?create_root=true' : '/api/settings', s),
  // 이 PC의 기본 행사 루트(문서 폴더/행사도우미)와 문서 폴더 — 처음 실행 칸을 미리 채운다
  getSetupDefaults: () => request<SetupDefaults>('GET', '/api/setup/defaults'),
  // 처음 실행: 행사 루트를 정한다. create가 참이면 없는 폴더를 만든다(없고 거짓이면 422 folder_missing).
  setupEventsRoot: (path: string, create: boolean) =>
    request<SettingsView>('POST', '/api/setup/events-root', { path, create }),
  // 이 PC의 폴더 선택 창을 띄운다(사용자가 고를 때까지 기다린다). initial은 처음 보일 폴더(없는 폴더면 무시)
  pickFolder: (purpose: PickFolderPurpose, initial?: string) =>
    request<PickFolderResult>('POST', '/api/system/pick-folder', initial ? { purpose, initial } : { purpose }),
  // 행사 폴더나 허용 범위(행사 루트·앱 설정 폴더) 안 폴더를 파일 탐색기(Finder)로 연다
  openFolder: (target: OpenFolderTarget) =>
    request<OpenFolderResult>('POST', '/api/system/open-folder', 'eventId' in target ? { event_id: target.eventId } : 'folder' in target ? { folder: target.folder } : { path: target.path }),
  putSecret: (name: string, value: string) => request<unknown>('PUT', `/api/secrets/${enc(name)}`, { value }),
  deleteSecret: (name: string) => request<unknown>('DELETE', `/api/secrets/${enc(name)}`),
  checkProvider: (id: string) => request<ProviderStatus>('POST', `/api/providers/${enc(id)}/check`),
  // 저장하지 않은 공급자 점검(처음 실행·추가 중, D7)
  checkProviderConfig: (config: ProviderConfig) => request<ProviderStatus>('POST', '/api/providers/check', config),
  // 모델 선택지 — 저장된 공급자는 저장된 설정으로, 저장 전·종류를 바꾸는 중이면 kind로(서버가 캐시한다)
  providerModels: (id: string, kind: ProviderKind, refresh = false) =>
    request<ModelList>('GET', `/api/providers/${enc(id)}/models?kind=${enc(kind)}${refresh ? '&refresh=true' : ''}`),
  // 위쪽 막대 상태 칩 — CLI를 새로 부르지 않는 값만
  aiStatus: () => request<AiStatus>('GET', '/api/ai/status'),

  // MCP 커넥터 접근(설정 화면 'Claude 데스크톱 연결'). 브라우저 토큰으로만 부른다 — MCP 토큰으로는 403
  getMcpAccess: () => request<McpAccessView>('GET', '/api/mcp/access'),
  putMcpAccess: (level: McpLevel) => request<McpAccessView>('PUT', '/api/mcp/access', { level } satisfies McpAccessUpdate),

  // 행사
  listEvents: () => request<EventListView>('GET', '/api/events'),
  createEvent: (data: EventInput) => request<EventDetail | Event>('POST', '/api/events', data),
  getEvent: (id: string) => request<EventDetail>('GET', `/api/events/${enc(id)}`),
  // 읽을 때의 revision을 함께 보낸다. 다르면 서버가 409를 준다. 본문 형태: {revision, data}
  updateEvent: (id: string, data: EventInput, expectedRevision: number) =>
    request<EventDetail | Event>('PUT', `/api/events/${enc(id)}`, { revision: expectedRevision, data }),

  // 일정
  getSchedule: (id: string) => request<ScheduleView>('GET', `/api/events/${enc(id)}/schedule`),
  // 여러 업무를 한 번에 완료·건너뜀으로(만들기 전에 지난 업무 묶음)
  bulkPatchTasks: (id: string, keys: string[], status: TaskStatus) =>
    request<ScheduleView>('POST', `/api/events/${enc(id)}/schedule/bulk`, { keys, status }),
  // 행사 지우기 = 행사 폴더 안 '지운 행사' 폴더로 옮기기(되돌릴 수 있음)
  trashEvent: (id: string) => request<{ folder: string }>('DELETE', `/api/events/${enc(id)}`),
  listTrash: () => request<TrashedEvent[]>('GET', '/api/events/trash'),
  restoreEvent: (folder: string) =>
    request<{ folder: string; event_id: string | null }>('POST', `/api/events/trash/${enc(folder)}/restore`),
  patchTask: (id: string, key: string, patch: SchedulePatch) =>
    request<unknown>('PATCH', `/api/events/${enc(id)}/schedule/${enc(key)}`, patch),

  // 산출물·모듈
  getArtifacts: (id: string) => request<ArtifactView[]>('GET', `/api/events/${enc(id)}/artifacts`),
  getModules: () => request<ModuleView[]>('GET', '/api/modules'),
  /** 행사 종류별 기본 문서 구성(표는 backend registry.KIND_DEFAULT_MODULES 하나뿐). */
  getKindDefaults: () => request<KindDefaults>('GET', '/api/modules/kind-defaults'),

  // ---- 2단계: 문서 (docs/api.py) ----
  // 저장은 읽을 때 받은 sha256을 base_sha256으로 보낸다. 다르면 409 doc_conflict.
  getDoc: (id: string, module: string, part: DocPart = 'main') =>
    request<DocView>('GET', `${docPath(id, module)}${partQuery(part)}`),
  saveDoc: (id: string, module: string, body: DocSave, part: DocPart = 'main') =>
    request<DocView>('PUT', `${docPath(id, module)}${partQuery(part)}`, body),
  saveDocInputs: <M extends DocModuleId>(id: string, module: M, inputs: Partial<DocInputsMap[M]>) =>
    request<DocView>('PUT', `${docPath(id, module)}/inputs`, inputs),
  getGeneration: (id: string, module: string, genId: string, part: DocPart = 'main') =>
    request<GenerationText>('GET', `${docPath(id, module)}/generations/${enc(genId)}${partQuery(part)}`),
  // 생성본 채택. 고친 현재본은 사용자판으로 보존된다. base를 주면 디스크 해시와 비교(409 doc_conflict)
  adoptGeneration: (id: string, module: string, genId: string, baseSha256?: string | null) =>
    request<DocView>('POST', `${docPath(id, module)}/adopt/${enc(genId)}`, { base_sha256: baseSha256 ?? null }),
  // 새 초안 버리기(has_newer_generation 끔)
  dismissGeneration: (id: string, module: string, genId: string) =>
    request<DocView>('POST', `${docPath(id, module)}/dismiss/${enc(genId)}`),
  getPrivateNames: (id: string) => request<PrivateNames>('GET', `/api/events/${enc(id)}/private/names`),
  putPrivateNames: (id: string, names: PrivateNames) =>
    request<PrivateNames>('PUT', `/api/events/${enc(id)}/private/names`, names),
  /** 전자결재 본문 평문 등 내보낸 글 파일을 문자열로 읽는다(복사용). */
  getDocFileText: (id: string, module: string, name: string) => requestText(docFileUrl(id, module, name)),

  // ---- 2단계: 생성·작업 (pipeline/api.py) ----
  // 202 JobView. 422 invalid·provider, 409 job
  generateDoc: (id: string, module: string, body: GenerateRequest = {}) =>
    request<JobView>('POST', `${docPath(id, module)}/generate`, body),
  // 표 다시 채우기. 422 refill_refused, 409 doc_conflict
  refillDoc: (id: string, module: string, body: RefillRequest = {}) =>
    request<RefillView>('POST', `${docPath(id, module)}/refill`, body),
  // 202 JobView(exporting). 남은 표식·원고 없음이면 422 exporter
  exportDoc: (id: string, module: string, body: ExportRequest = {}) =>
    request<JobView>('POST', `${docPath(id, module)}/export`, body),
  // 6종 모두 만들기. 막힌 문서(필수 항목·이름 미확인·작업 중)는 skipped에 이유와 함께 온다
  generateAll: (id: string, body: GenerateAllRequest = {}) =>
    request<GenerateAllView>('POST', `/api/events/${enc(id)}/generate-all`, body),
  // 202 JobView(module_id 'budget_suggest'). 끝나면 getBudgetSuggestion으로 받는다(저장하지 않음)
  suggestBudget: (id: string, body: SuggestRequest = {}) =>
    request<JobView>('POST', `/api/events/${enc(id)}/budget/suggest`, body),
  getBudgetSuggestion: (id: string, jobId: string) =>
    request<BudgetSuggestion>('GET', `/api/events/${enc(id)}/budget/suggest/${enc(jobId)}`),

  // ---- 2단계: 작업 (jobs/api.py) ----
  getJob: (jobId: string) => request<JobView>('GET', `/api/jobs/${enc(jobId)}`),
  // 멈출 때까지 서버가 최대 10초 기다린 뒤 JobView를 준다
  cancelJob: (jobId: string) => request<JobView>('DELETE', `/api/jobs/${enc(jobId)}`),
  listEventJobs: (id: string) => request<JobView[]>('GET', `/api/events/${enc(id)}/jobs`),

  // ---- 2단계: 양식 묶음 (bundles/api.py) ----
  listBundles: () => request<BundleView[]>('GET', '/api/bundles'),
  getBundle: (bid: string) => request<BundleDetail>('GET', `/api/bundles/${enc(bid)}`),
  // 빈 묶음, 또는 from 묶음 복제
  createBundle: (body: BundleCreate) => request<BundleDetail>('POST', '/api/bundles', body),
  updateBundle: (bid: string, body: BundleUpdate) => request<BundleDetail>('PUT', `/api/bundles/${enc(bid)}`, body),
  deleteBundle: (bid: string) => request<null>('DELETE', `/api/bundles/${enc(bid)}`),
  // 묶음 zip 등록. 413 too_large
  importBundle: (file: File | Blob, filename?: string) =>
    request<BundleImportResult>('POST', '/api/bundles/import', fileForm(file, filename)),
  // 견본 HWPX 등록(내장 묶음은 403). 413 too_large, 422 official_form
  putBundleKind: (bid: string, module: string, file: File | Blob, filename?: string) =>
    request<KindUploadResult>('PUT', `/api/bundles/${enc(bid)}/kinds/${enc(module)}`, fileForm(file, filename)),
  deleteBundleKind: (bid: string, module: string) =>
    request<BundleView>('DELETE', `/api/bundles/${enc(bid)}/kinds/${enc(module)}`),
  getBundleGuide: (bid: string, module: string) =>
    request<TextBody>('GET', `/api/bundles/${enc(bid)}/guide/${enc(module)}`),
  putBundleGuide: (bid: string, module: string, text: string) =>
    request<TextBody>('PUT', `/api/bundles/${enc(bid)}/guide/${enc(module)}`, { text }),
  getBundleSkeleton: (bid: string, module: string) =>
    request<SkeletonView>('GET', `/api/bundles/${enc(bid)}/skeleton/${enc(module)}`),
  putBundleSkeleton: (bid: string, module: string, text: string) =>
    request<SkeletonView>('PUT', `/api/bundles/${enc(bid)}/skeleton/${enc(module)}`, { text }),
  deleteBundleSkeleton: (bid: string, module: string) =>
    request<SkeletonView>('DELETE', `/api/bundles/${enc(bid)}/skeleton/${enc(module)}`),
  // 견본 시험(지어낸 예시 행사로 생성·내보내기)
  bundleTry: (bid: string, module: string, body: SuggestRequest = {}) =>
    request<JobView>('POST', `/api/bundles/${enc(bid)}/try/${enc(module)}`, body),
  getBundleTrial: (jobId: string) => request<TrialView>('GET', `/api/bundle-trials/${enc(jobId)}`),

  // ---- 2단계: 기타 ----
  exporterCheck: () => request<ExporterCheck>('GET', '/api/exporter/check'),
  venueRules: () => request<VenueRuleRow[]>('GET', '/api/venue-rules'),

  // =========================================================================
  // 3단계. 모듈이 열리지 않았으면 모든 경로가 404 not_found.
  // 명단·개인정보는 ROSTER_MODULES(roster·nameplate·signin_paper·seating·parking·notice) 중 하나라도 열리면 열린다.
  // =========================================================================

  // ---- 명단 (roster/api.py) ----
  getRoster: (id: string) => request<RosterView>('GET', rosterPath(id)),
  // revision이 다르면 409 roster_conflict. 빠진 사람은 서버가 묘비로 남긴다(불참 처리는 attendance로)
  saveRoster: (id: string, body: RosterSave) => request<RosterView>('PUT', rosterPath(id), body),
  // 명단 파일 올리기(10MB). 413 too_large, 422 import_format(.xls 등). 원본 사본은 앱 캐시에(24시간)
  uploadRoster: (id: string, file: File | Blob, filename?: string) =>
    request<RosterImportPreview>('POST', `${rosterPath(id)}/imports`, fileForm(file, filename)),
  // 바꾼 열 대응으로 병합 계획 다시 계산
  previewRosterImport: (id: string, importId: string, mapping: ColumnMapping) =>
    request<RosterImportPreview>('POST', `${rosterPath(id)}/imports/${enc(importId)}/preview`, mapping),
  // 확정. 원본 사본을 지우고 열 대응을 기억한다. 409 roster_conflict, 422 invalid(성명 열 없음 등)
  commitRosterImport: (id: string, importId: string, body: RosterImportCommit) =>
    request<RosterView>('POST', `${rosterPath(id)}/imports/${enc(importId)}/commit`, body),
  // 가져오기 취소(원본 사본 삭제) → 204
  cancelRosterImport: (id: string, importId: string) =>
    request<null>('DELETE', `${rosterPath(id)}/imports/${enc(importId)}`),
  // 내빈·발표자를 시나리오 입력과 names.json으로(guest_no 유지) → 시나리오 DocView
  rosterToScenario: (id: string) => request<DocView>('POST', `${rosterPath(id)}/to-scenario`),
  // 당일 출석 반영. 사후 보도자료 actual_attendance가 비어 있으면 서버가 채운다
  rosterCheckin: (id: string, body: CheckinRequest) => request<RosterView>('POST', `${rosterPath(id)}/checkin`, body),
  // 5단계 전자서명 출석 후보(esign 모듈이 닫혀 있으면 404 — 화면은 '전자서명' 열을 숨긴다)
  esignCheckin: (id: string) => request<EsignCheckinView>('GET', `/api/events/${enc(id)}/pages/esign/checkin`),

  // ---- 인쇄: 명패·서명부 (printing/api.py) ----
  getPrintInputs: <M extends PrintModuleId>(id: string, module: M) =>
    request<PrintInputsMap[M]>('GET', `${printPath(id, module)}/inputs`),
  // resetFont=true면 명패의 고정 글꼴(font_sha256)을 푼다. 서명부 evidence는 바뀌지 않는다
  savePrintInputs: <M extends PrintModuleId>(id: string, module: M, inputs: PrintInputsMap[M], resetFont = false) =>
    request<PrintInputsMap[M]>('PUT', `${printPath(id, module)}/inputs${resetFont ? '?reset_font=1' : ''}`, inputs),
  // 202 JobView(kind print, 상태 exporting). 409 job. only_ids는 명패만
  startPrint: (id: string, module: PrintModuleId, body: PrintRequest = {}) =>
    request<JobView>('POST', printPath(id, module), body),
  // files·findings·stale·last_export. module 'seating'은 자리배치 출력
  getPrint: (id: string, module: PrintViewModuleId) => request<PrintView>('GET', printPath(id, module)),
  // 서명부를 지출 증빙으로 씀(재원·완결일·스캔본 20MB) → PrintView
  postSigninEvidence: (id: string, form: SigninEvidenceForm) => {
    const fd = new FormData()
    fd.append('funding', form.funding)
    if (form.completed_on) fd.append('completed_on', form.completed_on)
    if (form.file) fd.append('file', form.file)
    return request<PrintView>('POST', `${printPath(id, 'signin_paper')}/evidence`, fd)
  },

  // ---- 자리배치 (seating/api.py) ----
  getSeating: (id: string) => request<SeatingPlan>('GET', seatingPath(id)),
  // revision CAS. 다르면 409 roster_conflict
  saveSeating: (id: string, plan: SeatingPlan) => request<SeatingPlan>('PUT', seatingPath(id), plan),
  // 배치 틀(저장하지 않음)
  seatingTemplate: (id: string, body: SeatingTemplateRequest) =>
    request<SeatingPlan>('POST', `${seatingPath(id)}/template`, body),
  // 자동 배치 제안(저장하지 않음, 고정 좌석 유지)
  suggestSeating: (id: string, mode: SeatingSuggestMode = 'keep_pinned') =>
    request<SeatingPlan>('POST', `${seatingPath(id)}/suggest`, { mode }),
  // 배정을 명단 seat에 씀. 409 roster_conflict
  confirmSeating: (id: string, body: SeatingConfirmRequest) =>
    request<SeatingConfirmView>('POST', `${seatingPath(id)}/confirm`, body),
  getSeatingSvg: (id: string, names = true) => requestText(seatingSvgUrl(id, names)),
  getSeatingFindings: (id: string) => request<Finding[]>('GET', `${seatingPath(id)}/findings`),
  // 배치도·공개용 배치도·좌석표 PDF 출력(인쇄 API module 'seating') → 202 JobView(kind print). 409 job
  startSeatingPrint: (id: string) => request<JobView>('POST', printPath(id, 'seating'), {}),

  // ---- 주차 (parking/api.py). 점검·계정·세션은 행사와 무관 ----
  parkingCheck: () => request<ParkingCheck>('GET', '/api/parking/check'),
  // 보안 저장소 nicepark:default에 저장. 값은 돌려주지 않는다
  saveParkingAccount: (account: ParkingAccount) =>
    request<{ account_saved: boolean }>('PUT', '/api/parking/account', account),
  deleteParkingAccount: () => request<{ account_saved: boolean }>('DELETE', '/api/parking/account'),
  // 헤디드 로그인 → 202 JobView(kind parking_session, event_id '@global'). getJob으로 폴링.
  // 409 parking_busy, 422 engine·invalid(계정 없음)
  startParkingSession: () => request<JobView>('POST', '/api/parking/session'),
  // 실행 중이면 409 parking_busy
  deleteParkingSession: () => request<{ session: boolean }>('DELETE', '/api/parking/session'),
  getParking: (id: string) => request<ParkingView>('GET', parkingPath(id)),
  // revision CAS(409 roster_conflict). '차량번호 확정' 업무를 진행 중으로
  saveParkingTargets: (id: string, targets: ParkingTargets) =>
    request<ParkingView>('PUT', `${parkingPath(id)}/targets`, targets),
  // 명단에서 대상 제안(저장하지 않음). findings에 동의 모름·미동의·형식
  proposeParkingTargets: (id: string) => request<ParkingView>('POST', `${parkingPath(id)}/targets/from-roster`),
  // 202 JobView(kind parking, 상태 running). 409 parking_busy·job, 422 engine·invalid. [중지]는 cancelJob(최대 40초)
  startParkingRun: (id: string, body: ParkingRunRequest) => request<JobView>('POST', `${parkingPath(id)}/runs`, body),

  // ---- 안내 (notice/api.py). 문안 생성·저장·다시 채우기는 2단계 문서 경로(module 'notice') ----
  getNotice: (id: string) => request<NoticeView>('GET', noticePath(id)),
  // 연락처 목록(저장 안 함). 고른 id가 길 수 있어 본문으로 보낸다
  noticeRecipients: (id: string, query: RecipientsQuery) =>
    request<RecipientsView>('POST', `${noticePath(id)}/recipients`, query),
  // 받는 사람별 문안 CSV를 private/outputs/notice/에 쓴다 → noticeFileUrl(file)로 받기
  exportNotice: (id: string, body: NoticeExportRequest) =>
    request<NoticeExportResult>('POST', `${noticePath(id)}/export`, body),
  // 문서별 입력(대상군 등) 저장 — 2단계 PUT …/docs/notice/inputs
  saveNoticeInputs: (id: string, inputs: Partial<NoticeInputs>) =>
    request<DocView>('PUT', `${docPath(id, 'notice')}/inputs`, inputs),

  // ---- 개인정보 (privacy/api.py) ----
  getPrivacy: (id: string) => request<PrivacyView>('GET', privacyPath(id)),
  // 행사 화면용 기한 알림(값 없음)
  getPrivacyAlerts: (id: string) => request<string[]>('GET', `${privacyPath(id)}/alerts`),
  // 정산 완료 표시(on 없으면 오늘), clear면 지움
  markSettled: (id: string, body: SettledRequest = {}) => request<PrivacyView>('POST', `${privacyPath(id)}/settled`, body),
  // 확인 문구가 다르면 422 purge_confirm. 작업 중이면 409 job
  purgePrivacy: (id: string, body: PurgeRequest) => request<DeletionRecord>('POST', `${privacyPath(id)}/purge`, body),
  // 보존 스캔본(서명부 증빙)의 결의 완결일 — 사람이 넣는 값
  setRetainedDate: (id: string, body: RetainedDate) => request<PrivacyView>('PUT', `${privacyPath(id)}/retained`, body),

  // =========================================================================
  // 4단계 홍보물(stage4-design 7-2, 통합 보고의 최종 경로 표). 모듈이 열리지 않았으면 404 not_found.
  // 작업(202 JobView, kind promo)은 기존 getJob·cancelJob(DELETE /api/jobs/{id})으로 따라간다.
  // =========================================================================

  // ---- 공용 ----
  // 시그니처 후보(완전 일치 + 부분 일치). q는 부서·단과대 이름이라 개인정보가 아니다
  promoSignatures: (q: string) => request<SignatureList>('GET', `/api/promo/signatures?q=${enc(q)}`),

  // ---- 포스터 (promo/poster_api.py) ----
  getPoster: (id: string) => request<PromoView<PromoInputs>>('GET', promoPath(id, 'poster')),
  getPosterInputs: (id: string) => request<PromoInputs>('GET', `${promoPath(id, 'poster')}/inputs`),
  // 시그니처가 비면 서버가 자동으로 골라 저장한다. 모르는 판형은 422
  savePosterInputs: (id: string, inputs: PromoInputs) =>
    request<PromoInputs>('PUT', `${promoPath(id, 'poster')}/inputs`, inputs),
  // 행사 성격 한 줄 제안값(저장하지 않음)
  posterBriefSuggestion: (id: string) => request<BriefSuggestion>('GET', `${promoPath(id, 'poster')}/brief-suggestion`),
  // 시안 N개 → 202 JobView. 422 invalid·promo_fact_leak, 409 job
  posterVariants: (id: string, body: PromoVariantsRequest = {}) =>
    request<JobView>('POST', `${promoPath(id, 'poster')}/variants`, body),
  // 말로 고치기 → 202 JobView(새 시안, 대표는 그대로). 대표가 없으면 409 promo_no_variant
  posterRevise: (id: string, body: PromoReviseRequest) =>
    request<JobView>('POST', `${promoPath(id, 'poster')}/revise`, body),
  // 이 판형만 AI 시안 → 202 JobView. 끝나면 그 판형에 고정
  posterFormatAi: (id: string, fid: string, body: PromoFormatAiRequest = {}) =>
    request<JobView>('POST', `${promoPath(id, 'poster')}/formats/${enc(fid)}/ai`, body),
  // 대표로 고르기. 사용자 수정본이 있으면 replace_current일 때만 바꾼다. 409 conflict
  posterChoose: (id: string, vid: string, body: PromoChooseRequest = {}) =>
    request<PromoView<PromoInputs>>('POST', `${promoPath(id, 'poster')}/choose/${enc(vid)}`, body),
  // HTML 고치기 칸용 원문(JSON). 대표가 없으면 404. 화면에 문서로 띄우지 않는다(textarea에만)
  getPosterCurrent: (id: string) => request<PromoCurrentSource>('GET', `${promoPath(id, 'poster')}/current`),
  // 원문 저장 → 정제 → PromoView. 409 conflict(base 다름), 422 promo_html
  savePosterCurrent: (id: string, body: PromoCurrentRequest) =>
    request<PromoView<PromoInputs>>('PUT', `${promoPath(id, 'poster')}/current`, body),
  // 문구 표 저장. 잠긴 조각(사실 표식)을 바꾸면 422, 409 conflict
  savePosterRoles: (id: string, body: PromoRolesRequest) =>
    request<PromoView<PromoInputs>>('PUT', `${promoPath(id, 'poster')}/roles`, body),
  // 판형별 문구 덮어쓰기(title·subtitle·eyebrow·cta). 빈 글자는 덮어쓰기 풀기
  savePosterOverrides: (id: string, fid: string, body: PromoOverridesRequest) =>
    request<PromoView<PromoInputs>>('PUT', `${promoPath(id, 'poster')}/formats/${enc(fid)}/overrides`, body),
  // 판형 고정 바꾸기·풀기(vid null)
  setPosterFormatVariant: (id: string, fid: string, vid: string | null) =>
    request<PromoView<PromoInputs>>('PUT', `${promoPath(id, 'poster')}/formats/${enc(fid)}/variant`, { vid }),
  // 출력(PDF·PNG·HTML) → 202 JobView(exporting). 대표가 없으면 409 promo_no_variant
  renderPoster: (id: string, body: PromoRenderRequest = {}) =>
    request<JobView>('POST', `${promoPath(id, 'poster')}/render`, body),
  // 이전 행사 가져오기. 입력은 돌려주기만 한다(저장은 savePosterInputs로)
  importPoster: (id: string, body: PromoImportRequest) =>
    request<PromoImportView>('POST', `${promoPath(id, 'poster')}/import`, body),

  // ---- 현수막·배너 (promo/banner_api.py) ----
  bannerPresets: () => request<BannerPresetsView>('GET', '/api/promo/banner/presets'),
  getBanner: (id: string) => request<PromoView<BannerInputs>>('GET', promoPath(id, 'banner')),
  // 품목표 저장. 상태·업체 확인 칸은 서버가 디스크 값을 지킨다(setBannerItemStatus로만 바뀜)
  saveBannerItems: (id: string, inputs: BannerInputs) =>
    request<PromoView<BannerInputs>>('PUT', `${promoPath(id, 'banner')}/items`, inputs),
  setBannerItemStatus: (id: string, item: string, body: BannerStatusRequest) =>
    request<PromoView<BannerInputs>>('PUT', `${promoPath(id, 'banner')}/items/${enc(item)}/status`, body),
  // 확정 전 점검(문구 원고·날짜요일·수량·치수)
  getBannerReview: (id: string, item: string) =>
    request<BannerReview>('GET', `${promoPath(id, 'banner')}/items/${enc(item)}/review`),
  // 이 품목만 AI 시안 → 202 JobView. 첫 시안을 품목에 고정. 시안을 만들지 않는 품목은 422
  bannerItemAi: (id: string, item: string, body: BannerItemAiRequest = {}) =>
    request<JobView>('POST', `${promoPath(id, 'banner')}/items/${enc(item)}/ai`, body),
  // 품목 시안 고정 바꾸기·풀기(vid null → 포스터 따름)
  setBannerItemVariant: (id: string, item: string, vid: string | null) =>
    request<PromoView<BannerInputs>>('PUT', `${promoPath(id, 'banner')}/items/${enc(item)}/variant`, { vid }),
  // 품목별 시안 PDF·확인용 PNG·문구 txt → 202 JobView(exporting)
  renderBannerItems: (id: string, body: BannerRenderRequest = {}) =>
    request<JobView>('POST', `${promoPath(id, 'banner')}/items/render`, body),
  getBannerOrder: (id: string) => request<OrderView>('GET', `${promoPath(id, 'banner')}/order`),
  saveBannerOrder: (id: string, order: OrderSheet) =>
    request<OrderView>('PUT', `${promoPath(id, 'banner')}/order`, order),
  // 지시서 PDF·메일 본문 txt·붙임 zip(동기). '준비' 품목은 '의뢰'로. 출력 작업 중이면 409 job
  exportBannerOrder: (id: string) => request<OrderView>('POST', `${promoPath(id, 'banner')}/order/export`),

  // ---- 안내 표시판 (promo/signage_api.py) ----
  getSignage: (id: string) => request<PromoView<SignageInputs>>('GET', promoPath(id, 'signage')),
  getSignageInputs: (id: string) => request<SignageInputs>('GET', `${promoPath(id, 'signage')}/inputs`),
  // id 중복·쪽 수 초과는 422
  saveSignageInputs: (id: string, inputs: SignageInputs) =>
    request<SignageInputs>('PUT', `${promoPath(id, 'signage')}/inputs`, inputs),
  // 처음 제안 장 목록(저장하지 않음)
  signageStarter: (id: string) => request<SignItem[]>('GET', `${promoPath(id, 'signage')}/starter`),
  renderSignage: (id: string, body: SignageRenderRequest = {}) =>
    request<JobView>('POST', `${promoPath(id, 'signage')}/render`, body),

  // ---- 진행 슬라이드 (promo/slides_api.py, 경로 …/promo/slides/deck) ----
  getSlides: (id: string) => request<SlidesView>('GET', promoPath(id, 'slides')),
  // 장 id가 겹치거나 형식이 틀리면 422
  saveSlidesInputs: (id: string, inputs: SlidesInputs) =>
    request<SlidesView>('PUT', `${promoPath(id, 'slides')}/inputs`, inputs),
  // 16:9 PDF + 발표 보기 zip + 장별 PNG → 202 JobView(exporting)
  renderSlides: (id: string) => request<JobView>('POST', `${promoPath(id, 'slides')}/render`),

  // =========================================================================
  // 5단계 참석자 페이지(stage5-design 7-2, 통합 보고의 최종 경로 표). 모듈이 열리지 않았으면 404 not_found.
  // 설정 경로(/api/attendee-pages/*)는 5단계 모듈 중 하나라도 열렸을 때만 열린다.
  // 작업(202 JobView, kind attendee_page·print)은 getJob·cancelJob으로 따라간다.
  // 웹 앱 오류: 502 webapp(도달·형식), 409 webapp_access(로그인 화면)·webapp_version(판 다름)·webapp_key(열쇠),
  // 409 page_gate(막는 조건), 422 page_too_large·qr_token, 409 conflict(입력 CAS) — isWebappError 등으로 가른다.
  // =========================================================================

  // ---- 설정·연결 시험 (api/attendee_pages.py) ----
  attendeePagesCheck: () => request<WebappCheck>('GET', '/api/attendee-pages/check'),
  // [스크립트 복사] 원문 3개(비밀 없음)
  attendeePagesScript: () => request<ScriptView>('GET', '/api/attendee-pages/script'),
  // 저장 여부·회전 영향 행사 수(열쇠 원문 없음)
  webappKeyStatus: () => request<WebappKeyStatus>('GET', '/api/attendee-pages/key'),
  // 새 관리 열쇠. 응답 key는 한 번만 — 화면은 복사용으로만 잠깐 두고 지운다(no-store).
  // 이미 있는데 rotate가 아니면 409 webapp_key(메시지에 영향 행사 수)
  createWebappKey: (body: NewKeyRequest = {}) => request<NewKeyView>('POST', '/api/attendee-pages/key', body),
  // 기존 열쇠 넣기(PC 교체·인수인계). 형식이 틀리면 422 invalid. 응답에 열쇠가 없다
  importWebappKey: (key: string, replace = false) =>
    request<ImportKeyView>('POST', '/api/attendee-pages/key/import', { key, replace } satisfies ImportKeyRequest),
  // Settings.attendee_pages만 저장(/dev 주소는 422)
  saveAttendeePageSettings: (s: AttendeePageSettings) =>
    request<AttendeePageSettings>('PUT', '/api/attendee-pages/settings', s),

  // ---- 공통 페이지 (모집은 attendee/recruit_api.py, 전자서명·만족도는 attendee/api.py) ----
  getAttendeePage: (id: string, module: AttendeePageModule) => request<AttendeePageView>('GET', pagePath(id, module)),
  // 모집은 RecruitInputsView(suggestions), 전자서명·만족도는 AttendeeInputsView(saved)
  getRecruitInputs: (id: string) => request<RecruitInputsView>('GET', `${pagePath(id, 'recruit_page')}/inputs`),
  // base_sha256이 다르면 409 conflict, 민감 낱말은 422 invalid
  saveRecruitInputs: (id: string, body: AttendeeInputsSave<RecruitPageInputs>) =>
    request<RecruitInputsView>('PUT', `${pagePath(id, 'recruit_page')}/inputs`, body),
  getAttendeeInputs: <M extends 'esign' | 'survey'>(id: string, module: M) =>
    request<AttendeeInputsView<AttendeeInputsMap[M]>>('GET', `${pagePath(id, module)}/inputs`),
  // 서버 칸(page_id·tokens·status 등)과 전자서명 evidence는 서버가 지킨다. 409 conflict
  saveAttendeeInputs: <M extends 'esign' | 'survey'>(id: string, module: M, body: AttendeeInputsSave<AttendeeInputsMap[M]>) =>
    request<AttendeeInputsView<AttendeeInputsMap[M]>>('PUT', `${pagePath(id, module)}/inputs`, body),
  // 페이지 설정 올리기(op=config). 처음이면 test로. 409 page_gate·webapp_version·webapp_key, 422 page_too_large, 502 webapp
  publishAttendeePage: (id: string, module: AttendeePageModule) =>
    request<AttendeePageView>('POST', `${pagePath(id, module)}/publish`),
  // test·open → op=config(판 다르면 409), closed → op=close(판 무관)
  setAttendeePageStatus: (id: string, module: AttendeePageModule, status: PageStatus) =>
    request<AttendeePageView>('PUT', `${pagePath(id, module)}/status`, { status } satisfies PageStatusRequest),
  // 공개 토큰 교체(옛 토큰 24시간 유예) 또는 개인 링크 판 올리기(전자서명 {link_version: true})
  rotateAttendeePage: (id: string, module: AttendeePageModule, body: PageRotateRequest = {}) =>
    request<AttendeePageView>('POST', `${pagePath(id, module)}/rotate`, body),
  // [새로 보기] op=count — 구글 쪽 남은 응답 수(자동 주기 확인 없음, 질문 11)
  countAttendeePage: (id: string, module: AttendeePageModule) =>
    request<AttendeePageView>('GET', `${pagePath(id, module)}/count`),
  // 구글 쪽 원본 지우기. 전부는 confirm 'DELETE <page_id>'(다르면 422 purge_confirm). 웹 앱 미설정은 applicable=false
  purgeAttendeeRemote: (id: string, module: AttendeePageModule, body: PurgeRemoteRequest) =>
    request<PurgeRemoteView>('POST', `${pagePath(id, module)}/purge-remote`, body),

  // ---- 행사 소개 페이지 (attendee/event_page_api.py, event-page-design 10-1) ----
  // 응답이 없는 페이지라 공통 /status·/count·/purge-remote 대신 아래 전용 경로를 쓴다
  getEventPage: (id: string) => request<EventPageView>('GET', pagePath(id, 'event_page')),
  getEventPageInputs: (id: string) => request<EventPageInputsView>('GET', `${pagePath(id, 'event_page')}/inputs`),
  // base_sha256이 다르면 409 conflict. https 아닌 주소·이름 공개 동의 없음은 422. 서버 칸(intro·동의·토큰 등)은 서버가 지킨다
  saveEventPageInputs: (id: string, body: AttendeeInputsSave<EventPageInputs>) =>
    request<EventPageInputsView>('PUT', `${pagePath(id, 'event_page')}/inputs`, body),
  // 소개글 AI 초안 → 202 JobView. 끝나면 intro_draft에 들어간다(확정은 사람이 [확인])
  startEventIntroDraft: (id: string) => request<JobView>('POST', `${pagePath(id, 'event_page')}/intro/draft`),
  getEventIntroDraft: (id: string, jobId: string) =>
    request<IntroDraftResult>('GET', `${pagePath(id, 'event_page')}/intro/draft/${encodeURIComponent(jobId)}`),
  checkEventIntro: (id: string, body: EventIntroCheckRequest) =>
    request<EventIntroCheckView>('POST', `${pagePath(id, 'event_page')}/intro/check`, body),
  confirmEventIntro: (id: string, body: EventIntroConfirmRequest) =>
    request<EventPageView>('POST', `${pagePath(id, 'event_page')}/intro/confirm`, body),
  confirmSpeakerConsent: (id: string) =>
    request<EventPageView>('POST', `${pagePath(id, 'event_page')}/speaker-consent`, { confirm: true } satisfies SpeakerConsentRequest),
  // 3단계 안내 문안(outputs/notice)에서 찾아오는 길 가져오기 — 서버가 입력에 쓴다
  importEventDirections: (id: string) => request<EventPageView>('POST', `${pagePath(id, 'event_page')}/directions/import`),
  // 실제 화면 틀(Page.html)로 그린 미리보기 HTML 글. 화면은 sandbox iframe(srcdoc, 스크립트만 허용)으로만 띄운다
  getEventPagePreview: (id: string, view: EventPagePreviewView) =>
    requestText(`${pagePath(id, 'event_page')}/preview?view=${enc(view)}`),
  // 올리기(처음이면 test) · 휴대폰 확인 · 공개(test_checked_at 없으면 409 page_gate) · 닫기(안내만 화면) · 공개 주소 교체
  publishEventPage: (id: string) => request<EventPageView>('POST', `${pagePath(id, 'event_page')}/publish`),
  markEventPageTestChecked: (id: string) => request<EventPageView>('POST', `${pagePath(id, 'event_page')}/test-checked`),
  openEventPage: (id: string) => request<EventPageView>('POST', `${pagePath(id, 'event_page')}/open`),
  closeEventPage: (id: string) => request<EventPageView>('POST', `${pagePath(id, 'event_page')}/close`),
  rotateEventPage: (id: string) => request<EventPageView>('POST', `${pagePath(id, 'event_page')}/rotate`, { confirm: true }),   // 화면 확인 창을 거친 뒤에만 부른다(6-6)
  // 소개 주소를 포스터 QR 칸에(6-4)
  eventPagePosterQr: (id: string, body: EventPosterQrRequest = {}) =>
    request<EventPosterQrView>('POST', `${pagePath(id, 'event_page')}/poster-qr`, body),
  // HTML 판 폴더·zip 만들기. 응답 모양은 화면이 보지 않는다(다 끝나면 보기를 다시 읽는다). 202 JobView이면 따라간다
  exportEventPage: (id: string) => request<unknown>('POST', `${pagePath(id, 'event_page')}/export`),
  verifyEventPageExport: (id: string, url: string) =>
    request<EventPageView>('POST', `${pagePath(id, 'event_page')}/export/verify`, { url } satisfies EventExportVerifyRequest),

  // ---- 모집 (attendee/recruit_api.py) ----
  // 응답 가져오기 → 202 JobView(kind attendee_page). 409 page_gate·job
  startRecruitPull: (id: string) => request<JobView>('POST', `${pagePath(id, 'recruit_page')}/pull`),
  // 끝난 작업의 결과. 이어서 previewRosterImport·commitRosterImport(같은 import_id) — 3단계 마법사
  getRecruitPull: (id: string, jobId: string) =>
    request<RecruitPullResult>('GET', `${pagePath(id, 'recruit_page')}/pull/${enc(jobId)}`),
  // 모집 주소를 포스터 QR 칸에(비어 있을 때만, replace면 바꿈)
  recruitPosterQr: (id: string, body: PosterQrRequest = {}) =>
    request<PosterQrView>('POST', `${pagePath(id, 'recruit_page')}/poster-qr`, body),
  getWaitlist: (id: string) => request<WaitlistFile>('GET', `${rosterPath(id)}/waitlist`),
  // 대기자를 명단으로. 명단 revision CAS(409 roster_conflict)
  promoteWaitlist: (id: string, root: string, baseRevision: number) =>
    request<RosterView>('POST', `${rosterPath(id)}/waitlist/${enc(root)}/promote`, {
      base_revision: baseRevision,
    } satisfies WaitlistPromoteRequest),

  // ---- 전자서명 (attendee/esign_api.py) ----
  getEsignRecords: (id: string) => request<EsignRecordsView>('GET', `${pagePath(id, 'esign')}/records`),
  // 대조 고치기. rid는 R19 형식만(아니면 422/404)
  updateEsignRecord: (id: string, rid: string, body: EsignMatchUpdate) =>
    request<EsignRecord>('PUT', `${pagePath(id, 'esign')}/records/${enc(rid)}`, body),
  // 서명 가져오기 → 202 JobView(attendee_page). 결과는 getEsignRecords로 본다
  startEsignPull: (id: string, body: PagePullRequest = {}) =>
    request<JobView>('POST', `${pagePath(id, 'esign')}/pull`, body),
  // 서명부 PDF → 202 JobView(kind print). 증빙용인데 확인 기록이 없으면 409 page_gate
  startEsignExport: (id: string, body: EsignExportRequest = {}) =>
    request<JobView>('POST', `${pagePath(id, 'esign')}/export`, body),
  // 지출 증빙으로 씀. 그 재원 구분의 확인 기록이 없으면 409 page_gate
  postEsignEvidence: (id: string, body: EsignEvidence) =>
    request<EsignEvidenceView>('POST', `${pagePath(id, 'esign')}/evidence`, body),
  getEsignLinks: (id: string) => request<EsignLinksView>('GET', `${pagePath(id, 'esign')}/links`),
  // 개인 서명 링크(no-store). 화면 상태에만 두고 저장하지 않는다. 개인 링크를 끄면 409 page_gate, 열쇠 없음 409 webapp_key
  getEsignPersonalLinks: (id: string) =>
    request<EsignPersonalLinksView>('GET', `${pagePath(id, 'esign')}/personal-links`),

  // ---- 만족도 (attendee/survey_api.py + 공통 pull) ----
  // 응답 가져오기 → 202 JobView(attendee_page)
  startSurveyPull: (id: string, body: PagePullRequest = {}) =>
    request<JobView>('POST', `${pagePath(id, 'survey')}/pull`, body),
  getSurveyPull: (id: string, jobId: string) =>
    request<SurveyPullResult>('GET', `${pagePath(id, 'survey')}/pull/${enc(jobId)}`),
  // 문항 틀(저장하지 않음)
  surveyTemplate: (id: string, q: SurveyTemplateQuery = {}) =>
    request<SurveyQuestion[]>('GET', `${pagePath(id, 'survey')}/template${surveyTemplateQuery(q)}`),
  surveyBank: (id: string) => request<SurveyBank>('GET', `${pagePath(id, 'survey')}/bank`),
  // 문항 검사(저장하지 않음)
  checkSurveyQuestions: (id: string, inputs: SurveyInputs) =>
    request<Finding[]>('POST', `${pagePath(id, 'survey')}/questions/check`, inputs),
  // 저장한 집계(없으면 저장하지 않은 지금 집계)
  getSurveySummary: (id: string) => request<SurveySummary>('GET', `${pagePath(id, 'survey')}/summary`),
  // 다시 집계·저장(100점 환산 식을 바꿀 때)
  refreshSurveySummary: (id: string, body: SurveySummaryRequest = {}) =>
    request<SurveySummary>('POST', `${pagePath(id, 'survey')}/summary`, body),
  // 주관식 원문·초안(no-store, 화면 상태에만)
  getSurveyFreeText: (id: string) => request<FreeTextView>('GET', `${pagePath(id, 'survey')}/free-text`),
  // 요약 확정. 이름·연락처가 있으면 422
  saveSurveyFreeText: (id: string, text: string) =>
    request<SurveySummary>('PUT', `${pagePath(id, 'survey')}/free-text`, { text } satisfies FreeTextRequest),
  // 주관식 요약 → 202 JobView(공급자 작업 — 공급자가 정해지지 않았으면 409 provider)
  startSurveySummarize: (id: string) => request<JobView>('POST', `${pagePath(id, 'survey')}/summarize`),
  // 만족도 파일(CSV·XLSX) 올리기 → 열 대응 미리보기. 422 import_format
  uploadSurveyFile: (id: string, file: File | Blob, filename?: string) =>
    request<SurveyImportPreview>('POST', `${pagePath(id, 'survey')}/import`, fileForm(file, filename)),
  previewSurveyImport: (id: string, importId: string, body: SurveyImportMapping = {}) =>
    request<SurveyImportPreview>('POST', `${pagePath(id, 'survey')}/import/${enc(importId)}/preview`, body),
  commitSurveyImport: (id: string, importId: string, body: SurveyImportMapping = {}) =>
    request<SurveySummary>('POST', `${pagePath(id, 'survey')}/import/${enc(importId)}/commit`, body),
  // 가져오기 취소(원본 사본 삭제) → 204
  cancelSurveyImport: (id: string, importId: string) =>
    request<null>('DELETE', `${pagePath(id, 'survey')}/import/${enc(importId)}`),
  // XLSX·Markdown·그래프 → 파일 목록(동기). 집계가 없으면 409
  exportSurvey: (id: string, body: SurveyExportRequest = {}) =>
    request<SurveyExportResult>('POST', `${pagePath(id, 'survey')}/export`, body),

  // ---- 6단계: 영수증 (accounting/receipts_api.py) ----
  getReceipts: (id: string) => request<ReceiptsView>('GET', receiptsPath(id)),
  // 입력 읽기·저장은 공통 회계 경로(accounting/api.py …/accounting/{module}/inputs)
  getReceiptsInputs: (id: string) =>
    request<AccountingInputsView<Record<string, never>>>('GET', `${accountingPath(id, 'receipts')}/inputs`),
  saveReceiptsInputs: (id: string, inputs: Record<string, never>, baseSha256: string | null) =>
    request<AccountingInputsView<Record<string, never>>>('PUT', `${accountingPath(id, 'receipts')}/inputs`, {
      inputs,
      base_sha256: baseSha256,
    } satisfies AccountingInputsSave<Record<string, never>>),
  // 원본 여러 장 + (사진이면) 인식용 파생본. 칸: kind, files, recog_<n>. 한 번에 RECEIPT_MAX_FILES장까지
  uploadReceipts: (id: string, kind: EvidenceKind, items: ReceiptUploadItem[]) =>
    request<ReceiptUploadResult>('POST', `${receiptsPath(id)}/files`, receiptForm(kind, items)),
  // 인식 → 202 JobView(kind accounting, 그림을 함께 보낸다 — 공급자가 없으면 시작 전 409 provider). 끝나면 getReceipts
  recognizeReceipts: (id: string, ids: string[]) =>
    request<JobView>('POST', `${receiptsPath(id)}/recognize`, { ids } satisfies ReceiptRecognizeRequest),
  updateReceipt: (id: string, rcId: string, body: ReceiptUpdate) =>
    request<ReceiptRecord>('PUT', `${receiptsPath(id)}/records/${enc(rcId)}`, body),
  // 원본이 남은 기록 목록(기록 없는 파일은 status 'orphan')
  getReceiptOriginals: (id: string) => request<ReceiptOriginal[]>('GET', `${receiptsPath(id)}/originals`),
  // 원본 실제 삭제(되돌릴 수 없음 — 화면이 확인 대화를 거친 뒤) + 삭제 기록. 확정한 기록은 값이 남아 집행 합계에 든다
  deleteReceiptOriginals: (id: string, ids: string[]) =>
    request<ReceiptOriginalsDeleteView>('POST', `${receiptsPath(id)}/originals/delete`, {
      ids,
      confirm: true,
    } satisfies ReceiptOriginalsDeleteRequest),

  // ---- 7단계: 결과보고 (report/api.py). 생성·다시 채우기·내보내기는 위 2단계 문서 경로(module 'report') ----
  getReportFacts: (id: string) => request<ReportFactsView>('GET', `${reportPath(id)}/facts`),
  // [회고 지금 확정하고 쓰기] — 회고 확정과 같은 검사. 회고가 없으면 409 retro_unavailable
  reportRetroFinalize: (id: string) => request<RetroView>('POST', `${reportPath(id)}/retro-finalize`),
  getReportPhotos: (id: string) => request<ReportPhotosView>('GET', `${reportPath(id)}/photos`),
  // 브라우저가 다시 그린 JPEG만 보낸다(10MB·긴 변 2,000px). 서버가 메타를 걷고 이름을 짓는다
  uploadReportPhoto: (id: string, blob: Blob, meta: ReportPhotoUpload) =>
    request<ReportPhotosView>('POST', `${reportPath(id)}/photos`, reportPhotoForm(blob, meta)),
  reportPhotoFromReceipt: (id: string, body: ReportFromReceiptRequest) =>
    request<ReportPhotosView>('POST', `${reportPath(id)}/photos/from-receipts`, body),
  deleteReportPhoto: (id: string, pid: string) =>
    request<ReportPhotosView>('DELETE', `${reportPath(id)}/photos/${enc(pid)}`),
  finalizeReport: (id: string) => request<ReportSnapshotView>('POST', `${reportPath(id)}/finalize`),
  getReportSnapshot: (id: string) => request<ReportSnapshotView>('GET', `${reportPath(id)}/snapshot`),
  // [입력] 탭 저장. S6 검사에 걸리면 422 invalid(메시지에 이름 없음)
  saveReportInputs: (id: string, inputs: ReportInputs) =>
    request<DocView>('PUT', `${docPath(id, 'report')}/inputs`, inputs),
  // part null = 켜진 AI part를 한 작업에서 차례로(기안 본문은 코드가 지음). 202 JobView
  generateReport: (id: string, part: ReportAiPart | null, body: Omit<GenerateRequest, 'part'> = {}) =>
    request<JobView>('POST', `${docPath(id, 'report')}/generate`, { ...body, part } satisfies GenerateRequest),
  refillReport: (id: string, part: ReportPart, body: Omit<RefillRequest, 'part'> = {}) =>
    request<RefillView>('POST', `${docPath(id, 'report')}/refill`, { ...body, part } satisfies RefillRequest),
  // 얼굴 식별 사진이 들었는데 확인이 없으면 409 confirm. 이름 사전 오류면 422
  exportReport: (id: string, confirmed: ExportConfirm[], body: Omit<ExportRequest, 'confirmed'> = {}) =>
    request<JobView>('POST', `${docPath(id, 'report')}/export`, { ...body, confirmed } satisfies ExportRequest),

  // ---- 7단계: 회고 (retro/api.py) ----
  getRetro: (id: string) => request<RetroView>('GET', retroPath(id)),
  // base_revision CAS → 409 conflict, S6·S7 오류 → 422 invalid(쓰지 않음)
  saveRetro: (id: string, body: RetroSave) => request<RetroView>('PUT', retroPath(id), body),
  // 붙여 넣은 의견(private/retro) — AI로 보내지 않는다
  saveRetroPasted: (id: string, texts: string[]) =>
    request<RetroPastedView>('PUT', `${retroPath(id)}/pasted`, { texts } satisfies RetroPastedSave),
  // 202 JobView(kind retro). 공급자 없음 409 provider. 진행은 getRetroSuggest(또는 getJob)
  startRetroSuggest: (id: string) => request<JobView>('POST', `${retroPath(id)}/suggest`),
  getRetroSuggest: (id: string, jobId: string) =>
    request<RetroSuggestStatus>('GET', `${retroPath(id)}/suggest/${enc(jobId)}`),
  finalizeRetro: (id: string, body: RetroFinalizeRequest = {}) =>
    request<RetroView>('POST', `${retroPath(id)}/finalize`, body),
  getRetroPrevious: (id: string) => request<RetroCandidate[]>('GET', `${retroPath(id)}/previous`),
  // .uouretro.json(확정본만, 아니면 409 invalid_state). 내려받기는 downloadFile(retroExportUrl(id))
  importRetroLibrary: (file: File | Blob) =>
    request<RetroCandidate>('POST', '/api/retro-library/import', fileForm(file, 'retro.uouretro.json')),
  getRetroCarry: (id: string) => request<CarryView>('GET', `${retroPath(id)}/carry`),
  // 같은 행사 422, 없는 출처 404
  saveRetroCarry: (id: string, body: CarryFile) => request<CarryView>('PUT', `${retroPath(id)}/carry`, body),
  makeRetroCarryTask: (id: string, itemId: string, body: CarryTaskRequest) =>
    request<CarryView>('POST', `${retroPath(id)}/carry/${enc(itemId)}/task`, body),
  getRetroOffsetSuggestions: (id: string) => request<OffsetView>('GET', `${retroPath(id)}/offset-suggestions`),

  // ---- 7단계: 기능 요청 탭 — 동료 (feedback/api.py, scope app) ----
  // refresh=true면 요청함에 상태·답을 물어 합친다(op=status). 실패는 refresh_error로 온다
  getRequests: (refresh = false) => request<RequestsView>('GET', `${REQUESTS_PATH}${refresh ? '?refresh=1' : ''}`),
  checkRequest: (body: FRDraftIn) => request<FRCheckView>('POST', `${REQUESTS_PATH}/check`, body),
  // 422 precheck(막음) / 409 precheck_confirm(경고 미확인) — precheckOf(e)로 위치를 꺼낸다
  submitRequest: (body: FRDraftIn) => request<FRSubmitResult>('POST', REQUESTS_PATH, body),
  exportRequestFile: (body: FRDraftIn) => request<FRFileExport>('POST', `${REQUESTS_PATH}/export-file`, body),
  organizeRequest: (body: FROrganizeRequest) => request<JobView>('POST', `${REQUESTS_PATH}/organize`, body),
  getOrganizedRequest: (jobId: string) =>
    request<FROrganizeResult>('GET', `${REQUESTS_PATH}/organize/${encodeURIComponent(jobId)}`),
  // 요청 받는 곳 코드 넣기. 응답에는 저장 여부만(코드·토큰 원문 없음)
  connectRequests: (code: string) =>
    request<FRConnectionView>('PUT', `${REQUESTS_PATH}/connection`, { code } satisfies FRConnectionBody),
  disconnectRequests: () =>
    request<FRConnectionView>('PUT', `${REQUESTS_PATH}/connection`, { code: null } satisfies FRConnectionBody),

  // ---- 7단계: 요청함 — 관리자 (feedback/admin_api.py, scope app). 열쇠가 없으면 409 inbox_key ----
  inboxCheck: () => request<InboxAdminCheck>('GET', `${INBOX_PATH}/check`),
  getInboxScript: () => request<InboxScriptView>('GET', `${INBOX_PATH}/script`),
  // 새 관리 열쇠 — 응답에 한 번만. 있으면 409 inbox_key_exists(회전은 rotate: true)
  createInboxKey: (body: InboxNewKeyRequest) => request<InboxNewKeyView>('POST', `${INBOX_PATH}/key`, body),
  importInboxKey: (key: string, replace: boolean) =>
    request<InboxImportKeyView>('POST', `${INBOX_PATH}/key/import`, { key, replace } satisfies InboxImportKeyRequest),
  putInboxSettings: (body: InboxAdminSettingsBody) =>
    request<FeatureRequestSettings>('PUT', `${INBOX_PATH}/settings`, body),
  listColleagues: () => request<ColleagueView[]>('GET', `${INBOX_PATH}/colleagues`),
  // 동료 코드 만들기 — code는 응답에 한 번만. connect_self면 이 PC 요청 탭에 바로 연결(code 없음)
  addColleague: (body: NewColleagueRequest) => request<NewColleagueView>('POST', `${INBOX_PATH}/colleagues`, body),
  revokeColleague: (label: string) => request<ColleagueView>('DELETE', `${INBOX_PATH}/colleagues/${enc(label)}`),
  pullInbox: () => request<InboxPullResult>('POST', `${INBOX_PATH}/pull`),
  importInboxFile: (body: InboxImportFileRequest) =>
    request<InboxImportResult>('POST', `${INBOX_PATH}/import-file`, body),
  // 202 JobView(kind feedback, @global). 진행은 getJob. 공급자가 정해지지 않았으면 409 provider
  analyzeInbox: (body: InboxAnalyzeRequest = {}) => request<JobView>('POST', `${INBOX_PATH}/analyze`, body),
  getInboxReport: () => request<InboxReportView>('GET', `${INBOX_PATH}/report`),
  // 저장 = 보냄(op=reply). 게이트에 걸리면 422 gate — gateHitsOf(e)
  patchInboxItem: (frId: string, body: InboxItemPatch) =>
    request<InboxItemSaved>('PATCH', `${INBOX_PATH}/items/${enc(frId)}`, body),
  pushInboxStatus: () => request<InboxPushResult>('POST', `${INBOX_PATH}/push-status`),
  patchInboxGroup: (gid: string, body: InboxGroupPatch) =>
    request<InboxGroupRow[]>('PATCH', `${INBOX_PATH}/groups/${enc(gid)}`, body),
  // 채택한 것만(아니면 409 not_adopted)
  getItemIssueDraft: (frId: string) => request<IssueDraft>('GET', `${INBOX_PATH}/items/${enc(frId)}/issue-draft`),
  getGroupIssueDraft: (gid: string) => request<IssueDraft>('GET', `${INBOX_PATH}/groups/${enc(gid)}/issue-draft`),
  // [본문 복사]·[브라우저로 열기] 직전 게이트(고친 제목·본문)
  checkIssueDraft: (did: string, body: IssueDraftEdit) =>
    request<IssueDraft>('POST', `${INBOX_PATH}/issue-draft/${enc(did)}/check`, body),
  // 파일 저장 + 고정 문자열 명령. 앱은 gh를 실행하지 않는다. 게이트에 걸리면 422 gate
  saveIssueDraftFiles: (did: string, body: IssueDraftEdit) =>
    request<IssueSavedFiles>('POST', `${INBOX_PATH}/issue-draft/${enc(did)}/save-files`, body),
  // 보관함 이전 파일(.uoufrbox.zip) 내려받기는 downloadFile(inboxBoxExportUrl())
  importInboxBox: (file: File | Blob, replace = false) =>
    requestBinary<InboxBoxImportResult>('POST', `${INBOX_PATH}/box-import${replace ? '?replace=1' : ''}`, file),
  // 새 행사 가져오기(docs/event-import-design.md 5-1). 결과는 getJob으로 따라간 뒤 getImport
  startImport: (items: ImportUploadItem[]) => request<ImportStart>('POST', '/api/event-import', importForm(items)),
  getImport: (importId: string) => request<ImportResult>('GET', `/api/event-import/${enc(importId)}`),
  getImportText: (importId: string, sourceId: string) =>
    request<ImportSourceText>('GET', `/api/event-import/${enc(importId)}/sources/${enc(sourceId)}/text`),
  dropImport: (importId: string) => request<void>('DELETE', `/api/event-import/${enc(importId)}`),
  applyImport: (eventId: string, body: ImportApply) =>
    request<ImportApplyResult>('POST', `/api/events/${enc(eventId)}/references/from-import`, body),
  listReferences: (eventId: string) => request<ReferenceDoc[]>('GET', `/api/events/${enc(eventId)}/references`),
  deleteReference: (eventId: string, refId: string) =>
    request<void>('DELETE', `/api/events/${enc(eventId)}/references/${enc(refId)}`),
}

// ---- 3단계 도우미: 경로·파일·오류 ------------------------------------------------------

function rosterPath(id: string): string {
  return `/api/events/${enc(id)}/roster`
}
function printPath(id: string, module: string): string {
  return `/api/events/${enc(id)}/print/${enc(module)}`
}
function seatingPath(id: string): string {
  return `/api/events/${enc(id)}/seating`
}
function parkingPath(id: string): string {
  return `/api/events/${enc(id)}/parking`
}
function noticePath(id: string): string {
  return `/api/events/${enc(id)}/notice`
}
function privacyPath(id: string): string {
  return `/api/events/${enc(id)}/privacy`
}

/** 인쇄 출력 파일 주소(private/outputs/<모듈>/ 안). */
export function printFileUrl(id: string, module: PrintViewModuleId, name: string): string {
  return `${printPath(id, module)}/files/${name.split('/').map(enc).join('/')}`
}

/** 인쇄 PDF를 화면 안(iframe)에서 보는 주소. */
export function printFileInlineUrl(id: string, module: PrintViewModuleId, name: string): string {
  return `${printFileUrl(id, module, name)}?inline=1`
}

/** 배치도 SVG(화면·인쇄 공용). names=false면 좌석 코드만. <img src>·<object>에 바로 쓸 수 있다. */
export function seatingSvgUrl(id: string, names = true): string {
  return `${seatingPath(id)}/svg?names=${names ? 1 : 0}`
}

/** 안내 CSV 내려받기 주소 — downloadFile()로 받는다. */
export function noticeFileUrl(id: string, name: string): string {
  return `${noticePath(id)}/files/${name.split('/').map(enc).join('/')}`
}

/** 명단·자리배치·주차 대상 저장이 다른 곳의 변경과 부딪혔다(409 roster_conflict). 다시 읽어 고친다. */
export function isRosterConflict(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'roster_conflict'
}

/** 주차 엔진이 다른 실행·세션 작업으로 바쁘다(409 parking_busy). */
export function isParkingBusy(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'parking_busy'
}

/** 모듈이 열리지 않았다(3단계 API의 404 not_found). */
export function isModuleClosed(e: unknown): boolean {
  return e instanceof ApiError && e.status === 404 && e.code === 'not_found'
}

/** 동의 칸 읽기 — 적힌 값이 없으면 '모름'(contracts.Attendee.consent_for). */
export function consentFor(a: Pick<Attendee, 'consent'>, purpose: ConsentPurpose): Consent {
  return a.consent[purpose] ?? '모름'
}

/** 명패 대상 여부 — nameplate가 null이면 구분 기본값(내빈·발표자 켬, 참석자는 includeAttendees일 때). */
export function nameplateDefault(a: Pick<Attendee, 'nameplate' | 'category'>, includeAttendees = false): boolean {
  if (a.nameplate !== null) return a.nameplate
  return a.category === '내빈' || a.category === '발표자' || (includeAttendees && a.category === '참석자')
}

/** 화면에서 새로 넣는 사람의 기본값. id는 newId('a')로 만든다. */
export function emptyAttendee(id: string, name = '', category: AttendeeCategory = '참석자'): Attendee {
  return {
    id, category, name, name_en: '', affiliation: '', position: '', phone: '', email: '', car_plate: '', seat: '',
    seat_changed_at: null, attendance: '미정', checked_in: null, intro_group: '없음', precedence: null, tags: [],
    nameplate: null, plate_text: null, consent: {}, guest_no: null, sources: [],
    source_keys: {}, source_values: {}, edited: [], note: '',
  }
}

// ---- 4단계 도우미: 경로·파일·오류 ------------------------------------------------------

/** 홍보물 모듈 API 바탕 경로. 슬라이드는 …/promo/slides/deck(공용 {module} 경로 없음). */
function promoPath(id: string, module: PromoModule): string {
  const base = `/api/events/${enc(id)}/promo/${module}`
  return module === 'slides' ? `${base}/deck` : base
}

/**
 * 홍보물 출력 파일 주소. 서버는 PDF·PNG만 inline으로 주고, HTML·zip·txt는 첨부(CSP sandbox)로 준다.
 * inline=true는 PDF·PNG를 <img>나 새 창에서 볼 때만 쓴다. HTML은 downloadFile()로 받기만 한다(질문 33).
 */
export function promoFileUrl(id: string, module: PromoModule, name: string, inline = false): string {
  const url = `${promoPath(id, module)}/files/${name.split('/').map(enc).join('/')}`
  return inline ? `${url}?inline=1` : url
}

/** 시안 썸네일 PNG(포스터 시안·현수막 품목 시안). 없으면 404 — <img onError>로 숨긴다. */
export function promoThumbUrl(id: string, module: 'poster' | 'banner', vid: string): string {
  return `${promoPath(id, module)}/thumbs/${enc(vid)}.png`
}

/** 진행 슬라이드 장별 미리보기 PNG(n은 1부터). '이 화면에서 미리 발표'도 이 PNG만 넘긴다. */
export function slidesPageUrl(id: string, n: number): string {
  return `${promoPath(id, 'slides')}/pages/${n}.png`
}

/** 다른 곳에서 대표 시안이 바뀌었다(409 conflict — 현재본·문구 표·대표 고르기). 다시 읽어 고친다. */
export function isPromoConflict(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'conflict'
}

/** 대표 시안 없이 출력·말로 고치기를 요청했다(409 promo_no_variant). */
export function isPromoNoVariant(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'promo_no_variant'
}

/** AI로 보낼 자유 글(행사 성격·콘셉트·고치기 요청)에 날짜·장소 같은 사실 원문이 들어 있다(422 promo_fact_leak). */
export function isPromoFactLeak(e: unknown): boolean {
  return e instanceof ApiError && e.status === 422 && e.code === 'promo_fact_leak'
}

/** 고친 HTML을 정제했더니 쓸 것이 없다(422 promo_html — main 없음·표식 전부 없음). */
export function isPromoHtmlError(e: unknown): boolean {
  return e instanceof ApiError && e.status === 422 && e.code === 'promo_html'
}

/** 같은 행사·모듈 작업이 이미 돈다(409 job). */
export function isJobBusy(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'job'
}

/** 가장 최근 출력 기록(형식·판형으로 거름). 없으면 null. */
export function latestPromoExport(
  files: PromoExport[],
  format?: PromoExportFormat,
  formatId?: string | null,
): PromoExport | null {
  let best: PromoExport | null = null
  for (const f of files) {
    if (format && f.format !== format) continue
    if (formatId !== undefined && f.format_id !== formatId) continue
    if (!best || f.at > best.at) best = f
  }
  return best
}

/** 이 모듈이 문서 화면을 쓰는가(서버 doc_kind 우선, 옛 서버는 DOC_MODULES). */
export function isDocScreen(m: Pick<ModuleView, 'id' | 'doc_kind' | 'screen'>): boolean {
  if (m.doc_kind) return true
  if (m.screen) return m.screen === 'doc'
  return (DOC_MODULES as readonly string[]).includes(m.id)
}

/**
 * 행사 화면 모듈 카드의 [열기] 주소(HashRouter 경로). 화면이 없으면 null.
 * 안내 문안(doc_kind 'message')은 2단계 문서 화면이 아니라 /notice 화면으로 연다(대상군·복사·CSV가 붙음).
 */
/** 행사 화면에 보일 모듈 — 앱 전역(scope 'app': 기능 요청·요청함)은 상단 메뉴로 열므로 뺀다(stage7-design 6-1). */
export function eventModules(ms: ModuleView[]): ModuleView[] {
  return ms.filter((m) => (m.scope ?? 'event') !== 'app')
}

export function moduleScreenPath(eventId: string, m: Pick<ModuleView, 'id' | 'doc_kind' | 'screen'>): string | null {
  const ev = `/events/${enc(eventId)}`
  if (m.doc_kind === 'message' || m.id === 'notice') return `${ev}/notice`
  switch (m.screen) {
    case 'roster':
      return `${ev}/roster`
    case 'print':
      return `${ev}/print/${enc(m.id)}`
    case 'seating':
      return `${ev}/seating`
    case 'parking':
      return `${ev}/parking`
    case 'doc':
      return `${ev}/docs/${enc(m.id)}`
    case 'promo': // 4단계 홍보물 화면(stage4-design 7-3 1) — App.tsx /events/:id/promo/:module
      return `${ev}/promo/${enc(m.id)}`
    case 'attendee': // 5단계 참석자 페이지 화면(stage5-design 7-3 2) — App.tsx /events/:id/pages/:module
      return `${ev}/pages/${enc(m.id)}`
    case 'accounting': // 6단계 회계 화면(stage6-design 7-3 3) — App.tsx /events/:id/accounting/:module(화면 갈래가 더함)
      return `${ev}/accounting/${enc(m.id)}`
    case 'retro': // 7단계 회고 화면(stage7-design 6-3) — App.tsx /events/:id/retro(회고 갈래가 더함)
      return `${ev}/retro`
    default:
      return isDocScreen(m) ? `${ev}/docs/${enc(m.id)}` : null
  }
}

// ---- 5단계 도우미: 경로·파일·오류 ------------------------------------------------------

/** 참석자 페이지 API 바탕 경로 …/pages/<모듈>. */
function pagePath(id: string, module: AttendeePageModule): string {
  return `/api/events/${enc(id)}/pages/${module}`
}

function surveyTemplateQuery(q: SurveyTemplateQuery): string {
  const p = new URLSearchParams()
  if (q.template) p.set('template', q.template)
  if (q.session) p.set('session', 'true')
  if (q.presenter) p.set('presenter', 'true')
  if (q.bank && q.bank.length) p.set('bank', q.bank.join(','))
  const s = p.toString()
  return s ? `?${s}` : ''
}

/** 화면 응답의 inputs를 모듈 입력 모양으로 본다(서버가 모듈별 Inputs를 그대로 준다). */
export function attendeeInputsOf<M extends AttendeePageModule>(_module: M, view: AttendeePageView): AttendeeInputsMap[M] {
  return view.inputs as unknown as AttendeeInputsMap[M]
}

/** 이 모듈이 쓰는 공개 접근 방식(QR이 생길 수 있는 것). 꺼 둔 방식은 QR이 404다. */
export const MODULE_ACCESS: Record<AttendeePageModule, readonly AccessKind[]> = {
  recruit_page: ['apply'],
  esign: ['sign', 'kiosk'],
  survey: ['survey'],
  event_page: ['info'],
}

/**
 * QR 주소. 모집은 apply.svg·apply.png만, 전자서명·만족도는 {access}.svg·png, 전자서명 공용 QR만 sign.pdf(접수대 A4).
 * <img src>에 바로 쓸 수 있다(svg·png). 페이지를 올리기 전이면 404 — <img onError>로 숨긴다.
 */
export function attendeeQrUrl(id: string, module: AttendeePageModule, access: AccessKind, fmt: 'svg' | 'png' | 'pdf' = 'svg'): string {
  return `${pagePath(id, module)}/qr/${enc(access)}.${fmt}`
}

/** 행사 소개 HTML 판 zip 받기(POST …/export로 만든 마지막 판). */
export function eventPageExportDownloadUrl(id: string): string {
  return `${pagePath(id, 'event_page')}/export/download`
}

/** 접수대 A4 한 장 PDF(용도별 문구 + 공용 서명 QR). */
export function esignDeskPdfUrl(id: string): string {
  return `${pagePath(id, 'esign')}/desk.pdf`
}

/** 서명 그림(inline PNG, no-store). 대조 표 썸네일 <img>에 쓴다. */
export function esignSigUrl(id: string, rid: string): string {
  return `${pagePath(id, 'esign')}/sig/${enc(rid)}.png`
}

/** 서명부 PDF(EsignRecordsView.files의 이름). inline PDF라 새 창에서 볼 수 있다. */
export function esignFileUrl(id: string, name: string): string {
  return `${pagePath(id, 'esign')}/files/${enc(name)}`
}

/**
 * 만족도 출력 파일(SurveyExportResult.files의 행사 폴더 기준 경로 → 마지막 이름만 쓴다).
 * inline은 PNG 그래프를 <img>로 볼 때만(나머지는 첨부로 내려받기).
 */
export function surveyFileUrl(id: string, file: string, inline = false): string {
  const name = file.split('/').pop() ?? file
  const url = `${pagePath(id, 'survey')}/files/${enc(name)}`
  return inline ? `${url}?inline=1` : url
}

/** 웹 앱 쪽 오류인가(502 webapp, 409 webapp_access·webapp_version·webapp_key). 화면은 [연결 시험]으로 안내한다. */
export function isWebappError(e: unknown): boolean {
  return (
    e instanceof ApiError &&
    (e.code === 'webapp' || e.code === 'webapp_access' || e.code === 'webapp_version' || e.code === 'webapp_key')
  )
}

/** 관리 열쇠가 없거나 맞지 않는다(409 webapp_key). 새로 만들 때는 '이미 있음 — 회전 확인 필요'도 이 코드다. */
export function isWebappKeyError(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'webapp_key'
}

/** 스크립트 판이 다르다(409 webapp_version) — 스크립트를 다시 붙여 넣고 새 배포. */
export function isWebappVersionError(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'webapp_version'
}

/** 막는 조건(409 page_gate — 14세 미만·시험 미확인·고지 연락처 없음·재원 확인 없음·문항 없음 등). 메시지를 그대로 보인다. */
export function isPageGate(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'page_gate'
}

/** 페이지 설정이 웹 앱 속성 한도(8,500바이트)를 넘는다(422 page_too_large). */
export function isPageTooLarge(e: unknown): boolean {
  return e instanceof ApiError && e.status === 422 && e.code === 'page_too_large'
}

/** 입력 저장이 다른 곳의 변경과 부딪혔다(409 conflict, base_sha256 CAS). 다시 읽어 고친다. */
export function isPageInputsConflict(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'conflict'
}

/** 구글 쪽 전부 지우기 확인 문구(서버가 page_id로 대조). */
export function purgeConfirmText(pageId: string): string {
  return `DELETE ${pageId}`
}

// ---- 6단계 도우미: 경로·파일·오류 ------------------------------------------------------

function accountingPath(id: string, module: AccountingModule): string {
  return `/api/events/${enc(id)}/accounting/${module}`
}
function receiptsPath(id: string): string {
  return accountingPath(id, 'receipts')
}

/** 한 번에 올리는 원본 수 상한(receipts.MAX_FILES). 넘으면 나눠서 올린다. */
export const RECEIPT_MAX_FILES = 20
/** 원본 한 파일 상한(receipts.FILE_LIMIT, 20MB). */
export const RECEIPT_FILE_LIMIT = 20 * 1024 * 1024
/** 인식용 파생본 긴 변(receipts.RECOG_LONG_SIDE). 서버는 2,048px를 넘는 파생본을 받지 않는다. */
export const RECEIPT_RECOG_LONG_SIDE = 1600
/** 올릴 수 있는 확장자(receipts.ALLOWED_EXT). */
export const RECEIPT_ACCEPT = '.jpg,.jpeg,.png,.webp,.heic,.pdf'

function receiptForm(kind: EvidenceKind, items: ReceiptUploadItem[]): FormData {
  const fd = new FormData()
  fd.append('kind', kind)
  // 서버는 원래 파일 이름의 확장자만 쓰고 버린다(S13). recog_<n>은 n번째 원본의 파생본
  items.forEach((it, i) => {
    if (it.filename !== undefined) fd.append('files', it.file, it.filename)
    else fd.append('files', it.file)
    if (it.recog) fd.append(`recog_${i}`, it.recog, `recog_${i}.jpg`)
  })
  return fd
}

/** 영수증 원본(inline, no-store). recog=true면 인식용 파생본(HEIC 원본은 브라우저가 못 그린다). <img>·<iframe>에 쓴다. */
export function receiptFileUrl(id: string, rcId: string, recog = false): string {
  const url = `${receiptsPath(id)}/files/${enc(rcId)}`
  return recog ? `${url}?recog=1` : url
}

/** 오류 본문이 준 지적 목록(없으면 빈 목록). */
export function errorFindings(e: unknown): Finding[] {
  return e instanceof ApiError && e.findings ? e.findings : []
}

/** 회계 입력 저장이 다른 곳의 변경과 부딪혔다(409 conflict, base_sha256 CAS). */
export function isAccountingConflict(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'conflict'
}

/** 쓸 공급자가 정해지지 않았다(409 provider). */
export function isProviderBlocked(e: unknown): boolean {
  return e instanceof ApiError && e.status === 409 && e.code === 'provider'
}

/** 금액 '1,234,000원'. null이면 '—'. */
export function formatWon(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : `${n.toLocaleString('ko-KR')}원`
}

// ---- 7단계 도우미: 경로·파일·오류 ------------------------------------------------------

const REQUESTS_PATH = '/api/requests'
const INBOX_PATH = '/api/requests/admin'
/** 상단 메뉴 주소(HashRouter). App.tsx 라우트와 같다. */
export const REQUESTS_SCREEN_PATH = '/requests'
export const INBOX_SCREEN_PATH = '/requests/admin'
/** scope 'app' 모듈 id(상단 메뉴로 연다, stage7-design 6-1 예외). */
export const FEATURE_REQUEST_MODULE = 'feature_request'
export const FEATURE_INBOX_MODULE = 'feature_inbox'

function reportPath(id: string): string {
  return `/api/events/${enc(id)}/report`
}
function retroPath(id: string): string {
  return `/api/events/${enc(id)}/retro`
}

function reportPhotoForm(blob: Blob, meta: ReportPhotoUpload): FormData {
  const fd = new FormData()
  // 원래 파일 이름은 보내지 않는다(이름에 사람 이름이 들 수 있다) — 서버가 ph_… 이름을 짓는다
  fd.append('file', blob, 'photo.jpg')
  fd.append('slot', meta.slot)
  if (meta.identifiable) fd.append('identifiable', '1')
  if (meta.taken_on) fd.append('taken_on', meta.taken_on)
  return fd
}

/** 본문이 바이트 그대로인 올리기(보관함 이전 zip). */
async function requestBinary<T>(method: string, path: string, blob: Blob): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers: { Accept: 'application/json', 'Content-Type': 'application/zip' },
      body: blob,
    })
  } catch {
    throw new ApiError('앱 서버에 연결하지 못했습니다. 실행 창이 켜져 있는지 확인하세요.', 0, 'network')
  }
  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (!res.ok) throw errorFromBody(res.status, data)
  return data as T
}

/** 편집기에 띄울 HWPX를 받는다(편집본이 있으면 편집본, source='draft'면 늘 초안에서 만든 것). */
export async function getEditorFile(id: string, module: string, source: 'auto' | 'draft' = 'auto'): Promise<EditorFile> {
  const res = await fetchOk(`${docPath(id, module)}/editor/file?source=${source}`)
  const data = await res.arrayBuffer()
  const src = res.headers.get('X-Doc-Source') === 'edited' ? 'edited' : 'draft'
  return { data, source: src, sha: res.headers.get('X-Doc-Sha') || '', fromMdSha: res.headers.get('X-From-Md-Sha') || null }
}

/** 편집본 저장. base: 연 편집본 해시(처음 저장이면 ''), fromMd: 편집을 시작한 초안 해시. 409 doc_conflict 가능 */
export async function putEditorFile(id: string, module: string, bytes: Uint8Array, base: string, fromMd: string | null): Promise<DocView> {
  const q = `base=${enc(base)}&from_md=${enc(fromMd ?? '')}`
  let res: Response
  try {
    res = await fetch(`${docPath(id, module)}/editor/file?${q}`, {
      method: 'PUT',
      credentials: 'same-origin',
      headers: { Accept: 'application/json', 'Content-Type': 'application/octet-stream' },
      body: new Blob([bytes as BlobPart], { type: 'application/octet-stream' }),
    })
  } catch {
    throw new ApiError('앱 서버에 연결하지 못했습니다. 실행 창이 켜져 있는지 확인하세요.', 0, 'network')
  }
  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (!res.ok) throw errorFromBody(res.status, data)
  return data as DocView
}

/** [편집본 계속 쓰기]: 초안이 바뀌었다는 알림을 끈다. */
export function keepEdited(id: string, module: string, base: string): Promise<DocView> {
  return request<DocView>('POST', `${docPath(id, module)}/editor/keep`, { base_sha256: base })
}

/** [AI 초안으로 다시 시작]: 편집본을 보관함으로 치운다(지우지 않음). */
export function discardEdited(id: string, module: string, base: string): Promise<DocView> {
  return request<DocView>('POST', `${docPath(id, module)}/editor/discard`, { base_sha256: base })
}

/** 결과보고 사진 미리보기 주소(no-store, nosniff). img src로 쓴다. */
export function reportPhotoUrl(id: string, pid: string): string {
  return `${reportPath(id)}/photos/${enc(pid)}`
}
/** 실적 한 줄 CSV(UTF-8 BOM). downloadFile로 받는다. */
export function reportSnapshotCsvUrl(id: string): string {
  return `${reportPath(id)}/snapshot.csv`
}
/** 확정 회고 .uouretro.json. downloadFile로 받는다(확정 전이면 409 invalid_state). */
export function retroExportUrl(id: string): string {
  return `${retroPath(id)}/export`
}
/** 요청함 보관함 이전 파일. downloadFile로 받는다. */
export function inboxBoxExportUrl(): string {
  return `${INBOX_PATH}/box-export`
}

/** ReportInputs.parts가 null이면 프로필 기본 part(contracts.ReportInputs.effective_parts). */
export function effectiveReportParts(inputs: Pick<ReportInputs, 'profile' | 'parts'>): ReportPart[] {
  return inputs.parts ?? REPORT_PROFILE_PARTS[inputs.profile]
}

/** 결과보고 [입력] 빈 값(contracts.ReportInputs 기본값과 같다). */
export const EMPTY_REPORT_INPUTS: ReportInputs = {
  profile: '기본',
  parts: null,
  attendance_override: null,
  attendance_note: '',
  population: null,
  targets: [],
  results: [],
  changes: [],
  qna: [],
  sign_block: {},
  previous_event_id: null,
  org_count: null,
  press_count: null,
  roster_attachment: null,
  retro_use_memo: false,
  retro_skip: false,
  photos: [],
}

/** 회고 저장 본문 — 보기에서 사람이 고치는 칸만 꺼낸다(revision은 읽을 때 받은 것). */
export function retroSaveOf(view: RetroView, patch: Partial<Omit<RetroSave, 'base_revision'>> = {}): RetroSave {
  return {
    base_revision: view.record.revision,
    items: patch.items ?? view.record.items,
    venue_notes: patch.venue_notes ?? view.record.venue_notes,
    vendor_notes: patch.vendor_notes ?? view.record.vendor_notes,
  }
}

/** 새 회고 항목 id(RETRO_ID_PATTERN 안). 사람 입력 글은 id에 넣지 않는다. */
export function newRetroItemId(): string {
  return newRandomId('r_', 10)
}

/** 기능 요청 다시 보내기 중복 막기 값(sid). 같은 글을 다시 보낼 때 같은 값을 쓴다. */
export function newRequestSid(): string {
  return newRandomId('s_', 16)
}

function newRandomId(prefix: string, n: number): string {
  const abc = 'abcdefghijklmnopqrstuvwxyz0123456789'
  const buf = new Uint8Array(n)
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) crypto.getRandomValues(buf)
  else for (let i = 0; i < n; i++) buf[i] = Math.floor(Math.random() * 256)
  return prefix + Array.from(buf, (b) => abc[b % abc.length]).join('')
}

/**
 * 화면 경로를 요청 상황 정보용 '틀'로(행사 id를 ':id'로). 서버도 다시 틀로 바꾸지만 원래 경로를 보내지 않는다(S17).
 * '#/events/ev_x/docs/plan' → '/events/:id/docs/plan'
 */
export function routeTemplate(pathname: string): string {
  const p = pathname.replace(/^#/, '').split('?')[0]
  return p
    .replace(/^\/events\/(?!new$)[^/]+/, '/events/:id')
    .replace(/^\/bundles\/[^/]+/, '/bundles/:bid')
    .slice(0, 200)
}

/** 보내기 전 검사에 걸린 오류(422 precheck·409 precheck_confirm)의 검사 결과. 아니면 null. */
export function precheckOf(e: unknown): FRCheckView | null {
  if (!(e instanceof ApiError) || (e.code !== 'precheck' && e.code !== 'precheck_confirm')) return null
  const b = e.body as { check?: unknown } | undefined
  const c = b?.check as FRCheckView | undefined
  return c && typeof c === 'object' && Array.isArray(c.hits) ? c : null
}

/** 요청함 게이트(422 gate — 답·요약·이슈 초안 파일)에 걸린 곳. 아니면 null. */
export function gateHitsOf(e: unknown): FRHit[] | null {
  if (!(e instanceof ApiError) || e.code !== 'gate') return null
  const b = e.body as { hits?: unknown } | undefined
  return Array.isArray(b?.hits) ? (b.hits as FRHit[]) : null
}

/** 관리 열쇠가 없어 관리자 경로가 막혔는가(409 inbox_key). 화면은 설치 안내만 보인다. */
export function isInboxKeyMissing(e: unknown): boolean {
  return e instanceof ApiError && e.code === 'inbox_key'
}

/** 요청함 메뉴를 보일까 — '관리자 화면 보기'를 켰거나 관리 열쇠가 있을 때(경계가 아니다, S15). */
export function showInboxMenu(fr: FeatureRequestSettings | undefined, keySaved: boolean | null): boolean {
  return !!fr?.show_admin || keySaved === true
}

/** 앱 전역(scope 'app') 모듈 가운데 열린 것(상단 메뉴). */
export function appModuleOpen(ms: ModuleView[], id: string): boolean {
  return ms.some((m) => m.id === id && (m.scope ?? 'event') === 'app' && m.implemented)
}

// ---- 2단계 도우미: 경로·파일 -----------------------------------------------------------

function docPath(id: string, module: string): string {
  return `/api/events/${enc(id)}/docs/${enc(module)}`
}

function partQuery(part: DocPart): string {
  return part === 'main' ? '' : `?part=${enc(part)}`
}

function fileForm(file: File | Blob, filename?: string): FormData {
  const fd = new FormData()
  // 서버는 필드 이름 'file' 하나만 읽는다
  if (filename !== undefined) fd.append('file', file, filename)
  else fd.append('file', file)
  return fd
}

/** 내보낸 파일 주소(같은 출처 쿠키로 받는다). 파일 이름 안의 '/'는 경로로 둔다. */
export function docFileUrl(id: string, module: string, name: string): string {
  return `${docPath(id, module)}/files/${name.split('/').map(enc).join('/')}`
}

/** 내보낸 PDF를 화면 안(iframe)에서 보는 주소. 서버는 PDF만 inline으로 주고 나머지는 내려받기로 준다. */
export function docFileInlineUrl(id: string, module: string, name: string): string {
  return `${docFileUrl(id, module, name)}?inline=1`
}

export function bundleTrialFileUrl(jobId: string, name: string): string {
  return `/api/bundle-trials/${enc(jobId)}/files/${name.split('/').map(enc).join('/')}`
}

export function bundleExportUrl(bid: string): string {
  return `/api/bundles/${enc(bid)}/export`
}

async function fetchOk(url: string): Promise<Response> {
  let res: Response
  try {
    res = await fetch(url, { credentials: 'same-origin' })
  } catch {
    throw new ApiError('앱 서버에 연결하지 못했습니다. 실행 창이 켜져 있는지 확인하세요.', 0, 'network')
  }
  if (!res.ok) {
    let data: unknown = null
    try {
      data = JSON.parse(await res.text())
    } catch {
      data = null
    }
    throw errorFromBody(res.status, data)
  }
  return res
}

async function requestText(url: string): Promise<string> {
  const res = await fetchOk(url)
  return res.text()
}

/** Content-Disposition에서 파일 이름(filename* 우선)을 꺼낸다. */
function dispositionName(header: string | null): string | null {
  if (!header) return null
  const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header)
  if (star) {
    try {
      return decodeURIComponent(star[1].trim())
    } catch {
      /* 아래로 */
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(header)
  return plain ? plain[1].trim() : null
}

/**
 * 파일 받기. 주소로 바로 이동하면 오류(404 등)가 JSON 화면으로 떠서, 내려받아 본 뒤 저장하게 한다.
 * 실패하면 ApiError를 던진다.
 */
export async function downloadFile(url: string, fallbackName = 'download'): Promise<void> {
  const res = await fetchOk(url)
  const blob = await res.blob()
  const name = dispositionName(res.headers.get('Content-Disposition')) ?? fallbackName
  const href = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = href
    a.download = name.replace(/[\\/]/g, '_')
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    // 클릭 처리 뒤에 놓아 준다
    setTimeout(() => URL.revokeObjectURL(href), 1000)
  }
}

/** 클립보드에 글 복사. 권한이 없는 환경(비보안 맥락 등)은 숨은 textarea로 대신한다. 성공 여부를 돌려준다. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    /* 아래 방법으로 */
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok
  } catch {
    return false
  }
}

/**
 * 가장 최근에 내보낸 평문(txt) 기록. role을 주면 그 역할만 본다
 * (공문 본문 'main', 계획서 내부결재 기안 본문 'approval_body').
 * 원고가 그 뒤에 바뀌었는지는 from_sha256과 DocView.sha256을 비교해 본다(approval_body는 그 part의 해시).
 */
export function latestPlaintext(exports: ExportRecord[], role?: ExportRole): ExportRecord | null {
  let best: ExportRecord | null = null
  for (const r of exports) {
    if (r.format !== 'txt' || (role && r.role !== role)) continue
    if (!best || r.at > best.at) best = r
  }
  return best
}

/** 전자결재 본문 평문을 읽어 클립보드로 복사한다. 복사한 글을 돌려준다(복사 실패면 null). */
export async function copyPlaintext(id: string, module: string, rec: ExportRecord): Promise<string | null> {
  const text = await api.getDocFileText(id, module, rec.file)
  return (await copyText(text)) ? text : null
}

export function providerSecretName(providerId: string): string {
  return `provider:${providerId}`
}

/** 만들기·수정 응답이 EventDetail이든 Event든 행사를 꺼낸다. */
export function eventOf(r: EventDetail | Event): Event {
  return 'event' in r ? r.event : r
}

export function errorMessage(e: unknown): string {
  if (e instanceof Error) return e.message
  return '알 수 없는 오류가 났습니다.'
}

// ---- 새 행사 가져오기 (docs/event-import-design.md 5장) ----
export type ImportField =
  | 'title' | 'kind' | 'purpose' | 'summary' | 'date' | 'start_time' | 'end_date' | 'end_time'
  | 'venue.name' | 'venue.kind' | 'venue.map_url'
  | 'audience.description' | 'audience.capacity' | 'audience.external'
  | 'organizer.department' | 'organizer.co_hosts' | 'notes' | 'modules' | 'template_bundle'
export type ImportConfidence = 'high' | 'medium' | 'low'
export type ImportMethod = 'ai' | 'rule' | 'prior'
export type ImportSourceKind = 'hwp' | 'hwpx' | 'docx' | 'xlsx' | 'xls' | 'pptx' | 'pdf_text' | 'pdf_scan' | 'image' | 'text' | 'prior_event'
export type ImportSourceStatus = 'read' | 'partial' | 'skipped' | 'failed'
export type ImportDocGuess = 'plan' | 'budget' | 'coop_letter' | 'venue' | 'scenario' | 'press' | 'notice' | 'report' | 'other'
export type ImportDecisionReason = 'missing' | 'old_date' | 'prior_date' | 'conflict' | 'low_confidence'

export interface ImportSource {
  id: string; path: string; name: string; kind: ImportSourceKind | null; status: ImportSourceStatus
  reason: string; chars: number; truncated: boolean; sent_to_ai: boolean; images_sent: number
  doc_guess: ImportDocGuess | null; reusable: boolean
}
export interface ImportValue {
  field: ImportField; value: string | number | boolean | string[]
  source_id: string | null; evidence: string; confidence: ImportConfidence; method: ImportMethod
}
export interface ImportProgramRow {
  start: string; end: string; title: string; owner: string; section: string; note: string
  affiliation: string; topic: string
  source_id: string | null; evidence: string; confidence: ImportConfidence; method: ImportMethod
}
export interface ImportBudgetRow {
  category: string; name: string; unit_price: number; quantity: number; unit: string; basis: string; note: string
  source_id: string | null; evidence: string; confidence: ImportConfidence; method: ImportMethod
  source_amount: number | null; warnings: string[]
}
export interface ImportBudgetSource {
  value: string; source_id: string | null; evidence: string; confidence: ImportConfidence; method: ImportMethod
}
export interface ImportBudgetCheck { source_total: number | null; computed_total: number; ok: boolean; message: string }
export interface ImportDecision {
  key: ImportField | 'program' | 'budget' | 'other'; label: string; reason: ImportDecisionReason; message: string; hint: string
}
export interface PriorScheduleMemo { task_key: string; task_label: string; memo: string; offset_days: number | null }
export interface PriorEventExtras {
  title: string; old_date_text: string; schedule_memos: PriorScheduleMemo[]; inputs_modules: string[]
  dropped_count: number; bundle_note: string
}
export interface ImportResult {
  import_id: string; mode: 'prior_event' | 'documents'
  values: ImportValue[]; program: ImportProgramRow[]; budget_source: ImportBudgetSource | null
  budget: ImportBudgetRow[]; budget_check: ImportBudgetCheck | null; decisions: ImportDecision[]
  sources: ImportSource[]; prior: PriorEventExtras | null
  ai_used: boolean; ai_error: string | null; provider_id: string | null; model: string | null; warnings: string[]
}
export interface ImportStart { import_id: string; job: JobView }
export interface ImportSourceText { source_id: string; name: string; markdown: string; truncated: boolean }
export interface ImportApply {
  import_id: string; source_ids: string[]; schedule_memos: boolean; schedule_offsets: boolean; inputs_modules: string[]
}
export interface ReferenceDoc {
  id: string; name: string; doc_guess: ImportDocGuess | null; chars: number; added_at: string
  use_in_drafts: boolean; origin: 'import' | 'prior_event'
}
export interface ImportApplyResult {
  references: ReferenceDoc[]; schedule_memos: number; schedule_dates: number; inputs_saved: string[]; warnings: string[]
}
export interface ImportUploadItem { file: Blob; path: string; name: string }

/** 가져오기 올리기: files와 paths를 같은 순서·같은 개수로 붙인다(서버가 개수를 맞춰 본다). */
function importForm(items: ImportUploadItem[]): FormData {
  const fd = new FormData()
  for (const it of items) {
    fd.append('files', it.file, it.name)
    fd.append('paths', it.path)
  }
  return fd
}

// ---- settings 갈래: 설정 > 글꼴(<설정 폴더>/fonts, 피드백 1.6) · 내장 공휴일 ----
export interface UserFont {
  name: string; size: number; families: string[]; weight: number; italic: boolean; brand_weight: number | null
}
export interface UserFontList {
  fonts: UserFont[]; brand_ready: boolean; brand_source: 'fonts' | 'legacy' | 'repo' | 'none'
  legacy_brand_dir: string | null; legacy_font_dirs: string[]; max_bytes: number; max_fonts: number
}
export interface UserFontSaved { name: string; status: 'added' | 'same' | 'renamed' | 'replaced'; state: UserFontList }
export interface HolidayList { covered_years: number[]; items: { date: string; name: string }[] }

export const fontsApi = {
  list: () => request<UserFontList>('GET', '/api/fonts'),
  /** 글꼴 하나(서버는 'file' 하나만 읽는다 — 여러 개는 화면이 하나씩 보낸다). */
  add: (file: Blob, name: string) => request<UserFontSaved>('POST', '/api/fonts', fileForm(file, name)),
  remove: (name: string) => request<void>('DELETE', `/api/fonts/${enc(name)}`),
  holidays: () => request<HolidayList>('GET', '/api/holidays'),
}
