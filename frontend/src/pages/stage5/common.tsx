// 5단계 화면 공용 부품(stage5-design 7-3). 화면 갈래 A(설정·설치 안내·모집)와 B(만족도·전자서명·출석 반영)가 함께 쓴다.
// - 머리·3열 배치·불러오기는 3단계 부품을 그대로 쓴다(학교 디자인·3·4단계 화면과 같은 모양)
// - 페이지 화면 훅(useAttendeePage): 보기·[새로 보기]·올리기·상태 바꾸기·토큰 교체와 오류 상태
// - 작업 진행(useAttendeeJob·AttendeeJobLine), 가져오기 결과(PullSummary), 경고 대화(ConfirmDialog), QR 보기(QrView)
// - 상태 배지·구글 쪽 남은 응답 줄·웹 앱 오류 안내
// 명단 값·응답 원문·관리 열쇠는 화면 상태에만 둔다 — localStorage·주소(URL)·console에 남기지 않는다.
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  ACCESS_KIND_LABELS,
  ApiError,
  api,
  attendeeQrUrl,
  DEFAULT_ATTENDEE_PAGE_SETTINGS,
  downloadFile,
  errorMessage,
  esignDeskPdfUrl,
  isPageGate,
  isPageInputsConflict,
  isPageTooLarge,
  isWebappError,
  PAGE_STATUS_LABELS,
  type AccessKind,
  type AttendeePageModule,
  type AttendeePageSettings,
  type AttendeePageView,
  type Finding,
  type JobView,
  type PageRotateRequest,
  type PageStatus,
  type RecruitPullResult,
  type SurveyPullResult,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { useJob } from '../../hooks/useJob'
import { CopyButton, formatStamp, JobLine, useLoad, type LoadState } from '../stage3/common'
import './stage5.css'

export {
  CautionBox,
  CopyButton,
  eventHref,
  FindingCounts,
  FindingsPanel,
  formatStamp,
  LoadError,
  Stage3Columns as AttendeeColumns,
  Stage3Page as AttendeeShell,
  useLoad,
  useModule,
} from '../stage3/common'
export type { LoadState } from '../stage3/common'
export { PromoTabs as AttendeeTabs, useWideScreen } from '../stage4/common'

/** 설정 > 참석자 페이지(웹 앱) 주소. 웹 앱 오류가 나면 여기로 안내한다. */
export const ATTENDEE_SETTINGS_PATH = '/settings/attendee-pages'

// ---- 페이지 화면 훅 ---------------------------------------------------------------------

export interface AttendeePageState extends LoadState<AttendeePageView> {
  /** 지금 도는 동기 호출 이름(올리기·상태·교체·새로 보기). 단추를 막는다. */
  busy: string | null
  /** 마지막 동기 호출의 오류(ApiError). 화면은 PageActionError로 보인다. */
  actionError: unknown
  clearActionError: () => void
  /** [새로 보기] op=count — 구글 쪽 남은 응답(자동 주기 확인 없음, 질문 11). */
  refreshCount: () => Promise<AttendeePageView | null>
  /** 페이지 설정 올리기(처음이면 test). */
  publish: () => Promise<AttendeePageView | null>
  setStatus: (status: PageStatus) => Promise<AttendeePageView | null>
  rotate: (body?: PageRotateRequest) => Promise<AttendeePageView | null>
  /** 서버가 입력 파일(inputs.json: status·page_id·tokens)을 다시 쓴 동기 호출(올리기·상태·교체)이 성공할 때마다 1씩 는다.
   *  입력 편집기는 이것을 보고 서버 칸과 CAS 기준(sha256)을 다시 받는다 — 안 그러면 다음 [저장]이 409 conflict다. */
  inputsSeq: number
}

/**
 * 참석자 페이지 화면 공통 상태. GET …/pages/{module}을 읽고, 동기 호출(수 초, 60초 제한)의 결과 보기를 바로 넣는다.
 * 실패하면 보기는 그대로 두고 actionError에 둔다(웹 앱 오류는 설정 화면 [연결 시험]으로 안내).
 */
