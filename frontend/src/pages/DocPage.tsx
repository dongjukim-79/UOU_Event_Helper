// 문서 화면 /events/:id/docs/:module (설계 7-3 2·4).
// 위: 생성 도구(추가 지침·다시 만들기·표 다시 채우기)와 진행 표시
// 왼쪽: 문서별 입력(접이식), 원고 미리보기·편집 탭, (예산표) AI 항목 제안
// 오른쪽: 검사 결과(누르면 그 줄로), AI 검토 의견, 내보내기, 생성 이력
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  copyText,
  discardEdited,
  DOC_MODULE_LABELS,
  keepEdited,
  errorMessage,
  jobStatusText,
  venueDeadlineText,
  type DocModuleId,
  type DocView,
  type Event,
  type Finding,
  type GenerationRecord,
  type GenerationText,
  type JobView,
  type ModuleView,
} from '../api'
import { Badge, ErrorBox, InfoBox } from '../components'
import { ChangeBand } from '../components/ChangeBand'
import { LeaveGuardDialog, useLeaveGuard } from '../hooks/useLeaveGuard'
import MarkdownView, { scrollToLine } from '../components/MarkdownView'
import { useJob } from '../hooks/useJob'
import { AiConsole, AiElapsed } from '../components/AiConsole'
import BudgetSuggest from './doc/BudgetSuggest'
import ExportPanel from './doc/ExportPanel'
import InputsForm from './doc/InputsForm'
import PdfPreview from './doc/PdfPreview'
import HwpEditor, { studioAvailable } from './doc/HwpEditor'
import { draftChangedNotice, editorReloadKey, goToLinePlan } from './doc/hwpEditorLogic'
import { fieldLabels, findingKindLabel, pointsToSettings, splitErrorDetail } from './doc/docText'
import { externalSourceLabel, generationLabel, isDiscardedRewrite, isDocModule, latestAiGeneration, refillKeyLabel, seconds, shortStamp } from './doc/util'
import './doc/doc.css'
import ReportPage from './stage7/ReportPage'

type Tab = 'preview' | 'edit'

/** 추가 지침 칸의 문서별 예시(계획서 예시가 모든 문서에 나오지 않게). */
const EXTRA_PLACEHOLDER: Partial<Record<string, string>> = {
  plan: '예: 기대효과를 두 줄로 줄여 주세요',
  coop_letter: '예: 요청 내용을 한 문장으로 줄여 주세요',
  venue: '예: 사용 목적을 더 짧게 써 주세요',
  scenario: '예: 사회자 멘트를 짧게 해 주세요',
  press: '예: 첫 문단을 세 문장 이내로 써 주세요',
}

export default function DocPage() {
  const { id = '', module = '' } = useParams()
  // 7단계 결과보고: 상세·1장 요약·기안 본문과 [사실]·[입력]·[사진]·[확정] 탭이 있는 전용 화면(stage7-design 3-1-4)
  if (module === 'report') return <ReportPage key={id} eventId={id} />
  if (!isDocModule(module)) {
    return (
      <div className="page">
        <ErrorBox message={`'${module}'은(는) 글 문서가 아닙니다.`} />
        <Link to={`/events/${encodeURIComponent(id)}`}>행사로 돌아가기</Link>
      </div>
    )
  }
  return <DocScreen key={`${id}/${module}`} eventId={id} module={module} />
}

