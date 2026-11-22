// 행사 화면 D-day 일정표의 타임라인 순수 계산(좌표·같은 날 묶음·줄 나누기·주 단위 묶음).
// node --test로 바로 시험한다(tests/timeline.test.mjs). 화면은 ScheduleTimeline.tsx.
import type { PlannedTask } from '../../api'

export type TaskLike = Pick<PlannedTask, 'key' | 'title' | 'due' | 'status' | 'overdue' | 'is_today' | 'depends_on'> &
  Partial<Pick<PlannedTask, 'before_created'>>

/** 타임라인 점의 상태 — 색만으로 가르지 않게 모양 글자와 이름을 함께 쓴다. */
// past: 행사를 만들기 전에 이미 날짜가 지난 업무 — '기한 지남'으로 세지 않고 따로 센다(서버 before_created)
export type Tone = 'done' | 'doing' | 'todo' | 'late' | 'past' | 'skip'

export const TONE_LABEL: Record<Tone, string> = {
  done: '완료',
  doing: '진행 중',
  todo: '예정',
  late: '기한 지남',
  past: '만들기 전 지난 업무',
  skip: '건너뜀',
}

/** 점 안에 그리는 모양 글자(색을 못 보는 사람도 가를 수 있게). */
export const TONE_MARK: Record<Tone, string> = {
  done: '✓',
  doing: '▶',
  todo: '○',
  late: '!',
  past: '◇',
  skip: '–',
}

/** 업무 상태 → 점 상태. 기한 지남 판정은 서버(overdue)를 그대로 쓴다. */
export function toneOf(t: Pick<TaskLike, 'status' | 'overdue' | 'before_created'>): Tone {
  if (t.status === '완료') return 'done'
  if (t.status === '건너뜀') return 'skip'
  if (t.overdue) return 'late'
  if (t.before_created) return 'past'
  if (t.status === '진행 중') return 'doing'
  return 'todo'
}

/** 같은 날 여럿이면 가장 급한 상태로 묶음 점을 칠한다. */
const TONE_RANK: Record<Tone, number> = { late: 0, past: 1, doing: 2, todo: 3, done: 4, skip: 5 }

export function worstTone(tones: Tone[]): Tone {
  return tones.reduce<Tone>((w, t) => (TONE_RANK[t] < TONE_RANK[w] ? t : w), tones[0] ?? 'todo')
}

function ymd(s: string): [number, number, number] | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s)
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null
}

/** to - from 날 수(UTC 자정끼리). */
export function dayDiff(from: string, to: string): number {
  const a = ymd(from)
  const b = ymd(to)
  if (!a || !b) return 0
  return Math.round((Date.UTC(b[0], b[1] - 1, b[2]) - Date.UTC(a[0], a[1] - 1, a[2])) / 86400000)
}

/** 'YYYY-MM-DD'에 n일 더하기. */
export function addDays(s: string, n: number): string {
  const p = ymd(s)
  if (!p) return s
  const d = new Date(Date.UTC(p[0], p[1] - 1, p[2] + n))
  return d.toISOString().slice(0, 10)
}

/** 행사일 기준 상대 날짜(음수 = 행사 전). D-숫자 글자로. */
export function relLabel(rel: number): string {
  if (rel === 0) return 'D-day'
  return rel < 0 ? `D${rel}` : `D+${rel}`
}

export const DEFAULT_FROM = -45
export const DEFAULT_TO = 14
/** 오늘이 이보다 멀면 가로축을 늘리지 않는다(오늘 선만 뺀다). */
const TODAY_REACH = 30
/** 행사일 뒤로 늘 남기는 날 수(행사일 선 글자가 잘리지 않게). */
const EVENT_TAIL = 2

export interface Range {
  from: number // 행사일 기준 상대 일수(포함)
  to: number
}

/**
 * 가로축 범위: 기본 D-45~D+14를 업무 기한에 맞춰 좁히거나 넓힌다(앞뒤로 하루씩 여유).
 * 오늘은 업무 범위에서 30일 안쪽일 때만 범위에 넣는다.
 */
export function axisRange(rels: number[], todayRel: number | null): Range {
  if (rels.length === 0) return { from: DEFAULT_FROM, to: DEFAULT_TO }
  let from = Math.min(...rels) - 1
  let to = Math.max(...rels) + 1
  from = Math.min(from, 0)
  // 행사일 선이 오른쪽 끝에 붙으면 '행사일'·'D-day' 글자가 잘리므로 행사 뒤로 이틀은 늘 남긴다
  to = Math.max(to, EVENT_TAIL)
  if (todayRel !== null && todayRel >= from - TODAY_REACH && todayRel <= to + TODAY_REACH) {
    from = Math.min(from, todayRel - 1)
    to = Math.max(to, todayRel + 1)
  }
  return { from, to }
}

/** 상대 일수 → 가로 위치(0~100%). 범위 밖이면 null. */
export function xPct(rel: number, r: Range): number | null {
  if (rel < r.from || rel > r.to) return null
  const span = r.to - r.from
  return span <= 0 ? 50 : ((rel - r.from) / span) * 100
}

