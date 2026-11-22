// 내보내기 판: [HWPX·PDF 내보내기], 최근 내보낸 파일 내려받기, 전자결재 본문(평문) 복사.
import { useEffect, useState } from 'react'
import {
  api,
  copyPlaintext,
  docFileUrl,
  downloadFile,
  errorMessage,
  latestPlaintext,
  type DocModuleId,
  type DocView,
  type ExportRecord,
} from '../../api'
import { Badge, ErrorBox } from '../../components'
import { confirmSpots, exportFileName } from './docText'
import { isExportStale } from './hwpEditorLogic'
import { EXPORT_FORMAT_LABELS, EXPORT_ROLE_LABELS, latestExports, shortStamp } from './util'

export interface ExportPanelProps {
  eventId: string
  module: DocModuleId
  doc: DocView
  /** 다른 작업(생성·내보내기)이 도는 중이면 참 */
  jobActive: boolean
  onExport: (formats: Array<'hwpx' | 'pdf'>) => Promise<void>
  /** 원고에 저장하지 않은 수정이 있으면 참(내보내기 전에 저장하라고 알린다) */
  dirty: boolean
  /** 문서별 입력에 저장하지 않은 고침이 있으면 참(원고에 아직 들어가지 않았다고 알린다) */
  inputsDirty?: boolean
  /** 내려받기 파일 이름에 쓰는 행사명·문서 이름 */
  eventTitle?: string
  docLabel?: string
  /** 방금 끝난 내보내기 알림(DocPage가 작업이 끝나면 넣는다) */
  doneMsg?: string | null
}

