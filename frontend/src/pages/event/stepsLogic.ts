// 행사 화면 단계 카드(STEP 1~5)와 업무 배지의 순수 계산. node --test로 바로 시험한다(tests/eventsteps.test.mjs).
// 2026-11-22 대표 피드백: 주차 런처처럼 'STEP 1 준비 문서 → 2 명단·출력 → 3 홍보 → 4 참석자·당일 → 5 마무리'로 세우고,
// 카드마다 지금 할 것 큰 버튼 하나와 상태 한 줄만 보인다. 빈 단계는 숨긴다.

export interface StepDef {
  n: number
  title: string
  /** 모듈 등록부(registry)의 stage 가운데 이 단계에 드는 것 */
  stages: readonly number[]
  /** 카드 머리의 짧은 설명 */
  blurb: string
}

export const STEPS: readonly StepDef[] = [
  { n: 1, title: '준비 문서', stages: [1, 2], blurb: '계획서·예산표·공문 같은 글 문서를 AI 초안으로 만들고 고칩니다.' },
  { n: 2, title: '명단·출력', stages: [3], blurb: '참석자 명단을 넣고 명패·서명부·자리배치·안내 문안을 만듭니다.' },
  { n: 3, title: '홍보', stages: [4], blurb: '포스터·현수막·진행 슬라이드 시안을 만듭니다.' },
  { n: 4, title: '참석자·당일', stages: [5], blurb: '모집·행사 소개·전자서명·만족도 페이지를 엽니다.' },
  { n: 5, title: '마무리', stages: [6, 7], blurb: '영수증을 정리하고 결과보고·회고를 씁니다.' },
]

/** 등록부 stage → 단계 번호. 표에 없는 stage는 마지막 단계로. */
export function stepOf(stage: number): number {
  return STEPS.find((s) => s.stages.includes(stage))?.n ?? STEPS[STEPS.length - 1].n
}

/** 단계 카드가 쓰는 모듈 하나의 상태(화면이 ModuleView·산출물·작업에서 만든다). */
export interface StepModule {
  id: string
  name: string
  stage: number
  /** 열린(쓸 수 있는) 모듈인가 */
  implemented: boolean
  /** 글 문서(문서 화면에서 만들고 내려받음)인가 */
  doc: boolean
  /** 산출물이 있는가(만듦) */
  made: boolean
  /** 지금 만드는 중인가 */
  running: boolean
  /** 확인할 곳(대조 오류·주의 + 바뀜 표시) 수 */
  issues: number
  /** 열 화면 주소(없으면 null) */
  href: string | null
}

export type StepActionKind = 'make' | 'fix' | 'download' | 'open' | 'wait'

export interface StepAction {
  kind: StepActionKind
  label: string
  href: string | null
}

export interface StepView {
  n: number
  title: string
  blurb: string
  moduleIds: string[]
  /** 상태 한 줄 */
  status: string
  /** 큰 버튼 하나(할 수 있는 것이 없으면 null) */
  action: StepAction | null
  /** 다 만들었고 확인할 곳도 없음 */
  done: boolean
}

/**
 * 고른(보이는) 모듈을 단계별로 묶는다. D-day 일정표(schedule)는 단계 카드가 아니라 일정표 칸이 맡는다.
 * 모듈이 하나도 없는 단계는 뺀다.
 */
export function buildSteps(mods: readonly StepModule[]): StepView[] {
  const out: StepView[] = []
  for (const def of STEPS) {
    const ms = mods.filter((m) => m.id !== 'schedule' && stepOf(m.stage) === def.n)
    if (ms.length === 0) continue
    out.push({ n: def.n, title: def.title, blurb: def.blurb, moduleIds: ms.map((m) => m.id), ...stepState(ms) })
  }
  return out
}

