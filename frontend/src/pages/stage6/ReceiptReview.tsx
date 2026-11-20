// 영수증 [확인] 탭(stage6-design 3-2-3·3-2-4·3-2-5): 왼쪽 원본 확대 | 오른쪽 칸(금액·날짜 맨 위, 칸마다 '모델이 읽음/비움/사람'),
// 비운 칸 강조, 이 영수증 검사, [확정]·[제외]·[다시 열기], 개인카드 표시.
// 오류에 걸린 인식 결과는 서버가 칸을 모두 비워 보낸다(기록 단위 처리) — 사람이 원본을 보고 넣어야 확정된다.
// 카드는 끝 4자리만 받는다(S10). 영수증 값은 화면 상태에만 둔다.
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  EVIDENCE_KIND_LABELS,
  RECEIPT_STATUS_LABELS,
  api,
  formatWon,
  receiptFileUrl,
  type EvidenceKind,
  type ReceiptExtract,
  type ReceiptLine,
  type ReceiptRecord,
  type ReceiptUpdate,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { AccountingError, AccountingLock, CheckList } from './common'
import { DownloadButton, FieldMarkBadge } from './commonB'
import {
  FIELD_LABELS,
  LIGHT_FIELDS,
  RECOG_KINDS,
  REVIEW_REST,
  REVIEW_TOP,
  UPLOAD_KINDS,
  baseValues,
  confirmPatch,
  editedFields,
  emphasizedFields,
  emptyLine,
  fieldMark,
  isRecogKind,
  last4,
  maskedCard,
  missingRejected,
  parseWon,
  reviewOrder,
  textOrNull,
  type ExtractField,
} from './logicB'

export function ReceiptReview({
  eventId,
  records,
  selected,
  onSelect,
  onChanged,
}: {
  eventId: string
  records: ReceiptRecord[]
  selected: string | null
  onSelect: (id: string) => void
  onChanged: () => void
}) {
  const ordered = reviewOrder(records)
  const rec = records.find((r) => r.id === selected) ?? ordered[0] ?? null
  if (!rec) return <p className="muted">올린 영수증이 없습니다. [올리기] 탭에서 올리세요.</p>
  return (
    <div className="s6b-review-wrap">
      <nav aria-label="확인할 영수증" className="s6b-gap-top">
        <ReviewQueue records={ordered} current={rec.id} onSelect={onSelect} />
      </nav>
      <ReviewEditor
        key={`${rec.id}:${rec.status}:${rec.kind}:${JSON.stringify(rec.confirmed)}:${JSON.stringify(rec.extracted)}`}
        eventId={eventId}
        rec={rec}
        onChanged={onChanged}
      />
    </div>
  )
}

function statusTone(r: ReceiptRecord): 'ok' | 'warn' | 'danger' | 'plain' | 'info' {
  if (r.status === 'confirmed') return 'ok'
  if (r.status === 'excluded') return 'plain'
  if (Object.values(r.field_state).includes('ai_rejected')) return 'danger'
  return 'warn'
}

function ReviewQueue({ records, current, onSelect }: { records: ReceiptRecord[]; current: string; onSelect: (id: string) => void }) {
  const idx = records.findIndex((r) => r.id === current)
  return (
    <div className="row-gap wrap">
      <button type="button" className="secondary small-btn" disabled={idx <= 0} onClick={() => onSelect(records[idx - 1].id)}>
        ← 앞
      </button>
      <label className="s6b-grow">
        <span className="sr-only">영수증 고르기</span>
        <select value={current} onChange={(e) => onSelect(e.target.value)}>
          {records.map((r, i) => {
            const v = r.confirmed ?? r.extracted
            return (
              <option key={r.id} value={r.id}>
                {i + 1}. [{RECEIPT_STATUS_LABELS[r.status]}] {EVIDENCE_KIND_LABELS[r.kind]}
                {r.file ? '' : '(원본 지움)'} {v?.issued_date ?? ''} {v?.total != null ? formatWon(v.total) : ''}
              </option>
            )
          })}
        </select>
      </label>
      <button type="button" className="secondary small-btn" disabled={idx < 0 || idx >= records.length - 1} onClick={() => onSelect(records[idx + 1].id)}>
        다음 →
      </button>
      <span className="small muted">
        {idx + 1}/{records.length}
      </span>
    </div>
  )
}

