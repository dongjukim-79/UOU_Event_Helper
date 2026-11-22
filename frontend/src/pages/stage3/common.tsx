// 3단계 화면 공용 부품(stage3-design 7-3). 화면 갈래 A(명단·출석·개인정보)와 B(인쇄·자리배치·주차·안내)가 함께 쓴다.
// - 머리(행사로 돌아가기·제목·배지), 3열 배치(왼쪽 설정·가운데·오른쪽 검사 판)
// - 불러오기 훅(useLoad), 모듈 열림(useModule), 행사 제목(useEventTitle)
// - 검사 판·개수 배지, 공유 폴더 경고, 409 충돌 안내, 작업 진행 한 줄, 복사 단추, 빈 페이지 자리
// 명단 값은 화면 상태에만 둔다 — localStorage·주소(URL)·console에 남기지 않는다.
import { useCallback, useEffect, useRef, useState, type DependencyList, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  copyText,
  errorMessage,
  isJobFinished,
  isModuleClosed,
  jobBadgeText,
  type Finding,
  type JobView,
  type ModuleView,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { AiConsole, AiElapsed } from '../../components/AiConsole'
import './stage3.css'

// ---- 경로 ---------------------------------------------------------------------------

export function eventHref(eventId: string): string {
  return `/events/${encodeURIComponent(eventId)}`
}

// ---- 불러오기 -----------------------------------------------------------------------

export interface LoadState<T> {
  data: T | null
  error: unknown
  loading: boolean
  /** 다시 읽는다. 읽은 값을 돌려준다(실패하면 null). */
  reload: () => Promise<T | null>
  /** 저장 응답 등으로 받은 새 값을 바로 넣는다. */
  setData: (v: T | null) => void
}

/**
 * 화면을 열 때 한 번 읽고, reload로 다시 읽는다. deps가 바뀌면 새로 읽는다.
 * 늦게 온 옛 응답이 새 값을 덮지 않게 마지막 요청만 반영한다.
 */
export function useLoad<T>(loader: () => Promise<T>, deps: DependencyList): LoadState<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [loading, setLoading] = useState(true)
  const seq = useRef(0)
  const loaderRef = useRef(loader)
  loaderRef.current = loader

  const reload = useCallback(async () => {
    const my = ++seq.current
    setLoading(true)
    try {
      const v = await loaderRef.current()
      if (my === seq.current) {
        setData(v)
        setError(null)
      }
      return v
    } catch (e) {
      if (my === seq.current) setError(e)
      return null
    } finally {
      if (my === seq.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    setData(null)
    void reload()
    // deps는 부르는 쪽이 정한다(행사 id 등)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  return { data, error, loading, reload, setData }
}

/** GET /api/modules에서 모듈 하나. 못 읽으면 null(화면은 API 응답으로 판단한다). */
export function useModule(moduleId: string): ModuleView | null {
  const [m, setM] = useState<ModuleView | null>(null)
  useEffect(() => {
    let alive = true
    api
      .getModules()
      .then((list) => {
        if (alive) setM(list.find((x) => x.id === moduleId) ?? null)
      })
      .catch(() => {
        if (alive) setM(null)
      })
    return () => {
      alive = false
    }
  }, [moduleId])
  return m
}

/** 머리의 '← 행사 이름' 링크용. 못 읽으면 null. */
export function useEventTitle(eventId: string): string | null {
  const [title, setTitle] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    api
      .getEvent(eventId)
      .then((d) => {
        if (alive) setTitle(d.event.title)
      })
      .catch(() => {
        if (alive) setTitle(null)
      })
    return () => {
      alive = false
    }
  }, [eventId])
  return title
}

// ---- 머리·배치 -----------------------------------------------------------------------

/**
 * 3단계 화면 틀: 행사로 돌아가기 링크, 제목, 배지, 오른쪽 단추. children은 그 아래.
 * 문서 화면(DocPage)과 같은 .page-head 모양을 쓴다.
 */
export function Stage3Page({
  eventId,
  title,
  badges,
  actions,
  children,
}: {
  eventId: string
  title: string
  badges?: ReactNode
  actions?: ReactNode
  children: ReactNode
}) {
  const eventTitle = useEventTitle(eventId)
  return (
    <div className="page s3-page">
      <div className="page-head">
        <div>
          <p className="small s3-back">
            <Link to={eventHref(eventId)}>← {eventTitle ?? '행사'}</Link>
          </p>
          <h1>{title}</h1>
          {badges && <div className="s3-badges">{badges}</div>}
        </div>
        {actions && <div className="row-gap wrap">{actions}</div>}
      </div>
      {children}
    </div>
  )
}

/**
 * 왼쪽 설정 · 가운데 · 오른쪽 검사 판(인쇄·자리배치 7-3 4·5). left를 빼면 두 열.
 * 좁은 화면(860px 이하)은 한 줄로 쌓인다.
 */
export function Stage3Columns({ left, children, right }: { left?: ReactNode; children: ReactNode; right?: ReactNode }) {
  return (
    <div className={`s3-cols${left ? '' : ' no-left'}`}>
      {left && <div className="s3-left">{left}</div>}
      <div className="s3-center">{children}</div>
      {right && (
        <aside className="s3-right" aria-label="검사">
          {right}
        </aside>
      )}
    </div>
  )
}

// ---- 오류·주의 ------------------------------------------------------------------------

/** 불러오기 오류. 404 not_found면 '아직 열리지 않은 기능'으로 풀어 쓴다. */
export function LoadError({
  error,
  onRetry,
  what = '이 화면',
  stage = 3,
}: {
  error: unknown
  onRetry?: () => void
  what?: string
  /** 안내 문구의 단계 번호(5단계 참석자 페이지 화면은 5). */
  stage?: number
}) {
  if (isModuleClosed(error)) {
    return (
      <InfoBox>
        {what}은(는) 아직 열리지 않은 기능이거나 행사를 찾을 수 없습니다. {stage}단계 모듈은 설정에서 열린 뒤에 쓸 수 있습니다.
      </InfoBox>
    )
  }
  return (
    <ErrorBox message={errorMessage(error)}>
      {onRetry && (
        <button type="button" className="secondary" onClick={onRetry}>
          다시 불러오기
        </button>
      )}
    </ErrorBox>
  )
}

/** 주의 띠(노랑 계열이 아니라 상태 주의색). 공유 폴더 경고·명단 바뀜·야간 발송 등에 쓴다. */
export function CautionBox({ children }: { children: ReactNode }) {
  return (
    <div className="notice s3-caution" role="note">
      {children}
    </div>
  )
}

/** 행사 루트가 동기화 폴더로 보일 때(RosterView·PrivacyView.shared_folder_warning). */
export function SharedFolderWarning({ show }: { show: boolean }) {
  if (!show) return null
  return (
    <CautionBox>
      <strong>공유 폴더 주의:</strong> 행사 폴더가 클라우드 동기화 폴더 안에 있는 것으로 보입니다. 명단·차량번호·연락처가
      다른 기기와 동기화될 수 있습니다. 개인정보가 든 행사는 동기화되지 않는 폴더에 두세요.
    </CautionBox>
  )
}

/** 409 roster_conflict — 다른 곳(다른 창·다른 화면)에서 먼저 바뀜. */
export function ConflictBox({ onReload, what = '명단' }: { onReload: () => void; what?: string }) {
  return (
    <ErrorBox message={`다른 곳에서 ${what}을(를) 먼저 바꿨습니다. 다시 불러온 뒤 고치세요. 지금 고친 내용은 저장되지 않았습니다.`}>
      <button type="button" className="secondary" onClick={onReload}>
        다시 불러오기
      </button>
    </ErrorBox>
  )
}

// ---- 검사 ---------------------------------------------------------------------------

export function countFindings(findings: Finding[]): { errors: number; cautions: number } {
  let errors = 0
  let cautions = 0
  for (const f of findings) {
    if (f.level === '오류') errors++
    else cautions++
  }
  return { errors, cautions }
}

/** 오류·주의 개수 배지(없으면 '검사 이상 없음'). */
export function FindingCounts({ findings, okText = '검사 이상 없음' }: { findings: Finding[]; okText?: string }) {
  const { errors, cautions } = countFindings(findings)
  return (
    <>
      {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
      {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
      {errors === 0 && cautions === 0 && <Badge tone="ok">{okText}</Badge>}
    </>
  )
}

/** 오른쪽 검사 판. 오류를 먼저, 같은 수준 안에서는 받은 순서. */
export function FindingsPanel({
  findings,
  title = '검사',
  empty = '걸린 것이 없습니다.',
  headingId,
}: {
  findings: Finding[]
  title?: string
  empty?: string
  headingId?: string
}) {
  const sorted = [...findings].sort((a, b) => (a.level === b.level ? 0 : a.level === '오류' ? -1 : 1))
  const hid = headingId ?? 's3-findings-h'
  return (
    <section className="card" aria-labelledby={hid}>
      <h2 id={hid}>{title}</h2>
      <div className="s3-badges">
        <FindingCounts findings={findings} />
      </div>
      {sorted.length === 0 ? (
        <p className="small muted">{empty}</p>
      ) : (
        <ul className="s3-findings">
          {sorted.map((f, i) => (
            <li key={`${f.kind}-${i}`} className={f.level === '오류' ? 'err' : undefined}>
              <span className="small">
                {f.level === '오류' ? <Badge tone="danger">오류</Badge> : <Badge tone="warn">주의</Badge>} <strong>{f.kind}</strong>
              </span>
              <p className="small">{f.message}</p>
              {f.excerpt && <p className="small muted">{f.excerpt}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// ---- 작업 -----------------------------------------------------------------------------

/**
 * 작업 진행 한 줄(인쇄·주차·주차 세션). useJob(job.id, job)이 준 값과 함께 쓴다.
 * onCancel을 주면 끝나지 않은 동안 [중지]를 보인다(주차 작업은 서버가 최대 40초 기다린다).
 */
export function JobLine({
  job,
  error,
  onCancel,
  cancelling = false,
  cancelLabel = '중지',
}: {
  job: JobView | null
  error?: string | null
  onCancel?: () => void
  cancelling?: boolean
  cancelLabel?: string
}) {
  if (!job && !error) return null
  const running = !!job && !isJobFinished(job)
  return (
    <div className="s3-job" role="status" aria-live="polite">
      {job && (
        <>
          {job.state === 'done' ? (
            <Badge tone="ok">끝남</Badge>
          ) : job.state === 'failed' ? (
            <Badge tone="danger">실패</Badge>
          ) : job.state === 'cancelled' ? (
            <Badge tone="plain">취소됨</Badge>
          ) : (
            <Badge tone="info">진행</Badge>
          )}
          <span className={`small${job.state === 'failed' ? ' error-text' : ''}`}>
            {/* 끝남·실패·취소됨은 배지가 이미 말하므로 같은 뜻의 상태 이름('끝'·'실패:' 등)은 겹쳐 쓰지 않는다 */}
            {jobBadgeText(job)}
            <AiElapsed job={job} />
          </span>
        </>
      )}
      {running && onCancel && (
        <button type="button" className="secondary small-btn" disabled={cancelling} onClick={onCancel}>
          {cancelling ? '멈추는 중…' : cancelLabel}
        </button>
      )}
      {error && <span className="small error-text">{error}</span>}
      <AiConsole job={job} />
    </div>
  )
}

// ---- 복사 -----------------------------------------------------------------------------

/**
 * 클립보드 복사 단추([문안 복사]·[번호 복사]·[주소 복사]). getText가 비면 단추를 막는다.
 * 복사한 글은 화면에 다시 보이지 않는다(연락처를 화면에 늘어놓지 않음).
 */
export function CopyButton({
  label,
  getText,
  disabled = false,
  className = 'secondary small-btn',
}: {
  label: string
  getText: () => string | Promise<string>
  disabled?: boolean
  className?: string
}) {
  const [state, setState] = useState<'idle' | 'ok' | 'fail' | 'busy'>('idle')
  useEffect(() => {
    if (state !== 'ok' && state !== 'fail') return
    const t = setTimeout(() => setState('idle'), 2000)
    return () => clearTimeout(t)
  }, [state])
  const run = async () => {
    setState('busy')
    try {
      const text = await getText()
      setState(text && (await copyText(text)) ? 'ok' : 'fail')
    } catch {
      setState('fail')
    }
  }
  return (
    <button type="button" className={className} disabled={disabled || state === 'busy'} onClick={() => void run()} aria-live="polite">
      {state === 'ok' ? '복사됨' : state === 'fail' ? '복사 못 함' : label}
    </button>
  )
}

// ---- 표시 ----------------------------------------------------------------------------

/** 'YYYY-MM-DDTHH:MM…' → '2026-11-16 14:05'. 비면 ''. */
export function formatStamp(iso: string | null | undefined): string {
  if (!iso) return ''
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(iso)
  return m ? `${m[1]} ${m[2]}` : iso
}

/** 사유별 인원 {'불참': 2, …} → '불참 2명 · 연락처 없음 1명'. 0명은 뺀다. */
export function formatCounts(counts: Record<string, number>): string {
  return Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([k, n]) => `${k} ${n}명`)
    .join(' · ')
}

// ---- 빈 페이지 자리 ---------------------------------------------------------------------

/**
 * 화면 갈래가 채우기 전의 자리. 무엇이 들어올지와 쓸 API를 적어 둔다(사용자에게도 '준비 중'으로 보인다).
 * 화면을 구현하면 이 부품을 지운다.
 */
export function PlaceholderCard({ items, note }: { items: string[]; note?: string }) {
  return (
    <section className="card s3-placeholder" aria-label="준비 중">
      <p>
        <Badge tone="plain">준비 중</Badge> 이 화면은 아직 만드는 중입니다.
      </p>
      {note && <p className="small muted">{note}</p>}
      <ul className="small muted">
        {items.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    </section>
  )
}