function stepState(ms: readonly StepModule[]): Pick<StepView, 'status' | 'action' | 'done'> {
  const open = ms.filter((m) => m.implemented)
  if (open.length === 0) return { status: '아직 공개 전인 기능입니다.', action: null, done: false }
  const made = open.filter((m) => m.made).length
  const running = open.filter((m) => m.running)
  const issues = open.reduce((s, m) => s + (m.made ? m.issues : 0), 0)
  const allDoc = open.every((m) => m.doc)
  const parts = [`${open.length}개 중 ${made}개 ${allDoc ? '만듦' : '시작함'}`]
  if (running.length > 0) parts.push(`만드는 중 ${running.length}개`)
  if (issues > 0) parts.push(`확인할 곳 ${issues}곳`)
  const status = parts.join(' · ')

  // 열 화면이 없는 모듈(설명만 있는 카드)은 큰 버튼으로 고르지 않는다
  const todo = open.find((m) => !m.made && !m.running && m.href !== null)
  if (todo) return { status, action: { kind: 'make', label: `${todo.name} ${todo.doc ? '만들기' : '열기'}`, href: todo.href }, done: false }
  const fix = open.find((m) => m.made && m.issues > 0)
  if (fix) return { status, action: { kind: 'fix', label: '이어서 고치기', href: fix.href }, done: false }
  if (running.length > 0) return { status, action: { kind: 'wait', label: '만드는 중 보기', href: running[0].href }, done: false }
  const first = open[0]
  return {
    status: allDoc ? `${status} — 문서마다 한글·PDF로 내려받을 수 있습니다` : status,
    action: allDoc
      ? { kind: 'download', label: '내려받기', href: first.href }
      : { kind: 'open', label: '이어서 하기', href: first.href },
    done: true,
  }
}

/** 처음 펼쳐 둘 단계: 아직 끝나지 않은 첫 단계(모두 끝났으면 없음). */
export function currentStep(steps: readonly StepView[]): number | null {
  return steps.find((s) => !s.done && s.action !== null)?.n ?? null
}

// ---- 업무 배지: 상태+기한 하나만 ----

export interface TaskBadgeInput {
  status: '예정' | '진행 중' | '완료' | '건너뜀'
  overdue: boolean
  is_today: boolean
  before_created?: boolean
}

export type BadgeTone = 'plain' | 'info' | 'ok' | 'warn' | 'danger' | 'today'

/** 업무 줄에 다는 배지 하나 — 끝난 업무는 상태, 기한 지남·오늘은 기한, 그 밖에는 상태. */
export function taskBadge(t: TaskBadgeInput): { tone: BadgeTone; text: string } {
  if (t.status === '완료') return { tone: 'ok', text: '완료' }
  if (t.status === '건너뜀') return { tone: 'plain', text: '건너뜀' }
  const doing = t.status === '진행 중' ? '진행 중 · ' : ''
  if (t.overdue) return { tone: 'danger', text: `${doing}기한 지남` }
  if (t.is_today) return { tone: 'today', text: `${doing}오늘까지` }
  // 일정표 범례와 같은 이름 — '기한 지남'으로 세지 않는다
  if (t.before_created) return { tone: 'plain', text: `${doing}만들기 전 지난 업무` }
  return t.status === '진행 중' ? { tone: 'info', text: '진행 중' } : { tone: 'plain', text: '예정' }
}

/** 펼친 칸에 옮긴 업무 성격(사람 처리·연결 문서·추가 업무·만들기 전에 지남)을 한 줄로. 없으면 빈 글자. */
export function taskTraits(t: {
  human_only: boolean
  module_name: string | null
  custom: boolean
  before_created?: boolean
  status: string
}): string {
  const done = t.status === '완료' || t.status === '건너뜀'
  const out: string[] = []
  if (t.human_only) out.push("사람이 처리하는 업무입니다(처리한 뒤 상태를 '완료'로 바꾸세요)")
  if (t.module_name) out.push(`연결된 문서·기능: ${t.module_name}`)
  if (t.custom) out.push('직접 추가한 업무')
  if (t.before_created && !done) out.push('행사를 만들기 전에 이미 기한이 지남')
  return out.join(' · ')
}
