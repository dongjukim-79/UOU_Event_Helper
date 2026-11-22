// 예산표 문서의 [AI 항목 제안]: 제안 작업을 돌려 받은 항목을 골라 행사 기본정보 예산(event.json)에 넣는다.
// 제안은 저장되지 않는다(GET 결과만). 넣을 때는 읽은 revision으로 저장해 남의 수정과 겹치면 409로 막는다.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ApiError,
  api,
  errorMessage,
  jobStatusText,
  type BudgetItem,
  type BudgetSuggestion,
  type Event,
  type EventInput,
  type JobView,
} from '../../api'
import { ErrorBox, InfoBox } from '../../components'
import { useJob } from '../../hooks/useJob'
import { AiConsole, AiElapsed } from '../../components/AiConsole'
import { formatWon } from '../../format'

export interface BudgetSuggestProps {
  eventId: string
  /** 기본정보 예산에 넣은 뒤 부른다(예산표 문서가 '바뀜'이 되므로 다시 읽는다). */
  onInserted: () => void
}

/** 행사에서 서버가 붙이는 필드를 빼고 저장용 본문을 만든다. 모르는 필드는 그대로 넘긴다. */
function toInput(ev: Event): EventInput {
  const { id: _id, revision: _rev, created_at: _c, updated_at: _u, schema_version: _s, ...rest } = ev
  return rest
}

export default function BudgetSuggest({ eventId, onInserted }: BudgetSuggestProps) {
  const [extra, setExtra] = useState('')
  const [jobId, setJobId] = useState<string | null>(null)
  const [initial, setInitial] = useState<JobView | null>(null)
  const [result, setResult] = useState<BudgetSuggestion | null>(null)
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)

  const { job, active, cancel, cancelling, error: pollError } = useJob(jobId, initial, {
    onFinish: (v) => {
      if (v.state !== 'done') return
      api
        .getBudgetSuggestion(eventId, v.id)
        .then((r) => {
          setResult(r)
          setPicked(new Set(r.items.map((_, i) => i)))
        })
        .catch((e) => setErr(errorMessage(e)))
    },
  })

  const submit = async () => {
    setBusy(true)
    setErr(null)
    setDone(null)
    setResult(null)
    try {
      const v = await api.suggestBudget(eventId, { extra_instruction: extra })
      setInitial(v)
      setJobId(v.id)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const insert = async () => {
    if (!result) return
    const items: BudgetItem[] = result.items.filter((_, i) => picked.has(i))
    if (items.length === 0) return
    setBusy(true)
    setErr(null)
    try {
      const detail = await api.getEvent(eventId)
      const ev = detail.event
      const data = toInput(ev)
      data.budget = { ...ev.budget, items: [...ev.budget.items, ...items] }
      await api.updateEvent(eventId, data, ev.revision)
      setDone(`${items.length}개 항목을 기본정보 예산에 넣었습니다. 예산표를 다시 생성하면 반영됩니다.`)
      setResult(null)
      onInserted()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setErr('그 사이 기본정보가 바뀌었습니다. 다시 눌러 최신 기본정보에 넣으세요.')
      else setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const total = result ? result.items.reduce((s, it, i) => (picked.has(i) ? s + it.unit_price * it.quantity : s), 0) : 0

  return (
    <section className="card" aria-labelledby="bs-h">
      <h2 id="bs-h">AI 항목 제안</h2>
      <p className="small muted">
        행사 내용으로 예산 항목을 제안받아 골라 넣습니다. 넣은 항목은{' '}
        <Link to={`/events/${encodeURIComponent(eventId)}/edit`}>기본정보 수정</Link>에서 비목·산출근거를 고칠 수 있습니다.
      </p>
        <div className="row-gap wrap">
          <label htmlFor="bs-extra" className="doc-grow">
            추가 지침 (선택)
            <input id="bs-extra" value={extra} onChange={(e) => setExtra(e.target.value)} placeholder="예: 다과는 1인 5천 원 이하" />
          </label>
          <button type="button" disabled={busy || active} onClick={() => void submit()}>
            항목 제안받기
          </button>
        </div>
      {job && active && (
        <div className="doc-progress" role="status">
          <span className="doc-spinner" aria-hidden="true" />
          <span>
            {jobStatusText(job)}
            <AiElapsed job={job} />
          </span>
          <button type="button" className="secondary small-btn" disabled={cancelling} onClick={() => void cancel()}>
            {cancelling ? '취소하는 중…' : '취소'}
          </button>
          <AiConsole job={job} />
        </div>
      )}
      {job && !active && job.state !== 'done' && <p className="small error-text">{jobStatusText(job)}</p>}
      {job && !active && <AiConsole job={job} />}
      {pollError && <ErrorBox message={pollError} />}
      {err && <ErrorBox message={err} />}
      {done && <InfoBox>{done}</InfoBox>}
      {result && (
        <>
          {result.rationale && <p className="small memo">{result.rationale}</p>}
          {result.items.length === 0 ? (
            <p className="muted">제안할 항목이 없습니다.</p>
          ) : (
            <div className="table-wrap">
              <table className="stack">
                <thead>
                  <tr>
                    <th>
                      <span className="sr-only">고르기</span>
                    </th>
                    <th>항목</th>
                    <th>비목</th>
                    <th className="num">단가</th>
                    <th className="num">수량</th>
                    <th className="num">금액</th>
                    <th>산출근거·비고</th>
                  </tr>
                </thead>
                <tbody>
                  {result.items.map((it, i) => (
                    <tr key={i}>
                      <td data-label="넣기">
                        <input
                          type="checkbox"
                          aria-label={`${it.name} 넣기`}
                          checked={picked.has(i)}
                          onChange={() =>
                            setPicked((s) => {
                              const n = new Set(s)
                              if (n.has(i)) n.delete(i)
                              else n.add(i)
                              return n
                            })
                          }
                        />
                      </td>
                      <td data-label="항목">{it.name}</td>
                      <td data-label="비목">{it.category || '—'}</td>
                      <td data-label="단가" className="num">
                        {formatWon(it.unit_price)}
                      </td>
                      <td data-label="수량" className="num">
                        {it.quantity}
                        {it.unit}
                      </td>
                      <td data-label="금액" className="num">
                        {formatWon(it.unit_price * it.quantity)}
                      </td>
                      <td data-label="근거·비고" className="small">
                        {[it.basis, it.note].filter(Boolean).join(' · ') || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="row-gap wrap">
            <button type="button" disabled={busy || picked.size === 0} onClick={() => void insert()}>
              고른 {picked.size}개 기본정보 예산에 넣기
            </button>
            <span className="small muted">합계 {formatWon(total)}</span>
          </div>
        </>
      )}
    </section>
  )
}
