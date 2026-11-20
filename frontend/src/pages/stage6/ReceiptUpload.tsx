// 영수증 [올리기] 탭(stage6-design 3-2-1·3-2-4): 끌어 놓기·종류 고르기·사진은 브라우저가 인식용 파생본(긴 변 1,600px JPEG)을
// 만들어 원본과 짝으로 올림 · [인식](설정에서 고른 AI 공급자에 그림을 보냄, 장마다 진행·장 사이에서 멈춤).
// 파생본은 메모리에서만 만들고 저장하지 않는다.
import { useEffect, useRef, useState, type DragEvent } from 'react'
import {
  EVIDENCE_KIND_LABELS,
  RECEIPT_ACCEPT,
  RECEIPT_FILE_LIMIT,
  RECEIPT_MAX_FILES,
  RECEIPT_STATUS_LABELS,
  api,
  errorMessage,
  isProviderBlocked,
  type EvidenceKind,
  type ReceiptRecord,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { AccountingError, AccountingJobLine, AccountingLock, type AccountingJobState } from './common'
import {
  RECOG_KINDS,
  UPLOAD_KINDS,
  chunk,
  formatBytes,
  isRecogKind,
  recognizable,
  recognizeDefault,
  uploadProblem,
  type RecogOutcome,
} from './logicB'
import { isPhotoFile, makeRecogDerivative } from './receiptUtil'

/** 휴대전화 사진 옮기기 안내(질문 26). 앱은 127.0.0.1에만 열려 휴대전화에서 닿지 않는다. */
export const PHONE_PHOTO_NOTE =
  "휴대전화 사진은 에어드롭·메신저 PC판·케이블로 이 PC에 옮긴 뒤 올리세요(아이폰은 HEIC — 맥은 자동 변환, 윈도우는 '높은 호환성' 설정 권장)."

type Derivative = { state: 'making' } | { state: 'ready'; blob: Blob; w: number; h: number } | { state: 'none'; why: string }

interface Pending {
  key: string
  file: File
  problem: string | null
  recog: Derivative
}

const DOC_KINDS = UPLOAD_KINDS.filter((k) => !isRecogKind(k))

let seq = 0

async function derivativeOf(file: File): Promise<Derivative> {
  if (!isPhotoFile(file)) return { state: 'none', why: 'PDF — 글을 뽑거나 사람이 넣습니다' }
  const blob = await makeRecogDerivative(file)
  if (!blob) {
    return /\.heic$/i.test(file.name)
      ? { state: 'none', why: '이 브라우저는 HEIC를 못 엽니다 — 맥 서버가 변환(윈도우는 JPEG로 다시)' }
      : { state: 'none', why: '그림을 읽지 못했습니다 — 사람이 칸을 넣습니다' }
  }
  // 크기 표시용(파생본의 실제 크기는 서버가 다시 본다)
  let w = 0
  let h = 0
  try {
    const bmp = await createImageBitmap(blob)
    w = bmp.width
    h = bmp.height
    bmp.close()
  } catch {
    /* 크기 표시만 빠진다 */
  }
  return { state: 'ready', blob, w, h }
}

export function ReceiptUpload({
  eventId,
  records,
  recogJob,
  recogError,
  outcome,
  onRecognize,
  onChanged,
  onReview,
}: {
  eventId: string
  records: ReceiptRecord[]
  recogJob: AccountingJobState
  recogError: unknown
  outcome: RecogOutcome | null
  onRecognize: (ids: string[]) => void
  onChanged: () => void
  onReview: (id: string) => void
}) {
  const [kind, setKind] = useState<EvidenceKind>('other_receipt')
  const [pending, setPending] = useState<Pending[]>([])
  const [over, setOver] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [done, setDone] = useState<{ added: number; same: number } | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const addFiles = (list: FileList | File[]) => {
    const files = Array.from(list)
    const items: Pending[] = files.map((file) => ({
      key: `f${++seq}`,
      file,
      problem: uploadProblem(file.name, file.size, RECEIPT_FILE_LIMIT, RECEIPT_ACCEPT),
      recog: { state: 'making' },
    }))
    setDone(null)
    setPending((p) => [...p, ...items])
    for (const it of items) {
      if (it.problem) {
        setPending((p) => p.map((x) => (x.key === it.key ? { ...x, recog: { state: 'none', why: '올리지 않음' } } : x)))
        continue
      }
      void derivativeOf(it.file).then((d) => {
        if (alive.current) setPending((p) => p.map((x) => (x.key === it.key ? { ...x, recog: d } : x)))
      })
    }
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files)
  }

  const ok = pending.filter((p) => !p.problem)
  const making = ok.some((p) => p.recog.state === 'making')

  const upload = async () => {
    setBusy(true)
    setError(null)
    let added = 0
    let same = 0
    const sent: string[] = []
    try {
      for (const part of chunk(ok, RECEIPT_MAX_FILES)) {
        const res = await api.uploadReceipts(
          eventId,
          kind,
          part.map((p) => ({ file: p.file, filename: p.file.name, recog: p.recog.state === 'ready' && isRecogKind(kind) ? p.recog.blob : null })),
        )
        added += res.records.length - res.same_file.length
        same += res.same_file.length
        sent.push(...part.map((p) => p.key))
      }
      setDone({ added, same })
      setPending((p) => p.filter((x) => !sent.includes(x.key) && !x.problem))
    } catch (e) {
      setError(e)
      setPending((p) => p.filter((x) => !sent.includes(x.key)))
    } finally {
      setBusy(false)
      if (sent.length) onChanged()
    }
  }

  return (
    <>
      <InfoBox>{PHONE_PHOTO_NOTE}</InfoBox>
      <AccountingLock>
        <section className="card" aria-labelledby="s6b-up-h">
          <h3 id="s6b-up-h" className="s6b-h3">
            원본 올리기
          </h3>
          <label>
            증빙 종류
            <select value={kind} onChange={(e) => setKind(e.target.value as EvidenceKind)}>
              <optgroup label="영수증류(인식 — 확인 화면에서 칸을 확정)">
                {RECOG_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {EVIDENCE_KIND_LABELS[k]}
                    {k === 'other_receipt' ? '(종류는 인식이 정함)' : ''}
                  </option>
                ))}
              </optgroup>
              <optgroup label="증빙 서류(인식하지 않음 — 종류를 고르면 확정)">
                {DOC_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {EVIDENCE_KIND_LABELS[k]}
                  </option>
                ))}
              </optgroup>
            </select>
          </label>
          <p className="small muted">
            사례비·수당 지급용 영수증(주민등록번호 칸)은 올리지 않습니다 — 사람이 따로 처리합니다. 한 번에 {RECEIPT_MAX_FILES}장씩 나눠 올리고, 한
            파일은 {Math.round(RECEIPT_FILE_LIMIT / 1024 / 1024)}MB까지입니다.
          </p>
          <div
            className={`s6b-drop${over ? ' s6b-drop-over' : ''}`}
            onDragOver={(e) => {
              e.preventDefault()
              if (!over) setOver(true)
            }}
            onDragLeave={() => setOver(false)}
            onDrop={onDrop}
          >
            <p>여기에 파일을 끌어 놓거나</p>
            <button type="button" className="secondary" onClick={() => inputRef.current?.click()}>
              파일 고르기
            </button>
            <input
              ref={inputRef}
              type="file"
              multiple
              accept={RECEIPT_ACCEPT}
              className="sr-only"
              aria-label="영수증 파일 고르기"
              onChange={(e) => {
                if (e.target.files) addFiles(e.target.files)
                e.target.value = ''
              }}
            />
            <p className="small muted">JPG·PNG·WEBP·HEIC·PDF. 사진은 이 브라우저에서 긴 변 1,600px JPEG 인식용 파생본을 만들어 함께 보냅니다(저장하지 않음).</p>
          </div>
          {pending.length > 0 && (
            <div className="table-wrap s6b-gap-top">
              <table>
                <caption className="small muted">올릴 파일 {pending.length}개</caption>
                <thead>
                  <tr>
                    <th scope="col">파일</th>
                    <th scope="col" className="num">
                      크기
                    </th>
                    <th scope="col">인식용 파생본</th>
                    <th scope="col">
                      <span className="sr-only">빼기</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {pending.map((p) => (
                    <tr key={p.key} className={p.problem ? 's6b-dim' : undefined}>
                      <td>{p.file.name}</td>
                      <td className="num">{formatBytes(p.file.size)}</td>
                      <td className="small">
                        {p.problem ? (
                          <span className="error-text">{p.problem}</span>
                        ) : p.recog.state === 'making' ? (
                          '만드는 중…'
                        ) : p.recog.state === 'ready' ? (
                          <Badge tone="ok">{p.recog.w ? `${p.recog.w}×${p.recog.h} JPEG` : 'JPEG'}</Badge>
                        ) : (
                          <span className="muted">{p.recog.why}</span>
                        )}
                      </td>
                      <td>
                        <button type="button" className="secondary small-btn" disabled={busy} onClick={() => setPending((x) => x.filter((y) => y.key !== p.key))}>
                          빼기
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="row-gap wrap s6b-gap-top">
            <button type="button" disabled={busy || making || ok.length === 0} onClick={() => void upload()}>
              {busy ? '올리는 중…' : making ? '파생본 만드는 중…' : ok.length === 0 ? '올릴 파일을 고르세요' : `${ok.length}개 올리기 — ${EVIDENCE_KIND_LABELS[kind]}`}
            </button>
            {done && (
              <span className="small" role="status">
                {done.added}개 올렸습니다{done.same > 0 ? ` · 같은 파일이 이미 있어 ${done.same}개는 새로 저장하지 않았습니다` : ''}.
              </span>
            )}
          </div>
          {error != null && <AccountingError error={error} onClose={() => setError(null)} />}
        </section>

        <RecognizePanel records={records} job={recogJob} error={recogError} outcome={outcome} onRecognize={onRecognize} onReview={onReview} />
      </AccountingLock>
    </>
  )
}

function RecognizePanel({
  records,
  job,
  error,
  outcome,
  onRecognize,
  onReview,
}: {
  records: ReceiptRecord[]
  job: AccountingJobState
  error: unknown
  outcome: RecogOutcome | null
  onRecognize: (ids: string[]) => void
  onReview: (id: string) => void
}) {
  const cands = records.filter(recognizable)
  const [picked, setPicked] = useState<Set<string>>(() => new Set(cands.filter(recognizeDefault).map((r) => r.id)))
  const candKey = cands.map((r) => `${r.id}:${r.status}:${r.method}`).join(',')
  useEffect(() => {
    setPicked(new Set(cands.filter(recognizeDefault).map((r) => r.id)))
    // 기록 목록이 바뀔 때만 기본 고르기를 다시 한다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candKey])
  const ids = cands.filter((r) => picked.has(r.id)).map((r) => r.id)
  return (
    <section className="card" aria-labelledby="s6b-rec-h">
      <h3 id="s6b-rec-h" className="s6b-h3">
        인식
      </h3>
      <p className="small muted">
        설정에서 고른 AI 공급자(영수증 인식 모듈 지정, 없으면 전역 기본)에 인식용 그림을 보내 읽습니다. 장마다 진행되고 [중지]는 장 사이에서
        멈춥니다. 모델이 읽은 값은 사람이 원본 옆에서 확인해야 확정됩니다.
      </p>
      {cands.length === 0 ? (
        <p className="small muted">인식할 영수증이 없습니다(올린 영수증류 중 확정·제외 전인 것만).</p>
      ) : (
        <ul className="plain-list small">
          {cands.map((r) => (
            <li key={r.id}>
              <label className="check">
                <input
                  type="checkbox"
                  checked={picked.has(r.id)}
                  onChange={(e) =>
                    setPicked((s) => {
                      const n = new Set(s)
                      if (e.target.checked) n.add(r.id)
                      else n.delete(r.id)
                      return n
                    })
                  }
                />
                {EVIDENCE_KIND_LABELS[r.kind]} · {RECEIPT_STATUS_LABELS[r.status]}
                {r.method !== 'none' ? ` · ${r.method === 'manual' ? '사람 입력' : '읽음'}` : ''} <span className="muted">({r.id})</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      <div className="row-gap wrap">
        <button type="button" disabled={ids.length === 0 || job.active} onClick={() => onRecognize(ids)}>
          {job.active ? '인식 중…' : `고른 ${ids.length}장 인식`}
        </button>
      </div>
      <AccountingJobLine state={job} />
      {error != null &&
        (isProviderBlocked(error) ? (
          <ErrorBox message={errorMessage(error)}>
            <p className="small">설정 &gt; 모델 공급자에서 전역 기본이나 영수증 인식 모듈의 공급자를 정하거나, 확인 탭에서 칸을 직접 넣으세요.</p>
          </ErrorBox>
        ) : (
          <AccountingError error={error} />
        ))}
      {outcome && (
        <div className="small s6b-gap-top" role="status">
          <p>
            읽음 {outcome.done.length} · 오류로 칸을 비움 {outcome.rejected.length} · 사람 입력 {outcome.manual.length}
            {outcome.removed.length > 0 && ` · 지급용 영수증이라 지움 ${outcome.removed.length}`}
            {outcome.unchanged.length > 0 && ` · 그대로 ${outcome.unchanged.length}`}
          </p>
          {[...outcome.rejected, ...outcome.done, ...outcome.manual][0] && (
            <button type="button" className="secondary small-btn" onClick={() => onReview([...outcome.rejected, ...outcome.done, ...outcome.manual][0])}>
              확인하러 가기
            </button>
          )}
        </div>
      )}
    </section>
  )
}
