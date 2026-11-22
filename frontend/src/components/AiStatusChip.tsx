// 위쪽 막대 상태 칩 하나: 'AI 준비됨 / AI 확인 필요 / 진행 중 N건'. 누르면 설정의 AI 칸으로.
// 값은 GET /api/ai/status — 설정·마지막 연결 시험 기록·진행 중 작업 수만 본다(앱을 열 때 AI 프로그램을 새로 부르지 않는다).
import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { api, type AiStatus } from '../api'
import { aiChip } from '../aiSettingsLogic'
import { AI_STATUS_EVENT } from '../ProviderEditor'

const BUSY_POLL_MS = 15_000 // 진행 중일 때만 가끔 다시 본다(끝나면 멈춤)

export function AiStatusChip({ refreshKey }: { refreshKey?: unknown }) {
  const location = useLocation()
  const [status, setStatus] = useState<AiStatus | null>(null)
  const [tick, setTick] = useState(0)

  useEffect(() => {
    const again = () => setTick((n) => n + 1)
    window.addEventListener(AI_STATUS_EVENT, again)
    return () => window.removeEventListener(AI_STATUS_EVENT, again)
  }, [])

  useEffect(() => {
    let alive = true
    api
      .aiStatus()
      .then((s) => {
        if (alive) setStatus(s)
      })
      .catch(() => {
        if (alive) setStatus(null) // 못 받으면 칩을 그리지 않는다(화면 오류로 보이지 않게)
      })
    return () => {
      alive = false
    }
  }, [location.pathname, refreshKey, tick])

  const busy = (status?.active_jobs ?? 0) > 0
  useEffect(() => {
    if (!busy) return
    const t = window.setTimeout(() => setTick((n) => n + 1), BUSY_POLL_MS)
    return () => window.clearTimeout(t)
  }, [busy, status])

  const chip = aiChip(status)
  if (!chip) return null
  return (
    <Link to="/settings" state={{ focus: 'ai' }} className={`ai-chip ai-chip-${chip.tone}`} title={chip.title} aria-label={`${chip.text} — ${chip.title}`}>
      {chip.text}
    </Link>
  )
}
