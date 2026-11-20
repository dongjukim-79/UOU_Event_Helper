// 포스터 화면(stage4-design 7-3 2 — 화면 갈래 A).
// 왼쪽 입력(PosterInputs: 행사 성격 한 줄[제안값 확인]·문구 초안·신청·문의처·QR·시그니처·시안 수·콘셉트·판형·이전 행사 가져오기)
// 가운데 탭 [시안](PosterVariants: 차례로 만들며 하나씩 썸네일·검사 수·[대표로]) ·
//          [대표 시안](PosterCurrent: PNG·문구 표·[말로 고치기]·[HTML 고치기]) ·
//          [판형](PosterFormats: 판형별 PNG·PDF·HTML 묶음·맞춤 걸음·검사 목록·판형 고정·문구 덮어쓰기·[출력])
// 오른쪽 검사 판. AI HTML은 띄우지 않는다(질문 33) — HTML은 글자 칸에만, 미리보기는 서버 PNG.
// 외부로 나가는 자유 글에 행사 사실이 섞이면 서버가 422 promo_fact_leak으로 멈추고, 화면은 그 칸을 짚는다(2-6).
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  errorMessage,
  isJobBusy,
  isMaskCheckError,
  isPromoConflict,
  isPromoFactLeak,
  isPromoNoVariant,
  maskCandidatesOf,
  type JobView,
  type MaskCheckView,
  type PromoInputs,
  type PromoVariant,
  type PromoView,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import MaskConfirm from '../doc/MaskConfirm'
import {
  PromoColumns,
  PromoFileList,
  PromoFindingCounts,
  PromoFindingsPanel,
  PromoJobLine,
  PromoLoadError,
  PromoShell,
  PromoTabs,
  usePromoJob,
  useLoad,
  useWideScreen,
} from './common'
import PosterCurrent from './PosterCurrent'
import PosterFormats from './PosterFormats'
import PosterInputs from './PosterInputs'
import PosterVariants from './PosterVariants'
import { inputsPayload, leakFields, sameInputs, type LeakField } from './posterLogic'
import './poster.css'

type Tab = 'variants' | 'current' | 'formats'
const TABS = [
  { id: 'variants', label: '시안' },
  { id: 'current', label: '대표 시안' },
  { id: 'formats', label: '판형' },
] as const

/** 시안이 하나씩 저장되는 동안 화면을 다시 읽는 간격(썸네일을 바로 띄우려고). */
const LIVE_RELOAD_MS = 3000

type Pending =
  | { what: 'variants' }
  | { what: 'revise'; request: string }
  | { what: 'format_ai'; fid: string }
  | { what: 'render'; formats: string[] }

