import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, errorMessage, type EventSummary, type SkippedFolder, type TrashedEvent } from '../api'
import { Badge, ErrorBox } from '../components'
import { formatDateKo, formatDDay, timePart } from '../format'

export default function EventListPage() {
  const [events, setEvents] = useState<EventSummary[] | null>(null)
  const [skipped, setSkipped] = useState<SkippedFolder[]>([])
  const [error, setError] = useState<string | null>(null)
  const [trash, setTrash] = useState<TrashedEvent[]>([])
  const [restoring, setRestoring] = useState<string | null>(null)
  const [restoreErr, setRestoreErr] = useState<string | null>(null)
  const navigate = useNavigate()
  const [folderErr, setFolderErr] = useState<string | null>(null)

  const openFolder = async (folder: string) => {
    setFolderErr(null)
    try {
      const r = await api.openFolder({ folder })
      if (!r.ok) setFolderErr(r.error ?? '폴더를 열지 못했습니다.')
    } catch (e) {
      setFolderErr(errorMessage(e))
    }
  }

  const load = useCallback(() => {
    api
      .listEvents()
      .then((r) => {
        setEvents([...r.events].sort((a, b) => a.starts_at.localeCompare(b.starts_at)))
        setSkipped(r.skipped ?? [])
      })
      .catch((e) => setError(errorMessage(e)))
    api
      .listTrash()
      .then(setTrash)
      .catch(() => setTrash([]))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const restore = async (folder: string) => {
    setRestoring(folder)
    setRestoreErr(null)
    try {
      const r = await api.restoreEvent(folder)
      if (r.event_id) navigate(`/events/${encodeURIComponent(r.event_id)}`)
      else load()
    } catch (e) {
      setRestoreErr(errorMessage(e))
    } finally {
      setRestoring(null)
    }
  }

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
          <strong>읽지 못한 행사 {broken.length}건:</strong> 행사 정보 파일이 손상됐습니다. 폴더를 열어 확인하거나, 다른 PC의 사본으로 바꿔
          넣으세요.
          <ul className="plain-list">
            {broken.map((s) => (
              <li key={s.folder} className="row-gap wrap broken-row">
                <span>{s.folder}</span>
                <button type="button" className="secondary small-btn" onClick={() => void openFolder(s.folder)}>
                  폴더 열기
                </button>
                <details className="small">
                  <summary>자세히</summary>
                  {s.reason}
                </details>
              </li>
            ))}
          </ul>
          {folderErr && <p className="small error-text">{folderErr}</p>}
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
                    <div className="small muted">{ev.kind}</div>
                    {ev.new_drafts && ev.new_drafts.length > 0 && (
                      <div className="small">
                        <Badge tone="info">새 초안 있음</Badge> {ev.new_drafts.join(', ')}
                      </div>
                    )}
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
      {events && events.length > 0 && (
        <p className="small muted">행사를 복제하려면 행사를 열고 위쪽의 [복제해 새 행사]를, 지우려면 맨 아래 '위험 구역'의 [행사 지우기]를 누르세요.</p>
      )}
      {trash.length > 0 && (
        <details className="card trash-list">
          <summary>지운 행사 ({trash.length})</summary>
          <p className="small muted">
            지운 행사는 행사 폴더 안 '지운 행사' 폴더에 그대로 있습니다. [되돌리기]를 누르면 목록으로 돌아옵니다. 아주 없애려면 그 폴더에서 직접
            지우세요.
          </p>
          {restoreErr && <ErrorBox message={restoreErr} />}
          <ul className="plain-list">
            {trash.map((t) => (
              <li key={t.folder} className="row-gap wrap">
                <span>
                  {t.title ?? t.folder}
                  {t.starts_at && <span className="small muted"> · {formatDateKo(t.starts_at)}</span>}
                </span>
                <button type="button" className="secondary small-btn" disabled={restoring !== null} onClick={() => void restore(t.folder)}>
                  {restoring === t.folder ? '되돌리는 중…' : '되돌리기'}
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
