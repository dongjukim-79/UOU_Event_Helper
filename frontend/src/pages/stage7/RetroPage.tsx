// 회고 화면 /events/:id/retro (docs/stage7-design.md 3-2·6-3, 화면 갈래 B). 행사 화면 카드 → screen 'retro'.
// 사실 카드(왼쪽, 코드 계산 — 사람은 못 고침, 끝낸 날만 일정 쪽에서 고침) · 사람 항목(가운데, 잘된 점·아쉬운 점·다음에 바꿀 점
// + 영역 + 상세) · 제안함(오른쪽, AI 제안 [넣기]) · 장소·업체 메모 · 의견 붙여 넣기(AI로 보내지 않음) · [확정] · 내보내기 ·
// 지난 회고 이어받기(PreviousRetroCard — 가져오기·오프셋 제안).
// 저장은 revision CAS(409 conflict). 사람 이름 대신 역할로(role_notice). 글은 글자로만 그린다(S18).
// 회고 글·붙여 넣은 의견은 화면 상태에만 둔다 — 브라우저 저장소·주소·console에 남기지 않는다.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  copyText,
  downloadFile,
  errorMessage,
  newRetroItemId,
  retroExportUrl,
  retroSaveOf,
  RETRO_AREAS,
  RETRO_FACT_CARD_LABELS,
  RETRO_FACT_CARDS,
  RETRO_SECTION_LABELS,
  RETRO_SECTIONS,
  REQUESTS_SCREEN_PATH,
  type Finding,
  type JobView,
  type PlannedTask,
  type RetroArea,
  type RetroDetail,
  type RetroFactLine,
  type RetroItem,
  type RetroSection,
  type RetroSuggestion,
  type RetroVendorNote,
  type RetroVenueNote,
  type RetroView,
  type ScheduleView,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { formatDateKo } from '../../format'
import { AccountingConfirm } from '../stage6/common'
import { ConflictBox, FindingsPanel, Stage3Columns, Stage3Page, useLoad } from '../stage3/common'
import PreviousRetroCard from './PreviousRetroCard'
import { PlainText, Stage7Error, Stage7JobLine, formatAt, useStage7Job } from './common'
import './stage7retro.css'

/** 항목 한 줄 상한(contracts.RetroItem.text) · 상세 칸 상한(RetroDetail). */
export const RETRO_TEXT_MAX = 120
export const RETRO_DETAIL_MAX = 300
/** 메모 글 상한(화면 쪽 안전선 — 서버 검사가 정본). */
const NOTE_MAX = 300
/** 업체 종류 고르기 후보(자유 입력도 됨). 상호·담당자·연락처 칸은 두지 않는다(S7). */
export const VENDOR_KINDS = ['현수막', '다과', '인쇄', '음향·영상', '꽃·장식', '기념품', '기타']
/** D+3 메모·D+9 정리 업무 key(registry). */
export const RETRO_TASK_KEYS = ['retro', 'retro_finalize'] as const

const EMPTY_DETAIL: RetroDetail = { situation: '', cause: '', action: '', prevention: '' }
const DETAIL_LABELS: Array<[keyof RetroDetail, string, string]> = [
  ['situation', '상황(사실)', '무엇이 일어났나'],
  ['cause', '원인(추정)', '짐작한 원인 — 늘 추정으로 남습니다'],
  ['action', '이번 조치', '그 자리에서 한 일'],
  ['prevention', '재발 방지', '다음에 할 일'],
]

/** 새 항목 기본값 — '결과보고에 넣기'는 다음에 바꿀 점만 기본 켬(3-2-3). */
export function newRetroItem(section: RetroSection, init: Partial<RetroItem> = {}): RetroItem {
  return {
    id: newRetroItemId(),
    section,
    area: '기타',
    text: '',
    detail: null,
    sources: [],
    origin: 'human',
    for_report: section === 'next',
    ...init,
  }
}

/** 제안 [넣기] → 회고 항목(origin 'ai' 표시는 남긴다). */
export function itemFromSuggestion(s: RetroSuggestion): RetroItem {
  return newRetroItem(s.section, { area: s.area, text: s.text.slice(0, RETRO_TEXT_MAX), sources: [...s.sources], origin: 'ai' })
}

/** 이미 [넣기]한 제안(같은 칸·같은 글의 ai 항목)은 제안함에서 감춘다(서버 _drop_taken과 같은 기준, 저장 전에도). */
export function pendingSuggestions(suggestions: RetroSuggestion[], items: RetroItem[]): Array<{ s: RetroSuggestion; i: number }> {
  const norm = (t: string) => t.normalize('NFC').replace(/\s+/g, ' ').trim()
  const taken = new Set(items.filter((x) => x.origin === 'ai').map((x) => `${x.section}|${norm(x.text)}`))
  return suggestions.map((s, i) => ({ s, i })).filter(({ s }) => !taken.has(`${s.section}|${norm(s.text)}`))
}