export default function PosterPage({ eventId }: { eventId: string }) {
  const load = useLoad<PromoView<PromoInputs>>(() => api.getPoster(eventId), [eventId])
  const v = load.data
  const wide = useWideScreen()
  const [tab, setTab] = useState<Tab>('variants')

  // ---- 입력 초안 ----
  const [draft, setDraft] = useState<PromoInputs | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [savedMsg, setSavedMsg] = useState<string | null>(null)
  const dirty = !!v && !!draft && !sameInputs(draft, v.inputs)
  const draftRef = useRef(draft)
  draftRef.current = draft
  // 처음 읽었을 때, 그리고 저장한 값이 바뀌었는데 고치던 것이 없을 때 초안을 새로 채운다
  const inputsKey = v ? JSON.stringify(v.inputs) : ''
  const lastInputsKey = useRef('')
  useEffect(() => {
    if (!v) return
    const prevSaved = lastInputsKey.current ? (JSON.parse(lastInputsKey.current) as PromoInputs) : null
    lastInputsKey.current = inputsKey
    const cur = draftRef.current
    if (!cur || (prevSaved && sameInputs(cur, prevSaved))) setDraft(v.inputs)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inputsKey])

  // ---- 작업 ----
  const [pending, setPending] = useState<Pending | null>(null)
  const pendingRef = useRef<Pending | null>(null)
  const [pins, setPins] = useState<Record<string, string | null>>({})
  const onFinish = useCallback(
    async (job: JobView) => {
      const was = pendingRef.current
      pendingRef.current = null
      setPending(null)
      const nv = await load.reload()
      // '이 판형만 AI 시안'이 끝나면 서버가 새 시안을 그 판형에 고정한다 — 화면도 기억한다
      if (job.state === 'done' && was?.what === 'format_ai' && nv) {
        const mine = nv.variants.filter((x) => x.origin === 'format_ai' && x.for_format === was.fid)
        const newest = mine.sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0]
        if (newest) setPins((p) => ({ ...p, [was.fid]: newest.id }))
      }
      if (job.state === 'done' && was?.what === 'revise') setTab('variants')
    },
    // load.reload는 바뀌지 않는다
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )
  const job = usePromoJob(v?.running_job, (j) => void onFinish(j))
  const running = job.active

  // 시안을 만드는 동안 몇 초마다 다시 읽어 끝난 시안을 바로 띄운다
  const reload = load.reload // useCallback이라 바뀌지 않는다
  useEffect(() => {
    if (!running) return
    const t = window.setInterval(() => void reload(), LIVE_RELOAD_MS)
    return () => window.clearInterval(t)
  }, [running, reload])

  // ---- 오류·확인 ----
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [leak, setLeak] = useState<{ message: string; fields: Partial<Record<LeakField, string[]>> } | null>(null)
  const [mask, setMask] = useState<{ view: MaskCheckView; retry: () => void } | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const clearProblems = () => {
    setActionError(null)
    setLeak(null)
    setNotice(null)
  }

  const saveInputs = async (): Promise<boolean> => {
    if (!draft) return false
    setSaving(true)
    setSaveError(null)
    setSavedMsg(null)
    try {
      const saved = await api.savePosterInputs(eventId, inputsPayload(draft))
      setDraft(saved)
      lastInputsKey.current = JSON.stringify(saved)
      await load.reload()
      setSavedMsg('저장했습니다.')
      return true
    } catch (e) {
      setSaveError(errorMessage(e))
      return false
    } finally {
      setSaving(false)
    }
  }

  /** 작업 시작(202). 422 promo_fact_leak은 칸을 짚고, mask_check는 확인 판을 띄운 뒤 다시 보낸다. */
  const startJob = async (what: Pending, call: (namesConfirmed: boolean) => Promise<JobView>, namesConfirmed = false): Promise<boolean> => {
    clearProblems()
    setBusy(true)
    try {
      const j = await call(namesConfirmed)
      pendingRef.current = what
      setPending(what)
      job.start(j)
      void load.reload()
      return true
    } catch (e) {
      if (isPromoFactLeak(e)) {
        setLeak({ message: errorMessage(e), fields: leakFields(errorMessage(e)) })
      } else if (isMaskCheckError(e)) {
        const cands = maskCandidatesOf(e) ?? []
        setMask({
          view: { external: true, provider_id: null, provider_name: '학외 공급자', candidates: cands, masked: [] },
          retry: () => void startJob(what, call, true),
        })
      } else if (isJobBusy(e)) {
        setActionError('이 포스터 작업이 이미 돌고 있습니다. 끝난 뒤 다시 하세요.')
        void load.reload()
      } else if (isPromoNoVariant(e)) {
        setActionError('대표 시안을 먼저 고르세요.')
      } else {
        setActionError(errorMessage(e))
      }
      return false
    } finally {
      setBusy(false)
    }
  }

  const generate = async () => {
    if (!draft) return
    if (dirty && !(await saveInputs())) return
    await startJob({ what: 'variants' }, (nc) => api.posterVariants(eventId, { count: draft.variants, names_confirmed: nc }))
  }
  const revise = (request: string) =>
    startJob({ what: 'revise', request }, (nc) => api.posterRevise(eventId, { request, names_confirmed: nc }))
  const formatAi = (fid: string) => {
    void startJob({ what: 'format_ai', fid }, (nc) => api.posterFormatAi(eventId, fid, { names_confirmed: nc }))
  }
  const render = (formats: string[], outputs: Array<'png' | 'pdf' | 'html'>) => {
    void startJob({ what: 'render', formats }, () => api.renderPoster(eventId, { formats, outputs }))
  }
  const previewRender = () => render(['a4_p'], ['png'])

  const choose = async (x: PromoVariant) => {
    if (!v) return
    let replace = false
    if (v.user_edited) {
      replace = window.confirm('대표 시안을 직접 고친 내용이 있습니다.\n고친 판은 따로 보존하고, 이 시안으로 바꿀까요?')
      if (!replace) return
    }
    clearProblems()
    setBusy(true)
    try {
      const nv = await api.posterChoose(eventId, x.id, { base_sha256: v.current_sha256, replace_current: replace })
      load.setData(nv)
      setNotice(`'${x.concept || x.id}' 시안을 대표로 골랐습니다. [대표 시안] 탭에서 문구를 고치거나 [판형] 탭에서 출력하세요.`)
    } catch (e) {
      if (isPromoConflict(e)) {
        setActionError(errorMessage(e))
        void load.reload()
      } else setActionError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const pin = async (fid: string, vid: string | null) => {
    const nv = await api.setPosterFormatVariant(eventId, fid, vid)
    load.setData(nv)
    setPins((p) => ({ ...p, [fid]: vid }))
  }

  const blockReason = !draft
    ? null
    : !draft.brief.trim()
      ? '행사 성격 한 줄을 먼저 적으세요.'
      : !draft.brief_confirmed
        ? '행사 성격 한 줄을 확인(체크)해야 시안을 만들 수 있습니다.'
        : null

  return (
    <PromoShell
      eventId={eventId}
      title="포스터"
      badges={
        v && (
          <>
            <PromoFindingCounts findings={v.findings} />
            {v.chosen_variant ? <Badge tone="info">대표 시안 있음</Badge> : <Badge tone="plain">대표 시안 없음</Badge>}
            {v.user_edited && <Badge tone="plain">직접 고침</Badge>}
            {v.variants.length > 0 && <Badge tone="plain">시안 {v.variants.length}</Badge>}
          </>
        )
      }
    >
      {load.error && !v ? (
        <PromoLoadError error={load.error} onRetry={() => void load.reload()} what="포스터" />
      ) : !v || !draft ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          {/* 바뀜 띠 — [다시 출력]은 저장된 출력 판형을 PNG·PDF로 다시 낸다(출력이 근거를 새로 찍어 항목이 꺼진다) */}
          <ChangeBand
            changes={v.changes}
            actions={{ reprint: () => render(v.inputs.formats, ['png', 'pdf']) }}
            busy={running || busy || saving}
            blocked={{
              reprint: dirty
                ? '입력을 먼저 저장하세요'
                : !v.chosen_variant
                  ? '대표 시안을 먼저 고르세요'
                  : v.inputs.formats.length === 0
                    ? '출력할 판형을 먼저 고르세요'
                    : null,
            }}
          />
          <PromoJobLine state={job} />
          {running && pending?.what === 'variants' && <p className="small muted p4p-live">시안을 하나씩 만드는 중입니다. 끝난 시안은 [시안] 탭에 바로 나타납니다.</p>}
          {leak && (
            <div className="notice notice-error p4p-leak" role="alert">
              <strong>외부 AI로 보내지 않았습니다.</strong> {leak.message}
              <p className="small">날짜·시각·장소·행사명·연락처는 앱이 표식 자리에 끼웁니다. 짚은 칸에서 지운 뒤 다시 하세요.</p>
            </div>
          )}
          {actionError && <ErrorBox message={actionError} />}
          {notice && <InfoBox>{notice}</InfoBox>}
          {mask && (
            <MaskConfirm
              eventId={eventId}
              view={mask.view}
              what="포스터 시안"
              onCancel={() => setMask(null)}
              onProceed={() => {
                const r = mask.retry
                setMask(null)
                r()
              }}
            />
          )}
          <PromoColumns
            left={
              wide ? (
                <PosterInputs
                  eventId={eventId}
                  view={v}
                  draft={draft}
                  setDraft={(d) => {
                    setDraft(d)
                    setSavedMsg(null)
                  }}
                  dirty={dirty}
                  saving={saving}
                  saveError={saveError}
                  savedMsg={savedMsg}
                  onSave={() => void saveInputs()}
                  leak={leak?.fields ?? {}}
                  locked={running}
                  onImported={(nv, note) => {
                    load.setData(nv)
                    setNotice(note)
                  }}
                />
              ) : (
                <section className="card" aria-labelledby="p4p-narrow-h">
                  <h2 id="p4p-narrow-h">입력</h2>
                  <p className="small muted">입력·시안 만들기·HTML 고치기는 넓은 화면(PC)에서 합니다. 이 화면에서는 시안과 출력 결과를 봅니다.</p>
                  <p className="small">행사 성격: {v.inputs.brief || '(비어 있음)'}</p>
                </section>
              )
            }
            right={
              <>
                <PromoFindingsPanel findings={v.findings} />
                <section className="card" aria-labelledby="p4-poster-files-h">
                  <h2 id="p4-poster-files-h">출력 파일</h2>
                  <PromoFileList eventId={eventId} module="poster" files={v.files} />
                </section>
              </>
            }
          >
            <PromoTabs tabs={TABS} value={tab} onChange={setTab} label="포스터 화면" idBase="p4-poster" />
            <div id="p4-poster-panel" role="tabpanel" aria-labelledby={`p4-poster-tab-${tab}`}>
              {tab === 'variants' && (
                <PosterVariants
                  eventId={eventId}
                  view={v}
                  running={running}
                  busy={busy || saving}
                  count={draft.variants}
                  canGenerate={wide && !blockReason}
                  blockReason={wide ? blockReason : '시안 만들기는 넓은 화면에서 합니다.'}
                  onGenerate={() => void generate()}
                  onChoose={(x) => void choose(x)}
                />
              )}
              {tab === 'current' && (
                <PosterCurrent
                  eventId={eventId}
                  view={v}
                  wide={wide}
                  running={running}
                  busy={busy}
                  leak={leak?.fields ?? {}}
                  setView={(nv) => load.setData(nv)}
                  reload={() => load.reload()}
                  onPreviewRender={previewRender}
                  onRevise={revise}
                />
              )}
              {tab === 'formats' && (
                <PosterFormats
                  eventId={eventId}
                  view={v}
                  wide={wide}
                  running={running}
                  busy={busy}
                  pins={pins}
                  onPin={pin}
                  onFormatAi={formatAi}
                  onRender={render}
                  setView={(nv) => load.setData(nv)}
                />
              )}
            </div>
          </PromoColumns>
        </>
      )}
    </PromoShell>
  )
}

