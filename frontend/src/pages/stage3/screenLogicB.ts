// 화면 갈래 B(인쇄·자리배치·주차·안내)의 순수 계산. React·화면 부품에 기대지 않아 node로 바로 시험한다
// (backend/tests/test_stage3_screens_b.py → frontend/tests/stage3b.test.mjs). 값 import는 하지 않는다(타입만).
// 이름·연락처·차량번호는 화면 상태에서만 다루고 여기서 저장하거나 기록하지 않는다.
import type {
  Attendee,
  ParkingStatus,
  ParkingTarget,
  Seat,
  SeatingKind,
  SeatingPlan,
} from '../../api'

// ---- 명패 ----------------------------------------------------------------------------

/** 명패 대상 여부 — 백엔드 printing/nameplate.is_target와 같다(불참 제외, nameplate 우선, 없으면 구분 기본값). */
export function isNameplateTarget(a: Pick<Attendee, 'attendance' | 'nameplate' | 'category'>, includeAttendees: boolean): boolean {
  if (a.attendance === '불참') return false
  if (a.nameplate !== null) return a.nameplate
  return a.category === '내빈' || a.category === '발표자' || (includeAttendees && a.category === '참석자')
}

/** 명패 대상(출력 순서). 의전 순서(없으면 뒤) → 명단 순 — 백엔드 order_key와 같다. 검사 문구의 'n번째'가 이 순서다. */
export function nameplateTargets<T extends Pick<Attendee, 'id' | 'attendance' | 'nameplate' | 'category' | 'precedence'>>(
  attendees: T[],
  includeAttendees: boolean,
): T[] {
  const index = new Map(attendees.map((a, i) => [a.id, i]))
  return attendees
    .filter((a) => isNameplateTarget(a, includeAttendees))
    .sort((x, y) => {
      const nx = x.precedence === null ? 1 : 0
      const ny = y.precedence === null ? 1 : 0
      if (nx !== ny) return nx - ny
      const px = x.precedence ?? 0
      const py = y.precedence ?? 0
      if (px !== py) return px - py
      return (index.get(x.id) ?? 0) - (index.get(y.id) ?? 0)
    })
}

export type PlateMark = '누락' | '빠짐' | '바뀜' | '압축'

/**
 * 명패 대조표 줄 표시 — 사람 id 기준. 바뀜 판정(PrintView.changes.people: 마지막 출력 기록과 지금 대상 비교)에
 * 이름이 많이 눌린 사람(PrintView.squeezed_ids)의 '압축'을 더한다. 순번이 아니라 id라서 저장 안 한 대상 고침과 섞이지 않는다.
 * 판정의 '추가'(대상인데 출력 기록 없음)는 명패 화면에서 '누락'으로 부른다 — 검사 '명패 누락'·대조표 PDF '누락'과 같은 말.
 */
export function plateMarksById(
  people: Record<string, readonly string[]> | null | undefined,
  squeezedIds: readonly string[] | null | undefined,
): Map<string, PlateMark[]> {
  const out = new Map<string, PlateMark[]>()
  for (const [id, marks] of Object.entries(people ?? {})) {
    const list = marks
      .map((m) => (m === '추가' ? '누락' : m))
      .filter((m): m is PlateMark => m === '누락' || m === '빠짐' || m === '바뀜')
    if (list.length) out.set(id, [...list])
  }
  for (const id of squeezedIds ?? []) {
    const list = out.get(id) ?? []
    if (!list.includes('압축')) list.push('압축')
    out.set(id, list)
  }
  return out
}

/** [누락·바뀜 고르기]: 지금 대상(ids, 출력 순) 중 다시 뽑을 사람 — 누락·바뀜. 빠짐은 대상이 아니고 압축은 다시 뽑아도 같다. */
export function reprintPicks(targetIds: readonly string[], marks: Map<string, PlateMark[]>): string[] {
  return targetIds.filter((id) => (marks.get(id) ?? []).some((m) => m === '누락' || m === '바뀜'))
}