function DocScreen({ eventId, module }: { eventId: string; module: DocModuleId }) {
  const [event, setEvent] = useState<Event | null>(null)
  const [modInfo, setModInfo] = useState<ModuleView | null>(null)
  const [doc, setDoc] = useState<DocView | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  // 편집: draft는 draftSha 판에서 시작했다. 저장은 draftSha를 base로 보낸다(다르면 409).
  const [draft, setDraft] = useState('')
  const [draftBase, setDraftBase] = useState('')
  const [draftSha, setDraftSha] = useState('')
  const [tab, setTab] = useState<Tab>('preview')
  const [conflict, setConflict] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveMsg, setSaveMsg] = useState<string | null>(null)

  // 생성
  const [extra, setExtra] = useState('')
  const [replaceCurrent, setReplaceCurrent] = useState(false)
  const [actionBusy, setActionBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionMsg, setActionMsg] = useState<string | null>(null)

  // 작업(생성·내보내기 하나만 돈다 — 같은 행사·모듈은 서버가 409 job)
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)

  // 생성본 보기(새 생성본·이력)
  const [viewing, setViewing] = useState<{ rec: GenerationRecord; text: GenerationText } | null>(null)

  const previewRef = useRef<HTMLDivElement>(null)
  const editorRef = useRef<HTMLTextAreaElement>(null)
  const dirty = draft !== draftBase
  const dirtyRef = useRef(dirty)
  dirtyRef.current = dirty
  // 문서별 입력(접이식 칸)의 저장하지 않은 고침 — [만들기] 전에 먼저 저장하고, 떠날 때 묻는다
  const [inputsDirty, setInputsDirty] = useState(false)
  const saveInputsRef = useRef<(() => Promise<boolean>) | null>(null)
  const [inputsOpen, setInputsOpen] = useState<boolean | null>(null)
  // 방금 끝난 작업 알림(진행 표시는 끝나면 사라지므로). 어떤 작업을 시작했는지 기억해 둔다
  const jobKindRef = useRef<'generate' | 'export' | null>(null)
  const [doneMsg, setDoneMsg] = useState<{ kind: 'generate' | 'export'; text: string } | null>(null)
  // 한글 편집기(rhwp, 결정 42): 앱에 들어 있으면 문서를 화면에서 바로 고친다. 없으면 예전 원고(MD) 편집
  const [studioOk, setStudioOk] = useState<boolean | null>(null)
  const [editorDirty, setEditorDirty] = useState(false)
  const [mdOpen, setMdOpen] = useState(false)
  const editorSaveRef = useRef<(() => Promise<boolean>) | null>(null)
  // 'N번째 줄로 가기'를 눌렀는데 고급(원고 MD) 칸이 닫혀 있었으면, 펼쳐서 그려진 뒤 그 줄로 간다
  const [pendingLine, setPendingLine] = useState<number | null>(null)
  useEffect(() => {
    let alive = true
    void studioAvailable().then((ok) => alive && setStudioOk(ok))
    return () => {
      alive = false
    }
  }, [])

  /** 받은 DocView를 반영한다. 고치던 원고가 없을 때만 편집 칸도 새 원고로 바꾼다. */
  const applyDoc = useCallback((v: DocView, force = false) => {
    setDoc(v)
    if (force || !dirtyRef.current) {
      setDraft(v.markdown)
      setDraftBase(v.markdown)
      setDraftSha(v.sha256)
      setConflict(false)
    }
  }, [])

  const reload = useCallback(async () => {
    try {
      const v = await api.getDoc(eventId, module)
      applyDoc(v)
      setLoadError(null)
      return v
    } catch (e) {
      setLoadError(errorMessage(e))
      return null
    }
  }, [eventId, module, applyDoc])

  useEffect(() => {
    api
      .getEvent(eventId)
      .then((d) => setEvent(d.event))
      .catch((e) => setLoadError(errorMessage(e)))
    api
      .getModules()
      .then((ms) => setModInfo(ms.find((m) => m.id === module) ?? null))
      .catch(() => setModInfo(null))
    void reload().then((v) => {
      if (v?.running_job) {
        setJobInitial(v.running_job)
        setJobId(v.running_job.id)
      }
      if (v && !v.markdown.trim()) setTab('preview')
    })
  }, [eventId, module, reload])

  const { job, active: jobActive, cancel, cancelling, error: pollError } = useJob(jobId, jobInitial, {
    onFinish: (j) => {
      void reload()
      const kind = jobKindRef.current
      jobKindRef.current = null
      if (j.state !== 'done' || !kind) return
      const at = new Date().toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })
      setDoneMsg(
        kind === 'export'
          ? { kind, text: `파일을 다 만들었습니다(${at}). 아래 [내려받기]를 누르세요.` }
          : { kind, text: `원고를 다 만들었습니다(${at}). 아래 미리보기와 검사 결과를 확인하세요.` },
      )
    },
  })

  // 저장하지 않은 원고·문서별 입력이 있으면 창을 닫거나 앱 안 링크로 떠날 때 묻는다
  const guard = useLeaveGuard(dirty || inputsDirty || editorDirty)
  const onInputsDirty = useCallback((d: boolean) => setInputsDirty(d), [])

  // 문서 생성에 AI를 쓰는가. 예산표는 매니페스트상 uses_llm(항목 제안용)이지만 문서는 코드가 만든다
  // — 추가 지침을 띄우지 않는다.
  const usesAi = module !== 'budget_table' && (modInfo ? modInfo.uses_llm : true)
  const label = modInfo?.name || DOC_MODULE_LABELS[module]

  // ---- 동작 ----

  const act = async (fn: () => Promise<void>) => {
    setActionBusy(true)
    setActionError(null)
    setActionMsg(null)
    try {
      await fn()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job') {
        setActionError(`${e.message} — 진행 중인 작업이 끝난 뒤 다시 하세요.`)
        const v = await reload()
        if (v?.running_job) {
          setJobInitial(v.running_job)
          setJobId(v.running_job.id)
        }
      } else if (e instanceof ApiError && e.code === 'doc_conflict') {
        setConflict(true)
        setActionError('원고가 다른 곳에서 바뀌었습니다. 아래 안내를 보세요.')
        void api.getDoc(eventId, module).then((v) => setDoc(v))
      } else setActionError(errorMessage(e))
    } finally {
      setActionBusy(false)
    }
  }

  const startJob = (v: JobView, kind: 'generate' | 'export') => {
    jobKindRef.current = kind
    setDoneMsg(null)
    setJobInitial(v)
    setJobId(v.id)
  }

  /** 저장하지 않은 문서별 입력이 있으면 먼저 저장한다(옛 입력으로 만들지 않게). 저장에 실패하면 거짓. */
  const saveInputsFirst = async (): Promise<boolean> => {
    if (!inputsDirty || !saveInputsRef.current) return true
    const ok = await saveInputsRef.current()
    if (!ok) {
      setInputsOpen(true)
      setActionError('문서별 입력을 저장하지 못해 멈췄습니다. 아래 문서별 입력 칸의 안내를 보고 고친 뒤 다시 누르세요.')
    }
    return ok
  }

  const generate = () =>
    act(async () => {
      const hadInputs = inputsDirty
      if (!(await saveInputsFirst())) return
      startJob(await api.generateDoc(eventId, module, { extra_instruction: extra, replace_current: replaceCurrent }), 'generate')
      if (hadInputs) setActionMsg('고친 문서별 입력을 먼저 저장하고 만들기 시작했습니다.')
    })

  const exportDoc = async (formats: Array<'hwpx' | 'pdf'>) => {
    setActionError(null)
    const v = await api.exportDoc(eventId, module, { formats })
    startJob(v, 'export')
  }

  const refill = () =>
    act(async () => {
      if (!doc) return
      if (!(await saveInputsFirst())) return
      let r = await api.refillDoc(eventId, module, { base_sha256: doc.sha256 })
      if (!r.saved && r.needs_confirm.length > 0) {
        const ok = window.confirm(
          `직접 고친 부분이 있습니다: ${r.needs_confirm.map(refillKeyLabel).join(', ')}\n이 부분도 기본정보 값으로 다시 채울까요? (고친 내용은 사라집니다)`,
        )
        if (!ok) return
        r = await api.refillDoc(eventId, module, { base_sha256: doc.sha256, confirm: true })
      }
      applyDoc(r.doc, true)
      const parts: string[] = []
      if (r.regenerated) parts.push('예산표를 지금 값으로 다시 만들었습니다')
      else parts.push(r.replaced.length > 0 ? `다시 채운 표: ${r.replaced.join(', ')}` : '바뀐 표가 없습니다')
      if (r.parts_saved?.length) parts.push(`함께 다시 채움: ${r.parts_saved.map(refillKeyLabel).join(', ')}`)
      if (r.not_in_document.length > 0) parts.push(`원고에 자리가 없어 채우지 못한 표: ${r.not_in_document.join(', ')}`)
      if (r.orphaned.length > 0) parts.push(`원고에 있지만 쓰이지 않는 표: ${r.orphaned.join(', ')}`)
      setActionMsg(parts.join(' · '))
    })

  const save = async (base: string) => {
    setSaving(true)
    setSaveMsg(null)
    setActionError(null)
    try {
      const v = await api.saveDoc(eventId, module, { markdown: draft, base_sha256: base })
      applyDoc(v, true)
      setSaveMsg('저장했습니다.')
    } catch (e) {
      if (e instanceof ApiError && (e.code === 'doc_conflict' || e.status === 409)) {
        setConflict(true)
        try {
          setDoc(await api.getDoc(eventId, module))
        } catch {
          /* 안내만 */
        }
      } else setActionError(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const adopt = (rec: GenerationRecord) =>
    act(async () => {
      if (dirty && !window.confirm('저장하지 않은 원고 수정이 있습니다. 버리고 이 판으로 바꿀까요?')) return
      const v = await api.adoptGeneration(eventId, module, rec.id, doc?.sha256 ?? null)
      applyDoc(v, true)
      setViewing(null)
      setActionMsg(`${shortStamp(rec.created_at)} 판을 현재본으로 바꿨습니다. 고쳤던 판은 이력에 남아 있습니다.`)
    })

  const dismiss = (rec: GenerationRecord) =>
    act(async () => {
      applyDoc(await api.dismissGeneration(eventId, module, rec.id))
      setViewing(null)
    })

  const view = (rec: GenerationRecord) =>
    act(async () => {
      const text = await api.getGeneration(eventId, module, rec.id)
      setViewing({ rec, text })
    })

  const goToLine = (line: number) => {
    if (tab === 'edit' && editorRef.current) {
      const ta = editorRef.current
      const lines = ta.value.split('\n')
      const start = lines.slice(0, line - 1).reduce((s, l) => s + l.length + 1, 0)
      const end = start + (lines[line - 1]?.length ?? 0)
      ta.focus()
      ta.setSelectionRange(start, end)
      const lh = parseFloat(getComputedStyle(ta).lineHeight) || 24
      ta.scrollTop = Math.max(0, (line - 3) * lh)
      return
    }
    // 편집기 화면에서는 원고 미리보기가 고급 칸 안에 있다 — 닫혀 있으면 먼저 펼친다
    const editorMode = studioOk === true && !!doc && doc.markdown.trim() !== ''
    const plan = goToLinePlan({ editorMode, edited: !!doc?.edited, mdOpen })
    if (!plan) return
    setTab('preview')
    if (plan.openMd) {
      setMdOpen(true)
      setPendingLine(line)
      return
    }
    requestAnimationFrame(() => scrollToLine(previewRef.current, line))
  }

  // 펼친 고급 칸의 미리보기가 그려진 뒤 기다리던 줄로 간다
  useEffect(() => {
    if (pendingLine === null || !mdOpen || tab !== 'preview') return
    const line = pendingLine
    const t = requestAnimationFrame(() => {
      scrollToLine(previewRef.current, line)
      setPendingLine(null)
    })
    return () => cancelAnimationFrame(t)
  }, [pendingLine, mdOpen, tab])

  // ---- 그리기 ----

  if (loadError && !doc) {
    return (
      <div className="page">
        <ErrorBox message={loadError}>
          <button type="button" onClick={() => void reload()}>
            다시 시도
          </button>
        </ErrorBox>
        <Link to={`/events/${encodeURIComponent(eventId)}`}>행사로 돌아가기</Link>
      </div>
    )
  }
  if (!doc) return <p className="muted">불러오는 중…</p>

  const hasDoc = doc.markdown.trim() !== ''
  const errors = doc.findings.filter((f) => f.level === '오류')
  const cautions = doc.findings.filter((f) => f.level === '주의')
  const newest = doc.has_newer_generation ? latestAiGeneration(doc.generations) : null
  const notInEvent = event !== null && !event.modules.includes(module)
  const busy = actionBusy || jobActive
  const eventLink = `/events/${encodeURIComponent(eventId)}`
  // 장소 사용 신청 기한 주의(오늘 기준) — 화면 위에 띠로. 어느 문서에 띄울지는 서버가 정한다
  // (stale.VENUE_NOTICE_MODULES = 장소 확보만). 화면은 모듈을 따로 거르지 않고 받은 notice만 그린다.
  const venueNotice = venueDeadlineText(doc)
  // 문서별 입력 칸: 원고가 없으면 펼치고, 있으면 접는다(누르면 바뀜). 저장하지 않은 입력이 있으면 늘 펼친다
  const inputsShown = inputsDirty || (inputsOpen ?? !hasDoc)

  const editedNotice = draftChangedNotice(doc.edited)
  const mdPanel = (
            <section className="card" aria-label="원고">
              <div className="doc-tabs" role="tablist" aria-label="원고 보기">
                <button type="button" role="tab" aria-selected={tab === 'preview'} aria-controls="doc-panel" onClick={() => setTab('preview')}>
                  미리보기
                </button>
                <button type="button" role="tab" aria-selected={tab === 'edit'} aria-controls="doc-panel" onClick={() => setTab('edit')}>
                  편집{dirty ? ' •' : ''}
                </button>
                {dirty && <span className="small warn-text doc-tab-note">저장하지 않은 수정</span>}
              </div>

              {conflict && (
                <div className="notice notice-error" role="alert">
                  <strong>다른 곳에서 원고가 바뀌었습니다.</strong> 내 수정은 아직 저장되지 않았습니다.
                  <div className="notice-actions row-gap wrap">
                    <button
                      type="button"
                      className="secondary small-btn"
                      onClick={() => {
                        void copyText(draft).then((ok) => setSaveMsg(ok ? '내 내용을 복사했습니다.' : '복사하지 못했습니다.'))
                      }}
                    >
                      내 내용 복사
                    </button>
                    <button
                      type="button"
                      className="secondary small-btn"
                      onClick={() => {
                        if (window.confirm('내 수정을 버리고 지금 저장된 원고를 불러올까요?')) {
                          void api.getDoc(eventId, module).then((v) => applyDoc(v, true))
                        }
                      }}
                    >
                      다시 불러오기 (내 수정 버림)
                    </button>
                    <button
                      type="button"
                      className="danger small-btn"
                      disabled={saving}
                      onClick={() => {
                        if (window.confirm('지금 저장된 원고 대신 내 내용으로 덮어쓸까요?')) void save(doc.sha256)
                      }}
                    >
                      내 내용으로 덮어쓰기
                    </button>
                  </div>
                </div>
              )}

              <div id="doc-panel" role="tabpanel">
                {tab === 'preview' ? (
                  <>
                    {dirty && <p className="small muted">저장하지 않은 수정을 그린 미리보기입니다. 검사 표시는 저장된 원고 기준입니다.</p>}
                    <MarkdownView
                      ref={previewRef}
                      markdown={draft}
                      // 편집본이 있으면 검사 결과의 줄 번호는 편집본 기준이라 초안 원고 위에 그리지 않는다
                      findings={dirty || doc.edited ? undefined : doc.findings}
                      emptyText={jobActive ? '만드는 중입니다…' : "아직 원고가 없습니다. 위의 [만들기]를 누르세요."}
                    />
                  </>
                ) : (
                  <>
                    <label htmlFor="doc-md" className="sr-only">
                      원고 고치기
                    </label>
                    <textarea
                      id="doc-md"
                      ref={editorRef}
                      className="doc-editor"
                      value={draft}
                      spellCheck={false}
                      onChange={(e) => {
                        setDraft(e.target.value)
                        setSaveMsg(null)
                      }}
                    />
                    <p className="hint">
                      줄 앞의 #은 제목, |로 나눈 줄은 표, - 는 항목을 뜻합니다. {'<!-- … -->'}로 시작하는 줄은 자동으로 채우는 표의 자리
                      표시라 미리보기와 파일에는 나오지 않습니다 — 지우지 마세요([표 다시 채우기]가 그 사이를 다시 씁니다). 〔…〕 자리는 내보내기
                      전에 채워야 합니다.
                    </p>
                  </>
                )}
                <div className="row-gap wrap doc-edit-actions">
                  <button type="button" disabled={!dirty || saving || conflict} onClick={() => void save(draftSha)}>
                    {saving ? '저장 중…' : '원고 저장'}
                  </button>
                  {dirty && (
                    <button
                      type="button"
                      className="secondary"
                      disabled={saving}
                      onClick={() => {
                        if (window.confirm('저장하지 않은 수정을 버릴까요?')) {
                          setDraft(draftBase)
                          setConflict(false)
                        }
                      }}
                    >
                      수정 버리기
                    </button>
                  )}
                  {saveMsg && (
                    <span className="small muted" role="status">
                      {saveMsg}
                    </span>
                  )}
                </div>
              </div>
            </section>
  )
  // 편집본 계속 쓰기·치우기. 편집본이 다른 곳(다른 탭 저장 등)에서 바뀌어 409가 오면 원고(MD) 충돌로 다루지 않는다
  // — 원고는 건드리지 않았다. 화면을 새로 받으면 편집기 열쇠도 바뀌어 편집기도 새 편집본으로 다시 열린다.
  const editedAct = (call: (base: string) => Promise<DocView>, confirmText?: string) =>
    act(async () => {
      if (!doc.edited) return
      if (confirmText && !window.confirm(confirmText)) return
      try {
        applyDoc(await call(doc.edited.sha256))
      } catch (e) {
        if (e instanceof ApiError && (e.code === 'doc_conflict' || e.status === 409)) {
          setActionError('화면 편집본이 다른 곳에서 바뀌어 새로 불러왔습니다. 확인한 뒤 다시 누르세요.')
          await reload()
          return
        }
        throw e
      }
    })
  const keep = () => editedAct((b) => keepEdited(eventId, module, b))
  const restart = () =>
    editedAct(
      (b) => discardEdited(eventId, module, b),
      '지금 편집본을 보관함으로 치우고, 새 AI 초안으로 다시 시작할까요? (편집본은 행사 폴더에 남습니다)',
    )
  // 편집기를 못 띄우는 PC(편집기 없음·불러오기 실패)에서 예전에 저장한 편집본 치우기
  const dropEdited = () =>
    editedAct(
      (b) => discardEdited(eventId, module, b),
      '화면 편집본을 보관함으로 치우고, 내보내기를 원고(MD)로 만들까요? (편집본은 행사 폴더에 남습니다)',
    )
  const useEditor = studioOk === true && hasDoc
  const docEditArea = useEditor ? (
    <>
      <section className="card" aria-labelledby="hwp-h">
        <div className="page-head">
          <h2 id="hwp-h">문서 고치기</h2>
          {doc.edited && <Badge tone="info">화면에서 고침 · {shortStamp(doc.edited.saved_at)}</Badge>}
        </div>
        <p className="small" role="status">
          검사 결과: {errors.length === 0 && cautions.length === 0 ? '오류·주의 없음' : `오류 ${errors.length} · 주의 ${cautions.length}`} — 자세한 내용은 아래 오른쪽 [검사 결과]
        </p>
        <p className="hint">한글 문서 그대로 보면서 고칩니다. 다 고치면 [저장]을 누르세요 — 저장하면 행사 기본정보와 맞는지 다시 검사하고, 내보내기도 이 문서 그대로 만듭니다.</p>
        {editedNotice && (
          <div className="notice notice-caution" role="note">
            {editedNotice}
            <div className="notice-actions row-gap wrap">
              <button type="button" className="small-btn" disabled={busy || editorDirty} onClick={() => void restart()}>
                새 초안으로 다시 시작
              </button>
              <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void keep()}>
                지금 편집본 계속 쓰기
              </button>
            </div>
          </div>
        )}
        <HwpEditor
          eventId={eventId}
          module={module}
          doc={doc}
          reloadKey={editorReloadKey(doc)}
          fileName={[event?.title, label].filter(Boolean).join('_') || module}
          onSaved={(v) => applyDoc(v)}
          onDirtyChange={setEditorDirty}
          saveRef={editorSaveRef}
          onReloaded={() => void reload()}
        />
      </section>
      <section className="card">
        <details open={mdOpen} onToggle={(e) => setMdOpen((e.target as HTMLDetailsElement).open)}>
          <summary>고급: 원고(MD) 보기·고치기</summary>
          <p className="hint">
            AI가 쓴 초안 글입니다. 보통은 위 편집기에서 고치면 됩니다.
            {doc.edited ? ' 편집본이 있어 내보내기에는 위 편집본이 쓰입니다. 여기서 고치면 "AI 초안이 바뀜" 알림이 뜹니다.' : ' 여기서 고쳐 저장하면 위 편집기도 고친 글로 다시 열립니다.'}
          </p>
          {mdOpen && mdPanel}
        </details>
      </section>
    </>
  ) : (
    <>
      {studioOk === false && doc.edited && (
        <div className="notice notice-caution" role="note">
          <strong>화면 편집기에서 저장한 편집본이 있습니다({shortStamp(doc.edited.saved_at)}).</strong> 이 PC에서는 편집기를 열 수 없어
          아래 원고(MD)로 보여 주지만, 내보내기(HWPX·PDF)에는 그 편집본이 쓰입니다. 여기서 원고를 고쳐도 내보내기 본문에는 들어가지
          않습니다.
          {editedNotice && <> {editedNotice}</>}
          <div className="notice-actions row-gap wrap">
            <button type="button" className="small-btn" disabled={busy || dirty} onClick={() => void dropEdited()}>
              화면 편집본 버리기
            </button>
          </div>
        </div>
      )}
      {mdPanel}
    </>
  )

  return (
    <div className="page doc-page">
      <div className="page-head">
        <div>
          <p className="small">
            <Link to={eventLink}>← {event?.title ?? '행사'}</Link>
          </p>
          <h1>{label}</h1>
          <div className="doc-badges">
            {!hasDoc && <Badge tone="plain">아직 없음</Badge>}
            {hasDoc && (doc.user_edited || doc.edited) && <Badge tone="info">직접 고침</Badge>}
            {doc.changes.items.length > 0 && <Badge tone="warn">바뀜</Badge>}
            {errors.length > 0 && <Badge tone="danger">오류 {errors.length}</Badge>}
            {cautions.length > 0 && <Badge tone="warn">주의 {cautions.length}</Badge>}
          </div>
        </div>
      </div>

      {venueNotice && (
        <div className="notice notice-caution" role="note">
          <Badge tone="warn">장소 기한</Badge> {venueNotice}
        </div>
      )}
      {notInEvent && <InfoBox>이 문서는 행사 기본정보의 '쓸 모듈'에 들어 있지 않습니다. 만들 수는 있지만 일정표에는 나오지 않습니다.</InfoBox>}
      {doc.missing_requires.length > 0 && (
        <InfoBox>
          먼저 기본정보에 넣어야 할 것: {fieldLabels(doc.missing_requires).join(', ')} — <Link to={`${eventLink}/edit`}>기본정보 수정</Link>
        </InfoBox>
      )}
      {hasDoc && (
        <ChangeBand
          changes={doc.changes}
          busy={busy}
          blocked={{ refill: dirty || editorDirty ? '고친 문서를 먼저 저장하세요' : null, reexport: dirty || editorDirty ? '고친 문서를 먼저 저장하세요' : null }}
          actions={{
            regenerate: () => void generate(),
            refill: () => void refill(),
            reexport: () => void act(() => exportDoc(['hwpx', 'pdf'])),
          }}
        />
      )}

      {/* ---- 생성 도구 ---- */}
      <section className="card doc-toolbar" aria-labelledby="gen-h">
        <h2 id="gen-h">{hasDoc ? '다시 만들기' : '만들기'}</h2>
        <>
          {usesAi && (
            <div className="row-gap wrap">
              <label htmlFor="gen-extra" className="doc-grow">
                추가 지침 한 줄 (이번 생성에만)
                <input id="gen-extra" value={extra} maxLength={500} onChange={(e) => setExtra(e.target.value)} placeholder={EXTRA_PLACEHOLDER[module] ?? '예: 문장을 더 짧게 써 주세요'} />
              </label>
            </div>
          )}
          <div className="doc-options">
            {hasDoc && doc.user_edited && (
              <label className="check">
                <input type="checkbox" checked={replaceCurrent} onChange={(e) => setReplaceCurrent(e.target.checked)} />
                직접 고친 현재본도 새 생성본으로 바꾸기
              </label>
            )}
          </div>
          {hasDoc && doc.user_edited && !replaceCurrent && (
            <p className="hint">직접 고친 원고는 그대로 두고, 새 생성본은 '새 생성본 있음'으로 알려 드립니다.</p>
          )}
          {inputsDirty && (
            <p className="small warn-text" role="note">
              문서별 입력에 저장하지 않은 고침이 있습니다. [{hasDoc ? '다시 만들기' : '만들기'}]를 누르면 입력을 먼저 저장한 뒤 만듭니다.
            </p>
          )}
          <div className="row-gap wrap">
            <button type="button" disabled={busy} onClick={() => void generate()}>
              {hasDoc ? '다시 만들기' : '만들기'}
            </button>
            {hasDoc && (
              <button type="button" className="secondary" disabled={busy || dirty} onClick={() => void refill()} title={dirty ? '원고를 먼저 저장하세요' : undefined}>
                표 다시 채우기
              </button>
            )}
          </div>
        </>
        {job && (jobActive || job.state !== 'done') && <JobLine job={job} active={jobActive} cancelling={cancelling} onCancel={() => void cancel()} />}
        {job && !jobActive && job.state === 'done' && <AiConsole job={job} />}
        {!jobActive && doneMsg?.kind === 'generate' && (
          <p className="small doc-done" role="status">
            {doneMsg.text}
          </p>
        )}
        {pollError && <ErrorBox message={`진행 상태를 읽지 못했습니다: ${pollError}`} />}
        {actionError && <ErrorBox message={actionError} />}
        {actionMsg && (
          <p className="small" role="status">
            {actionMsg}
          </p>
        )}
      </section>

      {newest && (
        <div className="notice notice-info" role="note">
          <strong>새 생성본이 있습니다</strong> ({shortStamp(newest.created_at)}).{' '}
          {newest.kind === 'external'
            ? '바깥 Claude(데스크톱 연결)가 쓴 초안입니다. 현재본은 그대로 두었으니 비교해 보고 고르세요.'
            : '직접 고친 현재본은 그대로 두었습니다.'}
          {externalSourceLabel(newest) && (
            <>
              {' '}
              <Badge tone="info">{externalSourceLabel(newest)}</Badge>
            </>
          )}
          <div className="notice-actions row-gap wrap">
            <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void view(newest)}>
              새 생성본 보기
            </button>
            <button type="button" className="small-btn" disabled={busy} onClick={() => void adopt(newest)}>
              현재본으로 바꾸기
            </button>
            <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void dismiss(newest)}>
              알림 끄기
            </button>
          </div>
        </div>
      )}

      {viewing && (
        <section className="card doc-compare" aria-labelledby="cmp-h">
          <div className="page-head">
            <h2 id="cmp-h">
              {generationLabel(viewing.rec.kind, '보존한 수정본')} · {shortStamp(viewing.rec.created_at)}
              {externalSourceLabel(viewing.rec) && (
                <>
                  {' '}
                  <Badge tone="info">{externalSourceLabel(viewing.rec)}</Badge>
                </>
              )}
            </h2>
            <div className="row-gap wrap">
              {viewing.text.sha256 !== doc.sha256 && (
                <button type="button" className="small-btn" disabled={busy} onClick={() => void adopt(viewing.rec)}>
                  현재본으로 바꾸기
                </button>
              )}
              <button type="button" className="secondary small-btn" onClick={() => setViewing(null)}>
                닫기
              </button>
            </div>
          </div>
          {viewing.text.sha256 === doc.sha256 && <p className="small muted">지금 현재본과 같은 판입니다.</p>}
          {viewing.rec.kind === 'external' && viewing.rec.note && (
            <p className="small muted">바깥 Claude 메모: {viewing.rec.note}</p>
          )}
          <MarkdownView markdown={viewing.text.markdown} />
        </section>
      )}

      {useEditor && docEditArea}

      <div className="event-layout">
        <div className="event-main">
          <section className="card" aria-labelledby="in-h">
            {/* 저장하지 않은 입력이 있으면 칸을 접지 않는다(생성이 끝나 원고가 생겨도) — 접혀도 제목 옆에 알림이 보인다 */}
            <details open={inputsShown}>
              <summary
                onClick={(e) => {
                  e.preventDefault()
                  setInputsOpen(!inputsShown)
                }}
              >
                <span id="in-h">문서별 입력</span>
                {inputsDirty && (
                  <>
                    {' '}
                    <Badge tone="warn">저장 안 함</Badge>
                  </>
                )}
              </summary>
              <InputsForm
                eventId={eventId}
                module={module}
                inputs={doc.inputs}
                eventKind={event?.kind ?? ''}
                onSaved={(v) => applyDoc(v)}
                onDirtyChange={onInputsDirty}
                saveRef={saveInputsRef}
              />
            </details>
          </section>

          {module === 'budget_table' && <BudgetSuggest eventId={eventId} onInserted={() => void reload()} />}

          {!useEditor && docEditArea}

          <PdfPreview eventId={eventId} module={module} doc={doc} docName={[event?.title, label].filter(Boolean).join(' ')} eventTitle={event?.title} docLabel={label} />
        </div>

        <aside className="event-side" aria-label="검사·내보내기">
          <FindingsPanel findings={doc.findings} hasDoc={hasDoc} onGo={doc.edited ? undefined : goToLine} edited={!!doc.edited} />
          {doc.review.length > 0 && (
            <section className="card" aria-labelledby="rv-h">
              <h2 id="rv-h">AI 검토 의견</h2>
              <p className="small muted">참고용입니다. 반영 여부는 직접 정하세요.</p>
              <ul className="doc-findings">
                {doc.review.map((r, i) => (
                  <li key={i} className={r.severity === '고칠 것' ? 'err' : undefined}>
                    <Badge tone={r.severity === '고칠 것' ? 'warn' : 'plain'}>{r.severity}</Badge> {r.target && <strong className="small">{r.target}</strong>}
                    <p className="small">{r.comment}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <ExportPanel
            eventId={eventId}
            module={module}
            doc={doc}
            jobActive={busy}
            onExport={exportDoc}
            dirty={dirty || editorDirty}
            inputsDirty={inputsDirty}
            eventTitle={event?.title}
            docLabel={label}
            doneMsg={!jobActive && doneMsg?.kind === 'export' ? doneMsg.text : null}
          />
          {module === 'plan' && hasDoc && <ApprovalBody eventId={eventId} sha={doc.sha256} />}
          <HistoryPanel gens={doc.generations} currentSha={doc.sha256} busy={busy} onView={view} onAdopt={adopt} />
        </aside>
      </div>
      <LeaveGuardDialog
        guard={guard}
        saveLabel={[editorDirty && '저장', dirty && '원고 저장', inputsDirty && '입력 저장'].filter((x): x is string => !!x)}
        what={[editorDirty && '고친 문서', dirty && '고친 원고', inputsDirty && '문서별 입력'].filter(Boolean).join('와 ') || '고친 내용'}
      />
    </div>
  )
}

// ---- 진행 표시(실패하면 원인별 안내 + 접힌 원문) ----

function JobLine({ job, active, cancelling, onCancel }: { job: JobView; active: boolean; cancelling: boolean; onCancel: () => void }) {
  const failed = job.state === 'failed'
  const { head, detail } = splitErrorDetail(failed ? job.error : null)
  const text = failed && head ? `${jobStatusText({ ...job, error: null })}: ${head}` : jobStatusText(job)
  return (
    <div className="doc-progress doc-fail" role="status" aria-live="polite">
      {active && <span className="doc-spinner" aria-hidden="true" />}
      <span className={failed ? 'error-text' : undefined}>
        {text}
        <AiElapsed job={job} />
      </span>
      {failed && pointsToSettings(head) && <Link to="/settings">설정 화면 열기</Link>}
      {active && (
        <button type="button" className="secondary small-btn" disabled={cancelling} onClick={onCancel}>
          {cancelling ? '취소하는 중…' : '취소'}
        </button>
      )}
      {failed && detail && (
        <details className="doc-fail-detail small muted">
          <summary>자세히(문제를 물어볼 때 보여 주세요)</summary>
          <pre>{detail}</pre>
        </details>
      )}
      <AiConsole job={job} />
    </div>
  )
}

// ---- 검사 결과 ----

function FindingsPanel({ findings, hasDoc, onGo, edited }: { findings: Finding[]; hasDoc: boolean; onGo?: (line: number) => void; edited?: boolean }) {
  const sorted = [...findings].sort((a, b) => (a.level === b.level ? (a.line ?? 1e9) - (b.line ?? 1e9) : a.level === '오류' ? -1 : 1))
  return (
    <section className="card" aria-labelledby="fd-h">
      <h2 id="fd-h">검사 결과</h2>
      {!hasDoc && <p className="small muted">원고가 생기면 사실 대조·서식 검사를 보여 줍니다.</p>}
      {edited && <p className="small muted">화면에서 고쳐 저장한 문서를 검사한 결과입니다.</p>}
      {hasDoc && findings.length === 0 && <p className="small muted">오류·주의가 없습니다.</p>}
      {sorted.length > 0 && (
        <ul className="doc-findings">
          {sorted.map((f, i) => (
            <li key={i} className={f.level === '오류' ? 'err' : undefined}>
              <Badge tone={f.level === '오류' ? 'danger' : 'warn'}>{f.level}</Badge> <strong className="small">{findingKindLabel(f.kind)}</strong>
              <p className="small">{f.message}</p>
              {f.excerpt && <p className="small muted doc-excerpt">“{f.excerpt}”</p>}
              {f.line != null && onGo && (
                <button type="button" className="doc-linkbtn" onClick={() => onGo(f.line as number)}>
                  {f.line}번째 줄로 가기
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// ---- 계획서의 내부결재 기안 본문(부속 산출물) ----

function ApprovalBody({ eventId, sha }: { eventId: string; sha: string }) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    if (!open) return
    api
      .getDoc(eventId, 'plan', 'approval_body')
      .then((v) => setText(v.markdown))
      .catch((e) => setErr(errorMessage(e)))
  }, [open, eventId, sha])
  return (
    <section className="card">
      <details onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary>내부결재 기안 본문</summary>
        {err && <ErrorBox message={err} />}
        {open && text === null && !err && <p className="small muted">불러오는 중…</p>}
        {text !== null && <MarkdownView markdown={text} emptyText="기안 본문이 아직 없습니다." />}
      </details>
    </section>
  )
}

// ---- 생성 이력 ----

function HistoryPanel({
  gens,
  currentSha,
  busy,
  onView,
  onAdopt,
}: {
  gens: GenerationRecord[]
  currentSha: string
  busy: boolean
  onView: (g: GenerationRecord) => void
  onAdopt: (g: GenerationRecord) => void
}) {
  if (gens.length === 0) return null
  const list = [...gens].sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
  return (
    <section className="card">
      <details>
        <summary>생성 이력 ({gens.length})</summary>
        <ul className="plain-list doc-history">
          {list.map((g) => (
            <li key={g.id}>
              <div className="row-gap wrap">
                <strong className="small">{generationLabel(g.kind)}</strong>
                <span className="small muted">{shortStamp(g.created_at)}</span>
                {g.sha256 === currentSha && <Badge tone="ok">현재본</Badge>}
                {externalSourceLabel(g) && <Badge tone="info">{externalSourceLabel(g)}</Badge>}
                {isDiscardedRewrite(g, gens) ? (
                  <Badge tone="warn">재작성본(남기지 않음)</Badge>
                ) : (
                  g.rejected_rewrite && <Badge tone="plain">재작성본을 버리고 남긴 초안</Badge>
                )}
              </div>
              {(g.kind === 'ai' || g.kind === 'external') && (
                <p className="small muted">
                  {[g.kind === 'external' && g.model ? `검토 ${g.model}` : g.model, g.elapsed_s ? `${seconds(g.elapsed_s)}` : '', g.queue_wait_s >= 1 ? `대기 ${seconds(g.queue_wait_s)}` : '', g.rewrite_rounds ? `다시 쓰기 ${g.rewrite_rounds}회` : '', g.review_failed ? '검토 실패' : '']
                    .filter(Boolean)
                    .join(' · ')}
                </p>
              )}
              {g.kind === 'external' && g.note && <p className="small muted">메모: {g.note}</p>}
              <div className="row-gap wrap">
                <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onView(g)}>
                  보기
                </button>
                {g.sha256 !== currentSha && (
                  <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onAdopt(g)}>
                    이 판으로 바꾸기
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </details>
    </section>
  )
}