// ---- 원본 보기 ----------------------------------------------------------------------------------

const ZOOMS = [0, 1, 1.5, 2, 3] as const // 0 = 맞춤

function extOf(rec: ReceiptRecord): string {
  return (/\.([^.]+)$/.exec(rec.file ?? '')?.[1] ?? '').toLowerCase()
}

export function ReceiptViewer({ eventId, rec }: { eventId: string; rec: ReceiptRecord }) {
  const [zoom, setZoom] = useState<(typeof ZOOMS)[number]>(0)
  const [natural, setNatural] = useState<number>(0)
  const [broken, setBroken] = useState(false)
  if (!rec.file) {
    return (
      <div className="s6b-viewer-box">
        <p className="s6b-viewer-empty">원본을 지운 기록입니다 — 파일이 없습니다. 확정한 값은 그대로 남습니다.</p>
      </div>
    )
  }
  const ext = extOf(rec)
  const original = receiptFileUrl(eventId, rec.id)
  if (ext === 'pdf') {
    return (
      <>
        <div className="s6b-viewer-box">
          <iframe src={original} title="영수증 원본 PDF" />
        </div>
        <p className="small muted">
          PDF 원본입니다.{' '}
          <a href={original} target="_blank" rel="noopener noreferrer">
            새 창에서 크게 보기
          </a>
        </p>
      </>
    )
  }
  // HEIC는 브라우저가 못 그린다 — 인식용 파생본(확정·제외 전까지만 있음)으로 본다
  const heic = ext === 'heic'
  const src = heic ? (rec.recog_file ? receiptFileUrl(eventId, rec.id, true) : null) : original
  return (
    <>
      <div className="row-gap wrap" role="group" aria-label="확대">
        {ZOOMS.map((z) => (
          <button key={z} type="button" className="secondary small-btn" aria-pressed={zoom === z} onClick={() => setZoom(z)}>
            {z === 0 ? '맞춤' : `${Math.round(z * 100)}%`}
          </button>
        ))}
      </div>
      <div className="s6b-viewer-box">
        {src && !broken ? (
          <img
            src={src}
            alt={`영수증 원본(${EVIDENCE_KIND_LABELS[rec.kind]})`}
            className={zoom === 0 ? 's6b-fit' : undefined}
            style={zoom === 0 || !natural ? undefined : { width: natural * zoom }}
            onLoad={(e) => setNatural(e.currentTarget.naturalWidth)}
            onError={() => setBroken(true)}
          />
        ) : (
          <p className="s6b-viewer-empty">
            {heic ? 'HEIC 원본은 이 브라우저가 그리지 못합니다(파생본도 없음). 원본을 받아 보세요.' : '원본을 그리지 못했습니다. 원본을 받아 보세요.'}
          </p>
        )}
      </div>
      {heic && src && <p className="small muted">HEIC 원본 대신 인식용 파생본(JPEG)을 보입니다.</p>}
      <DownloadButton url={original} name={`${rec.id}.${ext || 'bin'}`} label="원본 받기" />
    </>
  )
}

// ---- 칸 편집 --------------------------------------------------------------------------------------

// 검사에 걸려 비운 칸의 '원본에 없음' 표시(편집기마다 하나 — FieldBox가 읽고 고친다)
const BlankOkContext = createContext<{ has: (n: ExtractField) => boolean; toggle: (n: ExtractField, on: boolean) => void } | null>(null)

