// 행사 화면의 5단계 참석자 페이지 모듈 카드(stage5-design 7-3 2). ModuleView.screen === 'attendee'면 EventPage가 이 카드를 쓴다.
// 쓰는 행사에서 열린 모듈이면 화면 응답을 한 번 읽어 접수 상태·구글 쪽 남은 응답 수(마지막으로 본 값)·오류·주의 수를 띄운다.
// 바뀜은 산출물 목록의 바뀜 항목(cardText) 그대로다.
// 카드는 웹 앱을 부르지 않는다([새로 보기]는 화면 안에서만, 질문 11).
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  isAttendeePageModule,
  moduleScreenPath,
  type ArtifactView,
  type AttendeePageView,
  type ModuleView,
} from '../../api'
import { Badge } from '../../components'
import { cardText } from '../../components/changeLogic'
import { formatDateKo } from '../../format'
import { countFindings } from '../stage3/common'
import { PageStatusBadge } from './common'
import { EVENT_PAGE_STATUS_LABELS, eventPageStatusTone } from './eventPageLogic'

export default function AttendeeModuleCard({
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
  const [view, setView] = useState<AttendeePageView | null>(null)
  const href = m.implemented ? moduleScreenPath(eventId, m) : null

  useEffect(() => {
    if (!m.implemented || !inUse || !isAttendeePageModule(m.id)) {
      setView(null)
      return
    }
    let alive = true
    api
      .getAttendeePage(eventId, m.id)
      .then((v) => {
        if (alive) setView(v)
      })
      .catch(() => {
        if (alive) setView(null) // 못 읽어도(모듈 닫힘 404 등) 카드와 [열기]는 보인다
      })
    return () => {
      alive = false
    }
  }, [eventId, m, inUse])

  const { errors, cautions } = countFindings(view?.findings ?? [])
  const headId = `s5-card-${m.id}`
  // 바뀜은 산출물 목록의 바뀜 항목 문구 그대로 — 화면 띠와 같은 판정(app.changes, 올린 페이지도 목록에 든다)
  const changed = cardText(artifacts.map((a) => a.changes))

  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`} role="group" aria-labelledby={headId}>
      <div className="module-head">
        <strong id={headId}>{m.name}</strong>
        {!m.implemented ? (
          <Badge tone="plain">{m.stage}단계 예정</Badge>
        ) : view && m.id === 'event_page' ? (
          // 소개 페이지는 응답을 받지 않아 '접수 중' 대신 소개 화면과 같은 글(준비·시험 중·공개 중·닫힘(안내만))
          <Badge tone={eventPageStatusTone(view.status)}>{EVENT_PAGE_STATUS_LABELS[view.status]}</Badge>
        ) : view ? (
          <PageStatusBadge status={view.status} />
        ) : (
          <Badge tone="ok">사용 가능</Badge>
        )}
      </div>
      {(!view || !m.implemented) && m.description && <p className="small muted">{m.description}</p>}
      {view && (
        <>
          <div className="s5-card-lines small">
            {view.remote_count != null && (   // 소개 페이지(event_page)는 응답이 없어 칸이 없다
              <span>
                구글 쪽 남은 응답 {view.remote_count > 0 ? <Badge tone="warn">{view.remote_count}건</Badge> : '0건'}
                <span className="muted"> (마지막으로 본 값)</span>
              </span>
            )}
            {view.imported > 0 && <span>가져온 응답 {view.imported}건</span>}
            {view.running_job && <Badge tone="info">작업 중</Badge>}
          </div>
          <div className="row-gap wrap small">
            {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
            {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
          </div>
        </>
      )}
      {changed && (
        <p className="small warn-text">
          <Badge tone="warn">바뀜</Badge> {changed}
        </p>
      )}
      {!view &&
        artifacts.map((a) => (
          <p key={a.created_at + a.module_id} className="small muted">
            페이지 올림 · {formatDateKo(a.created_at)}{/* 참석자 페이지의 산출물 목록 줄은 올린 기록(created_at = published_at)이다 */}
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
