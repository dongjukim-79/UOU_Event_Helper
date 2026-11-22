import { Fragment, useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  api,
  DOC_MODULE_LABELS,
  DOC_MODULES,
  errorMessage,
  isDocScreen,
  isJobFinished,
  jobBadgeText,
  jobStatusText,
  moduleScreenPath,
  TASK_STATUSES,
  type ArtifactView,
  type DocModuleId,
  type EventDetail,
  type GenerateAllView,
  type JobView,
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
import { AiConsole, AiElapsed } from '../components/AiConsole'
import { pickConsoleJob } from '../components/aiConsoleLogic'
import { LeaveGuardDialog, useLeaveGuard } from '../hooks/useLeaveGuard'
import { ConfirmDialog } from './stage5/common'
import { genAllTargets, lateStartTasks } from './eventFormLogic'
import Stage3ModuleCard, { PrivacyAlertCard } from './stage3/ModuleCard'
import PromoModuleCard from './stage4/PromoModuleCard'
import AttendeeModuleCard from './stage5/AttendeeModuleCard'
import AccountingModuleCard from './stage6/AccountingModuleCard'
import PreviousRetroCard from './stage7/PreviousRetroCard'
import RetroModuleCard from './stage7/RetroModuleCard'
import ScheduleTimeline from './event/ScheduleTimeline'
import { focusEmptyText } from './event/timelineLogic'
import { buildSteps, currentStep, taskBadge, taskTraits, type StepModule } from './event/stepsLogic'
import './doc/doc.css'
import { cardText, shownOnEvent } from '../components/changeLogic'
import { datePart, daysBetween, formatDateKo, formatDDay, formatOffset, formatWon, timePart } from '../format'

const DOC_MODULE_SET: ReadonlySet<string> = new Set<string>(DOC_MODULES)

// 명단·개인정보 API를 여는 모듈(backend registry.ROSTER_MODULES). 하나라도 열리면 개인정보 카드를 보인다.
const ROSTER_MODULE_SET: ReadonlySet<string> = new Set(['roster', 'nameplate', 'signin_paper', 'seating', 'parking', 'notice'])

function isDocModule(id: string): id is DocModuleId {
  return DOC_MODULE_SET.has(id)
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
  // 저장하지 않은 업무 메모(업무 key) — 있으면 떠나기 전에 묻는다. 메모 칸을 벗어나면 저절로 저장한다
  const [dirtyMemos, setDirtyMemos] = useState<ReadonlySet<string>>(new Set())
  const guard = useLeaveGuard(dirtyMemos.size > 0)
  const markMemo = useCallback((key: string, dirty: boolean) => {
    setDirtyMemos((prev) => {
      if (prev.has(key) === dirty) return prev
      const next = new Set(prev)
      if (dirty) next.add(key)
      else next.delete(key)
      return next
    })
  }, [])
  // 메모 칸을 벗어나며 링크를 누르면 저절로 저장이 먼저 시작된다 — 저장이 끝나 고친 메모가 없어지면 묻던 창을 닫고 그대로 이동한다
  const { pending: leavePending, leave: leaveNow } = guard
  useEffect(() => {
    if (leavePending !== null && dirtyMemos.size === 0) leaveNow()
  }, [leavePending, dirtyMemos, leaveNow])
  const navigate = useNavigate()
  const [trashOpen, setTrashOpen] = useState(false)
  const [trashBusy, setTrashBusy] = useState(false)
  const [trashErr, setTrashErr] = useState<string | null>(null)
  // 전체 업무 표(접이식) — 타임라인의 [상태·날짜·메모 고치기]가 펴고 그 업무로 옮긴다
  const [listOpen, setListOpen] = useState(false)
  const [folderBusy, setFolderBusy] = useState(false)
  const [folderErr, setFolderErr] = useState<string | null>(null)
  // 단계 카드의 '문서별로 보기' 펼침(누르지 않은 단계는 지금 할 단계만 펼친다)
  const [openSteps, setOpenSteps] = useState<Record<number, boolean>>({})

  const openFolder = async () => {
    setFolderBusy(true)
    setFolderErr(null)
    try {
      const r = await api.openFolder({ eventId: id })
      if (!r.ok) setFolderErr(r.error ?? '폴더를 열지 못했습니다.')
    } catch (e) {
      setFolderErr(errorMessage(e))
    } finally {
      setFolderBusy(false)
    }
  }

  /** 전체 업무 표를 펴고 그 업무의 상태 칸으로 초점을 옮긴다. */
  const showInList = (key: string) => {
    setListOpen(true)
    requestAnimationFrame(() => {
      const row = document.getElementById(`task-${key}`)
      row?.scrollIntoView({ block: 'center', behavior: 'smooth' })
      document.getElementById(`st-${key}`)?.focus({ preventScroll: true })
    })
  }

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

  /** 만들기 전에 지난 업무를 한꺼번에 완료·건너뜀으로. */
  const bulk = async (keys: string[], status: TaskStatus) => {
    setSchedule(await api.bulkPatchTasks(id, keys, status))
  }

  const trash = async () => {
    setTrashBusy(true)
    setTrashErr(null)
    try {
      await api.trashEvent(id)
      navigate('/', { replace: true })
    } catch (e) {
      setTrashErr(errorMessage(e))
    } finally {
      setTrashBusy(false)
    }
  }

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
  // 미리 써 보기로 연(공개 전) 모듈은 카드 위에 표시를 단다 — 정식 공개 모듈과 구별되게
  const card = (m: ModuleView, inUse: boolean) =>
    m.preview ? (
      <Fragment key={m.id}>
        <p className="small preview-note">
          <Badge tone="warn">미리 써 보기</Badge> {m.name} — 완성 전 기능이라 화면·저장 방식이 바뀔 수 있습니다
        </p>
        {cardOf(m, inUse)}
      </Fragment>
    ) : (
      cardOf(m, inUse)
    )
  const cardOf = (m: ModuleView, inUse: boolean) =>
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
  // 모듈 카드 [열기]·단계 카드 큰 버튼·업무 [하러 가기]가 함께 쓰는 주소. 열린 화면이 없으면 null
  const modulePath = (m: ModuleView): string | null =>
    moduleScreenPath(id, m) ?? (isDocScreen(m) ? `/events/${encodeURIComponent(id)}/docs/${encodeURIComponent(m.id)}` : null)
  const taskPath = (t: PlannedTask): string | null => {
    const m = t.module ? modules.find((x) => x.id === t.module) : undefined
    if (!m || !m.implemented) return null
    return modulePath(m)
  }
  // 단계 카드(STEP 1~5): 보이는 모듈을 등록부 stage로 묶는다. 확인할 곳 = 대조 오류 + 바뀜 표시(주의는 문서 카드에서만 보인다)
  const stepMods: StepModule[] = enabledModules.map((m) => {
    const a = artifactOf(m.id)
    return {
      id: m.id,
      name: m.name,
      stage: m.stage,
      implemented: m.implemented,
      doc: isDocScreen(m),
      made: !!a,
      running: !!jobOf(m.id),
      issues: (a?.finding_counts?.['오류'] ?? 0) + (cardText(a?.changes) ? 1 : 0),
      href: m.implemented ? modulePath(m) : null,
    }
  })
  const steps = buildSteps(stepMods)
  const nowStep = currentStep(steps)
  const genTargets = genAllTargets(modules, ev.modules)
  const genAll = (
    <GenerateAllPanel
      eventId={id}
      jobs={jobs}
      nameOf={moduleName}
      onJobs={addJobs}
      targets={genTargets}
      hasArtifact={(mid) => !!artifactOf(mid)}
      editedArtifact={(mid) => !!artifactOf(mid)?.user_edited}
      loaded={modules.length > 0}
    />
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
          <div className="row-gap wrap">
            <button type="button" className="secondary small-btn" disabled={folderBusy} onClick={() => void openFolder()}>
              {folderBusy ? '여는 중…' : '행사 폴더 열기'}
            </button>
            {folderErr && (
              <span className="small error-text" role="alert">
                {folderErr}
              </span>
            )}
          </div>
        </div>
        <div className="row-gap wrap">
          {schedule && <span className="dday">{formatDDay(schedule.d_day)}</span>}
          <Link className="button secondary" to={`/events/${encodeURIComponent(id)}/edit`}>
            기본정보 수정
          </Link>
          <Link className="button secondary" to={`/events/new?from=${encodeURIComponent(id)}`}>
            복제해 새 행사
          </Link>
        </div>
      </div>
      <ConfirmDialog
        open={trashOpen}
        title="이 행사를 지울까요?"
        confirmLabel={trashBusy ? '지우는 중…' : '행사 지우기'}
        danger
        busy={trashBusy}
        onConfirm={() => void trash()}
        onCancel={() => {
          setTrashOpen(false)
          setTrashErr(null)
        }}
      >
        <p className="small">
          '{ev.title}' 행사를 목록에서 뺍니다. 이 행사의 폴더는 지우지 않고 행사 폴더 안의 '지운 행사' 폴더로 옮깁니다(문서·명단 등 안의 파일도
          그대로 옮겨집니다).
        </p>
        <p className="small">잘못 지웠으면 행사 목록 아래 '지운 행사'에서 [되돌리기]를 누르면 다시 살아납니다.</p>
        {trashErr && <ErrorBox message={trashErr} />}
      </ConfirmDialog>
      <LeaveGuardDialog guard={guard} saveLabel="메모 저장" what="적고 있던 업무 메모 내용" />

      {retroEnabled && <PreviousRetroCard eventId={id} onScheduleChange={() => void loadSchedule()} />}
      {/* 볼 항목이 있을 때만 왼쪽 띠를 그린다 — 빈 상태에서 띠가 장식으로 남지 않게 */}
      <section className={`card${focusTasks.length > 0 ? ' focus' : ''}`} aria-labelledby="focus-h">
        <h2 id="focus-h">오늘 할 일·기한 지남</h2>
        {scheduleError && <ErrorBox message={scheduleError} />}
        {schedule && focusTasks.length === 0 && <p className="muted">{focusEmptyText(lateStartTasks(schedule.tasks).length)}</p>}
        {focusTasks.length > 0 && (
          <ul className="focus-list focus-rows">
            {focusTasks.map((t) => (
              <FocusRow key={t.key} task={t} path={taskPath(t)} onPatch={patch} onShowInList={showInList} />
            ))}
          </ul>
        )}
      </section>
      <PrivacyAlertCard eventId={id} enabled={rosterEnabled} />

      {modules.length === 0 && <p className="muted small">문서·기능 목록을 불러오지 못했습니다.</p>}
      {/* 글 문서를 하나도 고르지 않았으면 단계 1이 없으니, 문서를 고르라는 안내만 따로 보인다 */}
      {modules.length > 0 && !steps.some((s) => s.n === 1) && genAll}
      {steps.length > 0 && (
        <ol className="step-flow" aria-label="단계">
          {steps.map((st) => {
            const open = openSteps[st.n] ?? st.n === nowStep
            const stepModules = st.moduleIds.map((mid) => enabledModules.find((m) => m.id === mid)).filter((m): m is ModuleView => !!m)
            return (
              <li key={st.n} className={`card step-card${st.n === nowStep ? ' is-now' : ''}${st.done ? ' is-done' : ''}`}>
                <div className="step-head">
                  <span className="step-num" aria-hidden="true">
                    STEP {st.n}
                  </span>
                  <div className="step-text">
                    <h2 className="step-title">
                      <span className="sr-only">{st.n}단계 </span>
                      {st.title}
                    </h2>
                    <p className="small muted step-blurb">{st.blurb}</p>
                    <p className="small step-status">
                      {st.done && <Badge tone="ok">다 됨</Badge>} {st.status}
                    </p>
                  </div>
                  {st.action && st.action.href && (
                    <Link className={`button step-go${st.done ? ' secondary' : ''}`} to={st.action.href}>
                      {st.action.label}
                    </Link>
                  )}
                </div>
                {st.n === 1 && genTargets.length > 0 && genAll}
                <details
                  className="step-body"
                  open={open}
                  onToggle={(e) => {
                    const v = (e.currentTarget as HTMLDetailsElement).open
                    if (v !== open) setOpenSteps((o) => ({ ...o, [st.n]: v }))
                  }}
                >
                  <summary>
                    {st.n === 1 ? '문서별로 보기' : '기능별로 보기'} ({stepModules.length})
                  </summary>
                  <div className="step-modules">{stepModules.map((m) => card(m, true))}</div>
                </details>
              </li>
            )
          })}
        </ol>
      )}

      <section className="card" aria-labelledby="sched-h">
        <h2 id="sched-h">D-day 일정표</h2>
        <p className="small muted">점을 누르면 그 업무를 보고 바로 하러 갈 수 있습니다. 오늘 할 일은 위 칸에 모았고, 여기서는 색으로만 표시합니다.</p>
        <details className="more-help small muted">
          <summary>자세히</summary>
          <p>
            주말·공휴일에 떨어지는 날짜는 행사 전 업무는 앞 평일로, 행사 뒤 업무는 다음 평일로 옮깁니다. 앞선 업무가 안 끝나도 알려 주기만 하고
            막지 않습니다. 같은 날 업무가 여럿이면 점 하나에 '+숫자'로 묶어 보입니다.
          </p>
        </details>
        {schedule && schedule.uncovered_years.length > 0 && (
          <p className="small warn-text">
            {schedule.uncovered_years.join('·')}년 공휴일은 아직 앱에 들어 있지 않아 주말만 피했습니다. 앱을 새 판으로 바꾸면 그해 공휴일이 더해집니다.
          </p>
        )}
        {!schedule && !scheduleError && <p className="muted">불러오는 중…</p>}
        {schedule && <LateStartNotice tasks={schedule.tasks} onBulk={bulk} />}
        {schedule && (
          <ScheduleTimeline
            tasks={schedule.tasks}
            eventDate={datePart(ev.starts_at)}
            today={schedule.today}
            pathOf={taskPath}
            onShowInList={showInList}
            otherTitles={[...schedule.removed, ...(schedule.hidden ?? [])]}
          />
        )}
        {schedule && (
          <details className="task-table" open={listOpen} onToggle={(e) => setListOpen((e.currentTarget as HTMLDetailsElement).open)}>
            <summary>전체 업무 표로 보기 ({schedule.tasks.length})</summary>
            <ol className="task-list">
              {schedule.tasks.map((t) => (
                <TaskRow
                  key={t.key}
                  task={t}
                  eventDate={datePart(ev.starts_at)}
                  titles={titles}
                  path={taskPath(t)}
                  onPatch={patch}
                  onDirty={markMemo}
                />
              ))}
            </ol>
          </details>
        )}
        {schedule && schedule.removed.length > 0 && <RemovedTasks removed={schedule.removed} onPatch={patch} />}
        {schedule && (schedule.hidden?.length ?? 0) > 0 && (
          <details className="removed-tasks">
            <summary>고르지 않은 문서·기능의 업무 ({schedule.hidden?.length})</summary>
            <p className="small muted">
              고르지 않은 문서·기능의 업무라 숨겼습니다. [기본정보 수정]의 '만들 문서 고르기'에서 고르면 다시 나오고, 적어 둔 메모·완료 표시는 그대로
              남습니다.
            </p>
            <ul>
              {schedule.hidden?.map((h) => (
                <li key={h.key} className="small">
                  {h.title}
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>

      {otherModules.length > 0 && (
        <details className="card other-modules">
          <summary>고르지 않은 문서·기능 ({otherModules.length})</summary>
          <p className="small muted">쓰려면 [기본정보 수정]의 '만들 문서 고르기'에서 고르세요. 고르면 위 단계 카드에 들어갑니다.</p>
          <div className="step-modules">{otherModules.map((m) => card(m, false))}</div>
        </details>
      )}

      <section className="card danger-zone" aria-labelledby="danger-h">
        <h2 id="danger-h">위험 구역</h2>
        <p className="small muted">행사를 목록에서 뺍니다. 폴더는 '지운 행사'로 옮겨 두니 행사 목록 아래에서 되돌릴 수 있습니다.</p>
        <button type="button" className="danger" onClick={() => setTrashOpen(true)}>
          행사 지우기
        </button>
      </section>
    </div>
  )
}

/**
 * 6종 모두 만들기(설계 7-4).
 * 받은 작업은 목록으로 진행을 보이고, 건너뛴 문서는 이유를 보인다.
 */
function GenerateAllPanel({
  eventId,
  jobs,
  nameOf,
  onJobs,
  targets,
  hasArtifact,
  editedArtifact,
  loaded,
}: {
  eventId: string
  jobs: JobView[]
  nameOf: (moduleId: string) => string
  onJobs: (jobs: JobView[]) => void
  targets: DocModuleId[] // 이 행사에서 고른 열린 글 문서(만드는 순서)
  hasArtifact: (moduleId: string) => boolean
  editedArtifact: (moduleId: string) => boolean
  loaded: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [result, setResult] = useState<GenerateAllView | null>(null)
  const [confirm, setConfirm] = useState(false)

  // 이번에 받은 작업만 진행 목록에 보인다(최신 상태는 행사 화면의 폴링 결과에서 읽는다)
  const batch = (result?.jobs ?? []).map((j) => jobs.find((x) => x.id === j.id) ?? j)
  const running = batch.some((j) => !isJobFinished(j))
  const consoleJob = pickConsoleJob(batch) // 지금 AI가 쓰는 문서 하나의 작업 화면
  const skipped = Object.entries(result?.skipped ?? {})

  const existing = targets.filter(hasArtifact)
  const edited = existing.filter(editedArtifact)

  const start = async () => {
    setConfirm(false)
    setBusy(true)
    setErr(null)
    try {
      // 이 행사에서 고른 문서만 만든다(고르지 않은 문서는 보내지 않는다)
      const r = await api.generateAll(eventId, { modules: targets })
      setResult(r)
      if (r.jobs.length > 0) onJobs(r.jobs)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  if (loaded && targets.length === 0 && !result) {
    return (
      <section className="card gen-all" aria-labelledby="gen-all-h">
        <h2 id="gen-all-h">문서 한꺼번에 만들기</h2>
        <p className="small muted">
          이 행사에서 고른 글 문서(계획서·예산표·협조 공문·장소 확보·시나리오·보도자료)가 없습니다. 문서를 만들려면 [기본정보 수정]의 '만들 문서
          고르기'에서 문서를 고르세요.
        </p>
        <Link className="button secondary small-btn" to={`/events/${encodeURIComponent(eventId)}/edit`}>
          기본정보 수정
        </Link>
      </section>
    )
  }
  const label = targets.length === 6 ? '6종 모두 만들기' : `고른 문서 ${targets.length}개 만들기`

  return (
    <section className="gen-all gen-all-inline" aria-labelledby="gen-all-h">
      <h3 id="gen-all-h">문서 한꺼번에 만들기</h3>
      <p className="small muted">
        이 행사에서 고른 문서({targets.map(nameOf).join(', ')})를 AI로 한꺼번에 만듭니다.
        {targets.length > 1 && ' 예산표 → 계획서 → 계획서를 읽는 문서 순으로 줄을 세웁니다.'}
      </p>
      {/* 단계 카드의 큰 버튼(하나씩 만들기)과 겹치지 않게 보조 버튼으로 둔다 */}
      <button type="button" className="secondary" disabled={busy || running || targets.length === 0} onClick={() => setConfirm(true)}>
        {busy ? '보내는 중…' : running ? '만드는 중…' : label}
      </button>
      <ConfirmDialog
        open={confirm}
        title={`문서 ${targets.length}개를 AI로 만들까요?`}
        confirmLabel="만들기 시작"
        onConfirm={() => void start()}
        onCancel={() => setConfirm(false)}
      >
        <p className="small">만들 문서: {targets.map(nameOf).join(', ')}</p>
        <p className="small">
          문서마다 AI를 불러 초안을 씁니다. 모두 끝나려면 몇 분 걸리고, 그만큼 AI 사용량이 듭니다. 만드는 동안 다른 화면으로 가도 계속 만듭니다.
        </p>
        {existing.length > 0 ? (
          <p className="small">
            이미 원고가 있는 문서 {existing.length}개({existing.map(nameOf).join(', ')}):
            {edited.length > 0
              ? ` 직접 고친 원고(${edited.map(nameOf).join(', ')})는 그대로 두고 새 초안이 있다고 알려 드립니다. 고치지 않은 원고는 새 초안으로 바뀝니다.`
              : ' 고치지 않은 원고라 새 초안으로 바뀝니다.'}{' '}
            이전 초안은 문서 화면의 지난 초안에서 다시 볼 수 있습니다.
          </p>
        ) : (
          <p className="small muted">아직 만든 원고가 없어 모두 새로 만듭니다.</p>
        )}
      </ConfirmDialog>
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
              <span className={`small${j.state === 'failed' ? ' error-text' : ' muted'} gen-all-step`}>
                {jobBadgeText(j)}
                <AiElapsed job={j} />
              </span>
            </li>
          ))}
        </ul>
      )}
      {consoleJob && <AiConsole job={consoleJob} title={nameOf(consoleJob.module_id)} />}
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
 * 만들기·내보내기는 문서 화면에서 한다.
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

/** 오늘 할 일·기한 지남 한 줄: 배지 하나 + [하러 가기](연결 화면이 있을 때) + [완료로 표시] + 날짜·메모(전체 업무 표로). */
function FocusRow({
  task: t,
  path,
  onPatch,
  onShowInList,
}: {
  task: PlannedTask
  path: string | null
  onPatch: (key: string, p: SchedulePatch) => Promise<void>
  onShowInList: (key: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const badge = taskBadge(t)
  const markDone = async () => {
    setBusy(true)
    setErr(null)
    try {
      await onPatch(t.key, { status: '완료' })
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <li className="focus-row">
      <div className="focus-what">
        <Badge tone={badge.tone}>{badge.text}</Badge> <strong>{t.title}</strong>{' '}
        <span className="small muted">{formatDateKo(t.due)}</span>
      </div>
      <div className="focus-actions row-gap wrap">
        {path && (
          <Link className="button small-btn" to={path} aria-label={`${t.title} 하러 가기`}>
            하러 가기
          </Link>
        )}
        <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void markDone()}>
          {busy ? '바꾸는 중…' : '완료로 표시'}
        </button>
        <button type="button" className="secondary small-btn" onClick={() => onShowInList(t.key)} aria-label={`${t.title} 상태·날짜·메모 고치기`}>
          표에서 고치기
        </button>
      </div>
      {err && (
        <p className="small error-text" role="alert">
          {err}
        </p>
      )}
    </li>
  )
}

/** 만들기 전에 이미 기한이 지난 업무 묶음 — 늦게 만든 행사에서 하나씩 바꾸지 않고 한꺼번에 처리한다. */
function LateStartNotice({ tasks, onBulk }: { tasks: PlannedTask[]; onBulk: (keys: string[], status: TaskStatus) => Promise<void> }) {
  const late = lateStartTasks(tasks)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  if (late.length === 0) return null
  const run = async (status: TaskStatus) => {
    setBusy(true)
    setErr(null)
    try {
      await onBulk(
        late.map((t) => t.key),
        status,
      )
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="notice late-start" role="status">
      <strong>만들기 전 지난 업무 {late.length}건 — 행사를 만들기 전에 이미 날짜가 지났습니다</strong>
      <p className="small">이미 한 일이면 한꺼번에 완료로, 하지 않을 일이면 건너뜀으로 표시하세요.</p>
      <details>
        <summary className="small">자세히·업무 보기</summary>
        <p className="small muted">
          늦게 만든 행사라 '기한 지남'으로 세지 않고 일정표에서 '만들기 전 지난 업무'로 따로 셉니다. 하나씩 바꾸려면 아래 '전체 업무 표로 보기'에서 상태를 고르세요.
        </p>
        <ul className="small">
          {late.map((t) => (
            <li key={t.key}>
              {t.title} ({formatDateKo(t.due)})
            </li>
          ))}
        </ul>
      </details>
      <div className="notice-actions row-gap wrap">
        <button type="button" disabled={busy} onClick={() => void run('완료')}>
          모두 완료로 표시
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void run('건너뜀')}>
          모두 건너뜀으로 표시
        </button>
      </div>
      {err && <ErrorBox message={err} />}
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
  path,
  onPatch,
  onDirty,
}: {
  task: PlannedTask
  eventDate: string
  titles: Map<string, string>
  path: string | null
  onPatch: (key: string, p: SchedulePatch) => Promise<void>
  onDirty: (key: string, dirty: boolean) => void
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

  const memoDirty = memo !== t.memo
  useEffect(() => {
    onDirty(t.key, memoDirty)
  }, [t.key, memoDirty, onDirty])
  useEffect(() => () => onDirty(t.key, false), [t.key, onDirty])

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
  const badge = taskBadge(t)
  const traits = taskTraits(t)
  const cls = ['task', t.overdue ? 'overdue' : '', t.is_today ? 'today' : '', done ? 'done' : ''].filter(Boolean).join(' ')
  // 메모 칸을 벗어나면 저절로 저장한다(버튼을 누르지 않고 다른 화면으로 가도 사라지지 않게)
  const saveMemoOnBlur = () => {
    if (memoDirty && !busy) void run({ memo })
  }
  const blocked = t.blocked_by.map((k) => titles.get(k) ?? k)
  // 날짜를 직접 지정했으면 D-숫자도 실제 날짜로 다시 계산한다(원래 위치는 괄호로 함께 보인다).
  const actualOffset = t.manual ? daysBetween(eventDate, t.due) : null
  const offsetMoved = actualOffset !== null && actualOffset !== t.offset_days

  return (
    <li className={cls} id={`task-${t.key}`}>
      <div className="task-top">
        <div className="task-when">
          <span className="offset">{formatOffset(offsetMoved ? actualOffset : t.offset_days)}</span>
          {offsetMoved && <span className="orig">(원래 {formatOffset(t.offset_days)})</span>}
          <span className="due">{formatDateKo(t.due)}</span>
        </div>
        <div className="task-body">
          {/* 배지는 상태+기한 하나만. 사람 처리·연결 문서·추가 업무·날짜 옮김은 [날짜·메모]를 펼치면 보인다 */}
          <div className="task-title">
            <strong>{t.title}</strong> <Badge tone={badge.tone}>{badge.text}</Badge>
          </div>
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
          {path && !done && (
            <Link className="button small-btn" to={path} aria-label={`${t.title} 하러 가기`}>
              하러 가기
            </Link>
          )}
          <button type="button" className="secondary small-btn toggle-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? '접기' : '날짜·메모'}
          </button>
        </div>
      </div>
      {open && (
        <div className="task-edit">
          {traits && <p className="small muted">{traits}</p>}
          {t.shifted && !t.manual && <p className="small muted">주말·공휴일이라 {formatDateKo(t.nominal)}에서 옮겨짐</p>}
          {t.manual && <p className="small muted">날짜 직접 지정됨 (원래 {formatDateKo(t.nominal)})</p>}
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
            <textarea id={`m-${t.key}`} rows={2} value={memo} onChange={(e) => setMemo(e.target.value)} onBlur={saveMemoOnBlur} />
          </label>
          <p className="small muted" aria-live="polite">
            {busy ? '저장 중…' : memoDirty ? '저장 안 됨 — 칸을 벗어나면 저절로 저장합니다' : '메모는 칸을 벗어나면 저절로 저장합니다'}
          </p>
          <div className="row-gap wrap">
            <button type="button" disabled={busy || !memoDirty} onClick={() => void run({ memo })}>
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
