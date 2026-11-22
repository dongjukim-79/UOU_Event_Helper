// 행사 소개 페이지 화면 /events/:id/pages/event_page(docs/event-page-design.md 4-3) — 화면 갈래 D.
// 응답을 받지 않는 페이지라 공통 틀(PageFrame: 접수 단추·남은 응답 줄)은 쓰지 않고, 같은 부품(머리·3열·검사 판·바뀜 띠·탭)으로 짠다.
// - 왼쪽: 첫 화면 칸(한 줄 요약·비용·외부 신청 주소·열림 기간·검색 노출)
// - 탭: [소개글] AI 초안·고치기·검사·[확인] · [찾아오는 길] 칸·안내 문안에서 가져오기·어긋남 · [알림] 추가·삭제·순서·바뀜 초안 [넣기]
//   · [공개 범위] 이름 공개(동의 확인 창, 8장)·행사 상태(정상·취소·연기) · [미리보기] 실제 틀(Page.html)로 그린 휴대폰·PC
//   · [올리기] 올리기·휴대폰 확인·공개·닫기·주소·QR·포스터 QR·HTML 내보내기·올린 주소 확인
// 입력은 CAS(base_sha256)로 저장한다. 서버가 입력 파일을 다시 쓰는 호출(올리기·확정·동의·가져오기·확인) 뒤에는
// 서버 칸만 다시 받고 고치던 칸은 지킨다(모집 화면과 같은 규칙). 미리보기 HTML은 sandbox iframe(스크립트만, 앱 출처 아님)으로만 띄운다.
// 개인정보는 다루지 않는다(명단 없음). 발표자 이름은 이름 공개를 켜고 동의를 확인한 행사만 나간다(E5).
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  ApiError,
  api,
  APPLY_STATE_LABELS,
  downloadFile,
  errorMessage,
  eventPageExportDownloadUrl,
  isPageGate,
  EVENT_STATUSES,
  type EventPageDirections,
  type EventPageInputs,
  type EventPageInputsView,
  type EventPageLink,
  type EventPageNotice,
  type EventPagePreviewView,
  type EventPageView,
  type EventPosterQrView,
  type EventStatus,
  type Finding,
  type JobView,
  type PageStatus,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import { LeaveGuardDialog, useLeaveGuard } from '../../hooks/useLeaveGuard'
import { formatDateKo } from '../../format'
import {
  AttendeeColumns,
  AttendeeJobLine,
  AttendeeShell,
  AttendeeTabs,
  CautionBox,
  ConfirmDialog,
  CopyButton,
  FindingCounts,
  FindingList,
  formatStamp,
  LoadError,
  NeedWebappBox,
  PageActionError,
  QrView,
  useAttendeeJob,
  useAttendeeSettings,
  useLoad,
  useWideScreen,
  type AttendeeJobState,
  type LoadState,
} from './common'
import {
  addBlankNotice,
  cleanInputs,
  closedNoticeLines,
  EVENT_PAGE_STATUS_LABELS,
  eventFormErrors,
  eventPageStatusTone,
  externalMoveText,
  findingSpot,
  formErrorText,
  gateField,
  isHttpsOrEmpty,
  PLACE_LABELS,
  posterCaution,
  type FormError,
  type FormPlace,
  type Tab,
} from './eventPageLogic'
import './recruit.css'

const TABS: ReadonlyArray<{ id: Tab; label: string }> = [
  { id: 'intro', label: '소개글' },
  { id: 'directions', label: '찾아오는 길' },
  { id: 'notices', label: '알림' },
  { id: 'scope', label: '공개 범위' },
  { id: 'preview', label: '미리보기' },
  { id: 'publish', label: '올리기' },
]
const TITLE = '행사 소개 페이지'
const ID = 's5e'

const INTRO_MAX = 1200
const NOTICE_MAX = 5
const LINK_MAX = 5
/** 8장 — 이름 공개를 켤 때 확인 창 문구(그대로). */
const SPEAKER_CONSENT_TEXT =
  '발표자 이름이 누구나 볼 수 있는 웹(구글 서버 포함)에 올라갑니다. 행사 뒤 개인정보 삭제로도 앱이 지울 수 없습니다. 발표자에게 공개 동의를 받았습니까?'

// ---- 날짜(서버는 +09:00 ISO, 입력 칸은 datetime-local·date) ------------------------------------

/** ISO → 한국 시각 'YYYY-MM-DDTHH:MM'(브라우저 시간대와 무관). */
function kstLocal(iso: string | null | undefined): string {
  if (!iso) return ''
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  return new Date(t + 9 * 3600_000).toISOString().slice(0, 16)
}

/** datetime-local 값 → '+09:00' ISO. 비면 null. */
function fromKstLocal(v: string): string | null {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(v) ? `${v}:00+09:00` : null
}

/** 오늘(한국 날짜) 'YYYY-MM-DD'. */
function kstToday(): string {
  return new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10)
}

// ---- 입력 검사·저장 본문은 eventPageLogic.ts(서버가 다시 본다) ---------------------------------

/** 서버만 쓰는 칸(올리기·확정·동의·확인이 바꾸는 것). 고치던 칸이 있어도 이것만은 늘 서버 값을 받는다. */
const SERVER_KEYS: ReadonlyArray<keyof EventPageInputs> = [
  'page_id',
  'status',
  'tokens',
  'prev_tokens',
  'last_seq',
  'test_checked_at',
  'consent_version',
  'purge_by',
  'intro',
  'intro_confirmed_at',
  'intro_source_hash',
  'speaker_consent_at',
  'directions_imported_sha',
  'export_marker',
  'export_verified_at',
]

function pickKeys(v: EventPageInputs, keys: ReadonlyArray<keyof EventPageInputs>): Partial<EventPageInputs> {
  const o: Partial<EventPageInputs> = {}
  for (const k of keys) (o as Record<string, unknown>)[k] = v[k]
  return o
}

function same(a: EventPageInputs, b: EventPageInputs): boolean {
  return JSON.stringify(cleanInputs(a)) === JSON.stringify(cleanInputs(b))
}

// ---- 페이지 상태 훅 ------------------------------------------------------------------------------

interface InputsSync {
  seq: number
  /** 이 호출이 서버에서 바꾼, 사용자 칸이기도 한 칸(가져온 찾아오는 길·AI 초안 등) — 고치던 중이어도 서버 값을 받는다. */
  take: ReadonlyArray<keyof EventPageInputs>
}

interface EventPageState extends LoadState<EventPageView> {
  busy: string | null
  actionError: unknown
  /** actionError를 낸 호출 이름(publish·import·export 등) — 오류 안내를 상황에 맞게 고른다. */
  failed: string | null
  clearActionError: () => void
  /** 보기를 돌려주지 않는 호출의 오류를 같은 오류 칸에 둔다. */
  fail: (e: unknown, name?: string) => void
  /** 보기를 돌려주는 동기 호출. 성공하면 보기를 바꾸고 입력 칸을 다시 받게 한다. */
  run: (name: string, fn: () => Promise<EventPageView>, take?: ReadonlyArray<keyof EventPageInputs>) => Promise<EventPageView | null>
  sync: InputsSync
  /** 보기 대신 입력만 다시 받게 한다(작업이 끝났을 때). */
  bumpInputs: (take?: ReadonlyArray<keyof EventPageInputs>) => void
}

function useEventPage(eventId: string): EventPageState {
  const load = useLoad(() => api.getEventPage(eventId), [eventId])
  const [busy, setBusy] = useState<string | null>(null)
  const [actionError, setActionError] = useState<unknown>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [sync, setSync] = useState<InputsSync>({ seq: 0, take: [] })
  const { setData } = load

  const bumpInputs = useCallback((take: ReadonlyArray<keyof EventPageInputs> = []) => setSync((s) => ({ seq: s.seq + 1, take })), [])

  const run = useCallback(
    async (name: string, fn: () => Promise<EventPageView>, take: ReadonlyArray<keyof EventPageInputs> = []) => {
      setBusy(name)
      setActionError(null)
      setFailed(null)
      try {
        const v = await fn()
        setData(v)
        bumpInputs(take)
        return v
      } catch (e) {
        setActionError(e)
        setFailed(name)
        return null
      } finally {
        setBusy(null)
      }
    },
    [setData, bumpInputs],
  )

  return {
    ...load,
    busy,
    actionError,
    failed,
    clearActionError: useCallback(() => setActionError(null), []),
    fail: useCallback((e: unknown, name?: string) => {
      setActionError(e)
      setFailed(name ?? null)
    }, []),
    run,
    sync,
    bumpInputs,
  }
}

// ---- 입력 상태 ----------------------------------------------------------------------------------

interface EventInputsState {
  saved: EventPageInputsView | null
  draft: EventPageInputs | null
  patch: (p: Partial<EventPageInputs>) => void
  patchDirections: (p: Partial<EventPageDirections>) => void
  dirty: boolean
  busy: boolean
  loadError: string | null
  saveError: unknown
  clearSaveError: () => void
  note: string | null
  errors: FormError[]
  save: () => Promise<boolean>
  revert: () => void
  reload: () => Promise<void>
}

