// 결과보고 [문서] 탭(stage7-design 3-1-4·3-1-5·3-1-8, 화면 갈래 B).
// part 고르기(상세·1장 요약·기안 본문) · 생성(켜진 AI part 차례로 / 그 part만) · 생성 전 확인 창(출석 미반영·부풀리기 의심·회고 메모) ·
// 학외 공급자 이름 확인(MaskConfirm) · 원고 보기·편집(part별 저장, 409 doc_conflict) · 검사 결과(줄로 가기) · AI 검토 의견 ·
// [재작성본 보기](재작성본에 오류가 늘어 초안을 남긴 기록 — 나란히 보고 바꿀 수 있음, 질문 10) · 새 생성본 알림·채택 ·
// [표 다시 채우기](part별) · HWPX·PDF 내보내기(얼굴 식별 사진 확인 창, 1장 요약 쪽수 경고) · 생성 이력.
// AI 글은 글자로만 그린다(마크다운 렌더러·HTML 해석·자동 링크 없음, S18).
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  api,
  copyPlaintext,
  docFileUrl,
  downloadFile,
  errorMessage,
  isJobFinished,
  isMaskCheckError,
  jobStatusText,
  maskViewFromError,
  REPORT_PART_LABELS,
  type DocView,
  type ExportRecord,
  type Finding,
  type GenerationRecord,
  type JobView,
  type MaskCheckView,
  type ReportAiPart,
  type ReportFactsView,
  type ReportInputs,
  type ReportPart,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import { useJob } from '../../hooks/useJob'
import MaskConfirm from '../doc/MaskConfirm'
import { isDiscardedRewrite } from '../doc/generations'
import { refillKeyLabel, shortStamp } from '../doc/util'
import { AccountingConfirm } from '../stage6/common'
import { PROFILE_PARTS } from './reportApi'

const MODULE = 'report'
const PARTS: ReportPart[] = ['main', 'summary', 'approval_body']
const ROLE_LABEL: Record<string, string> = { main: '상세', summary: '1장 요약', approval_body: '기안 본문', attachment: '붙임' }
const FMT_LABEL: Record<string, string> = { hwpx: 'HWPX', pdf: 'PDF', txt: '평문' }

/** 이 part 쪽 생성본인가. main 없는 생성본(1장 요약만 다시 만든 것)은 sha256이 비어 있다(구현 차이 ②). */
export function genHasPart(g: GenerationRecord, part: ReportPart): boolean {
  if (part === 'main') return g.sha256 !== ''
  return g.kind === 'ai' || g.kind === 'code'
}

// 버린 재작성본 판정은 글 문서 화면과 같이 쓴다(doc/generations.ts).
export { isDiscardedRewrite }

/** 재작성본에 오류가 늘어 초안을 남긴 기록(그 part 쪽). 가장 최근 것. 같은 시각이면 뒤에 붙은 것(배열 순서). */
export function latestRejected(gens: GenerationRecord[], part: ReportPart): GenerationRecord | null {
  if (part === 'approval_body') return null
  const list = gens
    .map((g, i) => [g, i] as const)
    .filter(([g]) => isDiscardedRewrite(g, gens) && (part === 'main' ? g.sha256 !== '' : g.sha256 === ''))
  list.sort(([a, ai], [b, bi]) => (a.created_at === b.created_at ? bi - ai : a.created_at < b.created_at ? 1 : -1))
  return list[0]?.[0] ?? null
}

/** (역할, 형식)마다 가장 최근 내보낸 파일. 상세 → 1장 요약 → 기안 본문 순. */
export function latestReportExports(exports: ExportRecord[]): ExportRecord[] {
  const best = new Map<string, ExportRecord>()
  for (const r of exports) {
    const k = `${r.role}|${r.format}`
    const cur = best.get(k)
    if (!cur || r.at > cur.at) best.set(k, r)
  }
  const ro = ['main', 'summary', 'approval_body', 'attachment']
  const fo = ['hwpx', 'pdf', 'txt']
  return [...best.values()].sort((a, b) => ro.indexOf(a.role) - ro.indexOf(b.role) || fo.indexOf(a.format) - fo.indexOf(b.format))
}

