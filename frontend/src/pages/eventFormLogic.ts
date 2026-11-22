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