function useEventInputs(eventId: string, page: EventPageState): EventInputsState {
  const [saved, setSaved] = useState<EventPageInputsView | null>(null)
  const [draft, setDraft] = useState<EventPageInputs | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<unknown>(null)
  const [note, setNote] = useState<string | null>(null)
  const { reload: reloadPage, sync } = page
  const savedRef = useRef(saved)
  savedRef.current = saved

  // 서버가 입력 파일을 다시 쓴 호출 뒤: CAS 기준과 서버 칸을 다시 받는다(안 그러면 다음 [저장]이 409)
  useEffect(() => {
    if (!sync.seq) return
    void api.getEventPageInputs(eventId).then(
      (v) => {
        const old = savedRef.current
        setDraft((d) => {
          if (!d) return v.inputs
          if (old && same(d, old.inputs)) return v.inputs
          return { ...d, ...pickKeys(v.inputs, [...SERVER_KEYS, ...sync.take]) }
        })
        setSaved(v)
      },
      () => undefined,
    )
  }, [sync, eventId])

  const reload = useCallback(async () => {
    setLoadError(null)
    try {
      const v = await api.getEventPageInputs(eventId)
      setSaved(v)
      setDraft(v.inputs)
    } catch (e) {
      setLoadError(errorMessage(e))
    }
  }, [eventId])
  useEffect(() => {
    void reload()
  }, [reload])

  const dirty = !!saved && !!draft && !same(draft, saved.inputs)
  const errors = draft ? eventFormErrors(draft, ID) : []

  const save = async (): Promise<boolean> => {
    if (!saved || !draft) return false
    setBusy(true)
    setSaveError(null)
    setNote(null)
    try {
      const v = await api.saveEventPageInputs(eventId, { inputs: cleanInputs(draft), base_sha256: saved.sha256 })
      setSaved(v)
      setDraft(v.inputs)
      setNote('저장했습니다.')
      void reloadPage()
      return true
    } catch (e) {
      setSaveError(e)
      return false
    } finally {
      setBusy(false)
    }
  }

  return {
    saved,
    draft,
    patch: (p) => {
      setNote(null)
      setDraft((d) => (d ? { ...d, ...p } : d))
    },
    patchDirections: (p) => {
      setNote(null)
      setDraft((d) => (d ? { ...d, directions: { ...d.directions, ...p } } : d))
    },
    dirty,
    busy,
    loadError,
    saveError,
    clearSaveError: () => setSaveError(null),
    note,
    errors,
    save,
    revert: () => saved && setDraft(saved.inputs),
    reload,
  }
}

// ---- 화면 -------------------------------------------------------------------------------------

type JobKind5 = 'draft' | 'export'

/** 화면을 다시 열어 이어 본 작업은 종류를 모르니 단계 글로 가린다(초안 작업만 '소개글 초안 …'). */
function guessJobKind(j: JobView | null | undefined): JobKind5 {
  return j?.step.includes('소개글') ? 'draft' : 'export'
}

/**
 * 저장하지 않은 고침이 있으면 떠나기 전에 묻는다(다른 화면과 같은 beforeunload + 앱 안 링크 확인 창).
 * 앱 안 링크('#/…')는 누르는 순간 잡아 확인 창을 띄우고, [저장하지 않고 떠나기]를 누르면 그때 옮긴다.
 */
export default function EventInfoPage({ eventId }: { eventId: string }) {
  const state = useEventPage(eventId)
  const form = useEventInputs(eventId, state)
  const settings = useAttendeeSettings()
  const wide = useWideScreen()
  const [tab, setTab] = useState<Tab>('intro')
  const view = state.data
  // 소개글 초안·HTML 내보내기 작업(202)은 같은 작업 칸을 쓴다. 단추 글이 엇갈리지 않게 종류를 상태로 둔다
  const [jobKind, setJobKind] = useState<JobKind5 | null>(null)
  const jobKindRef = useRef(jobKind)
  jobKindRef.current = jobKind
  // 끝난 AI 초안의 검사 결과(초안 밑에 보인다. 글을 고치면 지운다)
  const [draftFindings, setDraftFindings] = useState<Finding[] | null>(null)
  const { reload, bumpInputs } = state
  const onJobFinish = useCallback(
    (j: JobView) => {
      const kind = jobKindRef.current ?? guessJobKind(j)
      void reload()
      // 초안 작업이 끝나면 intro_draft를 서버 값으로 받는다
      bumpInputs(kind === 'draft' ? ['intro_draft'] : [])
      setJobKind(null)
      if (kind === 'draft' && j.state === 'done') {
        api.getEventIntroDraft(eventId, j.id).then(
          (r) => setDraftFindings(r.findings),
          () => setDraftFindings(null),
        )
      }
    },
    [reload, bumpInputs, eventId],
  )
  const job = useAttendeeJob(view?.running_job, onJobFinish)
  const runningKind: JobKind5 | null = job.active ? (jobKind ?? guessJobKind(job.job)) : null
  const guard = useLeaveGuard(form.dirty)
  const [askRevert, setAskRevert] = useState(false)

  if (!view) {
    return (
      <AttendeeShell eventId={eventId} title={TITLE}>
        {state.error ? <LoadError error={state.error} onRetry={() => void state.reload()} what={TITLE} stage={5} /> : <p className="muted">불러오는 중…</p>}
      </AttendeeShell>
    )
  }

  const saveBlock = form.dirty ? '입력을 먼저 저장하세요' : null
  const doPublish = () => void state.run('publish', () => api.publishEventPage(eventId))
  const doExport = async () => {
    state.clearActionError()
    try {
      const r = await api.exportEventPage(eventId)
      if (isJob(r)) {
        setJobKind('export')
        job.start(r)
      } else {
        await state.reload()
        state.bumpInputs()
      }
    } catch (e) {
      // 409 page_gate(문의처·이름 등 관문)·작업 겹침은 위 오류 칸으로
      state.fail(e, 'export')
    }
  }
  /** 입력 오류 줄을 누르면 그 탭(또는 왼쪽 칸)으로 옮겨 칸에 초점을 준다. */
  const goField = (place: FormPlace, field: string | null) => {
    if (place !== 'basics') setTab(place)
    setTimeout(() => {
      const el = field ? document.getElementById(field) : null
      if (el) {
        el.scrollIntoView({ block: 'center' })
        el.focus()
      }
    }, 0)
  }

  return (
    <AttendeeShell eventId={eventId} title={TITLE} badges={<EventStatusBadge status={view.status} />}>
      {settings && !settings.webapp_url && <NeedWebappBox />}
      {/* 잠긴 칸보다 먼저 보이게 3열 위에 둔다(좁으면 왼쪽 첫 화면 칸이 맨 위로 쌓인다) */}
      {!wide && (
        <p className="small muted" role="note">
          좁은 화면에서는 보기만 합니다. 고치거나 올리려면 넓은 화면에서 여세요.
        </p>
      )}
      <AttendeeColumns
        left={
          <fieldset className="s5-narrow-lock" disabled={!wide}>
            <BasicsForm form={form} view={view} eventId={eventId} />
          </fieldset>
        }
        right={<EventFindingsPanel findings={view.findings} eventId={eventId} onGo={goField} />}
      >
        <fieldset className="s5-narrow-lock" disabled={!wide}>
          {/* 바뀜 띠: 웹 앱판 [다시 올리기]·HTML 판 [다시 내보내기](9장). 저장 안 한 고침·공개 관문 오류가 있으면 막는다 */}
          <ChangeBand
            changes={view.changes}
            actions={{ republish: doPublish, reexport: () => void doExport() }}
            busy={state.busy !== null || job.active}
            blocked={{ republish: saveBlock ?? view.publish_gate ?? null, reexport: saveBlock ?? view.publish_gate ?? null }}
          />
        </fieldset>
        {/* 저장 막대는 가운데 칸 위에 붙어 있다(긴 탭 아래쪽·왼쪽 칸에서 고쳐도 바로 저장) */}
        <fieldset className="s5-narrow-lock s5e-savebar-wrap" disabled={!wide}>
          <SaveBar form={form} onGo={goField} onRevert={() => setAskRevert(true)} />
        </fieldset>
        <TopActionError state={state} form={form} tab={tab} />
        <AttendeeTabs tabs={TABS} value={tab} onChange={setTab} label={`${TITLE} 탭`} idBase={ID} />
        <div role="tabpanel" id={`${ID}-panel`} aria-labelledby={`${ID}-tab-${tab}`}>
          <fieldset className="s5-narrow-lock" disabled={!wide}>
            {tab === 'intro' && (
              <IntroTab
                eventId={eventId}
                state={state}
                form={form}
                view={view}
                job={job}
                runningKind={runningKind}
                draftFindings={draftFindings}
                clearDraftFindings={() => setDraftFindings(null)}
                onDraft={(j) => {
                  setDraftFindings(null)
                  setJobKind('draft')
                  job.start(j)
                }}
              />
            )}
            {tab === 'directions' && <DirectionsTab eventId={eventId} state={state} form={form} view={view} />}
            {tab === 'notices' && <NoticesTab form={form} view={view} />}
            {tab === 'scope' && <ScopeTab eventId={eventId} state={state} form={form} view={view} />}
            {tab === 'preview' && <PreviewTab eventId={eventId} form={form} view={view} />}
            {tab === 'publish' && (
              <PublishTab
                eventId={eventId}
                state={state}
                form={form}
                view={view}
                runningKind={runningKind}
                onPublish={doPublish}
                onExport={() => void doExport()}
                onGo={goField}
              >
                {runningKind === 'export' && <AttendeeJobLine state={job} />}
              </PublishTab>
            )}
          </fieldset>
        </div>
      </AttendeeColumns>
      <ConfirmDialog
        open={askRevert}
        title="저장하지 않은 고침을 모두 되돌릴까요?"
        confirmLabel="되돌리기"
        danger
        onConfirm={() => {
          form.revert()
          setAskRevert(false)
        }}
        onCancel={() => setAskRevert(false)}
      >
        <p className="small">왼쪽 첫 화면 칸과 모든 탭에서 고친 내용이 마지막으로 저장한 값으로 돌아갑니다. 되돌린 고침은 다시 살릴 수 없습니다.</p>
      </ConfirmDialog>
      <LeaveGuardDialog guard={guard} saveLabel="입력 저장" />
    </AttendeeShell>
  )
}

const ACTION_LABELS: Record<string, string> = { publish: '올리기', export: '내보내기', open: '공개하기' }

/**
 * 화면 위 오류 칸 하나. 관문(409 page_gate·export_gate 등)에 걸리면 '아래 n가지를 고치세요' 한 줄과 목록을 한 번만 그린다.
 * 소개글 확인(intro_check)의 걸린 줄은 소개글 탭이 보인다. 가져오기 실패는 가져올 값을 넣으라고 안내한다.
 */
