// '자료에서 가져오기' 확인 판(docs/event-import-design.md 1-3). 칸마다 가져온 값·출처·체크, 프로그램·예산 표 행 체크,
// 정해야 할 것, 참고 자료로 남기기, 읽은 글 보기. 반영 규칙은 importLogic이 정하고 여기서는 그리기만 한다.
import { useState } from 'react'
import { api, copyText, errorMessage, type ImportResult, type ImportSource, type ImportValue } from '../../api'
import { Badge } from '../../components'
import { formatDateKo, formatWon } from '../../format'
import { josa } from '../../josa'
import type { Draft } from './draftTypes'
import {
  FIELD_INFO,
  FIELD_ORDER,
  SOURCE_FIELD,
  currentText,
  draftValueOf,
  sourceCounts,
  sourceName,
  willOverwrite,
  type ImportChecks,
  type RowMode,
} from './importLogic'

export interface ImportReviewProps {
  result: ImportResult
  draft: Draft
  checks: ImportChecks
  onChange: (c: ImportChecks) => void
  onFill: () => void
  onClose: () => void
  onRestart: () => void
}

const STATUS_LABEL: Record<ImportSource['status'], string> = {
  read: '읽음',
  partial: '일부만 읽음',
  skipped: '건너뜀',
  failed: '읽지 못함',
}

const DOC_LABEL: Record<string, string> = {
  plan: '계획서',
  budget: '예산',
  coop_letter: '협조 공문',
  venue: '장소 신청',
  scenario: '시나리오',
  press: '보도자료',
  notice: '안내문',
  report: '결과 보고',
  other: '그 밖 문서',
}

/** 가져온 값 보이기: 날짜는 한국식, 참거짓은 예/아니요, 목록은 쉼표. */
function valueText(v: ImportValue): string {
  const x = draftValueOf(v)
  if (v.field === 'date' || v.field === 'end_date') return formatDateKo(String(x))
  if (v.field === 'audience.capacity') return x ? `${x}명` : ''
  if (typeof x === 'boolean') return x ? '예' : '아니요'
  if (Array.isArray(x)) return x.join(', ')
  return x
}

function short(s: string, n = 60): string {
  const t = s.replace(/\s+/g, ' ').trim()
  return t.length > n ? `${t.slice(0, n)}…` : t
}

function Origin({ result, sourceId, evidence, method }: { result: ImportResult; sourceId: string | null; evidence: string; method: string }) {
  const name = sourceName(result, sourceId)
  if (!name && method !== 'prior') return null
  return (
    <span className="small muted import-origin" title={evidence || undefined}>
      출처: {method === 'prior' && !name ? '지난 행사' : name}
      {evidence ? ` "${short(evidence, 40)}"` : ''}
    </span>
  )
}

