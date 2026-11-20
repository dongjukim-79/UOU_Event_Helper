// 만족도 파일 가져오기(stage5-design 3-3, 결정 34): 종이 설문을 입력한 파일이나 다른 폼 서비스 응답(CSV·XLSX)을
// 같은 집계로 받는다. 올리기 → 열 대응(문항 id·소속 구분·응답 시각·쓰지 않음) → 미리보기 → [가져오기 확정].
// 원본 사본은 행사 폴더 밖 staging(24시간)이고, 확정·취소하면 지운다. 열 견본 값은 화면 상태에만 둔다.
import { useState } from 'react'
import { api, errorMessage, type SurveyImportPreview, type SurveyQuestion, type SurveySummary } from '../../api'
import { Badge } from '../../components'
import { FindingList } from './common'
import { mappingOptions } from './logicB'

export default function SurveyImport({
  eventId,
  questions,
  onCommitted,
}: {
  eventId: string
  questions: SurveyQuestion[]
  onCommitted: (s: SurveySummary) => void
}) {
  const [pv, setPv] = useState<SurveyImportPreview | null>(null)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<number | null>(null)
  const opts = mappingOptions(questions)

  const take = (p: SurveyImportPreview) => {
    setPv(p)
    setMapping(p.mapping)
  }
  const run = async (name: string, fn: () => Promise<void>) => {
    setBusy(name)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }
  const upload = (f: File | null) => {
    if (!f) return
    setDone(null)
    void run('upload', async () => take(await api.uploadSurveyFile(eventId, f, f.name)))
  }
  const preview = (body: { sheet?: string | null; header_row?: number | null } = {}) =>
    pv && void run('preview', async () => take(await api.previewSurveyImport(eventId, pv.import_id, { mapping, sheet: pv.sheet, header_row: pv.header_row, ...body })))
  const commit = () =>
    pv &&
    void run('commit', async () => {
      const s = await api.commitSurveyImport(eventId, pv.import_id, { mapping, sheet: pv.sheet, header_row: pv.header_row })
      setDone(pv.valid)
      setPv(null)
      onCommitted(s)
    })
  const cancel = () =>
    pv &&
    void run('cancel', async () => {
      await api.cancelSurveyImport(eventId, pv.import_id)
      setPv(null)
    })

  return (
    <section className="card" aria-labelledby="s5b-sv-file-h">
      <h3 id="s5b-sv-file-h" className="s5b-h3">
        파일 가져오기(종이 설문·다른 폼 응답)
      </h3>
      {!pv ? (
        <>
          <p className="small muted">
            CSV·XLSX의 열을 문항에 맞춰 같은 집계에 더합니다. 이름·연락처 열은 &lsquo;쓰지 않음&rsquo;으로 두세요(저장하지 않습니다). 척도 값은 1~5 또는 라벨 글(예:
            &lsquo;매우 그렇다&rsquo;)을 읽습니다.
          </p>
          <label>
            파일 고르기
            <input type="file" accept=".xlsx,.csv,.tsv,.txt" disabled={busy !== null || questions.length === 0} onChange={(e) => upload(e.target.files?.[0] ?? null)} />
          </label>
          {questions.length === 0 && <p className="small warn-text">문항을 먼저 저장해야 열을 맞출 수 있습니다.</p>}
          {done !== null && (
            <p className="small">
              <Badge tone="ok">가져옴</Badge> 응답 {done}건을 집계에 더했습니다.
            </p>
          )}
        </>
      ) : (
        <>
          <div className="row-gap wrap">
            {pv.sheets.length > 1 && (
              <label>
                시트
                <select value={pv.sheet} onChange={(e) => preview({ sheet: e.target.value })}>
                  {pv.sheets.map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </label>
            )}
            <label>
              머리 행
              <input
                type="number"
                min={1}
                max={50}
                value={pv.header_row}
                onChange={(e) => {
                  const n = Math.max(1, Math.min(50, Number(e.target.value) || 1))
                  preview({ header_row: n })
                }}
              />
            </label>
          </div>
          <div className="table-wrap">
            <table className="s5b-table">
              <thead>
                <tr>
                  <th scope="col">열</th>
                  <th scope="col">머리 글</th>
                  <th scope="col">견본</th>
                  <th scope="col">대응</th>
                </tr>
              </thead>
              <tbody>
                {pv.columns.map((c) => (
                  <tr key={c.key}>
                    <td className="small">{c.key}</td>
                    <th scope="row" className="small">
                      {c.label}
                    </th>
                    <td className="small muted">{c.samples.slice(0, 3).join(' · ')}</td>
                    <td>
                      <select aria-label={`${c.label} 열 대응`} value={mapping[c.key] ?? '버림'} onChange={(e) => setMapping((m) => ({ ...m, [c.key]: e.target.value }))}>
                        {opts.map((o) => (
                          <option key={o.value} value={o.value}>
                            {o.label}
                          </option>
                        ))}
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="s3-counts small">
            <span>데이터 행 {pv.rows}</span>
            <span>가져올 응답 {pv.valid}</span>
            {pv.quarantined.length > 0 && <span className="warn-text">격리 {pv.quarantined.length}행</span>}
            {pv.dropped_answers > 0 && <span>버린 답 {pv.dropped_answers}</span>}
          </div>
          {pv.unmapped_questions.length > 0 && <p className="small muted">대응 열이 없는 문항: {pv.unmapped_questions.join(', ')}</p>}
          {pv.quarantined.length > 0 && (
            <details>
              <summary>격리한 행 {pv.quarantined.length}개</summary>
              <ul className="small">
                {pv.quarantined.slice(0, 50).map((q, i) => (
                  <li key={i}>
                    {q.row}행 {q.column}열: {q.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {pv.findings.length > 0 && <FindingList findings={pv.findings} />}
          <div className="row-gap wrap">
            <button type="button" className="secondary" disabled={busy !== null} onClick={() => preview()}>
              {busy === 'preview' ? '다시 보는 중…' : '대응대로 다시 보기'}
            </button>
            <button type="button" disabled={busy !== null || pv.valid === 0} onClick={commit}>
              {busy === 'commit' ? '가져오는 중…' : `가져오기 확정(${pv.valid}건)`}
            </button>
            <button type="button" className="secondary" disabled={busy !== null} onClick={cancel}>
              취소
            </button>
          </div>
        </>
      )}
      {error && (
        <p className="small error-text" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
