import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, errorMessage, type EventSummary, type SkippedFolder } from '../api'
import { Badge, ErrorBox } from '../components'
import { formatDateKo, formatDDay, timePart } from '../format'

export default function EventListPage() {
  const [events, setEvents] = useState<EventSummary[] | null>(null)
  const [skipped, setSkipped] = useState<SkippedFolder[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api
      .listEvents()
      .then((r) => {
        setEvents([...r.events].sort((a, b) => a.starts_at.localeCompare(b.starts_at)))
        setSkipped(r.skipped ?? [])
      })
      .catch((e) => setError(errorMessage(e)))
  }, [])

  const needsUpdate = skipped.filter((s) => s.needs_update)
  const broken = skipped.filter((s) => !s.needs_update)

  return (
    <div className="page">
      <div className="page-head">
        <h1>행사 목록</h1>
        <Link className="button" to="/events/new">
          새 행사 만들기
        </Link>
      </div>
      {error && <ErrorBox message={error} />}
      {needsUpdate.length > 0 && (
        <div className="notice notice-error" role="alert">
          <strong>앱 업데이트 필요:</strong> 더 새 버전의 앱에서 저장한 행사 {needsUpdate.length}건을 이 앱이 읽지 못해 목록에서
          뺐습니다. 행사 파일은 그대로 있습니다. 앱을 최신 버전으로 업데이트하세요.
          <ul>
            {needsUpdate.map((s) => (
              <li key={s.folder}>{s.folder}</li>
            ))}
          </ul>
        </div>
      )}
      {broken.length > 0 && (
        <div className="notice notice-error" role="alert">
          <strong>읽지 못한 행사 폴더 {broken.length}건:</strong> event.json을 확인하세요.
          <ul>
            {broken.map((s) => (
              <li key={s.folder}>
                {s.folder} — {s.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      {!error && !events && <p className="muted">불러오는 중…</p>}
      {events && events.length === 0 && (
        <div className="card empty">
          <p>아직 행사가 없습니다.</p>
          <Link className="button" to="/events/new">
            첫 행사 만들기
          </Link>
        </div>
      )}
      {events && events.length > 0 && (
        <div className="table-wrap">
          <table className="list stack">
            <thead>
              <tr>
                <th scope="col">행사명</th>
                <th scope="col">날짜</th>
                <th scope="col">D-day</th>
                <th scope="col">다음 할 일</th>
              </tr>
            </thead>
            <tbody>
              {events.map((ev) => (
                <tr key={ev.id} className={ev.d_day < 0 ? 'past' : undefined}>
                  <td className="stack-title" data-label="행사명">
                    <Link to={`/events/${encodeURIComponent(ev.id)}`}>{ev.title}</Link>
                    <div className="small muted">
                      {ev.kind} · {ev.folder}
                    </div>
                  </td>
                  <td className="nowrap" data-label="날짜">
                    {formatDateKo(ev.starts_at)} {timePart(ev.starts_at)}
                  </td>
                  <td className="nowrap" data-label="D-day">
                    <Badge tone={ev.d_day < 0 ? 'plain' : ev.d_day <= 7 ? 'warn' : 'info'}>{formatDDay(ev.d_day)}</Badge>
                    {ev.d_day < 0 && <span className="small muted"> 끝남</span>}
                  </td>
                  <td data-label="다음 할 일">{ev.next_task ?? <span className="muted">없음</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