export function useAttendeePage(eventId: string, module: AttendeePageModule): AttendeePageState {
  const load = useLoad(() => api.getAttendeePage(eventId, module), [eventId, module])
  const [busy, setBusy] = useState<string | null>(null)
  const [actionError, setActionError] = useState<unknown>(null)
  const [inputsSeq, setInputsSeq] = useState(0)
  const { setData } = load

  const run = useCallback(
    async (name: string, fn: () => Promise<AttendeePageView>): Promise<AttendeePageView | null> => {
      setBusy(name)
      setActionError(null)
      try {
        const v = await fn()
        setData(v)
        if (name !== 'count') setInputsSeq((n) => n + 1)
        return v
      } catch (e) {
        setActionError(e)
        return null
      } finally {
        setBusy(null)
      }
    },
    [setData],
  )

  return {
    ...load,
    busy,
    actionError,
    inputsSeq,
    clearActionError: useCallback(() => setActionError(null), []),
    refreshCount: useCallback(() => run('count', () => api.countAttendeePage(eventId, module)), [run, eventId, module]),
    publish: useCallback(() => run('publish', () => api.publishAttendeePage(eventId, module)), [run, eventId, module]),
    setStatus: useCallback(
      (status: PageStatus) => run(`status:${status}`, () => api.setAttendeePageStatus(eventId, module, status)),
      [run, eventId, module],
    ),
    rotate: useCallback(
      (body: PageRotateRequest = {}) => run('rotate', () => api.rotateAttendeePage(eventId, module, body)),
      [run, eventId, module],
    ),
  }
}

// ---- 오류 ---------------------------------------------------------------------------------

/**
 * 동기 호출 오류 안내. 웹 앱 오류(502 webapp, 409 webapp_access·version·key)는 설정 화면 [연결 시험]으로,
 * 막는 조건(409 page_gate)·크기 초과(422 page_too_large)·입력 충돌(409 conflict)은 풀어 쓴다.
 */
export function PageActionError({
  error,
  onClose,
  onReload,
  message,
  hint: hintOverride,
  children,
}: {
  error: unknown
  onClose?: () => void
  onReload?: () => void
  /** 오류 본문 대신 쓸 한 줄(관문 목록을 아래에 따로 그릴 때 등). 없으면 서버 메시지. */
  message?: string
  /** 기본 안내 대신 쓸 안내(null이면 안내를 빼고, undefined면 기본 안내). */
  hint?: ReactNode | null
  /** 오류 칸 안에 함께 그릴 것(관문 목록 등). */
  children?: ReactNode
}) {
  if (!error) return null
  const msg = message ?? errorMessage(error)
  let hint: ReactNode = null
  if (hintOverride !== undefined) {
    hint = hintOverride
  } else if (isWebappError(error)) {
    hint = (
      <>
        웹 앱 연결을 확인하세요: <Link to={ATTENDEE_SETTINGS_PATH}>설정 &gt; 참석자 페이지</Link>에서 [연결 시험].
      </>
    )
  } else if (isPageGate(error)) {
    hint = '위 조건을 먼저 풀어야 이 단계로 넘어갈 수 있습니다.'
  } else if (isPageTooLarge(error)) {
    hint = '문항·안내 글을 줄이세요. 웹 앱 속성 하나에 들어가는 크기(8,500바이트)를 넘었습니다.'
  } else if (isPageInputsConflict(error)) {
    hint = '다른 곳에서 먼저 저장했습니다. 다시 불러온 뒤 고치세요. 지금 고친 내용은 저장되지 않았습니다.'
  }
  return (
    <ErrorBox message={msg}>
      {hint && <p className="small">{hint}</p>}
      {children}
      <div className="row-gap wrap">
        {onReload && isPageInputsConflict(error) && (
          <button type="button" className="secondary small-btn" onClick={onReload}>
            다시 불러오기
          </button>
        )}
        {onClose && (
          <button type="button" className="secondary small-btn" onClick={onClose}>
            닫기
          </button>
        )}
      </div>
    </ErrorBox>
  )
}

/** ApiError 코드만(화면이 분기할 때). */
export function errorCode(e: unknown): string | null {
  return e instanceof ApiError ? e.code : null
}

// ---- 상태·숫자 -----------------------------------------------------------------------------

/** 접수 상태 배지. 색만으로 구분하지 않게 글자를 함께 쓴다. */
export function PageStatusBadge({ status }: { status: PageStatus }) {
  const tone = status === 'open' ? 'ok' : status === 'test' ? 'info' : status === 'closed' ? 'plain' : 'plain'
  return <Badge tone={tone}>{PAGE_STATUS_LABELS[status]}</Badge>
}