/**
 * 출력 파일 목록(이름순)에서 가장 최근 본 파일. 이름 끝 번호(_01, _02 …)와 날짜가 이름에 들어 있어
 * 같은 머리말끼리는 이름순 마지막이 최근이다. 맞는 파일이 없으면 null.
 */
export function latestFile(files: string[], pattern: RegExp): string | null {
  const hits = files.filter((f) => pattern.test(f)).sort()
  return hits.length ? hits[hits.length - 1] : null
}

/** 모듈별 '본 출력물' 이름 규칙(printing/service.py). */
export const MAIN_FILE_PATTERNS = {
  nameplate: /^명패_\d{4}-\d{2}-\d{2}_\d+\.pdf$/,
  nameplate_reprint: /^명패_재출력_.+\.pdf$/,
  signin_paper: /^서명부_.+\.pdf$/,
  seating: /^자리배치도_\d{4}-\d{2}-\d{2}_\d+\.pdf$/,
} as const

// ---- 자리배치 -------------------------------------------------------------------------

/** 자리배치 대상 — 백엔드 seating/suggest.eligible와 같다(불참 제외, 단상은 내빈·발표자·표지 '단상'만). */
export function seatingEligible<T extends Pick<Attendee, 'attendance' | 'category' | 'tags'>>(attendees: T[], kind: SeatingKind): T[] {
  const people = attendees.filter((a) => a.attendance !== '불참')
  if (kind !== 'stage') return people
  return people.filter((a) => a.category === '내빈' || a.category === '발표자' || a.tags.includes('단상'))
}

/** 아직 좌석이 없는 대상(명단 순). */
export function unassignedPeople<T extends Pick<Attendee, 'id' | 'attendance' | 'category' | 'tags'>>(
  attendees: T[],
  plan: Pick<SeatingPlan, 'kind' | 'assignments'>,
): T[] {
  const seated = new Set(Object.values(plan.assignments))
  return seatingEligible(attendees, plan.kind).filter((a) => !seated.has(a.id))
}

/** 사람 id → 좌석 id. */
export function seatOfPerson(plan: Pick<SeatingPlan, 'assignments'>): Map<string, string> {
  const out = new Map<string, string>()
  for (const [sid, aid] of Object.entries(plan.assignments)) if (!out.has(aid)) out.set(aid, sid)
  return out
}

function withSeats(plan: SeatingPlan, assignments: Record<string, string>, pin: Record<string, boolean>): SeatingPlan {
  const seats: Seat[] = plan.seats.map((s) => (s.id in pin ? { ...s, pinned: pin[s.id] } : s))
  return { ...plan, seats, assignments }
}

export type DragSource = { kind: 'seat'; seatId: string } | { kind: 'person'; attendeeId: string }

/**
 * 끌어 놓기(또는 고른 뒤 누르기) 한 번. 놓은 좌석은 고정(pinned)이 된다(3-3 '손으로 옮긴 좌석은 고정').
 * - 좌석 → 좌석: 놓은 자리에 사람이 있으면 서로 바꾸고 두 자리 모두 고정. 비어 있으면 옮기고 원래 자리는 비우며 고정을 푼다.
 * - 사람(미배정 목록) → 좌석: 그 사람이 다른 자리에 있었으면 그 자리는 비운다. 놓은 자리에 있던 사람은 미배정으로.
 * 같은 자리에 놓거나 없는 좌석이면 그대로 돌려준다.
 */
