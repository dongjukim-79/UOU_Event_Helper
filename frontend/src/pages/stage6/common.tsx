// 6단계 회계 화면 공용 부품(stage6-design 7-3). 회계 모듈은 영수증 인식 하나다(2026-11-20 대표 지시로 외부 회계
// 시스템 연동은 뺐다).
// - 화면 틀(행사로 돌아가기·제목·3열), 탭, 좁은 화면 보기 전용
// - 불러오기 훅(useAccountingView), 작업 따라가기(useAccountingJob·AccountingJobLine)
// - 검사 목록(오류·주의·정보), 회계 오류 안내, 짧은 확인 대화(AccountingConfirm)
// 영수증 값은 화면 상태에만 둔다 — localStorage·sessionStorage·주소(URL)·console에 남기지 않는다(7-3 6).
// 자동 주기 확인은 두지 않는다(질문 23): setInterval 없음. 작업 진행은 useJob(1초 폴링, 작업이 끝나면 멈춤)만.
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import {
  ACCOUNTING_MODULE_LABELS,
  ApiError,
  errorFindings,
  errorMessage,
  isModuleClosed,
  type AccountingModule,
  type Finding,
  type JobView,
} from '../../api'
import { Badge, ErrorBox } from '../../components'
import { useJob } from '../../hooks/useJob'
import { JobLine, LoadError, Stage3Columns, Stage3Page, useLoad, type LoadState } from '../stage3/common'
import { PromoTabs, useWideScreen } from '../stage4/common'
import './stage6.css'

export type { LoadState } from '../stage3/common'
export { useWideScreen } from '../stage4/common'

// ---- 불러오기 -----------------------------------------------------------------------

/** 회계 화면 보기(영수증: GET …/accounting/receipts). 행사가 바뀌면 다시 읽는다. */
export function useAccountingView<T>(eventId: string, loader: (id: string) => Promise<T>): LoadState<T> {
  return useLoad(() => loader(eventId), [eventId])
}

// ---- 화면 틀 ------------------------------------------------------------------------

/**
 * 회계 화면 틀: 머리(← 행사·제목·배지·단추), 위 띠(넘겨 줄 때만), 좁은 화면 안내.
 * 좁은 화면(860px 이하)은 보기 전용이다(7-3 5) — 고치는 칸은 AccountingLock으로 감싼다.
 */
export function AccountingShell({
  eventId,
  module,
  badges,
  actions,
  band,
  children,
}: {
  eventId: string
  module: AccountingModule
  badges?: ReactNode
  actions?: ReactNode
  /** 머리 아래 안내 띠(선택). */
  band?: ReactNode
  children: ReactNode
}) {
  const wide = useWideScreen()
  return (
    <Stage3Page eventId={eventId} title={ACCOUNTING_MODULE_LABELS[module]} badges={badges} actions={actions}>
      <div className="s6-page">
        {band}
        {!wide && <p className="small muted">좁은 화면에서는 보기만 합니다. 고치거나 올리거나 저장하려면 넓은 화면에서 여세요.</p>}
        {children}
      </div>
    </Stage3Page>
  )
}

/** 왼쪽 · 가운데 · 오른쪽 검사 판(3단계 3열 그대로). */
export function AccountingColumns({ left, children, right }: { left?: ReactNode; children: ReactNode; right?: ReactNode }) {
  return <Stage3Columns left={left} right={right}>{children}</Stage3Columns>
}

/** 좁은 화면이면 안의 입력·단추를 모두 막는다(보기 전용). */
export function AccountingLock({ children }: { children: ReactNode }) {
  const wide = useWideScreen()
  return (
    <fieldset className="s6-lock" disabled={!wide}>
      {children}
    </fieldset>
  )
}

export interface AccountingTab<T extends string> {
  id: T
  label: string
}

/** 가운데 판 탭 + 탭 내용(role=tabpanel). 영수증 [올리기·확인·목록]. */
export function AccountingTabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
  idBase,
  children,
}: {
  tabs: ReadonlyArray<AccountingTab<T>>
  value: T
  onChange: (id: T) => void
  label: string
  idBase: string
  children: ReactNode
}) {
  return (
    <>
      <PromoTabs tabs={tabs} value={value} onChange={onChange} label={label} idBase={idBase} />
      <div role="tabpanel" id={`${idBase}-panel`} aria-labelledby={`${idBase}-tab-${value}`} className="s6-panel">
        {children}
      </div>
    </>
  )
}

// ---- 작업 ------------------------------------------------------------------------------

export interface AccountingJobState {
  job: JobView | null
  error: string | null
  active: boolean
  cancel: () => Promise<void>
  cancelling: boolean
  /** 202로 받은 작업을 따라가기 시작한다. */
  start: (job: JobView) => void
  /** 따라가기를 그만둔다(결과를 읽은 뒤 줄을 지울 때). */
  clear: () => void
}

/**
 * 회계 작업(kind accounting — 영수증 인식) 따라가기. 끝나면 onFinish를 한 번 부른다 — 화면은 거기서 보기를 다시 읽는다.
 */
export function useAccountingJob(onFinish?: (job: JobView) => void): AccountingJobState {
  const [current, setCurrent] = useState<{ id: string; initial: JobView | null } | null>(null)
  const { job, error, active, cancel, cancelling } = useJob(current?.id ?? null, current?.initial ?? null, { onFinish })
  const start = useCallback((j: JobView) => setCurrent({ id: j.id, initial: j }), [])
  const clear = useCallback(() => setCurrent(null), [])
  return { job, error, active, cancel, cancelling, start, clear }
}

