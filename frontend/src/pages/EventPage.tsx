import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  api,
  DOC_MODULE_LABELS,
  DOC_MODULES,
  errorMessage,
  isDocScreen,
  isJobFinished,
  jobStatusText,
  moduleScreenPath,
  TASK_STATUSES,
  type ArtifactView,
  type DocModuleId,
  type EventDetail,
  type GenerateAllView,
  type JobView,
  type MaskCheckView,
  type NameCandidate,
  type ModuleView,
  type PlannedTask,
  type RemovedTask,
  type ScheduleView,
  type SchedulePatch,
  type TaskStatus,
  eventModules,
} from '../api'
import { Badge, ErrorBox } from '../components'
import { useJobs } from '../hooks/useJob'
import MaskConfirm from './doc/MaskConfirm'
import Stage3ModuleCard, { PrivacyAlertCard } from './stage3/ModuleCard'
import PromoModuleCard from './stage4/PromoModuleCard'
import AttendeeModuleCard from './stage5/AttendeeModuleCard'
import AccountingModuleCard from './stage6/AccountingModuleCard'
import PreviousRetroCard from './stage7/PreviousRetroCard'
import RetroModuleCard from './stage7/RetroModuleCard'
import './doc/doc.css'
import { cardText, shownOnEvent } from '../components/changeLogic'
import { datePart, daysBetween, formatDateKo, formatDDay, formatOffset, formatWon, timePart } from '../format'

const DOC_MODULE_SET: ReadonlySet<string> = new Set<string>(DOC_MODULES)

// 명단·개인정보 API를 여는 모듈(backend registry.ROSTER_MODULES). 하나라도 열리면 개인정보 카드를 보인다.
const ROSTER_MODULE_SET: ReadonlySet<string> = new Set(['roster', 'nameplate', 'signin_paper', 'seating', 'parking', 'notice'])

function isDocModule(id: string): id is DocModuleId {
  return DOC_MODULE_SET.has(id)
}

const STATUS_TONE: Record<TaskStatus, 'plain' | 'info' | 'ok' | 'warn'> = {
  예정: 'plain',
  '진행 중': 'info',
  완료: 'ok',
  건너뜀: 'plain',
}