function FieldBox({
  name,
  rec,
  edited,
  emphasized,
  top,
  wide,
  children,
}: {
  name: ExtractField
  rec: ReceiptRecord
  edited: boolean
  emphasized: boolean
  top?: boolean
  wide?: boolean
  children: (id: string) => ReactNode
}) {
  const blank = useContext(BlankOkContext)
  const rejectedEmpty = emphasized && rec.field_state[name] === 'ai_rejected' && rec.status !== 'confirmed'
  const id = `s6b-f-${name}`
  const mark = fieldMark(rec, name, edited)
  const cls = [emphasized ? 's6b-field-rejected' : '', top ? 's6b-field-top' : '', wide ? 's6b-wide' : ''].filter(Boolean).join(' ')
  return (
    <div className={cls || undefined} data-field={name}>
      <div className="s6b-field-head">
        <label htmlFor={id} className="small">
          {FIELD_LABELS[name]}
        </label>
        <FieldMarkBadge mark={mark} />
        {emphasized && <Badge tone="danger">원본을 보고 넣으세요</Badge>}
      </div>
      {children(id)}
      {rejectedEmpty && blank && (
        <label className="check small">
          <input type="checkbox" checked={blank.has(name)} onChange={(e) => blank.toggle(name, e.target.checked)} />
          원본에 없음(빈칸으로 확정)
        </label>
      )}
    </div>
  )
}

function numText(v: number | null): string {
  return v === null || v === undefined ? '' : String(v)
}