export function ImportReview({ result, draft, checks, onChange, onFill, onClose, onRestart }: ImportReviewProps) {
  const [showText, setShowText] = useState(false)
  const set = (patch: Partial<ImportChecks>) => onChange({ ...checks, ...patch })
  const setField = (f: keyof ImportChecks['fields'], on: boolean) => set({ fields: { ...checks.fields, [f]: on } })
  const counts = sourceCounts(result.sources)
  const values = [...result.values].sort((a, b) => FIELD_ORDER.indexOf(a.field) - FIELD_ORDER.indexOf(b.field))
  const reusable = result.sources.filter((s) => s.reusable || s.kind === 'image')
  const prior = result.prior
  const allProgram = checks.program.length > 0 && checks.program.every(Boolean)
  const allBudget = checks.budget.length > 0 && checks.budget.every(Boolean)
  const budgetTotal = result.budget.reduce((s, b, i) => s + (checks.budget[i] ? b.unit_price * b.quantity : 0), 0)
  const nothing = values.length === 0 && result.program.length === 0 && result.budget.length === 0 && !result.budget_source

  const modeRadio = (name: string, mode: RowMode, onMode: (m: RowMode) => void, hasRows: boolean) =>
    hasRows ? (
      <span className="import-mode" role="radiogroup" aria-label={`${name} 넣는 방법`}>
        <label className="check check-inline">
          <input type="radio" name={`${name}-mode`} checked={mode === 'append'} onChange={() => onMode('append')} />
          뒤에 붙이기
        </label>
        <label className="check check-inline">
          <input type="radio" name={`${name}-mode`} checked={mode === 'replace'} onChange={() => onMode('replace')} />
          바꾸기
        </label>
      </span>
    ) : null

  const hasText = result.sources.some((s) => (s.status === 'read' || s.status === 'partial') && s.kind !== 'image' && s.chars > 0)
  return (
    <div className="import-review">
      <div className="row-gap wrap import-review-head">
        <h3>가져온 내용을 확인하세요</h3>
        <button type="button" className="secondary small-btn" onClick={onRestart}>
          다시 고르기
        </button>
      </div>
      <p className="small">
        읽은 파일 {counts.read}개{counts.failed > 0 ? ` · 못 읽은 파일 ${counts.failed}개` : ''}{' '}
        {hasText && (
          <button type="button" className="linklike small" aria-expanded={showText} onClick={() => setShowText((x) => !x)}>
            {showText ? '읽은 글 닫기' : '읽은 글 보기'}
          </button>
        )}
      </p>
      {showText && <SourceList result={result} />}

      {result.ai_error && (
        <div className="notice import-caution" role="status">
          <strong>{result.ai_error}</strong>
          <p className="small">
            표에서 읽은 예산과 지난 행사 정보는 그대로 아래에 있습니다.
            {hasText ? " 나머지는 '읽은 글 보기'에서 옮겨 적을 수 있습니다." : ' 나머지는 직접 적어 주세요.'}
          </p>
        </div>
      )}
      {result.warnings.length > 0 && (
        <ul className="small import-warnings">
          {result.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {prior && (
        <p className="small">
          지난 행사 &lsquo;{prior.title}&rsquo;에서 가져왔습니다
          {prior.old_date_text ? ` (그때 날짜 ${prior.old_date_text} — 날짜는 가져오지 않습니다)` : ''}.
          {prior.dropped_count > 0 && ` 명단·영수증 같은 파일 ${prior.dropped_count}개는 가져오지 않았습니다.`}
          {prior.bundle_note && ` ${prior.bundle_note}`}
        </p>
      )}

      {result.decisions.length > 0 && (
        <div className="import-decisions">
          <h4>정해야 할 것 ({result.decisions.length})</h4>
          <ul>
            {result.decisions.map((d, i) => (
              <li key={`${d.key}-${i}`}>
                <Badge tone="warn">정할 것</Badge> <strong>{d.label}</strong> — {d.message}
                {d.hint && <span className="small muted"> {d.hint}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {nothing && !result.ai_error && <p className="small muted">자료에서 칸에 넣을 값을 찾지 못했습니다.</p>}

      {(values.length > 0 || result.budget_source) && (
        <fieldset className="import-fields">
          <legend>기본정보</legend>
          {values.map((v) => {
            const info = FIELD_INFO[v.field]
            const on = !!checks.fields[v.field]
            const over = willOverwrite(draft, v)
            const cur = currentText(draft, v.field)
            const id = `imp-${info.id}`
            return (
              <div key={v.field} className={`import-row${on ? '' : ' is-off'}`}>
                <input id={id} type="checkbox" checked={on} onChange={(e) => setField(v.field, e.target.checked)} />
                <label htmlFor={id} className="import-row-main">
                  <span className="import-label">{info.label}</span> <span className="import-value">{valueText(v) || '(빈 값)'}</span>
                  {v.confidence === 'low' && (
                    <>
                      {' '}
                      <Badge tone="warn">확인 필요</Badge>
                    </>
                  )}
                  {over && <span className="small import-over"> (지금 값: {short(cur, 30)} → 바꾸기)</span>}
                </label>
                {v.field === 'notes' && draft.notes.trim() !== '' && on && (
                  <span className="import-mode" role="radiogroup" aria-label="메모 넣는 방법">
                    <label className="check check-inline">
                      <input type="radio" name="notes-mode" checked={checks.notesMode === 'append'} onChange={() => set({ notesMode: 'append' })} />
                      지금 메모 뒤에 덧붙이기
                    </label>
                    <label className="check check-inline">
                      <input type="radio" name="notes-mode" checked={checks.notesMode === 'replace'} onChange={() => set({ notesMode: 'replace' })} />
                      바꾸기
                    </label>
                  </span>
                )}
                <Origin result={result} sourceId={v.source_id} evidence={v.evidence} method={v.method} />
              </div>
            )
          })}
          {result.budget_source && (
            <div className={`import-row${checks.budgetSource ? '' : ' is-off'}`}>
              <input id="imp-f-source" type="checkbox" checked={checks.budgetSource} onChange={(e) => set({ budgetSource: e.target.checked })} />
              <label htmlFor="imp-f-source" className="import-row-main">
                <span className="import-label">{SOURCE_FIELD.label}</span> <span className="import-value">{result.budget_source.value}</span>
                {result.budget_source.confidence === 'low' && (
                  <>
                    {' '}
                    <Badge tone="warn">확인 필요</Badge>
                  </>
                )}
                {draft.budgetSource.trim() && draft.budgetSource.trim() !== result.budget_source.value.trim() && (
                  <span className="small import-over"> (지금 값: {short(draft.budgetSource, 30)} → 바꾸기)</span>
                )}
              </label>
              <Origin result={result} sourceId={result.budget_source.source_id} evidence={result.budget_source.evidence} method={result.budget_source.method} />
            </div>
          )}
        </fieldset>
      )}

      {result.program.length > 0 && (
        <fieldset className="import-table">
          <legend>
            프로그램 ({result.program.length}행)
          </legend>
          <div className="row-gap wrap">
            <label className="check check-inline">
              <input type="checkbox" checked={allProgram} onChange={(e) => set({ program: checks.program.map(() => e.target.checked) })} />
              모두
            </label>
            {modeRadio('프로그램', checks.programMode, (m) => set({ programMode: m }), draft.program.length > 0)}
          </div>
          <div className="table-wrap">
            <table className="import-rows">
              <caption className="sr-only">가져온 프로그램</caption>
              <thead>
                <tr>
                  <th scope="col">
                    <span className="sr-only">넣기</span>
                  </th>
                  <th scope="col">시각</th>
                  <th scope="col">내용</th>
                  <th scope="col">담당</th>
                  <th scope="col">출처</th>
                </tr>
              </thead>
              <tbody>
                {result.program.map((p, i) => (
                  <tr key={i} className={checks.program[i] ? '' : 'is-off'}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`프로그램 ${i + 1}행(${p.title}) 넣기`}
                        checked={!!checks.program[i]}
                        onChange={(e) => set({ program: checks.program.map((x, j) => (j === i ? e.target.checked : x)) })}
                      />
                    </td>
                    <td className="nowrap">
                      {p.start || <span className="error-text">시각 확인</span>}
                      {p.end ? `–${p.end}` : ''}
                    </td>
                    <td>
                      {p.section && <span className="small muted">[{p.section}] </span>}
                      {p.title}
                      {p.topic && <span className="small muted"> · {p.topic}</span>}
                      {p.confidence === 'low' && (
                        <>
                          {' '}
                          <Badge tone="warn">확인 필요</Badge>
                        </>
                      )}
                    </td>
                    <td>
                      {p.owner}
                      {p.affiliation && <span className="small muted"> ({p.affiliation})</span>}
                    </td>
                    <td className="small muted" title={p.evidence || undefined}>
                      {sourceName(result, p.source_id) || (p.method === 'prior' ? '지난 행사' : '')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </fieldset>
      )}

      {result.budget.length > 0 && (
        <fieldset className="import-table">
          <legend>예산 ({result.budget.length}행)</legend>
          <div className="row-gap wrap">
            <label className="check check-inline">
              <input type="checkbox" checked={allBudget} onChange={(e) => set({ budget: checks.budget.map(() => e.target.checked) })} />
              모두
            </label>
            {modeRadio('예산', checks.budgetMode, (m) => set({ budgetMode: m }), draft.budget.length > 0)}
          </div>
          <div className="table-wrap">
            <table className="import-rows">
              <caption className="sr-only">가져온 예산</caption>
              <thead>
                <tr>
                  <th scope="col">
                    <span className="sr-only">넣기</span>
                  </th>
                  <th scope="col">항목</th>
                  <th scope="col" className="num">
                    계산
                  </th>
                  <th scope="col">출처</th>
                </tr>
              </thead>
              <tbody>
                {result.budget.map((b, i) => (
                  <tr key={i} className={checks.budget[i] ? '' : 'is-off'}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`예산 ${i + 1}행(${b.name}) 넣기`}
                        checked={!!checks.budget[i]}
                        onChange={(e) => set({ budget: checks.budget.map((x, j) => (j === i ? e.target.checked : x)) })}
                      />
                    </td>
                    <td>
                      {b.category && <span className="small muted">[{b.category}] </span>}
                      {b.name}
                      {b.basis && <span className="small muted"> · {b.basis}</span>}
                      {b.confidence === 'low' && (
                        <>
                          {' '}
                          <Badge tone="warn">확인 필요</Badge>
                        </>
                      )}
                      {b.warnings.map((w) => (
                        <span key={w} className="small warn-text import-row-warn">
                          {w}
                        </span>
                      ))}
                    </td>
                    <td className="num nowrap">
                      {formatWon(b.unit_price)} × {b.quantity}
                      {b.unit} = {formatWon(b.unit_price * b.quantity)}
                    </td>
                    <td className="small muted" title={b.evidence || undefined}>
                      {sourceName(result, b.source_id) || (b.method === 'prior' ? '지난 행사' : '')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="small">
            고른 행 합계 {formatWon(budgetTotal)}
            {result.budget_check && (
              <span className={result.budget_check.ok ? 'muted' : 'warn-text'}>
                {' '}
                ·{' '}
                {result.budget_check.message ||
                  (result.budget_check.ok ? '자료 합계와 같습니다' : '자료 합계와 다릅니다')}
              </span>
            )}
          </p>
        </fieldset>
      )}

      {prior && (prior.schedule_memos.length > 0 || prior.inputs_modules.length > 0) && (
        <fieldset className="import-extras">
          <legend>지난 행사에서 더 가져오기</legend>
          {prior.schedule_memos.length > 0 && (
            <>
              <label className="check">
                <input type="checkbox" checked={checks.scheduleMemos} onChange={(e) => set({ scheduleMemos: e.target.checked, scheduleOffsets: e.target.checked && checks.scheduleOffsets })} />
                업무 메모 {prior.schedule_memos.length}개 (메모가 빈 업무에만 넣습니다)
              </label>
              <label className={`check import-sub${checks.scheduleMemos ? '' : ' muted'}`}>
                <input type="checkbox" checked={checks.scheduleOffsets} disabled={!checks.scheduleMemos} onChange={(e) => set({ scheduleOffsets: e.target.checked })} />
                업무 날짜 간격도 그대로 (새 행사 날짜에 맞춰 옮깁니다)
              </label>
            </>
          )}
          {prior.inputs_modules.length > 0 && (
            <label className="check">
              <input type="checkbox" checked={checks.inputsModules} onChange={(e) => set({ inputsModules: e.target.checked })} />
              문서별로 적어 둔 입력 {prior.inputs_modules.length}개 (첨부·요청 사항 등, 날짜·이름은 빼고)
            </label>
          )}
        </fieldset>
      )}

      {reusable.length > 0 && (
        <fieldset className="import-extras">
          <legend>참고 자료로 남기기</legend>
          <p className="small muted">남긴 자료는 이 행사의 문서를 만들 때 AI가 문장 구성·표현만 참고합니다. 원래 파일은 저장하지 않습니다.</p>
          {reusable.map((s) => {
            const img = s.kind === 'image' || !s.reusable
            return (
              <label key={s.id} className={`check${img ? ' muted' : ''}`}>
                <input
                  type="checkbox"
                  checked={!img && !!checks.references[s.id]}
                  disabled={img}
                  onChange={(e) => set({ references: { ...checks.references, [s.id]: e.target.checked } })}
                />
                {s.name}
                {s.doc_guess && !img && <span className="small muted"> — {DOC_LABEL[s.doc_guess] ?? ''}</span>}
                {img && <span className="small muted"> — 그림은 남길 글이 없습니다</span>}
              </label>
            )
          })}
        </fieldset>
      )}

      <div className="actions">
        <button type="button" onClick={onFill}>
          채우기
        </button>
        <button type="button" className="secondary" onClick={onClose}>
          닫기
        </button>
        <span className="small muted">채운 뒤에도 [만들기]를 눌러야 저장됩니다.</span>
      </div>
    </div>
  )
}

/** 읽은 글 보기: 파일마다 상태·이유, 글이 있으면 펼쳐 보고 복사. */
function SourceList({ result }: { result: ImportResult }) {
  return (
    <ul className="import-sources">
      {result.sources.map((s) => (
        <SourceItem key={s.id} importId={result.import_id} s={s} />
      ))}
    </ul>
  )
}

function SourceItem({ importId, s }: { importId: string; s: ImportSource }) {
  const [text, setText] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const canRead = (s.status === 'read' || s.status === 'partial') && s.kind !== 'image' && s.chars > 0
  const load = async () => {
    if (text !== null) {
      setText(null)
      return
    }
    setBusy(true)
    setErr(null)
    try {
      const r = await api.getImportText(importId, s.id)
      setText(r.markdown + (r.truncated ? '\n\n(뒤는 줄였습니다)' : ''))
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <li className={s.status === 'read' || s.status === 'partial' ? '' : 'muted'}>
      <span className="path-text">{s.path || s.name}</span> <Badge tone={s.status === 'read' ? 'ok' : s.status === 'partial' ? 'info' : 'plain'}>{STATUS_LABEL[s.status]}</Badge>
      {s.images_sent > 0 && <span className="small muted"> 그림으로 읽음({s.images_sent}장)</span>}
      {s.truncated && <span className="small muted"> 앞부분만 읽음</span>}
      {s.reason && <span className="small"> — {s.reason}</span>}
      {canRead && (
        <>
          {' '}
          <button type="button" className="linklike small" aria-expanded={text !== null} onClick={() => void load()} disabled={busy}>
            {busy ? '불러오는 중…' : text !== null ? '글 닫기' : '글 보기'}
          </button>
        </>
      )}
      {err && (
        <span className="small error-text">
          {' '}
          {s.name}
          {josa(s.name, '을', '를')} 불러오지 못했습니다: {err}
        </span>
      )}
      {text !== null && (
        <div className="import-text">
          <button
            type="button"
            className="secondary small-btn"
            onClick={() => void copyText(text).then((ok) => setCopied(ok))}
          >
            {copied ? '복사했습니다' : '복사'}
          </button>
          <pre>{text}</pre>
        </div>
      )}
    </li>
  )
}
