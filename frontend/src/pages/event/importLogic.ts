// 새 행사 '자료에서 가져오기'의 순수 계산(docs/event-import-design.md 1-3·5-4·6-1). node --test로 바로 시험한다
// (tests/eventimport.test.mjs). 화면 부품(ImportCard·ImportReview)은 이 파일의 결과를 그리기만 한다.
// 여기서는 타입만 가져온다(실행 중 다른 파일을 불러오지 않아야 node가 바로 읽는다).
import type {
  EventKind,
  ImportApply,
  ImportBudgetRow,
  ImportDecision,
  ImportField,
  ImportProgramRow,
  ImportResult,
  ImportSource,
  ImportValue,
  VenueKind,
} from '../../api'
import type { BudgetRow, Draft, ProgramRow } from './draftTypes'

// ---------------------------------------------------------------------------------------------
// 칸 대응표(5-4)

type DraftKey = keyof Draft

export interface FieldInfo {
  key: DraftKey
  id: string // 화면 칸 id(초점 옮기기)
  label: string // 화면 칸 이름
}

export const FIELD_INFO: Record<ImportField, FieldInfo> = {
  title: { key: 'title', id: 'f-title', label: '행사명' },
  kind: { key: 'kind', id: 'f-kind', label: '종류' },
  purpose: { key: 'purpose', id: 'f-purpose', label: '목적' },
  summary: { key: 'summary', id: 'f-summary', label: '개요' },
  date: { key: 'date', id: 'f-date', label: '날짜' },
  start_time: { key: 'startTime', id: 'f-start', label: '시작 시각' },
  end_date: { key: 'endDate', id: 'f-enddate', label: '종료 날짜' },
  end_time: { key: 'endTime', id: 'f-end', label: '종료 시각' },
  'venue.name': { key: 'venueName', id: 'f-venue', label: '장소' },
  'venue.kind': { key: 'venueKind', id: 'f-venuekind', label: '장소 종류' },
  'venue.map_url': { key: 'mapUrl', id: 'f-map', label: '지도 링크' },
  'audience.description': { key: 'audienceDesc', id: 'f-aud', label: '대상' },
  'audience.capacity': { key: 'capacity', id: 'f-cap', label: '인원' },
  'audience.external': { key: 'external', id: 'f-external', label: '학외 참석자 포함' },
  'organizer.department': { key: 'department', id: 'f-dept', label: '주관 부서' },
  'organizer.co_hosts': { key: 'coHosts', id: 'f-cohosts', label: '공동 주최' },
  notes: { key: 'notes', id: 'f-notes', label: '메모' },
  modules: { key: 'modules', id: 'f-modules', label: '만들 문서' },
  template_bundle: { key: 'templateBundle', id: 'f-bundle', label: '문서 서식' },
}

/** 확인 판에서 칸을 보이는 순서(대응표 순서). */
export const FIELD_ORDER = Object.keys(FIELD_INFO) as ImportField[]

/** 재원 칸(ImportField에는 없다). */
export const SOURCE_FIELD: FieldInfo = { key: 'budgetSource', id: 'f-source', label: '재원' }

/** 표 접이식의 초점 자리(요약 줄). */
export const PROGRAM_TARGET = 'f-program'
export const BUDGET_TARGET = 'f-budget'

/** 기본값(빈 새 행사)과 같으면 빈 칸으로 본다 — 종류 '세미나', 장소 종류 '강의실', 시작 14:00. */
export const DRAFT_DEFAULTS = { kind: '세미나', venueKind: '강의실', startTime: '14:00' } as const

/** 정해야 할 것·문제의 칸 id. 표면 그 접이식, 칸이 없으면 null. */
export function fieldIdOf(key: ImportDecision['key']): string | null {
  if (key === 'program') return PROGRAM_TARGET
  if (key === 'budget') return BUDGET_TARGET
  if (key === 'other') return null
  return FIELD_INFO[key]?.id ?? null
}

// ---------------------------------------------------------------------------------------------
// 값 바꾸기·비교

