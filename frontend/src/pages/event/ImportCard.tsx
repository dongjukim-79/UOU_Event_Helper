// 새 행사·기본정보 수정 화면의 '자료에서 가져오기' 카드(docs/event-import-design.md 1-1·1-2).
// 끌어다 놓기(폴더는 webkitGetAsEntry로 안까지 훑음)·[파일 선택]·[폴더 선택] → 고른 것 목록 → [분석해서 채우기]
// → 진행 상자(getJob 1초 폴링, [그만두기]) → 확인 판(ImportReview) → [채우기] 뒤 접힌 요약 한 줄.
// 서버는 브라우저가 보낸 바이트만 읽는다. 브라우저 거르기(prefilterPaths)는 편의이고, 서버가 다시 거른다.
import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import {
  EVENT_KINDS,
  VENUE_KINDS,
  api,
  errorMessage,
  isJobFinished,
  type ImportResult,
  type ImportUploadItem,
  type JobView,
  type ReferenceDoc,
} from '../../api'
import { AiConsole, AiElapsed } from '../../components/AiConsole'
import { makeRecogDerivative } from '../stage6/receiptUtil'
import type { Draft } from './draftTypes'
import { ImportReview } from './ImportReview'
import {
  MAX_FILES,
  applyImport,
  defaultChecks,
  groupPicked,
  keepKnownChoices,
  isImagePath,
  jpgName,
  mergePicked,
  normPath,
  prefilterPaths,
  readAllEntries,
  removeGroup,
  sourceCounts,
  usesImages,
  type ApplyOutcome,
  type EntryLike,
  type ImportChecks,
} from './importLogic'

const REQUEST_LIMIT = 100 * 1024 * 1024

interface Picked {
  file: File
  path: string
  size: number
}

export interface FilledImport {
  outcome: ApplyOutcome
  result: ImportResult
  checks: ImportChecks
}

export interface ImportCardProps {
  draft: Draft
  /** [채우기]를 누르면: 화면이 Draft를 바꾸고 '가져옴' 표시·정해야 할 것을 잡는다. */
  onFilled: (f: FilledImport) => void
  /** [다시 고르기]·[닫기]로 가져온 것을 버리면(남길 것도 버린다). */
  onDiscard: () => void
  /** 기본정보 수정 화면: 이 행사의 참고 자료 목록과 [빼기]를 보인다. */
  eventId?: string
}

type Phase = 'pick' | 'upload' | 'run' | 'review' | 'filled'

function toPicked(files: FileList | File[]): Picked[] {
  return Array.from(files).map((f) => ({ file: f, path: normPath(f.webkitRelativePath || f.name), size: f.size }))
}

