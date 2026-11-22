// 행사 화면 D-day 일정표의 첫 화면: 가로 타임라인(휴대폰 폭은 주 단위 세로 타임라인).
// 라이브러리 없이 CSS로 그린다. 좌표·묶음·줄 나누기는 timelineLogic.ts(순수 계산, node 시험).
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import type { PlannedTask } from '../../api'
import { Badge } from '../../components'
import { formatDateKo } from '../../format'
import {
  addDays,
  clusterTitle,
  dayDiff,
  fitTimeline,
  relLabel,
  TONE_LABEL,
  TONE_MARK,
  toneCounts,
  toneOf,
  weekGroups,
  type Cluster,
  type Tone,
} from './timelineLogic'

/** 점 아래 제목 칸 폭(px)과 줄 높이(점 26 + 제목 두 줄). */
const LABEL_PX = 104
const LANE_PX = 66
/** 그림 좌우 여백 — 맨 끝 점의 제목이 잘리지 않게 제목 폭의 반. */
const PLOT_SIDE = LABEL_PX / 2 + 4

const TONES: Tone[] = ['late', 'doing', 'todo', 'done', 'skip']

const BADGE_OF: Record<Tone, 'plain' | 'info' | 'ok' | 'danger'> = {
  done: 'ok',
  doing: 'info',
  todo: 'plain',
  late: 'danger',
  skip: 'plain',
}