/** 가져온 값을 Draft 칸 값으로 바꾼다(문자열·목록·참거짓). */
export function draftValueOf(v: ImportValue): string | boolean | string[] {
  const x = v.value
  switch (v.field) {
    case 'audience.external':
      return typeof x === 'boolean' ? x : /^(true|예|네|있음|포함|y|yes)$/i.test(String(x).trim())
    case 'audience.capacity':
      return typeof x === 'number' ? String(Math.max(0, Math.floor(x))) : String(x).replace(/[^\d]/g, '')
    case 'organizer.co_hosts':
      return Array.isArray(x) ? x.map((s) => s.trim()).filter(Boolean).join(', ') : String(x).trim()
    case 'modules':
      return Array.isArray(x) ? x : String(x).split(',').map((s) => s.trim()).filter(Boolean)
    default:
      return Array.isArray(x) ? x.join(', ') : String(x)
  }
}

/**
 * 고르는 칸(종류·장소 종류)은 목록 안 값만 남긴다 — 서버도 거르지만, 목록 밖 값이 들어가면 고르기 칸이 엉뚱한 값을 보인다.
 * 목록은 부르는 쪽(api.ts의 EVENT_KINDS·VENUE_KINDS)이 넘긴다.
 */
export function keepKnownChoices(r: ImportResult, kinds: readonly string[], venueKinds: readonly string[]): ImportResult {
  const values = r.values.filter(
    (v) => (v.field !== 'kind' || kinds.includes(String(v.value))) && (v.field !== 'venue.kind' || venueKinds.includes(String(v.value))),
  )
  return values.length === r.values.length ? r : { ...r, values }
}

/** 이 칸이 비었거나 기본값인가(그러면 가져온 값을 넣어도 지울 것이 없다). */
export function isEmptyOrDefault(d: Draft, field: ImportField): boolean {
  const key = FIELD_INFO[field].key
  const cur = d[key]
  if (field === 'kind') return cur === DRAFT_DEFAULTS.kind
  if (field === 'venue.kind') return cur === DRAFT_DEFAULTS.venueKind
  if (field === 'start_time') return cur === '' || cur === DRAFT_DEFAULTS.startTime
  if (field === 'audience.external') return cur === false
  if (field === 'modules') return true // 합집합이라 지우는 것이 없다
  if (Array.isArray(cur)) return cur.length === 0
  return typeof cur === 'string' ? cur.trim() === '' : cur == null
}

/** 지금 칸 값과 가져온 값이 같은가. */
export function sameAsCurrent(d: Draft, v: ImportValue): boolean {
  const cur = d[FIELD_INFO[v.field].key]
  const nv = draftValueOf(v)
  if (v.field === 'modules') {
    const list = nv as string[]
    return list.every((m) => (cur as string[]).includes(m))
  }
  if (typeof nv === 'string' && typeof cur === 'string') return nv.trim() === cur.trim()
  return nv === cur
}

/** 넣으면 지금 있는 다른 값을 덮어쓰는가(확인 판의 '지금 값: … → 바꾸기'). */
export function willOverwrite(d: Draft, v: ImportValue): boolean {
  if (v.field === 'modules' || v.field === 'notes') return false // 합집합·덧붙이기 고를 수 있음
  return !isEmptyOrDefault(d, v.field) && !sameAsCurrent(d, v)
}

/** 확인 판에 보일 지금 값 글자. */
export function currentText(d: Draft, field: ImportField): string {
  const cur = d[FIELD_INFO[field].key]
  if (typeof cur === 'boolean') return cur ? '예' : '아니요'
  if (Array.isArray(cur)) return cur.join(', ')
  return String(cur ?? '')
}

// ---------------------------------------------------------------------------------------------
// 체크 기본값(1-3)

export type RowMode = 'append' | 'replace'

export interface ImportChecks {
  fields: Partial<Record<ImportField, boolean>>
  budgetSource: boolean
  program: boolean[]
  budget: boolean[]
  programMode: RowMode
  budgetMode: RowMode
  notesMode: RowMode // 메모에 값이 있으면 덧붙이기가 기본
  references: Record<string, boolean> // 자료 id → 참고 자료로 남기기
  scheduleMemos: boolean
  scheduleOffsets: boolean
  inputsModules: boolean
}