/** 기능 요청 탭에 붙여 넣을 초안 글(자동 전송 없음, 3-2-3). 상세의 원인(추정)·조치는 넣지 않는다. */
export function featureRequestDraft(item: RetroItem): string {
  return `[회고에서 옮김 · ${item.area}] ${item.text.trim()}\n\n어떤 상황에서 앱이 불편했는지, 바라는 동작을 한두 줄 더 적어 주세요.`
}

interface Draft {
  items: RetroItem[]
  venue_notes: RetroVenueNote[]
  vendor_notes: RetroVendorNote[]
}

function draftOf(v: RetroView): Draft {
  return { items: v.record.items, venue_notes: v.record.venue_notes, vendor_notes: v.record.vendor_notes }
}

export default function RetroPage() {
  const { id = '' } = useParams()
  const view = useLoad<RetroView>(() => api.getRetro(id), [id])
  const schedule = useLoad<ScheduleView>(() => api.getSchedule(id), [id])
  const [venueName, setVenueName] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [baseKey, setBaseKey] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [conflict, setConflict] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [saveFindings, setSaveFindings] = useState<Finding[] | null>(null)
  const [finalizeOpen, setFinalizeOpen] = useState(false)
  const [clearPasted, setClearPasted] = useState(true)
  const [finalizing, setFinalizing] = useState(false)

  const v = view.data

  useEffect(() => {
    let alive = true
    api
      .getEvent(id)
      .then((d) => alive && setVenueName(d.event.venue?.name ?? ''))
      .catch(() => alive && setVenueName(''))
    return () => {
      alive = false
    }
  }, [id])

  // 받은 보기를 편집본에 넣는다 — 고치던 것이 없을 때만(낡은 응답이 고친 글을 덮지 않게)
  const dirtyRef = useRef(false)
  const viewKey = v ? JSON.stringify(draftOf(v)) : ''
  const dirty = draft !== null && JSON.stringify(draft) !== baseKey
  dirtyRef.current = dirty
  const applyView = useCallback((nv: RetroView, force = false) => {
    view.setData(nv)
    if (force || !dirtyRef.current) {
      const d = draftOf(nv)
      setDraft(d)
      setBaseKey(JSON.stringify(d))
      setConflict(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    if (v && (draft === null || !dirtyRef.current)) {
      const d = draftOf(v)
      setDraft(d)
      setBaseKey(JSON.stringify(d))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey])

  // 저장하지 않은 회고가 있으면 창을 닫을 때 묻는다
  useEffect(() => {
    if (!dirty) return
    const h = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [dirty])

  const job = useStage7Job(() => {
    void view.reload().then((nv) => nv && applyView(nv))
  })
  const [suggestError, setSuggestError] = useState<unknown>(null)
  // 화면을 떠났다 돌아와도 진행 중인 제안 작업에 다시 붙는다(결과보고 화면과 같음)
  const runningId = v?.running_job?.id ?? null
  useEffect(() => {
    if (v?.running_job && !job.active) job.start(v.running_job)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runningId])

  const save = async () => {
    if (!v || !draft) return
    setSaving(true)
    setError(null)
    setMsg(null)
    try {
      const nv = await api.saveRetro(id, retroSaveOf(v, draft))
      applyView(nv, true)
      setSaveFindings(nv.findings)
      setMsg('저장했습니다.')
    } catch (e) {
      if (e instanceof ApiError && e.code === 'conflict') setConflict(true)
      else setError(e)
    } finally {
      setSaving(false)
    }
  }

  const suggest = async () => {
    setSuggestError(null)
    try {
      const j: JobView = await api.startRetroSuggest(id)
      job.start(j)
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job') {
        // 이미 도는 제안 작업이 있다 — 오류 대신 그 작업에 붙는다
        const nv = await view.reload()
        if (nv?.running_job) {
          job.start(nv.running_job)
          return
        }
      }
      setSuggestError(e)
    }
  }

  const finalize = async () => {
    if (!v) return
    setFinalizing(true)
    setError(null)
    try {
      const nv = await api.finalizeRetro(id, { base_revision: v.record.revision, clear_pasted: clearPasted })
      applyView(nv, true)
      setFinalizeOpen(false)
      setMsg(clearPasted ? '확정했습니다. 붙여 넣은 의견 원문은 지웠습니다.' : '확정했습니다.')
      void schedule.reload()
    } catch (e) {
      setFinalizeOpen(false)
      if (e instanceof ApiError && e.code === 'conflict') setConflict(true)
      else setError(e)
    } finally {
      setFinalizing(false)
    }
  }

  const exportRetro = async () => {
    setError(null)
    try {
      await downloadFile(retroExportUrl(id), 'retro.uouretro.json')
    } catch (e) {
      setError(e)
    }
  }

  const reloadAll = () => {
    void view.reload().then((nv) => nv && applyView(nv, true))
  }

  const setItems = (fn: (items: RetroItem[]) => RetroItem[]) => setDraft((d) => (d ? { ...d, items: fn(d.items) } : d))
  const factIds = useMemo(() => new Set((v?.facts ?? []).map((f) => f.id)), [v])
  const tasks = schedule.data?.tasks ?? []

  const confirmed = v?.record.state === '확정'
  return (
    <Stage3Page
      eventId={id}
      title="회고 기록"
      badges={
        v ? (
          <>
            <Badge tone={confirmed ? 'ok' : 'plain'}>{v.record.state}</Badge>
            {dirty && <Badge tone="warn">저장하지 않은 수정</Badge>}
            {v.record.finalized_at && <span className="small muted">확정 {formatAt(v.record.finalized_at)}</span>}
          </>
        ) : undefined
      }
      actions={
        v && draft ? (
          <>
            <button type="button" disabled={!dirty || saving || conflict} onClick={() => void save()}>
              {saving ? '저장 중…' : '저장'}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={dirty || saving || draft.items.length === 0}
              title={dirty ? '먼저 저장하세요' : draft.items.length === 0 ? '항목을 하나 이상 적으세요' : undefined}
              onClick={() => {
                setClearPasted(true)
                setFinalizeOpen(true)
              }}
            >
              {confirmed ? '다시 확정' : '확정'}
            </button>
            {confirmed && (
              <button type="button" className="secondary" onClick={() => void exportRetro()}>
                회고 내보내기
              </button>
            )}
          </>
        ) : undefined
      }
    >
      {view.error ? <Stage7Error error={view.error} onRetry={() => void view.reload()} what="회고 기록" /> : null}
      {!v && !view.error && <p className="muted">불러오는 중…</p>}
      {v && draft && (
        <>
          <p className="small muted">
            {v.role_notice} 회고 글은 다음 행사·결과보고가 읽으므로 이름·연락처는 저장되지 않습니다.
          </p>
          <RetroTimeline tasks={tasks} confirmed={confirmed} />
          {conflict && <ConflictBox onReload={reloadAll} what="회고" />}
          {error ? <Stage7Error error={error} /> : null}
          {msg && (
            <p className="small" role="status">
              {msg}
            </p>
          )}
          <Stage3Columns
            left={
              <FactCards
                eventId={id}
                facts={v.facts}
                live={v.facts_live}
                factsAt={v.record.facts_at}
                tasks={tasks}
                onTaskChanged={() => {
                  void schedule.reload()
                  if (!dirtyRef.current) void view.reload().then((nv) => nv && applyView(nv))
                }}
              />
            }
            right={
              <>
                <SuggestionBox
                  view={v}
                  items={draft.items}
                  job={job}
                  error={suggestError}
                  onSuggest={() => void suggest()}
                  onTake={(s) => setItems((xs) => [...xs, itemFromSuggestion(s)])}
                />
                <FindingsPanel
                  findings={saveFindings ?? v.findings}
                  title="저장 검사"
                  empty="이름·연락처 주의가 없습니다."
                  headingId="s7-retro-findings-h"
                />
              </>
            }
          >
            {RETRO_SECTIONS.map((sec) => (
              <SectionCard
                key={sec}
                section={sec}
                items={draft.items}
                facts={v.facts}
                factIds={factIds}
                onChange={setItems}
              />
            ))}
            <NotesCard draft={draft} venueName={venueName} onChange={(d) => setDraft(d)} />
            <PastedCard eventId={id} initial={v.pasted} />
            <PreviousRetroCard eventId={id} always onScheduleChange={() => void schedule.reload()} />
          </Stage3Columns>
          <AccountingConfirm
            open={finalizeOpen}
            title={confirmed ? '회고를 다시 확정할까요?' : '회고를 확정할까요?'}
            confirmLabel={confirmed ? '다시 확정' : '확정'}
            busy={finalizing}
            onConfirm={() => void finalize()}
            onCancel={() => setFinalizeOpen(false)}
          >
            <p className="small">
              확정본만 결과보고와 다음 행사가 읽습니다. 지금 사실 카드(일정·출석·만족도·비용)가 확정 때 값으로 남습니다.
            </p>
            {!v.facts.some((f) => f.card === 'survey') && (
              <p className="small warn-text">만족도 집계가 아직 사실 카드에 없습니다. 집계(D+8) 뒤에 확정하면 만족도 카드가 함께 남습니다.</p>
            )}
            <label className="check">
              <input type="checkbox" checked={clearPasted} onChange={(e) => setClearPasted(e.target.checked)} />
              붙여 넣은 의견 원문 지우기(권장 — 다음 행사·결과보고로 넘어가지 않는 글입니다)
            </label>
          </AccountingConfirm>
        </>
      )}
    </Stage3Page>
  )
}

// ---- D+3 메모 · D+9 정리 ---------------------------------------------------------------------

function RetroTimeline({ tasks, confirmed }: { tasks: PlannedTask[]; confirmed: boolean }) {
  const memo = tasks.find((t) => t.key === 'retro')
  const fin = tasks.find((t) => t.key === 'retro_finalize')
  if (!memo && !fin) return null
  const line = (t: PlannedTask | undefined, label: string, what: string) =>
    t ? (
      <li>
        <strong>{label}</strong> <span className="small muted">{formatDateKo(t.due)}</span>{' '}
        <Badge tone={t.status === '완료' ? 'ok' : t.overdue ? 'danger' : 'plain'}>{t.overdue && t.status !== '완료' ? '기한 지남' : t.status}</Badge>{' '}
        <span className="small">{what}</span>
        {t.progress && <span className="small muted"> · {t.progress}</span>}
      </li>
    ) : null
  return (
    <section className="card s7-retro-timeline" aria-label="회고 두 시점">
      <ul>
        {line(memo, '회고 메모(D+3)', '일정·출석 사실을 보며 항목·메모를 적습니다. AI 제안도 일정·출석·메모로만 만듭니다.')}
        {line(fin, '회고 정리(D+9)', '만족도·비용이 들어오면 제안을 다시 받고 [확정]합니다.')}
      </ul>
      {!confirmed && (
        <p className="small muted">만족도·영수증이 없는 행사는 메모를 바로 확정해도 됩니다. 결과보고 화면에서도 함께 확정할 수 있습니다.</p>
      )}
    </section>
  )
}

// ---- 사실 카드 ------------------------------------------------------------------------------

function FactCards({
  eventId,
  facts,
  live,
  factsAt,
  tasks,
  onTaskChanged,
}: {
  eventId: string
  facts: RetroFactLine[]
  live: boolean
  factsAt: string | null
  tasks: PlannedTask[]
  onTaskChanged: () => void
}) {
  const byCard = RETRO_FACT_CARDS.map((c) => ({ card: c, lines: facts.filter((f) => f.card === c) })).filter((g) => g.lines.length > 0)
  return (
    <section className="card" aria-labelledby="s7-facts-h">
      <h2 id="s7-facts-h">사실 카드</h2>
      <p className="small muted">
        {live ? '앱이 지금 기록으로 계산했습니다(사람은 고칠 수 없음).' : `확정 때(${formatAt(factsAt)}) 남긴 값입니다.`} 항목의 근거로 고를 수
        있습니다.
      </p>
      {byCard.length === 0 && <p className="small muted">아직 보일 사실이 없습니다. 일정·명단·만족도·회계 기록이 쌓이면 나타납니다.</p>}
      {byCard.map((g) => (
        <FactGroup key={g.card} title={RETRO_FACT_CARD_LABELS[g.card]} lines={g.lines}>
          {(f) =>
            live && f.task_key && (g.card === 'schedule' || g.card === 'early') ? (
              <DoneOnEditor eventId={eventId} task={tasks.find((t) => t.key === f.task_key) ?? null} onChanged={onTaskChanged} />
            ) : null
          }
        </FactGroup>
      ))}
    </section>
  )
}

/** 사실 카드 한 묶음. 줄이 많으면(일정 카드) 늦은 순 앞 줄만 먼저 보이고 [n줄 더 보기]로 편다. */
export const FACT_GROUP_SHOW = 6

function FactGroup({
  title,
  lines,
  children,
}: {
  title: string
  lines: RetroFactLine[]
  children: (f: RetroFactLine) => ReactNode
}) {
  const [all, setAll] = useState(false)
  const shown = all ? lines : lines.slice(0, FACT_GROUP_SHOW)
  return (
    <div className="s7-fact-group">
      <h3 className="small">
        {title} <span className="muted">{lines.length}줄</span>
      </h3>
      <ul className="s7-fact-list">
        {shown.map((f) => (
          <li key={f.id}>
            <Badge tone={f.late_days && f.late_days >= 3 ? 'warn' : 'plain'}>{f.id}</Badge> <PlainText text={f.text} />
            {children(f)}
          </li>
        ))}
      </ul>
      {lines.length > FACT_GROUP_SHOW && (
        <button type="button" className="s7-linkbtn small" aria-expanded={all} onClick={() => setAll((x) => !x)}>
          {all ? '앞 줄만 보기' : `${lines.length - FACT_GROUP_SHOW}줄 더 보기`}
        </button>
      )}
    </div>
  )
}

/** 끝낸 날 고치기(끝난 업무만, PATCH /schedule/{key} done_on — 질문 25). */
function DoneOnEditor({ eventId, task, onChanged }: { eventId: string; task: PlannedTask | null; onChanged: () => void }) {
  const [open, setOpen] = useState(false)
  const [val, setVal] = useState(task?.done_on ?? '')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => setVal(task?.done_on ?? ''), [task?.done_on])
  if (!task || (task.status !== '완료' && task.status !== '건너뜀')) return null
  if (!open) {
    return (
      <button type="button" className="s7-linkbtn small" onClick={() => setOpen(true)} aria-label={`${task.title} 끝낸 날 고치기`}>
        끝낸 날 {task.done_on ? formatDateKo(task.done_on) : '기록 없음'} · 고치기
      </button>
    )
  }
  const save = async () => {
    if (!val) return
    setBusy(true)
    setErr(null)
    try {
      await api.patchTask(eventId, task.key, { done_on: val })
      setOpen(false)
      onChanged()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="row-gap wrap s7-inline-edit">
      <label className="small">
        끝낸 날
        <input type="date" value={val} onChange={(e) => setVal(e.target.value)} />
      </label>
      <button type="button" className="small-btn" disabled={busy || !val} onClick={() => void save()}>
        저장
      </button>
      <button type="button" className="secondary small-btn" onClick={() => setOpen(false)}>
        닫기
      </button>
      {err && <span className="small error-text">{err}</span>}
    </div>
  )
}

// ---- 사람 항목 ------------------------------------------------------------------------------

const SECTION_HINT: Record<RetroSection, string> = {
  good: '다음에도 그대로 할 만한 것. 수치는 사실 카드에 있으니 평가보다 한 일을 적으세요.',
  bad: '실제로 일어난 일을 적고, 필요하면 [상세]에 상황·원인(추정)·조치·재발 방지를 나눠 적으세요.',
  next: '체크리스트에 넣을 한 줄 — 동사 + 대상 + 시점(예: D-1에 준비 상태 2중 확인).',
}

function SectionCard({
  section,
  items,
  facts,
  factIds,
  onChange,
}: {
  section: RetroSection
  items: RetroItem[]
  facts: RetroFactLine[]
  factIds: Set<string>
  onChange: (fn: (items: RetroItem[]) => RetroItem[]) => void
}) {
  const mine = items.filter((i) => i.section === section)
  const hid = `s7-sec-${section}`
  const put = (itemId: string, patch: Partial<RetroItem>) => onChange((xs) => xs.map((x) => (x.id === itemId ? { ...x, ...patch } : x)))
  const remove = (itemId: string) => onChange((xs) => xs.filter((x) => x.id !== itemId))
  return (
    <section className="card s7-retro-sec" aria-labelledby={hid}>
      <h2 id={hid}>
        {RETRO_SECTION_LABELS[section]} <span className="small muted">{mine.length}개</span>
      </h2>
      <p className="small muted">{SECTION_HINT[section]}</p>
      {mine.length === 0 && <p className="small muted">아직 항목이 없습니다.</p>}
      <ol className="s7-items">
        {mine.map((it, n) => (
          <ItemRow
            key={it.id}
            item={it}
            index={n + 1}
            facts={facts}
            factIds={factIds}
            onPut={(p) => put(it.id, p)}
            onRemove={() => remove(it.id)}
          />
        ))}
      </ol>
      <button type="button" className="secondary small-btn" onClick={() => onChange((xs) => [...xs, newRetroItem(section)])}>
        {RETRO_SECTION_LABELS[section]} 추가
      </button>
    </section>
  )
}

function ItemRow({
  item,
  index,
  facts,
  factIds,
  onPut,
  onRemove,
}: {
  item: RetroItem
  index: number
  facts: RetroFactLine[]
  factIds: Set<string>
  onPut: (p: Partial<RetroItem>) => void
  onRemove: () => void
}) {
  const [showDetail, setShowDetail] = useState(item.detail !== null)
  const [showSources, setShowSources] = useState(false)
  const [copied, setCopied] = useState<string | null>(null)
  const label = `${RETRO_SECTION_LABELS[item.section]} ${index}`
  const detail = item.detail ?? EMPTY_DETAIL
  const missing = item.sources.filter((s) => !factIds.has(s))
  const toggleSource = (fid: string) =>
    onPut({ sources: item.sources.includes(fid) ? item.sources.filter((s) => s !== fid) : [...item.sources, fid] })
  const copyForRequest = async () => {
    const ok = await copyText(featureRequestDraft(item))
    setCopied(ok ? '초안을 복사했습니다. 기능 요청 탭에 붙여 넣고 고친 뒤 보내세요.' : '복사하지 못했습니다.')
  }
  return (
    <li className="s7-item">
      <div className="s7-item-head">
        <select aria-label={`${label} 영역`} value={item.area} onChange={(e) => onPut({ area: e.target.value as RetroArea })}>
          {RETRO_AREAS.map((a) => (
            <option key={a}>{a}</option>
          ))}
        </select>
        <input
          className="s7-item-text"
          aria-label={label}
          value={item.text}
          maxLength={RETRO_TEXT_MAX}
          placeholder={item.section === 'next' ? 'D-1에 준비 상태 2중 확인' : '한 줄로'}
          onChange={(e) => onPut({ text: e.target.value })}
        />
        {item.origin === 'ai' && <Badge tone="info">AI 제안</Badge>}
      </div>
      <div className="row-gap wrap s7-item-tools small">
        <span className="muted">
          {item.text.length}/{RETRO_TEXT_MAX}
        </span>
        <label className="check">
          <input type="checkbox" checked={item.for_report} onChange={(e) => onPut({ for_report: e.target.checked })} />
          결과보고에 넣기
        </label>
        <button type="button" className="s7-linkbtn" aria-expanded={showSources} onClick={() => setShowSources((x) => !x)}>
          근거 {item.sources.length}
        </button>
        {item.section === 'bad' && (
          <button
            type="button"
            className="s7-linkbtn"
            aria-expanded={showDetail}
            onClick={() => {
              if (showDetail) onPut({ detail: null })
              else onPut({ detail: item.detail ?? { ...EMPTY_DETAIL } })
              setShowDetail(!showDetail)
            }}
          >
            {showDetail ? '상세 빼기' : '상세'}
          </button>
        )}
        {item.section === 'bad' && item.text.trim() && (
          <button type="button" className="s7-linkbtn" onClick={() => void copyForRequest()}>
            기능 요청으로 보내기
          </button>
        )}
        <button type="button" className="s7-linkbtn s7-remove" onClick={onRemove} aria-label={`${label} 빼기`}>
          빼기
        </button>
      </div>
      {copied && (
        <p className="small" role="status">
          {copied} <Link to={REQUESTS_SCREEN_PATH}>기능 요청 탭 열기</Link>
        </p>
      )}
      {item.sources.length > 0 && !showSources && (
        <p className="small muted s7-sources">
          {item.sources.map((s) => (
            <Badge key={s} tone={factIds.has(s) ? 'plain' : 'warn'}>
              {s}
            </Badge>
          ))}
          {missing.length > 0 && ' 지금 사실 카드에 없는 근거가 있습니다.'}
        </p>
      )}
      {showSources && (
        <fieldset className="s7-source-pick">
          <legend className="small">근거로 고를 사실 줄</legend>
          {facts.length === 0 && <p className="small muted">고를 사실 줄이 없습니다.</p>}
          {facts.map((f) => (
            <label key={f.id} className="check small">
              <input type="checkbox" checked={item.sources.includes(f.id)} onChange={() => toggleSource(f.id)} />
              <Badge tone="plain">{f.id}</Badge> <PlainText text={f.text} />
            </label>
          ))}
        </fieldset>
      )}
      {item.section === 'bad' && showDetail && (
        <div className="s7-detail">
          {DETAIL_LABELS.map(([k, l, ph]) => (
            <label key={k} className="small">
              {l}
              <textarea
                rows={2}
                maxLength={RETRO_DETAIL_MAX}
                placeholder={ph}
                value={detail[k]}
                onChange={(e) => onPut({ detail: { ...detail, [k]: e.target.value } })}
              />
            </label>
          ))}
          <p className="small muted">상세의 원인(추정)·이번 조치는 결과보고로 넘어가지 않고, 회고 내보내기 파일에도 들어가지 않습니다.</p>
        </div>
      )}
    </li>
  )
}

// ---- 장소·업체 메모 ----------------------------------------------------------------------------

function NotesCard({ draft, venueName, onChange }: { draft: Draft; venueName: string; onChange: (d: Draft) => void }) {
  const venue = draft.venue_notes
  const vendor = draft.vendor_notes
  return (
    <section className="card" aria-labelledby="s7-notes-h">
      <h2 id="s7-notes-h">장소·업체 메모</h2>
      <p className="small muted">장소 메모는 같은 장소를 쓰는 다음 행사에 뜹니다. 업체는 종류별로만 적습니다 — 상호·담당자·연락처는 적지 않습니다.</p>
      <h3 className="small">장소</h3>
      {venue.map((n, i) => (
        <div key={i} className="s7-note-row">
          <input
            aria-label={`장소 메모 ${i + 1} 장소 이름`}
            value={n.venue}
            maxLength={80}
            onChange={(e) => onChange({ ...draft, venue_notes: venue.map((x, j) => (j === i ? { ...x, venue: e.target.value } : x)) })}
          />
          <textarea
            aria-label={`장소 메모 ${i + 1}`}
            rows={2}
            maxLength={NOTE_MAX}
            value={n.text}
            placeholder="예: 3층 강당은 빔프로젝터 연결 단자가 HDMI 하나뿐"
            onChange={(e) => onChange({ ...draft, venue_notes: venue.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)) })}
          />
          <button type="button" className="secondary small-btn" onClick={() => onChange({ ...draft, venue_notes: venue.filter((_, j) => j !== i) })}>
            빼기
          </button>
        </div>
      ))}
      <button
        type="button"
        className="secondary small-btn"
        onClick={() => onChange({ ...draft, venue_notes: [...venue, { venue: venueName, text: '' }] })}
      >
        장소 메모 추가
      </button>
      <h3 className="small">업체 종류</h3>
      <datalist id="s7-vendor-kinds">
        {VENDOR_KINDS.map((k) => (
          <option key={k} value={k} />
        ))}
      </datalist>
      {vendor.map((n, i) => (
        <div key={i} className="s7-note-row">
          <input
            aria-label={`업체 메모 ${i + 1} 종류`}
            list="s7-vendor-kinds"
            value={n.vendor_kind}
            maxLength={20}
            onChange={(e) => onChange({ ...draft, vendor_notes: vendor.map((x, j) => (j === i ? { ...x, vendor_kind: e.target.value } : x)) })}
          />
          <textarea
            aria-label={`업체 메모 ${i + 1}`}
            rows={2}
            maxLength={NOTE_MAX}
            value={n.text}
            placeholder="예: 현수막은 시안 확정 뒤 설치까지 4일 걸림"
            onChange={(e) => onChange({ ...draft, vendor_notes: vendor.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)) })}
          />
          <button type="button" className="secondary small-btn" onClick={() => onChange({ ...draft, vendor_notes: vendor.filter((_, j) => j !== i) })}>
            빼기
          </button>
        </div>
      ))}
      <button
        type="button"
        className="secondary small-btn"
        onClick={() => onChange({ ...draft, vendor_notes: [...vendor, { vendor_kind: '현수막', text: '' }] })}
      >
        업체 메모 추가
      </button>
      <p className="small muted">메모도 위 [저장]으로 함께 저장됩니다.</p>
    </section>
  )
}

