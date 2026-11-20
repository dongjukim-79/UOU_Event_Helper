// 자리배치 화면 /events/:id/seating (stage3-design 7-3 5, 3-3) — 화면 갈래 B.
// 왼쪽: 배치 틀(단상·회의 원탁/사각/ㄷ자·연회 원탁 — 객석 격자는 질문 19대로 없음), 자동 배치 제안(모드), 저장·확정·출력.
// 가운데: 객석에서 본 배치도(화면이 그린 편집용 SVG) — 좌석·미배정 사람을 끌어 놓거나, 눌러 고른 뒤 놓을 좌석을 누른다.
//         옮긴 좌석은 고정(점선). 좁은 화면(860px 이하)은 보기 전용.
// 오른쪽: 검사(저장된 배치 기준)·출력 바뀜·좌석 확정 결과(바뀐 좌석 코드, 이름 없음).
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  downloadFile,
  errorMessage,
  isRosterConflict,
  printFileInlineUrl,
  printFileUrl,
  SEATING_KIND_LABELS,
  SEATING_KINDS,
  SEATING_SUGGEST_LABELS,
  type Attendee,
  type JobView,
  type SeatingKind,
  type SeatingPlan,
  type SeatingSuggestMode,
  type SeatingTemplateRequest,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import { useJob } from '../../hooks/useJob'
import {
  ConflictBox,
  FindingCounts,
  FindingsPanel,
  formatStamp,
  JobLine,
  LoadError,
  Stage3Columns,
  Stage3Page,
  useLoad,
} from './common'
import {
  carryAssignments,
  clearSeat,
  latestFile,
  MAIN_FILE_PATTERNS,
  moveAssignment,
  ringRadius,
  samePlan,
  seatBox,
  seatingViewBox,
  seatOfPerson,
  togglePin,
  unassignedPeople,
  type DragSource,
} from './screenLogicB'
import './screensB.css'

const KINDS = SEATING_KINDS.filter((k): k is Exclude<SeatingKind, 'theater'> => k !== 'theater')
const MODES: SeatingSuggestMode[] = ['keep_pinned', 'fill_empty', 'all']

function useNarrow(query = '(max-width: 860px)'): boolean {
  const [narrow, setNarrow] = useState(() => typeof window !== 'undefined' && window.matchMedia(query).matches)
  useEffect(() => {
    const mq = window.matchMedia(query)
    const h = () => setNarrow(mq.matches)
    mq.addEventListener('change', h)
    return () => mq.removeEventListener('change', h)
  }, [query])
  return narrow
}

export default function SeatingPage() {
  const id = useParamsId()
  return <SeatingScreen key={id} eventId={id} />
}

// 행사 id가 바뀌면 key로 화면을 새로 만든다
function useParamsId(): string {
  return useParams().id ?? ''
}