export default function ReportDocTab({
  eventId,
  inputs,
  facts,
  onFactsChanged,
}: {
  eventId: string
  inputs: ReportInputs
  facts: ReportFactsView | null
  onFactsChanged: () => void
}) {
  const on = inputs.parts ?? PROFILE_PARTS[inputs.profile]
  const [part, setPart] = useState<ReportPart>(on.includes('main') ? 'main' : 'summary')
  const [doc, setDoc] = useState<DocView | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // 편집(part별): draft는 draftSha 판에서 시작했다
  const [view, setView] = useState<'text' | 'edit'>('text')
  const [draft, setDraft] = useState('')
  const [draftBase, setDraftBase] = useState('')
  const [draftSha, setDraftSha] = useState('')
  const [conflict, setConflict] = useState(false)
  const dirty = draft !== draftBase
  const dirtyRef = useRef(dirty)
  dirtyRef.current = dirty

  // 생성
  const [extra, setExtra] = useState('')
  const [pendingGen, setPendingGen] = useState<ReportAiPart | null | undefined>(undefined) // undefined = 확인 창 닫힘
  const [mask, setMask] = useState<{ view: MaskCheckView; aiPart: ReportAiPart | null } | null>(null)
  const lastMask = useRef<MaskCheckView | null>(null)

  // 작업(생성·내보내기 — 같은 행사·모듈은 서버가 409 job)
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)

  // 비교·확인 창
  const [compare, setCompare] = useState<{ rec: GenerationRecord; text: string; title: string } | null>(null)
  const [exportAsk, setExportAsk] = useState<{ formats: Array<'hwpx' | 'pdf'>; n: number } | null>(null)
  const [refillAsk, setRefillAsk] = useState<string[] | null>(null)

  const applyDoc = useCallback((v: DocView, force = false) => {
    setDoc(v)
    if (force || !dirtyRef.current) {
      setDraft(v.markdown)
      setDraftBase(v.markdown)
      setDraftSha(v.sha256)
      setConflict(false)
    }
  }, [])

  const load = useCallback(async () => {
    try {
      const v = await api.getDoc(eventId, MODULE, part)
      applyDoc(v)
      setLoadErr(null)
      return v
    } catch (e) {
      setLoadErr(errorMessage(e))
      return null
    }
  }, [eventId, part, applyDoc])

  useEffect(() => {
    // part를 바꾸면 편집본을 새로 잡는다(저장하지 않은 수정은 바꾸기 전에 물었다)
    dirtyRef.current = false
    setCompare(null)
    void load().then((v) => {
      if (v?.running_job) {
        setJobInitial(v.running_job)
        setJobId(v.running_job.id)
      }
    })
  }, [load])

  const { job, active: jobActive, cancel, cancelling, error: pollError } = useJob(jobId, jobInitial, {
    onFinish: () => {
      void load()
      onFactsChanged()
    },
  })
  const running = jobActive || (!!job && !isJobFinished(job))
  const allBusy = busy || running

  const startJob = (v: JobView) => {
    setJobInitial(v)
    setJobId(v.id)
  }

  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      await fn()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job') {
        setErr(`${e.message} — 진행 중인 작업이 끝난 뒤 다시 하세요.`)
        const v = await load()
        if (v?.running_job) startJob(v.running_job)
      } else if (e instanceof ApiError && e.code === 'doc_conflict') {
        setConflict(true)
        setErr('원고가 다른 곳에서 바뀌었습니다. 다시 불러온 뒤 고치세요.')
      } else setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const switchPart = (p: ReportPart) => {
    if (p === part) return
    if (dirty && !window.confirm('저장하지 않은 원고 수정이 있습니다. 버리고 다른 부분으로 옮길까요?')) return
    setDraftBase(draft) // dirty 끔
    setPart(p)
  }

  // ---- 생성 ----

  /** 생성 요청 첫 단계: 확인할 것이 있으면 확인 창부터. */
  const askGenerate = (aiPart: ReportAiPart | null) => {
    if ((facts?.needs_confirm.length ?? 0) > 0) setPendingGen(aiPart)
    else void generate(aiPart, false)
  }

  const generate = (aiPart: ReportAiPart | null, namesConfirmed: boolean) =>
    act(async () => {
      if (!namesConfirmed) {
        const mc = await api.maskCheck(eventId, MODULE, { extra_instruction: extra })
        lastMask.current = mc
        if (mc.external) {
          setMask({ view: mc, aiPart })
          return
        }
      }
      try {
        startJob(await api.generateReport(eventId, aiPart, { extra_instruction: extra, names_confirmed: namesConfirmed }))
      } catch (e) {
        if (isMaskCheckError(e)) {
          const mc = await maskViewFromError(e, lastMask.current, () => api.maskCheck(eventId, MODULE, { extra_instruction: extra }))
          lastMask.current = mc
          setMask({ view: mc, aiPart })
          return
        }
        throw e
      }
    })

  // ---- 표 다시 채우기 ----

  const refill = (confirm: boolean) =>
    act(async () => {
      if (!doc) return
      const r = await api.refillReport(eventId, part, { base_sha256: doc.sha256, confirm })
      if (!r.saved && r.needs_confirm.length > 0) {
        setRefillAsk(r.needs_confirm)
        return
      }
      applyDoc(r.doc, true)
      const out: string[] = [r.replaced.length > 0 ? `다시 채운 표: ${r.replaced.join(', ')}` : '바뀐 표가 없습니다']
      if (r.parts_saved?.length) out.push(`함께 다시 채움: ${r.parts_saved.map(refillKeyLabel).join(', ')}`)
      if (r.cleared_artifacts?.length) out.push(`바뀜 표시를 끈 것: ${r.cleared_artifacts.length}건`)
      if (r.not_in_document.length > 0) out.push(`원고에 없는 블록: ${r.not_in_document.join(', ')}`)
      setMsg(out.join(' · '))
      onFactsChanged()
    })

  // ---- 저장·채택 ----

  const save = (base: string) =>
    act(async () => {
      const v = await api.saveDoc(eventId, MODULE, { markdown: draft, base_sha256: base }, part)
      applyDoc(v, true)
      setMsg('저장했습니다.')
    })

  const openGeneration = (rec: GenerationRecord, title: string) =>
    act(async () => {
      try {
        const t = await api.getGeneration(eventId, MODULE, rec.id, part)
        setCompare({ rec, text: t.markdown, title })
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setErr(`이 생성본에는 ${REPORT_PART_LABELS[part]}이(가) 없습니다.`)
        else throw e
      }
    })

  const adopt = (rec: GenerationRecord) =>
    act(async () => {
      if (dirty && !window.confirm('저장하지 않은 원고 수정이 있습니다. 버리고 이 판으로 바꿀까요?')) return
      // main 기준 비교값은 상세 원고 해시 — 다른 part를 보는 중이면 비교하지 않는다
      await api.adoptGeneration(eventId, MODULE, rec.id, part === 'main' ? (doc?.sha256 ?? null) : null)
      const v = await api.getDoc(eventId, MODULE, part)
      applyDoc(v, true)
      setCompare(null)
      setMsg(`${shortStamp(rec.created_at)} 판을 현재본으로 바꿨습니다. 고쳤던 판은 이력에 남아 있습니다.`)
      onFactsChanged()
    })

  const dismiss = (rec: GenerationRecord) =>
    act(async () => {
      await api.dismissGeneration(eventId, MODULE, rec.id)
      await load()
    })

  // ---- 내보내기 ----

  const askExport = (formats: Array<'hwpx' | 'pdf'>) => {
    const n = facts?.identifiable_photos ?? 0
    if (n > 0) setExportAsk({ formats, n })
    else void runExport(formats, false)
  }

  const runExport = (formats: Array<'hwpx' | 'pdf'>, photosConfirmed: boolean) =>
    act(async () => {
      try {
        startJob(await api.exportReport(eventId, photosConfirmed ? ['identifiable_photos'] : [], { formats }))
      } catch (e) {
        // 그 사이에 얼굴 식별 사진이 생겼다 — 확인 창으로
        if (e instanceof ApiError && e.status === 409 && e.code === 'confirm') {
          const d = e.detail as { identifiable_photos?: number } | undefined
          setExportAsk({ formats, n: d?.identifiable_photos ?? 1 })
          return
        }
        throw e
      }
    })

  // ---- 그리기 ----

  if (loadErr && !doc) {
    return (
      <ErrorBox message={loadErr}>
        <button type="button" onClick={() => void load()}>
          다시 시도
        </button>
      </ErrorBox>
    )
  }
  if (!doc) return <p className="muted">불러오는 중…</p>

  const hasDoc = doc.markdown.trim() !== ''
  const isOn = on.includes(part)
  const rejected = latestRejected(doc.generations, part)
  const newestAi = doc.has_newer_generation
    ? [...doc.generations]
        .filter((g) => g.kind === 'ai' && !isDiscardedRewrite(g, doc.generations) && genHasPart(g, part))
        .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0] ?? null
    : null
  const errors = doc.findings.filter((f) => f.level === '오류')
  const exportsList = latestReportExports(doc.exports)
  const summaryPdf = exportsList.find((r) => r.role === 'summary' && r.format === 'pdf')
  const approvalTxt = exportsList.find((r) => r.role === 'approval_body' && r.format === 'txt')

  return (
    <div className="report-doc">
      <div className="report-tabs" role="group" aria-label="만들 부분">
        {PARTS.map((x) => (
          <button key={x} type="button" aria-pressed={part === x} className={part === x ? '' : 'secondary'} onClick={() => switchPart(x)}>
            {REPORT_PART_LABELS[x]}
            {!on.includes(x) && ' (꺼짐)'}
          </button>
        ))}
      </div>
      {!isOn && <InfoBox>이 부분은 지금 프로필·[입력]에서 꺼져 있습니다. 생성·내보내기에 들어가지 않습니다.</InfoBox>}

      <section className="card" aria-labelledby="rd-gen-h">
        <h2 id="rd-gen-h">{hasDoc ? '다시 만들기' : '만들기'}</h2>
        {mask ? (
          <MaskConfirm
            eventId={eventId}
            view={mask.view}
            what="결과보고 생성"
            onCancel={() => setMask(null)}
            onProceed={() => {
              const p = mask.aiPart
              setMask(null)
              void generate(p, true)
            }}
          />
        ) : (
          <>
            <label className="report-grow">
              추가 지침 한 줄(이번 생성에만)
              <input value={extra} maxLength={500} placeholder="예: 추진 내용을 두 줄로 줄여 주세요" onChange={(e) => setExtra(e.target.value)} />
            </label>
            <div className="row-gap wrap">
              <button type="button" disabled={allBusy} onClick={() => askGenerate(null)}>
                켜진 부분 모두 만들기
              </button>
              {part !== 'approval_body' && (
                <button type="button" className="secondary" disabled={allBusy || !isOn} onClick={() => askGenerate(part as ReportAiPart)}>
                  {REPORT_PART_LABELS[part]}만 다시 만들기
                </button>
              )}
              {hasDoc && (
                <button type="button" className="secondary" disabled={allBusy || dirty} title={dirty ? '원고를 먼저 저장하세요' : undefined} onClick={() => void refill(false)}>
                  표 다시 채우기
                </button>
              )}
            </div>
            <p className="hint">
              표의 수(출석·만족도·집행)는 코드가 채웁니다. 기안 본문은 AI 없이 코드가 짓습니다 — 바뀐 값은 [표 다시 채우기]로 다시 짓습니다.
            </p>
          </>
        )}
        {job && (running || job.state !== 'done') && (
          <div className="report-progress" role="status" aria-live="polite">
            <span className={job.state === 'failed' ? 'error-text' : undefined}>{jobStatusText(job)}</span>
            {running && (
              <button type="button" className="secondary small-btn" disabled={cancelling} onClick={() => void cancel()}>
                {cancelling ? '취소하는 중…' : '취소'}
              </button>
            )}
          </div>
        )}
        {pollError && <ErrorBox message={`진행 상태를 읽지 못했습니다: ${pollError}`} />}
        {err && <ErrorBox message={err} />}
        {msg && (
          <p className="small" role="status">
            {msg}
          </p>
        )}
      </section>

      {hasDoc && (
        // 기안 본문(코드 part)은 상세 기준으로 판정한다 — [다시 만들기]는 켜진 부분 모두 만들기
        <ChangeBand
          changes={doc.changes}
          busy={allBusy}
          blocked={{
            regenerate: part !== 'approval_body' && !isOn ? '이 부분은 꺼져 있습니다' : null,
            refill: dirty ? '원고를 먼저 저장하세요' : null,
            reexport: dirty ? '원고를 먼저 저장하세요' : null,
          }}
          actions={{
            regenerate: () => askGenerate(part === 'approval_body' ? null : part),
            refill: () => void refill(false),
            reexport: () => askExport(['hwpx', 'pdf']),
          }}
        />
      )}
      {newestAi && (
        <div className="notice notice-info" role="note">
          <strong>새 생성본이 있습니다</strong> ({shortStamp(newestAi.created_at)}). 직접 고친 현재본은 그대로 두었습니다.
          <div className="notice-actions row-gap wrap">
            <button type="button" className="secondary small-btn" disabled={allBusy} onClick={() => void openGeneration(newestAi, '새 생성본')}>
              새 생성본 보기
            </button>
            <button type="button" className="small-btn" disabled={allBusy} onClick={() => void adopt(newestAi)}>
              현재본으로 바꾸기
            </button>
            <button type="button" className="secondary small-btn" disabled={allBusy} onClick={() => void dismiss(newestAi)}>
              알림 끄기
            </button>
          </div>
        </div>
      )}
      {rejected && (
        <div className="notice notice-info" role="note">
          재작성본에 오류가 늘어 초안을 남겼습니다({shortStamp(rejected.created_at)}). 재작성본을 나란히 보고 더 나으면 바꿀 수 있습니다.
          <div className="notice-actions row-gap wrap">
            <button type="button" className="secondary small-btn" disabled={allBusy} onClick={() => void openGeneration(rejected, '재작성본')}>
              재작성본 보기
            </button>
          </div>
        </div>
      )}

      {compare && (
        <section className="card" aria-labelledby="rd-cmp-h">
          <div className="page-head">
            <h2 id="rd-cmp-h">
              {compare.title} · {shortStamp(compare.rec.created_at)}
            </h2>
            <div className="row-gap wrap">
              <button type="button" className="small-btn" disabled={allBusy} onClick={() => void adopt(compare.rec)}>
                이 판으로 바꾸기
              </button>
              <button type="button" className="secondary small-btn" onClick={() => setCompare(null)}>
                닫기
              </button>
            </div>
          </div>
          <div className="report-compare">
            <div>
              <h3 className="small">지금 현재본</h3>
              <pre className="report-text">{doc.markdown || '(없음)'}</pre>
            </div>
            <div>
              <h3 className="small">{compare.title}</h3>
              <pre className="report-text">{compare.text || '(없음)'}</pre>
            </div>
          </div>
        </section>
      )}

      <div className="report-doc-cols">
        <section className="card" aria-label="원고">
          <div className="report-tabs" role="tablist" aria-label="원고 보기">
            <button type="button" role="tab" aria-selected={view === 'text'} className={view === 'text' ? '' : 'secondary'} onClick={() => setView('text')}>
              원고
            </button>
            <button type="button" role="tab" aria-selected={view === 'edit'} className={view === 'edit' ? '' : 'secondary'} onClick={() => setView('edit')}>
              편집{dirty ? ' •' : ''}
            </button>
            {dirty && <span className="small warn-text">저장하지 않은 수정</span>}
          </div>
          {conflict && (
            <div className="notice notice-error" role="alert">
              <strong>다른 곳에서 원고가 바뀌었습니다.</strong> 내 수정은 아직 저장되지 않았습니다.
              <div className="notice-actions row-gap wrap">
                <button
                  type="button"
                  className="secondary small-btn"
                  onClick={() => {
                    if (window.confirm('내 수정을 버리고 지금 저장된 원고를 불러올까요?')) void api.getDoc(eventId, MODULE, part).then((v) => applyDoc(v, true))
                  }}
                >
                  다시 불러오기(내 수정 버림)
                </button>
                <button
                  type="button"
                  className="danger small-btn"
                  onClick={() => {
                    if (window.confirm('지금 저장된 원고 대신 내 내용으로 덮어쓸까요?')) void save(doc.sha256)
                  }}
                >
                  내 내용으로 덮어쓰기
                </button>
              </div>
            </div>
          )}
          {view === 'text' ? (
            <LinedText text={draft} empty={running ? '만드는 중입니다…' : '아직 원고가 없습니다. 위의 [만들기]를 누르세요.'} />
          ) : (
            <>
              <label htmlFor="rd-md" className="sr-only">
                {REPORT_PART_LABELS[part]} 원고(Markdown)
              </label>
              <textarea id="rd-md" className="report-editor" value={draft} spellCheck={false} onChange={(e) => setDraft(e.target.value)} />
              <p className="hint">{'<!-- block:… -->'} 주석으로 감싼 표는 [표 다시 채우기]가 다시 씁니다. 주석은 지우지 마세요.</p>
            </>
          )}
          <div className="row-gap wrap">
            <button type="button" disabled={!dirty || busy || conflict} onClick={() => void save(draftSha)}>
              원고 저장
            </button>
            {dirty && (
              <button type="button" className="secondary" onClick={() => setDraft(draftBase)}>
                수정 버리기
              </button>
            )}
          </div>
        </section>

        <aside aria-label="검사·내보내기">
          <section className="card" aria-labelledby="rd-fd-h">
            <h2 id="rd-fd-h">검사 결과</h2>
            <FindingList findings={doc.findings} hasDoc={hasDoc} onGo={(line) => {
              setView('text')
              requestAnimationFrame(() => document.getElementById(`rd-line-${line}`)?.scrollIntoView({ block: 'center' }))
            }} />
            {errors.some((f) => f.kind === '이름') && <p className="small warn-text">이름 사전에 걸린 오류가 있으면 내보내기가 막힙니다.</p>}
          </section>
          {doc.review.length > 0 && (
            <section className="card" aria-labelledby="rd-rv-h">
              <h2 id="rd-rv-h">AI 검토 의견</h2>
              <p className="small muted">참고용입니다. 반영 여부는 직접 정하세요.</p>
              <ul className="report-findings">
                {doc.review.map((r, i) => (
                  <li key={i}>
                    <Badge tone={r.severity === '고칠 것' ? 'warn' : 'plain'}>{r.severity}</Badge> {r.target && <strong className="small">{r.target}</strong>}
                    <p className="small">{r.comment}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section className="card" aria-labelledby="rd-ex-h">
            <h2 id="rd-ex-h">내보내기</h2>
            <div className="row-gap wrap">
              <button type="button" disabled={!hasDoc || allBusy} onClick={() => askExport(['hwpx', 'pdf'])}>
                HWPX·PDF 내보내기
              </button>
              <button type="button" className="secondary" disabled={!hasDoc || allBusy} onClick={() => askExport(['hwpx'])}>
                HWPX만
              </button>
            </div>
            {dirty && <p className="small warn-text">저장하지 않은 수정은 내보내기에 들어가지 않습니다.</p>}
            <p className="hint">원고가 있는 부분(상세·1장 요약)마다 따로 나갑니다. HWPX 정본은 한글에서 열어 확인하세요.</p>
            {(facts?.identifiable_photos ?? 0) > 0 && (
              <p className="small warn-text">얼굴이 식별되는 사진 {facts?.identifiable_photos}장이 제출본에 들어갑니다 — 내보낼 때 확인을 묻습니다.</p>
            )}
            {summaryPdf?.pages != null && summaryPdf.pages >= 2 && (
              <p className="small warn-text">1장 요약이 {summaryPdf.pages}쪽입니다 — 한 쪽으로 줄이세요.</p>
            )}
            {approvalTxt && <ApprovalCopy eventId={eventId} rec={approvalTxt} />}
            {exportsList.length === 0 ? (
              <p className="small muted">아직 내보낸 파일이 없습니다.</p>
            ) : (
              <ul className="plain-list report-files">
                {exportsList.map((r) => (
                  <li key={`${r.role}-${r.format}`}>
                    <button
                      type="button"
                      className="secondary small-btn"
                      onClick={() => void downloadFile(docFileUrl(eventId, MODULE, r.file), r.file.split('/').pop()).catch((e) => setErr(errorMessage(e)))}
                    >
                      {ROLE_LABEL[r.role] ?? r.role} {FMT_LABEL[r.format] ?? r.format} 내려받기
                    </button>
                    <span className="small muted">
                      {' '}
                      {shortStamp(r.at)}
                      {r.pages != null && ` · ${r.pages}쪽`}
                    </span>
                    {r.warnings.length > 0 && (
                      <ul className="small warn-text">
                        {r.warnings.map((w, i) => (
                          <li key={i}>{w}</li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <History gens={doc.generations.filter((g) => genHasPart(g, part))} busy={allBusy} onView={(g) => void openGeneration(g, isDiscardedRewrite(g, doc.generations) ? '재작성본' : '생성본')} onAdopt={(g) => void adopt(g)} />
        </aside>
      </div>

      <AccountingConfirm
        open={pendingGen !== undefined}
        title="만들기 전에 확인하세요"
        confirmLabel="이대로 만들기"
        onConfirm={() => {
          const p = pendingGen ?? null
          setPendingGen(undefined)
          void generate(p, false)
        }}
        onCancel={() => setPendingGen(undefined)}
      >
        <ul className="small">
          {(facts?.needs_confirm ?? []).map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ul>
        <p className="small muted">[사실] 탭에서 회고를 확정하거나 [입력]에서 출석 값을 고친 뒤 만들 수도 있습니다.</p>
      </AccountingConfirm>
      <AccountingConfirm
        open={exportAsk !== null}
        title="얼굴이 식별되는 사진이 들어갑니다"
        confirmLabel="확인하고 내보내기"
        onConfirm={() => {
          const a = exportAsk
          setExportAsk(null)
          if (a) void runExport(a.formats, true)
        }}
        onCancel={() => setExportAsk(null)}
      >
        <p className="small">
          얼굴이 식별되는 사진 {exportAsk?.n ?? 0}장이 제출본에 들어갑니다. 결과보고는 사업단·재정지원기관에 제출될 수 있습니다 — 촬영 고지와 제출 근거를
          확인했는지 보세요. 빼려면 [사진] 탭에서 '결과보고에 넣기'를 끄세요.
        </p>
      </AccountingConfirm>
      <AccountingConfirm
        open={refillAsk !== null}
        title="직접 고친 표도 다시 채울까요?"
        confirmLabel="다시 채우기"
        danger
        onConfirm={() => {
          setRefillAsk(null)
          void refill(true)
        }}
        onCancel={() => setRefillAsk(null)}
      >
        <p className="small">직접 고친 부분: {(refillAsk ?? []).map(refillKeyLabel).join(', ')} — 다시 채우면 고친 내용은 사라집니다.</p>
      </AccountingConfirm>
    </div>
  )
}

/** 원고를 줄 번호와 함께 글자로만(검사의 'n행으로' 이동용). */
function LinedText({ text, empty }: { text: string; empty: string }) {
  if (!text.trim()) return <p className="small muted">{empty}</p>
  const lines = text.split('\n')
  return (
    <ol className="report-lines" aria-label="원고">
      {lines.map((l, i) => (
        <li key={i} id={`rd-line-${i + 1}`}>
          <span className="report-line">{l || ' '}</span>
        </li>
      ))}
    </ol>
  )
}

function FindingList({ findings, hasDoc, onGo }: { findings: Finding[]; hasDoc: boolean; onGo: (line: number) => void }) {
  if (!hasDoc) return <p className="small muted">원고가 생기면 사실 대조·결과보고 검사를 보여 줍니다.</p>
  if (!findings.length) return <p className="small muted">오류·주의가 없습니다.</p>
  const sorted = [...findings].sort((a, b) => (a.level === b.level ? (a.line ?? 1e9) - (b.line ?? 1e9) : a.level === '오류' ? -1 : 1))
  return (
    <ul className="report-findings">
      {sorted.map((f, i) => (
        <li key={i}>
          <Badge tone={f.level === '오류' ? 'danger' : f.level === '주의' ? 'warn' : 'info'}>{f.level}</Badge> <strong className="small">{f.kind}</strong>
          <p className="small">{f.message}</p>
          {f.line != null && (
            <button type="button" className="s7-linkbtn small" onClick={() => onGo(f.line as number)}>
              {f.line}번째 줄로 가기
            </button>
          )}
        </li>
      ))}
    </ul>
  )
}

function ApprovalCopy({ eventId, rec }: { eventId: string; rec: ExportRecord }) {
  const [msg, setMsg] = useState<string | null>(null)
  return (
    <div className="row-gap wrap">
      <button
        type="button"
        className="secondary small-btn"
        onClick={() =>
          void copyPlaintext(eventId, MODULE, rec)
            .then((t) => setMsg(t === null ? '복사하지 못했습니다. 평문 파일을 내려받아 여세요.' : '기안 본문을 복사했습니다. 전자결재 본문 칸에 붙여 넣으세요.'))
            .catch((e) => setMsg(errorMessage(e)))
        }
      >
        내부결재 기안 본문 복사
      </button>
      {msg && (
        <span className="small" role="status">
          {msg}
        </span>
      )}
    </div>
  )
}

function History({
  gens,
  busy,
  onView,
  onAdopt,
}: {
  gens: GenerationRecord[]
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
        <ul className="plain-list report-files">
          {list.map((g) => (
            <li key={g.id}>
              <strong className="small">{g.kind === 'ai' ? 'AI 생성본' : g.kind === 'code' ? '자동 생성본' : '내 수정본'}</strong>{' '}
              <span className="small muted">{shortStamp(g.created_at)}</span> {isDiscardedRewrite(g, gens) ? (
                <Badge tone="warn">재작성본(남기지 않음)</Badge>
              ) : (
                g.rejected_rewrite && <Badge tone="plain">재작성본을 버리고 남긴 초안</Badge>
              )}
              <div className="row-gap wrap">
                <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onView(g)}>
                  보기
                </button>
                <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onAdopt(g)}>
                  이 판으로 바꾸기
                </button>
              </div>
            </li>
          ))}
        </ul>
      </details>
    </section>
  )
}