export function moveAssignment(plan: SeatingPlan, from: DragSource, toSeatId: string): SeatingPlan {
  if (!plan.seats.some((s) => s.id === toSeatId)) return plan
  const a = { ...plan.assignments }
  const pin: Record<string, boolean> = {}
  const occupant = a[toSeatId]
  if (from.kind === 'seat') {
    if (from.seatId === toSeatId) return plan
    const mover = a[from.seatId]
    if (!mover) return plan
    if (occupant) {
      a[from.seatId] = occupant
      pin[from.seatId] = true
    } else {
      delete a[from.seatId]
      pin[from.seatId] = false
    }
    a[toSeatId] = mover
    pin[toSeatId] = true
    return withSeats(plan, a, pin)
  }
  if (occupant === from.attendeeId) return plan
  for (const [sid, aid] of Object.entries(a)) {
    if (aid === from.attendeeId) {
      delete a[sid]
      pin[sid] = false
    }
  }
  a[toSeatId] = from.attendeeId
  pin[toSeatId] = true
  return withSeats(plan, a, pin)
}

/** 좌석을 비운다(사람은 미배정으로). 고정도 푼다. */
export function clearSeat(plan: SeatingPlan, seatId: string): SeatingPlan {
  if (!(seatId in plan.assignments)) return withSeats(plan, plan.assignments, { [seatId]: false })
  const a = { ...plan.assignments }
  delete a[seatId]
  return withSeats(plan, a, { [seatId]: false })
}

/** 좌석 고정 켜고 끄기. */
export function togglePin(plan: SeatingPlan, seatId: string): SeatingPlan {
  const s = plan.seats.find((x) => x.id === seatId)
  if (!s) return plan
  return withSeats(plan, plan.assignments, { [seatId]: !s.pinned })
}

/**
 * 새 배치 틀에 지금 배정을 옮긴다. 좌석 id가 '<테이블 id>-<순서>'로 고정이라 같은 id 좌석은 배정·고정이 그대로 간다.
 * 새 틀에 없는 좌석의 사람 수를 함께 돌려준다(그 사람은 미배정이 된다).
 */
export function carryAssignments(old: SeatingPlan, next: SeatingPlan): { plan: SeatingPlan; dropped: number } {
  const ids = new Set(next.seats.map((s) => s.id))
  const pinned = new Set(old.seats.filter((s) => s.pinned).map((s) => s.id))
  const assignments: Record<string, string> = {}
  let dropped = 0
  for (const [sid, aid] of Object.entries(old.assignments)) {
    if (ids.has(sid)) assignments[sid] = aid
    else dropped++
  }
  const seats = next.seats.map((s) => ({ ...s, pinned: s.id in assignments && pinned.has(s.id) }))
  return { plan: { ...next, revision: old.revision, confirmed_at: old.confirmed_at, seats, assignments }, dropped }
}

/** 원탁 반지름(seating/layouts.ring_radius). */
export function ringRadius(n: number): number {
  return Math.max(26, (n * 36) / (2 * Math.PI))
}

/** 좌석 칸 크기(svg._box_size와 같은 규칙: 같은 줄 이웃 간격에 맞춰 16~36mm, 높이 13mm). */
export function seatBox(seats: Pick<Seat, 'table_id' | 'x_mm' | 'y_mm'>[]): { w: number; h: number } {
  let best = 36
  const byTable = new Map<string, Pick<Seat, 'x_mm' | 'y_mm'>[]>()
  for (const s of seats) {
    const list = byTable.get(s.table_id) ?? []
    list.push(s)
    byTable.set(s.table_id, list)
  }
  for (const list of byTable.values()) {
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length; j++) {
        if (Math.abs(list[i].y_mm - list[j].y_mm) < 13) {
          best = Math.min(best, Math.hypot(list[i].x_mm - list[j].x_mm, list[i].y_mm - list[j].y_mm) * 0.92)
        }
      }
    }
  }
  return { w: Math.max(16, Math.min(36, best)), h: 13 }
}

/** 한 줄 테이블(단상·헤드테이블) 줄 이름이 들어갈 왼쪽 자리(svg.ROW_LABEL_MM). */
export const ROW_LABEL_MM = 24

/** 그림 범위(svg.view_box와 같은 규칙: A3 가로 420×297 캔버스, 넘치면 비율을 지키며 넓힌다.
 *  위로 나간 좌석도 담고, rowTables(한 줄 테이블 id)의 좌석은 왼쪽에 줄 이름 자리를 둔다). */
