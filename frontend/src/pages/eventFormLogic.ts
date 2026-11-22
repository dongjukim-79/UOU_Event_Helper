// 1단계 화면(새 행사·기본정보 수정·행사 화면)의 순수 계산. node --test로 바로 시험한다(tests/stage1ux.test.mjs).
import type { ModuleView, PlannedTask } from '../api'

/** 글 문서 6종(backend pipeline/api.py ALL_ORDER와 같은 순서). */
export const GEN_ALL_ORDER = ['budget_table', 'plan', 'venue', 'coop_letter', 'scenario', 'press'] as const

type ModuleLike = Pick<ModuleView, 'id' | 'implemented' | 'preview'>

/**
 * 모듈 고르기 묶음: 쓸 수 있는(공개된) 모듈 / 미리 써 보기로 연 모듈 / 아직 공개 전 모듈.
 * 판정은 모듈 목록 API의 implemented(열림)·preview(공개 단계 밖인데 미리 써 보기로 열림)를 그대로 쓴다.
 */
export function groupModules<M extends ModuleLike>(modules: M[]): { open: M[]; preview: M[]; closed: M[] } {
  const open: M[] = []
  const preview: M[] = []
  const closed: M[] = []
  for (const m of modules) {
    if (!m.implemented) closed.push(m)
    else if (m.preview) preview.push(m)
    else open.push(m)
  }
  return { open, preview, closed }
}

/** [6종 모두 만들기] 대상: 이 행사에서 고른 문서 가운데 열린 것, 만드는 순서대로. */
export type GenAllModule = (typeof GEN_ALL_ORDER)[number]

export function genAllTargets(modules: ModuleLike[], selected: string[]): GenAllModule[] {
  const openIds = new Set(modules.filter((m) => m.implemented).map((m) => m.id))
  return GEN_ALL_ORDER.filter((mid) => selected.includes(mid) && openIds.has(mid))
}

type TaskLike = Pick<PlannedTask, 'key' | 'status' | 'before_created'>

/** 만들기 전에 이미 기한이 지난, 끝나지 않은 업무(한꺼번에 완료·건너뜀으로 표시할 대상). */
export function lateStartTasks<T extends TaskLike>(tasks: T[]): T[] {
  return tasks.filter((t) => t.before_created && t.status !== '완료' && t.status !== '건너뜀')
}

/** 새 행사·기본정보 수정 화면에서 접어 두는 묶음. */
export type FoldKey = 'more' | 'program' | 'budget' | 'advanced'

/** 접는 칸 판정에 쓰는 입력(화면 Draft의 일부). */
export interface FoldDraft {
  kind: string
  purpose: string
  summary: string
  endDate: string
  endTime: string
  venueKind: string
  mapUrl: string
  audienceDesc: string
  capacity: string
  external: boolean
  department: string
  coHosts: string
  notes: string
  program: unknown[]
  budgetSource: string
  budget: unknown[]
  templateBundle: string
}

/** 기본값(빈 새 행사)과 같으면 접는다 — 종류 '세미나', 장소 종류 '강의실'은 기본값이라 값으로 치지 않는다. */
export const FOLD_DEFAULTS = { kind: '세미나', venueKind: '강의실' } as const

/**
 * 어느 접이식을 펼쳐 둘지: 값이 든 묶음은 펼친다(기본정보 수정·복제에서 적어 둔 칸이 숨지 않게).
 * 문서 서식(고급)은 설정의 기본 묶음과 다른 묶음을 골랐을 때만 펼친다.
 */
export function foldOpen(d: FoldDraft, defaultBundle: string): Record<FoldKey, boolean> {
  const t = (s: string) => s.trim() !== ''
  return {
    more:
      d.kind !== FOLD_DEFAULTS.kind ||
      d.venueKind !== FOLD_DEFAULTS.venueKind ||
      d.external ||
      [d.purpose, d.summary, d.endDate, d.endTime, d.mapUrl, d.audienceDesc, d.capacity, d.department, d.coHosts, d.notes].some(t),
    program: d.program.length > 0,
    budget: d.budget.length > 0 || t(d.budgetSource),
    advanced: t(d.templateBundle) && t(defaultBundle) && d.templateBundle !== defaultBundle,
  }
}