function SeatingScreen({ eventId }: { eventId: string }) {
  const planLoad = useLoad(() => api.getSeating(eventId), [eventId])
  const roster = useLoad(() => api.getRoster(eventId), [eventId])
  const findings = useLoad(() => api.getSeatingFindings(eventId), [eventId])
  const printView = useLoad(() => api.getPrint(eventId, 'seating'), [eventId])
  const narrow = useNarrow()

  const saved = planLoad.data
  const [work, setWork] = useState<SeatingPlan | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [changed, setChanged] = useState<string[] | null>(null)
  const [mode, setMode] = useState<SeatingSuggestMode>('keep_pinned')
  const [tpl, setTpl] = useState<Required<SeatingTemplateRequest>>({
    kind: 'stage', paper: 'A3', rows: 1, per_row: 7, seats: 8, tables: 6, per_table: 8, head_seats: 7,
  })
  const [shownFile, setShownFile] = useState<string | null>(null)

  useEffect(() => {
    if (saved) {
      setWork((w) => (w && w.revision === saved.revision && !samePlan(w, saved) ? w : saved))
      if (saved.seats.length) setTpl((t) => ({ ...t, kind: saved.kind === 'theater' ? 'stage' : saved.kind, paper: saved.paper }))
    }
  }, [saved])

  const dirty = !!work && !!saved && !samePlan(work, saved)

  // 저장하지 않은 배치가 있으면 창을 닫을 때 묻는다
  useEffect(() => {
    if (!dirty) return
    const h = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [dirty])

  // 출력 작업
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)
  useEffect(() => {
    const rj = printView.data?.running_job
    if (rj && !jobId) {
      setJobInitial(rj)
      setJobId(rj.id)
    }
  }, [printView.data, jobId])
  const { job, active: printing, error: pollError } = useJob(jobId, jobInitial, {
    onFinish: (j) => {
      void printView.reload().then((v) => {
        if (j.state === 'done' && v) setShownFile(latestFile(v.files, MAIN_FILE_PATTERNS.seating))
      })
    },
  })

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      await fn()
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else if (e instanceof ApiError && e.code === 'job') setErr('출력이 이미 진행 중입니다. 끝난 뒤 다시 누르세요.')
      else setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const reloadAll = async () => {
    setConflict(false)
    const p = await planLoad.reload()
    if (p) setWork(p)
    await Promise.all([roster.reload(), findings.reload(), printView.reload()])
  }

  const save = async (): Promise<SeatingPlan | null> => {
    if (!work) return null
    const v = await api.saveSeating(eventId, work)
    planLoad.setData(v)
    setWork(v)
    void findings.reload()
    void printView.reload()
    return v
  }

  const applyTemplate = () =>
    run(async () => {
      if (!work) return
      const next = await api.seatingTemplate(eventId, tpl)
      const { plan, dropped } = carryAssignments(work, next)
      if (dropped > 0 && !window.confirm(`새 틀에 없는 좌석에 앉은 ${dropped}명은 미배정이 됩니다. 바꿀까요?`)) return
      setWork(plan)
      setMsg('배치 틀을 바꿨습니다. [배치 저장]을 눌러야 남습니다.')
    })

  const suggest = () =>
    run(async () => {
      if (!work || !saved) return
      if (!work.seats.length) {
        setErr('배치 틀을 먼저 만드세요.')
        return
      }
      // 제안은 저장된 배치를 바탕으로 한다 — 고친 것이 있으면 먼저 저장
      if (dirty) {
        if (!window.confirm('고친 배치를 먼저 저장한 뒤 제안을 받습니다. 계속할까요?')) return
        await save()
      }
      if (mode === 'all' && !window.confirm('고정한 좌석까지 모두 풀고 다시 제안합니다. 계속할까요?')) return
      const p = await api.suggestSeating(eventId, mode)
      setWork(p)
      setMsg('제안을 받았습니다. 끌어서 고친 뒤 [배치 저장]을 누르세요.')
    })

  const doSave = () =>
    run(async () => {
      await save()
      setMsg('배치를 저장했습니다.')
    })

  const confirmSeats = () =>
    run(async () => {
      if (!saved || !roster.data) return
      const again = !!saved.confirmed_at
      if (!window.confirm(again ? '좌석을 다시 확정합니다. 명단의 좌석 칸이 이 배치로 바뀝니다.' : '이 배치를 명단의 좌석으로 확정합니다.')) return
      const r = await api.confirmSeating(eventId, { base_revision: saved.revision, roster_revision: roster.data.revision })
      roster.setData(r.roster)
      setChanged(r.changed_seats)
      const p = await planLoad.reload()
      if (p) setWork(p)
      void findings.reload()
      setMsg(again ? '다시 확정했습니다.' : '좌석을 확정했습니다. 안내 문자의 좌석 칸과 명패 순서가 이 좌석을 씁니다.')
    })

  const print = () =>
    run(async () => {
      if (dirty) {
        setErr('고친 배치를 먼저 저장하세요.')
        return
      }
      const j = await api.startSeatingPrint(eventId)
      setJobInitial(j)
      setJobId(j.id)
    })

  const people = useMemo(() => new Map((roster.data?.attendees ?? []).map((a) => [a.id, a])), [roster.data])
  const unassigned = useMemo(() => (work && roster.data ? unassignedPeople(roster.data.attendees, work) : []), [work, roster.data])
  const assignedCount = work ? Object.keys(work.assignments).length : 0
  const pv = printView.data
  const files = pv?.files ?? []
  const pdfs = files.filter((f) => f.endsWith('.pdf'))
  const shown = shownFile && files.includes(shownFile) ? shownFile : latestFile(files, MAIN_FILE_PATTERNS.seating)
  const loadErr = planLoad.error ?? roster.error

  const left = (
    <>
      <section className="card" aria-labelledby="st-tpl-h">
        <h2 id="st-tpl-h">배치 틀</h2>
        <label>
          모양
          <select value={tpl.kind} onChange={(e) => setTpl({ ...tpl, kind: e.target.value as SeatingKind })} disabled={narrow}>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {SEATING_KIND_LABELS[k]}
              </option>
            ))}
          </select>
        </label>
        {tpl.kind === 'stage' && (
          <div className="grid-2">
            <NumField label="줄 수" value={tpl.rows} min={1} max={2} onChange={(v) => setTpl({ ...tpl, rows: v })} />
            <NumField label="한 줄 좌석" value={tpl.per_row} min={1} max={30} onChange={(v) => setTpl({ ...tpl, per_row: v })} />
          </div>
        )}
        {(tpl.kind === 'meeting_round' || tpl.kind === 'meeting_rect' || tpl.kind === 'meeting_u') && (
          <NumField label="좌석 수" value={tpl.seats} min={2} max={40} onChange={(v) => setTpl({ ...tpl, seats: v })} />
        )}
        {tpl.kind === 'banquet' && (
          <>
            <div className="grid-2">
              <NumField label="원탁 수" value={tpl.tables} min={1} max={30} onChange={(v) => setTpl({ ...tpl, tables: v })} />
              <NumField label="원탁당 좌석" value={tpl.per_table} min={2} max={14} onChange={(v) => setTpl({ ...tpl, per_table: v })} />
            </div>
            <NumField label="헤드테이블 좌석(0 = 없음)" value={tpl.head_seats} min={0} max={20} onChange={(v) => setTpl({ ...tpl, head_seats: v })} />
          </>
        )}
        <label>
          종이
          <select value={tpl.paper} onChange={(e) => setTpl({ ...tpl, paper: e.target.value as 'A3' | 'A4' })}>
            <option value="A3">A3 가로</option>
            <option value="A4">A4 가로</option>
          </select>
        </label>
        <button type="button" className="secondary" disabled={busy || narrow || !work} onClick={() => void applyTemplate()}>
          {work?.seats.length ? '틀 바꾸기' : '틀 만들기'}
        </button>
        <p className="small muted">좌석 수가 같은 테이블은 배정이 그대로 남습니다.</p>
      </section>
      <section className="card" aria-labelledby="st-sg-h">
        <h2 id="st-sg-h">자동 배치 제안</h2>
        <p className="small muted">명단의 의전 순서(없으면 가나다)로 채웁니다. 서열은 앱이 정하지 않습니다.</p>
        {MODES.map((m) => (
          <label key={m} className="check">
            <input type="radio" name="sg-mode" checked={mode === m} onChange={() => setMode(m)} />
            {SEATING_SUGGEST_LABELS[m]}
          </label>
        ))}
        <button type="button" className="secondary" disabled={busy || narrow || !work?.seats.length} onClick={() => void suggest()}>
          제안 받기
        </button>
      </section>
      <section className="card" aria-labelledby="st-act-h">
        <h2 id="st-act-h">저장·확정·출력</h2>
        <div className="b-strip">
          <button type="button" disabled={busy || !dirty} onClick={() => void doSave()}>
            배치 저장
          </button>
          {dirty && <span className="small warn-text">저장하지 않은 배치</span>}
        </div>
        <hr className="b-rule" />
        <p className="small muted">
          확정하면 배정이 명단의 좌석 칸에 들어갑니다.{' '}
          {saved?.confirmed_at ? `마지막 확정 ${formatStamp(saved.confirmed_at)}.` : '아직 확정하지 않았습니다.'}
        </p>
        <button type="button" className="secondary" disabled={busy || dirty || !saved?.seats.length || !roster.data} onClick={() => void confirmSeats()}>
          {saved?.confirmed_at ? '좌석 다시 확정' : '좌석 확정'}
        </button>
        <hr className="b-rule" />
        <button type="button" className="secondary" disabled={busy || printing || dirty || !saved?.seats.length} onClick={() => void print()}>
          배치도·좌석표 PDF 출력
        </button>
        <JobLine job={job} error={pollError} />
      </section>
    </>
  )

  const right = (
    <>
      {findings.data && <FindingsPanel findings={findings.data} title="검사(저장된 배치)" headingId="st-f-h" />}
      {changed && (
        <section className="card" aria-labelledby="st-ch-h">
          <h2 id="st-ch-h">이번 확정에서 바뀐 좌석</h2>
          {changed.length === 0 ? (
            <p className="small muted">이전 확정과 같습니다.</p>
          ) : (
            <>
              <p className="small">{changed.length}석: {changed.join(', ')}</p>
              <p className="small muted">좌석이 바뀐 사람에게는 안내 화면의 '좌석이 바뀐 사람' 거르개로 다시 알릴 수 있습니다.</p>
            </>
          )}
        </section>
      )}
    </>
  )

  return (
    <Stage3Page
      eventId={eventId}
      title="자리배치"
      badges={
        work && (
          <>
            {findings.data && <FindingCounts findings={findings.data} />}
            <Badge tone="plain">
              배정 {assignedCount}/{work.seats.length}석
            </Badge>
            {saved?.confirmed_at ? <Badge tone="ok">확정 {formatStamp(saved.confirmed_at)}</Badge> : <Badge tone="plain">확정 전</Badge>}
            {dirty && <Badge tone="warn">저장 안 함</Badge>}
          </>
        )
      }
    >
      {loadErr != null && <LoadError error={loadErr} onRetry={() => void reloadAll()} what="자리배치" />}
      {conflict && <ConflictBox what="자리배치나 명단" onReload={() => void reloadAll()} />}
      <ChangeBand
        changes={pv?.changes}
        busy={busy || printing}
        blocked={{ reprint: dirty ? '고친 배치를 먼저 저장하세요' : null }}
        actions={{ reprint: () => void print() }}
      />
      {err && <p className="error-text">{err}</p>}
      {msg && <p className="small muted" role="status">{msg}</p>}
      {loadErr == null && (
        <Stage3Columns left={left} right={right}>
          {narrow && <InfoBox>좁은 화면에서는 배치도를 보기만 합니다. 끌어 놓기는 넓은 화면에서 하세요.</InfoBox>}
          {work && (
            <SeatEditor
              plan={work}
              people={people}
              unassigned={unassigned}
              readonly={narrow || busy}
              onChange={setWork}
            />
          )}
          {pdfs.length > 0 && (
            <section className="card" aria-labelledby="st-pdf-h">
              <div className="b-head-row">
                <h2 id="st-pdf-h">출력한 파일</h2>
                <select aria-label="파일" value={shown ?? ''} onChange={(e) => setShownFile(e.target.value)}>
                  {pdfs.map((f) => (
                    <option key={f} value={f}>
                      {f}
                    </option>
                  ))}
                </select>
              </div>
              {pv?.last_export && <p className="small muted">마지막 출력 {formatStamp(pv.last_export)}. 공개용 배치도는 이름 없이 좌석 코드만 있습니다.</p>}
              {shown && (
                <>
                  <iframe className="b-pdf" title={`${shown} 미리보기`} src={printFileInlineUrl(eventId, 'seating', shown)} />
                  <div className="row-gap wrap b-gap-top">
                    <button
                      type="button"
                      className="secondary small-btn"
                      onClick={() => void downloadFile(printFileUrl(eventId, 'seating', shown), shown).catch((e) => setErr(errorMessage(e)))}
                    >
                      PDF 내려받기
                    </button>
                  </div>
                </>
              )}
            </section>
          )}
        </Stage3Columns>
      )}
    </Stage3Page>
  )
}

