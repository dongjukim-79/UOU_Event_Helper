// 행사 화면의 6단계 회계 모듈 카드(stage6-design 7-3 2). ModuleView.screen === 'accounting'이면 EventPage가 이 카드를 쓴다.
// 쓰는 행사에서 열린 모듈이면 보기를 한 번 읽어 영수증 '확정 n/N'과 오류·주의 수를 띄운다.
// 카드는 보기만 읽고 작업을 내지 않는다. 상호·금액 같은 값은 카드에 늘어놓지 않는다.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, isAccountingModule, moduleScreenPath, type AccountingModule, type Finding, type ModuleView } from '../../api'
import { Badge } from '../../components'
import { countFindings } from '../stage3/common'
import './stage6.css'

interface CardSummary {
  line: string
  findings: Finding[]
}

/** 모듈 보기 → 카드 한 줄. 서버 응답 모양은 api.ts 타입 그대로. */
export async function loadAccountingCard(eventId: string, _module: AccountingModule): Promise<CardSummary> {
  // 회계 모듈은 영수증 하나다
  const v = await api.getReceipts(eventId)
  const confirmed = v.records.filter((r) => r.status === 'confirmed').length
  return { line: `확정 ${confirmed}/${v.records.length}`, findings: v.findings }
}

export default function AccountingModuleCard({ eventId, m, inUse }: { eventId: string; m: ModuleView; inUse: boolean }) {
  const [sum, setSum] = useState<CardSummary | null>(null)
  const href = m.implemented ? moduleScreenPath(eventId, m) : null

  useEffect(() => {
    if (!m.implemented || !inUse || !isAccountingModule(m.id)) {
      setSum(null)
      return
    }
    let alive = true
    loadAccountingCard(eventId, m.id)
      .then((s) => {
        if (alive) setSum(s)
      })
      .catch(() => {
        if (alive) setSum(null) // 못 읽어도(모듈 닫힘 404 등) 카드와 [열기]는 보인다
      })
    return () => {
      alive = false
    }
  }, [eventId, m, inUse])

  const { errors, cautions } = countFindings((sum?.findings ?? []).filter((f) => f.level !== '정보'))
  const headId = `s6-card-${m.id}`
  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`} role="group" aria-labelledby={headId}>
      <div className="module-head">
        <strong id={headId}>{m.name}</strong>
        {!m.implemented ? <Badge tone="plain">{m.stage}단계 예정</Badge> : <Badge tone="ok">사용 가능</Badge>}
      </div>
      {(!sum || !m.implemented) && m.description && <p className="small muted">{m.description}</p>}
      {sum && (
        <div className="s6-card-lines small">
          <span>{sum.line}</span>
          {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
          {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
        </div>
      )}
      {href && (
        <div className="row-gap wrap">
          <Link className="button secondary small-btn" to={href} aria-label={`${m.name} 열기`}>
            열기
          </Link>
        </div>
      )}
    </div>
  )
}