export default function ExportPanel({ eventId, module, doc, jobActive, onExport, dirty, inputsDirty = false, eventTitle, docLabel = '', doneMsg }: ExportPanelProps) {
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [approvalSha, setApprovalSha] = useState<string | null>(null)

  const recs = latestExports(doc.exports)
  const bodyTxt = latestPlaintext(doc.exports, 'main')
  const approvalTxt = module === 'plan' ? latestPlaintext(doc.exports, 'approval_body') : null

  // 기안 본문 평문이 지금 기안 본문과 같은 판에서 나왔는지 보려고 그 part의 해시를 읽는다
  useEffect(() => {
    if (module !== 'plan' || !approvalTxt) return
    let alive = true
    api
      .getDoc(eventId, module, 'approval_body')
      .then((v) => alive && setApprovalSha(v.sha256))
      .catch(() => alive && setApprovalSha(null))
    return () => {
      alive = false
    }
  }, [eventId, module, approvalTxt, doc.sha256])

  // 본문은 편집본(있으면)과, 붙임은 늘 AI 초안과, 기안 본문은 그 part와 견준다(서버 stale.py와 같은 규칙)
  const isStale = (r: ExportRecord) => isExportStale(r, doc, approvalSha)

  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key)
    setErr(null)
    setMsg(null)
    try {
      await fn()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  const copy = (r: ExportRecord, label: string) =>
    run(`copy-${r.file}`, async () => {
      const text = await copyPlaintext(eventId, module, r)
      setMsg(text === null ? '복사하지 못했습니다. 평문 파일을 내려받아 여세요.' : `${label}을 복사했습니다. 전자결재 본문 칸에 붙여 넣으세요.`)
    })

  const noDoc = !doc.markdown.trim()
  const hasMarkerFinding = doc.findings.some((f) => f.kind === '남은 기호')
  // '[확인 필요]' 자리는 막지 않지만(주의) 파일에 그대로 인쇄되므로 내보내기 전에 한 번 묻는다
  const spots = confirmSpots(doc.findings)
  const spotWhere = spots.lines.length > 0 ? `(${spots.lines.slice(0, 6).join('·')}${spots.lines.length > 6 ? ' 등' : ''}번째 줄)` : ''
  const exportWith = (formats: Array<'hwpx' | 'pdf'>) => {
    if (
      spots.count > 0 &&
      !window.confirm(
        `원고에 '[확인 필요]' 자리가 ${spots.count}곳${spotWhere} 남아 있습니다.\n그대로 내보내면 파일에도 그 글자가 인쇄됩니다. 그래도 만들까요?`,
      )
    )
      return
    void run('export', () => onExport(formats))
  }

  return (
    <section className="card" aria-labelledby="ex-h">
      <h2 id="ex-h">내보내기</h2>
      <div className="row-gap wrap">
        <button type="button" disabled={noDoc || jobActive || busy !== null} onClick={() => exportWith(['hwpx', 'pdf'])}>
          HWPX·PDF 만들기
        </button>
        <button type="button" className="secondary" disabled={noDoc || jobActive || busy !== null} onClick={() => exportWith(['hwpx'])}>
          HWPX만
        </button>
      </div>
      {dirty && <p className="small warn-text">저장하지 않은 원고 수정은 내보내기에 들어가지 않습니다. 먼저 저장하세요.</p>}
      {inputsDirty && (
        <p className="small warn-text">문서별 입력에 저장하지 않은 고침이 있습니다. 그 고침은 아직 원고에 들어가지 않았습니다 — [입력 저장] 뒤 [다시 만들기]나 [표 다시 채우기]를 하세요.</p>
      )}
      {hasMarkerFinding && <p className="small warn-text">원고에 채우지 않은 자리가 남아 있으면 파일을 만들지 않습니다. 검사 결과를 보고 먼저 채우세요.</p>}
      {spots.count > 0 && (
        <p className="notice notice-caution small" role="note">
          원고에 '[확인 필요]' 자리가 {spots.count}곳{spotWhere} 남아 있습니다. 그대로 내보내면 파일에도 그 글자가 인쇄됩니다.
        </p>
      )}
      {doneMsg && (
        <p className="small doc-done" role="status">
          {doneMsg}
        </p>
      )}
      {doc.edited && <p className="small muted">화면에서 고쳐 저장한 문서(편집본)를 그대로 HWPX·PDF로 만듭니다.</p>}
      <p className="hint">
        HWPX의 정본은 한글에서 열어 확인하세요. PDF는 확인용입니다. 내려받은 파일은 브라우저의 다운로드 폴더에 들어갑니다. 만든 파일은 이
        행사의 폴더 안에도 보관되므로, 나중에 이 화면에서 다시 내려받을 수 있습니다.
      </p>

      {(bodyTxt || approvalTxt) && (
        <div className="doc-copy">
          {bodyTxt && (
            <div className="row-gap wrap">
              <button type="button" className="secondary" disabled={busy !== null} onClick={() => void copy(bodyTxt, '전자결재 본문')}>
                전자결재 본문 복사
              </button>
              {isStale(bodyTxt) && <Badge tone="warn">원고가 그 뒤에 바뀜 — 다시 내보내기</Badge>}
            </div>
          )}
          {approvalTxt && (
            <div className="row-gap wrap">
              <button type="button" className="secondary" disabled={busy !== null} onClick={() => void copy(approvalTxt, '내부결재 기안 본문')}>
                내부결재 기안 본문 복사
              </button>
              {isStale(approvalTxt) && <Badge tone="warn">기안 본문이 그 뒤에 바뀜 — 다시 내보내기</Badge>}
            </div>
          )}
        </div>
      )}
      {module === 'coop_letter' && !bodyTxt && !noDoc && (
        <p className="small muted">전자결재 본문 평문은 내보내기를 하면 함께 만들어집니다.</p>
      )}

      {msg && (
        <p className="small" role="status">
          {msg}
        </p>
      )}
      {err && <ErrorBox message={err} />}

      {recs.length > 0 ? (
        <ul className="plain-list doc-files">
          {recs.map((r) => (
            <li key={`${r.role}-${r.format}`}>
              <div className="row-gap wrap">
                <button
                  type="button"
                  className="secondary small-btn"
                  disabled={busy !== null}
                  onClick={() => void run(`dl-${r.file}`, () => downloadFile(docFileUrl(eventId, module, r.file), exportFileName(eventTitle, docLabel, r)))}
                >
                  {EXPORT_ROLE_LABELS[r.role] ?? r.role} {EXPORT_FORMAT_LABELS[r.format] ?? r.format} 내려받기
                </button>
                {isStale(r) && <Badge tone="warn">바뀜</Badge>}
              </div>
              <span className="small muted" title={r.kordoc_version ? `변환기 판 ${r.kordoc_version}` : undefined}>
                {shortStamp(r.at)}에 만듦
              </span>
              {r.warnings.length > 0 && (
                <ul className="small warn-text doc-warn-list">
                  {r.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="small muted">아직 내보낸 파일이 없습니다.</p>
      )}
    </section>
  )
}