// ---- 붙여 넣은 의견 ----------------------------------------------------------------------------

function PastedCard({ eventId, initial }: { eventId: string; initial: string[] }) {
  const [texts, setTexts] = useState<string[]>(initial)
  const [base, setBase] = useState(JSON.stringify(initial))
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const [findings, setFindings] = useState<Finding[]>([])
  const [msg, setMsg] = useState<string | null>(null)
  const initKey = JSON.stringify(initial)
  const dirty = JSON.stringify(texts) !== base
  useEffect(() => {
    if (!dirty) {
      setTexts(initial)
      setBase(initKey)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initKey])
  const save = async () => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      const r = await api.saveRetroPasted(eventId, texts.filter((t) => t.trim()))
      setTexts(r.pasted)
      setBase(JSON.stringify(r.pasted))
      setFindings(r.findings)
      setMsg('저장했습니다.')
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="card" aria-labelledby="s7-pasted-h">
      <details open={texts.length > 0}>
        <summary>
          <span id="s7-pasted-h">의견 붙여 넣기</span> <span className="small muted">{texts.length}건 · 이 PC 화면 전용</span>
        </summary>
        <p className="small muted">
          동료의 의견(메신저 글 등)을 잠깐 붙여 두는 곳입니다. <strong>AI로 보내지 않고</strong> 결과보고·다음 행사로도 넘어가지 않습니다. 쓸 내용은
          위 항목으로 옮겨 적으세요. 개인정보 보관 칸(private)에 저장되고, 회고를 확정할 때 지우기를 권합니다.
        </p>
        {texts.map((t, i) => (
          <div key={i} className="s7-note-row">
            <textarea
              aria-label={`붙여 넣은 의견 ${i + 1}`}
              rows={3}
              maxLength={2000}
              value={t}
              onChange={(e) => setTexts(texts.map((x, j) => (j === i ? e.target.value : x)))}
            />
            <button type="button" className="secondary small-btn" onClick={() => setTexts(texts.filter((_, j) => j !== i))}>
              빼기
            </button>
          </div>
        ))}
        <div className="row-gap wrap">
          <button type="button" className="secondary small-btn" onClick={() => setTexts([...texts, ''])}>
            의견 추가
          </button>
          <button type="button" className="small-btn" disabled={!dirty || busy} onClick={() => void save()}>
            {busy ? '저장 중…' : '붙여 넣은 의견 저장'}
          </button>
          {msg && (
            <span className="small muted" role="status">
              {msg}
            </span>
          )}
        </div>
        {err ? <Stage7Error error={err} /> : null}
        {findings.length > 0 && (
          <ul className="small warn-text">
            {findings.map((f, i) => (
              <li key={i}>{f.message}</li>
            ))}
          </ul>
        )}
      </details>
    </section>
  )
}