export function ImportCard({ draft, onFilled, onDiscard, eventId }: ImportCardProps) {
  const [phase, setPhase] = useState<Phase>('pick')
  const [items, setItems] = useState<Picked[]>([])
  const [over, setOver] = useState(false)
  const [reading, setReading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [importId, setImportId] = useState<string | null>(null)
  const [job, setJob] = useState<JobView | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [checks, setChecks] = useState<ImportChecks | null>(null)
  const [filledLine, setFilledLine] = useState('')
  const [refs, setRefs] = useState<ReferenceDoc[]>([])
  const fileInput = useRef<HTMLInputElement>(null)
  const dirInput = useRef<HTMLInputElement>(null)
  const draftRef = useRef(draft)
  draftRef.current = draft

  const pf = prefilterPaths(items)
  const groups = groupPicked(pf.keep.map((i) => i.path))
  const totalSize = pf.keep.reduce((s, i) => s + i.size, 0)
  const tooBig = totalSize > REQUEST_LIMIT
  const droppedReasons = new Map<string, number>()
  for (const d of pf.dropped) droppedReasons.set(d.reason, (droppedReasons.get(d.reason) ?? 0) + 1)

  // 이 행사의 참고 자료(수정 화면). 서버가 아직 모르면 조용히 비운다
  useEffect(() => {
    if (!eventId) return
    let alive = true
    api
      .listReferences(eventId)
      .then((r) => alive && setRefs(r))
      .catch(() => alive && setRefs([]))
    return () => {
      alive = false
    }
  }, [eventId])

  // 진행 따라가기(1초). 끝나면 결과를 받아 확인 판을 연다
  const jobId = job?.id ?? null
  useEffect(() => {
    if (phase !== 'run' || !jobId || !importId) return
    let alive = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async () => {
      try {
        const j = await api.getJob(jobId)
        if (!alive) return
        setJob(j)
        if (isJobFinished(j)) {
          if (j.state !== 'done') {
            setError(j.state === 'cancelled' ? '그만두었습니다.' : j.error || '자료를 읽지 못했습니다.')
            setPhase('pick')
            return
          }
          const r = keepKnownChoices(await api.getImport(importId), EVENT_KINDS, VENUE_KINDS)
          if (!alive) return
          setResult(r)
          setChecks(defaultChecks(r, draftRef.current))
          setPhase('review')
          return
        }
      } catch (e) {
        if (!alive) return
        setError(errorMessage(e))
        setPhase('pick')
        return
      }
      timer = setTimeout(() => void tick(), 1000)
    }
    timer = setTimeout(() => void tick(), 400)
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
    }
  }, [phase, jobId, importId])

  const add = (more: Picked[]) => {
    setError(null)
    setItems((cur) => mergePicked(cur, more))
  }

  const onPickFiles = (e: ChangeEvent<HTMLInputElement>) => {
    if (e.target.files) add(toPicked(e.target.files))
    e.target.value = '' // 같은 것을 다시 고를 수 있게
  }

  function onDragOver(e: DragEvent) {
    e.preventDefault()
    e.dataTransfer.dropEffect = 'copy'
    setOver(true)
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setOver(false)
    if (phase !== 'pick') return
    const dt = e.dataTransfer
    // 항목은 놓은 그 순간에만 읽을 수 있다 — 기다리기 전에 모두 꺼낸다
    const entries: EntryLike[] = []
    for (const it of Array.from(dt.items ?? [])) {
      if (it.kind !== 'file') continue
      const entry = typeof it.webkitGetAsEntry === 'function' ? it.webkitGetAsEntry() : null
      if (entry) entries.push(entry as unknown as EntryLike)
    }
    if (entries.length === 0) {
      if (dt.files?.length) add(toPicked(dt.files))
      return
    }
    setReading(true)
    readAllEntries<File>(entries)
      .then((got) => add(got.map((g) => ({ file: g.file, path: g.path, size: g.file.size }))))
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setReading(false))
  }

  async function start() {
    if (pf.keep.length === 0 || pf.tooMany || tooBig) return
    setError(null)
    setPhase('upload')
    try {
      // 그림은 긴 변 1,600px JPEG 파생본으로 올린다(못 열면 원본 — 맥 서버가 바꾼다)
      const upload: ImportUploadItem[] = []
      for (const it of pf.keep) {
        const name = it.file.name
        if (isImagePath(it.path)) {
          const d = await makeRecogDerivative(it.file)
          if (d) {
            upload.push({ file: d, path: jpgName(it.path), name: jpgName(name) })
            continue
          }
        }
        upload.push({ file: it.file, path: it.path, name })
      }
      const r = await api.startImport(upload)
      setImportId(r.import_id)
      setJob(r.job)
      setPhase('run')
    } catch (e) {
      setError(errorMessage(e))
      setPhase('pick')
    }
  }

  function dropServer() {
    if (importId) void api.dropImport(importId).catch(() => undefined)
  }

  function stop() {
    dropServer()
    setImportId(null)
    setJob(null)
    setPhase('pick')
  }

  function restart() {
    dropServer()
    setImportId(null)
    setJob(null)
    setResult(null)
    setChecks(null)
    setItems([])
    setError(null)
    setPhase('pick')
    onDiscard()
  }

  function closeReview() {
    // 채운 적이 있으면 결과를 남겨 두고 요약 줄로 돌아간다. 처음이면 버린다
    if (filledLine) {
      setPhase('filled')
      return
    }
    dropServer()
    setImportId(null)
    setResult(null)
    setChecks(null)
    setPhase('pick')
  }

  function fill() {
    if (!result || !checks) return
    const outcome = applyImport(draft, result, checks)
    onFilled({ outcome, result, checks })
    const n = sourceCounts(result.sources).read
    const rows = [outcome.programRows ? `프로그램 ${outcome.programRows}행` : '', outcome.budgetRows ? `예산 ${outcome.budgetRows}행` : '']
      .filter(Boolean)
      .join('·')
    setFilledLine(`자료 ${n}개에서 ${outcome.filled}칸${rows ? `과 ${rows}` : ''}을 채웠습니다.`)
    setPhase('filled')
  }

  async function removeRef(r: ReferenceDoc) {
    if (!eventId) return
    try {
      await api.deleteReference(eventId, r.id)
      setRefs((x) => x.filter((y) => y.id !== r.id))
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  const busy = phase === 'upload' || phase === 'run'

  return (
    <div className="import-card">
      {phase !== 'review' && phase !== 'filled' && (
        <>
          <p className="small">지난 행사 폴더나 계획서·예산안 파일을 넣으면 칸을 미리 채워 드립니다. 바뀌는 것만 고르면 됩니다.</p>
          <div
            className={`import-drop${over ? ' is-over' : ''}${busy ? ' is-disabled' : ''}`}
            onDragOver={onDragOver}
            onDragEnter={onDragOver}
            onDragLeave={() => setOver(false)}
            onDrop={onDrop}
          >
            <p className="hint">파일·폴더·압축(zip) 파일을 여기로 끌어다 놓으세요</p>
            <div className="row-gap wrap">
              <button type="button" className="secondary" disabled={busy} onClick={() => fileInput.current?.click()}>
                파일 선택
              </button>
              <button type="button" className="secondary" disabled={busy} onClick={() => dirInput.current?.click()}>
                폴더 선택
              </button>
              {reading && (
                <span className="small muted" role="status">
                  폴더 안 파일을 살피는 중…
                </span>
              )}
            </div>
            <input ref={fileInput} type="file" multiple hidden onChange={onPickFiles} />
            <input ref={dirInput} type="file" multiple hidden onChange={onPickFiles} {...{ webkitdirectory: '', directory: '' }} />
          </div>

          {groups.length > 0 && (
            <div className="import-picked">
              <p className="small">
                <strong>고른 것 ({groups.length}개)</strong>
              </p>
              <ul>
                {groups.map((g) => (
                  <li key={`${g.folder ? 'd' : 'f'}:${g.name}`}>
                    {g.folder ? (
                      <details>
                        <summary>
                          {g.name} <span className="small muted">(폴더, 파일 {g.count}개)</span>
                        </summary>
                        <ul className="small import-picked-files">
                          {pf.keep
                            .filter((i) => i.path.startsWith(`${g.name}/`))
                            .map((i) => (
                              <li key={i.path} className="path-text">
                                {i.path.slice(g.name.length + 1)}
                              </li>
                            ))}
                        </ul>
                      </details>
                    ) : (
                      <span>{g.name}</span>
                    )}
                    <button
                      type="button"
                      className="secondary small-btn"
                      disabled={busy}
                      aria-label={`${g.name} 빼기`}
                      onClick={() => setItems((cur) => removeGroup(cur, g))}
                    >
                      빼기
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {pf.dropped.length > 0 && (
            <details className="import-dropped small muted">
              <summary>
                가져오지 않음 {pf.dropped.length}개 —{' '}
                {[...droppedReasons.entries()].map(([r, n]) => `${r}(${n})`).join(', ')}
              </summary>
              <ul>
                {pf.dropped.map((d) => (
                  <li key={d.item.path}>
                    <span className="path-text">{d.item.path}</span> — {d.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {pf.tooMany && (
            <p className="small error-text" role="alert">
              한 번에 넣는 파일이 너무 많습니다({MAX_FILES}개까지) — 폴더를 나눠 넣으세요.
            </p>
          )}
          {tooBig && (
            <p className="small error-text" role="alert">
              한 번에 넣는 파일이 모두 100MB를 넘습니다 — 나눠 넣으세요.
            </p>
          )}

          {phase === 'pick' && (
            <div className="row-gap wrap import-go">
              <button type="button" disabled={pf.keep.length === 0 || pf.tooMany || tooBig || reading} onClick={() => void start()}>
                분석해서 채우기
              </button>
              {usesImages(pf.keep.map((i) => i.path)) && <span className="small muted">그림·스캔 문서는 AI 사용량을 씁니다</span>}
            </div>
          )}
          {busy && (
            <div className="import-progress" role="status" aria-live="polite">
              <span className="import-spinner" aria-hidden="true" />
              <span>
                {phase === 'upload' ? '올리는 중…' : job?.step || '파일 읽는 중…'}
                {phase === 'run' && <AiElapsed job={job} />}
              </span>
              {phase === 'run' && (
                <button type="button" className="secondary small-btn" onClick={stop}>
                  그만두기
                </button>
              )}
            </div>
          )}
          {phase !== 'upload' && <AiConsole job={job} />}
        </>
      )}

      {error && (
        <p className="small error-text" role="alert">
          {error}
        </p>
      )}

      {phase === 'review' && <AiConsole job={job} />}
      {phase === 'review' && result && checks && (
        <ImportReview
          result={result}
          draft={draft}
          checks={checks}
          onChange={setChecks}
          onFill={fill}
          onClose={closeReview}
          onRestart={restart}
        />
      )}

      {phase === 'filled' && (
        <p className="small row-gap wrap import-filled" role="status">
          <span>{filledLine}</span>
          <button
            type="button"
            className="linklike small"
            onClick={() => {
              if (result) setChecks(defaultChecks(result, draft))
              setPhase('review')
            }}
          >
            다시 보기
          </button>
          <button type="button" className="linklike small" onClick={restart}>
            다른 자료 고르기
          </button>
        </p>
      )}

      {eventId && refs.length > 0 && (
        <div className="import-refs small">
          <p>이 행사의 참고 자료 {refs.length}개</p>
          <ul>
            {refs.map((r) => (
              <li key={r.id}>
                {r.name}{' '}
                <button type="button" className="secondary small-btn" aria-label={`참고 자료 ${r.name} 빼기`} onClick={() => void removeRef(r)}>
                  빼기
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