export default function EventPage() {
  const { id = '' } = useParams()
  const [detail, setDetail] = useState<EventDetail | null>(null)
  const [schedule, setSchedule] = useState<ScheduleView | null>(null)
  const [modules, setModules] = useState<ModuleView[]>([])
  const [artifacts, setArtifacts] = useState<ArtifactView[]>([])
  // 행사 화면을 열 때 이미 돌고 있던 문서 작업(다른 창에서 시작한 것 포함). 끝나면 카드를 다시 읽는다.
  const [liveJobs, setLiveJobs] = useState<JobView[]>([])
  const [error, setError] = useState<string | null>(null)
  const [scheduleError, setScheduleError] = useState<string | null>(null)

  const loadSchedule = useCallback(async () => {
    try {
      setSchedule(await api.getSchedule(id))
      setScheduleError(null)
    } catch (e) {
      setScheduleError(errorMessage(e))
    }
  }, [id])

  const loadArtifacts = useCallback(async () => {
    try {
      setArtifacts(await api.getArtifacts(id))
    } catch {
      setArtifacts([])
    }
  }, [id])

  const { jobs } = useJobs(liveJobs, { onFinish: () => void loadArtifacts() })

  /** 6종 모두 만들기로 받은 작업을 진행 목록에 얹는다(같은 문서의 옛 작업은 뺀다). */
  const addJobs = useCallback(
    (fresh: JobView[]) => {
      const mids = new Set(fresh.map((j) => j.module_id))
      setLiveJobs([...jobs.filter((j) => !mids.has(j.module_id)), ...fresh])
    },
    [jobs],
  )

  useEffect(() => {
    setError(null)
    api
      .getEvent(id)
      .then(setDetail)
      .catch((e) => setError(errorMessage(e)))
    void loadSchedule()
    api
      .getModules()
      .then((ms) => setModules(eventModules(ms))) // 7단계: 앱 전역(scope 'app') 모듈은 행사 화면에서 뺀다
      .catch(() => setModules([]))
    void loadArtifacts()
    api
      .listEventJobs(id)
      .then(setLiveJobs)
      .catch(() => setLiveJobs([]))
  }, [id, loadSchedule, loadArtifacts])

  const patch = useCallback(
    async (key: string, p: SchedulePatch) => {
      await api.patchTask(id, key, p)
      await loadSchedule()
    },
    [id, loadSchedule],
  )

  if (error) return <ErrorBox message={error} />
  if (!detail) return <p className="muted">불러오는 중…</p>

  const ev = detail.event
  const budgetTotal = ev.budget.items.reduce((s, i) => s + i.unit_price * i.quantity, 0)
  const titles = new Map((schedule?.tasks ?? []).map((t) => [t.key, t.title]))
  const focusTasks = (schedule?.tasks ?? []).filter((t) => schedule?.focus.includes(t.key))
  const artifactOf = (mid: string) => artifacts.find((a) => a.module_id === mid)
  // 끝나지 않은 작업만 카드에 '만드는 중'으로 보인다(예산 항목 제안 'budget_suggest'는 문서 카드가 아니다)
  const jobOf = (mid: string) => jobs.find((j) => j.module_id === mid && !isJobFinished(j)) ?? null
  // 행사에서 쓰기로 고른 모듈 + 고르지 않았어도 이미 만든 문서·만드는 중인 문서·출력한 홍보물·올린 참석자 페이지
  const shown = (m: ModuleView) =>
    shownOnEvent(
      { screen: m.screen, docScreen: isDocScreen(m) },
      { inUse: ev.modules.includes(m.id), hasArtifact: !!artifactOf(m.id), hasJob: !!jobOf(m.id) },
    )
  const enabledModules = modules.filter(shown)
  const otherModules = modules.filter((m) => !shown(m))
  const moduleName = (mid: string) =>
    modules.find((m) => m.id === mid)?.name ?? (isDocModule(mid) ? DOC_MODULE_LABELS[mid] : mid)
  // 화면 고르기(7-3 1): 글 문서(doc_kind·screen 'doc') → 문서 카드, 3단계 화면(roster·print·seating·parking) → 3단계 카드,
  // 4단계 홍보물(screen 'promo') → 홍보물 카드(대표 썸네일·검사 수·바뀜),
  // 5단계 참석자 페이지(screen 'attendee') → 참석자 페이지 카드(접수 상태·구글 쪽 남은 응답·바뀜·검사 수),
  // 6단계 회계(screen 'accounting') → 회계 카드(영수증 '확정 n/N'·검사 수),
  // 7단계 회고(screen 'retro') → 회고 카드(메모·확정, 항목 수). 결과보고(doc_kind 'report')는 문서 카드 → 결과보고 화면,
  // 화면 없는 모듈 → 설명 카드. 안내 문안(doc_kind 'message')은 문서 카드지만 /notice 화면으로 연다.
  const card = (m: ModuleView, inUse: boolean) =>
    m.screen === 'promo' ? (
      <PromoModuleCard
        key={m.id}
        eventId={id}
        m={m}
        inUse={inUse}
        artifacts={inUse ? artifacts.filter((a) => a.module_id === m.id) : []}
      />
    ) : m.screen === 'attendee' ? (
      <AttendeeModuleCard
        key={m.id}
        eventId={id}
        m={m}
        inUse={inUse}
        artifacts={inUse ? artifacts.filter((a) => a.module_id === m.id) : []}
      />
    ) : m.screen === 'accounting' ? (
      <AccountingModuleCard key={m.id} eventId={id} m={m} inUse={inUse} />
    ) : m.screen === 'retro' ? (
      <RetroModuleCard key={m.id} eventId={id} m={m} inUse={inUse} />
    ) : isDocScreen(m) ? (
      <DocModuleCard
        key={m.id}
        m={m}
        artifact={artifactOf(m.id)}
        job={jobOf(m.id)}
        href={moduleScreenPath(id, m) ?? `/events/${encodeURIComponent(id)}/docs/${encodeURIComponent(m.id)}`}
      />
    ) : m.screen ? (
      <Stage3ModuleCard
        key={m.id}
        eventId={id}
        m={m}
        inUse={inUse}
        artifacts={inUse ? artifacts.filter((a) => a.module_id === m.id) : []}
      />
    ) : (
      <ModuleCard key={m.id} m={m} artifacts={inUse ? artifacts.filter((a) => a.module_id === m.id) : []} />
    )
  const rosterEnabled = modules.some((m) => m.implemented && ROSTER_MODULE_SET.has(m.id))
  // 7단계 '지난 회고' 카드(행사 화면 위쪽) — 회고 모듈이 열렸을 때만(stage7-design 6-3)
  const retroEnabled = modules.some((m) => m.id === 'retro' && m.implemented)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{ev.title}</h1>
          <p className="muted">
            {ev.kind} · {formatDateKo(ev.starts_at)} {timePart(ev.starts_at)}
            {ev.ends_at && `~${timePart(ev.ends_at)}`}
            {ev.venue.name && ` · ${ev.venue.name}`}
            {ev.audience.capacity != null && ` · ${ev.audience.capacity}명`}
            {budgetTotal > 0 && ` · 예산 ${formatWon(budgetTotal)}`}
          </p>
          <p className="small muted">폴더: {detail.folder}</p>
        </div>
        <div className="row-gap">
          {schedule && <span className="dday">{formatDDay(schedule.d_day)}</span>}
          <Link className="button secondary" to={`/events/${encodeURIComponent(id)}/edit`}>
            기본정보 수정
          </Link>
        </div>
      </div>

      <div className="event-layout">
        <div className="event-main">
          {retroEnabled && <PreviousRetroCard eventId={id} onScheduleChange={() => void loadSchedule()} />}
          {/* 볼 항목이 있을 때만 왼쪽 띠를 그린다 — 빈 상태에서 띠가 장식으로 남지 않게 */}
          <section className={`card${focusTasks.length > 0 ? ' focus' : ''}`} aria-labelledby="focus-h">
            <h2 id="focus-h">오늘 할 일·기한 지남</h2>
            {scheduleError && <ErrorBox message={scheduleError} />}
            {schedule && focusTasks.length === 0 && <p className="muted">오늘 할 일과 기한이 지난 일이 없습니다.</p>}
            {focusTasks.length > 0 && (
              <ul className="focus-list">
                {focusTasks.map((t) => (
                  <li key={t.key}>
                    {t.overdue ? <Badge tone="danger">기한 지남</Badge> : <Badge tone="today">오늘</Badge>} <strong>{t.title}</strong>{' '}
                    <span className="small muted">
                      {formatDateKo(t.due)} · {t.status}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="card" aria-labelledby="sched-h">
            <h2 id="sched-h">D-day 일정표</h2>
            <p className="small muted">
              주말·공휴일에 떨어지는 날짜는 행사 전 업무는 앞 평일로, 행사 뒤 업무는 다음 평일로 옮깁니다. 선행 업무는 알려주기만 하고 막지 않습니다.
            </p>
            {schedule && schedule.uncovered_years.length > 0 && (
              <p className="small warn-text">
                {schedule.uncovered_years.join('·')}년 공휴일은 앱에 들어 있지 않아 주말만 피했습니다. 설정의 '공휴일 추가'에서 그해 공휴일을 넣으세요.
              </p>
            )}
            {schedule && schedule.tasks.some((t) => t.human_only) && (
              <p className="small muted task-legend">
                <Badge tone="plain">사람 처리</Badge> 앱이 할 일이 없는 업무입니다. 사람이 처리한 뒤 상태를 '완료'로 바꾸세요.
              </p>
            )}
            {!schedule && !scheduleError && <p className="muted">불러오는 중…</p>}
            {schedule && (
              <ol className="task-list">
                {schedule.tasks.map((t) => (
                  <TaskRow key={t.key} task={t} eventDate={datePart(ev.starts_at)} titles={titles} onPatch={patch} />
                ))}
              </ol>
            )}
            {schedule && schedule.removed.length > 0 && <RemovedTasks removed={schedule.removed} onPatch={patch} />}
          </section>
        </div>

        <aside className="event-side" aria-label="모듈">
          <GenerateAllPanel eventId={id} jobs={jobs} nameOf={moduleName} onJobs={addJobs} />
          <PrivacyAlertCard eventId={id} enabled={rosterEnabled} />
          <h2>모듈</h2>
          {modules.length === 0 && <p className="muted small">모듈 정보를 불러오지 못했습니다.</p>}
          {enabledModules.map((m) => card(m, true))}
          {otherModules.length > 0 && (
            <details>
              <summary>이 행사에서 쓰지 않는 모듈 ({otherModules.length})</summary>
              {otherModules.map((m) => card(m, false))}
            </details>
          )}
        </aside>
      </div>
    </div>
  )
}

// AI로 쓰는 문서(예산표는 코드가 만들어 학외로 나가지 않는다)
const AI_DOC_MODULES = DOC_MODULES.filter((m) => m !== 'budget_table')

/** 문서별 학외 판정을 하나로 합친다. 학외로 나가는 문서가 없으면 null. */
function mergeMaskViews(views: MaskCheckView[]): MaskCheckView | null {
  const ext = views.filter((v) => v.external)
  if (ext.length === 0) return null
  const names = [...new Set(ext.map((v) => v.provider_name || v.provider_id || '').filter(Boolean))]
  const seen = new Set<string>()
  const candidates: NameCandidate[] = []
  for (const v of ext)
    for (const c of v.candidates) {
      const k = `${c.name}|${c.source}`
      if (seen.has(k)) continue
      seen.add(k)
      candidates.push(c)
    }
  return {
    external: true,
    provider_id: ext[0].provider_id,
    provider_name: names.join(', '),
    candidates,
    masked: [...new Set(ext.flatMap((v) => v.masked))],
  }
}

/**
 * 6종 모두 만들기(설계 7-4). 학외 공급자로 나가는 문서가 있으면 먼저 이름 후보를 확인받는다.
 * 받은 작업은 목록으로 진행을 보이고, 건너뛴 문서는 이유를 보인다.
 */
function GenerateAllPanel({
  eventId,
  jobs,
  nameOf,
  onJobs,
}: {
  eventId: string
  jobs: JobView[]
  nameOf: (moduleId: string) => string
  onJobs: (jobs: JobView[]) => void
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [mask, setMask] = useState<MaskCheckView | null>(null)
  const [result, setResult] = useState<GenerateAllView | null>(null)

  // 이번에 받은 작업만 진행 목록에 보인다(최신 상태는 행사 화면의 폴링 결과에서 읽는다)
  const batch = (result?.jobs ?? []).map((j) => jobs.find((x) => x.id === j.id) ?? j)
  const running = batch.some((j) => !isJobFinished(j))
  const skipped = Object.entries(result?.skipped ?? {})

  const send = async (confirmed: boolean) => {
    const r = await api.generateAll(eventId, { names_confirmed: confirmed })
    setResult(r)
    if (r.jobs.length > 0) onJobs(r.jobs)
  }

  const start = async () => {
    setBusy(true)
    setErr(null)
    try {
      // 문서마다 공급자가 다를 수 있어 모두 물어 합친다. 묻지 못한 문서는 서버가 막고 이유를 돌려준다.
      const views = await Promise.all(
        AI_DOC_MODULES.map((m) => api.maskCheck(eventId, m).catch(() => null)),
      )
      const merged = mergeMaskViews(views.filter((v): v is MaskCheckView => v !== null))
      if (merged) {
        setMask(merged)
        return
      }
      await send(false)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const proceed = async () => {
    setMask(null)
    setBusy(true)
    setErr(null)
    try {
      await send(true)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card gen-all" aria-labelledby="gen-all-h">
      <h2 id="gen-all-h">6종 모두 만들기</h2>
      {mask ? (
        <MaskConfirm
          eventId={eventId}
          view={mask}
          what="6종 문서 생성"
          onCancel={() => setMask(null)}
          onProceed={() => void proceed()}
        />
      ) : (
        <>
          <p className="small muted">
            예산표 → 계획서 → 계획서를 읽는 문서 순으로 줄을 세웁니다. 직접 고친 원고는 그대로 두고 새 초안으로 알려 드립니다.
          </p>
          <button type="button" disabled={busy || running} onClick={() => void start()}>
            {busy ? '확인하는 중…' : running ? '만드는 중…' : '6종 모두 만들기'}
          </button>
        </>
      )}
      {err && <ErrorBox message={err} />}
      {batch.length > 0 && (
        <ul className="plain-list gen-all-list" aria-live="polite">
          {batch.map((j) => (
            <li key={j.id}>
              <strong className="small">{nameOf(j.module_id)}</strong>{' '}
              {j.state === 'done' ? (
                <Badge tone="ok">끝남</Badge>
              ) : j.state === 'failed' ? (
                <Badge tone="danger">실패</Badge>
              ) : j.state === 'cancelled' ? (
                <Badge tone="plain">취소됨</Badge>
              ) : (
                <Badge tone="info">진행</Badge>
              )}
              <span className={`small${j.state === 'failed' ? ' error-text' : ' muted'} gen-all-step`}>{jobStatusText(j)}</span>
            </li>
          ))}
        </ul>
      )}
      {skipped.length > 0 && (
        <div className="gen-all-skipped">
          <p className="small warn-text">건너뛴 문서 {skipped.length}개 — 문서 화면에서 이유를 해결한 뒤 따로 만드세요.</p>
          <ul className="plain-list gen-all-list">
            {skipped.map(([mid, why]) => (
              <li key={mid}>
                <Link className="small" to={`/events/${encodeURIComponent(eventId)}/docs/${encodeURIComponent(mid)}`}>
                  {nameOf(mid)}
                </Link>
                <span className="small muted gen-all-step">{why}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {result && batch.length === 0 && skipped.length === 0 && <p className="small muted">만들 문서가 없습니다.</p>}
    </section>
  )
}

function ModuleCard({ m, artifacts }: { m: ModuleView; artifacts: ArtifactView[] }) {
  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`}>
      <div className="module-head">
        <strong>{m.name}</strong>
        {m.implemented ? <Badge tone="ok">사용 가능</Badge> : <Badge tone="plain">{m.stage}단계 예정</Badge>}
      </div>
      {m.description && <p className="small muted">{m.description}</p>}
      {artifacts.map((a) => (
        <div key={a.created_at + a.module_id} className="small">
          산출물 {a.files.length}개 · {formatDateKo(a.created_at)}
          {cardText(a.changes) && (
            <div className="warn-text">
              <Badge tone="warn">바뀜</Badge> {cardText(a.changes)}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

/**
 * 글 문서 6종의 카드: 상태(없음/만드는 중/만듦), 대조 오류·주의 개수, 바뀜 표시, 직접 고침 여부, [열기].
 * 만들기·내보내기는 문서 화면에서 한다(외부 공급자 확인·이름 확인을 그 화면이 맡는다).
 */
function DocModuleCard({
  m,
  artifact: a,
  job,
  href,
}: {
  m: ModuleView
  artifact: ArtifactView | undefined
  job: JobView | null
  href: string
}) {
  const errors = a?.finding_counts?.['오류'] ?? 0
  const cautions = a?.finding_counts?.['주의'] ?? 0
  // 바뀜: 문서 화면 띠와 같은 항목 문구를 그대로(내보낸 파일 오래됨·고정 블록 바뀜도 여기 들어 있다)
  const stale = cardText(a?.changes)
  const headId = `doc-card-${m.id}`

  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`} aria-labelledby={headId} role="group">
      <div className="module-head">
        <strong id={headId}>{m.name}</strong>
        {!m.implemented ? (
          <Badge tone="plain">{m.stage}단계 예정</Badge>
        ) : job ? (
          <Badge tone="info">만드는 중</Badge>
        ) : a ? (
          <Badge tone="ok">만듦</Badge>
        ) : (
          <Badge tone="plain">아직 없음</Badge>
        )}
      </div>
      {job && (
        <p className="small" aria-live="polite">
          {jobStatusText(job)}
        </p>
      )}
      {!a && !job && m.description && <p className="small muted">{m.description}</p>}
      {a && (
        <>
          <p className="small muted">
            {formatDateKo(a.created_at)} 만듦{a.user_edited && ' · 직접 고침'}
          </p>
          <div className="row-gap wrap small">
            {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
            {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
            {errors === 0 && cautions === 0 && <Badge tone="ok">대조 이상 없음</Badge>}
            {a.has_newer_generation && <Badge tone="info">새 초안 있음</Badge>}
          </div>
          {stale && (
            <p className="small warn-text">
              <Badge tone="warn">바뀜</Badge> {stale}
            </p>
          )}
        </>
      )}
      {m.implemented && (
        <div className="row-gap wrap">
          <Link className="button secondary small-btn" to={href} aria-label={`${m.name} 문서 열기`}>
            {a || job ? '열기' : '열어서 만들기'}
          </Link>
        </div>
      )}
    </div>
  )
}

function RemovedTasks({ removed, onPatch }: { removed: RemovedTask[]; onPatch: (key: string, p: SchedulePatch) => Promise<void> }) {
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const restore = async (key: string) => {
    setBusy(key)
    setErr(null)
    try {
      await onPatch(key, { removed: false })
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }
  return (
    <details className="removed-tasks">
      <summary>뺀 업무 ({removed.length})</summary>
      {err && <ErrorBox message={err} />}
      <ul>
        {removed.map((r) => (
          <li key={r.key} className="row-gap">
            <span>{r.title}</span>
            <button type="button" className="secondary" disabled={busy !== null} onClick={() => void restore(r.key)}>
              다시 넣기
            </button>
          </li>
        ))}
      </ul>
    </details>
  )
}

function TaskRow({
  task: t,
  eventDate,
  titles,
  onPatch,
}: {
  task: PlannedTask
  eventDate: string
  titles: Map<string, string>
  onPatch: (key: string, p: SchedulePatch) => Promise<void>
}) {
  const [date, setDate] = useState(t.due)
  const [memo, setMemo] = useState(t.memo)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    setDate(t.due)
    setMemo(t.memo)
  }, [t.due, t.memo])

  const run = async (p: SchedulePatch) => {
    setBusy(true)
    setErr(null)
    try {
      await onPatch(t.key, p)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const done = t.status === '완료' || t.status === '건너뜀'
  const cls = ['task', t.overdue ? 'overdue' : '', t.is_today ? 'today' : '', done ? 'done' : ''].filter(Boolean).join(' ')
  const blocked = t.blocked_by.map((k) => titles.get(k) ?? k)
  // 날짜를 직접 지정했으면 D-숫자도 실제 날짜로 다시 계산한다(원래 위치는 괄호로 함께 보인다).
  const actualOffset = t.manual ? daysBetween(eventDate, t.due) : null
  const offsetMoved = actualOffset !== null && actualOffset !== t.offset_days

  return (
    <li className={cls}>
      <div className="task-top">
        <div className="task-when">
          <span className="offset">{formatOffset(offsetMoved ? actualOffset : t.offset_days)}</span>
          {offsetMoved && <span className="orig">(원래 {formatOffset(t.offset_days)})</span>}
          <span className="due">{formatDateKo(t.due)}</span>
        </div>
        <div className="task-body">
          <div className="task-title">
            <strong>{t.title}</strong> <Badge tone={STATUS_TONE[t.status]}>{t.status}</Badge>
            {t.overdue && <Badge tone="danger">기한 지남</Badge>}
            {t.is_today && <Badge tone="today">오늘</Badge>}
            {t.human_only && <Badge tone="plain">사람 처리</Badge>}
            {t.module_name && <Badge tone="info">{t.module_name}</Badge>}
            {t.custom && <Badge tone="plain">추가 업무</Badge>}
          </div>
          {t.shifted && !t.manual && (
            <p className="small muted">주말·공휴일이라 {formatDateKo(t.nominal)}에서 옮겨짐</p>
          )}
          {t.manual && <p className="small muted">날짜 직접 지정됨 (원래 {formatDateKo(t.nominal)})</p>}
          {blocked.length > 0 && !done && (
            <p className="small warn-text">선행 업무 미완료: {blocked.join(', ')}</p>
          )}
          {t.memo && !open && <p className="small memo">메모: {t.memo}</p>}
        </div>
        <div className="task-controls">
          <label className="sr-only" htmlFor={`st-${t.key}`}>
            {t.title} 상태
          </label>
          <select id={`st-${t.key}`} value={t.status} disabled={busy} onChange={(e) => void run({ status: e.target.value as TaskStatus })}>
            {TASK_STATUSES.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          <button type="button" className="secondary small-btn toggle-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? '접기' : '날짜·메모'}
          </button>
        </div>
      </div>
      {open && (
        <div className="task-edit">
          <div className="row-gap wrap date-row">
            <label htmlFor={`d-${t.key}`}>
              날짜 직접 지정
              <input id={`d-${t.key}`} type="date" value={date} onChange={(e) => setDate(e.target.value)} />
            </label>
            <span className="hint">{date ? formatDateKo(date) : ''}</span>
            <button type="button" disabled={busy || !date || (t.manual && date === t.due)} onClick={() => void run({ manual_date: date })}>
              날짜 지정
            </button>
            {t.manual && (
              <button type="button" className="secondary" disabled={busy} onClick={() => void run({ clear_manual_date: true })}>
                계산된 날짜로 되돌리기
              </button>
            )}
          </div>
          <label htmlFor={`m-${t.key}`}>
            메모
            <textarea id={`m-${t.key}`} rows={2} value={memo} onChange={(e) => setMemo(e.target.value)} />
          </label>
          <div className="row-gap wrap">
            <button type="button" disabled={busy || memo === t.memo} onClick={() => void run({ memo })}>
              메모 저장
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() => {
                if (window.confirm(`'${t.title}' 업무를 이 행사 일정에서 뺄까요?`)) void run({ removed: true })
              }}
            >
              이 행사에서 업무 빼기
            </button>
          </div>
        </div>
      )}
      {err && (
        <p className="small error-text" role="alert">
          {err}
        </p>
      )}
    </li>
  )
}