export function defaultChecks(r: ImportResult, d: Draft): ImportChecks {
  const fields: Partial<Record<ImportField, boolean>> = {}
  for (const v of r.values) {
    if (v.confidence === 'low') fields[v.field] = false
    else if (v.field === 'notes') fields[v.field] = true // 기존 메모가 있으면 덧붙이기(아래 notesMode)
    else fields[v.field] = isEmptyOrDefault(d, v.field) || sameAsCurrent(d, v)
  }
  const src = r.budget_source
  const references: Record<string, boolean> = {}
  for (const s of r.sources) references[s.id] = s.reusable && s.kind !== 'image' && s.status !== 'skipped' && s.status !== 'failed'
  return {
    fields,
    budgetSource:
      !!src && src.value.trim() !== '' && src.confidence !== 'low' && (d.budgetSource.trim() === '' || d.budgetSource.trim() === src.value.trim()),
    // 이미 표에 같은 행이 있으면(한 번 채운 뒤 [다시 보기]) 끈다 — 두 번 붙지 않게
    program: r.program.map((p) => !d.program.some((x) => x.title.trim() === p.title.trim() && x.start === p.start)),
    budget: r.budget.map(
      (b) => !d.budget.some((x) => x.name.trim() === b.name.trim() && x.unit_price === String(b.unit_price) && x.quantity === String(b.quantity)),
    ),
    programMode: d.program.length > 0 ? 'append' : 'replace',
    budgetMode: d.budget.length > 0 ? 'append' : 'replace',
    notesMode: d.notes.trim() ? 'append' : 'replace',
    references,
    scheduleMemos: (r.prior?.schedule_memos.length ?? 0) > 0,
    scheduleOffsets: false,
    inputsModules: (r.prior?.inputs_modules.length ?? 0) > 0,
  }
}

// ---------------------------------------------------------------------------------------------
// [채우기] — 체크한 값을 Draft에 넣는다

/** 칸 옆 '가져옴' 표시 하나. 지금 칸 값이 value(JSON)와 같을 때만 보인다(사람이 고치면 사라짐). */
export interface ImportMark {
  key: DraftKey
  id: string
  value: string // JSON.stringify(넣은 값)
  source: string // 출처 파일 이름(마우스를 올리면 보임)
}

export interface ApplyOutcome {
  draft: Draft
  marks: ImportMark[]
  filled: number // 채운 칸 수(표 행 포함 안 함)
  programRows: number
  budgetRows: number
}

export function sourceName(r: Pick<ImportResult, 'sources'>, sourceId: string | null | undefined): string {
  if (!sourceId) return ''
  return r.sources.find((s) => s.id === sourceId)?.name ?? ''
}

export function toProgramRow(p: ImportProgramRow): ProgramRow {
  return {
    start: p.start,
    end: p.end,
    title: p.title,
    owner: p.owner,
    section: p.section,
    note: p.note,
    affiliation: p.affiliation,
    topic: p.topic,
    base: {},
  }
}

export function toBudgetRow(b: ImportBudgetRow): BudgetRow {
  return {
    category: b.category,
    name: b.name,
    unit_price: String(b.unit_price),
    quantity: String(b.quantity),
    unit: b.unit,
    basis: b.basis,
    note: b.note,
    base: {},
  }
}