export function seatingViewBox(
  seats: (Pick<Seat, 'x_mm' | 'y_mm'> & { table_id?: string })[],
  bw: number,
  bh: number,
  rowTables: ReadonlySet<string> = new Set(),
): [number, number, number, number] {
  const W = 420
  const H = 297
  let x0 = 0
  let x1 = W
  let y0 = 0
  let y1 = H
  for (const s of seats) {
    const left = s.x_mm - bw / 2 - 4 - (s.table_id !== undefined && rowTables.has(s.table_id) ? ROW_LABEL_MM : 0)
    x0 = Math.min(x0, left)
    x1 = Math.max(x1, s.x_mm + bw / 2 + 4)
    y0 = Math.min(y0, s.y_mm - bh / 2 - 4)
    y1 = Math.max(y1, s.y_mm + bh / 2 + 12)
  }
  let w = x1 - x0
  let h = y1 - y0
  const ratio = W / H
  if (w / h < ratio) {
    const extra = h * ratio - w
    x0 -= extra / 2
    w = h * ratio
  } else {
    h = w / ratio
  }
  return [x0, y0, w, h]
}

/** 저장·확정 전 비교용: 배정과 고정이 같은가. */
export function samePlan(a: SeatingPlan | null, b: SeatingPlan | null): boolean {
  if (!a || !b) return a === b
  if (a.kind !== b.kind || a.paper !== b.paper || a.seats.length !== b.seats.length) return false
  const ka = Object.keys(a.assignments)
  if (ka.length !== Object.keys(b.assignments).length) return false
  if (ka.some((k) => a.assignments[k] !== b.assignments[k])) return false
  const tb = new Map(b.tables.map((t) => [t.id, t]))
  if (a.tables.length !== b.tables.length || a.tables.some((t) => tb.get(t.id)?.seats !== t.seats)) return false
  const pb = new Map(b.seats.map((s) => [s.id, s.pinned]))
  return a.seats.every((s) => pb.get(s.id) === s.pinned)
}

// ---- 주차 ----------------------------------------------------------------------------

const PLATE_CORE = /(?<![0-9])([0-9]{1,3})([가-힣])([0-9]{4})(?![0-9])/

/** 번호판 정규화(parking/records.normalize_plate와 같다): 전각 숫자는 NFKC로 바꾸고, 본체 'NN가NNNN'을 뽑고,
 *  없으면 공백·하이픈만 지운 값. */
export function normalizePlate(raw: string): string {
  const compact = (raw ?? '').normalize('NFKC').replace(/[\s-]/g, '')
  const m = PLATE_CORE.exec(compact)
  return m ? `${m[1]}${m[2]}${m[3]}` : compact
}

/** 정규화된 번호판 본체인가(privacy.patterns.plate_ok). */
export function plateOk(plate: string): boolean {
  return /^[0-9]{1,3}[가-힣][0-9]{4}$/.test(plate ?? '')
}

/** 같은 번호가 앞에 이미 있는 대상 id(실행에서 빠진다 — 엔진은 중복을 없애지 않음). */
export function duplicatePlateIds(targets: Pick<ParkingTarget, 'id' | 'plate' | 'excluded'>[]): Set<string> {
  const seen = new Set<string>()
  const dup = new Set<string>()
  for (const t of targets) {
    if (t.excluded) continue
    const key = normalizePlate(t.plate)
    if (!key) continue
    if (seen.has(key)) dup.add(t.id)
    else seen.add(key)
  }
  return dup
}

/**
 * 손으로 대상 하나 더하기. 정규화한 번호가 이미 있으면(제외 표시 포함) 넣지 않고 그 이유를 돌려준다.
 * 형식이 아니면 넣지 않는다(엔진은 숫자 뒤 4자리로 검색하므로 형식이 깨진 값은 엉뚱한 차를 찾는다).
 */