export interface Cluster<T extends TaskLike = TaskLike> {
  id: string // 'c<rel>'
  rel: number
  due: string
  tasks: T[]
  tone: Tone
  x: number // %
  lane: number
}

export interface DepBar {
  key: string // '<선행>→<내 업무>'
  fromX: number
  toX: number
  lane: number
  late: boolean // 선행 기한이 내 기한보다 늦다(거꾸로 잡힌 날짜)
}

export interface Ticks {
  rel: number
  x: number
  label: string
}

export interface Timeline<T extends TaskLike = TaskLike> {
  range: Range
  clusters: Cluster<T>[]
  lanes: number
  bars: DepBar[]
  todayX: number | null
  eventX: number
  ticks: Ticks[]
  /** 업무 key → 묶음 id(점을 누른 업무를 다시 찾을 때). */
  clusterOf: Record<string, string>
  /** 줄이 모자라 최소 간격보다 가깝게 겹쳐 둔 점 수(0이면 제목이 겹치지 않는다). */
  overlaps: number
}

/**
 * 같은 날 기한의 업무를 한 점으로 묶고, 가까운 점끼리 겹치지 않게 줄(lane)을 나눈다.
 * minGapPct: 같은 줄에서 점 사이 최소 간격(%). 줄은 maxLanes까지, 넘치면 가장 덜 붐비는 줄에 겹쳐 둔다.
 */
export function buildTimeline<T extends TaskLike>(
  tasks: T[],
  eventDate: string,
  today: string | null,
  opts: { minGapPct?: number; maxLanes?: number } = {},
): Timeline<T> {
  const minGap = opts.minGapPct ?? 4
  const maxLanes = Math.max(1, opts.maxLanes ?? 4)
  const rels = tasks.map((t) => dayDiff(eventDate, t.due))
  const todayRel = today ? dayDiff(eventDate, today) : null
  const range = axisRange(rels, todayRel)

  const byRel = new Map<number, T[]>()
  tasks.forEach((t, i) => {
    const list = byRel.get(rels[i]) ?? []
    list.push(t)
    byRel.set(rels[i], list)
  })
  const sorted = [...byRel.entries()].sort((a, b) => a[0] - b[0])
  const laneEnd: number[] = [] // 줄마다 마지막 점의 x
  const clusters: Cluster<T>[] = []
  const clusterOf: Record<string, string> = {}
  let overlaps = 0
  for (const [rel, list] of sorted) {
    const x = xPct(rel, range) ?? 0
    let lane = laneEnd.findIndex((end) => x - end >= minGap)
    if (lane === -1) {
      if (laneEnd.length < maxLanes) lane = laneEnd.length
      else {
        lane = laneEnd.indexOf(Math.min(...laneEnd))
        overlaps += 1
      }
    }
    laneEnd[lane] = x
    const id = `c${rel}`
    clusters.push({ id, rel, due: list[0].due, tasks: list, tone: worstTone(list.map(toneOf)), x, lane })
    for (const t of list) clusterOf[t.key] = id
  }

  const relOf = new Map(tasks.map((t, i) => [t.key, rels[i]]))
  const laneOfKey = new Map<string, number>()
  for (const c of clusters) for (const t of c.tasks) laneOfKey.set(t.key, c.lane)
  const bars: DepBar[] = []
  for (const t of tasks) {
    const mine = relOf.get(t.key)
    if (mine === undefined) continue
    for (const dep of t.depends_on ?? []) {
      const theirs = relOf.get(dep)
      if (theirs === undefined || theirs === mine) continue
      const a = xPct(theirs, range) ?? 0
      const b = xPct(mine, range) ?? 0
      bars.push({ key: `${dep}→${t.key}`, fromX: Math.min(a, b), toX: Math.max(a, b), lane: laneOfKey.get(t.key) ?? 0, late: theirs > mine })
    }
  }

  const span = range.to - range.from
  const step = span > 90 ? 14 : span > 30 ? 7 : span > 12 ? 3 : 1
  const ticks: Ticks[] = []
  // 행사일(0)에 맞춰 눈금을 찍는다
  const first = Math.ceil(range.from / step) * step
  for (let rel = first; rel <= range.to; rel += step) {
    ticks.push({ rel, x: xPct(rel, range) ?? 0, label: relLabel(rel) })
  }

  return {
    range,
    clusters,
    lanes: Math.max(1, laneEnd.length),
    bars,
    todayX: todayRel === null ? null : xPct(todayRel, range),
    eventX: xPct(0, range) ?? 0,
    ticks,
    clusterOf,
    overlaps,
  }
}

/** 점 아래 제목 글자: 하나면 그 업무 이름, 여럿이면 '첫 업무 외 N건'. */
export function clusterTitle(c: Pick<Cluster, 'tasks'>): string {
  const first = c.tasks[0]?.title ?? ''
  return c.tasks.length > 1 ? `${first} 외 ${c.tasks.length - 1}건` : first
}

