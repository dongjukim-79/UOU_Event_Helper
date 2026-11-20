// 행사 화면의 회고 모듈 카드(stage7-design 6-3). ModuleView.screen === 'retro'이면 EventPage가 이 카드를 쓴다.
// 쓰는 행사에서 열린 모듈이면 보기를 한 번 읽어 상태(메모·확정)와 항목 수만 띄운다. 항목 글·붙여 넣은 의견은 카드에 늘어놓지 않는다.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, moduleScreenPath, type ModuleView, type RetroView } from '../../api'
import { Badge } from '../../components'

export default function RetroModuleCard({ eventId, m, inUse }: { eventId: string; m: ModuleView; inUse: boolean }) {
  const [sum, setSum] = useState<{ state: string; items: number } | null>(null)
  const href = m.implemented ? moduleScreenPath(eventId, m) : null

  useEffect(() => {
    if (!m.implemented || !inUse) {
      setSum(null)
      return
    }
    let alive = true
    api
      .getRetro(eventId)
      .then((v: RetroView) => {
        if (alive) setSum({ state: v.record.state, items: v.record.items.length })
      })
      .catch(() => {
        if (alive) setSum(null) // 못 읽어도(모듈 닫힘 404 등) 카드와 [열기]는 보인다
      })
    return () => {
      alive = false
    }
  }, [eventId, m, inUse])

  const headId = `s7-card-${m.id}`
  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`} role="group" aria-labelledby={headId}>
      <div className="module-head">
        <strong id={headId}>{m.name}</strong>
        {!m.implemented ? <Badge tone="plain">{m.stage}단계 예정</Badge> : <Badge tone="ok">사용 가능</Badge>}
      </div>
      {(!sum || !m.implemented) && m.description && <p className="small muted">{m.description}</p>}
      {sum && (
        <div className="s7-status small">
          <Badge tone={sum.state === '확정' ? 'ok' : 'plain'}>{sum.state}</Badge>
          <span>항목 {sum.items}개</span>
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