// ---- AI 제안함 --------------------------------------------------------------------------------

function SuggestionBox({
  view,
  items,
  job,
  error,
  onSuggest,
  onTake,
}: {
  view: RetroView
  items: RetroItem[]
  job: ReturnType<typeof useStage7Job>
  error: unknown
  onSuggest: () => void
  onTake: (s: RetroSuggestion) => void
}) {
  const pending = pendingSuggestions(view.record.suggestions, items)
  const out = view.suggest_outcome
  const hasSurvey = view.facts.some((f) => f.card === 'survey')
  return (
    <section className="card" aria-labelledby="s7-sug-h">
      <h2 id="s7-sug-h">제안함</h2>
      <p className="small muted">
        AI가 사실 카드와 이미 적은 항목만 보고 제안합니다(붙여 넣은 의견·메모는 보내지 않음). [넣기]를 누른 것만 회고 항목이 됩니다.
        {!hasSurvey && ' 만족도·비용이 들어온 뒤(D+9) 다시 받으면 더 정확합니다.'}
      </p>
      <button type="button" className="secondary" disabled={job.active} onClick={onSuggest}>
        {view.record.suggestions.length > 0 || out ? 'AI 제안 다시 받기' : 'AI 제안 받기'}
      </button>
      <Stage7JobLine state={job} />
      {error ? <Stage7Error error={error} what="회고 제안" /> : null}
      {out && (
        <p className="small muted" role="status">
          {formatAt(out.at)} · 제안 {out.kept}건
          {out.dropped_sources + out.dropped_names + out.dropped_dup > 0 &&
            ` (근거 없음 ${out.dropped_sources} · 이름 ${out.dropped_names} · 중복 ${out.dropped_dup}건 뺌)`}
          {out.unreadable && ' · 제안을 읽지 못했습니다'}
          {out.message && ` · ${out.message}`}
        </p>
      )}
      {pending.length === 0 ? (
        <p className="small muted">{view.record.suggestions.length > 0 ? '제안을 모두 넣었습니다.' : '아직 제안이 없습니다.'}</p>
      ) : (
        <ul className="s7-sug-list">
          {pending.map(({ s, i }) => {
            const fs = view.suggestion_findings[i] ?? []
            return (
              <li key={`${s.section}-${i}`}>
                <div className="small">
                  <Badge tone="plain">{RETRO_SECTION_LABELS[s.section]}</Badge> <span className="muted">{s.area}</span>
                </div>
                <PlainText text={s.text} />
                <div className="small muted s7-sources">
                  근거{' '}
                  {s.sources.map((x) => (
                    <Badge key={x} tone="plain">
                      {x}
                    </Badge>
                  ))}
                </div>
                {fs.length > 0 && (
                  <ul className="small warn-text">
                    {fs.map((f, k) => (
                      <li key={k}>
                        {f.kind}: {f.message}
                      </li>
                    ))}
                  </ul>
                )}
                <button type="button" className="small-btn" onClick={() => onTake(s)}>
                  넣기
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {pending.length > 0 && <p className="small muted">넣은 뒤 [저장]해야 회고에 남습니다.</p>}
      {view.record.state === '확정' && <InfoBox>확정 뒤에 고쳐 저장해도 확정 상태는 그대로이고, 결과보고에는 '회고 바뀜'으로 보입니다.</InfoBox>}
    </section>
  )
}