/**
 * 점 아래에 제목을 넣으면 점 사이가 제목 폭(labelPx)만큼 떨어져야 한다.
 * 화면 폭(containerPx)에서 줄(maxLanes)을 나눠도 겹치면, 그림 폭을 넓혀(가로 스크롤) 겹치지 않을 때까지 늘린다.
 * 가장 넓어도 maxScale배까지. 돌려주는 widthPx가 containerPx보다 크면 가로로 밀어 볼 수 있게 한다.
 */
export function fitTimeline<T extends TaskLike>(
  tasks: T[],
  eventDate: string,
  today: string | null,
  containerPx: number,
  opts: { labelPx?: number; maxLanes?: number; maxScale?: number } = {},
): { tl: Timeline<T>; widthPx: number } {
  const labelPx = opts.labelPx ?? 104
  const maxLanes = opts.maxLanes ?? 3
  const maxScale = opts.maxScale ?? 4
  const base = Math.max(320, containerPx || 0)
  let widthPx = base
  for (;;) {
    const tl = buildTimeline(tasks, eventDate, today, { minGapPct: (labelPx / widthPx) * 100, maxLanes })
    if (tl.overlaps === 0 || widthPx >= base * maxScale) return { tl, widthPx }
    widthPx = Math.min(base * maxScale, Math.round(widthPx * 1.25))
  }
}

export interface WeekGroup<T extends TaskLike = TaskLike> {
  id: string
  fromRel: number
  toRel: number
  label: string // 'D-45 ~ D-39'
  startDate: string
  endDate: string
  tasks: T[]
  hasToday: boolean
  hasEvent: boolean
}

/**
 * 휴대폰 폭의 주 단위 세로 타임라인: 행사일을 기준으로 7일씩 끊는다. 행사 전은 D-day가 주의 마지막 날이 되게
 * (D-6~D-day, D-13~D-7 …), 행사 뒤는 D+1~D+7, D+8~D+14 …로 끊는다. 업무가 없는 주는 뺀다.
 * 다만 오늘이 든 주는 업무가 없어도 업무 범위 안이면 빈 주로 넣는다(휴대폰에서도 '오늘'이 어디인지 보이게).
 */
export function weekGroups<T extends TaskLike>(tasks: T[], eventDate: string, today: string | null): WeekGroup<T>[] {
  const todayRel = today ? dayDiff(eventDate, today) : null
  const weekOf = (rel: number) => (rel <= 0 ? -Math.floor(-rel / 7) : Math.floor((rel - 1) / 7) + 1)
  const map = new Map<number, T[]>()
  for (const t of tasks) {
    const w = weekOf(dayDiff(eventDate, t.due))
    const list = map.get(w) ?? []
    list.push(t)
    map.set(w, list)
  }
  if (todayRel !== null && map.size > 0) {
    const tw = weekOf(todayRel)
    const ws = [...map.keys()]
    if (!map.has(tw) && tw > Math.min(...ws) && tw < Math.max(...ws)) map.set(tw, [])
  }
  return [...map.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([w, list]) => {
      // w <= 0: (w*7-6 … w*7), w >= 1: ((w-1)*7+1 … w*7)
      const fromRel = w <= 0 ? w * 7 - 6 : (w - 1) * 7 + 1
      const toRel = w <= 0 ? w * 7 : w * 7
      const sortedTasks = [...list].sort((a, b) => a.due.localeCompare(b.due))
      return {
        id: `w${w}`,
        fromRel,
        toRel,
        label: `${relLabel(fromRel)} ~ ${relLabel(toRel)}`,
        startDate: addDays(eventDate, fromRel),
        endDate: addDays(eventDate, toRel),
        tasks: sortedTasks,
        hasToday: todayRel !== null && todayRel >= fromRel && todayRel <= toRel,
        hasEvent: fromRel <= 0 && toRel >= 0,
      }
    })
}

/** 상태별 개수(범례에 함께 보인다). */
export function toneCounts(tasks: Pick<TaskLike, 'status' | 'overdue' | 'before_created'>[]): Record<Tone, number> {
  const c: Record<Tone, number> = { done: 0, doing: 0, todo: 0, late: 0, past: 0, skip: 0 }
  for (const t of tasks) c[toneOf(t)] += 1
  return c
}

/** 범례에 보일 상태 — 건너뜀·만들기 전 지난 업무는 있을 때만. */
export function legendTones(counts: Record<Tone, number>): Tone[] {
  const order: Tone[] = ['late', 'past', 'doing', 'todo', 'done', 'skip']
  return order.filter((t) => counts[t] > 0 || (t !== 'skip' && t !== 'past'))
}

/**
 * '오늘 할 일·기한 지남' 칸이 비었을 때의 문구. 만들기 전 지난 업무는 '기한 지남'으로 세지 않지만
 * 아래 안내·범례와 어긋나 보이지 않게 따로 짚는다.
 */
export function focusEmptyText(pastCount: number): string {
  if (pastCount <= 0) return '오늘 할 일과 기한이 지난 일이 없습니다.'
  return `오늘 할 일과 기한이 지난 일은 없습니다. 행사를 만들기 전에 이미 날짜가 지난 업무 ${pastCount}건은 아래 D-day 일정표에서 한꺼번에 정리할 수 있습니다.`
}
