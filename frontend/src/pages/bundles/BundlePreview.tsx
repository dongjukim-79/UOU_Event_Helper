// 양식 묶음 미리보기 칸(대표 피드백 3.1): 화면 오른쪽(휴대폰은 아래). AI 없이 지어낸 예시 원고를 지금 묶음의
// 견본·서식 규칙으로 그린 쪽 그림을 보인다. 서식 규칙을 바꾸면 잠깐 뒤 다시 그리고(저장 전 값),
// 견본 한글 파일을 끌어다 놓으면 저장하지 않고 그 견본으로 바로 그린다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, errorMessage, type BundleOptions, type OfficialHead } from '../../api'
import { Badge } from '../../components'
import { DropZone, type DropItem } from '../../components/DropZone'
import { getPreviewKinds, postPreview, postPreviewUpload } from './previewApi'
import {
  FALLBACK_KINDS,
  PREVIEW_NOTE,
  TEMPLATE_MAX_MB,
  debounceFor,
  morePagesText,
  pageLabels,
  previewKey,
  sourceText,
  svgDataUrl,
  templateFileProblem,
  uploadFailText,
  type PreviewKind,
  type PreviewResult,
} from './previewLogic'

export interface PreviewDraft {
  bundleId: string
  options: BundleOptions
  official: OfficialHead
  dirty: boolean
}