/**
 * 작업 진행 한 줄. cancellable=false면 [중지]를 보이지 않는다.
 */
export function AccountingJobLine({
  state,
  cancellable = true,
  cancelLabel = '중지',
}: {
  state: AccountingJobState
  cancellable?: boolean
  cancelLabel?: string
}) {
  return (
    <JobLine
      job={state.job}
      error={state.error}
      onCancel={cancellable ? () => void state.cancel() : undefined}
      cancelling={state.cancelling}
      cancelLabel={cancelLabel}
    />
  )
}

// ---- 검사 목록 ------------------------------------------------------------------------

/** 오류·주의·정보 개수 배지(정보는 세지 않는다 — 안내 문구). */
export function AccountingFindingCounts({ findings, okText = '검사 이상 없음' }: { findings: Finding[]; okText?: string }) {
  const errors = findings.filter((f) => f.level === '오류').length
  const cautions = findings.filter((f) => f.level === '주의').length
  return (
    <>
      {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
      {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
      {errors === 0 && cautions === 0 && <Badge tone="ok">{okText}</Badge>}
    </>
  )
}

const LEVEL_ORDER: Record<string, number> = { 오류: 0, 주의: 1, 정보: 2 }

/** 검사 목록(오류 → 주의 → 정보). 판 안·대화 안 어디서나 쓴다. */
export function CheckList({ findings, empty }: { findings: Finding[]; empty?: string }) {
  const sorted = [...findings].sort((a, b) => (LEVEL_ORDER[a.level] ?? 3) - (LEVEL_ORDER[b.level] ?? 3))
  if (sorted.length === 0) return empty ? <p className="small muted">{empty}</p> : null
  return (
    <ul className="s3-findings s6-checks">
      {sorted.map((f, i) => (
        <li key={`${f.kind}-${i}`} className={f.level === '오류' ? 'err' : undefined}>
          <span className="small">
            {f.level === '오류' ? <Badge tone="danger">오류</Badge> : f.level === '정보' ? <Badge tone="info">정보</Badge> : <Badge tone="warn">주의</Badge>}{' '}
            <strong>{f.kind}</strong>
          </span>
          <p className="small">{f.message}</p>
          {f.excerpt && <p className="small muted">{f.excerpt}</p>}
        </li>
      ))}
    </ul>
  )
}

/** 오른쪽 검사 판. */
export function AccountingFindingsPanel({
  findings,
  title = '검사',
  empty = '걸린 것이 없습니다.',
  headingId,
  children,
}: {
  findings: Finding[]
  title?: string
  empty?: string
  headingId: string
  children?: ReactNode
}) {
  return (
    <section className="card" aria-labelledby={headingId}>
      <h2 id={headingId}>{title}</h2>
      <div className="s3-badges">
        <AccountingFindingCounts findings={findings} />
      </div>
      <CheckList findings={findings} empty={empty} />
      {children}
    </section>
  )
}

// ---- 회계 오류 안내 ----------------------------------------------------------------------

/** 동기 호출·작업 시작 오류. 오류 본문의 지적(findings)도 함께 보인다. 409면 [다시 불러오기]를 붙인다. */
export function AccountingError({ error, onClose, onReload }: { error: unknown; onClose?: () => void; onReload?: () => void }) {
  if (!error) return null
  if (isModuleClosed(error)) return <LoadError error={error} stage={6} />
  const findings = errorFindings(error)
  return (
    <ErrorBox message={errorMessage(error)}>
      {findings.length > 0 && <CheckList findings={findings} />}
      {onReload && error instanceof ApiError && error.status === 409 && (
        <button type="button" className="secondary small-btn" onClick={onReload}>
          다시 불러오기
        </button>
      )}
      {onClose && (
        <button type="button" className="secondary small-btn" onClick={onClose}>
          닫기
        </button>
      )}
    </ErrorBox>
  )
}

/** 짧은 확인 대화(원본 삭제 등 되돌릴 수 없는 일). Esc·[취소]로 닫는다. */
export function AccountingConfirm({
  open,
  title,
  children,
  confirmLabel = '확인',
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: {
  open: boolean
  title: string
  children?: ReactNode
  confirmLabel?: string
  danger?: boolean
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  const hid = useId()
  const cancelRef = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    if (!open) return
    const t = setTimeout(() => cancelRef.current?.focus(), 0)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCancel()
    }
    window.addEventListener('keydown', onKey)
    return () => {
      clearTimeout(t)
      window.removeEventListener('keydown', onKey)
    }
  }, [open, onCancel])
  if (!open) return null
  return (
    <div className="s6-dialog-back">
      <div className="card s6-dialog s6-dialog-sm" role="dialog" aria-modal="true" aria-labelledby={hid}>
        <h2 id={hid}>{title}</h2>
        {children}
        <div className="row-gap wrap s6-dialog-actions">
          <button type="button" className={danger ? 'danger' : undefined} disabled={busy} onClick={onConfirm}>
            {busy ? '처리 중…' : confirmLabel}
          </button>
          <button type="button" className="secondary" ref={cancelRef} onClick={onCancel}>
            취소
          </button>
        </div>
      </div>
    </div>
  )
}