export function applyImport(d: Draft, r: ImportResult, c: ImportChecks): ApplyOutcome {
  const next: Draft = { ...d }
  const marks: ImportMark[] = []
  let filled = 0
  const mark = (key: DraftKey, id: string, src: string | null | undefined) =>
    marks.push({ key, id, value: JSON.stringify(next[key]), source: sourceName(r, src) })

  for (const v of r.values) {
    if (!c.fields[v.field]) continue
    const info = FIELD_INFO[v.field]
    const nv = draftValueOf(v)
    switch (v.field) {
      case 'modules': {
        const add = (nv as string[]).filter((m) => !next.modules.includes(m))
        if (add.length === 0) continue
        next.modules = [...next.modules, ...add]
        break
      }
      case 'notes': {
        const text = String(nv).trim()
        if (!text) continue
        next.notes = c.notesMode === 'append' && next.notes.trim() ? `${next.notes.replace(/\s+$/, '')}\n${text}` : text
        break
      }
      case 'kind':
        next.kind = nv as EventKind
        break
      case 'venue.kind':
        next.venueKind = nv as VenueKind
        break
      case 'audience.external':
        next.external = nv as boolean
        break
      default:
        ;(next as unknown as Record<string, unknown>)[info.key] = nv
    }
    filled += 1
    if (v.field !== 'modules') mark(info.key, info.id, v.source_id)
  }

  // 종료 날짜가 시작 날짜와 같으면 비운다(fromEvent 규칙과 같음)
  if (next.endDate && next.endDate === next.date) {
    next.endDate = ''
    const m = marks.find((x) => x.key === 'endDate')
    if (m) m.value = JSON.stringify('')
  }

  if (c.budgetSource && r.budget_source && r.budget_source.value.trim()) {
    next.budgetSource = r.budget_source.value.trim()
    filled += 1
    mark('budgetSource', SOURCE_FIELD.id, r.budget_source.source_id)
  }

  const prog = r.program.filter((_, i) => c.program[i]).map(toProgramRow)
  if (prog.length) {
    next.program = c.programMode === 'replace' ? prog : [...d.program, ...prog]
    mark('program', PROGRAM_TARGET, r.program.find((_, i) => c.program[i])?.source_id)
  }
  const bud = r.budget.filter((_, i) => c.budget[i]).map(toBudgetRow)
  if (bud.length) {
    next.budget = c.budgetMode === 'replace' ? bud : [...d.budget, ...bud]
    mark('budget', BUDGET_TARGET, r.budget.find((_, i) => c.budget[i])?.source_id)
  }
  return { draft: next, marks, filled, programRows: prog.length, budgetRows: bud.length }
}

/** 칸 id의 '가져옴' 표시(지금 값이 넣은 값과 같을 때만). 없으면 null. */
export function markFor(marks: ImportMark[], d: Draft, id: string): ImportMark | null {
  const m = marks.find((x) => x.id === id)
  if (!m) return null
  return JSON.stringify(d[m.key]) === m.value ? m : null
}

// ---------------------------------------------------------------------------------------------
// 정해야 할 것

/** [채우기] 뒤 첫 초점 칸: 지난 행사를 가져왔으면 언제나 날짜, 아니면 정해야 할 것 첫 항목의 칸. */
export function firstDecisionTarget(r: Pick<ImportResult, 'mode' | 'decisions'>): string | null {
  if (r.mode === 'prior_event') return FIELD_INFO.date.id
  for (const dec of r.decisions) {
    const id = fieldIdOf(dec.key)
    if (id) return id
  }
  return null
}

/** 아직 남은 정해야 할 것: 비었다는 것(missing·날짜)은 그 칸을 채우면 사라진다. 다름·확인 필요는 남긴다. */
export function openDecisions(decisions: ImportDecision[], d: Draft): ImportDecision[] {
  return decisions.filter((dec) => {
    if (dec.reason === 'conflict' || dec.reason === 'low_confidence') return true
    if (dec.key === 'program') return d.program.length === 0
    if (dec.key === 'budget') return d.budget.length === 0
    if (dec.key === 'other') return true
    return isEmptyOrDefault(d, dec.key) && !(dec.key === 'start_time' && d.startTime)
  })
}

// ---------------------------------------------------------------------------------------------
// [만들기]·[저장] 뒤 남길 것

/** 남길 것(참고 자료·지난 행사 업무 메모·문서별 입력)이 있으면 apply 본문, 없으면 null. */
export function importApplyBody(r: ImportResult, c: ImportChecks): ImportApply | null {
  const source_ids = r.sources.filter((s) => s.reusable && c.references[s.id]).map((s) => s.id)
  const memos = c.scheduleMemos && (r.prior?.schedule_memos.length ?? 0) > 0
  const offsets = memos && c.scheduleOffsets
  const inputs_modules = c.inputsModules ? [...(r.prior?.inputs_modules ?? [])] : []
  if (source_ids.length === 0 && !memos && inputs_modules.length === 0) return null
  return { import_id: r.import_id, source_ids, schedule_memos: memos, schedule_offsets: offsets, inputs_modules }
}

/** 확인 판 맨 위 한 줄: 읽은 파일·못 읽은 파일 수. */
export function sourceCounts(sources: ImportSource[]): { read: number; failed: number } {
  let read = 0
  let failed = 0
  for (const s of sources) {
    if (s.status === 'read' || s.status === 'partial') read += 1
    else failed += 1
  }
  return { read, failed }
}

// ---------------------------------------------------------------------------------------------
// 고른 파일 거르기(브라우저 몫 — 편의일 뿐, 서버가 다시 거른다)