function TopActionError({ state, form, tab }: { state: EventPageState; form: EventInputsState; tab: Tab }) {
  const e = state.actionError
  if (!e) return null
  const common = { error: e, onClose: state.clearActionError, onReload: () => void form.reload() }
  if (state.failed === 'import' && isPageGate(e)) {
    return <PageActionError {...common} hint="3단계 참석자 안내 문안에 주소·주차를 먼저 넣은 뒤 다시 가져오세요." />
  }
  if (e instanceof ApiError && e.code === 'intro_check') {
    return (
      <PageActionError
        {...common}
        message="소개글 검사에 걸려 확인하지 못했습니다."
        hint={tab === 'intro' ? '아래 [확인] 단추 밑에 걸린 줄이 있습니다. 고친 뒤 다시 [확인]하세요.' : '[소개글] 탭에서 걸린 줄을 보고 고치세요.'}
      />
    )
  }
  const fs = e instanceof ApiError ? e.findings ?? [] : []
  if (fs.length > 0) {
    const what = (state.failed && ACTION_LABELS[state.failed]) || null
    return (
      <PageActionError {...common} message={`${what ? `${what} 전에` : '먼저'} 아래 ${fs.length}가지를 고치세요.`} hint={null}>
        <FindingList findings={fs} />
      </PageActionError>
    )
  }
  // 목록 없는 관문 오류는 본문이 곧 조건이라 덧붙이는 안내를 뺀다
  return <PageActionError {...common} hint={isPageGate(e) ? null : undefined} />
}

function isJob(r: unknown): r is JobView {
  return !!r && typeof r === 'object' && 'id' in r && 'state' in r && 'step' in r
}

function EventStatusBadge({ status }: { status: PageStatus }) {
  return <Badge tone={eventPageStatusTone(status)}>{EVENT_PAGE_STATUS_LABELS[status]}</Badge>
}

/** 막힌 단추 옆에 보이는 이유 한 줄(마우스를 올리지 않아도 보인다). */
function Why({ children }: { children: ReactNode }) {
  return <span className="small warn-text s5e-why">{children}</span>
}

/** 저장하지 않은 고침 때문에 막혔을 때: 이유와 그 자리의 [입력 저장]. */
function SaveFirst({ form }: { form: EventInputsState }) {
  if (!form.dirty) return null
  const bad = form.errors.length > 0
  return (
    <Why>
      저장하지 않은 고침이 있어 막혔습니다.{' '}
      {bad ? (
        '위 저장 막대의 입력 오류를 먼저 고치세요.'
      ) : (
        <button type="button" className="secondary small-btn" disabled={form.busy} onClick={() => void form.save()}>
          {form.busy ? '저장 중…' : '입력 저장'}
        </button>
      )}
    </Why>
  )
}

/**
 * 검사 판(올리기·내보내기 관문). 줄을 누르면 그 칸이 있는 탭으로 옮겨 칸에 초점을 준다(입력 오류 줄과 같은 방식).
 * 식순·대상·문의처처럼 행사 기본정보에서 고칠 것은 그 화면 링크를 단다.
 */
