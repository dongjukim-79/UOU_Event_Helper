// 명단 화면(갈래 A)의 순수 도우미. 화면 상태만 다루고 저장·전송은 하지 않는다.
// 의전 순서(precedence)는 사용자가 정한다(stage3-design 2-3, 질문 13) — 순서 목록은 precedence가 있는 사람뿐이다.
import type { Attendee, ColumnMapping, HeaderColumn, RosterField } from '../../api'

/** Attendee 필드의 화면 이름(edited·충돌 표시용). 모르는 필드는 그대로 보인다. */
export const ATTENDEE_FIELD_LABELS: Record<string, string> = {
  // 5단계 웹 앱 가져오기: 성명·소속만 맞은 새 접수를 그 사람으로 볼지(확인 필요, importer.IDENTITY_FIELD)
  identity: '같은 사람인지(성명·소속만 같음)',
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
  checked_in: '출석',
  precedence: '의전 순서',
  tags: '표지',
  nameplate: '명패 여부',
  plate_text: '명패 문안',
  consent: '동의',
  guest_no: '시나리오 연결',
  send_affiliation: '소속도 보냄',
  note: '비고',
}

export function fieldLabel(f: string): string {
  return ATTENDEE_FIELD_LABELS[f] ?? f
}

/** 의전 순서 목록(precedence 오름차순, 같으면 명단 순). */
export function orderList(people: Attendee[]): Attendee[] {
  return people
    .map((a, i) => ({ a, i }))
    .filter((x) => x.a.precedence !== null)
    .sort((x, y) => (x.a.precedence as number) - (y.a.precedence as number) || x.i - y.i)
    .map((x) => x.a)
}

/** ids 순서대로 precedence를 1..n으로 다시 매긴다. ids에 없는 사람은 순서 없음(null). */
export function renumber(people: Attendee[], ids: string[]): Attendee[] {
  const pos = new Map(ids.map((id, i) => [id, i + 1]))
  return people.map((a) => {
    const p = pos.get(a.id) ?? null
    return a.precedence === p ? a : { ...a, precedence: p }
  })
}

/** 순서 목록 안에서 from 자리의 사람을 to 자리로 옮긴다. */
export function moveInOrder(people: Attendee[], from: number, to: number): Attendee[] {
  const ids = orderList(people).map((a) => a.id)
  if (from < 0 || from >= ids.length || to < 0 || to >= ids.length || from === to) return people
  const [moved] = ids.splice(from, 1)
  ids.splice(to, 0, moved)
  return renumber(people, ids)
}

/** 순서 끝에 넣는다(이미 있으면 그대로). */
export function addToOrder(people: Attendee[], id: string): Attendee[] {
  const ids = orderList(people).map((a) => a.id)
  if (ids.includes(id)) return people
  return renumber(people, [...ids, id])
}

/** 순서에서 뺀다(나머지는 1..n으로 다시 매김). */
export function removeFromOrder(people: Attendee[], id: string): Attendee[] {
  return renumber(
    people,
    orderList(people)
      .map((a) => a.id)
      .filter((x) => x !== id),
  )
}

/** 내빈·발표자 가운데 순서가 없고 불참이 아닌 사람을 명단 순으로 순서 끝에 넣는다. */
export function addGuestsToOrder(people: Attendee[]): Attendee[] {
  const ids = orderList(people).map((a) => a.id)
  for (const a of people) {
    if (a.precedence === null && (a.category === '내빈' || a.category === '발표자') && a.attendance !== '불참') ids.push(a.id)
  }
  return renumber(people, ids)
}

/** '오찬, 단상' → ['오찬','단상'] (빈 칸·중복 제거). */
export function parseTags(text: string): string[] {
  const out: string[] = []
  for (const t of text.split(/[,，]/)) {
    const v = t.trim()
    if (v && !out.includes(v)) out.push(v)
  }
  return out
}

/** 저장 전 화면 검사: 성명 빈 행 번호(1부터, 화면 명단 순). */
export function blankNameRows(people: Attendee[]): number[] {
  const out: number[] = []
  people.forEach((a, i) => {
    if (!a.name.trim()) out.push(i + 1)
  })
  return out
}

/** 두 명단이 같은가(저장하지 않은 고침이 있는지). */
export function sameAttendees(a: Attendee[], b: Attendee[]): boolean {
  if (a.length !== b.length) return false
  return JSON.stringify(a) === JSON.stringify(b)
}

/** 열 대응에서 같은 필드를 고른 열 묶음(버림 제외). 필드 → 열 key 목록(2개 이상만). */
export function duplicateMappings(mapping: ColumnMapping): Array<[RosterField, string[]]> {
  const by = new Map<RosterField, string[]>()
  for (const [key, f] of Object.entries(mapping.columns)) {
    if (f === '버림') continue
    by.set(f, [...(by.get(f) ?? []), key])
  }
  return [...by.entries()].filter(([, keys]) => keys.length > 1)
}

/** 민감 열인가(머리 이름 또는 값 형태로 '저장하지 않음' 고정). */
export function isSensitiveColumn(c: HeaderColumn): boolean {
  return c.forced_drop || !!c.value_drop
}

/** 민감 열의 이유 문구. */
export function sensitiveReason(c: HeaderColumn): string {
  if (c.forced_drop) return '민감 정보 열(머리 이름)'
  if (c.value_drop) return `${c.value_drop}로 보임`
  return ''
}

/** 동의 열(연락·주차업체)을 대응했는가 — 미동의 값 처리 칸을 보일지. */
export function mapsConsent(mapping: ColumnMapping): boolean {
  return Object.values(mapping.columns).some((f) => f === 'consent_contact' || f === 'consent_parking')
}

/** 오늘 날짜 'YYYY-MM-DD'(이 컴퓨터 시각). */
export function todayIso(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** 'YYYY-MM-DD' → '2026. 12. 4.'(문서 서식). 비면 ''. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return ''
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso)
  return m ? `${Number(m[1])}. ${Number(m[2])}. ${Number(m[3])}.` : iso
}

/** 바이트 → '1.2 MB' 같은 짧은 표기. */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
