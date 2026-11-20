// 내보낸 PDF 미리보기: 가장 최근 PDF(본문 → 붙임 → 기안 본문)를 화면 안 iframe으로 보여 준다.
// 서버는 ?inline=1일 때 PDF만 inline으로 준다(경로 탈출 차단은 그대로). 펼칠 때만 불러온다.
// 탭 제목은 PDF 문서 제목(내보낼 때 '행사명 + 문서 종류'로 넣음)이 뜬다. 내려받기 이름도 문서 이름으로 맞춘다.
import { useState } from 'react'
import { ApiError, docFileInlineUrl, docFileUrl, type DocView } from '../../api'
import { Badge } from '../../components'
import { EXPORT_ROLE_LABELS, latestExports, shortStamp } from './util'

export interface PdfPreviewProps {
  eventId: string
  module: string
  doc: DocView
  // 문서 이름(행사명 + 문서 종류). iframe 제목·내려받기 파일 이름에 쓴다. 없으면 역할 이름만
  docName?: string
}

/** 파일 이름에 쓸 수 없는 글자를 '_'로 바꾼다(윈도우 금지 글자 포함). */
export function pdfFileName(docName: string | undefined, roleLabel: string, fallback: string): string {
  const base = [docName?.trim(), roleLabel === '본문' ? '' : roleLabel].filter(Boolean).join(' ')
  const safe = base.replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_').replace(/\s+/g, ' ').trim()
  return safe ? `${safe}.pdf` : fallback
}

async function savePdf(url: string, name: string): Promise<void> {
  let res: Response
  try {
    res = await fetch(url, { credentials: 'same-origin' })
  } catch {
    throw new ApiError('앱 서버에 연결하지 못했습니다. 실행 창이 켜져 있는지 확인하세요.', 0, 'network')
  }
  if (!res.ok) throw new ApiError(`PDF를 받지 못했습니다(${res.status}).`, res.status, 'download')
  const href = URL.createObjectURL(await res.blob())
  try {
    const a = document.createElement('a')
    a.href = href
    a.download = name // 서버 파일 이름(plan_1.pdf) 대신 문서 이름으로 저장
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    setTimeout(() => URL.revokeObjectURL(href), 1000)
  }
}

export default function PdfPreview({ eventId, module, doc, docName }: PdfPreviewProps) {
  const pdfs = latestExports(doc.exports).filter((r) => r.format === 'pdf')
  const [open, setOpen] = useState(false)
  const [pick, setPick] = useState<string | null>(null)
  const [dlError, setDlError] = useState<string | null>(null)
  if (pdfs.length === 0) return null
  const cur = pdfs.find((r) => r.file === pick) ?? pdfs[0]
  // 기안 본문 PDF는 다른 part에서 나오므로 '바뀜' 비교는 본문·붙임만 한다
  const stale = cur.role !== 'approval_body' && cur.from_sha256 !== doc.sha256
  const roleLabel = (role: string) => EXPORT_ROLE_LABELS[role] ?? role
  // 같은 파일 이름으로 다시 내보내도 새로 읽게 기록 시각을 붙인다
  const src = `${docFileInlineUrl(eventId, module, cur.file)}&v=${encodeURIComponent(cur.at)}`
  const serverName = cur.file.split('/').pop() || 'document.pdf'
  const fileName = pdfFileName(docName, roleLabel(cur.role), serverName)
  const frameTitle = [docName?.trim(), `${roleLabel(cur.role)} PDF 미리보기`].filter(Boolean).join(' ')
  const download = async () => {
    setDlError(null)
    try {
      await savePdf(docFileUrl(eventId, module, cur.file), fileName)
    } catch (e) {
      setDlError(e instanceof Error ? e.message : 'PDF를 받지 못했습니다.')
    }
  }

  return (
    <section className="card" aria-label="PDF 미리보기">
      <details onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary>PDF 미리보기</summary>
        <div className="row-gap wrap doc-pdf-head">
          {pdfs.length > 1 && (
            <label htmlFor="pdf-pick" className="doc-pdf-pick">
              볼 파일
              <select id="pdf-pick" value={cur.file} onChange={(e) => setPick(e.target.value)}>
                {pdfs.map((r) => (
                  <option key={r.file} value={r.file}>
                    {roleLabel(r.role)} PDF
                  </option>
                ))}
              </select>
            </label>
          )}
          <span className="small muted">
            {roleLabel(cur.role)} · {shortStamp(cur.at)}
          </span>
          {stale && <Badge tone="warn">원고가 그 뒤에 바뀜</Badge>}
        </div>
        <p className="hint">PDF는 확인용입니다. 정본은 HWPX를 한글에서 열어 확인하세요.</p>
        {open && (
          <iframe key={src} className="doc-pdf-frame" src={src} title={frameTitle} />
        )}
        <p className="small">
          {/* 휴대폰 브라우저는 iframe 안 PDF를 못 그리는 경우가 있어 새 창 열기를 함께 둔다 */}
          <a href={docFileInlineUrl(eventId, module, cur.file)} target="_blank" rel="noopener noreferrer">
            새 창에서 열기
          </a>{' '}
          ·{' '}
          <button type="button" className="secondary small-btn" onClick={() => void download()}>
            내려받기({fileName})
          </button>
        </p>
        {dlError && (
          <p className="small error-text" role="alert">
            {dlError}
          </p>
        )}
      </details>
    </section>
  )
}