function ReviewEditor({
  eventId,
  rec,
  onChanged,
}: {
  eventId: string
  rec: ReceiptRecord
  onChanged: () => void
}) {
  const base = useMemo(() => baseValues(rec), [rec])
  const [values, setValues] = useState<ReceiptExtract>(base)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const formRef = useRef<HTMLDivElement | null>(null)
  const edited = editedFields(base, values)
  const emphasized = new Set(emphasizedFields(rec, values))
  const recog = isRecogKind(rec.kind)
  const excluded = rec.status === 'excluded'
  const locked = excluded || rec.status === 'confirmed' ? rec.status : null
  const light = rec.kind === 'card_slip'
  const rejectedCount = Object.values(rec.field_state).filter((s) => s === 'ai_rejected').length
  const [blankOk, setBlankOk] = useState<ReadonlySet<ExtractField>>(new Set())
  const missing = missingRejected(rec, values, blankOk)
  const blankCtx = {
    has: (n: ExtractField) => blankOk.has(n),
    toggle: (n: ExtractField, on: boolean) =>
      setBlankOk((s0) => {
        const n0 = new Set(s0)
        if (on) n0.add(n)
        else n0.delete(n)
        return n0
      }),
  }

  // 처음 열 때 첫 번째 비운 칸으로 초점
  useEffect(() => {
    const first = formRef.current?.querySelector<HTMLElement>('.s6b-field-rejected input, .s6b-field-rejected select')
    if (first && rec.status !== 'confirmed') first.focus({ preventScroll: true })
    // 기록이 바뀔 때만(편집기는 기록마다 새로 만든다)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const set = (p: Partial<ReceiptExtract>) => setValues((v) => ({ ...v, ...p }))
  const setLine = (i: number, p: Partial<ReceiptLine>) => setValues((v) => ({ ...v, lines: v.lines.map((l, j) => (j === i ? { ...l, ...p } : l)) }))

  const send = async (what: string, body: ReceiptUpdate) => {
    setBusy(what)
    setError(null)
    try {
      await api.updateReceipt(eventId, rec.id, body)
      onChanged()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  const disabledEdit = !recog || locked !== null || busy !== null
  const money = (name: 'total' | 'supply' | 'vat' | 'service_fee', top = false) => (
    <FieldBox name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)} top={top}>
      {(id) => (
        <>
          <input
            id={id}
            inputMode="numeric"
            disabled={disabledEdit}
            value={numText(values[name])}
            onChange={(e) => set({ [name]: parseWon(e.target.value) } as Partial<ReceiptExtract>)}
          />
          {values[name] !== null && <span className="small muted">{formatWon(values[name])}</span>}
        </>
      )}
    </FieldBox>
  )
  const text = (name: 'merchant' | 'supplier_biz_no' | 'buyer_biz_no' | 'approval_no', maxLength = 80) => (
    <FieldBox name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)} top={light && LIGHT_FIELDS.includes(name)}>
      {(id) => (
        <input
          id={id}
          autoComplete="off"
          maxLength={maxLength}
          disabled={disabledEdit}
          value={values[name] ?? ''}
          onChange={(e) => set({ [name]: textOrNull(e.target.value) } as Partial<ReceiptExtract>)}
        />
      )}
    </FieldBox>
  )

  const renderField = (name: ExtractField): ReactNode => {
    switch (name) {
      case 'total':
        return <div key={name}>{money('total', true)}</div>
      case 'supply':
      case 'vat':
      case 'service_fee':
        return <div key={name}>{money(name)}</div>
      case 'issued_date':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)} top>
            {(id) => <input id={id} type="date" disabled={disabledEdit} value={values.issued_date ?? ''} onChange={(e) => set({ issued_date: textOrNull(e.target.value) })} />}
          </FieldBox>
        )
      case 'issued_time':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)} top>
            {(id) => (
              <input id={id} type="time" step={1} disabled={disabledEdit} value={values.issued_time ?? ''} onChange={(e) => set({ issued_time: textOrNull(e.target.value) })} />
            )}
          </FieldBox>
        )
      case 'doc_type':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)}>
            {(id) => (
              <select id={id} disabled={disabledEdit} value={values.doc_type ?? ''} onChange={(e) => set({ doc_type: (e.target.value || null) as ReceiptExtract['doc_type'] })}>
                <option value="">— (올릴 때 고른 종류)</option>
                {RECOG_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {EVIDENCE_KIND_LABELS[k]}
                  </option>
                ))}
              </select>
            )}
          </FieldBox>
        )
      case 'merchant':
        return <div key={name}>{text('merchant')}</div>
      case 'supplier_biz_no':
      case 'buyer_biz_no':
        return <div key={name}>{text(name, 20)}</div>
      case 'approval_no':
        return <div key={name}>{text('approval_no', 40)}</div>
      case 'card_last4':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)}>
            {(id) => (
              <>
                <input
                  id={id}
                  inputMode="numeric"
                  autoComplete="off"
                  disabled={disabledEdit}
                  value={values.card_last4 ?? ''}
                  onChange={(e) => set({ card_last4: textOrNull(last4(e.target.value)) })}
                />
                <span className="small muted">끝 4자리만 — {maskedCard(values.card_last4)}</span>
              </>
            )}
          </FieldBox>
        )
      case 'cash_receipt_purpose':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)}>
            {(id) => (
              <select
                id={id}
                disabled={disabledEdit}
                value={values.cash_receipt_purpose ?? ''}
                onChange={(e) => set({ cash_receipt_purpose: (e.target.value || null) as ReceiptExtract['cash_receipt_purpose'] })}
              >
                <option value="">—</option>
                <option value="expense">지출증빙</option>
                <option value="deduction">소득공제(불인정)</option>
              </select>
            )}
          </FieldBox>
        )
      case 'receipt_or_claim':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)}>
            {(id) => (
              <select
                id={id}
                disabled={disabledEdit}
                value={values.receipt_or_claim ?? ''}
                onChange={(e) => set({ receipt_or_claim: (e.target.value || null) as ReceiptExtract['receipt_or_claim'] })}
              >
                <option value="">—</option>
                <option value="receipt">영수</option>
                <option value="claim">청구</option>
              </select>
            )}
          </FieldBox>
        )
      case 'receiver_signed':
        return (
          <FieldBox key={name} name={name} rec={rec} edited={edited.has(name)} emphasized={emphasized.has(name)}>
            {(id) => (
              <select
                id={id}
                disabled={disabledEdit}
                value={values.receiver_signed === null ? '' : values.receiver_signed ? 'yes' : 'no'}
                onChange={(e) => set({ receiver_signed: e.target.value === '' ? null : e.target.value === 'yes' })}
              >
                <option value="">—</option>
                <option value="yes">있음</option>
                <option value="no">없음</option>
              </select>
            )}
          </FieldBox>
        )
      case 'lines':
        return null
    }
  }

  // 검사에 걸려 비운 칸은 다시 넣거나 '원본에 없음'을 표시해야 확정된다(3-2-3, 서버 receipts.missing_rejected와 같은 판정)
  const canConfirm = recog && !excluded && busy === null && missing.length === 0
  const patch = confirmPatch(base, values)
  const kindChoices: ReadonlyArray<EvidenceKind> = UPLOAD_KINDS

  return (
    <div className="s6b-review s6b-gap-top">
      <section className="s6b-viewer" aria-label="원본">
        <ReceiptViewer eventId={eventId} rec={rec} />
      </section>
      <section aria-label="칸 확인">
        <div className="s6b-prep-head">
          <h3 className="s6b-h3">
            {EVIDENCE_KIND_LABELS[rec.kind]} {!rec.file && <Badge tone="plain">원본 지움</Badge>}
          </h3>
          <Badge tone={statusTone(rec)}>{RECEIPT_STATUS_LABELS[rec.status]}</Badge>
        </div>
        {rejectedCount > 0 && rec.status !== 'confirmed' && (
          <p className="small error-text" role="note">
            검사에 걸려 모델이 읽은 값 {rejectedCount}칸을 비웠습니다(그럴듯하게 지어낸 값이 섞였을 수 있음). 원본을 보고 다시 넣어야 확정할 수 있습니다.
          </p>
        )}
        {rec.method === 'manual' && rec.status !== 'confirmed' && <p className="small muted">인식하지 않은 원본입니다(스캔 PDF·읽지 못함) — 칸을 직접 넣으세요.</p>}
        {light && recog && !locked && (
          <InfoBox>
            법인카드 전표는 금액·일시·가맹점만 확인하면 확정할 수 있습니다(나머지 칸은 모델 값 그대로). 검사에 걸려 비운 칸은 모델 값이 남지 않으므로 다시 넣거나 '원본에 없음'을 표시하세요.
          </InfoBox>
        )}
        <AccountingLock>
          {recog ? (
            <BlankOkContext.Provider value={blankCtx}>
            <div ref={formRef}>
              <div className="s6b-fields">{REVIEW_TOP.map(renderField)}</div>
              <div className="s6b-fields">{REVIEW_REST.map(renderField)}</div>
              <LinesEditor
                lines={values.lines}
                disabled={disabledEdit}
                mark={<FieldMarkBadge mark={fieldMark(rec, 'lines', edited.has('lines'))} />}
                onAdd={() => set({ lines: [...values.lines, emptyLine()] })}
                onRemove={(i) => set({ lines: values.lines.filter((_, j) => j !== i) })}
                onChange={setLine}
              />
              {rec.field_state.lines === 'ai_rejected' && values.lines.length === 0 && rec.status !== 'confirmed' && (
                <label className="check small">
                  <input type="checkbox" checked={blankOk.has('lines')} onChange={(e) => blankCtx.toggle('lines', e.target.checked)} />
                  품목 줄이 원본에 없음(빈칸으로 확정)
                </label>
              )}
              {missing.length > 0 && (
                <p className="small error-text" role="note">
                  다시 넣거나 '원본에 없음'을 표시할 칸: {missing.map((n) => FIELD_LABELS[n]).join(', ')}
                </p>
              )}
            </div>
            </BlankOkContext.Provider>
          ) : (
            <p className="small muted">인식하지 않는 증빙({EVIDENCE_KIND_LABELS[rec.kind]})입니다 — 종류를 고른 것이 확인입니다. 증빙으로 함께 보관합니다.</p>
          )}

          <h4 className="s6b-h4">이 영수증 검사</h4>
          <CheckList findings={rec.findings} empty="걸린 것이 없습니다." />

          <div className="row-gap wrap s6b-gap-top">
            {recog && rec.status !== 'confirmed' && (
              <button
                type="button"
                disabled={!canConfirm}
                title={missing.length > 0 ? `다시 넣을 칸: ${missing.map((n) => FIELD_LABELS[n]).join(', ')}` : undefined}
                onClick={() => void send('confirm', { action: 'confirm', confirmed: patch, blank_ok: [...blankOk] })}
              >
                {busy === 'confirm' ? '확정하는 중…' : '원본과 대조했고 이 값으로 확정'}
              </button>
            )}
            {edited.size > 0 && (
              <button type="button" className="secondary" disabled={busy !== null} onClick={() => setValues(base)}>
                고친 것 되돌리기
              </button>
            )}
            {!excluded && (
              <button type="button" className="secondary" disabled={busy !== null} onClick={() => void send('exclude', { action: 'exclude' })}>
                {busy === 'exclude' ? '제외하는 중…' : '집행에서 제외'}
              </button>
            )}
            {(rec.status === 'confirmed' || excluded) && (
              <button type="button" className="secondary" disabled={busy !== null} onClick={() => void send('reopen', { action: 'reopen' })}>
                {busy === 'reopen' ? '여는 중…' : '다시 열기'}
              </button>
            )}
          </div>
          {edited.size > 0 && <p className="small muted">고친 칸 {edited.size}개 — [확정]을 눌러야 저장됩니다.</p>}
          {rec.status === 'confirmed' && recog && <p className="small muted">확정한 값을 고치려면 [다시 열기]를 누르세요.</p>}

          <div className="s6b-fields s6b-gap-top">
            <label>
              증빙 종류 바꾸기
              <select
                value={rec.kind}
                disabled={busy !== null || excluded}
                onChange={(e) => void send('kind', { kind: e.target.value as EvidenceKind })}
              >
                {kindChoices.map((k) => (
                  <option key={k} value={k}>
                    {EVIDENCE_KIND_LABELS[k]}
                  </option>
                ))}
              </select>
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={rec.personal_card}
                disabled={busy !== null || excluded}
                onChange={(e) => void send('personal', { personal_card: e.target.checked })}
              />
              개인카드로 결제함(사유서·실물 전표·카드 명세서 필수, 적격증빙 합에서 뺌)
            </label>
          </div>

          {error != null && <AccountingError error={error} onClose={() => setError(null)} />}
        </AccountingLock>
      </section>
    </div>
  )
}

