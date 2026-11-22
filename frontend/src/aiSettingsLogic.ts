// 설정의 'AI' 칸·내보내기 점검·위쪽 막대 상태 칩의 순수 계산.
// node 시험(frontend/tests/aisettings.test.mjs)이 바로 읽으므로 다른 모듈을 import하지 않는다(타입만 여기서 정한다).

export interface ModelOptionLite {
  id: string
  label: string
  hint: string
}

export interface Choice {
  value: string
  label: string
}

/** '직접 입력…'을 고른 표시 — 저장 값이 아니다(고르면 글자 칸이 열린다). */
export const CUSTOM_MODEL = '__custom__'

/** 맨 위 선택지(값 비움 = 지금 저장 형식). 구독 CLI는 '기본(권장)', API 키 종류는 꼭 골라야 한다. */
export function defaultModelLabel(kind: string): string {
  if (kind.startsWith('cli_')) return '기본(권장)'
  if (kind === 'openai_compat') return '기본 — 서버의 첫 모델'
  return '— 모델을 고르세요 —'
}

/**
 * 모델 선택칸의 선택지: 기본 → 목록 → (목록에 없는, 예전에 적어 둔 값) → 직접 입력….
 * 예전 값은 지우지 않고 선택지로 남긴다(옛 설정 호환).
 */
export function modelChoices(kind: string, models: ModelOptionLite[], current: string): Choice[] {
  const out: Choice[] = [{ value: '', label: defaultModelLabel(kind) }]
  const cur = current.trim()
  if (cur && !models.some((m) => m.id === cur)) out.push({ value: cur, label: `${cur} (예전에 적어 둔 값)` })
  for (const m of models) out.push({ value: m.id, label: m.hint ? `${m.label} — ${m.hint}` : m.label })
  out.push({ value: CUSTOM_MODEL, label: '직접 입력…' })
  return out
}

/** 동시 실행 수·제한 시간이 기본값과 다른가(접힌 머리에 '바꾼 값 있음'). */
export function limitsChanged(concurrency: number, timeoutS: number, defConcurrency: number, defTimeoutS: number): boolean {
  return concurrency !== defConcurrency || timeoutS !== defTimeoutS
}

/** 문서(모듈)마다 따로 지정한 수 — 지금 화면에 있는 AI 모듈만 센다. */
export function overrideCount(moduleProviders: Record<string, string>, llmModuleIds: string[]): number {
  const ids = new Set(llmModuleIds)
  return Object.entries(moduleProviders).filter(([m, pid]) => ids.has(m) && !!pid).length
}

// ---- 위쪽 막대 상태 칩 ----

export interface AiStatusLite {
  state: 'ready' | 'check'
  detail: string
  provider_name: string | null
  active_jobs: number
}

export interface Chip {
  text: string
  tone: 'ok' | 'warn' | 'info'
  title: string
}

/** 'AI 준비됨 / AI 확인 필요 / 진행 중 N건' 하나. 상태를 못 받았으면 null(칩을 그리지 않는다). */
export function aiChip(s: AiStatusLite | null): Chip | null {
  if (!s) return null
  const who = s.provider_name ? `${s.provider_name}: ` : ''
  if (s.active_jobs > 0) return { text: `진행 중 ${s.active_jobs}건`, tone: 'info', title: `AI가 문서를 만드는 중입니다. ${who}${s.detail}` }
  if (s.state === 'ready') return { text: 'AI 준비됨', tone: 'ok', title: `${who}${s.detail}` }
  return { text: 'AI 확인 필요', tone: 'warn', title: `${who}${s.detail} 눌러서 설정의 AI 칸을 여세요.` }
}

// ---- 내보내기 점검 요약 ----

export interface ToolLite {
  ok: boolean
}
export interface ExporterCheckLite {
  hwpx_ok: boolean
  pdf_ok: boolean
  node: ToolLite
  kordoc: ToolLite
  chromium: ToolLite
}

export interface ExportSummary {
  hwpx: string
  pdf: string
  /** 안 될 때만 할 일 한 줄(쉬운 말). 다 되면 null */
  todo: string | null
  /** Node가 없거나 낮다 — '문제 해결' 접이식을 보인다 */
  nodeProblem: boolean
}

export function exportSummary(c: ExporterCheckLite): ExportSummary {
  let todo: string | null = null
  if (!c.node.ok) todo = '문서 만들기 도구(Node.js 20 이상)가 필요합니다. 설치한 뒤 앱 설치를 다시 해 주세요.'
  else if (!c.kordoc.ok) todo = '문서 만들기 도구가 없거나 판이 다릅니다. 앱 설치를 다시 해 주세요.'
  else if (!c.pdf_ok) todo = 'PDF를 그릴 브라우저가 없습니다. 크롬이나 엣지를 설치하거나 앱 설치를 다시 해 주세요.'
  return {
    hwpx: c.hwpx_ok ? 'HWPX 만들 수 있음' : 'HWPX 만들 수 없음',
    pdf: c.pdf_ok ? 'PDF 만들 수 있음' : 'PDF 만들 수 없음',
    todo,
    nodeProblem: !c.node.ok,
  }
}

// ---- 종류 라디오 이름(처음 실행·설정 'AI' 칸) ----
// 공용 PROVIDER_KIND_LABELS의 '구독 CLI'는 개발자 말이라, 라디오에는 쉬운 이름을 쓴다(저장 값은 그대로 kind).
const KIND_RADIO_LABELS: Record<string, string> = {
  cli_claude: '클로드 (기본 · 구독 계정)',
  cli_codex: '코덱스 (구독 계정)',
  cli_gemini: '제미나이 (구독 계정)',
}

export function kindRadioLabel(kind: string, fallback: string): string {
  return KIND_RADIO_LABELS[kind] ?? fallback
}