export const MAX_FILES = 200
export const FILE_LIMIT = 30 * 1024 * 1024
export const ZIP_LIMIT = 50 * 1024 * 1024

const READABLE_EXT = /\.(hwp|hwpx|docx|xlsx|xls|pptx|pdf|jpe?g|png|webp|heic|txt|md|csv|zip)$/i
const IMAGE_EXT = /\.(jpe?g|png|webp|heic)$/i
const PRIVATE_DIRS = new Set(['private', 'receipts', 'exports', 'log', 'generations', '지운 행사'])

export interface PathItem {
  path: string // 상대 경로('2026 공유회/outputs/plan/inputs.json')
  size: number
}

export interface Dropped<T> {
  item: T
  reason: string
}

export interface Prefiltered<T> {
  keep: T[]
  dropped: Dropped<T>[]
  tooMany: boolean // 거른 뒤에도 200개 넘음
}

export const DROP_REASON = {
  private: '명단·영수증 같은 개인 자료 폴더라 가져오지 않습니다',
  hidden: '숨김 파일이라 가져오지 않습니다',
  big: '파일이 너무 큽니다(30MB 넘음)',
  bigZip: '압축 파일이 너무 큽니다(50MB 넘음)',
  format: '읽을 수 없는 형식입니다',
  prior: '지난 행사 폴더에서 쓰지 않는 파일입니다',
} as const

export function normPath(p: string): string {
  return p.replace(/\\/g, '/').replace(/^\/+/, '')
}

/** 지난 행사 폴더(그 안에 event.json이 있는 폴더, 깊이 2단계까지)의 경로들. 낱개로 고른 event.json은 폴더가 아니라 뺀다. */
export function priorRoots(paths: string[]): string[] {
  const roots = new Set<string>()
  for (const raw of paths) {
    const segs = normPath(raw).split('/')
    if (segs[segs.length - 1] !== 'event.json' || segs.length < 2 || segs.length > 3) continue
    roots.add(segs.slice(0, -1).join('/'))
  }
  return [...roots]
}

/** 지난 행사 폴더 안에서 서버가 쓰는 파일인가: event.json·schedule.json·outputs/<모듈>/inputs.json·document.md. */
function priorAllowed(rest: string[]): boolean {
  if (rest.length === 1) return rest[0] === 'event.json' || rest[0] === 'schedule.json'
  return rest.length === 3 && rest[0] === 'outputs' && (rest[2] === 'inputs.json' || rest[2] === 'document.md')
}

export function prefilterPaths<T extends PathItem>(items: T[]): Prefiltered<T> {
  const keep: T[] = []
  const dropped: Dropped<T>[] = []
  const roots = priorRoots(items.map((i) => i.path))
  for (const it of items) {
    const segs = normPath(it.path).split('/').filter(Boolean)
    const name = segs[segs.length - 1] ?? ''
    const drop = (reason: string) => dropped.push({ item: it, reason })
    if (segs.some((s) => s.startsWith('.') || s.startsWith('~$') || s === '__MACOSX') || /^(thumbs\.db|desktop\.ini)$/i.test(name)) {
      drop(DROP_REASON.hidden)
      continue
    }
    if (segs.slice(0, -1).some((s) => PRIVATE_DIRS.has(s))) {
      drop(DROP_REASON.private)
      continue
    }
    const root = roots
      .filter((r) => normPath(it.path).startsWith(`${r}/`))
      .sort((a, b) => b.length - a.length)[0]
    if (root !== undefined) {
      const rest = segs.slice(root.split('/').length)
      if (!priorAllowed(rest)) {
        drop(DROP_REASON.prior)
        continue
      }
    } else if (!READABLE_EXT.test(name)) {
      drop(DROP_REASON.format) // 지난 행사 폴더 밖의 json 등
      continue
    }
    if (/\.zip$/i.test(name) ? it.size > ZIP_LIMIT : it.size > FILE_LIMIT) {
      drop(/\.zip$/i.test(name) ? DROP_REASON.bigZip : DROP_REASON.big)
      continue
    }
    keep.push(it)
  }
  return { keep, dropped, tooMany: keep.length > MAX_FILES }
}