function LinesEditor({
  lines,
  disabled,
  mark,
  onAdd,
  onRemove,
  onChange,
}: {
  lines: ReceiptLine[]
  disabled: boolean
  mark: ReactNode
  onAdd: () => void
  onRemove: (i: number) => void
  onChange: (i: number, p: Partial<ReceiptLine>) => void
}) {
  return (
    <div className="s6b-gap-top">
      <div className="s6b-field-head">
        <span className="small">
          <strong>{FIELD_LABELS.lines}</strong>
        </span>
        {mark}
      </div>
      {lines.length > 0 && (
        <div className="table-wrap s6b-lines">
          <table>
            <thead>
              <tr>
                <th scope="col">품목</th>
                <th scope="col">규격</th>
                <th scope="col">수량</th>
                <th scope="col">단가</th>
                <th scope="col">금액</th>
                <th scope="col">
                  <span className="sr-only">빼기</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {lines.map((l, i) => (
                <tr key={i}>
                  <td>
                    <input aria-label={`${i + 1}번 품목`} disabled={disabled} value={l.item} onChange={(e) => onChange(i, { item: e.target.value })} />
                  </td>
                  <td>
                    <input aria-label={`${i + 1}번 규격`} disabled={disabled} value={l.spec} onChange={(e) => onChange(i, { spec: e.target.value })} />
                  </td>
                  <td>
                    <input aria-label={`${i + 1}번 수량`} inputMode="numeric" disabled={disabled} value={numText(l.qty)} onChange={(e) => onChange(i, { qty: parseWon(e.target.value) })} />
                  </td>
                  <td>
                    <input
                      aria-label={`${i + 1}번 단가`}
                      inputMode="numeric"
                      disabled={disabled}
                      value={numText(l.unit_price)}
                      onChange={(e) => onChange(i, { unit_price: parseWon(e.target.value) })}
                    />
                  </td>
                  <td>
                    <input aria-label={`${i + 1}번 금액`} inputMode="numeric" disabled={disabled} value={numText(l.amount)} onChange={(e) => onChange(i, { amount: parseWon(e.target.value) })} />
                  </td>
                  <td>
                    <button type="button" className="secondary small-btn" disabled={disabled} onClick={() => onRemove(i)}>
                      빼기
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <button type="button" className="secondary small-btn" disabled={disabled} onClick={onAdd}>
        품목 줄 더하기
      </button>
    </div>
  )
}
