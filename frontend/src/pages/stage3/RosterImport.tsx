// 명단 가져오기 마법사(stage3-design 2-4, 7-3 3) — 명단 화면 안에서 연다. 화면 갈래 A.
// ① 파일 올리기 → ② 시트·머리 행·열 대응 확인(민감 열 '저장하지 않음' 고정) → ③ 병합 미리보기(충돌·지운 사람·미동의 값·출처)
// → 확정. 원본 사본은 서버가 행사 폴더 밖 앱 캐시에 두고, 확정·취소하면 지운다. 화면을 떠나면 취소한다.
// 앞 5행 미리보기 값은 화면에만 보이고 어디에도 남기지 않는다.
// 5단계 모집 페이지(stage5-design 2-7): initial에 웹 앱 가져오기(pull)의 미리보기를 주면 ① 파일 걸음 없이 ② 열 대응부터
// 같은 import_id로 시작한다. 연락처 변경·참석 취소는 충돌(conflicts)로 와서 기본 '명단 값 유지'(확인 필요 격리)다.
import { useEffect, useRef, useState } from 'react'
import {
  ATTENDEE_CATEGORIES,
  ROSTER_FIELDS,
  ROSTER_FIELD_LABELS,
  api,
  errorMessage,
  isRosterConflict,
  type Attendee,
  type AttendeeCategory,
  type ColumnMapping,
  type RosterField,
  type RosterImportPreview,
  type RosterView,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { ConflictBox, FindingsPanel } from './common'
import {
  duplicateMappings,
  fieldLabel,
  isSensitiveColumn,
  mapsConsent,
  sensitiveReason,
  todayIso,
} from './rosterUtil'

type Step = 'file' | 'columns' | 'merge'

const STEPS: Array<[Step, string]> = [
  ['file', '파일'],
  ['columns', '열 대응'],
  ['merge', '병합 미리보기·확정'],
]

const ACCEPT = '.xlsx,.csv,.tsv,.txt'

export default function RosterImport({
  eventId,
  roster,
  onDone,
  onClose,
  onReloadRoster,
  initial,
  title = '명단 파일 가져오기',
}: {
  eventId: string
  roster: RosterView
  /** 확정한 뒤 새 명단. */
  onDone: (v: RosterView) => void
  onClose: () => void
  /** 409 충돌 때 명단을 다시 읽는다. */
  onReloadRoster: () => void
  /** 5단계: 이미 서버가 staging에 둔 가져오기(웹 앱 응답). 있으면 ② 열 대응부터 시작한다. */
  initial?: RosterImportPreview | null
  title?: string
}) {
  const fromPull = !!initial
  const [step, setStep] = useState<Step>(initial ? 'columns' : 'file')
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<RosterImportPreview | null>(initial ?? null)
  const [mapping, setMapping] = useState<ColumnMapping | null>(initial?.mapping ?? null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  // 병합 미리보기에서 고르는 것
  const [choices, setChoices] = useState<Record<string, '파일' | '명단'>>({})
  const [restore, setRestore] = useState<number[]>([])
  const [keepUnconsented, setKeepUnconsented] = useState(false)
  const [retainBasis, setRetainBasis] = useState('')
  const [label, setLabel] = useState('')
  const [receivedOn, setReceivedOn] = useState(todayIso())
  const [purpose, setPurpose] = useState('')

  // 화면을 떠나면(확정·취소 없이) 원본 사본을 지운다
  const pending = useRef<string | null>(initial?.import_id ?? null)
  useEffect(() => {
    return () => {
      const iid = pending.current
      if (iid) void api.cancelRosterImport(eventId, iid).catch(() => undefined)
    }
  }, [eventId])

  const byId = new Map<string, Attendee>(roster.attendees.map((a) => [a.id, a]))

  const upload = async () => {
    if (!file) return
    setBusy(true)
    setError(null)
    try {
      const p = await api.uploadRoster(eventId, file, file.name)
      pending.current = p.import_id
      setPreview(p)
      setMapping(p.mapping)
      setStep('columns')
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  /** 대응을 서버에 보내 다시 계산한다. reguess면 열 대응을 비워 그 시트·머리 행으로 다시 추정한다. */
  const recompute = async (m: ColumnMapping, reguess = false): Promise<RosterImportPreview | null> => {
    if (!preview) return null
    setBusy(true)
    setError(null)
    try {
      const p = await api.previewRosterImport(eventId, preview.import_id, reguess ? { ...m, columns: {} } : m)
      setPreview(p)
      setMapping(p.mapping)
      return p
    } catch (e) {
      setError(errorMessage(e))
      return null
    } finally {
      setBusy(false)
    }
  }

  const discard = async () => {
    const iid = pending.current
    pending.current = null
    if (iid) {
      try {
        await api.cancelRosterImport(eventId, iid)
      } catch {
        // 지우지 못한 사본은 서버가 24시간 뒤·앱 시작 때 지운다
      }
    }
  }

  const cancel = async () => {
    await discard()
    onClose()
  }

  /** 지금 사본을 지우고 ① 파일 고르기로 돌아간다. */
  const restart = async () => {
    await discard()
    setPreview(null)
    setMapping(null)
    setFile(null)
    setChoices({})
    setRestore([])
    setError(null)
    setStep('file')
  }

  const toMerge = async () => {
    if (!mapping) return
    const p = await recompute(mapping)
    if (!p) return
    // 충돌 기본값은 '명단'(화면에서 고친 값을 지킴)
    const init: Record<string, '파일' | '명단'> = {}
    for (const [aid, f] of p.merge.conflicts) init[`${aid}:${f}`] = choices[`${aid}:${f}`] ?? '명단'
    setChoices(init)
    setRestore((r) => r.filter((n) => p.merge.removed_again.includes(n)))
    setStep('merge')
  }

  const commit = async () => {
    if (!preview || !mapping) return
    if (keepUnconsented && !retainBasis.trim()) {
      setError('미동의 값을 남기려면 다른 근거를 적어야 합니다.')
      return
    }
    setBusy(true)
    setError(null)
    setConflict(false)
    try {
      const v = await api.commitRosterImport(eventId, preview.import_id, {
        mapping,
        source_label: label.trim(),
        received_on: receivedOn || null,
        purpose: purpose.trim(),
        conflict_choice: choices,
        restore_rows: restore,
        keep_unconsented: keepUnconsented,
        retain_basis: keepUnconsented ? retainBasis.trim() : '',
        base_revision: roster.revision,
      })
      pending.current = null
      onDone(v)
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const stepIndex = STEPS.findIndex(([s]) => s === step)

  return (
    <section className="card rs-import" aria-labelledby="rs-import-h">
      <div className="rs-import-head">
        <h2 id="rs-import-h">{title}</h2>
        <button type="button" className="secondary small-btn" onClick={() => void cancel()} disabled={busy}>
          가져오기 취소
        </button>
      </div>
      <ol className="rs-steps" aria-label="가져오기 단계">
        {STEPS.map(([s, t], i) => (
          <li key={s} className={i === stepIndex ? 'now' : i < stepIndex ? 'done' : undefined} aria-current={i === stepIndex ? 'step' : undefined}>
            <span className="rs-step-no">{i + 1}</span> {fromPull && s === 'file' ? '응답 받음' : t}
          </li>
        ))}
      </ol>

      {error && <ErrorBox message={error} />}
      {conflict && (
        <ConflictBox
          onReload={() => {
            setConflict(false)
            onReloadRoster()
          }}
        />
      )}

      {step === 'file' && (
        <div>
          <p className="small muted">
            엑셀(.xlsx)·CSV·TSV·탭 구분 텍스트(.txt)를 올립니다(10MB까지). 옛 엑셀(.xls)은 엑셀에서 .xlsx로 다시 저장한 뒤 올리세요. 올린
            원본은 행사 폴더가 아닌 이 컴퓨터의 임시 폴더에 두었다가 확정하거나 취소하면 지웁니다. 파일 이름은 남기지 않습니다.
          </p>
          <label>
            명단 파일
            <input
              type="file"
              accept={ACCEPT}
              onChange={(e) => {
                setFile(e.target.files?.[0] ?? null)
                setError(null)
              }}
            />
          </label>
          <div className="actions">
            <button type="button" disabled={!file || busy} onClick={() => void upload()}>
              {busy ? '읽는 중…' : '올리고 열 확인'}
            </button>
          </div>
        </div>
      )}

      {step === 'columns' && preview && mapping && (
        <ColumnsStep
          preview={preview}
          mapping={mapping}
          busy={busy}
          onMapping={setMapping}
          onRecompute={(m, reguess) => void recompute(m, reguess)}
          onBack={() => void (fromPull ? cancel() : restart())}
          backLabel={fromPull ? '가져오기 취소' : undefined}
          onNext={() => void toMerge()}
        />
      )}

      {step === 'merge' && preview && mapping && (
        <div>
          <MergeSummary preview={preview} />

          {preview.merge.conflicts.length > 0 && (
            <fieldset>
              <legend>
                {preview.file_kind === 'webapp'
                  ? `확인 필요 ${preview.merge.conflicts.length}건 — 연락처 변경·참석 취소·성명·소속만 같은 새 신청·화면에서 고친 칸`
                  : `충돌 ${preview.merge.conflicts.length}건 — 화면에서 고친 칸인데 파일 값도 새로 바뀌었습니다`}
              </legend>
              <p className="small muted">
                {preview.file_kind === 'webapp'
                  ? '기본은 명단 값 유지입니다. 다시 낸 신청이 전화·이메일을 바꾸거나 참석을 취소한 경우, 본인 확인을 한 사람만 \'신청 값으로\'를 고르세요.'
                  : '기본은 명단(화면에서 고친 값) 유지입니다.'}
              </p>
              <div className="table-wrap">
                <table className="rs-conflicts">
                  <thead>
                    <tr>
                      <th scope="col">사람</th>
                      <th scope="col">칸</th>
                      <th scope="col">고르기</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.merge.conflicts.map(([aid, f]) => {
                      const k = `${aid}:${f}`
                      const a = byId.get(aid)
                      return (
                        <tr key={k}>
                          <td>{a ? a.name : '(명단에 없음)'}</td>
                          <td>{fieldLabel(f)}</td>
                          <td>
                            <div className="row-gap wrap">
                              {(['명단', '파일'] as const).map((c) => (
                                <label key={c} className="check">
                                  <input
                                    type="radio"
                                    name={`rs-c-${k}`}
                                    checked={(choices[k] ?? '명단') === c}
                                    onChange={() => setChoices((x) => ({ ...x, [k]: c }))}
                                  />
                                  {c === '명단' ? '명단 값 유지' : preview.file_kind === 'webapp' ? '신청 값으로' : '파일 값으로'}
                                </label>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </fieldset>
          )}

          {preview.merge.removed_again.length > 0 && (
            <fieldset>
              <legend>명단에서 지운 사람이 파일에 다시 있음 {preview.merge.removed_again.length}명</legend>
              <p className="small muted">기본은 넣지 않습니다. 되살릴 사람의 파일 행을 고르세요.</p>
              <div className="row-gap wrap">
                {preview.merge.removed_again.map((n) => (
                  <label key={n} className="check">
                    <input
                      type="checkbox"
                      checked={restore.includes(n)}
                      onChange={(e) => setRestore((r) => (e.target.checked ? [...r, n] : r.filter((x) => x !== n)))}
                    />
                    파일 {n}행 되살리기
                  </label>
                ))}
              </div>
            </fieldset>
          )}

          {mapsConsent(mapping) && (
            <fieldset>
              <legend>동의하지 않은 사람의 연락처·차량번호</legend>
              <p className="small muted">
                기본은 저장하지 않습니다(연락 미동의면 전화·이메일, 주차업체 미동의면 차량번호를 비움). 사람은 명단에 남습니다.
              </p>
              <label className="check">
                <input type="checkbox" checked={keepUnconsented} onChange={(e) => setKeepUnconsented(e.target.checked)} />
                다른 근거가 있어 미동의 값도 남깁니다
              </label>
              {keepUnconsented && (
                <label>
                  다른 근거(필수)
                  <textarea
                    rows={2}
                    value={retainBasis}
                    onChange={(e) => setRetainBasis(e.target.value)}
                    placeholder="예: 공공기관 소관 업무 수행에 필요한 근거 조문"
                  />
                </label>
              )}
            </fieldset>
          )}

          <fieldset>
            <legend>출처 기록(값은 남기지 않음)</legend>
            <p className="small muted">정보주체가 아닌 곳에서 받은 명단은 요구가 있으면 수집 출처를 알려야 합니다(개인정보 보호법 제20조).</p>
            <div className="grid-3 rs-grid">
              <label>
                받은 곳
                <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="예: 대외협력팀 내빈 명단" />
              </label>
              <label>
                받은 날
                <input type="date" value={receivedOn} onChange={(e) => setReceivedOn(e.target.value)} />
              </label>
              <label>
                용도
                <input value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="예: 명패·자리배치" />
              </label>
            </div>
          </fieldset>

          {preview.findings.length > 0 && (
            <FindingsPanel findings={preview.findings} title="가져올 명단 검사" headingId="rs-import-findings-h" />
          )}

          <div className="actions rs-import-actions">
            <button type="button" className="secondary" disabled={busy} onClick={() => setStep('columns')}>
              열 대응으로 돌아가기
            </button>
            <button type="button" disabled={busy || (keepUnconsented && !retainBasis.trim())} onClick={() => void commit()}>
              {busy ? '반영하는 중…' : '명단에 반영(확정)'}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

// ---- ② 시트·머리 행·열 대응 ---------------------------------------------------------------

function ColumnsStep({
  preview,
  mapping,
  busy,
  onMapping,
  onRecompute,
  onBack,
  backLabel = '다른 파일 고르기',
  onNext,
}: {
  preview: RosterImportPreview
  mapping: ColumnMapping
  busy: boolean
  onMapping: (m: ColumnMapping) => void
  onRecompute: (m: ColumnMapping, reguess: boolean) => void
  onBack: () => void
  backLabel?: string
  onNext: () => void
}) {
  const [headerRow, setHeaderRow] = useState(String(mapping.header_row))
  useEffect(() => setHeaderRow(String(mapping.header_row)), [mapping.header_row])

  const dups = duplicateMappings(mapping)
  const hasName = Object.values(mapping.columns).includes('name')
  const samples = Math.max(0, ...preview.columns.map((c) => c.samples.length))

  const setField = (key: string, f: RosterField | '버림') => onMapping({ ...mapping, columns: { ...mapping.columns, [key]: f } })

  const applyHeader = () => {
    const n = Math.max(1, Math.floor(Number(headerRow) || 1))
    onRecompute({ ...mapping, header_row: n, header_rows: n < 2 ? 1 : mapping.header_rows }, true)
  }

  return (
    <div>
      <div className="row-gap wrap rs-file-meta">
        <Badge tone="plain">{preview.file_kind.toUpperCase()}</Badge>
        {preview.encoding && <Badge tone="plain">글자 인코딩 {preview.encoding}</Badge>}
        <Badge tone="plain">자료 {preview.row_count}행</Badge>
        {preview.mapping_remembered && <Badge tone="info">지난번 열 대응을 기억해 채움</Badge>}
      </div>

      <div className="grid-3 rs-grid">
        {preview.sheets.length > 1 && (
          <label>
            시트
            <select
              value={mapping.sheet ?? ''}
              disabled={busy}
              onChange={(e) => onRecompute({ ...mapping, sheet: e.target.value, header_row: 1, header_rows: 1 }, true)}
            >
              {preview.sheets.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          머리 행 번호
          <div className="row-gap">
            <input
              type="number"
              min={1}
              inputMode="numeric"
              value={headerRow}
              onChange={(e) => setHeaderRow(e.target.value)}
              className="rs-num"
            />
            <button type="button" className="secondary small-btn" disabled={busy} onClick={applyHeader}>
              바꾸기
            </button>
          </div>
        </label>
        <label>
          머리 줄 수
          <select
            value={mapping.header_rows}
            disabled={busy || mapping.header_row < 2}
            onChange={(e) => onRecompute({ ...mapping, header_rows: Number(e.target.value) === 2 ? 2 : 1 }, true)}
          >
            <option value={1}>1줄</option>
            <option value={2}>2줄(위 줄과 합침)</option>
          </select>
        </label>
        <label>
          이 파일의 기본 구분
          <select
            value={mapping.default_category}
            onChange={(e) => onMapping({ ...mapping, default_category: e.target.value as AttendeeCategory })}
          >
            {ATTENDEE_CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <span className="hint">구분 열이 없을 때 새로 들어오는 사람에게만 씁니다. 이미 있는 사람의 구분은 덮지 않습니다.</span>
        </label>
      </div>

      <InfoBox>
        자동 추정은 미리 채워 둔 것입니다. 열마다 표준 칸을 확인해 고르세요. 표준 칸에 없는 열은 저장하지 않습니다. 주민등록번호·생년월일·주소·계좌·학번처럼
        보이는 열은 &lsquo;저장하지 않음&rsquo;으로 고정됩니다.
      </InfoBox>

      <div className="table-wrap">
        <table className="rs-map">
          <thead>
            <tr>
              <th scope="col">원본 열</th>
              <th scope="col">표준 칸</th>
              {Array.from({ length: samples }, (_, i) => (
                <th scope="col" key={i} className="rs-sample-h">
                  {i + 1}행
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.columns.map((c) => {
              const locked = isSensitiveColumn(c)
              const v = mapping.columns[c.key] ?? '버림'
              return (
                <tr key={c.key} className={locked ? 'rs-locked' : v === '버림' ? 'rs-dropped' : undefined}>
                  <th scope="row">
                    <span className="small muted">{c.key}</span> {c.label || <span className="muted">(머리 없음)</span>}
                  </th>
                  <td>
                    {locked ? (
                      <span className="rs-lock">
                        <Badge tone="danger">저장하지 않음</Badge> <span className="small">{sensitiveReason(c)}</span>
                      </span>
                    ) : (
                      <select
                        aria-label={`${c.label || c.key} 열의 표준 칸`}
                        value={v}
                        onChange={(e) => setField(c.key, e.target.value as RosterField | '버림')}
                      >
                        <option value="버림">{ROSTER_FIELD_LABELS['버림']}</option>
                        {ROSTER_FIELDS.map((f) => (
                          <option key={f} value={f}>
                            {ROSTER_FIELD_LABELS[f]}
                          </option>
                        ))}
                      </select>
                    )}
                  </td>
                  {Array.from({ length: samples }, (_, i) => (
                    <td key={i} className="small rs-sample">
                      {locked ? <span className="muted">(가림)</span> : (c.samples[i] ?? '')}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {!hasName && <p className="small error-text">성명 열을 하나 골라야 다음으로 갈 수 있습니다.</p>}
      {dups.length > 0 && (
        <p className="small warn-text">
          같은 칸을 고른 열이 있습니다: {dups.map(([f, keys]) => `${ROSTER_FIELD_LABELS[f]}(${keys.join('·')})`).join(', ')}. 한 열만 남기세요.
        </p>
      )}

      <div className="actions">
        <button type="button" className="secondary" disabled={busy} onClick={onBack}>
          {backLabel}
        </button>
        <button type="button" disabled={busy || !hasName || dups.length > 0} onClick={onNext}>
          {busy ? '계산하는 중…' : '다음: 병합 미리보기'}
        </button>
      </div>
    </div>
  )
}

// ---- ③ 병합 요약 ----------------------------------------------------------------------------

function MergeSummary({ preview }: { preview: RosterImportPreview }) {
  const m = preview.merge
  const rows: Array<[string, number, 'ok' | 'warn' | 'plain' | 'info']> = [
    ['새로 들어옴', m.added, 'info'],
    ['바뀜', m.updated, 'plain'],
    ['구분 바뀜', m.category_changed, m.category_changed ? 'warn' : 'plain'],
    ['그대로', m.unchanged, 'plain'],
    ['충돌', m.conflicts.length, m.conflicts.length ? 'warn' : 'plain'],
    ['이번 파일에 없음', m.missing_in_file, 'plain'],
    ['지운 사람 다시 있음', m.removed_again.length, m.removed_again.length ? 'warn' : 'plain'],
    ['파일 안 중복 묶음', m.duplicate_groups, m.duplicate_groups ? 'warn' : 'plain'],
  ]
  // 5단계 웹 앱 가져오기의 '확인 필요' 격리 수(stage5-design 2-7)
  if (preview.file_kind === 'webapp') {
    const cc = preview.contact_changed ?? 0
    const ck = preview.cancel_check ?? 0
    const wl = preview.waitlist ?? 0
    rows.push(['연락처 변경 — 확인 필요', cc, cc ? 'warn' : 'plain'], ['참석 취소 — 확인 필요', ck, ck ? 'warn' : 'plain'], ['대기(명단 밖)', wl, wl ? 'info' : 'plain'])
  }
  return (
    <div className="rs-merge">
      <h3>병합 미리보기</h3>
      <dl className="rs-merge-grid">
        {rows.map(([t, n, tone]) => (
          <div key={t} className={`rs-merge-cell tone-${tone}`}>
            <dt>{t}</dt>
            <dd>{n}</dd>
          </div>
        ))}
      </dl>
      <ul className="small muted rs-merge-notes">
        {m.category_changed > 0 && <li>구분 열 값이 바뀐 사람이 있습니다. 명패 기본 대상·시나리오 내빈에서 빠지거나 들어갈 수 있습니다.</li>}
        {m.missing_in_file > 0 && <li>이번 파일에 없는 사람은 지우지 않고 그대로 둡니다(다른 출처에서 온 사람일 수 있음).</li>}
        {m.duplicate_groups > 0 && <li>파일 안에서 같은 사람으로 보이는 행은 하나로 묶고 나중 행의 값을 씁니다.</li>}
        {m.skipped_rows.length > 0 && <li>건너뛴 행(빈 성명·합계 등): {m.skipped_rows.join(', ')}</li>}
      </ul>
    </div>
  )
}