/** 고른 것 목록: 폴더는 맨 위 이름 하나로 묶고(파일 수), 낱개 파일은 한 줄씩. 넣은 순서를 지킨다. */
export interface PickGroup {
  name: string
  folder: boolean
  count: number
}

export function groupPicked(paths: string[]): PickGroup[] {
  const out: PickGroup[] = []
  const byName = new Map<string, PickGroup>()
  for (const raw of paths) {
    const segs = normPath(raw).split('/').filter(Boolean)
    const folder = segs.length > 1
    const name = segs[0] ?? raw
    const k = `${folder ? 'd' : 'f'}:${name}`
    const g = byName.get(k)
    if (g) g.count += 1
    else {
      const ng = { name, folder, count: 1 }
      byName.set(k, ng)
      out.push(ng)
    }
  }
  return out
}

/** 맨 위 이름이 name인 것만 뺀다(고른 것 목록의 [빼기]). */
export function removeGroup<T extends PathItem>(items: T[], g: Pick<PickGroup, 'name' | 'folder'>): T[] {
  return items.filter((it) => {
    const segs = normPath(it.path).split('/').filter(Boolean)
    return !(segs[0] === g.name && segs.length > 1 === g.folder)
  })
}

/** 같은 경로를 두 번 넣으면 나중 것으로 바꾼다. */
export function mergePicked<T extends PathItem>(cur: T[], add: T[]): T[] {
  const m = new Map<string, T>()
  for (const it of [...cur, ...add]) m.set(normPath(it.path), it)
  return [...m.values()]
}

/** 그림·PDF가 있으면 'AI 사용량을 씁니다' 안내를 붙인다(스캔인지는 읽어 봐야 안다). */
export function usesImages(paths: string[]): boolean {
  return paths.some((p) => IMAGE_EXT.test(p) || /\.pdf$/i.test(p))
}

export function isImagePath(p: string): boolean {
  return IMAGE_EXT.test(p)
}

/** 그림 파생본을 올릴 때 이름: 확장자를 .jpg로. */
export function jpgName(name: string): string {
  return /\.[^./]+$/.test(name) ? name.replace(/\.[^./]+$/, '.jpg') : `${name}.jpg`
}

// ---------------------------------------------------------------------------------------------
// 끌어다 놓은 폴더 훑기(webkitGetAsEntry)

export interface EntryLike {
  isFile: boolean
  isDirectory: boolean
  name: string
  fullPath: string
}

export interface FileEntryLike<F> extends EntryLike {
  file: (ok: (f: F) => void, fail?: (e: unknown) => void) => void
}

export interface DirEntryLike extends EntryLike {
  createReader: () => { readEntries: (ok: (es: EntryLike[]) => void, fail?: (e: unknown) => void) => void }
}

export interface Collected<F> {
  file: F
  path: string
}

/** 폴더 하나의 항목을 다 읽는다 — readEntries는 한 번에 일부(크롬 100개)만 주므로 빈 배열이 올 때까지 다시 부른다. */
export async function readDir(dir: DirEntryLike): Promise<EntryLike[]> {
  const reader = dir.createReader()
  const all: EntryLike[] = []
  for (;;) {
    const batch = await new Promise<EntryLike[]>((ok, fail) => reader.readEntries(ok, fail))
    if (batch.length === 0) return all
    all.push(...batch)
  }
}

/** 끌어다 놓은 항목들을 파일 목록(상대 경로 보존)으로 편다. limit을 넘으면 거기서 멈춘다(너무 큰 폴더). */
export async function readAllEntries<F>(entries: EntryLike[], limit = 5000): Promise<Collected<F>[]> {
  const out: Collected<F>[] = []
  const walk = async (e: EntryLike): Promise<void> => {
    if (out.length >= limit) return
    if (e.isFile) {
      try {
        const f = await new Promise<F>((ok, fail) => (e as FileEntryLike<F>).file(ok, fail))
        out.push({ file: f, path: normPath(e.fullPath || e.name) })
      } catch {
        // 읽지 못한 파일은 건너뛴다(권한 등)
      }
    } else if (e.isDirectory) {
      let kids: EntryLike[] = []
      try {
        kids = await readDir(e as DirEntryLike)
      } catch {
        return
      }
      for (const k of kids) await walk(k)
    }
  }
  for (const e of entries) await walk(e)
  return out
}
