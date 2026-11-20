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
}

export default function ExportPanel({ eventId, module, doc, jobActive, onExport, dirty }: ExportPanelProps) {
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

  const isStale = (r: ExportRecord) =>
    r.role === 'approval_body' ? approvalSha !== null && r.from_sha256 !== approvalSha : r.from_sha256 !== doc.sha256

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

  return (
    <section className="card" aria-labelledby="ex-h">
      <h2 id="ex-h">내보내기</h2>
      <div className="row-gap wrap">
        <button type="button" disabled={noDoc || jobActive || busy !== null} onClick={() => void run('export', () => onExport(['hwpx', 'pdf']))}>
          HWPX·PDF 만들기
        </button>
        <button type="button" className="secondary" disabled={noDoc || jobActive || busy !== null} onClick={() => void run('export', () => onExport(['hwpx']))}>
          HWPX만
        </button>
      </div>
      {dirty && <p className="small warn-text">저장하지 않은 원고 수정은 내보내기에 들어가지 않습니다. 먼저 저장하세요.</p>}
      {hasMarkerFinding && <p className="small warn-text">원고에 채우지 않은 표식이 남아 있으면 내보내기가 거부됩니다.</p>}
      <p className="hint">HWPX의 정본은 한글에서 열어 확인하세요. PDF는 확인용입니다.</p>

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
                  onClick={() => void run(`dl-${r.file}`, () => downloadFile(docFileUrl(eventId, module, r.file), r.file.split('/').pop()))}
                >
                  {EXPORT_ROLE_LABELS[r.role] ?? r.role} {EXPORT_FORMAT_LABELS[r.format] ?? r.format} 내려받기
                </button>
                {isStale(r) && <Badge tone="warn">바뀜</Badge>}
              </div>
              <span className="small muted">
                {shortStamp(r.at)} · kordoc {r.kordoc_version}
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
