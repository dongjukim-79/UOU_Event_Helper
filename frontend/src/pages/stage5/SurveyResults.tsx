// 만족도 [결과] 탭(stage5-design 3-3 집계·주관식·출력, 질문 26·27).
// - 집계 표·막대 그래프는 코드가 그린다(SVG 요소를 React로 — HTML을 끼워 넣지 않음)
// - 100점 환산식은 사람이 고른다(기본 평균÷5×100, 다른 식 (평균−1)÷4×100). 고른 식은 summary.json에 남는다
// - 주관식 원문은 화면 상태에만 둔다(no-store). [요약 만들기]는 온프레미스 공급자만(외부면 서버가 막음), 사람이 고쳐 확정
// - 확정 때 이름·연락처가 남아 있으면 서버가 422로 막는다(summary.json은 7단계 결과보고가 읽음)
import { useCallback, useEffect, useState } from 'react'
import {
  api,
  errorMessage,
  SCORE100_FORMULA_LABELS,
  SCORE100_FORMULAS,
  SURVEY_EXPORT_FORMATS,
  surveyFileUrl,
  type FreeTextView,
  type JobView,
  type Score100Formula,
  type SurveyExportFormat,
  type SurveyExportResult,
  type SurveyInputs,
  type SurveyQuestion,
  type SurveySummary,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { AttendeeJobLine, FindingList, formatStamp, type AttendeeJobState } from './common'
import { FetchButton } from './commonB'
import { barSegments, fmt2, fmtRate, freqPercents, score100, SURVEY_LABEL_SETS } from './logicB'

const EXPORT_LABELS: Record<SurveyExportFormat, string> = {
  xlsx: 'XLSX(문항별 표·빈도표)',
  md: 'Markdown 표(결과보고 붙여넣기)',
  svg: '그래프 SVG',
  png: '그래프 PNG',
  raw: '주관식 원문 시트(개인정보 포함 가능)',
}

export default function SurveyResults({
  eventId,
  inputs,
  refreshKey,
  job,
  jobIsSummary = false,
  onStartJob,
}: {
  eventId: string
  inputs: SurveyInputs | null
  /** 가져오기·요약 작업이 끝날 때마다 바뀐다 — 집계·원문을 다시 읽는다. */
  refreshKey: number
  job: AttendeeJobState
  /** 지금 따라가는 작업이 요약 작업인가(가져오기 작업 줄은 [접수] 탭에만). */
  jobIsSummary?: boolean
  onStartJob: (j: JobView, kind: 'summarize') => void
}) {
  const [summary, setSummary] = useState<SurveySummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    setError(null)
    try {
      setSummary(await api.getSurveySummary(eventId))
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [eventId])
  useEffect(() => {
    void load()
  }, [load, refreshKey])

  const refresh = async (formula?: Score100Formula) => {
    setBusy(formula ? 'formula' : 'refresh')
    setError(null)
    try {
      setSummary(await api.refreshSurveySummary(eventId, formula ? { score100_formula: formula } : {}))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  const questions = inputs?.questions ?? []
  const byId = new Map(questions.map((q) => [q.id, q]))

  return (
    <div className="s5b-results">
      {error && (
        <p className="small error-text" role="alert">
          {error}
        </p>
      )}
      {!summary ? (
        !error && <p className="small muted">집계를 불러오는 중…</p>
      ) : (
        <>
          <section className="card" aria-labelledby="s5b-sv-head-h">
            <div className="row-gap wrap">
              <h3 id="s5b-sv-head-h" className="s5b-h3">
                집계
              </h3>
              <span className="small muted">{formatStamp(summary.computed_at)} 기준</span>
              <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => void refresh()}>
                {busy === 'refresh' ? '집계하는 중…' : '다시 집계'}
              </button>
            </div>
            <dl className="s5b-stats">
              <div>
                <dt>응답 수</dt>
                <dd>{summary.responses}건</dd>
              </div>
              <div>
                <dt>실제 참석(출석 반영)</dt>
                <dd>{summary.attendees === null ? <span className="muted">출석 반영 전</span> : `${summary.attendees}명`}</dd>
              </div>
              <div>
                <dt>응답률</dt>
                <dd>{fmtRate(summary.response_rate)}</dd>
              </div>
              <div>
                <dt>전체 평균(5점 만점)</dt>
                <dd>{fmt2(summary.mean5)}</dd>
              </div>
              <div>
                <dt>100점 환산</dt>
                <dd>{summary.score100 === null ? '—' : `${summary.score100}점`}</dd>
              </div>
              {inputs?.target_score != null && (
                <div>
                  <dt>목표 {inputs.target_score}점</dt>
                  <dd>
                    {summary.target_met === null ? '—' : summary.target_met ? <Badge tone="ok">달성</Badge> : <Badge tone="warn">미달</Badge>}
                  </dd>
                </div>
              )}
            </dl>
            <fieldset>
              <legend>100점 환산식</legend>
              {SCORE100_FORMULAS.map((f) => (
                <label key={f} className="check">
                  <input
                    type="radio"
                    name="s5b-formula"
                    checked={summary.score100_formula === f}
                    disabled={busy !== null}
                    onChange={() => void refresh(f)}
                  />
                  {SCORE100_FORMULA_LABELS[f]}
                  {summary.mean5 !== null && <span className="muted small"> → {score100(summary.mean5, f)}점</span>}
                </label>
              ))}
              <p className="small muted">
                학교 양식에 환산식이 적혀 있지 않습니다. 두 식은 4.5점에서 90점과 87.5점으로 갈립니다 — 결과보고서에 쓴 식을 함께 적으세요.
              </p>
            </fieldset>
            {summary.findings.length > 0 && <FindingList findings={summary.findings} />}
          </section>

          {summary.responses === 0 ? (
            <InfoBox>아직 응답이 없습니다. [접수] 탭에서 [응답 가져오기]나 파일 가져오기를 하세요.</InfoBox>
          ) : (
            <>
              <SurveyChart summary={summary} byId={byId} labelSet={inputs?.label_set ?? 'agree'} />
              <QuestionTable summary={summary} byId={byId} />
              <GroupTable summary={summary} />
            </>
          )}
        </>
      )}
      <FreeTextPanel eventId={eventId} refreshKey={refreshKey} job={job} showJob={jobIsSummary} onStartJob={onStartJob} onConfirmed={setSummary} />
      <ExportPanel eventId={eventId} disabled={!summary} />
    </div>
  )
}

// ---- 그래프 ---------------------------------------------------------------------------------

const CHART_W = 640
const LABEL_W = 220
const BAR_W = CHART_W - LABEL_W - 60
const ROW_H = 30

function SurveyChart({
  summary,
  byId,
  labelSet,
}: {
  summary: SurveySummary
  byId: Map<string, SurveyQuestion>
  labelSet: 'agree' | 'satisfy'
}) {
  const rows = summary.questions.filter((st) => byId.get(st.id)?.kind === 'scale5' && st.n > 0)
  if (!rows.length) return null
  const labels = SURVEY_LABEL_SETS[labelSet]
  const h = 16 + rows.length * ROW_H + 8
  return (
    <section className="card" aria-labelledby="s5b-sv-chart-h">
      <h3 id="s5b-sv-chart-h" className="s5b-h3">
        문항별 응답 분포
      </h3>
      <ul className="s5b-legend" aria-label="범례">
        {labels.map((l, k) => (
          <li key={l}>
            <span className={`s5b-swatch s5b-v${k + 1}`} aria-hidden="true" /> {k + 1} {l}
          </li>
        ))}
      </ul>
      <div className="s5b-chart-wrap">
        <svg className="s5b-chart" viewBox={`0 0 ${CHART_W} ${h}`} width="100%" role="img" aria-label="문항별 5단계 응답 분포 막대 그래프">
          {rows.map((st, i) => {
            const q = byId.get(st.id)!
            const y = 8 + i * ROW_H
            const text = q.label.length > 18 ? `${q.label.slice(0, 18)}…` : q.label
            return (
              <g key={st.id}>
                <title>{`${st.id} ${q.label}: 평균 ${fmt2(st.mean)}, ${st.n}명`}</title>
                <text x={LABEL_W - 8} y={y + 18} textAnchor="end" className="s5b-chart-label">
                  {st.id} {text}
                </text>
                {barSegments(st.freq, BAR_W).map((s) => (
                  <rect key={s.value} x={LABEL_W + s.x} y={y + 4} width={Math.max(0, s.w)} height={ROW_H - 10} className={`s5b-v${s.value}`}>
                    <title>{`${s.value} ${labels[s.value - 1]}: ${s.count}명`}</title>
                  </rect>
                ))}
                <text x={LABEL_W + BAR_W + 8} y={y + 18} className="s5b-chart-label">
                  {fmt2(st.mean)}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
    </section>
  )
}

// ---- 표 ------------------------------------------------------------------------------------

function QuestionTable({ summary, byId }: { summary: SurveySummary; byId: Map<string, SurveyQuestion> }) {
  const scale = summary.questions.filter((st) => byId.get(st.id)?.kind === 'scale5')
  const others = summary.questions.filter((st) => byId.get(st.id) && byId.get(st.id)!.kind !== 'scale5')
  return (
    <section className="card" aria-labelledby="s5b-sv-table-h">
      <h3 id="s5b-sv-table-h" className="s5b-h3">
        문항별 표
      </h3>
      <div className="table-wrap">
        <table className="s5b-table">
          <thead>
            <tr>
              <th scope="col">문항</th>
              <th scope="col" className="num">
                n
              </th>
              <th scope="col" className="num">
                평균
              </th>
              <th scope="col" className="num">
                표준편차
              </th>
              {[1, 2, 3, 4, 5].map((v) => (
                <th key={v} scope="col" className="num">
                  {v}
                </th>
              ))}
              <th scope="col" className="num">
                이유 글
              </th>
            </tr>
          </thead>
          <tbody>
            {scale.map((st) => {
              const pct = freqPercents(st.freq)
              return (
                <tr key={st.id}>
                  <th scope="row" className="small">
                    {st.id} {byId.get(st.id)?.label}
                  </th>
                  <td className="num">{st.n}</td>
                  <td className="num">{fmt2(st.mean)}</td>
                  <td className="num">{fmt2(st.sd)}</td>
                  {[0, 1, 2, 3, 4].map((k) => (
                    <td key={k} className="num small">
                      {st.freq[k] ?? 0}
                      <span className="muted s5b-pct">{pct[k]}%</span>
                    </td>
                  ))}
                  <td className="num">{st.text_count || ''}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {others.length > 0 && (
        <ul className="plain-list small">
          {others.map((st) => {
            const q = byId.get(st.id)!
            return (
              <li key={st.id}>
                <strong>
                  {st.id} {q.label}
                </strong>{' '}
                {q.kind === 'choice' ? (
                  <span>
                    {q.options.map((o, k) => `${o} ${st.freq[k] ?? 0}`).join(' · ')} <span className="muted">(응답 {st.n})</span>
                  </span>
                ) : (
                  <span className="muted">주관식 {st.text_count}건 — 아래 원문 목록</span>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function GroupTable({ summary }: { summary: SurveySummary }) {
  const entries = Object.entries(summary.by_group)
  if (!entries.length) return null
  return (
    <section className="card" aria-labelledby="s5b-sv-group-h">
      <h3 id="s5b-sv-group-h" className="s5b-h3">
        소속 구분별
      </h3>
      <div className="table-wrap">
        <table className="s5b-table">
          <thead>
            <tr>
              <th scope="col">구분</th>
              <th scope="col" className="num">
                응답 수
              </th>
              <th scope="col" className="num">
                평균
              </th>
            </tr>
          </thead>
          <tbody>
            {entries.map(([k, g]) => (
              <tr key={k}>
                <th scope="row">{k}</th>
                <td className="num">{g.n}</td>
                <td className="num">{g.mean === null ? <span className="muted small">3명 미만 — 내지 않음</span> : fmt2(g.mean)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="small muted">응답 3명 미만인 구분은 평균을 내지 않고 &lsquo;3명 미만 구분&rsquo;으로 합칩니다(합쳐도 3명 미만이면 뺌). 작은 구분의 평균은 그 사람의 응답 자체라서입니다.</p>
    </section>
  )
}

// ---- 주관식 ----------------------------------------------------------------------------------

function FreeTextPanel({
  eventId,
  refreshKey,
  job,
  showJob,
  onStartJob,
  onConfirmed,
}: {
  eventId: string
  refreshKey: number
  job: AttendeeJobState
  showJob: boolean
  onStartJob: (j: JobView, kind: 'summarize') => void
  onConfirmed: (s: SurveySummary) => void
}) {
  const [view, setView] = useState<FreeTextView | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [done, setDone] = useState(false)

  const load = useCallback(async () => {
    setError(null)
    try {
      const v = await api.getSurveyFreeText(eventId)
      setView(v)
      // 고치던 글이 없을 때만 초안·확정본을 넣는다
      setText((t) => (t.trim() ? t : v.draft || v.confirmed))
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [eventId])
  useEffect(() => {
    void load()
  }, [load, refreshKey])

  const summarize = async () => {
    setBusy('summarize')
    setError(null)
    try {
      onStartJob(await api.startSurveySummarize(eventId), 'summarize')
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }
  const confirm = async () => {
    setBusy('confirm')
    setError(null)
    setDone(false)
    try {
      const s = await api.saveSurveyFreeText(eventId, text)
      onConfirmed(s)
      setDone(true)
      void load()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  const total = view?.blocks.reduce((n, b) => n + b.items.length, 0) ?? 0
  const contact = view?.blocks.reduce((n, b) => n + b.items.filter((x) => x.contact_shape).length, 0) ?? 0
  const running = !!job.job && job.active
  return (
    <section className="card" aria-labelledby="s5b-sv-free-h">
      <h3 id="s5b-sv-free-h" className="s5b-h3">
        주관식
      </h3>
      {error && (
        <p className="small error-text" role="alert">
          {error}
        </p>
      )}
      {!view ? (
        !error && <p className="small muted">불러오는 중…</p>
      ) : total === 0 ? (
        <p className="small muted">주관식 응답이 없습니다.</p>
      ) : (
        <>
          <p className="small muted">
            원문 {total}건. 이 화면에만 보이고 저장되는 집계(summary.json)에는 들어가지 않습니다.
            {contact > 0 && (
              <>
                {' '}
                <Badge tone="warn">전화·이메일 형태 {contact}건</Badge> 요약 전에 가립니다.
              </>
            )}
          </p>
          {view.blocks.map((b) => (
            <details key={b.id} open={view.blocks.length <= 3}>
              <summary>
                {b.label} <span className="muted small">({b.items.length}건)</span>
              </summary>
              <ul className="s5b-free">
                {b.items.map((it, i) => (
                  <li key={i}>
                    <span className="s5b-free-text">{it.text}</span>{' '}
                    {it.group && <span className="muted small">· {it.group}</span>}
                    {it.contact_shape && <Badge tone="warn">연락처 형태</Badge>}
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </>
      )}

      <h4 className="s5b-h4">요약(좋았던 점 / 개선할 점)</h4>
      <p className="small muted">
        [요약 만들기]는 원문의 이름·전화·이메일을 가린 뒤 <strong>학내(온프레미스) AI</strong>로만 보냅니다. 외부 AI만 있으면 만들지 않습니다. 결과는
        초안이고 사람이 고쳐 [요약 확정]을 눌러야 결과보고에 들어갑니다.
      </p>
      <div className="row-gap wrap">
        <button type="button" className="secondary" disabled={busy !== null || running || total === 0} onClick={() => void summarize()}>
          {busy === 'summarize' ? '시작하는 중…' : '요약 만들기'}
        </button>
        {view?.draft_at && <span className="small muted">초안 {formatStamp(view.draft_at)}</span>}
        {view && Object.keys(view.masked_counts).length > 0 && (
          <span className="small muted">
            가린 것: {Object.entries(view.masked_counts).map(([k, n]) => `${k} ${n}`).join(' · ')}
          </span>
        )}
      </div>
      {showJob && <AttendeeJobLine state={job} />}
      <label>
        <span className="sr-only">요약 글</span>
        <textarea rows={7} maxLength={1500} value={text} onChange={(e) => setText(e.target.value)} placeholder="좋았던 점:&#10;- …&#10;개선할 점:&#10;- …" />
      </label>
      <div className="row-gap wrap">
        <button type="button" disabled={busy !== null || !text.trim()} onClick={() => void confirm()}>
          {busy === 'confirm' ? '확정하는 중…' : '요약 확정'}
        </button>
        {view?.confirmed && text === view.confirmed && <Badge tone="ok">확정본과 같음</Badge>}
        {done && <Badge tone="ok">확정함</Badge>}
        <span className="small muted">확정할 때 명단 이름·전화·이메일 형태가 남아 있으면 저장하지 않습니다.</span>
      </div>
    </section>
  )
}

// ---- 출력 -----------------------------------------------------------------------------------

function ExportPanel({ eventId, disabled }: { eventId: string; disabled: boolean }) {
  const [formats, setFormats] = useState<SurveyExportFormat[]>(['xlsx', 'md', 'svg'])
  const [result, setResult] = useState<SurveyExportResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      setResult(await api.exportSurvey(eventId, { formats }))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const pngs = result?.files.filter((f) => f.toLowerCase().endsWith('.png')) ?? []
  return (
    <section className="card" aria-labelledby="s5b-sv-export-h">
      <h3 id="s5b-sv-export-h" className="s5b-h3">
        출력
      </h3>
      <div className="s5b-bank">
        {SURVEY_EXPORT_FORMATS.map((f) => (
          <label key={f} className="check">
            <input
              type="checkbox"
              checked={formats.includes(f)}
              onChange={(e) => setFormats((l) => (e.target.checked ? [...l, f] : l.filter((x) => x !== f)))}
            />
            {EXPORT_LABELS[f]}
          </label>
        ))}
      </div>
      <button type="button" disabled={disabled || busy || formats.length === 0} onClick={() => void run()}>
        {busy ? '만드는 중…' : '내보내기'}
      </button>
      {error && <p className="small error-text">{error}</p>}
      {result && (
        <>
          <ul className="plain-list">
            {result.files.map((f) => (
              <li key={f} className="row-gap wrap">
                <span className="small">{f.split('/').pop()}</span>
                <FetchButton url={surveyFileUrl(eventId, f)} name={f.split('/').pop() ?? f} label="내려받기" />
              </li>
            ))}
            {result.private_files.map((f) => (
              <li key={f} className="row-gap wrap">
                <Badge tone="warn">개인정보 포함 가능</Badge>
                <span className="small">행사 폴더 {f}</span>
              </li>
            ))}
          </ul>
          {result.private_files.length > 0 && (
            <p className="small warn-text">
              주관식 원문 시트는 화면으로 내려받지 않고 행사 폴더의 private/ 아래에만 둡니다. 결과보고에 그대로 붙이지 마세요.
            </p>
          )}
          {pngs.map((f) => (
            <img key={f} className="s5b-png" src={surveyFileUrl(eventId, f, true)} alt="문항별 응답 분포 그래프(PNG)" />
          ))}
          {result.findings.length > 0 && <FindingList findings={result.findings} />}
        </>
      )}
    </section>
  )
}