/**
 * '구글 쪽 남은 응답 n건(마지막으로 본 값)' + [새로 보기]. null이면 아직 확인하지 않음.
 * 남은 응답은 가져오기 확정 직후 지우는 것이 기본이다(질문 8) — 0이 아니면 주의로 보인다.
 */
export function RemoteCountLine({
  view,
  onRefresh,
  busy = false,
}: {
  view: Pick<AttendeePageView, 'remote_count' | 'last_pulled_at' | 'imported' | 'status'>
  onRefresh?: () => void
  busy?: boolean
}) {
  const n = view.remote_count
  return (
    <div className="s5-remote" role="status" aria-live="polite">
      <span className="small">
        구글 쪽 남은 응답{' '}
        {n === null ? (
          <span className="muted">아직 확인 안 함</span>
        ) : n > 0 ? (
          <Badge tone="warn">{n}건</Badge>
        ) : (
          <Badge tone="ok">0건</Badge>
        )}
        <span className="muted"> (마지막으로 본 값)</span>
      </span>
      {view.imported > 0 && <span className="small muted">가져온 응답 {view.imported}건</span>}
      {view.last_pulled_at && <span className="small muted">마지막 가져오기 {formatStamp(view.last_pulled_at)}</span>}
      {onRefresh && view.status !== 'draft' && (
        <button type="button" className="secondary small-btn" disabled={busy} onClick={onRefresh}>
          {busy ? '확인 중…' : '새로 보기'}
        </button>
      )}
    </div>
  )
}

/** 저장된 참석자 페이지 설정(웹 앱 주소 유무·개인정보 확인 기록·재원 확인). 못 읽으면 null. */
export function useAttendeeSettings(): AttendeePageSettings | null {
  const [s, setS] = useState<AttendeePageSettings | null>(null)
  useEffect(() => {
    let alive = true
    api
      .getSettings()
      .then((v) => {
        if (alive) setS(v.settings.attendee_pages ?? DEFAULT_ATTENDEE_PAGE_SETTINGS)
      })
      .catch(() => {
        if (alive) setS(null)
      })
    return () => {
      alive = false
    }
  }, [])
  return s
}

/**
 * 접수 상태 단추(2-6): 준비 → [페이지 올리기](시험) → 시험 제출 확인 → [접수 열기] → [접수 닫기].
 * - 모집·전자서명은 개인정보 처리 확인 기록이 없으면 [접수 열기] 때마다 경고 대화(질문 3). 만족도(익명)는 경고 없음
 * - [접수 닫기]는 op=close라 스크립트 판이 달라도 된다(4-1)
 * - 시험 제출을 아직 확인하지 않았으면(test_checked_at 없음) [접수 열기]를 막고 까닭을 적는다(질문 22)
 */
