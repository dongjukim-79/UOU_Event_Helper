import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  ApiError,
  api,
  errorMessage,
  eventOf,
  EVENT_KINDS,
  VENUE_KINDS,
  type BudgetItem,
  type BundleOptions,
  type BundleView,
  type Event,
  type EventInput,
  type EventKind,
  type ModuleView,
  type ProgramItem,
  type VenueKind,
  eventModules,
} from '../api'
import { Badge, ErrorBox } from '../components'
import { LeaveGuardDialog, useLeaveGuard } from '../hooks/useLeaveGuard'
import { groupModules } from './eventFormLogic'
import { datePart, formatDateKo, formatWon, timePart, toIsoKst } from '../format'

// 표 입력칸은 비워 둘 수 있게 문자열로 들고 있다가 저장할 때 숫자로 바꾼다.
// base는 불러온 원래 항목이다. 이 화면이 모르는 필드(더 새 앱이 넣은 필드 등)도 저장할 때 그대로 넘겨
// PUT으로 통째 덮어써도 사라지지 않게 한다(docs/stage2-design.md 7-1). 화면에 칸이 있는 필드는 칸 값이 이긴다.
interface ProgramRow {
  start: string
  end: string
  title: string
  owner: string
  section: string // 구획(1부/2부·휴식)
  note: string // 비고·큐(준비물·음향·화면)
  affiliation: string // 발표 행의 소속
  topic: string // 발표 행의 주제
  base: Partial<ProgramItem>
}
interface BudgetRow {
  category: string // 비목 — 있으면 예산표에 비목별 소계
  name: string
  unit_price: string
  quantity: string
  unit: string
  basis: string // 산출근거 보충
  note: string
  base: Partial<BudgetItem>
}

const EMPTY_PROGRAM_ROW: Omit<ProgramRow, 'start'> = {
  end: '',
  title: '',
  owner: '',
  section: '',
  note: '',
  affiliation: '',
  topic: '',
  base: {},
}

function programHasExtra(r: ProgramRow): boolean {
  return Boolean(r.section || r.note || r.affiliation || r.topic)
}
interface Draft {
  title: string
  kind: EventKind
  purpose: string
  summary: string
  date: string
  startTime: string
  endDate: string
  endTime: string
  venueName: string
  venueKind: VenueKind
  mapUrl: string
  audienceDesc: string
  capacity: string
  external: boolean
  department: string
  coHosts: string
  program: ProgramRow[]
  budgetSource: string
  budget: BudgetRow[]
  templateBundle: string
  modules: string[]
  notes: string
}

const EMPTY: Draft = {
  title: '',
  kind: '세미나',
  purpose: '',
  summary: '',
  date: '',
  startTime: '14:00',
  endDate: '',
  endTime: '',
  venueName: '',
  venueKind: '강의실',
  mapUrl: '',
  audienceDesc: '',
  capacity: '',
  external: false,
  department: '',
  coHosts: '',
  program: [],
  budgetSource: '',
  budget: [],
  templateBundle: '', // 비우면 서버가 설정의 기본 묶음(default_bundle)을 쓴다
  modules: ['schedule'],
  notes: '',
}

function fromEvent(ev: Event): Draft {
  const endDate = ev.ends_at ? datePart(ev.ends_at) : ''
  return {
    title: ev.title,
    kind: ev.kind,
    purpose: ev.purpose,
    summary: ev.summary,
    date: datePart(ev.starts_at),
    startTime: timePart(ev.starts_at),
    endDate: endDate && endDate !== datePart(ev.starts_at) ? endDate : '',
    endTime: ev.ends_at ? timePart(ev.ends_at) : '',
    venueName: ev.venue.name,
    venueKind: ev.venue.kind,
    mapUrl: ev.venue.map_url ?? '',
    audienceDesc: ev.audience.description,
    capacity: ev.audience.capacity == null ? '' : String(ev.audience.capacity),
    external: ev.audience.external,
    department: ev.organizer.department,
    coHosts: ev.organizer.co_hosts.join(', '),
    program: ev.program.map((p) => ({
      start: p.start,
      end: p.end ?? '',
      title: p.title,
      owner: p.owner,
      section: p.section ?? '',
      note: p.note ?? '',
      affiliation: p.affiliation ?? '',
      topic: p.topic ?? '',
      base: p,
    })),
    budgetSource: ev.budget.source,
    budget: ev.budget.items.map((b) => ({
      category: b.category ?? '',
      name: b.name,
      unit_price: String(b.unit_price),
      quantity: String(b.quantity),
      unit: b.unit,
      basis: b.basis ?? '',
      note: b.note,
      base: b,
    })),
    templateBundle: ev.template_bundle,
    modules: ev.modules,
    notes: ev.notes,
  }
}