function NumField({ label, value, min, max, onChange }: { label: string; value: number; min: number; max: number; onChange: (v: number) => void }) {
  return (
    <label>
      {label}
      <input
        type="number"
        min={min}
        max={max}
        value={value}
        onChange={(e) => {
          const n = Math.round(Number(e.target.value))
          if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, n)))
        }}
      />
    </label>
  )
}

// ---- 편집용 배치도 ----------------------------------------------------------------------

function shortLabel(a: Attendee | undefined): string {
  if (!a) return ''
  return a.position ? `${a.name} ${a.position}` : a.name
}

/**
 * 객석에서 본 배치도(위가 무대). 끌어 놓기는 포인터 이벤트로 한다 — 놓은 곳은 elementFromPoint로 찾는다
 * (SVG 요소는 HTML 끌어 놓기를 받지 않는다). 키보드·터치는 '눌러 고르고 → 놓을 좌석 누르기'로 같은 일을 한다.
 */
function SeatEditor({
  plan,
  people,
  unassigned,
  readonly,
  onChange,
}: {
  plan: SeatingPlan
  people: Map<string, Attendee>
  unassigned: Attendee[]
  readonly: boolean
  onChange: (p: SeatingPlan) => void
}) {
  const [picked, setPicked] = useState<DragSource | null>(null)
  const [focusSeat, setFocusSeat] = useState<string | null>(null)
  const [ghost, setGhost] = useState<{ x: number; y: number; label: string } | null>(null)
  const drag = useRef<{ src: DragSource; x0: number; y0: number; moved: boolean; label: string } | null>(null)
  const planRef = useRef(plan)
  planRef.current = plan

  const box = useMemo(() => seatBox(plan.seats), [plan.seats])
  const [vx, vy, vw, vh] = useMemo(
    () => seatingViewBox(plan.seats, box.w, box.h, new Set(plan.tables.filter((t) => t.shape === 'row').map((t) => t.id))),
    [plan.seats, plan.tables, box],
  )
  const personSeat = useMemo(() => seatOfPerson(plan), [plan])

  const drop = useCallback(
    (src: DragSource, target: { seat?: string; unassign?: boolean }) => {
      const p = planRef.current
      if (target.seat) {
        onChange(moveAssignment(p, src, target.seat))
        setFocusSeat(target.seat)
      } else if (target.unassign) {
        const sid = src.kind === 'seat' ? src.seatId : personSeat.get(src.attendeeId)
        if (sid) onChange(clearSeat(p, sid))
      }
      setPicked(null)
    },
    [onChange, personSeat],
  )

  const clickSeat = (seatId: string) => {
    if (readonly) {
      setFocusSeat(seatId)
      return
    }
    if (picked) {
      drop(picked, { seat: seatId })
      return
    }
    setFocusSeat(seatId)
    if (planRef.current.assignments[seatId]) setPicked({ kind: 'seat', seatId })
  }

  const clickPerson = (aid: string) => {
    if (readonly) return
    if (picked?.kind === 'person' && picked.attendeeId === aid) setPicked(null)
    else setPicked({ kind: 'person', attendeeId: aid })
  }

  const startDrag = (e: ReactPointerEvent, src: DragSource, label: string, onClick: () => void) => {
    if (readonly || e.button !== 0) return
    e.preventDefault()
    drag.current = { src, x0: e.clientX, y0: e.clientY, moved: false, label }
    const move = (ev: PointerEvent) => {
      const d = drag.current
      if (!d) return
      if (!d.moved && Math.hypot(ev.clientX - d.x0, ev.clientY - d.y0) > 5) d.moved = true
      if (d.moved) setGhost({ x: ev.clientX, y: ev.clientY, label: d.label })
    }
    const up = (ev: PointerEvent) => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', up)
      const d = drag.current
      drag.current = null
      setGhost(null)
      if (!d) return
      if (!d.moved) {
        onClick()
        return
      }
      const el = document.elementFromPoint(ev.clientX, ev.clientY)
      const seatEl = el?.closest('[data-seat]')
      if (seatEl) drop(d.src, { seat: seatEl.getAttribute('data-seat') ?? undefined })
      else if (el?.closest('[data-drop="unassigned"]')) drop(d.src, { unassign: true })
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', up)
  }

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPicked(null)
    }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [])

  if (!plan.seats.length) {
    return (
      <section className="card">
        <h2>배치도</h2>
        <p className="muted small">배치 틀이 없습니다. 왼쪽에서 모양을 고르고 [틀 만들기]를 누르세요.</p>
      </section>
    )
  }

  const fs = plan.seats.find((s) => s.id === focusSeat) ?? null
  const fsPerson = fs ? people.get(plan.assignments[fs.id] ?? '') : undefined
  const pickedLabel =
    picked?.kind === 'person'
      ? shortLabel(people.get(picked.attendeeId))
      : picked?.kind === 'seat'
        ? `${plan.seats.find((s) => s.id === picked.seatId)?.code ?? ''} ${shortLabel(people.get(plan.assignments[picked.seatId] ?? ''))}`
        : ''

  return (
    <section className="card" aria-labelledby="st-ed-h">
      <div className="b-head-row">
        <h2 id="st-ed-h">배치도</h2>
        <span className="small muted">객석에서 본 그림(위가 무대) · 점선 = 고정</span>
      </div>
      {!readonly && (
        <p className="small muted">
          좌석이나 미배정 사람을 끌어 놓으세요. 또는 눌러 고른 뒤 놓을 좌석을 누르세요(Esc로 취소). 사람 있는 좌석에 놓으면 서로 바뀝니다.
        </p>
      )}
      {picked && (
        <p className="small" role="status">
          <Badge tone="info">고름</Badge> {pickedLabel} — 놓을 좌석을 누르세요.{' '}
          <button type="button" className="secondary small-btn" onClick={() => setPicked(null)}>
            고르기 취소
          </button>
        </p>
      )}
      <div className="b-seat-wrap">
        <svg
          className={`b-seat-svg${readonly ? ' readonly' : ''}`}
          viewBox={`${vx} ${vy} ${vw} ${vh}`}
          role="group"
          aria-label="좌석 배치도"
        >
          <rect x={60} y={6} width={300} height={14} fill="#e6e6e6" stroke="#333" strokeWidth={0.3} />
          <text x={210} y={15.6} fontSize={6} textAnchor="middle" fontWeight={700} letterSpacing={3}>
            무 대
          </text>
          {plan.tables.map((t) => {
            if (t.shape === 'round') {
              return (
                <g key={t.id}>
                  <circle cx={t.x_mm} cy={t.y_mm} r={ringRadius(t.seats) - 8} fill="#f4f4f4" stroke="#333" strokeWidth={0.4} />
                  <text x={t.x_mm} y={t.y_mm + 1.5} fontSize={4.2} textAnchor="middle" fontWeight={700}>
                    {t.label}
                  </text>
                </g>
              )
            }
            const ss = plan.seats.filter((s) => s.table_id === t.id)
            if (t.shape === 'rect' && ss.length) {
              const ys = ss.map((s) => s.y_mm)
              const top = Math.min(...ys)
              const bottom = Math.max(...ys)
              return <rect key={t.id} x={t.x_mm - 22} y={top - 8} width={44} height={bottom - top + 16} fill="#f4f4f4" stroke="#333" strokeWidth={0.4} />
            }
            if (t.shape === 'row' && ss.length) {
              const minX = Math.min(...ss.map((s) => s.x_mm))
              return (
                <text key={t.id} x={minX - box.w / 2 - 3} y={t.y_mm + 1.5} fontSize={3.6} textAnchor="end" fill="#555">
                  {t.label}
                </text>
              )
            }
            return (
              <text key={t.id} x={t.x_mm} y={t.y_mm + 22} fontSize={4} textAnchor="middle" fill="#555">
                {t.label}
              </text>
            )
          })}
          {plan.seats.map((s) => {
            const a = people.get(plan.assignments[s.id] ?? '')
            const x0 = s.x_mm - box.w / 2
            const y0 = s.y_mm - box.h / 2
            const isPicked = picked?.kind === 'seat' && picked.seatId === s.id
            const label = a ? `${s.code} ${shortLabel(a)}${s.pinned ? ' (고정)' : ''}` : `${s.code} 빈 좌석`
            return (
              <g
                key={s.id}
                className={`b-seat${isPicked || focusSeat === s.id ? ' picked' : ''}`}
                data-seat={s.id}
                tabIndex={0}
                role="button"
                aria-label={label}
                aria-pressed={isPicked}
                onPointerDown={(e) => {
                  if (a) startDrag(e, { kind: 'seat', seatId: s.id }, shortLabel(a), () => clickSeat(s.id))
                }}
                onClick={() => {
                  if (!a || readonly) clickSeat(s.id)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    clickSeat(s.id)
                  }
                }}
              >
                <title>{label}</title>
                <rect
                  className="b-seat-box"
                  x={x0}
                  y={y0}
                  width={box.w}
                  height={box.h}
                  rx={1.5}
                  fill={a ? '#fff' : '#fafafa'}
                  stroke="#333"
                  strokeWidth={0.3}
                  strokeDasharray={s.pinned ? '1.2 0.8' : undefined}
                />
                <text x={x0 + 1} y={y0 + 2.6} fontSize={2.1} fill="#777">
                  {s.code}
                </text>
                {a ? (
                  <>
                    {a.affiliation && (
                      <text x={s.x_mm} y={s.y_mm - 0.6} fontSize={2.6} textAnchor="middle" fill="#333" textLength={a.affiliation.length * 2.6 > box.w - 2.4 ? box.w - 2.4 : undefined} lengthAdjust="spacingAndGlyphs">
                        {a.affiliation}
                      </text>
                    )}
                    <text
                      x={s.x_mm}
                      y={s.y_mm + 4.2}
                      fontSize={3.8}
                      fontWeight={700}
                      textAnchor="middle"
                      textLength={shortLabel(a).length * 3.6 > box.w - 2.4 ? box.w - 2.4 : undefined}
                      lengthAdjust="spacingAndGlyphs"
                    >
                      {shortLabel(a)}
                    </text>
                  </>
                ) : (
                  <text x={s.x_mm} y={s.y_mm + 1.4} fontSize={3.2} textAnchor="middle" fill="#aaa">
                    빈 좌석
                  </text>
                )}
              </g>
            )
          })}
        </svg>
      </div>
      {fs && (
        <div className="b-seat-picked">
          <span className="small">
            <strong>{fs.code}</strong> {fsPerson ? `${fsPerson.category} · ${shortLabel(fsPerson)}` : '빈 좌석'}
            {fs.pinned && ' · 고정'}
          </span>
          {!readonly && (
            <>
              <button type="button" className="secondary small-btn" onClick={() => onChange(togglePin(plan, fs.id))}>
                {fs.pinned ? '고정 풀기' : '고정'}
              </button>
              {fsPerson && (
                <button type="button" className="secondary small-btn" onClick={() => drop({ kind: 'seat', seatId: fs.id }, { unassign: true })}>
                  좌석 비우기
                </button>
              )}
            </>
          )}
        </div>
      )}
      <div className="b-drop b-gap-top" data-drop="unassigned">
        <div className="b-head-row">
          <h3 className="small">미배정 {unassigned.length}명</h3>
          {!readonly && <span className="small muted">좌석을 여기로 끌면 비웁니다</span>}
        </div>
        {unassigned.length === 0 ? (
          <p className="small muted">모든 대상이 좌석을 받았습니다.</p>
        ) : (
          <ul className="b-unassigned">
            {unassigned.map((a) => {
              const isPicked = picked?.kind === 'person' && picked.attendeeId === a.id
              return (
                <li key={a.id}>
                  <button
                    type="button"
                    className={isPicked ? 'picked' : undefined}
                    aria-pressed={isPicked}
                    disabled={readonly}
                    onPointerDown={(e) => startDrag(e, { kind: 'person', attendeeId: a.id }, shortLabel(a), () => clickPerson(a.id))}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        clickPerson(a.id)
                      }
                    }}
                  >
                    <span className="small">
                      {a.precedence !== null && <Badge tone="plain">서열 {a.precedence}</Badge>} {a.category} · <strong>{a.name}</strong>
                      {a.position && ` ${a.position}`}
                      {a.affiliation && <span className="muted"> · {a.affiliation}</span>}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </div>
      {ghost && (
        <div className="b-ghost" style={{ left: ghost.x, top: ghost.y }} aria-hidden="true">
          {ghost.label}
        </div>
      )}
    </section>
  )
}