export function PageControls({
  state,
  module,
  testChecked,
  privacyAcked,
}: {
  state: AttendeePageState
  module: AttendeePageModule
  testChecked: boolean
  privacyAcked: boolean
}) {
  const [dialog, setDialog] = useState<'open' | 'close' | null>(null)
  const view = state.data
  if (!view) return null
  const status = view.status
  const busy = state.busy !== null
  const needsAckWarning = module !== 'survey' && !privacyAcked
  const doOpen = async () => {
    const v = await state.setStatus('open')
    if (v) setDialog(null)
  }
  const doClose = async () => {
    const v = await state.setStatus('closed')
    if (v) setDialog(null)
  }
  return (
    <div className="s5-controls">
      <div className="row-gap wrap">
        <PageStatusBadge status={status} />
        {status === 'draft' && (
          <button type="button" disabled={busy} onClick={() => void state.publish()}>
            {state.busy === 'publish' ? '올리는 중…' : '페이지 올리기(시험)'}
          </button>
        )}
        {(status === 'test' || status === 'open') && (
          <button type="button" className="secondary" disabled={busy} onClick={() => void state.publish()}>
            {state.busy === 'publish' ? '올리는 중…' : '다시 올리기'}
          </button>
        )}
        {(status === 'test' || status === 'closed') && (
          <button
            type="button"
            disabled={busy || !testChecked}
            onClick={() => (needsAckWarning ? setDialog('open') : void doOpen())}
            title={testChecked ? undefined : '시험 제출을 가져와 확인해야 열 수 있습니다'}
          >
            접수 열기
          </button>
        )}
        {(status === 'test' || status === 'open') && (
          <button type="button" className="secondary" disabled={busy} onClick={() => setDialog('close')}>
            접수 닫기
          </button>
        )}
      </div>
      {status === 'test' && !testChecked && (
        <p className="small muted">
          실제 페이지에서 [시험 제출] 1건을 낸 뒤 [가져오기]로 들어온 것을 확인해야 [접수 열기]가 열립니다. 시험 제출은 병합·대조·집계에서 빠지고 바로 지웁니다.
        </p>
      )}
      <ConfirmDialog
        open={dialog === 'open'}
        title="개인정보 처리 확인 전입니다 — 접수를 열까요?"
        confirmLabel="확인 전 운영으로 열기"
        busy={state.busy === 'status:open'}
        onConfirm={() => void doOpen()}
        onCancel={() => setDialog(null)}
      >
        <p className="small">
          설정에 담당 부서의 &lsquo;개인정보 처리 확인&rsquo; 기록이 없습니다. 응답은 구글(국외)에 잠시 보관됩니다. 열면 이 페이지 기록(meta)에 &lsquo;확인 전 운영&rsquo;
          시각이 남고 페이지 화면에 주의로 보입니다. 확인을 받았다면 <Link to={ATTENDEE_SETTINGS_PATH}>설정 &gt; 참석자 페이지</Link>에 기록을 적으세요.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === 'close'}
        title="접수를 닫을까요?"
        confirmLabel="접수 닫기"
        danger
        busy={state.busy === 'status:closed'}
        onConfirm={() => void doClose()}
        onCancel={() => setDialog(null)}
      >
        <p className="small">닫으면 참석자 화면에 &lsquo;접수가 끝났습니다&rsquo;가 보이고 새 제출을 받지 않습니다. 이미 받은 응답은 그대로 가져올 수 있습니다.</p>
      </ConfirmDialog>
    </div>
  )
}

// ---- 작업 ---------------------------------------------------------------------------------

export interface AttendeeJobState {
  job: JobView | null
  error: string | null
  active: boolean
  cancel: () => Promise<void>
  cancelling: boolean
  /** 202로 받은 작업을 따라가기 시작한다. */
  start: (job: JobView) => void
}

/**
 * 참석자 페이지 작업(kind attendee_page — 가져오기·주관식 요약, kind print — 서명부 PDF) 따라가기.
 * runningId는 AttendeePageView.running_job(작업 id 글자). 화면을 다시 열면 그것을 이어 본다.
 * 끝나면 onFinish를 한 번 부른다 — 화면은 거기서 결과(getRecruitPull 등)를 읽는다.
 * 취소하면 서버는 받은 쪽을 버리고 아무것도 쓰지 않는다(7-4).
 */