/** 복제해 새 행사: 기본정보·프로그램·예산만 가져오고 날짜는 비운다(새 날짜를 꼭 고르게). 일정·문서는 가져오지 않는다. */
function copyDraft(ev: Event): Draft {
  const d = fromEvent(ev)
  return {
    ...d,
    date: '',
    endDate: '',
    program: d.program.map((r) => ({ ...r, base: {} })),
    budget: d.budget.map((r) => ({ ...r, base: {} })),
  }
}

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/

function toInt(s: string): number {
  const n = Number(s.replace(/,/g, ''))
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : 0
}

function rowAmount(r: BudgetRow): number {
  return toInt(r.unit_price) * toInt(r.quantity)
}

const norm = (s: string) => s.replace(/\s+/g, '')

/**
 * 단가 한도(묶음 options.unit_limits, 1인당 상한) 찾기 — 백엔드 checks/budget.py _limit_for와 같은 규칙.
 * 항목명·비목이 키와 같으면 먼저, 없으면 한쪽이 다른 쪽을 품을 때(두 글자 이상).
 */
function limitFor(name: string, category: string, limits: Record<string, number>): [string, number] | null {
  const nn = norm(name)
  const cn = norm(category)
  const entries = Object.entries(limits)
    .filter(([, v]) => v > 0)
    .map(([k, v]) => [k, norm(k), v] as const)
  for (const [k, kn, v] of entries) if (kn && (kn === nn || kn === cn)) return [k, v]
  for (const [k, kn, v] of entries) {
    if (kn.length < 2) continue
    for (const x of [nn, cn]) if (x.length >= 2 && (x.includes(kn) || kn.includes(x))) return [k, v]
  }
  return null
}

/** 입력 문제 하나 — field는 고칠 칸의 id(초점을 옮기고 칸 옆에 문구를 단다). */
export interface Problem {
  field: string
  msg: string
}

/** 입력 검사 후 저장 형태로 바꾼다. 문제가 있으면 한국어 메시지 목록(칸 id와 함께)을 돌려준다. */
function toInput(d: Draft): { input?: EventInput; problems: Problem[] } {
  const problems: Problem[] = []
  const add = (field: string, msg: string) => problems.push({ field, msg })
  if (!d.title.trim()) add('f-title', '행사명을 입력하세요.')
  if (!d.date) add('f-date', '행사 날짜를 고르세요.')
  if (!HHMM.test(d.startTime)) add('f-start', '시작 시각을 시:분(예: 14:00)으로 입력하세요.')
  if (d.endTime && !HHMM.test(d.endTime)) add('f-end', '종료 시각을 시:분(예: 17:00)으로 입력하세요.')
  const starts = toIsoKst(d.date, d.startTime)
  const ends = d.endTime ? toIsoKst(d.endDate || d.date, d.endTime) : null
  if (ends && d.date && (d.endDate || d.date) + d.endTime < d.date + d.startTime)
    add(d.endDate ? 'f-enddate' : 'f-end', '종료 시각이 시작 시각보다 빠릅니다.')

  const program = d.program
    .map((r, idx) => ({ ...r, idx }))
    .filter((r) => r.start || r.end || r.title || r.owner || programHasExtra(r))
    .map((r) => {
      if (!HHMM.test(r.start)) add(`p-${r.idx}-start`, `프로그램 ${r.idx + 1}행: 시작 시각을 시:분으로 입력하세요.`)
      if (r.end && !HHMM.test(r.end)) add(`p-${r.idx}-end`, `프로그램 ${r.idx + 1}행: 종료 시각을 시:분으로 입력하세요.`)
      if (!r.title.trim()) add(`p-${r.idx}-title`, `프로그램 ${r.idx + 1}행: 내용을 입력하세요.`)
      return {
        ...r.base,
        start: r.start,
        end: r.end || null,
        title: r.title.trim(),
        owner: r.owner.trim(),
        section: r.section.trim(),
        note: r.note.trim(),
        affiliation: r.affiliation.trim(),
        topic: r.topic.trim(),
      }
    })
  const items = d.budget
    .map((r, idx) => ({ ...r, idx }))
    .filter((r) => r.category || r.name || r.unit_price || r.quantity || r.unit || r.basis || r.note)
    .map((r) => {
      if (!r.name.trim()) add(`b-${r.idx}-name`, `예산 ${r.idx + 1}행: 항목명을 입력하세요.`)
      return {
        ...r.base,
        name: r.name.trim(),
        unit_price: toInt(r.unit_price),
        quantity: toInt(r.quantity),
        unit: r.unit.trim(),
        note: r.note.trim(),
        category: r.category.trim(),
        basis: r.basis.trim(),
      }
    })
  const capacity = d.capacity.trim() === '' ? null : toInt(d.capacity)

  if (problems.length) return { problems }
  return {
    problems,
    input: {
      title: d.title.trim(),
      kind: d.kind,
      purpose: d.purpose,
      summary: d.summary,
      starts_at: starts,
      ends_at: ends,
      venue: { name: d.venueName.trim(), kind: d.venueKind, map_url: d.mapUrl.trim() || null },
      audience: { description: d.audienceDesc, capacity, external: d.external },
      organizer: {
        department: d.department.trim(),
        co_hosts: d.coHosts
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      },
      program,
      budget: { source: d.budgetSource.trim(), items },
      ...(d.templateBundle ? { template_bundle: d.templateBundle } : {}),
      modules: d.modules,
      notes: d.notes,
    },
  }
}

