// AI 작업 화면(AiConsole)의 순수 계산 — 경과 시간 글, 저절로 내림 판정, 보일 글, 여러 작업 중 고르기.
// 서버(app/llm/progress.py)가 줄을 이미 합쳐 보내므로(글 델타는 마지막 줄에 이어 붙임) 화면은 그대로 보인다.

export interface ConsoleLike {
  lines: string[]
  seq: number
}

export interface ConsoleJobLike {
  id: string
  state: string
  started_at: string | null
  console?: ConsoleLike | null
}

const FINISHED = new Set(['done', 'failed', 'cancelled'])

/** 아직 응답이 없을 때 상자 안 문구 */
export const CONSOLE_PLACEHOLDER = '첫 응답을 기다리는 중… (보통 10~30초)'

/** 경과 초 → '45초' · '2분 5초' · '1시간 3분' */
export function formatElapsed(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds))
  if (s < 60) return `${s}초`
  const m = Math.floor(s / 60)
  if (m < 60) return s % 60 ? `${m}분 ${s % 60}초` : `${m}분`
  const h = Math.floor(m / 60)
  return m % 60 ? `${h}시간 ${m % 60}분` : `${h}시간`
}

/** 작업이 시작된 때부터 지금까지의 초(로컬 앱이라 서버·화면 시계가 같다). 시작 전이면 null */
export function elapsedSeconds(startedAt: string | null | undefined, nowMs: number): number | null {
  if (!startedAt) return null
  const t = Date.parse(startedAt)
  if (Number.isNaN(t)) return null
  return Math.max(0, Math.floor((nowMs - t) / 1000))
}

/**
 * 새 글이 왔을 때 맨 아래로 내릴까 — 사용자가 맨 아래(또는 거의 맨 아래)에 있을 때만 내린다.
 * 위로 올려 읽는 중이면 내리지 않는다. slack: 맨 아래로 볼 여유(px).
 */
export function isNearBottom(scrollTop: number, scrollHeight: number, clientHeight: number, slack = 24): boolean {
  return scrollHeight - (scrollTop + clientHeight) <= slack
}

/** 상자에 보일 글(줄을 줄바꿈으로 잇는다). 글이 없으면 null(자리 문구를 보인다) */
export function consoleText(c: ConsoleLike | null | undefined): string | null {
  if (!c || c.lines.length === 0) return null
  if (c.lines.every((l) => l.trim() === '')) return null
  return c.lines.join('\n')
}

/**
 * 여러 작업(한꺼번에 만들기) 중 상자에 보일 하나: 글이 있는 진행 중 작업 중 가장 앞의 것 →
 * 진행 중 작업 → 글이 있는 끝난 작업 중 가장 뒤의 것. 없으면 null.
 */
export function pickConsoleJob<T extends ConsoleJobLike>(jobs: T[]): T | null {
  const running = jobs.filter((j) => !FINISHED.has(j.state) && j.console)
  const talking = running.find((j) => (j.console?.lines.length ?? 0) > 0)
  if (talking) return talking
  const started = running.find((j) => j.started_at)
  if (started) return started
  const finished = jobs.filter((j) => FINISHED.has(j.state) && (j.console?.lines.length ?? 0) > 0)
  return finished.length ? finished[finished.length - 1] : null
}

/** 작업이 끝났는가(상자를 접힌 채 남길지) */
export function consoleFinished(state: string): boolean {
  return FINISHED.has(state)
}