export function useAttendeeJob(runningId: string | null | undefined, onFinish?: (job: JobView) => void): AttendeeJobState {
  const [current, setCurrent] = useState<{ id: string; initial: JobView | null } | null>(
    runningId ? { id: runningId, initial: null } : null,
  )
  useEffect(() => {
    if (runningId && runningId !== current?.id) setCurrent({ id: runningId, initial: null })
    // current는 비교용으로만 읽는다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runningId])
  const { job, error, active, cancel, cancelling } = useJob(current?.id ?? null, current?.initial ?? null, { onFinish })
  const start = useCallback((j: JobView) => setCurrent({ id: j.id, initial: j }), [])
  return { job, error, active, cancel, cancelling, start }
}

/** 작업 진행 한 줄 + [중지]. 가져오기는 쪽마다 'n/N쪽'이 step에 온다. */
export function AttendeeJobLine({ state, cancelLabel = '중지' }: { state: AttendeeJobState; cancelLabel?: string }) {
  return (
    <JobLine
      job={state.job}
      error={state.error}
      onCancel={() => void state.cancel()}
      cancelling={state.cancelling}
      cancelLabel={cancelLabel}
    />
  )
}

// ---- 가져오기 결과 -------------------------------------------------------------------------

function isRecruitPull(r: RecruitPullResult | SurveyPullResult): r is RecruitPullResult {
  return 'import_id' in r
}

/**
 * [응답 가져오기] 결과 요약(값 없음 — 건수만). 모집은 이어서 3단계 마법사(같은 import_id)로 확정하고,
 * 만족도는 집계가 바로 저장된다. 격리(확인 필요)·구글 쪽 삭제 결과도 함께 보인다.
 */
export function PullSummary({ result, children }: { result: RecruitPullResult | SurveyPullResult; children?: ReactNode }) {
  const lines: string[] = [`받은 응답 ${result.fetched}건`]
  if (result.test_rows) lines.push(`시험 제출 ${result.test_rows}건(병합·집계에서 뺌)`)
  if (isRecruitPull(result) && result.waitlist) lines.push(`대기 ${result.waitlist}건`)
  if (result.quarantined) lines.push(`확인 필요로 격리 ${result.quarantined}건`)
  const survey = isRecruitPull(result) ? null : result
  if (survey && survey.purged !== null) lines.push(`구글 쪽에서 지움 ${survey.purged}건`)
  if (survey && survey.remaining !== null) lines.push(`구글 쪽 남음 ${survey.remaining}건`)
  return (
    <section className="card s5-pull" aria-label="가져오기 결과">
      <h3>가져오기 결과</h3>
      <div className="s3-counts small">
        {lines.map((l) => (
          <span key={l}>{l}</span>
        ))}
      </div>
      {result.test_checked && (
        <p className="small">
          <Badge tone="ok">시험 확인</Badge> 시험 제출이 들어온 것을 확인했습니다. 이제 [접수 열기]를 할 수 있습니다.
        </p>
      )}
      {survey?.purge_error && (
        <p className="small warn-text" role="note">
          구글 쪽 원본을 지우지 못했습니다({survey.purge_error}). 고지한 삭제 기한에 웹 앱이 지웁니다 — 나중에 [구글 쪽 지우기]로 다시 해 보세요.
        </p>
      )}
      {result.findings.length > 0 && <FindingList findings={result.findings} />}
      {children}
    </section>
  )
}

/** 짧은 검사 목록(판 밖에서). */
export function FindingList({ findings }: { findings: Finding[] }) {
  return (
    <ul className="s3-findings">
      {findings.map((f, i) => (
        <li key={`${f.kind}-${i}`} className={f.level === '오류' ? 'err' : undefined}>
          <span className="small">
            {f.level === '오류' ? <Badge tone="danger">오류</Badge> : f.level === '정보' ? <Badge tone="info">정보</Badge> : <Badge tone="warn">주의</Badge>}{' '}
            <strong>{f.kind}</strong>
          </span>
          <p className="small">{f.message}</p>
        </li>
      ))}
    </ul>
  )
}

// ---- 경고 대화 -----------------------------------------------------------------------------

/**
 * 확인 대화(접수 열기 경고·닫기·토큰 교체·열쇠 회전·구글 쪽 전부 지우기).
 * confirmPhrase를 주면 그 글을 그대로 쳐야 [확인]이 열린다(구글 쪽 전부 지우기 'DELETE <page_id>').
 * Esc·[취소]로 닫는다. 열릴 때 첫 입력(또는 [취소])에 초점을 둔다.
 */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel = '확인',
  cancelLabel = '취소',
  danger = false,
  busy = false,
  confirmPhrase,
  onConfirm,
  onCancel,
}: {
  open: boolean
  title: string
  children?: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  danger?: boolean
  busy?: boolean
  confirmPhrase?: string
  onConfirm: () => void
  onCancel: () => void
}) {
  const [typed, setTyped] = useState('')
  const hid = useId()
  const firstRef = useRef<HTMLInputElement | HTMLButtonElement | null>(null)
  useEffect(() => {
    if (!open) return
    setTyped('')
    const t = setTimeout(() => firstRef.current?.focus(), 0)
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
  const ok = !confirmPhrase || typed === confirmPhrase
  return (
    <div className="s5-dialog-back">
      <div className="card s5-dialog" role="dialog" aria-modal="true" aria-labelledby={hid}>
        <h2 id={hid}>{title}</h2>
        {children}
        {confirmPhrase && (
          <label className="small">
            확인하려면 <code>{confirmPhrase}</code>를 그대로 적으세요
            <input
              ref={(el) => {
                firstRef.current = el
              }}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              autoComplete="off"
              spellCheck={false}
            />
          </label>
        )}
        <div className="row-gap wrap s5-dialog-actions">
          <button type="button" className={danger ? 'danger' : undefined} disabled={!ok || busy} onClick={onConfirm}>
            {busy ? '처리 중…' : confirmLabel}
          </button>
          <button
            type="button"
            className="secondary"
            ref={(el) => {
              if (!confirmPhrase) firstRef.current = el
            }}
            onClick={onCancel}
          >
            {cancelLabel}
          </button>
        </div>
      </div>
    </div>
  )
}

// ---- QR 보기 ------------------------------------------------------------------------------

/**
 * 공개 주소의 QR(서버 SVG)과 주소 복사·PNG 받기. 전자서명 공용 QR이면 접수대 A4 PDF도.
 * 공개 주소의 토큰은 비밀이 아니다(QR에 들어간다). 페이지를 올리기 전이면 QR이 없다.
 */
export function QrView({
  eventId,
  module,
  access,
  link,
  caption,
}: {
  eventId: string
  module: AttendeePageModule
  access: AccessKind
  link: string | null | undefined
  caption?: ReactNode
}) {
  const [broken, setBroken] = useState(false)
  const [dlError, setDlError] = useState<string | null>(null)
  useEffect(() => setBroken(false), [link])
  const label = ACCESS_KIND_LABELS[access]
  if (!link) {
    return (
      <div className="s5-qr">
        <p className="small muted">{label}: 페이지를 올리면 QR이 생깁니다.</p>
      </div>
    )
  }
  const get = async (fmt: 'png' | 'pdf') => {
    setDlError(null)
    try {
      await downloadFile(fmt === 'pdf' ? esignDeskPdfUrl(eventId) : attendeeQrUrl(eventId, module, access, 'png'), `qr_${access}.${fmt}`)
    } catch (e) {
      setDlError(errorMessage(e))
    }
  }
  return (
    <figure className="s5-qr">
      {broken ? (
        <p className="small muted">QR을 불러오지 못했습니다. 페이지를 다시 올려 보세요.</p>
      ) : (
        <img
          src={`${attendeeQrUrl(eventId, module, access, 'svg')}?v=${encodeURIComponent(link.slice(-12))}`}
          alt={`${label} QR`}
          width={160}
          height={160}
          onError={() => setBroken(true)}
        />
      )}
      <figcaption>
        <strong className="small">{label}</strong>
        {caption && <span className="small muted"> {caption}</span>}
        <input className="s5-link" readOnly value={link} aria-label={`${label} 주소`} onFocus={(e) => e.currentTarget.select()} />
        <span className="row-gap wrap">
          <CopyButton label="주소 복사" getText={() => link} />
          <button type="button" className="secondary small-btn" onClick={() => void get('png')}>
            PNG 받기
          </button>
          {module === 'esign' && access === 'sign' && (
            <button type="button" className="secondary small-btn" onClick={() => void get('pdf')}>
              접수대 A4 PDF
            </button>
          )}
        </span>
        {dlError && <span className="small error-text">{dlError}</span>}
      </figcaption>
    </figure>
  )
}

// ---- 빈 페이지 자리 -------------------------------------------------------------------------

/**
 * 화면 갈래가 채우기 전의 자리. 무엇이 들어올지와 쓸 API 함수를 적어 둔다(사용자에게도 '준비 중'으로 보인다).
 * 화면을 구현하면 이 부품을 지운다.
 */
export function AttendeePlaceholder({ title, items, apis }: { title: string; items: string[]; apis?: string[] }) {
  return (
    <section className="card s3-placeholder" aria-label={`${title} 준비 중`}>
      <p>
        <Badge tone="plain">준비 중</Badge> {title} — 이 부분은 아직 만드는 중입니다.
      </p>
      <ul className="small muted">
        {items.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
      {apis && apis.length > 0 && <p className="small muted">쓸 API: {apis.join(', ')}</p>}
    </section>
  )
}

/** 웹 앱 주소가 아직 없을 때 안내(설정으로). */
export function NeedWebappBox() {
  return (
    <InfoBox>
      참석자 페이지를 올리려면 먼저 <Link to={ATTENDEE_SETTINGS_PATH}>설정 &gt; 참석자 페이지</Link>에서 웹 앱을 설치하고 [연결 시험]을 하세요.
    </InfoBox>
  )
}
