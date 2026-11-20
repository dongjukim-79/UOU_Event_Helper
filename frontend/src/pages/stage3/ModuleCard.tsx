// 행사 화면의 3단계 모듈 카드(stage3-design 7-3 1). ModuleView.screen으로 열 화면을 고른다(moduleScreenPath).
// 쓰는 행사에서 열린 모듈이면 요약을 한 번 읽는다 — 이름·연락처 같은 값은 보이지 않고 숫자·표시만 보인다.
//   명단: 구분별 인원, 오류·주의 개수 / 인쇄·자리배치: 오류·주의 / 주차: 대상·등록 수, 명단 바뀜(주차 자체 판정)
// 바뀜 문구는 산출물 목록의 바뀜 항목(ArtifactView.changes)을 그대로 쓴다 — 인쇄 화면 띠와 같은 문구라 화면 응답과 합치지 않는다.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  ATTENDEE_CATEGORIES,
  moduleScreenPath,
  type ArtifactView,
  type Finding,
  type ModuleView,
} from '../../api'
import { Badge } from '../../components'
import { cardText } from '../../components/changeLogic'
import { formatDateKo } from '../../format'
import { countFindings, formatStamp } from './common'
import './stage3.css'

interface Summary {
  findings: Finding[]
  lines: string[] // 숫자 줄('내빈 3 · 참석자 40')
  parkingWarn: string | null // 주차만: 대상 확정 뒤 차량번호 바뀜(주차는 바뀜 항목 밖 — 등록 기록으로 따로 본다)
  status: string | null // 상단 배지 글('명단 42명', '출력함')
}

async function loadSummary(eventId: string, m: ModuleView): Promise<Summary | null> {
  switch (m.screen) {
    case 'roster': {
      const r = await api.getRoster(eventId)
      const by = ATTENDEE_CATEGORIES.map((c) => [c, r.attendees.filter((a) => a.category === c).length] as const).filter(
        ([, n]) => n > 0,
      )
      return {
        findings: r.findings,
        lines: by.length ? [by.map(([c, n]) => `${c} ${n}`).join(' · ')] : [],
        parkingWarn: null,
        status: r.attendees.length ? `${r.attendees.length}명` : null,
      }
    }
    case 'print':
    case 'seating': {
      const module = m.screen === 'seating' ? 'seating' : m.id
      if (module !== 'nameplate' && module !== 'signin_paper' && module !== 'seating') return null
      const p = await api.getPrint(eventId, module)
      return {
        findings: p.findings,
        lines: p.last_export ? [`마지막 출력 ${formatStamp(p.last_export)}`] : [],
        parkingWarn: null,
        status: p.last_export ? '출력함' : null,
      }
    }
    case 'parking': {
      const p = await api.getParking(eventId)
      const targets = p.targets.targets.filter((t) => !t.excluded).length
      const lines = [`대상 ${targets}대 · 등록 ${p.registered.length}대`]
      if (p.consent_unknown > 0) lines.push(`동의 확인 안 됨 ${p.consent_unknown}명`)
      return {
        findings: p.findings,
        lines,
        parkingWarn: p.roster_changed ? '명단 바뀜(대상 확정 뒤 차량번호가 바뀜)' : null,
        status: p.running_job ? '실행 중' : null,
      }
    }
    default:
      return null
  }
}

export default function Stage3ModuleCard({
  eventId,
  m,
  artifacts,
  inUse,
}: {
  eventId: string
  m: ModuleView
  artifacts: ArtifactView[]
  inUse: boolean
}) {
  const [sum, setSum] = useState<Summary | null>(null)
  const href = m.implemented ? moduleScreenPath(eventId, m) : null

  useEffect(() => {
    if (!m.implemented || !inUse) {
      setSum(null)
      return
    }
    let alive = true
    loadSummary(eventId, m)
      .then((s) => {
        if (alive) setSum(s)
      })
      .catch(() => {
        if (alive) setSum(null) // 요약을 못 읽어도 카드와 [열기]는 보인다
      })
    return () => {
      alive = false
    }
  }, [eventId, m, inUse])

  const { errors, cautions } = countFindings(sum?.findings ?? [])
  const headId = `s3-card-${m.id}`
  const stale = cardText(artifacts.map((a) => a.changes))

  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`} role="group" aria-labelledby={headId}>
      <div className="module-head">
        <strong id={headId}>{m.name}</strong>
        {!m.implemented ? (
          <Badge tone="plain">{m.stage}단계 예정</Badge>
        ) : sum?.status ? (
          <Badge tone="info">{sum.status}</Badge>
        ) : (
          <Badge tone="ok">사용 가능</Badge>
        )}
      </div>
      {(!sum || !m.implemented) && m.description && <p className="small muted">{m.description}</p>}
      {sum && (
        <>
          {sum.lines.length > 0 && (
            <div className="s3-counts small">
              {sum.lines.map((l) => (
                <span key={l}>{l}</span>
              ))}
            </div>
          )}
          <div className="row-gap wrap small">
            {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
            {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
          </div>
        </>
      )}
      {stale && (
        <p className="small warn-text">
          <Badge tone="warn">바뀜</Badge> {stale}
        </p>
      )}
      {sum?.parkingWarn && (
        <p className="small warn-text">
          <Badge tone="warn">바뀜</Badge> {sum.parkingWarn}
        </p>
      )}
      {!sum &&
        artifacts.map((a) => (
          <p key={a.created_at + a.module_id} className="small muted">
            산출물 {a.files.length}개 · {formatDateKo(a.created_at)}
          </p>
        ))}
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

/**
 * 행사 화면의 개인정보 기한 알림(GET …/privacy/alerts, 값 없음)과 [개인정보 보관·삭제] 링크.
 * 명단을 쓰는 모듈이 하나도 열리지 않았으면(404) 아무것도 그리지 않는다.
 */
export function PrivacyAlertCard({ eventId, enabled }: { eventId: string; enabled: boolean }) {
  const [alerts, setAlerts] = useState<string[] | null>(null)
  useEffect(() => {
    if (!enabled) {
      setAlerts(null)
      return
    }
    let alive = true
    api
      .getPrivacyAlerts(eventId)
      .then((a) => {
        if (alive) setAlerts(a)
      })
      .catch(() => {
        if (alive) setAlerts(null)
      })
    return () => {
      alive = false
    }
  }, [eventId, enabled])
  if (!enabled || alerts === null) return null
  return (
    <section className={`card${alerts.length > 0 ? ' focus' : ''}`} aria-labelledby="privacy-h">
      <h2 id="privacy-h">개인정보</h2>
      {alerts.length === 0 ? (
        <p className="small muted">지금 처리할 삭제 기한이 없습니다.</p>
      ) : (
        <ul className="s3-alerts small">
          {alerts.map((a) => (
            <li key={a} className="warn-text">
              {a}
            </li>
          ))}
        </ul>
      )}
      <Link className="button secondary small-btn" to={`/events/${encodeURIComponent(eventId)}/privacy`}>
        개인정보 보관·삭제
      </Link>
    </section>
  )
}