/** 문서 서식 한 줄 글자: 비었거나 설정 기본과 같으면 '기본', 아니면 묶음 이름. */
export function bundleLine(templateBundle: string, defaultBundle: string, nameOf: (id: string) => string | undefined): string {
  if (!templateBundle || templateBundle === defaultBundle) return '기본'
  return nameOf(templateBundle) ?? '목록에 없는 서식'
}

// ---- 행사 종류별 기본 문서 구성(docs/decisions.md 41, 2026-11-22) ----
// 표는 backend app/modules/registry.py KIND_DEFAULT_MODULES 하나뿐이다 — 화면은 GET /api/modules/kind-defaults로 받는다.
// 받기 전·못 받았을 때는 아래 안전한 기본(1·2단계라 늘 열려 있는 문서)만 미리 고른다.

/** 표를 못 받았을 때의 기본: D-day 일정표·계획서(안)·행사 예산표. */
export const BASE_DEFAULT_MODULES: readonly string[] = ['schedule', 'plan', 'budget_table']

export interface KindDefaultsLike {
  base: readonly string[]
  kinds: Readonly<Record<string, readonly string[]>>
}

/** 이 종류에 따로 정한 구성이 있는가(받은 표 기준). */
export function hasKindKit(kind: string | null, table: KindDefaultsLike | null): boolean {
  return !!(kind && table && table.kinds[kind])
}

/** 가져온 자료의 문서 종류(ImportSource.doc_guess) → 체크할 문서 모듈. 'other'는 없음. */
export const DOC_GUESS_MODULE: Readonly<Record<string, string>> = {
  plan: 'plan',
  budget: 'budget_table',
  coop_letter: 'coop_letter',
  venue: 'venue',
  scenario: 'scenario',
  press: 'press',
  notice: 'notice',
  report: 'report',
}

/** 읽은 자료(실패·건너뜀 제외)의 문서 종류에서 고를 모듈. 순서는 자료 순서, 겹침 없음. */
export function guessedModules(sources: { status: string; doc_guess: string | null }[]): string[] {
  const out: string[] = []
  for (const s of sources) {
    if (s.status === 'failed' || s.status === 'skipped' || !s.doc_guess) continue
    const mid = DOC_GUESS_MODULE[s.doc_guess]
    if (mid && !out.includes(mid)) out.push(mid)
  }
  return out
}

/**
 * 종류별 기본 구성 가운데 지금 고를 수 있는(공개된) 모듈만. 미리 써 보기·공개 전 모듈은 미리 체크하지 않는다.
 * 모듈 목록을 못 읽었으면(빈 목록) 기본 구성(일정표·계획서·예산표 — 1·2단계라 늘 열려 있음)을 그대로 쓴다.
 * kind가 null이면 종류를 고르지 않은 것(기본 구성). table은 서버에서 받은 종류별 표(받기 전·실패면 null → 기본 구성).
 */
export function kindDefaultModules(kind: string | null, modules: ModuleLike[], table: KindDefaultsLike | null = null): string[] {
  const base = table?.base?.length ? table.base : BASE_DEFAULT_MODULES
  const kit = (kind && table?.kinds[kind]) || base
  if (modules.length === 0) return [...BASE_DEFAULT_MODULES]
  const open = new Set(modules.filter((m) => m.implemented && !m.preview).map((m) => m.id))
  return kit.filter((id) => open.has(id))
}

/**
 * '만들 문서 고르기'의 체크 = (미리 고른 것 ∪ 사용자가 켠 것) − 사용자가 끈 것.
 * 미리 고른 것(preset)은 종류 기본 구성·가져온 자료에서 바뀌지만, 사용자가 직접 바꾼 체크는 그대로 이긴다.
 */
export function resolveModules(preset: readonly string[], userOn: readonly string[], userOff: readonly string[]): string[] {
  const out: string[] = []
  for (const id of [...preset, ...userOn]) if (!userOff.includes(id) && !out.includes(id)) out.push(id)
  return out
}

/** 체크 하나를 바꿨을 때 사용자 선택(켠 것·끈 것)을 고친다. */
export function toggleUserChoice(
  id: string,
  checked: boolean,
  choice: { on: readonly string[]; off: readonly string[] },
): { on: string[]; off: string[] } {
  const on = choice.on.filter((x) => x !== id)
  const off = choice.off.filter((x) => x !== id)
  return checked ? { on: [...on, id], off } : { on, off: [...off, id] }
}

/** 두 목록이 같은 모듈 집합인가(순서 무시). */
export function sameModules(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((x) => b.includes(x))
}