export default function EventFormPage() {
  const { id } = useParams()
  const isEdit = Boolean(id)
  const [params] = useSearchParams()
  const copyFrom = isEdit ? null : params.get('from')
  const navigate = useNavigate()
  const [draft, setDraft] = useState<Draft>(EMPTY)
  // 불러온(또는 처음) 입력 — 지금 입력과 다르면 떠나기 전에 묻는다
  const [baseline, setBaseline] = useState<Draft>(EMPTY)
  const [copiedTitle, setCopiedTitle] = useState<string | null>(null)
  const [revision, setRevision] = useState<number | null>(null)
  const [loading, setLoading] = useState(isEdit)
  const [modules, setModules] = useState<ModuleView[]>([])
  const [error, setError] = useState<string | null>(null)
  const [problems, setProblems] = useState<Problem[]>([])
  const problemBox = useRef<HTMLDivElement>(null)
  const errorBox = useRef<HTMLDivElement>(null)
  const [conflict, setConflict] = useState(false)
  const [busy, setBusy] = useState(false)
  const [bundles, setBundles] = useState<BundleView[]>([])
  const [defaultBundle, setDefaultBundle] = useState<string>('')
  const [unitLimits, setUnitLimits] = useState<BundleOptions['unit_limits']>({})
  // 진행 순서의 구획·비고·소속·주제 칸(접이식). 값이 있는 행이 있으면 펼쳐 둔다.
  const [programExtra, setProgramExtra] = useState(false)

  const load = useCallback(async () => {
    if (!id && !copyFrom) {
      // 같은 화면을 다시 쓰는 경우(복제·기본정보 수정 화면에서 메뉴의 '새 행사'로 옴) 앞 행사의 입력이 남지 않게 비운다
      setDraft(EMPTY)
      setBaseline(EMPTY)
      setCopiedTitle(null)
      setRevision(null)
      setProblems([])
      setProgramExtra(false)
      return
    }
    setLoading(true)
    setCopiedTitle(null)
    setError(null)
    try {
      if (id) {
        const detail = await api.getEvent(id)
        const d = fromEvent(detail.event)
        setDraft(d)
        setBaseline(d)
        setProgramExtra(d.program.some(programHasExtra))
        setRevision(detail.event.revision)
        setConflict(false)
      } else if (copyFrom) {
        const detail = await api.getEvent(copyFrom)
        const d = copyDraft(detail.event)
        setDraft(d)
        setBaseline(d)
        setProgramExtra(d.program.some(programHasExtra))
        setCopiedTitle(detail.event.title)
      }
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setLoading(false)
    }
  }, [id, copyFrom])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    api
      .getModules()
      .then((ms) => setModules(eventModules(ms))) // 7단계: 앱 전역(scope 'app') 모듈은 행사 화면에서 뺀다
      .catch(() => setModules([]))
    api
      .listBundles()
      .then(setBundles)
      .catch(() => setBundles([]))
    api
      .getSettings()
      .then((v) => setDefaultBundle(v.settings.default_bundle ?? ''))
      .catch(() => setDefaultBundle(''))
  }, [])

  // 고른 양식 묶음(비우면 설정의 기본 묶음)의 단가 한도. 못 읽으면 한도 표시만 빠진다.
  const bundleId = draft.templateBundle || defaultBundle
  useEffect(() => {
    if (!bundleId) {
      setUnitLimits({})
      return
    }
    let alive = true
    api
      .getBundle(bundleId)
      .then((d) => alive && setUnitLimits(d.bundle.options.unit_limits ?? {}))
      .catch(() => alive && setUnitLimits({}))
    return () => {
      alive = false
    }
  }, [bundleId])

  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }))
  // 한 번 [만들기]·[저장]에 걸린 뒤에는 고치는 대로 다시 검사해, 고친 칸의 빨간 문구가 바로 사라지게 한다
  const hasProblems = problems.length > 0
  useEffect(() => {
    if (hasProblems) setProblems(toInput(draft).problems)
  }, [draft, hasProblems])
  const setProgram = (i: number, patch: Partial<ProgramRow>) =>
    setDraft((d) => ({ ...d, program: d.program.map((r, j) => (j === i ? { ...r, ...patch } : r)) }))
  const setBudget = (i: number, patch: Partial<BudgetRow>) =>
    setDraft((d) => ({ ...d, budget: d.budget.map((r, j) => (j === i ? { ...r, ...patch } : r)) }))

  const total = draft.budget.reduce((s, r) => s + rowAmount(r), 0)
  const overLimit = (r: BudgetRow): [string, number] | null => {
    const hit = limitFor(r.name, r.category, unitLimits)
    return hit && toInt(r.unit_price) > hit[1] ? hit : null
  }
  const overCount = draft.budget.filter((r) => overLimit(r)).length
  const knownBundle = bundles.some((b) => b.id === draft.templateBundle)
  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline)
  const guard = useLeaveGuard(dirty && !busy)
  const problemOf = (field: string) => problems.find((p) => p.field === field)?.msg
  // 칸 옆 문구와 aria 속성. 고치면(값이 바뀌면) 다음 [만들기]·[저장] 때 다시 검사한다
  const invalid = (field: string) => {
    const msg = problemOf(field)
    return msg ? { 'aria-invalid': true as const, 'aria-describedby': `${field}-err` } : {}
  }
  const fieldErr = (field: string) => {
    const msg = problemOf(field)
    return msg ? (
      <span id={`${field}-err`} className="small error-text field-err">
        {msg}
      </span>
    ) : null
  }
  const moduleGroups = groupModules(modules)

  /** 첫 문제 칸으로 화면을 옮기고 초점을 준다(접힌 칸이면 펼친다). 칸을 못 찾으면 오류 상자로. */
  const focusFirstProblem = (ps: Problem[]) => {
    requestAnimationFrame(() => {
      const el = ps.length ? document.getElementById(ps[0].field) : null
      if (el) {
        const det = el.closest('details')
        if (det && !det.open) det.open = true
        el.scrollIntoView({ block: 'center', behavior: 'smooth' })
        ;(el as HTMLElement).focus({ preventScroll: true })
      } else {
        problemBox.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
        problemBox.current?.focus({ preventScroll: true })
      }
    })
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    const { input, problems: ps } = toInput(draft)
    setProblems(ps)
    if (!input) {
      focusFirstProblem(ps)
      return
    }
    setBusy(true)
    try {
      if (isEdit && id) {
        const res = await api.updateEvent(id, input, revision ?? 0)
        setBaseline(draft)
        navigate(`/events/${encodeURIComponent(eventOf(res).id)}`)
      } else {
        const res = await api.createEvent(input)
        setBaseline(draft)
        navigate(`/events/${encodeURIComponent(eventOf(res).id)}`)
      }
    } catch (err) {
      // 409라도 'needs_update'(더 새 앱이 저장한 행사)는 저장 충돌이 아니다 — 서버 문구를 그대로 보여 준다.
      // 본문 없는 409는 errorFromBody가 'revision_conflict'로 바꾼다.
      if (err instanceof ApiError && err.code === 'revision_conflict') setConflict(true)
      else setError(errorMessage(err))
      requestAnimationFrame(() => errorBox.current?.scrollIntoView({ block: 'center', behavior: 'smooth' }))
    } finally {
      setBusy(false)
    }
  }

  const moduleCheck = (m: ModuleView, kind: 'open' | 'preview' | 'closed' = 'open') => {
    const checked = draft.modules.includes(m.id)
    // 공개 전 모듈은 새로 고를 수 없다(예전에 골라 둔 것은 풀 수 있게 둔다)
    const locked = kind === 'closed' && !checked
    return (
      <label key={m.id} className={`check${locked ? ' muted' : ''}`}>
        <input
          type="checkbox"
          checked={checked}
          disabled={locked}
          onChange={(e) => set({ modules: e.target.checked ? [...draft.modules, m.id] : draft.modules.filter((x) => x !== m.id) })}
        />
        {m.name}
        {kind === 'preview' && (
          <>
            {' '}
            <Badge tone="warn">미리 써 보기</Badge>
          </>
        )}
        {kind === 'closed' && <span className="small muted"> ({m.stage}단계 예정)</span>}
      </label>
    )
  }

  if (loading) return <p className="muted">불러오는 중…</p>

  return (
    <form className="page" onSubmit={(e) => void submit(e)} noValidate>
      <div className="page-head">
        <h1>{isEdit ? '기본정보 수정' : '새 행사 만들기'}</h1>
        {isEdit && id && (
          <Link to={`/events/${encodeURIComponent(id)}`} className="button secondary">
            행사 화면으로
          </Link>
        )}
      </div>

      {copiedTitle && (
        <div className="notice" role="status">
          <strong>'{copiedTitle}'의 기본정보·프로그램·예산을 복사했습니다.</strong>
          <p className="small">날짜는 비워 두었습니다 — 새 날짜를 고르고 행사명도 확인하세요. 일정표 상태와 문서는 복사하지 않습니다.</p>
        </div>
      )}
      <div ref={errorBox}>
      {conflict && (
        <div className="notice notice-error" role="alert">
          <strong>다른 곳에서 바뀌었습니다 — 다시 불러오기</strong>
          <p className="small">이 행사가 다른 창이나 다른 PC에서 먼저 저장됐습니다. 다시 불러오면 지금 입력한 내용은 사라지니, 필요하면 먼저 옮겨 적으세요.</p>
          <div className="notice-actions">
            <button type="button" onClick={() => void load()}>
              다시 불러오기
            </button>
          </div>
        </div>
      )}
      {error && <ErrorBox message={error} />}
      </div>
      {problems.length > 0 && (
        <div className="notice notice-error" role="alert" ref={problemBox} tabIndex={-1}>
          <strong>입력을 확인하세요.</strong>
          <ul>
            {problems.map((p) => (
              <li key={p.field + p.msg}>
                <a
                  href={`#${p.field}`}
                  onClick={(e) => {
                    e.preventDefault()
                    focusFirstProblem([p])
                  }}
                >
                  {p.msg}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}

      <section className="card">
        <h2>기본</h2>
        <div className="grid-2">
          <label htmlFor="f-title">
            행사명 (필수)
            <input id="f-title" value={draft.title} onChange={(e) => set({ title: e.target.value })} required {...invalid('f-title')} />
            {fieldErr('f-title')}
          </label>
          <label htmlFor="f-kind">
            종류
            <select id="f-kind" value={draft.kind} onChange={(e) => set({ kind: e.target.value as EventKind })}>
              {EVENT_KINDS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
        </div>
        <label htmlFor="f-purpose">
          목적
          <textarea id="f-purpose" rows={2} value={draft.purpose} onChange={(e) => set({ purpose: e.target.value })} />
        </label>
        <label htmlFor="f-summary">
          개요
          <textarea id="f-summary" rows={3} value={draft.summary} onChange={(e) => set({ summary: e.target.value })} />
        </label>
      </section>

      <section className="card">
        <h2>일시</h2>
        <div className="grid-3">
          <label htmlFor="f-date">
            날짜 (필수)
            <input id="f-date" type="date" value={draft.date} onChange={(e) => set({ date: e.target.value })} required {...invalid('f-date')} />
            {fieldErr('f-date')}
            <span className="hint" aria-live="polite">
              {draft.date ? formatDateKo(draft.date) : ' '}
            </span>
          </label>
          <label htmlFor="f-start">
            시작 시각 (필수)
            <input id="f-start" type="time" value={draft.startTime} onChange={(e) => set({ startTime: e.target.value })} required {...invalid('f-start')} />
            {fieldErr('f-start')}
          </label>
          <label htmlFor="f-end">
            종료 시각
            <input id="f-end" type="time" value={draft.endTime} onChange={(e) => set({ endTime: e.target.value })} {...invalid('f-end')} />
            {fieldErr('f-end')}
          </label>
        </div>
        <details>
          <summary>여러 날에 걸친 행사</summary>
          <label htmlFor="f-enddate">
            종료 날짜 (비우면 시작일과 같음)
            <input id="f-enddate" type="date" value={draft.endDate} onChange={(e) => set({ endDate: e.target.value })} {...invalid('f-enddate')} />
            {fieldErr('f-enddate')}
            <span className="hint">{draft.endDate ? formatDateKo(draft.endDate) : ' '}</span>
          </label>
        </details>
      </section>

      <section className="card">
        <h2>장소·대상·주관</h2>
        <div className="grid-3">
          <label htmlFor="f-venue">
            장소
            <input id="f-venue" value={draft.venueName} onChange={(e) => set({ venueName: e.target.value })} placeholder="예: ○○관 101호" />
          </label>
          <label htmlFor="f-venuekind">
            장소 종류
            <select id="f-venuekind" value={draft.venueKind} onChange={(e) => set({ venueKind: e.target.value as VenueKind })}>
              {VENUE_KINDS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
          <label htmlFor="f-map">
            지도 링크
            <input id="f-map" value={draft.mapUrl} onChange={(e) => set({ mapUrl: e.target.value })} inputMode="url" />
          </label>
        </div>
        <div className="grid-3">
          <label htmlFor="f-aud">
            대상
            <input id="f-aud" value={draft.audienceDesc} onChange={(e) => set({ audienceDesc: e.target.value })} placeholder="예: 교원·직원·대학원생" />
          </label>
          <label htmlFor="f-cap">
            인원(명)
            <input id="f-cap" type="number" min={0} value={draft.capacity} onChange={(e) => set({ capacity: e.target.value })} />
          </label>
          <label className="check check-inline">
            <input type="checkbox" checked={draft.external} onChange={(e) => set({ external: e.target.checked })} />
            학외 참석자 포함
          </label>
        </div>
        <div className="grid-2">
          <label htmlFor="f-dept">
            주관 부서
            <input id="f-dept" value={draft.department} onChange={(e) => set({ department: e.target.value })} />
          </label>
          <label htmlFor="f-cohosts">
            공동 주최 (쉼표로 구분)
            <input id="f-cohosts" value={draft.coHosts} onChange={(e) => set({ coHosts: e.target.value })} />
          </label>
        </div>
      </section>

      <section className="card">
        <h2>프로그램</h2>
        <label className="check">
          <input type="checkbox" checked={programExtra} onChange={(e) => setProgramExtra(e.target.checked)} />
          구획·비고·발표(소속·주제) 칸 보이기
        </label>
        {programExtra && (
          <p className="small muted">
            구획은 '1부'·'2부'·'휴식'처럼 진행표를 나누는 이름입니다. 비고에는 준비물·음향·화면 큐를 적습니다. 소속·주제는 발표 행에만 적으면
            계획서의 발표 세션 표에 들어갑니다.
          </p>
        )}
        {!programExtra && draft.program.some(programHasExtra) && (
          <p className="small muted">숨긴 칸(구획·비고·소속·주제)에 값이 있는 행이 있습니다. 저장해도 그대로 남습니다.</p>
        )}
        <div className="table-wrap">
          <table className="edit-table">
            <caption className="sr-only">프로그램 표</caption>
            <thead>
              <tr>
                {programExtra && <th scope="col">구획</th>}
                <th scope="col">시작</th>
                <th scope="col">종료</th>
                <th scope="col">내용</th>
                <th scope="col">담당</th>
                {programExtra && (
                  <>
                    <th scope="col">소속</th>
                    <th scope="col">주제</th>
                    <th scope="col">비고</th>
                  </>
                )}
                <th scope="col">
                  <span className="sr-only">행 빼기</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {draft.program.map((r, i) => (
                <tr key={i}>
                  {programExtra && (
                    <td data-label="구획">
                      <input
                        aria-label={`${i + 1}행 구획`}
                        className="short"
                        value={r.section}
                        onChange={(e) => setProgram(i, { section: e.target.value })}
                        placeholder="예: 1부"
                      />
                    </td>
                  )}
                  <td data-label="시작">
                    <input id={`p-${i}-start`} aria-label={`${i + 1}행 시작`} type="time" value={r.start} onChange={(e) => setProgram(i, { start: e.target.value })} {...invalid(`p-${i}-start`)} />
                    {fieldErr(`p-${i}-start`)}
                  </td>
                  <td data-label="종료">
                    <input id={`p-${i}-end`} aria-label={`${i + 1}행 종료`} type="time" value={r.end} onChange={(e) => setProgram(i, { end: e.target.value })} {...invalid(`p-${i}-end`)} />
                    {fieldErr(`p-${i}-end`)}
                  </td>
                  <td data-label="내용">
                    <input id={`p-${i}-title`} aria-label={`${i + 1}행 내용`} value={r.title} onChange={(e) => setProgram(i, { title: e.target.value })} {...invalid(`p-${i}-title`)} />
                    {fieldErr(`p-${i}-title`)}
                  </td>
                  <td data-label="담당">
                    <input aria-label={`${i + 1}행 담당`} value={r.owner} onChange={(e) => setProgram(i, { owner: e.target.value })} />
                  </td>
                  {programExtra && (
                    <>
                      <td data-label="소속">
                        <input aria-label={`${i + 1}행 발표자 소속`} value={r.affiliation} onChange={(e) => setProgram(i, { affiliation: e.target.value })} />
                      </td>
                      <td data-label="주제">
                        <input aria-label={`${i + 1}행 발표 주제`} value={r.topic} onChange={(e) => setProgram(i, { topic: e.target.value })} />
                      </td>
                      <td data-label="비고">
                        <input
                          aria-label={`${i + 1}행 비고`}
                          value={r.note}
                          onChange={(e) => setProgram(i, { note: e.target.value })}
                          placeholder="준비물·음향·화면"
                        />
                      </td>
                    </>
                  )}
                  <td className="row-remove">
                    <button
                      type="button"
                      className="secondary small-btn"
                      aria-label={`프로그램 ${i + 1}행(${r.title || '내용 없음'}) 빼기`}
                      onClick={() => set({ program: draft.program.filter((_, j) => j !== i) })}
                    >
                      빼기
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            const last = draft.program[draft.program.length - 1]
            // 구획은 앞 행을 이어받는다(같은 부의 행을 잇달아 넣는 경우가 많다)
            set({ program: [...draft.program, { ...EMPTY_PROGRAM_ROW, start: last?.end ?? '', section: last?.section ?? '' }] })
          }}
        >
          프로그램 행 추가
        </button>
      </section>

      <section className="card">
        <h2>예산</h2>
        <label htmlFor="f-source">
          재원
          <input id="f-source" value={draft.budgetSource} onChange={(e) => set({ budgetSource: e.target.value })} placeholder="예: ○○사업비" />
        </label>
        <p className="small muted">
          비목을 적으면 예산표에 비목별 소계가 들어갑니다. 산출근거는 단가×수량 말고 더 적을 것(예: 2회 × 30명)이 있을 때만 씁니다 — 금액은
          단가×수량으로만 계산합니다.
        </p>
        {overCount > 0 && (
          <p className="small warn-text" role="status">
            <Badge tone="warn">주의</Badge> 양식 묶음의 1인당 단가 한도를 넘는 행이 {overCount}개 있습니다. 저장은 됩니다.
          </p>
        )}
        <div className="table-wrap">
          <table className="edit-table">
            <caption className="sr-only">예산 항목 표</caption>
            <thead>
              <tr>
                <th scope="col">비목</th>
                <th scope="col">항목</th>
                <th scope="col">단가(원)</th>
                <th scope="col">수량</th>
                <th scope="col">단위</th>
                <th scope="col" className="num">
                  금액
                </th>
                <th scope="col">산출근거 보충</th>
                <th scope="col">비고</th>
                <th scope="col">
                  <span className="sr-only">행 빼기</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {draft.budget.map((r, i) => {
                const over = overLimit(r)
                return (
                  <tr key={i}>
                    <td data-label="비목">
                      <input
                        aria-label={`${i + 1}행 비목`}
                        className="short"
                        value={r.category}
                        onChange={(e) => setBudget(i, { category: e.target.value })}
                        placeholder="예: 회의비"
                      />
                    </td>
                    <td data-label="항목">
                      <input id={`b-${i}-name`} aria-label={`${i + 1}행 항목`} value={r.name} onChange={(e) => setBudget(i, { name: e.target.value })} {...invalid(`b-${i}-name`)} />
                      {fieldErr(`b-${i}-name`)}
                    </td>
                    <td data-label="단가(원)">
                      <input
                        aria-label={`${i + 1}행 단가`}
                        aria-invalid={over ? true : undefined}
                        aria-describedby={over ? `over-${i}` : undefined}
                        type="number"
                        min={0}
                        value={r.unit_price}
                        onChange={(e) => setBudget(i, { unit_price: e.target.value })}
                      />
                      {over && (
                        <span id={`over-${i}`} className="small warn-text">
                          {over[0]} 1인당 한도 {formatWon(over[1])}을 넘습니다
                        </span>
                      )}
                    </td>
                    <td data-label="수량">
                      <input aria-label={`${i + 1}행 수량`} type="number" min={0} value={r.quantity} onChange={(e) => setBudget(i, { quantity: e.target.value })} />
                    </td>
                    <td data-label="단위">
                      <input aria-label={`${i + 1}행 단위`} value={r.unit} onChange={(e) => setBudget(i, { unit: e.target.value })} className="short" />
                    </td>
                    <td className="num nowrap" data-label="금액">
                      {formatWon(rowAmount(r))}
                    </td>
                    <td data-label="산출근거 보충">
                      <input aria-label={`${i + 1}행 산출근거 보충`} value={r.basis} onChange={(e) => setBudget(i, { basis: e.target.value })} />
                    </td>
                    <td data-label="비고">
                      <input aria-label={`${i + 1}행 비고`} value={r.note} onChange={(e) => setBudget(i, { note: e.target.value })} />
                    </td>
                    <td className="row-remove">
                      <button
                        type="button"
                        className="secondary small-btn"
                        aria-label={`예산 ${i + 1}행(${r.name || '이름 없음'}) 빼기`}
                        onClick={() => set({ budget: draft.budget.filter((_, j) => j !== i) })}
                      >
                        빼기
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row" colSpan={5}>
                  합계
                </th>
                <td className="num nowrap" aria-live="polite">
                  <strong>{formatWon(total)}</strong>
                </td>
                <td colSpan={3} />
              </tr>
            </tfoot>
          </table>
        </div>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            const last = draft.budget[draft.budget.length - 1]
            set({
              budget: [
                ...draft.budget,
                { category: last?.category ?? '', name: '', unit_price: '', quantity: draft.capacity, unit: '', basis: '', note: '', base: {} },
              ],
            })
          }}
        >
          예산 행 추가
        </button>
      </section>

      <section className="card">
        <h2>모듈·메모</h2>
        {modules.length > 0 && (
          <fieldset>
            <legend>이 행사에서 쓸 모듈</legend>
            <p className="small muted">고른 모듈의 업무만 일정표에 들어가고, [6종 모두 만들기]도 고른 문서만 만듭니다.</p>
            <div className="check-list">
              {moduleGroups.open.map((m) => moduleCheck(m))}
            </div>
            {moduleGroups.preview.length > 0 && (
              <div className="module-group">
                <p className="small">
                  <Badge tone="warn">미리 써 보기</Badge> 설정에서 미리 열어 둔 모듈입니다. 완성 전이라 화면과 저장 방식이 바뀔 수 있으니, 실제 행사에
                  쓸 때는 결과를 꼭 확인하세요.
                </p>
                <div className="check-list">{moduleGroups.preview.map((m) => moduleCheck(m, 'preview'))}</div>
              </div>
            )}
            {moduleGroups.closed.length > 0 && (
              <details className="module-group">
                <summary>아직 공개 전인 모듈 ({moduleGroups.closed.length})</summary>
                <p className="small muted">
                  다음 단계에 열릴 기능이라 지금은 고를 수 없습니다. 미리 써 보려면 설정의 '미리 써 보기'에서 여세요.
                </p>
                <div className="check-list">{moduleGroups.closed.map((m) => moduleCheck(m, 'closed'))}</div>
              </details>
            )}
          </fieldset>
        )}
        <label htmlFor="f-bundle">
          양식 묶음
          <select id="f-bundle" value={draft.templateBundle} onChange={(e) => set({ templateBundle: e.target.value })}>
            {!isEdit && <option value="">설정의 기본 묶음{defaultBundle ? ` (${bundles.find((b) => b.id === defaultBundle)?.name ?? defaultBundle})` : ''}</option>}
            {draft.templateBundle && !knownBundle && (
              <option value={draft.templateBundle}>
                {bundles.length > 0 ? `${draft.templateBundle} (목록에 없는 묶음)` : draft.templateBundle}
              </option>
            )}
            {bundles.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
                {b.builtin ? ' (내장)' : ''}
              </option>
            ))}
          </select>
          <span className="hint">문서를 만들고 내보낼 때 쓰는 서식·지침·단가 한도 묶음입니다.</span>
        </label>
        <label htmlFor="f-notes">
          메모
          <textarea id="f-notes" rows={3} value={draft.notes} onChange={(e) => set({ notes: e.target.value })} />
        </label>
      </section>

      <div className="actions sticky-actions">
        <span className="muted small">
          {draft.date ? `${formatDateKo(draft.date)} ${draft.startTime}` : '날짜 미정'} · 예산 합계 {formatWon(total)}
          {dirty && ' · 저장 안 됨'}
        </span>
        {problems.length > 0 && (
          <button type="button" className="secondary small-btn" onClick={() => focusFirstProblem(problems)}>
            입력 확인 필요 {problems.length}건
          </button>
        )}
        {(error || conflict) && (
          <span className="small error-text" role="status">
            {conflict ? '다른 곳에서 먼저 저장됐습니다 — 위 안내를 보세요' : '저장하지 못했습니다 — 위 안내를 보세요'}
          </span>
        )}
        <button type="submit" disabled={busy}>
          {busy ? '저장 중…' : isEdit ? '저장' : '만들기'}
        </button>
      </div>
      <LeaveGuardDialog guard={guard} saveLabel={isEdit ? '저장' : '만들기'} what="입력한 내용" />
    </form>
  )
}