function EventFindingsPanel({ findings, eventId, onGo }: { findings: Finding[]; eventId: string; onGo: (place: FormPlace, field: string | null) => void }) {
  const sorted = [...findings].sort((a, b) => (a.level === b.level ? 0 : a.level === '오류' ? -1 : 1))
  const hid = `${ID}-findings-h`
  const infoCount = findings.filter((f) => f.level === '정보').length
  return (
    <section className="card" aria-labelledby={hid}>
      <h2 id={hid}>검사</h2>
      <div className="s3-badges">
        {/* 공용 개수 배지는 정보도 '주의'로 센다 — 이 판은 줄마다 정보 배지를 달므로 개수도 따로 센다 */}
        <FindingCounts findings={findings.filter((f) => f.level !== '정보')} okText={findings.length ? '오류·주의 없음' : '검사 이상 없음'} />
        {infoCount > 0 && <Badge tone="info">정보 {infoCount}</Badge>}
      </div>
      {sorted.length === 0 ? (
        <p className="small muted">걸린 것이 없습니다.</p>
      ) : (
        <ul className="s3-findings s5e-findings">
          {sorted.map((f, i) => {
            const spot = findingSpot(f, ID)
            const head = (
              <span className="small">
                {f.level === '오류' ? <Badge tone="danger">오류</Badge> : f.level === '정보' ? <Badge tone="info">정보</Badge> : <Badge tone="warn">주의</Badge>}{' '}
                <strong>{f.kind}</strong>
              </span>
            )
            return (
              <li key={`${f.kind}-${i}`} className={f.level === '오류' ? 'err' : undefined}>
                {spot && 'place' in spot ? (
                  <button type="button" className="s5e-errlink s5e-findlink" onClick={() => onGo(spot.place, spot.field)}>
                    {head}
                    <span className="small s5e-findmsg">{f.message}</span>
                    <span className="small s5e-findgo">{PLACE_LABELS[spot.place]}에서 고치기</span>
                  </button>
                ) : (
                  <>
                    {head}
                    <p className="small">{f.message}</p>
                    {spot && (
                      <p className="small">
                        <Link to={`/events/${encodeURIComponent(eventId)}/edit`}>행사 기본정보에서 고치기</Link>
                      </p>
                    )}
                  </>
                )}
                {f.excerpt && <p className="small muted">{f.excerpt}</p>}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

/** 저장 막대: 탭 어디서 고쳐도 여기서 저장한다. 입력 오류 줄을 누르면 그 칸으로 간다. */
function SaveBar({ form, onGo, onRevert }: { form: EventInputsState; onGo: (place: FormPlace, field: string | null) => void; onRevert: () => void }) {
  if (!form.draft) return null
  return (
    <div className="s5e-savebar">
      {form.errors.length > 0 && (
        <ul className="small error-text s5r-errors">
          {form.errors.map((e) => (
            <li key={`${e.place}-${e.field}-${e.text}`}>
              <button type="button" className="s5e-errlink" onClick={() => onGo(e.place, e.field)}>
                {formErrorText(e)}
              </button>
            </li>
          ))}
        </ul>
      )}
      <PageActionError error={form.saveError} onClose={form.clearSaveError} onReload={() => void form.reload()} />
      <div className="row-gap wrap">
        <button type="button" disabled={form.busy || !form.dirty || form.errors.length > 0} onClick={() => void form.save()}>
          {form.busy ? '저장 중…' : '입력 저장'}
        </button>
        {form.dirty && (
          <>
            <button type="button" className="secondary" disabled={form.busy} onClick={onRevert}>
              되돌리기
            </button>
            <span className="small warn-text">
              저장하지 않은 고침이 있습니다.{form.errors.length > 0 && ' 위 입력 오류를 고쳐야 저장할 수 있습니다.'}
            </span>
          </>
        )}
        {form.note && !form.dirty && (
          <span className="small" role="status">
            {form.note}
          </span>
        )}
      </div>
    </div>
  )
}

// ---- 왼쪽: 첫 화면 칸 ---------------------------------------------------------------------------

function BasicsForm({ form, view, eventId }: { form: EventInputsState; view: EventPageView; eventId: string }) {
  const { draft } = form
  const [check, setCheck] = useState<Finding[] | null>(null)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)
  if (form.loadError) return <ErrorBox message={form.loadError} />
  if (!draft) return <p className="muted small">입력을 읽는 중…</p>
  const set = form.patch
  const sug = view.headline_suggestion
  const checkHeadline = async () => {
    setChecking(true)
    setCheckError(null)
    try {
      setCheck((await api.checkEventIntro(eventId, { text: draft.headline, kind: 'headline' })).findings)
    } catch (e) {
      setCheckError(errorMessage(e))
    } finally {
      setChecking(false)
    }
  }
  return (
    <section className="card s5r-form" aria-labelledby={`${ID}-basics-h`}>
      <h2 id={`${ID}-basics-h`}>첫 화면</h2>
      <p className="small muted">행사명·일시·장소·대상·주관은 행사 정보에서 그대로 가져옵니다. 여기서는 소개 페이지에만 쓰는 칸을 정합니다.</p>
      <fieldset disabled={form.busy} className="s5r-fs">
        <label htmlFor={`${ID}-headline`}>
          한 줄 요약 <span className="small muted">({draft.headline.length}/80)</span>
          <input
            id={`${ID}-headline`}
            maxLength={80}
            value={draft.headline}
            placeholder="비우면 첫 화면에서 이 줄을 뺍니다"
            onChange={(e) => {
              setCheck(null)
              set({ headline: e.target.value })
            }}
          />
        </label>
        <p className="small muted">날짜·시각·장소는 쓰지 마세요. 그 값은 아래 정보 칸에 따로 나옵니다.</p>
        {sug && sug !== draft.headline && (
          <p className="small">
            제안: <span className="muted">{sug}</span>{' '}
            <button type="button" className="secondary small-btn" onClick={() => set({ headline: sug })}>
              제안값 넣기
            </button>
          </p>
        )}
        {draft.headline.trim() && (
          <div className="s5r-subline">
            <button type="button" className="secondary small-btn" disabled={checking} onClick={() => void checkHeadline()}>
              {checking ? '검사 중…' : '한 줄 요약 검사'}
            </button>
            {check && check.length === 0 && <span className="small">걸린 것이 없습니다.</span>}
            {checkError && <span className="small error-text">{checkError}</span>}
          </div>
        )}
        {check && check.length > 0 && <FindingList findings={check} />}

        <label htmlFor={`${ID}-fee`}>
          비용
          <input id={`${ID}-fee`} maxLength={40} value={draft.fee} placeholder="무료" onChange={(e) => set({ fee: e.target.value })} />
        </label>

        <label htmlFor={`${ID}-apply`}>
          외부 신청 주소 <span className="small muted">(https만)</span>
          <input
            id={`${ID}-apply`}
            type="url"
            maxLength={300}
            value={draft.apply_url}
            placeholder="https://forms.gle/…"
            onChange={(e) => set({ apply_url: e.target.value })}
          />
        </label>
        <p className="small muted">
          {view.recruit_linked
            ? '이 행사에는 참석자 모집 페이지가 있어 [신청하기]가 모집 페이지로 갑니다. 이 칸은 쓰지 않습니다.'
            : '이 앱 모집 페이지 없이 구글폼 등으로 받을 때만 씁니다. 비우면 포스터의 신청 방법 한 줄을 보입니다.'}
        </p>

        <label htmlFor={`${ID}-until`}>
          전체 내용을 보여 줄 마지막 시각
          <input
            id={`${ID}-until`}
            type="datetime-local"
            value={kstLocal(draft.visible_until)}
            onChange={(e) => set({ visible_until: fromKstLocal(e.target.value) })}
          />
        </label>
        <p className="small muted">
          비우면 행사가 끝나고 30일 뒤까지입니다. 그 뒤에는 행사명·문의처만 남은 안내 화면으로 바뀝니다.
          {draft.visible_until && (
            <>
              {' '}
              <button type="button" className="secondary small-btn" onClick={() => set({ visible_until: null })}>
                기본값으로
              </button>
            </>
          )}
        </p>

        <label className="check">
          <input type="checkbox" checked={!draft.noindex} onChange={(e) => set({ noindex: !e.target.checked })} /> HTML 판을 검색엔진에 싣기
        </label>
        <p className="small muted">기본은 싣지 않습니다. 실으면 행사가 끝난 뒤에도 검색에 남을 수 있습니다. 웹 앱판은 구글이 정해서 바꿀 수 없습니다.</p>
      </fieldset>
    </section>
  )
}

// ---- [소개글] ---------------------------------------------------------------------------------

function IntroTab({
  eventId,
  state,
  form,
  view,
  job,
  runningKind,
  draftFindings,
  clearDraftFindings,
  onDraft,
}: {
  eventId: string
  state: EventPageState
  form: EventInputsState
  view: EventPageView
  job: AttendeeJobState
  runningKind: 'draft' | 'export' | null
  draftFindings: Finding[] | null
  clearDraftFindings: () => void
  onDraft: (j: JobView) => void
}) {
  const { draft, saved } = form
  const [findings, setFindings] = useState<Finding[] | null>(null)
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [askDraft, setAskDraft] = useState(false)
  // [확인]을 눌렀던 글 — 글이 바뀌면 그때의 걸린 줄은 보이지 않는다
  const [triedText, setTriedText] = useState<string | null>(null)
  if (!draft || !saved) return <p className="muted small">입력을 읽는 중…</p>
  const confirmed = saved.inputs.intro
  const text = draft.intro_draft
  const tooLong = text.length > INTRO_MAX
  const sameAsConfirmed = !!confirmed && text.trim() === confirmed.trim()

  const startDraft = async () => {
    setAskDraft(false)
    setError(null)
    setFindings(null)
    try {
      onDraft(await api.startEventIntroDraft(eventId))
    } catch (e) {
      setError(e)
    }
  }
  const runCheck = async () => {
    setChecking(true)
    setError(null)
    try {
      setFindings((await api.checkEventIntro(eventId, { text, kind: 'intro' })).findings)
      clearDraftFindings()
    } catch (e) {
      setError(e)
    } finally {
      setChecking(false)
    }
  }
  const confirm = async () => {
    setError(null)
    setTriedText(text.trim())
    const v = await state.run('confirm', () => api.confirmEventIntro(eventId, { text: text.trim() }), ['intro_draft'])
    if (v) setFindings(null)
  }
  // 확정이 422(intro_check)로 걸리면 오류 본문의 findings를 짚어 보인다. 다른 오류(올리기 관문 등)는 위 오류 칸이 보인다
  const introCheckError = state.actionError instanceof ApiError && state.actionError.code === 'intro_check' ? state.actionError : null
  const confirmFindings = introCheckError && triedText === text.trim() ? introCheckError.findings : undefined
  /** 초안 글이 바뀌면 지난 검사·확인 결과를 지운다. */
  const onTextChange = (v: string) => {
    setFindings(null)
    clearDraftFindings()
    if (introCheckError) state.clearActionError()
    form.patch({ intro_draft: v })
  }
  const draftRunning = runningKind === 'draft'
  const otherRunning = job.active && !draftRunning

  return (
    <div className="s5r-tab">
      {view.intro_stale && (
        <CautionBox>
          <strong>소개글을 다시 보세요.</strong> 소개글을 확인한 뒤 행사명·종류·목적·개요·식순 주제가 바뀌었습니다. 앱이 저절로 다시 쓰지 않습니다 — 글을 고치거나 그대로
          다시 [확인]하세요.
        </CautionBox>
      )}
      <section className="card" aria-labelledby={`${ID}-intro-ok-h`}>
        <h3 id={`${ID}-intro-ok-h`}>
          올라갈 소개글 {saved.inputs.intro_confirmed_at ? <Badge tone="ok">확인함</Badge> : <Badge tone="warn">아직</Badge>}
        </h3>
        {confirmed ? (
          <>
            <div className="s5e-intro-text">
              {confirmed.split(/\n\s*\n/).map((p, i) => (
                <p key={i}>{p}</p>
              ))}
            </div>
            {saved.inputs.intro_confirmed_at && <p className="small muted">확인 {formatStamp(saved.inputs.intro_confirmed_at)}</p>}
          </>
        ) : (
          <p className="small muted">아직 확인한 소개글이 없습니다. 확인한 글만 페이지에 올라갑니다(없으면 소개 구간을 숨깁니다).</p>
        )}
      </section>

      <section className="card" aria-labelledby={`${ID}-intro-h`}>
        <h3 id={`${ID}-intro-h`}>초안 쓰기·고치기</h3>
        <p className="small muted">
          AI가 행사 정보와 계획서를 바탕으로 참석자에게 말하듯 두세 문단을 씁니다. 날짜·요일·시각·장소·금액·인원 수·사람 이름은 쓰지 않습니다 — 그 값은 정보 칸에 따로
          나옵니다. 행사명은 써도 됩니다.
        </p>
        <div className="row-gap wrap">
          <button
            type="button"
            disabled={job.active || form.dirty || state.busy !== null}
            onClick={() => (text.trim() ? setAskDraft(true) : void startDraft())}
          >
            {draftRunning ? '쓰는 중…' : 'AI로 초안 만들기'}
          </button>
          {confirmed && !sameAsConfirmed && (
            <button type="button" className="secondary" disabled={draftRunning} onClick={() => onTextChange(confirmed)}>
              확인한 글 불러와 고치기
            </button>
          )}
          {!job.active && <SaveFirst form={form} />}
          {otherRunning && <Why>HTML 내보내기가 끝나면 누를 수 있습니다.</Why>}
        </div>
        {draftRunning && <AttendeeJobLine state={job} />}
        <label htmlFor={`${ID}-intro-draft`}>
          초안{' '}
          <span className={`small ${tooLong ? 'error-text' : 'muted'}`}>
            ({text.length}/{INTRO_MAX})
          </span>
          <textarea
            id={`${ID}-intro-draft`}
            rows={12}
            maxLength={4000}
            value={text}
            placeholder="[AI로 초안 만들기]를 누르거나 직접 쓰세요. 문단 사이는 빈 줄로 나눕니다."
            onChange={(e) => onTextChange(e.target.value)}
          />
        </label>
        {tooLong && <p className="small error-text">{INTRO_MAX.toLocaleString()}자를 넘으면 확인할 수 없습니다. 줄여 주세요.</p>}
        <div className="row-gap wrap">
          <button type="button" className="secondary" disabled={!text.trim() || checking} onClick={() => void runCheck()}>
            {checking ? '검사 중…' : '검사'}
          </button>
          <button type="button" disabled={!text.trim() || tooLong || state.busy !== null || job.active} onClick={() => void confirm()}>
            {state.busy === 'confirm' ? '확인하는 중…' : '확인(이 글로 올리기)'}
          </button>
          {draftRunning && <Why>초안을 쓰는 동안에는 확인할 수 없습니다.</Why>}
          {otherRunning && <Why>HTML 내보내기가 끝나면 확인할 수 있습니다.</Why>}
        </div>
        <p className="small muted">
          [확인]을 누르면 검사를 한 번 더 돌린 뒤 이 글이 &lsquo;올라갈 소개글&rsquo;이 됩니다. 걸린 줄이 있으면 확인되지 않습니다. 이미 올린 페이지에는 [다시 올리기]를 해야
          바뀝니다.
        </p>
        {error !== null && <ErrorBox message={errorMessage(error)} />}
        {draftFindings && !findings && (
          <div role="status">
            <p className="small">
              <strong>새 초안 검사 결과</strong>
            </p>
            {draftFindings.length ? <FindingList findings={draftFindings} /> : <p className="small">새 초안에 걸린 것이 없습니다.</p>}
          </div>
        )}
        {findings && (findings.length ? <FindingList findings={findings} /> : <p className="small" role="status">걸린 것이 없습니다.</p>)}
        {confirmFindings && confirmFindings.length > 0 && (
          <>
            <p className="small error-text">[확인]이 걸린 줄:</p>
            <FindingList findings={confirmFindings} />
          </>
        )}
      </section>
      <ConfirmDialog
        open={askDraft}
        title="지금 초안을 새 AI 초안으로 바꿀까요?"
        confirmLabel="새 초안 만들기"
        onConfirm={() => void startDraft()}
        onCancel={() => setAskDraft(false)}
      >
        <p className="small">고치던 초안이 새 글로 바뀝니다. 이미 확인한 소개글은 그대로 남습니다.</p>
      </ConfirmDialog>
    </div>
  )
}

// ---- [찾아오는 길] ----------------------------------------------------------------------------

function DirectionsTab({ eventId, state, form, view }: { eventId: string; state: EventPageState; form: EventInputsState; view: EventPageView }) {
  const { draft } = form
  if (!draft) return <p className="muted small">입력을 읽는 중…</p>
  const d = draft.directions
  const set = form.patchDirections
  const doImport = () => void state.run('import', () => api.importEventDirections(eventId), ['directions', 'directions_imported_sha'])
  const importBtn = (label: string) => (
    <button type="button" className="secondary small-btn" disabled={state.busy !== null || form.dirty} onClick={doImport}>
      {state.busy === 'import' ? '가져오는 중…' : label}
    </button>
  )
  const setLink = (i: number, l: EventPageLink) => set({ links: d.links.map((x, j) => (j === i ? l : x)) })
  const text = (key: 'address' | 'parking' | 'transit' | 'arrive_by' | 'bring' | 'etc', label: string, max: number, opts: { rows?: number; ph?: string } = {}) => (
    <label htmlFor={`${ID}-d-${key}`}>
      {label} <span className="small muted">({d[key].length}/{max})</span>
      {opts.rows ? (
        <textarea id={`${ID}-d-${key}`} rows={opts.rows} maxLength={max} value={d[key]} placeholder={opts.ph} onChange={(e) => set({ [key]: e.target.value })} />
      ) : (
        <input id={`${ID}-d-${key}`} maxLength={max} value={d[key]} placeholder={opts.ph} onChange={(e) => set({ [key]: e.target.value })} />
      )}
    </label>
  )
  return (
    <div className="s5r-tab">
      {view.directions_differ && (
        <CautionBox>
          <strong>안내 문안과 다릅니다.</strong> 참석자 안내 문안(3단계)의 주소·주차·도착 시각이 이 페이지 값과 다릅니다. 문자 안내와 웹 안내가 엇갈리지 않게 맞추세요.{' '}
          {importBtn('가져오기')}
        </CautionBox>
      )}
      <section className="card s5r-fs" aria-labelledby={`${ID}-dir-h`}>
        <h3 id={`${ID}-dir-h`}>찾아오는 길</h3>
        <p className="small muted">비운 칸은 페이지에서 뺍니다. 지도는 끼우지 않고 [지도 보기] 링크로 둡니다.</p>
        <div className="s5r-subline">
          {importBtn('안내 문안에서 가져오기')}
          <span className="small muted">주소·주차 안내·링크·도착 시각을 가져와 덮어씁니다.</span>
          <SaveFirst form={form} />
        </div>
        <fieldset disabled={form.busy} className="s5r-fs">
          {text('address', '주소', 100, { ph: '예: 울산광역시 남구 대학로 93' })}
          <label htmlFor={`${ID}-d-map`}>
            지도 주소 <span className="small muted">(https만)</span>
            <input
              id={`${ID}-d-map`}
              type="url"
              maxLength={300}
              value={d.map_url}
              placeholder="비우면 행사 장소에 적은 지도 주소를 씁니다"
              onChange={(e) => set({ map_url: e.target.value })}
            />
          </label>
          {text('parking', '주차', 200, { rows: 2 })}
          {text('transit', '대중교통', 200, { rows: 2 })}
          {text('arrive_by', '도착 시각', 40, { ph: '예: 13:50까지 도착' })}
          {text('bring', '준비물', 200, { rows: 2 })}
          <fieldset>
            <legend>링크({LINK_MAX}개까지)</legend>
            <p className="small muted">배치도·주차 안내처럼 참고할 곳. 새 창으로 열립니다.</p>
            {d.links.map((l, i) => (
              <div key={i} className="row-gap s5r-line s5e-link-row">
                <input id={`${ID}-link-${i}-name`} aria-label={`링크 ${i + 1} 이름`} maxLength={40} value={l.name} placeholder="이름(예: 배치도)" onChange={(e) => setLink(i, { ...l, name: e.target.value })} />
                <input
                  id={`${ID}-link-${i}-url`}
                  aria-label={`링크 ${i + 1} 주소`}
                  type="url"
                  maxLength={300}
                  value={l.url}
                  placeholder="https://…"
                  onChange={(e) => setLink(i, { ...l, url: e.target.value })}
                />
                <button type="button" className="secondary small-btn" onClick={() => set({ links: d.links.filter((_, j) => j !== i) })}>
                  빼기
                </button>
              </div>
            ))}
            {d.links.length < LINK_MAX && (
              <button type="button" className="secondary small-btn" onClick={() => set({ links: [...d.links, { name: '', url: '' }] })}>
                링크 더하기
              </button>
            )}
          </fieldset>
          {text('etc', '기타', 300, { rows: 3, ph: '예: 온라인 접속 주소, 행사장 출입 안내' })}
        </fieldset>
      </section>
    </div>
  )
}

// ---- [알림] -----------------------------------------------------------------------------------

function NoticesTab({ form, view }: { form: EventInputsState; view: EventPageView }) {
  const { draft } = form
  if (!draft) return <p className="muted small">입력을 읽는 중…</p>
  const list = draft.notices
  const full = list.length >= NOTICE_MAX
  const setList = (notices: EventPageNotice[]) => form.patch({ notices })
  const move = (i: number, by: number) => {
    const j = i + by
    if (j < 0 || j >= list.length) return
    const next = [...list]
    ;[next[i], next[j]] = [next[j], next[i]]
    setList(next)
  }
  // 바뀜 알림 초안 중 아직 넣지 않은 것만
  const suggestions = view.notice_suggestions.filter((s) => !list.some((n) => n.text.trim() === s.text.trim()))
  return (
    <div className="s5r-tab">
      {suggestions.length > 0 && (
        <section className="card" aria-labelledby={`${ID}-sug-h`}>
          <h3 id={`${ID}-sug-h`}>
            알림 초안 <Badge tone="info">일시·장소 바뀜</Badge>
          </h3>
          <p className="small muted">이미 공개한 일시·장소가 바뀌었습니다. [넣기]를 눌러야 알림에 들어갑니다. 넣은 뒤 저장하고 다시 올리세요.</p>
          <ul className="s5e-notice-sug">
            {suggestions.map((s) => (
              <li key={s.text}>
                <span className="small">
                  {formatDateKo(s.date, false)} · {s.text}
                </span>{' '}
                <button
                  type="button"
                  className="secondary small-btn"
                  disabled={full}
                  onClick={() => setList([{ ...s }, ...list])}
                >
                  넣기
                </button>
              </li>
            ))}
          </ul>
          {full && <p className="small warn-text">알림은 {NOTICE_MAX}개까지입니다. 아래에서 하나를 빼야 넣을 수 있습니다.</p>}
        </section>
      )}
      <section className="card" aria-labelledby={`${ID}-notice-h`}>
        <h3 id={`${ID}-notice-h`}>
          알림 <span className="small muted">({list.length}/{NOTICE_MAX})</span>
        </h3>
        <p className="small muted">
          첫 화면 바로 아래에 보입니다. 날짜와 한두 줄(120자)로 씁니다. 위에 있을수록 먼저 보입니다(새로 더한 알림은 맨 아래에 붙으니 ↑로 올리세요). 최근 7일 것에는
          &lsquo;새&rsquo; 표시가 붙습니다. 글을 쓰지 않은 알림은 저장할 때 뺍니다.
        </p>
        {list.length === 0 && <p className="small muted">알림이 없으면 이 구간을 숨깁니다.</p>}
        <fieldset disabled={form.busy} className="s5r-fs">
          {list.map((n, i) => (
            <div key={i} className="s5e-notice-row">
              <input
                id={`${ID}-notice-${i}-date`}
                type="date"
                aria-label={`알림 ${i + 1} 날짜`}
                value={n.date}
                onChange={(e) => setList(list.map((x, j) => (j === i ? { ...x, date: e.target.value } : x)))}
              />
              <input
                id={`${ID}-notice-${i}-text`}
                aria-label={`알림 ${i + 1} 글`}
                maxLength={120}
                value={n.text}
                placeholder="예: 주차장이 붐비니 대중교통을 이용해 주세요."
                onChange={(e) => setList(list.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))}
              />
              <span className="row-gap s5e-notice-btns">
                <button type="button" className="secondary small-btn" disabled={i === 0} aria-label={`알림 ${i + 1} 위로`} onClick={() => move(i, -1)}>
                  ↑
                </button>
                <button
                  type="button"
                  className="secondary small-btn"
                  disabled={i === list.length - 1}
                  aria-label={`알림 ${i + 1} 아래로`}
                  onClick={() => move(i, 1)}
                >
                  ↓
                </button>
                <button type="button" className="secondary small-btn" onClick={() => setList(list.filter((_, j) => j !== i))}>
                  빼기
                </button>
              </span>
            </div>
          ))}
          {!full && (
            <button type="button" className="secondary small-btn" onClick={() => {
                setList(addBlankNotice(list, kstToday()))
                setTimeout(() => document.getElementById(`${ID}-notice-${list.length}-text`)?.focus(), 0)
              }}>
              알림 더하기
            </button>
          )}
        </fieldset>
      </section>
    </div>
  )
}

// ---- [공개 범위] -------------------------------------------------------------------------------

function ScopeTab({ eventId, state, form, view }: { eventId: string; state: EventPageState; form: EventInputsState; view: EventPageView }) {
  const { draft, saved } = form
  const [askConsent, setAskConsent] = useState(false)
  const [askRecruitClose, setAskRecruitClose] = useState(false)
  const [recruitBusy, setRecruitBusy] = useState(false)
  const [recruitMsg, setRecruitMsg] = useState<string | null>(null)
  const [recruitError, setRecruitError] = useState<string | null>(null)
  if (!draft || !saved) return <p className="muted small">입력을 읽는 중…</p>
  const namesOn = draft.show_speaker_names

  const consent = async () => {
    const v = await state.run('consent', () => api.confirmSpeakerConsent(eventId), ['show_speaker_names'])
    if (v) setAskConsent(false)
  }
  const closeRecruit = async () => {
    setRecruitBusy(true)
    setRecruitError(null)
    try {
      await api.setAttendeePageStatus(eventId, 'recruit_page', 'closed')
      setAskRecruitClose(false)
      setRecruitMsg('모집 페이지를 닫았습니다. 소개 페이지의 신청 버튼은 ‘접수 마감’으로 바뀝니다.')
      void state.reload()
    } catch (e) {
      setRecruitError(errorMessage(e))
    } finally {
      setRecruitBusy(false)
    }
  }
  const setStatus = (s: EventStatus) => form.patch({ event_status: s })

  return (
    <div className="s5r-tab">
      <section className="card" aria-labelledby={`${ID}-names-h`}>
        <h3 id={`${ID}-names-h`}>발표자 이름</h3>
        <p className="small muted">기본은 일정·발표 카드에 소속과 발표 주제만 보입니다. 사진은 넣지 않습니다.</p>
        <label className="check">
          <input
            type="checkbox"
            checked={namesOn}
            disabled={state.busy !== null}
            onChange={(e) => {
              if (e.target.checked) {
                // 켜기는 동의 확인 창을 거친다(서버가 speaker_consent_at을 찍는다). 저장 안 한 고침이 있으면 먼저 저장
                if (form.dirty) return
                setAskConsent(true)
              } else {
                form.patch({ show_speaker_names: false })
              }
            }}
          />{' '}
          발표자 이름을 공개합니다
        </label>
        {!namesOn && form.dirty && <p className="small muted">이름 공개를 켜려면 고친 입력을 먼저 저장하세요.</p>}
        {namesOn && saved.inputs.speaker_consent_at && (
          <p className="small">
            <Badge tone="info">공개</Badge> 발표자에게 공개 동의를 받았다고 확인함 · {formatStamp(saved.inputs.speaker_consent_at)}
          </p>
        )}
        {saved.inputs.show_speaker_names && !namesOn && <p className="small warn-text">저장하면 이름을 내립니다. 이미 올린 페이지는 [다시 올리기]를 해야 바뀝니다.</p>}
      </section>

      <section className="card" aria-labelledby={`${ID}-status-h`}>
        <h3 id={`${ID}-status-h`}>행사 상태</h3>
        <fieldset className="s5r-fs" disabled={form.busy}>
          <legend className="sr-only">행사 상태</legend>
          {EVENT_STATUSES.map((s) => (
            <label key={s} className="check">
              <input type="radio" name={`${ID}-evst`} checked={draft.event_status === s} onChange={() => setStatus(s)} /> {s}
            </label>
          ))}
          {draft.event_status !== '정상' && (
            <label htmlFor={`${ID}-note`}>
              안내 한 줄 <span className="small muted">({draft.status_note.length}/80)</span>
              <input
                id={`${ID}-note`}
                maxLength={80}
                value={draft.status_note}
                placeholder={draft.event_status === '연기' ? '예: 일정은 추후 안내드립니다' : '예: 사정으로 행사를 열지 않습니다'}
                onChange={(e) => form.patch({ status_note: e.target.value })}
              />
            </label>
          )}
        </fieldset>
        {draft.event_status === '취소' && (
          <p className="small muted">페이지 맨 위에 &lsquo;취소된 행사입니다&rsquo; 띠가 붙고, 신청 버튼·캘린더 추가·아래 신청 막대가 숨습니다.</p>
        )}
        {draft.event_status === '연기' && (
          <p className="small muted">맨 위에 &lsquo;일정이 연기되었습니다&rsquo; 띠가 붙고, 일시 줄은 &lsquo;추후 안내&rsquo;로 바뀌며 신청 버튼·캘린더 추가가 숨습니다.</p>
        )}
        {draft.event_status !== '정상' && view.recruit_linked && view.apply_state !== 'closed' && (
          <CautionBox>
            <strong>모집 페이지도 닫으세요.</strong> 소개 페이지에서는 신청 버튼이 숨지만, 모집 페이지 주소를 아는 사람은 아직 신청할 수 있습니다.{' '}
            <button type="button" className="secondary small-btn" disabled={recruitBusy} onClick={() => setAskRecruitClose(true)}>
              모집 페이지 닫기
            </button>
          </CautionBox>
        )}
        {recruitMsg && (
          <p className="small" role="status">
            {recruitMsg}
          </p>
        )}
        {recruitError && <ErrorBox message={recruitError} />}
        {draft.event_status !== saved.inputs.event_status && view.exported_at && (
          <p className="small warn-text">HTML 판이 있습니다. 저장한 뒤 [올리기] 탭에서 다시 내보내 올린 곳에 다시 올려야 바뀝니다.</p>
        )}
        {draft.event_status !== saved.inputs.event_status && <p className="small muted">저장한 뒤 [다시 올리기]를 해야 페이지에 반영됩니다.</p>}
      </section>

      <ConfirmDialog
        open={askConsent}
        title="발표자 이름을 공개할까요?"
        confirmLabel="받았습니다"
        busy={state.busy === 'consent'}
        onConfirm={() => void consent()}
        onCancel={() => setAskConsent(false)}
      >
        <p className="small">{SPEAKER_CONSENT_TEXT}</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={askRecruitClose}
        title="참석자 모집 페이지를 닫을까요?"
        confirmLabel="모집 닫기"
        danger
        busy={recruitBusy}
        onConfirm={() => void closeRecruit()}
        onCancel={() => setAskRecruitClose(false)}
      >
        <p className="small">닫으면 모집 페이지에 &lsquo;접수가 끝났습니다&rsquo;가 보이고 새 신청을 받지 않습니다. 이미 받은 신청은 모집 화면에서 그대로 가져올 수 있습니다.</p>
        <p className="small">
          <Link to={`/events/${encodeURIComponent(eventId)}/pages/recruit_page`}>모집 화면</Link>에서도 닫을 수 있습니다.
        </p>
      </ConfirmDialog>
    </div>
  )
}

// ---- [미리보기] -------------------------------------------------------------------------------

/**
 * 실제 화면 틀(Page.html)로 서버가 그린 HTML을 sandbox iframe으로 띄운다(5-5).
 * sandbox는 스크립트만 허용한다(allow-same-origin 없음 — 앱 출처·쿠키에 닿지 않는다). 링크는 열리지 않는다.
 */
function PreviewTab({ eventId, form, view }: { eventId: string; form: EventInputsState; view: EventPageView }) {
  const [mode, setMode] = useState<EventPagePreviewView>('mobile')
  const [html, setHtml] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const seq = useRef(0)
  const savedSha = form.saved?.sha256 ?? ''
  const load = useCallback(async () => {
    const my = ++seq.current
    setLoading(true)
    setError(null)
    try {
      const h = await api.getEventPagePreview(eventId, mode)
      if (my === seq.current) setHtml(h)
    } catch (e) {
      if (my === seq.current) setError(errorMessage(e))
    } finally {
      if (my === seq.current) setLoading(false)
    }
  }, [eventId, mode])
  // 저장·올리기로 입력이 바뀌면 다시 그린다
  useEffect(() => {
    void load()
  }, [load, savedSha, view.published_at])
  return (
    <div className="s5r-tab">
      <InfoBox>
        실제 웹 앱 화면 위쪽에는 구글 안내 띠가 붙습니다. 모집 상태는 지금 앱이 아는 값({APPLY_STATE_LABELS[view.apply_state]})으로 그렸습니다. 미리보기 안의 링크는 열리지 않습니다.
      </InfoBox>
      {form.dirty && <p className="small warn-text">저장한 입력으로 그립니다. 고친 것을 보려면 먼저 [입력 저장]을 누르세요.</p>}
      <div className="row-gap wrap" role="group" aria-label="미리보기 모양">
        <button type="button" className={mode === 'mobile' ? undefined : 'secondary'} aria-pressed={mode === 'mobile'} onClick={() => setMode('mobile')}>
          휴대폰
        </button>
        <button type="button" className={mode === 'desktop' ? undefined : 'secondary'} aria-pressed={mode === 'desktop'} onClick={() => setMode('desktop')}>
          PC
        </button>
        <button type="button" className="secondary small-btn" disabled={loading} onClick={() => void load()}>
          {loading ? '그리는 중…' : '다시 그리기'}
        </button>
      </div>
      {error && <ErrorBox message={error} />}
      {html !== null && (
        <div className={`s5e-preview ${mode}`}>
          <iframe title={`소개 페이지 미리보기(${mode === 'mobile' ? '휴대폰' : 'PC'})`} sandbox="allow-scripts" srcDoc={html} className="s5e-preview-frame" />
        </div>
      )}
    </div>
  )
}

// ---- [올리기] ---------------------------------------------------------------------------------

function PublishTab({
  eventId,
  state,
  form,
  view,
  runningKind,
  onPublish,
  onExport,
  onGo,
  children,
}: {
  eventId: string
  state: EventPageState
  form: EventInputsState
  view: EventPageView
  runningKind: 'draft' | 'export' | null
  onPublish: () => void
  onExport: () => void
  onGo: (place: FormPlace, field: string | null) => void
  children?: ReactNode
}) {
  const inputs = form.saved?.inputs ?? view.inputs
  const status = view.status
  const busy = state.busy !== null
  const checked = !!inputs.test_checked_at
  const block = form.dirty ? '입력을 먼저 저장하세요' : null
  // 검사 판 오류(서버 관문과 같은 것): 준비·닫힘의 첫 올리기도 미리 막는다. 저장 안 한 고침이 있으면 그 이유가 먼저
  const gate = view.publish_gate
  const gateSpot = gateField(gate, ID)
  const [dialog, setDialog] = useState<'close' | 'rotate1' | 'rotate2' | null>(null)
  const go = async (name: string, fn: () => Promise<EventPageView>) => {
    const v = await state.run(name, fn)
    if (v) setDialog(null)
  }
  return (
    <div className="s5r-tab">
      <section className="card" aria-labelledby={`${ID}-pub-h`}>
        <h3 id={`${ID}-pub-h`}>
          웹 앱에 올리기 <EventStatusBadge status={status} />
        </h3>
        {gate && (
          <p className="small error-text" role="note">
            올리기 전에 풀어야 할 것: {gate}
            {gateSpot && (
              <>
                {' '}
                <button type="button" className="secondary small-btn" onClick={() => onGo(gateSpot.place, gateSpot.field)}>
                  그 칸으로 가기
                </button>
              </>
            )}
          </p>
        )}
        <div className="row-gap wrap">
          {(status === 'draft' || status === 'closed') && (
            <button type="button" disabled={busy || !!block || !!gate} onClick={onPublish}>
              {state.busy === 'publish' ? '올리는 중…' : status === 'draft' ? '페이지 올리기(시험)' : '다시 올리기(시험)'}
            </button>
          )}
          {(status === 'test' || status === 'open') && (
            <button type="button" className="secondary" disabled={busy || !!block || !!gate} onClick={onPublish}>
              {state.busy === 'publish' ? '올리는 중…' : '다시 올리기'}
            </button>
          )}
          {status === 'test' && (
            <button
              type="button"
              disabled={busy || !checked || !!gate}
              onClick={() => void go('open', () => api.openEventPage(eventId))}
            >
              {state.busy === 'open' ? '공개하는 중…' : '공개'}
            </button>
          )}
          {(status === 'test' || status === 'open') && (
            <button type="button" className="secondary" disabled={busy} onClick={() => setDialog('close')}>
              닫기
            </button>
          )}
          {block && <SaveFirst form={form} />}
          {!block && gate && <Why>위 &lsquo;올리기 전에 풀어야 할 것&rsquo;을 고치고 저장하면 누를 수 있습니다.</Why>}
          {!block && !gate && status === 'test' && !checked && <Why>[공개]는 아래 휴대폰 확인을 마쳐야 누를 수 있습니다.</Why>}
        </div>
        {status === 'draft' && (
          <p className="small muted">처음 올리면 &lsquo;시험 중&rsquo;입니다. 주소를 아는 사람만 볼 수 있고 맨 위에 &lsquo;시험 중 — 아직 공개 전입니다&rsquo; 띠가 붙습니다.</p>
        )}
        {status === 'closed' && (
          <p className="small muted">
            닫은 페이지는 행사명·문의처만 남은 안내 화면입니다. 다시 열려면 [다시 올리기(시험)] → 휴대폰으로 확인 → [공개] 순서로 하세요.
          </p>
        )}
        {status === 'test' && (
          <section className={`s5r-gate${checked ? ' done' : ''}`} aria-labelledby={`${ID}-gate-h`}>
            <h4 id={`${ID}-gate-h`}>
              휴대폰 확인 {checked ? <Badge tone="ok">확인함</Badge> : <Badge tone="warn">아직</Badge>}
            </h4>
            {checked ? (
              <p className="small">확인 {formatStamp(inputs.test_checked_at)}. 이제 [공개]할 수 있습니다.</p>
            ) : (
              <>
                <ol className="small s5-steps">
                  <li>아래 QR을 담당자 휴대폰 카메라로 찍거나 주소를 휴대폰으로 보내 엽니다.</li>
                  <li>행사명·일시·장소·신청 버튼·찾아오는 길이 제대로 보이는지, 글자가 너무 작지 않은지 봅니다.</li>
                  <li>[휴대폰으로 열어 봤습니다]를 누릅니다. 그래야 [공개]가 열립니다.</li>
                </ol>
                <button type="button" disabled={busy || !view.link} onClick={() => void state.run('checked', () => api.markEventPageTestChecked(eventId))}>
                  {state.busy === 'checked' ? '적는 중…' : '휴대폰으로 열어 봤습니다'}
                </button>
              </>
            )}
          </section>
        )}
        {view.published_at && <p className="small muted">마지막으로 올림 {formatStamp(view.published_at)}</p>}
      </section>

      <section className="card" aria-labelledby={`${ID}-qr-h`}>
        <h3 id={`${ID}-qr-h`}>주소·QR</h3>
        <QrView eventId={eventId} module="event_page" access="info" link={view.link} />
        {view.link && (
          <p className="small muted">
            이 주소를 공문·부서 홈페이지 공지에도 함께 실으세요. 참석자는 공지에 실린 주소와 비교해 부서 페이지가 맞는지 확인합니다. 외부 단축 주소는 쓰지 않습니다.
          </p>
        )}
        {view.link && (
          <div className="s5r-subline">
            <button type="button" className="secondary small-btn" disabled={busy} onClick={() => setDialog('rotate1')}>
              소개 주소 바꾸기
            </button>
          </div>
        )}
      </section>

      <PosterQrCard eventId={eventId} state={state} form={form} view={view} />

      <ExportCard eventId={eventId} state={state} form={form} view={view} runningKind={runningKind} onExport={onExport}>
        {children}
      </ExportCard>

      <ConfirmDialog
        open={dialog === 'close'}
        title="소개 페이지를 닫을까요?"
        confirmLabel="닫기"
        danger
        busy={state.busy === 'close'}
        onConfirm={() => void go('close', () => api.closeEventPage(eventId))}
        onCancel={() => setDialog(null)}
      >
        <p className="small">
          닫으면 같은 주소·QR로 들어와도 행사명과 문의처만 남은 안내 화면이 보입니다. 소개글·일정은 웹 앱에서 지웁니다(저장 공간을 비웁니다).
        </p>
        <p className="small">참석자에게 보이는 안내 문구:</p>
        <ul className="small">
          {closedNoticeLines(inputs.event_status).map((l) => (
            <li key={l.when}>
              {l.when && <>{l.when}: </>}&lsquo;{l.text}&rsquo;
            </li>
          ))}
        </ul>
        <p className="small muted">다시 열려면 [다시 올리기(시험)] → 휴대폰으로 확인 → [공개] 순서로 합니다.</p>
        {view.exported_at && (
          <p className="small warn-text">HTML 판은 앱이 내리거나 지울 수 없습니다. 올린 곳에서 HTML 판을 직접 내리거나 다시 내보내 올려 주세요.</p>
        )}
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === 'rotate1'}
        title="소개 주소를 바꿀까요?"
        confirmLabel="계속"
        danger
        onConfirm={() => setDialog('rotate2')}
        onCancel={() => setDialog(null)}
      >
        <p className="s5e-big-warn">인쇄한 포스터·현수막의 QR이 24시간 뒤 열리지 않습니다. 인쇄물을 다시 내야 합니다.</p>
        <p className="small">주소가 엉뚱한 곳에 퍼졌을 때만 바꿉니다. 옛 주소는 24시간 동안만 받아 줍니다. 공지에 실은 주소도 새 주소로 바꿔야 합니다.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === 'rotate2'}
        title="정말 바꿀까요? 되돌릴 수 없습니다"
        confirmLabel="새 주소로 바꾸기"
        danger
        busy={state.busy === 'rotate'}
        onConfirm={() => void go('rotate', () => api.rotateEventPage(eventId))}
        onCancel={() => setDialog(null)}
      >
        <p className="small">
          {view.printed
            ? '이미 인쇄·발주한 기록이 있어 포스터 QR 칸은 저절로 바꾸지 않습니다. 바꾼 뒤 [포스터 QR을 소개 주소로]를 누르고 포스터·현수막·슬라이드를 다시 만들어야 합니다.'
            : '포스터 QR 칸이 이 소개 페이지를 가리키고 있으면 새 주소로 함께 바뀝니다(비었거나 다른 주소면 그대로). 바꾼 뒤 포스터·현수막·슬라이드를 다시 만들어야 QR이 새 주소가 됩니다.'}
        </p>
      </ConfirmDialog>
    </div>
  )
}

const POSTER_STATE_TEXT: Record<EventPageView['poster_qr_state'], string> = {
  event_page: '이 행사 소개 페이지를 가리킵니다',
  stale: '옛 소개 주소(또는 다른 판)를 가리킵니다',
  recruit: '이 행사 모집 페이지를 가리킵니다',
  external: '바깥 신청 주소(구글폼 등)를 가리킵니다',
  empty: '비어 있습니다',
  other: '다른 주소가 들어 있습니다',
}

/** 포스터 QR 연결(6-4): 지금 가리키는 곳 · 소개 주소로 바꾸기 · 외부 주소 옮기기 · 인쇄 뒤 경고 · 공개 전 인쇄 경고. */
function PosterQrCard({ eventId, state, form, view }: { eventId: string; state: EventPageState; form: EventInputsState; view: EventPageView }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [ask, setAsk] = useState<'replace' | 'external' | null>(null)
  const st = view.poster_qr_state
  const go = async (body: { replace?: boolean; take_external?: boolean }) => {
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      const r = await api.eventPagePosterQr(eventId, body)
      setAsk(null)
      setMsg(POSTER_RESULT_TEXT[r.result])
      await state.reload()
      // 외부 주소를 옮기면 apply_url이 바뀐다
      state.bumpInputs(body.take_external ? ['apply_url'] : [])
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const target = view.qr_link
  const draft = form.draft
  const canExport = !!form.saved?.inputs.export_verified_at && !!form.saved?.inputs.export_base_url
  const caution = posterCaution(st, view.status, form.saved?.inputs.qr_target ?? view.inputs.qr_target)
  return (
    <section className="card" aria-labelledby={`${ID}-pqr-h`}>
      <h3 id={`${ID}-pqr-h`}>포스터·현수막 QR</h3>
      <p className="small">
        지금 포스터 QR 칸: <strong>{POSTER_STATE_TEXT[st]}</strong>
        {view.poster_qr_url && (
          <>
            <br />
            <span className="small muted s5e-url">{view.poster_qr_url}</span>
          </>
        )}
      </p>
      {caution === 'not_open' && (
        <CautionBox>
          <strong>아직 공개 전</strong> — QR로 들어오면 &lsquo;시험 중&rsquo; 띠가 보입니다. 포스터·현수막을 인쇄·발주하기 전에 [공개]하세요.
        </CautionBox>
      )}
      {caution === 'closed' && (
        <CautionBox>
          <strong>소개 페이지를 닫았습니다</strong> — QR로 들어오면 행사명·문의처만 남은 안내 화면이 보입니다. 다시 열려면 [다시 올리기(시험)] → 휴대폰으로 확인 →
          [공개] 순서로 하세요.
        </CautionBox>
      )}
      {caution === 'stale' && (
        <CautionBox>
          <strong>포스터 QR이 옛 소개 주소(또는 다른 판)를 가리킵니다.</strong> 이대로 포스터를 다시 내면 옛 QR이 찍힙니다. 아래 [포스터 QR을 소개 주소로]를 누르세요.
        </CautionBox>
      )}
      {view.printed && st !== 'event_page' && (
        <CautionBox>
          이미 인쇄·발주한 포스터·현수막의 QR은 {st === 'recruit' ? '모집 페이지' : st === 'stale' ? '옛 소개 주소' : '지금 주소'}를 가리킵니다. 앱이 저절로 바꾸지
          않습니다.
        </CautionBox>
      )}
      {draft && (
        <fieldset className="s5r-fs">
          <legend>QR이 가리킬 판</legend>
          <label className="check">
            <input type="radio" name={`${ID}-qrt`} checked={draft.qr_target === 'webapp'} onChange={() => form.patch({ qr_target: 'webapp' })} /> 웹 앱판(기본)
          </label>
          <label className="check">
            <input
              type="radio"
              name={`${ID}-qrt`}
              checked={draft.qr_target === 'export'}
              disabled={!canExport}
              onChange={() => form.patch({ qr_target: 'export' })}
            />{' '}
            HTML 판 {!canExport && <span className="small muted">(올린 주소를 넣고 [확인]해야 고를 수 있습니다)</span>}
          </label>
          {draft.qr_target !== (form.saved?.inputs.qr_target ?? draft.qr_target) && (
            <p className="small muted">
              저장하면 &lsquo;QR이 가리킬 주소&rsquo;가 바뀝니다.{' '}
              {view.printed
                ? '이미 인쇄·발주한 기록이 있어 포스터 QR 칸은 저절로 바꾸지 않습니다 — 저장한 뒤 [포스터 QR을 소개 주소로]를 누르세요.'
                : '포스터 QR 칸이 이 소개 페이지를 가리키고 있으면 함께 바뀝니다(비었거나 다른 주소면 그대로).'}
            </p>
          )}
        </fieldset>
      )}
      {target && (
        <p className="small muted">
          QR이 가리킬 주소: <span className="s5e-url">{target}</span>
        </p>
      )}
      {view.link && st !== 'event_page' && (
        <div className="s5r-subline">
          <button
            type="button"
            className="secondary small-btn"
            disabled={busy}
            onClick={() => (st === 'external' ? setAsk('external') : st === 'empty' && !view.printed ? void go({}) : setAsk('replace'))}
          >
            포스터 QR을 소개 주소로
          </button>
        </div>
      )}
      {msg && (
        <p className="small" role="status">
          {msg}
        </p>
      )}
      {error && <ErrorBox message={error} />}
      <ConfirmDialog
        open={ask === 'replace'}
        title="포스터 QR 칸을 소개 주소로 바꿀까요?"
        confirmLabel="소개 주소로 바꾸기"
        busy={busy}
        onConfirm={() => void go({ replace: true })}
        onCancel={() => setAsk(null)}
      >
        <p className="small">바꾸면 이미 만든 포스터·현수막·슬라이드에 &lsquo;바뀜&rsquo;이 뜹니다. 소개 페이지의 [신청하기]가 모집 페이지로 이어집니다.</p>
        {view.printed && <p className="small warn-text">이미 인쇄·발주한 것은 되돌릴 수 없습니다. 바꾸면 인쇄물을 다시 내야 QR이 같아집니다.</p>}
      </ConfirmDialog>
      <ConfirmDialog
        open={ask === 'external'}
        title={view.recruit_linked ? '포스터 QR을 소개 주소로 바꿀까요?' : '이 주소를 소개 페이지 [신청하기]로 옮기고 QR을 소개 주소로 바꿀까요?'}
        confirmLabel={view.recruit_linked ? '소개 주소로 바꾸기' : '옮기고 바꾸기'}
        busy={busy}
        onConfirm={() => void go({ replace: true, take_external: true })}
        onCancel={() => setAsk(null)}
      >
        <p className="small">{externalMoveText(view.recruit_linked)}</p>
        {view.poster_qr_url && <p className="small muted s5e-url">{view.poster_qr_url}</p>}
        {view.printed && <p className="small warn-text">이미 인쇄·발주한 것은 되돌릴 수 없습니다.</p>}
      </ConfirmDialog>
    </section>
  )
}

const POSTER_RESULT_TEXT: Record<EventPosterQrView['result'], string> = {
  filled: '포스터 QR 칸에 소개 주소를 넣었습니다. 포스터·현수막·슬라이드에 ‘바뀜’이 뜨면 다시 만드세요.',
  same: '포스터 QR 칸에 이미 소개 주소가 들어 있습니다.',
  other: '포스터 QR 칸에 다른 주소가 있어 바꾸지 않았습니다.',
  printed: '이미 인쇄·발주한 기록이 있어 바꾸지 않았습니다.',
  external: '포스터 QR 칸에 바깥 신청 주소가 있어 바꾸지 않았습니다.',
  none: '넣을 주소가 없습니다. 먼저 페이지를 올리세요.',
}

/** HTML 내보내기(7장): 폴더·zip 만들기 · 올린 주소 넣기와 확인 · 카톡 미리보기 캐시 안내. */
function ExportCard({
  eventId,
  state,
  form,
  view,
  runningKind,
  onExport,
  children,
}: {
  eventId: string
  state: EventPageState
  form: EventInputsState
  view: EventPageView
  runningKind: 'draft' | 'export' | null
  onExport: () => void
  children?: ReactNode
}) {
  const exporting = runningKind === 'export'
  const [dlError, setDlError] = useState<string | null>(null)
  const draft = form.draft
  const saved = form.saved?.inputs
  const block = form.dirty ? '입력을 먼저 저장하세요' : null
  const base = draft?.export_base_url.trim() ?? ''
  const verify = () => void state.run('verify', () => api.verifyEventPageExport(eventId, base), ['export_base_url', 'export_verified_at', 'qr_target'])
  const download = async () => {
    setDlError(null)
    try {
      await downloadFile(eventPageExportDownloadUrl(eventId), '행사소개.zip')
    } catch (e) {
      setDlError(errorMessage(e))
    }
  }
  return (
    <section className="card" aria-labelledby={`${ID}-exp-h`}>
      <h3 id={`${ID}-exp-h`}>
        HTML 내보내기 {view.exported_at && view.export_changed && <Badge tone="warn">다시 내보내기 필요</Badge>}
      </h3>
      <p className="small muted">
        같은 내용을 한 폴더(index.html·배너·캘린더 파일)와 zip으로 만듭니다. index.html을 파일 그대로 올려 그 주소로 열리는 곳(부서 서버 등)에 사람이 올립니다.
      </p>
      <div className="row-gap wrap">
        <button type="button" disabled={state.busy !== null || runningKind !== null || !!block} onClick={onExport}>
          {exporting ? '만드는 중…' : view.exported_at ? 'HTML 다시 내보내기' : 'HTML 내보내기'}
        </button>
        {view.exported_at && (
          <button type="button" className="secondary" onClick={() => void download()}>
            zip 받기
          </button>
        )}
        {block && <SaveFirst form={form} />}
        {runningKind === 'draft' && <Why>소개글 초안 작업이 끝나면 누를 수 있습니다.</Why>}
      </div>
      {children}
      {dlError && <p className="small error-text">{dlError}</p>}
      {view.exported_at && <p className="small muted">마지막으로 내보냄 {formatStamp(view.exported_at)}</p>}
      {view.exported_at && view.export_dir && (
        <p className="small">
          만든 폴더: 행사 폴더 안 &lsquo;<span className="s5e-url">{view.export_dir}</span>&rsquo; 폴더(찾기 어려우면 Finder·파일 탐색기 검색에 이 이름을
          넣으세요). 올릴 때는 이 폴더 안 파일을 모두 함께 올리고, index.html이 첫 화면입니다. [zip 받기]로 같은 파일을 한 번에 받을 수도 있습니다.
        </p>
      )}
      {view.exported_at && view.export_changed && (
        <CautionBox>
          <p className="small">HTML 판이 지금 내용과 다릅니다. 다시 내보내 올린 곳에 다시 올리세요.</p>
          <ul className="small">
            <li>다시 올린 뒤 카카오 공유 디버거(developers.kakao.com 도구 &gt; 공유 디버거)에 주소를 넣고 [캐시 초기화]를 누르세요.</li>
            <li>이미 대화방에 공유된 미리보기는 바뀌지 않을 수 있으니 알림으로 다시 알리세요.</li>
          </ul>
        </CautionBox>
      )}
      <p className="small muted">
        게시판 글에 붙이면 본문과 신청 링크만 보이고, 카톡 미리보기·주소 확인·상태 배지는 되지 않습니다.
      </p>
      {draft && (
        <div className="s5r-fs">
          <label htmlFor={`${ID}-base`}>
            올린 주소 <span className="small muted">(https만)</span>
            <input
              id={`${ID}-base`}
              type="url"
              maxLength={300}
              value={draft.export_base_url}
              placeholder="https://부서서버/행사소개/"
              onChange={(e) => form.patch({ export_base_url: e.target.value })}
            />
          </label>
          {!base && <p className="small muted">올린 주소를 넣으면 카톡 미리보기에 배너가 뜹니다(넣은 뒤 다시 내보내세요).</p>}
          <div className="s5r-subline">
            <button
              type="button"
              className="secondary small-btn"
              disabled={!base || !isHttpsOrEmpty(base) || state.busy !== null || !view.exported_at}
              onClick={verify}
            >
              {state.busy === 'verify' ? '확인하는 중…' : '확인'}
            </button>
            <span className="small muted">앱이 이 주소를 한 번 열어 이 행사의 표식이 맞는지 봅니다(누를 때만 바깥에 접속).</span>
            {!view.exported_at && <Why>먼저 [HTML 내보내기]로 만든 파일을 올린 곳에 올려야 확인할 수 있습니다.</Why>}
            {view.exported_at && !base && <Why>올린 주소를 넣어야 확인할 수 있습니다.</Why>}
          </div>
          {saved?.export_verified_at && saved.export_base_url === base && (
            <p className="small">
              <Badge tone="ok">확인함</Badge> {formatStamp(saved.export_verified_at)} · 이제 포스터 QR이 HTML 판을 가리키게 할 수 있습니다.
            </p>
          )}
          {view.export_link && (
            <p className="small">
              HTML 판 주소: <span className="s5e-url">{view.export_link}</span> <CopyButton label="주소 복사" getText={() => view.export_link ?? ''} />
            </p>
          )}
        </div>
      )}
    </section>
  )
}
