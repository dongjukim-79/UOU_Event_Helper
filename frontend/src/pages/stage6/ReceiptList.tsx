// 영수증 [목록] 탭(stage6-design 7-3 3·3-2-5): 종류·상태·합계, 영수증 원본 지우기(사람 확인 뒤에만, 되돌릴 수 없음).
// 영수증 원본은 개인정보 전체 삭제·만료 삭제에 들지 않고, 사람이 여기서 지울 때까지 보존한다(stage6-design 2-7).
import { useState } from 'react'
import {
  EVIDENCE_KIND_LABELS,
  RECEIPT_STATUS_LABELS,
  RECEIPT_STATUSES,
  api,
  formatWon,
  type ReceiptOriginal,
  type ReceiptRecord,
} from '../../api'
import { Badge } from '../../components'
import { AccountingConfirm, AccountingError, AccountingFindingCounts, AccountingLock } from './common'
import { LIST_FILTERS, LIST_FILTER_LABELS, effectiveValues, filterReceipts, maskedCard, receiptSummary, type ListFilter } from './logicB'

export function ReceiptList({
  eventId,
  records,
  onReview,
  onChanged,
}: {
  eventId: string
  records: ReceiptRecord[]
  onReview: (id: string) => void
  onChanged: () => void
}) {
  const [filter, setFilter] = useState<ListFilter>('all')
  const sum = receiptSummary(records)
  const shown = filterReceipts(records, filter)

  return (
    <>
      <section className="card" aria-labelledby="s6b-sum-h">
        <h3 id="s6b-sum-h" className="s6b-h3">
          합계
        </h3>
        <p>
          {RECEIPT_STATUSES.map((s) => `${RECEIPT_STATUS_LABELS[s]} ${sum.byStatus[s] ?? 0}`).join(' · ')} — 모두 {sum.total}건
        </p>
        <p>
          확정 결제 증빙 합계 <strong>{formatWon(sum.confirmedPayTotal)}</strong>
        </p>
        <p className="small muted">거래명세서·견적서·사진은 같은 거래를 두 번 세지 않게 합계에 넣지 않습니다. 확정 전 영수증은 0원으로 셉니다.</p>
      </section>

      <section className="card" aria-labelledby="s6b-list-h">
        <h3 id="s6b-list-h" className="s6b-h3">
          영수증 목록
        </h3>
        <div className="s6b-filters" role="group" aria-label="목록 거르기">
          {LIST_FILTERS.map((f) => (
            <button key={f} type="button" className="secondary small-btn" aria-pressed={filter === f} onClick={() => setFilter(f)}>
              {LIST_FILTER_LABELS[f]} {filterReceipts(records, f).length}
            </button>
          ))}
        </div>
        {shown.length === 0 ? (
          <p className="small muted">해당하는 영수증이 없습니다.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">종류</th>
                  <th scope="col">거래일</th>
                  <th scope="col">상호</th>
                  <th scope="col" className="num">
                    합계
                  </th>
                  <th scope="col">카드</th>
                  <th scope="col">상태</th>
                  <th scope="col">검사</th>
                  <th scope="col">
                    <span className="sr-only">확인</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => {
                  const v = effectiveValues(r)
                  return (
                    <tr key={r.id} className={r.status === 'excluded' ? 's6b-dim' : undefined}>
                      <td>
                        {EVIDENCE_KIND_LABELS[r.kind]}
                        {!r.file && (
                          <>
                            {' '}
                            <Badge tone="plain">원본 지움</Badge>
                          </>
                        )}
                        {r.personal_card && (
                          <>
                            {' '}
                            <Badge tone="warn">개인카드</Badge>
                          </>
                        )}
                      </td>
                      <td className="nowrap">{v?.issued_date ?? '—'}</td>
                      <td>{v?.merchant ?? '—'}</td>
                      <td className="num">{formatWon(v?.total ?? null)}</td>
                      <td className="nowrap">{v?.card_last4 ? maskedCard(v.card_last4) : '—'}</td>
                      <td className="nowrap">{RECEIPT_STATUS_LABELS[r.status]}</td>
                      <td>
                        <AccountingFindingCounts findings={r.findings} okText="이상 없음" />
                      </td>
                      <td>
                        <button type="button" className="secondary small-btn" onClick={() => onReview(r.id)}>
                          확인
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ReceiptOriginals eventId={eventId} onChanged={onChanged} />
    </>
  )
}

/** 원본 상태 표시(기록 상태 또는 기록 없는 파일). */
function originalStatusLabel(status: string): string {
  if (status === 'orphan') return '기록 없는 파일(receipts/에 직접 넣음)'
  return RECEIPT_STATUS_LABELS[status as keyof typeof RECEIPT_STATUS_LABELS] ?? status
}

/**
 * 영수증 원본 — 사람이 목록을 보고 고른 것만 지운다(삭제 기록이 남음). 원본과 인식용 파생본이 없어지고 기록은 파일 없이 남는다.
 * 확정한 기록은 값이 그대로 남아 집행 합계에 들고, 확정 전 기록은 제외로 바뀐다.
 */
function ReceiptOriginals({ eventId, onChanged }: { eventId: string; onChanged: () => void }) {
  const [items, setItems] = useState<ReceiptOriginal[] | null>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [ask, setAsk] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [deleted, setDeleted] = useState<number | null>(null)

  const load = async () => {
    setError(null)
    try {
      const list = await api.getReceiptOriginals(eventId)
      setItems(list)
      setPicked(new Set())
    } catch (e) {
      setError(e)
    }
  }
  const remove = async () => {
    setBusy(true)
    setError(null)
    try {
      const res = await api.deleteReceiptOriginals(eventId, [...picked])
      setDeleted(res.deleted)
      setAsk(false)
      await load()
      onChanged()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="s6b-originals-h">
      <h3 id="s6b-originals-h" className="s6b-h3">
        영수증 원본 지우기
      </h3>
      <p className="small muted">
        영수증 원본은 개인정보 전체 삭제·보존 만료 삭제에 들지 않고, 여기서 지울 때까지 행사 폴더에 남습니다. 증빙으로 따로 보관한 뒤 더 필요 없는 원본만 골라
        지우세요. 확정한 영수증은 값이 남아 집행 합계에 그대로 듭니다.
      </p>
      <AccountingLock>
        <button type="button" className="secondary small-btn" onClick={() => void load()}>
          {items ? '다시 보기' : '목록 보기'}
        </button>
        {items &&
          (items.length === 0 ? (
            <p className="small muted s6b-gap-top">지울 원본이 없습니다.</p>
          ) : (
            <>
              <ul className="plain-list small s6b-gap-top">
                {items.map((u) => (
                  <li key={u.id}>
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={picked.has(u.id)}
                        onChange={(e) =>
                          setPicked((s) => {
                            const n = new Set(s)
                            if (e.target.checked) n.add(u.id)
                            else n.delete(u.id)
                            return n
                          })
                        }
                      />
                      {EVIDENCE_KIND_LABELS[u.kind as keyof typeof EVIDENCE_KIND_LABELS] ?? u.kind} · {originalStatusLabel(u.status)} ·
                      올림 {u.uploaded_at.slice(0, 10)} <span className="muted">({u.id})</span>
                    </label>
                  </li>
                ))}
              </ul>
              <button type="button" className="danger" disabled={picked.size === 0} onClick={() => setAsk(true)}>
                고른 {picked.size}개 지우기
              </button>
            </>
          ))}
        {deleted !== null && (
          <p className="small" role="status">
            {deleted}개를 지웠습니다(삭제 기록이 남습니다).
          </p>
        )}
        {error != null && <AccountingError error={error} onClose={() => setError(null)} />}
      </AccountingLock>
      <AccountingConfirm open={ask} title="원본 지우기" confirmLabel={`${picked.size}개 지우기`} danger busy={busy} onConfirm={() => void remove()} onCancel={() => setAsk(false)}>
        <p>
          고른 원본 {picked.size}개와 인식용 파생본을 지웁니다. 되돌릴 수 없습니다. 기록은 파일 없이 남고, 확정 전 기록은 제외로 바뀝니다. 증빙으로 낼 원본이면
          먼저 따로 보관하세요.
        </p>
      </AccountingConfirm>
    </section>
  )
}
