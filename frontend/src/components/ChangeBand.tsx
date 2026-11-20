// 모듈 화면의 바뀜 띠 하나(docs/changes-design.md 2장). 항목 문구를 그대로 그리고, 처방 단추는 화면에 처리 함수가
// 있는 것만 무거운 순으로 둔다. 일부만 푸는 처방은 무엇이 풀리는지 짧게 붙인다. 카드는 이 띠가 아니라 cardText를 쓴다.
import { useEffect } from 'react'
import type { Changes, Remedy } from '../api'
import { Badge } from '../components'
import { bandButtons, hasChanges } from './changeLogic'

export function ChangeBand({
  changes,
  actions,
  busy = false,
  blocked = {},
}: {
  changes: Changes | null | undefined
  actions: Partial<Record<Remedy, () => void>>
  busy?: boolean // 작업 중이면 단추를 모두 막는다
  blocked?: Partial<Record<Remedy, string | null>> // 처방별로 막는 이유(예: '원고를 먼저 저장하세요') — 값이 있으면 막고 title로 보인다
}) {
  const { buttons, missing } = changes ? bandButtons(changes, actions) : { buttons: [], missing: [] }
  const missingKey = missing.join(',')
  useEffect(() => {
    // 백엔드 처방 능력표와 화면 처리 함수가 어긋남 — 단추를 빼고 개발 중에만 알린다
    if (import.meta.env.DEV && missingKey) console.error(`바뀜 띠: 처리 함수 없는 처방 ${missingKey}`)
  }, [missingKey])
  if (!changes || !hasChanges(changes)) return null
  return (
    <div className="notice notice-info change-band" role="note">
      {changes.items.length > 0 && (
        <p>
          <Badge tone="warn">바뀜</Badge> {changes.items.map((i) => i.text).join(' · ')}
        </p>
      )}
      {changes.note && <p className="small">{changes.note}</p>}
      {buttons.length > 0 && (
        <div className="notice-actions row-gap wrap">
          {buttons.map((b, i) => {
            const why = blocked[b.remedy] ?? null
            return (
              <button
                key={b.remedy}
                type="button"
                className={i === 0 ? 'small-btn' : 'secondary small-btn'}
                disabled={busy || !!why}
                title={why ?? undefined}
                onClick={() => actions[b.remedy]?.()}
              >
                {b.label}
                {b.partial && <span className="change-band-partial"> ({b.partial})</span>}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