export function BundlePreview({
  bundleId,
  bundleName,
  revision,
  draft,
}: {
  bundleId: string
  bundleName: string
  /** 묶음 해시 — 견본을 올리거나 지우면 바뀌어 다시 그린다. */
  revision: string
  /** 편집 중인 값(이 묶음을 열어 고치는 중일 때만). */
  draft: PreviewDraft | null
}) {
  const [kinds, setKinds] = useState<PreviewKind[]>(FALLBACK_KINDS)
  const [module, setModule] = useState('plan')
  const [upload, setUpload] = useState<File | null>(null)
  const [uploadProblem, setUploadProblem] = useState<string | null>(null)
  const [result, setResult] = useState<PreviewResult | null>(null)
  const [drawing, setDrawing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const seq = useRef(0)
  const abort = useRef<AbortController | null>(null)
  const prev = useRef<{ bundleId: string; module: string; revision: string; uploadKey: string } | null>(null)

  useEffect(() => {
    let alive = true
    getPreviewKinds()
      .then((k) => alive && k.length > 0 && setKinds(k))
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [])

  // 다른 묶음으로 바꾸면 올린 견본은 뺀다(그 묶음에 저장한 것이 아니므로)
  useEffect(() => {
    setUpload(null)
    setUploadProblem(null)
  }, [bundleId])

  const myDraft = draft && draft.bundleId === bundleId ? draft : null
  const options = myDraft?.options ?? null
  const official = myDraft?.official ?? null
  const uploadMeta = upload ? { name: upload.name, size: upload.size, lastModified: upload.lastModified } : null
  const key = previewKey({ bundleId, module, options, official, revision, upload: uploadMeta })
  const uploadKey = uploadMeta ? JSON.stringify(uploadMeta) : ''

  useEffect(() => {
    const now = { bundleId, module, revision, uploadKey }
    const wait = debounceFor(prev.current, now)
    prev.current = now
    const my = ++seq.current
    // 기다리는 동안에도 '최신 모습'으로 보이지 않게 바로 '그리는 중'
    setDrawing(true)
    const sentUpload = upload
    const timer = window.setTimeout(() => {
      abort.current?.abort() // 앞 요청은 끊는다(서버도 더 새 요청이 오면 앞 요청을 그리지 않는다)
      const ctl = new AbortController()
      abort.current = ctl
      setDrawing(true)
      setError(null)
      const body = { module_id: module, options, official }
      const req = upload ? postPreviewUpload(bundleId, upload, body, ctl.signal) : postPreview(bundleId, body, ctl.signal)
      req
        .then((r) => {
          if (my !== seq.current) return
          setResult(r)
          setDrawing(false)
        })
        .catch((e) => {
          if (my !== seq.current) return
          if (e instanceof DOMException && e.name === 'AbortError') return
          if (e instanceof ApiError && e.code === 'superseded') return // 더 새 요청이 그리는 중
          if (sentUpload && e instanceof ApiError && e.status >= 400 && e.status < 500 && e.code !== 'session_expired') {
            // 올린 견본을 쓸 수 없으면 그 견본은 빼고 알린다(앞 모습은 그대로 두고 다시 그린다)
            setUploadProblem(uploadFailText(sentUpload.name, errorMessage(e)))
            setUpload(null)
            return
          }
          setDrawing(false)
          setError(errorMessage(e))
        })
    }, wait)
    return () => window.clearTimeout(timer)
    // key가 bundleId·module·options·official·revision·upload를 모두 담는다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])

  useEffect(() => () => abort.current?.abort(), [])

  const onFiles = (items: DropItem[]) => {
    const f = items[0]?.file
    if (!f) return
    const p = templateFileProblem(f.name, f.size)
    setUploadProblem(p)
    if (!p) setUpload(f)
  }

  const labels = useMemo(() => (result ? pageLabels(result.pages) : []), [result])
  const shownFor = result && result.module_id === module ? result : null
  const kindLabel = kinds.find((k) => k.module_id === module)?.label ?? '문서'

  return (
    <section className="card bundle-preview" aria-labelledby="bp-title">
      <div className="bundle-preview-head">
        <h2 id="bp-title">미리보기</h2>
        <span role="status" aria-live="polite">
          {drawing ? (
            <Badge tone="info">그리는 중…</Badge>
          ) : error ? (
            <Badge tone="warn">그리지 못함</Badge>
          ) : shownFor ? (
            <Badge tone="ok">최신 모습</Badge>
          ) : (
            <Badge>준비 중</Badge>
          )}
        </span>
      </div>
      <p className="small muted">
        지어낸 예시 행사를 <strong>{bundleName}</strong> 서식으로 그렸습니다. {PREVIEW_NOTE}.
      </p>

      <div className="bundle-preview-tabs" role="tablist" aria-label="문서 종류">
        {kinds.map((k) => (
          <button
            key={k.module_id}
            type="button"
            role="tab"
            aria-selected={module === k.module_id}
            className={module === k.module_id ? 'bundle-preview-tab is-on' : 'bundle-preview-tab'}
            onClick={() => setModule(k.module_id)}
          >
            {k.label}
          </button>
        ))}
      </div>

      <p className="small">{sourceText(shownFor, upload?.name ?? null, Boolean(myDraft?.dirty))}</p>
      {error && (
        <div className="notice notice-error" role="alert">
          {error}
        </div>
      )}
      {shownFor && shownFor.warnings.length > 0 && (
        <ul className="small muted bundle-preview-warn">
          {shownFor.warnings.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      )}

      <div className={`bundle-preview-pages${drawing ? ' is-drawing' : ''}`} aria-busy={drawing}>
        {!shownFor && !error && <p className="muted">{kindLabel} 미리보기를 그리는 중…</p>}
        {shownFor &&
          shownFor.pages.map((p, i) => (
            <figure key={`${shownFor.module_id}-${i}`} className="bundle-preview-page">
              <img src={svgDataUrl(p.svg)} alt={`${kindLabel} 미리보기 ${labels[i]}`} loading={i > 1 ? 'lazy' : 'eager'} />
              <figcaption className="small muted">{labels[i]}</figcaption>
            </figure>
          ))}
        {shownFor && morePagesText(shownFor.pages.length, shownFor.total_pages) && (
          <p className="small muted">{morePagesText(shownFor.pages.length, shownFor.total_pages)}</p>
        )}
      </div>

      <DropZone
        className="bundle-preview-drop"
        accept=".hwpx,.hwp"
        multiple={false}
        label="견본 한글 파일로 미리 보기"
        hint={`견본 파일(.hwpx·.hwp, ${TEMPLATE_MAX_MB}MB 이하)을 끌어다 놓으면 저장하지 않고 그 견본으로 바로 그립니다.`}
        maxFileSize={TEMPLATE_MAX_MB * 1024 * 1024}
        fileButtonLabel="견본 파일 고르기"
        disabled={drawing && Boolean(upload)}
        onFiles={onFiles}
      >
        {upload && (
          <button type="button" className="secondary small-btn" onClick={() => setUpload(null)}>
            올린 견본 빼기
          </button>
        )}
      </DropZone>
      {uploadProblem && <p className="small warn-text" role="alert">{uploadProblem}</p>}
    </section>
  )
}