export function addManualTarget(
  targets: ParkingTarget[],
  raw: string,
  note: string,
  id: string,
  attendeeId: string | null = null,
): { targets: ParkingTarget[]; error: string | null } {
  const plate = normalizePlate(raw)
  if (!plate) return { targets, error: '차량번호를 적으세요.' }
  if (!plateOk(plate)) return { targets, error: '차량번호 형식이 아닙니다(예: 12가3456).' }
  if (targets.some((t) => normalizePlate(t.plate) === plate)) return { targets, error: '이미 대상에 있는 번호입니다.' }
  return { targets: [...targets, { id, plate, attendee_id: attendeeId, note: note.slice(0, 200), excluded: false }], error: null }
}

/** 현장 확인 목록 — 자동으로 다시 돌리지 않는 결과(여러 대 걸림·실패·진행 중 끊김, 3-4 4·5·6). */
export function siteCheckTargets<T extends Pick<ParkingTarget, 'id' | 'excluded'>>(
  targets: T[],
  lastStatus: Record<string, ParkingStatus>,
): T[] {
  return targets.filter((t) => !t.excluded && ['ambiguous', 'fail', 'check'].includes(lastStatus[t.id] ?? ''))
}

/**
 * 결과 상태별 대수. 결과가 없는 대상은 'pending'(미실행)으로 센다.
 * skip(같은 번호의 뒤 대상 등 실행에서 빠지는 것)은 세지 않는다 — [등록 실행] 단추의 대수가 실제와 맞게.
 */
export function statusCounts(
  targets: Pick<ParkingTarget, 'id' | 'excluded'>[],
  lastStatus: Record<string, ParkingStatus>,
  skip: Set<string> = new Set(),
): Record<ParkingStatus | 'pending', number> {
  const out: Record<ParkingStatus | 'pending', number> = { success: 0, notfound: 0, ambiguous: 0, fail: 0, check: 0, pending: 0 }
  for (const t of targets) {
    if (t.excluded || skip.has(t.id)) continue
    const s = lastStatus[t.id]
    out[s ?? 'pending']++
  }
  return out
}

/** 저장할 대상 목록이 저장본과 같은가(내용만 비교). */
export function sameTargets(a: ParkingTarget[], b: ParkingTarget[]): boolean {
  if (a.length !== b.length) return false
  return a.every((x, i) => {
    const y = b[i]
    return x.id === y.id && x.plate === y.plate && x.attendee_id === y.attendee_id && x.note === y.note && x.excluded === y.excluded
  })
}

// ---- 안내 ----------------------------------------------------------------------------

export type PhoneSeparator = 'newline' | 'comma'

/** 문자 받는 사람 목록(줄바꿈 또는 쉼표). */
export function joinPhones(phones: string[], sep: PhoneSeparator): string {
  return phones.filter(Boolean).join(sep === 'comma' ? ', ' : '\n')
}

/** 메일 주소 목록(세미콜론 — 숨은 참조 칸에 붙인다). */
export function joinEmails(emails: string[]): string {
  return emails.filter(Boolean).join('; ')
}

/** 표지 입력 칸 '오찬, 단상' → ['오찬', '단상'](빈 값·겹침 제거). */
export function parseTags(text: string): string[] {
  const out: string[] = []
  for (const t of text.split(/[,，\n]/)) {
    const v = t.trim()
    if (v && !out.includes(v)) out.push(v)
  }
  return out
}

/** 링크 입력 칸(한 줄에 '이름 | 주소') → (이름, 주소) 목록. 주소가 없는 줄은 버린다. */
export function parseLinks(text: string): Array<[string, string]> {
  const out: Array<[string, string]> = []
  for (const line of text.split('\n')) {
    const i = line.indexOf('|')
    const name = (i >= 0 ? line.slice(0, i) : '').trim()
    const url = (i >= 0 ? line.slice(i + 1) : line).trim()
    if (url) out.push([name || url, url])
  }
  return out
}

export function formatLinks(links: Array<[string, string]>): string {
  return links.map(([n, u]) => `${n} | ${u}`).join('\n')
}