export default function ScheduleTimeline({
  tasks,
  eventDate,
  today,
  pathOf,
  onShowInList,
  otherTitles = [],
}: {
  tasks: PlannedTask[]
  /** 일정표에서 숨긴·뺀 업무의 이름(앞선 업무 이름을 보일 때 쓴다). */
  otherTitles?: { key: string; title: string }[]
  eventDate: string
  today: string | null
  /** 업무의 [하러 가기] 주소(연결된 화면이 없으면 null). */
  pathOf: (t: PlannedTask) => string | null
  /** 전체 업무 표를 펴고 그 업무로 옮긴다(날짜·메모 고치기). */
  onShowInList: (key: string) => void
}) {
  // 점 아래 제목이 겹치지 않게, 화면 폭을 재서 줄을 나누고 모자라면 그림을 넓힌다(가로 스크롤)
  const boxRef = useRef<HTMLDivElement>(null)
  const [boxPx, setBoxPx] = useState(0)
  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    const measure = () => setBoxPx(Math.max(0, el.clientWidth - 2 * PLOT_SIDE))
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const { tl, widthPx } = useMemo(
    () => fitTimeline(tasks, eventDate, today, boxPx || 900, { labelPx: LABEL_PX }),
    [tasks, eventDate, today, boxPx],
  )
  const wide = boxPx > 0 && widthPx > boxPx + 1
  const weeks = useMemo(() => weekGroups(tasks, eventDate, today), [tasks, eventDate, today])
  const counts = useMemo(() => toneCounts(tasks), [tasks])
  const titles = useMemo(
    () => new Map([...otherTitles.map((o) => [o.key, o.title] as const), ...tasks.map((t) => [t.key, t.title] as const)]),
    [tasks, otherTitles],
  )
  const [sel, setSel] = useState<{ cluster: string | null; task: string | null }>({ cluster: null, task: null })

  if (tasks.length === 0) return <p className="muted">일정표에 넣은 업무가 없습니다.</p>

  const cluster = tl.clusters.find((c) => c.id === sel.cluster) ?? null
  const task = tasks.find((t) => t.key === sel.task) ?? null

  const pickCluster = (c: Cluster<PlannedTask>) => {
    if (sel.cluster === c.id && (c.tasks.length > 1 || sel.task === c.tasks[0].key)) {
      setSel({ cluster: null, task: null })
      return
    }
    setSel({ cluster: c.id, task: c.tasks.length === 1 ? c.tasks[0].key : null })
  }
  const pickTask = (key: string) => setSel({ cluster: tl.clusterOf[key] ?? null, task: key })

  const clusterLabel = (c: Cluster<PlannedTask>) =>
    c.tasks.length === 1
      ? `${relLabel(c.rel)} ${formatDateKo(c.due)} ${c.tasks[0].title} — ${TONE_LABEL[toneOf(c.tasks[0])]}`
      : `${relLabel(c.rel)} ${formatDateKo(c.due)} 업무 ${c.tasks.length}건: ${c.tasks.map((t) => t.title).join(', ')}`

  return (
    <div className="tl">
      <ul className="tl-legend small" aria-label="점 모양 뜻">
        {TONES.filter((t) => counts[t] > 0 || t !== 'skip').map((t) => (
          <li key={t}>
            <span className={`tl-mark tl-${t}`} aria-hidden="true">
              {TONE_MARK[t]}
            </span>{' '}
            {TONE_LABEL[t]} {counts[t]}
          </li>
        ))}
      </ul>

      {/* 넓은 화면: 가로 타임라인 */}
      <div className="tl-h" role="group" aria-label="가로 일정 타임라인" ref={boxRef}>
        {wide && <p className="small muted tl-scroll-hint">옆으로 밀어서 더 볼 수 있습니다.</p>}
        <div className="tl-scroll">
        <div
          className="tl-plot"
          style={{ height: `${tl.lanes * LANE_PX + 8}px`, width: wide ? `${widthPx}px` : undefined, margin: `18px ${PLOT_SIDE}px 0` }}
        >
          {tl.ticks.map((k) => (
            <span key={k.rel} className="tl-tick small" style={{ left: `${k.x}%` }} aria-hidden="true">
              {k.label}
            </span>
          ))}
          <span className="tl-line tl-event" style={{ left: `${tl.eventX}%` }} aria-hidden="true">
            <span className="tl-line-label">행사일</span>
          </span>
          {tl.todayX !== null && (
            <span className="tl-line tl-today" style={{ left: `${tl.todayX}%` }} aria-hidden="true">
              <span className="tl-line-label">오늘</span>
            </span>
          )}
          {tl.bars.map((b) => (
            <span
              key={b.key}
              className={`tl-bar${b.late ? ' tl-bar-late' : ''}`}
              style={{ left: `${b.fromX}%`, width: `${Math.max(0, b.toX - b.fromX)}%`, top: `${b.lane * LANE_PX + 19}px` }}
              aria-hidden="true"
            />
          ))}
          {tl.clusters.map((c) => (
            <span key={`l-${c.id}`} className="tl-label-wrap">
            <button
              type="button"
              className={`tl-dot tl-${c.tone}${sel.cluster === c.id ? ' is-sel' : ''}`}
              style={{ left: `${c.x}%`, top: `${c.lane * LANE_PX + 6}px` }}
              aria-label={clusterLabel(c)}
              aria-pressed={sel.cluster === c.id}
              title={clusterLabel(c)}
              onClick={() => pickCluster(c)}
            >
              <span aria-hidden="true">{TONE_MARK[c.tone]}</span>
              {c.tasks.length > 1 && (
                <span className="tl-more" aria-hidden="true">
                  +{c.tasks.length - 1}
                </span>
              )}
            </button>
            <span
              className={`tl-label${sel.cluster === c.id ? ' is-sel' : ''}${c.tone === 'late' ? ' is-late' : ''}`}
              style={{ left: `${c.x}%`, top: `${c.lane * LANE_PX + 36}px`, width: `${LABEL_PX}px` }}
              aria-hidden="true"
              onClick={() => pickCluster(c)}
            >
              {clusterTitle(c)}
            </span>
            </span>
          ))}
        </div>
        </div>
        <p className="small muted tl-range" style={{ marginTop: "4px" }}>
          {relLabel(tl.range.from)}({formatDateKo(addDays(eventDate, tl.range.from), false)}) ~ {relLabel(tl.range.to)}(
          {formatDateKo(addDays(eventDate, tl.range.to), false)}) · 선은 앞선 업무의 기한에서 이 업무의 기한까지입니다.
        </p>
      </div>

      {/* 휴대폰 폭: 주 단위 세로 타임라인 */}
      <ol className="tl-v" aria-label="주 단위 일정">
        {weeks.map((w) => (
          <li key={w.id} className={`tl-week${w.hasToday ? ' has-today' : ''}${w.hasEvent ? ' has-event' : ''}`}>
            <div className="tl-week-head small">
              <strong>{w.label}</strong> <span className="muted">{formatDateKo(w.startDate, false)} ~ {formatDateKo(w.endDate, false)}</span>
              {w.hasToday && <Badge tone="today">오늘</Badge>}
              {w.hasEvent && <Badge tone="info">행사 주</Badge>}
            </div>
            {w.tasks.length === 0 && <p className="small muted">이번 주에는 기한인 업무가 없습니다.</p>}
            <ul className="plain-list">
              {w.tasks.map((t) => {
                const tone = toneOf(t)
                return (
                  <li key={t.key}>
                    <button
                      type="button"
                      className={`tl-row${sel.task === t.key ? ' is-sel' : ''}`}
                      aria-pressed={sel.task === t.key}
                      onClick={() => (sel.task === t.key ? setSel({ cluster: null, task: null }) : pickTask(t.key))}
                    >
                      <span className={`tl-mark tl-${tone}`} aria-hidden="true">
                        {TONE_MARK[tone]}
                      </span>
                      <span className="tl-row-title">{t.title}</span>
                      <span className="small muted">
                        {relLabel(dayDiff(eventDate, t.due))} · {TONE_LABEL[tone]}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </li>
        ))}
      </ol>

      {cluster && cluster.tasks.length > 1 && (
        <div className="tl-pick" role="group" aria-label={`${formatDateKo(cluster.due)} 업무`}>
          <p className="small">
            <strong>{formatDateKo(cluster.due)}</strong> ({relLabel(cluster.rel)}) 업무 {cluster.tasks.length}건 — 하나를 고르세요
          </p>
          <div className="row-gap wrap">
            {cluster.tasks.map((t) => (
              <button
                key={t.key}
                type="button"
                className={`secondary small-btn${sel.task === t.key ? ' is-sel' : ''}`}
                aria-pressed={sel.task === t.key}
                onClick={() => pickTask(t.key)}
              >
                <span aria-hidden="true">{TONE_MARK[toneOf(t)]} </span>
                {t.title}
              </button>
            ))}
          </div>
        </div>
      )}

      {task && <TaskSummary task={task} eventDate={eventDate} titles={titles} path={pathOf(task)} onShowInList={onShowInList} />}
    </div>
  )
}

function TaskSummary({
  task: t,
  eventDate,
  titles,
  path,
  onShowInList,
}: {
  task: PlannedTask
  eventDate: string
  titles: Map<string, string>
  path: string | null
  onShowInList: (key: string) => void
}) {
  const tone = toneOf(t)
  // 이름을 모르는 업무 key는 글자로 내보이지 않는다
  const deps = (t.depends_on ?? []).flatMap((k) => titles.get(k) ?? [])
  const blocked = (t.blocked_by ?? []).flatMap((k) => titles.get(k) ?? [])
  return (
    <div className="tl-summary" role="region" aria-label={`${t.title} 요약`} aria-live="polite">
      <div className="task-title">
        <strong>{t.title}</strong> <Badge tone={BADGE_OF[tone]}>{TONE_LABEL[tone]}</Badge>
        {t.is_today && <Badge tone="today">오늘</Badge>}
        {t.module_name && <Badge tone="info">{t.module_name}</Badge>}
      </div>
      <p className="small">
        기한 {formatDateKo(t.due)} ({relLabel(dayDiff(eventDate, t.due))})
        {deps.length > 0 && ` · 앞선 업무: ${deps.join(', ')}`}
      </p>
      {blocked.length > 0 && tone !== 'done' && tone !== 'skip' && (
        <p className="small warn-text">앞선 업무가 아직 안 끝났습니다: {blocked.join(', ')}</p>
      )}
      {t.memo && <p className="small memo">메모: {t.memo}</p>}
      <div className="row-gap wrap">
        {path && (
          <Link className="button small-btn" to={path}>
            하러 가기
          </Link>
        )}
        <button type="button" className="secondary small-btn" onClick={() => onShowInList(t.key)}>
          상태·날짜·메모 고치기
        </button>
      </div>
    </div>
  )
}
