// 날짜·금액 표시. 브라우저 시간대에 흔들리지 않게 문자열에서 바로 연·월·일을 읽는다.

const WEEKDAYS_KO = '일월화수목금토'

/** 'YYYY-MM-DD' 또는 ISO 일시 문자열의 날짜 부분 */
export function datePart(s: string): string {
  return s.slice(0, 10)
}

/** ISO 일시 문자열의 'HH:MM' (서버가 준 시간대 그대로) */
export function timePart(s: string): string {
  const m = /T(\d{2}):(\d{2})/.exec(s)
  return m ? `${m[1]}:${m[2]}` : ''
}

function ymd(s: string): [number, number, number] | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s)
  if (!m) return null
  return [Number(m[1]), Number(m[2]), Number(m[3])]
}

export function weekdayKo(s: string): string {
  const p = ymd(s)
  if (!p) return ''
  return WEEKDAYS_KO[new Date(Date.UTC(p[0], p[1] - 1, p[2])).getUTCDay()]
}

/** 학교 서식: '2026. 12. 4.(금)' */
export function formatDateKo(s: string | null | undefined, withWeekday = true): string {
  if (!s) return ''
  const p = ymd(s)
  if (!p) return s
  const base = `${p[0]}. ${p[1]}. ${p[2]}.`
  return withWeekday ? `${base}(${weekdayKo(s)})` : base
}

/** 두 날짜('YYYY-MM-DD…')의 날 수 차이(to - from). 시간대와 무관하게 UTC 자정끼리 뺀다. */
export function daysBetween(from: string, to: string): number {
  const a = ymd(from)
  const b = ymd(to)
  if (!a || !b) return 0
  return Math.round((Date.UTC(b[0], b[1] - 1, b[2]) - Date.UTC(a[0], a[1] - 1, a[2])) / 86400000)
}

export function formatDDay(n: number): string {
  if (n === 0) return 'D-day'
  return n > 0 ? `D-${n}` : `D+${-n}`
}

export function formatOffset(offset: number): string {
  return formatDDay(-offset)
}

export function formatWon(n: number): string {
  return `${n.toLocaleString('ko-KR')}원`
}

/** 날짜와 시각을 +09:00 일시 문자열로 */
export function toIsoKst(date: string, time: string): string {
  return `${date}T${time || '00:00'}:00+09:00`
}

export function todayLocal(): string {
  const d = new Date()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${mm}-${dd}`
}
