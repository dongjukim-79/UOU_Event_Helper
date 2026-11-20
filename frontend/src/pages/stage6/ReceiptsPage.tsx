// 영수증 화면 /events/:id/accounting/receipts(stage6-design 7-3 3·3-2).
// 탭: [올리기] 끌어 놓기·종류 고르기·인식용 파생본·[인식] · [확인] 왼쪽 원본 확대 | 오른쪽 칸(금액·날짜 맨 위,
// 칸마다 '모델이 읽음/비움/사람', 비운 칸 강조)·검사 · [목록] 종류·상태·합계·원본 지우기(확인 대화 뒤).
// 인식은 설정에서 고른 공급자로(그림 입력) — 공급자가 정해지지 않았으면 서버가 시작 전에 409 provider. 영수증 값은 화면 상태에만 둔다.
import { useCallback, useRef, useState } from 'react'
import { api, type JobView, type ReceiptRecord, type ReceiptsView } from '../../api'
import { Badge } from '../../components'
import { LoadError } from '../stage3/common'
import { AccountingColumns, AccountingFindingsPanel, AccountingShell, AccountingTabs, useAccountingJob, useAccountingView, type AccountingTab } from './common'
import { recogOutcome, type RecogOutcome } from './logicB'
import { ReceiptList } from './ReceiptList'
import { ReceiptReview } from './ReceiptReview'
import { PHONE_PHOTO_NOTE, ReceiptUpload } from './ReceiptUpload'

export { PHONE_PHOTO_NOTE }

type Tab = 'upload' | 'review' | 'list'
const TABS: ReadonlyArray<AccountingTab<Tab>> = [
  { id: 'upload', label: '올리기' },
  { id: 'review', label: '확인' },
  { id: 'list', label: '목록' },
]

export default function ReceiptsPage({ eventId }: { eventId: string }) {
  const st = useAccountingView<ReceiptsView>(eventId, api.getReceipts)
  const [tab, setTab] = useState<Tab>('upload')
  const [selected, setSelected] = useState<string | null>(null)
  const [recogError, setRecogError] = useState<unknown>(null)
  const [outcome, setOutcome] = useState<RecogOutcome | null>(null)
  // 인식 전 기록(전후 비교로 결과를 나눈다 — 인식 작업은 결과 경로가 없다)
  const before = useRef<{ ids: string[]; records: ReceiptRecord[] } | null>(null)

  const refresh = useCallback(async () => {
    await st.reload()
  }, [st.reload])

  const onRecogFinish = useCallback(
    async (_job: JobView) => {
      const v = await st.reload()
      const b = before.current
      if (v && b) setOutcome(recogOutcome(b.ids, b.records, v.records))
    },
    [st.reload],
  )
  const recogJob = useAccountingJob((j) => void onRecogFinish(j))

  const recognize = async (ids: string[]) => {
    setRecogError(null)
    setOutcome(null)
    before.current = { ids, records: st.data?.records ?? [] }
    try {
      recogJob.start(await api.recognizeReceipts(eventId, ids))
    } catch (e) {
      setRecogError(e)
    }
  }

  const review = (id: string) => {
    setSelected(id)
    setTab('review')
  }

  const v = st.data
  if (!v) {
    return (
      <AccountingShell eventId={eventId} module="receipts">
        {st.error ? <LoadError error={st.error} onRetry={() => void st.reload()} what="영수증 화면" stage={6} /> : <p className="muted">불러오는 중…</p>}
      </AccountingShell>
    )
  }

  const total = v.records.filter((r) => r.status !== 'excluded').length
  const confirmed = v.records.filter((r) => r.status === 'confirmed').length
  const current = v.records.find((r) => r.id === selected) ?? null

  return (
    <AccountingShell eventId={eventId} module="receipts" badges={<Badge tone="info">확정 {confirmed}/{total}</Badge>}>
      <AccountingColumns
        right={
          <AccountingFindingsPanel findings={v.findings} headingId="s6-receipts-findings-h" title="영수증 검사">
            {tab === 'review' && current && current.findings.length > 0 && (
              <p className="small muted">고른 영수증의 검사는 칸 아래에 따로 보입니다.</p>
            )}
          </AccountingFindingsPanel>
        }
      >
        <AccountingTabs tabs={TABS} value={tab} onChange={setTab} label="영수증 탭" idBase="s6-receipts">
          {tab === 'upload' && (
            <ReceiptUpload
              eventId={eventId}
              records={v.records}
              recogJob={recogJob}
              recogError={recogError}
              outcome={outcome}
              onRecognize={(ids) => void recognize(ids)}
              onChanged={() => void refresh()}
              onReview={review}
            />
          )}
          {tab === 'review' && (
            <ReceiptReview
              eventId={eventId}
              records={v.records}
              selected={selected}
              onSelect={setSelected}
              onChanged={() => void refresh()}
            />
          )}
          {tab === 'list' && <ReceiptList eventId={eventId} records={v.records} onReview={review} onChanged={() => void refresh()} />}
        </AccountingTabs>
      </AccountingColumns>
    </AccountingShell>
  )
}
