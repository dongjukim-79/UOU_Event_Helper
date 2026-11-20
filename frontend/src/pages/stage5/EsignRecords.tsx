// 전자서명 [서명] 탭(stage5-design 3-2·7-3 3 전자서명 [서명]): [서명 가져오기] → 대조 표(입력 이름·소속·시각·일치 상태·
// 소속 다름·서명 썸네일) → 고치기와 이력 → 당일 출석 반영(일치 건 후보 미리 체크 → [출석 반영], 명단 외 서명 → 현장 추가).
// - 서명 그림은 서버 PNG를 <img>로만 본다(esignSigUrl, no-store). 화면 상태 밖에 두지 않는다
// - 대조를 고치면 서버가 이전 값을 이력에 쌓고 '담당자 수정'으로 표시한다(값은 명단 id뿐)
// - 이 탭은 좁은 화면(행사 당일 태블릿)에서도 고칠 수 있다(7-3 6)
// - 대리·사칭은 기술로 막을 수 없다 — 사람이 거른다(security.md T4·T5)
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  emptyAttendee,
  errorMessage,
  ESIGN_MATCH_LABELS,
  ESIGN_MATCHES,
  esignSigUrl,
  isRosterConflict,
  purgeConfirmText,
  type Attendee,
  type EsignCheckinView,
  type EsignMatch,
  type EsignRecord,
  type EsignRecordsView,
  type JobView,
  type PurgeRemoteView,
  type RosterView,
} from '../../api'
import { Badge, InfoBox, newId } from '../../components'
import { AttendeeJobLine, ConfirmDialog, FindingList, type AttendeeJobState } from './common'
import {
  checkinMarks,
  filterRecords,
  hhmmKst,
  matchUpdateProblem,
  preselectCandidates,
  RECORD_FILTER_LABELS,
  recordFilterCounts,
  sortRecords,
  stampKst,
  type RecordFilter,
} from './logicB'

const ACCESS_LABELS: Record<EsignRecord['access'], string> = { shared: '공용 QR', personal: '개인 링크', kiosk: '현장 모드' }
const MATCH_TONE: Record<EsignMatch, 'ok' | 'warn' | 'plain' | 'danger'> = { matched: 'ok', check: 'warn', offlist: 'warn', dup: 'plain' }

export default function EsignRecords({
  eventId,
  records,
  recordsError,
  onReload,
  job,
  onStartJob,
  status,
  pageId,
}: {
  eventId: string
  records: EsignRecordsView | null
  recordsError: unknown
  onReload: () => void
  job: AttendeeJobState
  onStartJob: (j: JobView) => void
  status: string
  pageId: string
}) {
  const [roster, setRoster] = useState<RosterView | null>(null)
  const [filter, setFilter] = useState<RecordFilter>('all')
  const [editing, setEditing] = useState<string | null>(null)
  const [purge, setPurge] = useState(true)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dialog, setDialog] = useState(false)
  const [purging, setPurging] = useState(false)
  const [purged, setPurged] = useState<PurgeRemoteView | null>(null)

  const loadRoster = useCallback(async () => {
    try {
      setRoster(await api.getRoster(eventId))
    } catch {
      setRoster(null)
    }
  }, [eventId])
  useEffect(() => {
    void loadRoster()
  }, [loadRoster, records])

  const people = useMemo(() => new Map((roster?.attendees ?? []).map((a) => [a.id, a])), [roster])
  const running = !!job.job && job.active

  const startPull = async () => {
    setStarting(true)
    setError(null)
    try {
      onStartJob(await api.startEsignPull(eventId, { purge }))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setStarting(false)
    }
  }
  const purgeAll = async () => {
    setPurging(true)
    setError(null)
    try {
      setPurged(await api.purgeAttendeeRemote(eventId, 'esign', { all: true, confirm: purgeConfirmText(pageId) }))
      setDialog(false)
      onReload()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setPurging(false)
    }
  }

  const list = records ? sortRecords(filterRecords(records.records, filter)) : []
  const counts = records ? recordFilterCounts(records.records) : null

  return (
    <div>
      <section className="card" aria-labelledby="s5b-es-pull-h">
        <h3 id="s5b-es-pull-h" className="s5b-h3">
          서명 가져오기
        </h3>
        <p className="small muted">
          웹 앱에 모인 서명을 이 PC로 받아 명단과 대조합니다. 행사 중에도 눌러 볼 수 있습니다(자료·명찰 배부 확인용). 시험 제출은 대조에서 빠지고 [접수 열기]
          관문을 엽니다.
        </p>
        <label className="check">
          <input type="checkbox" checked={purge} onChange={(e) => setPurge(e.target.checked)} />
          가져온 서명은 구글 쪽에서 바로 지움(권장)
        </label>
        <div className="row-gap wrap">
          <button type="button" disabled={starting || running || status === 'draft'} onClick={() => void startPull()}>
            {starting ? '시작하는 중…' : '서명 가져오기'}
          </button>
          {status === 'draft' && <span className="small muted">페이지를 올린 뒤에 가져올 수 있습니다.</span>}
        </div>
        <AttendeeJobLine state={job} />
        {error && (
          <p className="small error-text" role="alert">
            {error}
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="s5b-es-table-h">
        <h3 id="s5b-es-table-h" className="s5b-h3">
          대조 결과
        </h3>
        {recordsError != null && !records && <p className="small error-text">{errorMessage(recordsError)}</p>}
        {records && records.records.length === 0 && <InfoBox>아직 가져온 서명이 없습니다.</InfoBox>}
        {records && records.records.length > 0 && counts && (
          <>
            <div className="s5b-filters" role="group" aria-label="대조 상태로 거르기">
              {(Object.keys(RECORD_FILTER_LABELS) as RecordFilter[]).map((k) => (
                <button key={k} type="button" className="secondary small-btn" aria-pressed={filter === k} disabled={k !== 'all' && counts[k] === 0} onClick={() => setFilter(k)}>
                  {RECORD_FILTER_LABELS[k]} {counts[k]}
                </button>
              ))}
            </div>
            {records.findings.length > 0 && <FindingList findings={records.findings} />}
            <div className="table-wrap">
              <table className="s5b-table s5b-sig-table">
                <thead>
                  <tr>
                    <th scope="col">서명</th>
                    <th scope="col">입력한 성명</th>
                    <th scope="col">입력한 소속·직위</th>
                    <th scope="col">시각</th>
                    <th scope="col">대조·명단 사람</th>
                    <th scope="col">
                      <span className="sr-only">고치기</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((r) => {
                    const who = r.attendee_id ? people.get(r.attendee_id) : undefined
                    return (
                      <RecordRow
                        key={r.rid}
                        eventId={eventId}
                        record={r}
                        who={who}
                        editing={editing === r.rid}
                        onEdit={() => setEditing(editing === r.rid ? null : r.rid)}
                        attendees={roster?.attendees ?? []}
                        onSaved={() => {
                          setEditing(null)
                          onReload()
                        }}
                      />
                    )
                  })}
                </tbody>
              </table>
            </div>
            <p className="small muted">
              공용 QR·현장 모드 서명은 정규화한 성명이 명단 안에서 한 사람에게만 맞으면 &lsquo;일치&rsquo;입니다(소속 표기가 달라도 일치, &lsquo;소속 다름&rsquo;만 표시).
              동명이인을 못 가르면 &lsquo;확인 필요&rsquo;, 없으면 &lsquo;명단 외&rsquo;. 같은 사람이 여러 번 서명하면 마지막이 대표이고 앞의 것은 &lsquo;중복&rsquo;입니다.
            </p>
          </>
        )}
      </section>

      <CheckinPanel eventId={eventId} records={records} onDone={onReload} />

      <section className="card" aria-labelledby="s5b-es-purge-h">
        <h3 id="s5b-es-purge-h" className="s5b-h3">
          구글 쪽 원본 지우기
        </h3>
        <p className="small muted">가져온 뒤에도 구글 쪽에 서명이 남아 있으면(가져오기 때 지우지 못했거나 끈 경우) 모두 지웁니다. 되돌릴 수 없습니다.</p>
        <button type="button" className="danger" disabled={!pageId || purging} onClick={() => setDialog(true)}>
          구글 쪽 서명 모두 지우기
        </button>
        {purged && (
          <p className="small">
            {purged.applicable ? (
              <>
                <Badge tone="ok">지움</Badge> {purged.deleted}건{purged.remaining !== null && ` · 남은 응답 ${purged.remaining}건`}
              </>
            ) : (
              '웹 앱을 쓰지 않은 행사라 지울 것이 없습니다.'
            )}
          </p>
        )}
      </section>
      <ConfirmDialog
        open={dialog}
        title="구글 쪽 서명을 모두 지울까요?"
        confirmLabel="모두 지우기"
        danger
        busy={purging}
        confirmPhrase={purgeConfirmText(pageId)}
        onConfirm={() => void purgeAll()}
        onCancel={() => setDialog(false)}
      >
        <p className="small">아직 가져오지 않은 서명도 함께 지워집니다. 먼저 [서명 가져오기]를 하세요.</p>
      </ConfirmDialog>
    </div>
  )
}

// ---- 대조 표 한 줄 + 고치기 -------------------------------------------------------------------

function RecordRow({
  eventId,
  record: r,
  who,
  editing,
  onEdit,
  attendees,
  onSaved,
}: {
  eventId: string
  record: EsignRecord
  who: Attendee | undefined
  editing: boolean
  onEdit: () => void
  attendees: Attendee[]
  onSaved: () => void
}) {
  const [broken, setBroken] = useState(false)
  return (
    <>
      <tr className={r.match === 'dup' ? 's5b-dim' : undefined}>
        <td>
          {broken ? (
            <span className="small muted">그림 없음</span>
          ) : (
            <img className="s5b-sig" src={esignSigUrl(eventId, r.rid)} alt={`${r.name} 서명`} loading="lazy" onError={() => setBroken(true)} />
          )}
        </td>
        <th scope="row">{r.name}</th>
        <td className="small">{[r.affiliation, r.position].filter(Boolean).join(' · ')}</td>
        <td className="small nowrap">
          {hhmmKst(r.signed_at)}
          <br />
          <span className="muted">{ACCESS_LABELS[r.access]}</span>
        </td>
        <td className="small">
          <Badge tone={MATCH_TONE[r.match]}>{ESIGN_MATCH_LABELS[r.match]}</Badge>
          {r.affiliation_differs && <Badge tone="plain">소속 다름</Badge>}
          {r.match_method === 'staff' && <Badge tone="info">담당자 수정</Badge>}
          {r.reflected && <Badge tone="ok">출석 반영됨</Badge>}
          <br />
          {who ? `→ ${who.name}${who.affiliation ? ` · ${who.affiliation}` : ''}` : r.attendee_id ? <span className="muted">명단에 없음</span> : ''}
        </td>
        <td>
          <button type="button" className="secondary small-btn" aria-expanded={editing} onClick={onEdit}>
            {editing ? '닫기' : '고치기'}
          </button>
        </td>
      </tr>
      {editing && (
        <tr className="s5b-edit-row">
          <td colSpan={6}>
            <MatchEditor eventId={eventId} record={r} attendees={attendees} onSaved={onSaved} />
          </td>
        </tr>
      )}
    </>
  )
}

function MatchEditor({ eventId, record: r, attendees, onSaved }: { eventId: string; record: EsignRecord; attendees: Attendee[]; onSaved: () => void }) {
  const [aid, setAid] = useState<string>(r.attendee_id ?? '')
  const [match, setMatch] = useState<EsignMatch>(r.match)
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const problem = matchUpdateProblem(match, aid || null)
  const needle = q.trim()
  const shown = attendees.filter((a) => a.id === aid || !needle || a.name.includes(needle) || a.affiliation.includes(needle)).slice(0, 200)
  const byId = new Map(attendees.map((a) => [a.id, a]))
  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.updateEsignRecord(eventId, r.rid, { attendee_id: aid || null, match })
      onSaved()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="s5b-match-edit">
      <p className="small muted">
        입력값: <strong>{r.name}</strong> {r.affiliation && `(${r.affiliation})`} — 고치면 이전 값이 이력에 남고 &lsquo;담당자 수정&rsquo;으로 표시됩니다. 서명부 PDF에서 입력값과 명단
        값이 다른 행은 ※로 표시됩니다.
      </p>
      <div className="s5b-match-grid">
        <label>
          명단에서 찾기
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="성명·소속 일부" />
        </label>
        <label>
          명단 사람
          <select value={aid} onChange={(e) => setAid(e.target.value)}>
            <option value="">(없음)</option>
            {shown.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
                {a.affiliation ? ` · ${a.affiliation}` : ''}
                {a.attendance === '불참' ? ' (사전 불참)' : ''}
              </option>
            ))}
          </select>
        </label>
        <label>
          대조 상태
          <select value={match} onChange={(e) => setMatch(e.target.value as EsignMatch)}>
            {ESIGN_MATCHES.map((m) => (
              <option key={m} value={m}>
                {ESIGN_MATCH_LABELS[m]}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="row-gap wrap">
        <button type="button" disabled={busy || !!problem} onClick={() => void save()}>
          {busy ? '저장하는 중…' : '대조 저장'}
        </button>
        {problem && <span className="small warn-text">{problem}</span>}
        {error && <span className="small error-text">{error}</span>}
      </div>
      {r.history.length > 0 && (
        <details>
          <summary>고친 이력 {r.history.length}건</summary>
          <ol className="small">
            {r.history.map((h, i) => (
              <li key={i}>
                {stampKst(h.at)}: {h.from_id ? byId.get(h.from_id)?.name ?? '(명단에 없음)' : '(없음)'} → {h.to_id ? byId.get(h.to_id)?.name ?? '(명단에 없음)' : '(없음)'} ·{' '}
                {ESIGN_MATCH_LABELS[h.match]}
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  )
}

// ---- 당일 출석 반영 ---------------------------------------------------------------------------

/**
 * 전자서명 → 당일 출석(stage5-design 3-2, 질문 15). 일치 건 중 아직 반영하지 않은 것을 후보로 미리 체크하고,
 * 사람이 확인해 [출석 반영]을 누르면 3단계 POST /roster/checkin으로 checked_in=true가 된다.
 * 명단 외 서명은 [현장 추가]로 고르면 onsite_source='esign'·onsite_rids로 따로 보낸다(출처 '전자서명').
 * 종이 서명부 반영까지 함께 보려면 명단 화면의 [당일 출석 반영]을 쓴다(두 갈래를 한 화면에서).
 */
function CheckinPanel({ eventId, records, onDone }: { eventId: string; records: EsignRecordsView | null; onDone: () => void }) {
  const [view, setView] = useState<EsignCheckinView | null>(null)
  const [roster, setRoster] = useState<RosterView | null>(null)
  const [picked, setPicked] = useState<Record<string, boolean>>({})
  const [onsite, setOnsite] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [done, setDone] = useState<number | null>(null)

  const load = useCallback(async () => {
    setError(null)
    try {
      const [v, r] = await Promise.all([api.esignCheckin(eventId), api.getRoster(eventId)])
      setView(v)
      setRoster(r)
      setPicked(preselectCandidates(v.candidates))
      setOnsite({})
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [eventId])
  useEffect(() => {
    void load()
  }, [load, records])

  if (!view || !roster) {
    return (
      <section className="card" aria-labelledby="s5b-es-ci-h">
        <h3 id="s5b-es-ci-h" className="s5b-h3">
          당일 출석 반영
        </h3>
        {error ? <p className="small error-text">{error}</p> : <p className="small muted">불러오는 중…</p>}
      </section>
    )
  }
  const people = new Map(roster.attendees.map((a) => [a.id, a]))
  const marks = checkinMarks(picked)
  const nPick = Object.keys(marks).length
  const adds = view.offlist.filter((o) => onsite[o.rid])

  const submit = async () => {
    setBusy(true)
    setError(null)
    setConflict(false)
    setDone(null)
    try {
      let v: RosterView | null = null
      if (nPick > 0) v = await api.rosterCheckin(eventId, { base_revision: roster.revision, checked_in: marks, onsite: [] })
      if (adds.length > 0) {
        v = await api.rosterCheckin(eventId, {
          base_revision: v?.revision ?? roster.revision,
          checked_in: {},
          onsite: adds.map((o) => ({ ...emptyAttendee(newId('a'), o.name.trim(), '참석자'), affiliation: o.affiliation.trim(), position: o.position.trim(), checked_in: true })),
          onsite_source: 'esign',
          onsite_rids: adds.map((o) => o.rid),
        })
      }
      if (v) setDone(v.counts['출석'] ?? 0)
      onDone()
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="s5b-es-ci-h">
      <h3 id="s5b-es-ci-h" className="s5b-h3">
        당일 출석 반영
      </h3>
      <p className="small muted">
        일치한 서명을 출석 후보로 미리 체크했습니다. 확인하고 [출석 반영]을 눌러야 명단의 당일 출석이 바뀝니다. 종이 서명부까지 함께 반영하려면{' '}
        <Link to={`/events/${encodeURIComponent(eventId)}/roster`}>명단 화면의 [당일 출석 반영]</Link>을 쓰세요.
      </p>
      {view.both > 0 && <p className="small warn-text">종이 서명부(출석 반영)와 전자서명 양쪽에 서명한 사람 {view.both}명 — 확인하세요.</p>}
      {view.candidates.length === 0 && view.offlist.length === 0 ? (
        <p className="small muted">반영할 서명이 없습니다.</p>
      ) : (
        <>
          {view.candidates.length > 0 && (
            <div className="table-wrap">
              <table className="s5b-table">
                <thead>
                  <tr>
                    <th scope="col">출석</th>
                    <th scope="col">명단 성명</th>
                    <th scope="col">소속</th>
                    <th scope="col">서명</th>
                  </tr>
                </thead>
                <tbody>
                  {view.candidates.map((c) => {
                    const a = people.get(c.attendee_id)
                    return (
                      <tr key={c.rid}>
                        <td>
                          <input
                            type="checkbox"
                            aria-label={`${a?.name ?? '명단 사람'} 출석 반영`}
                            checked={!!picked[c.attendee_id]}
                            onChange={(e) => setPicked((p) => ({ ...p, [c.attendee_id]: e.target.checked }))}
                          />
                        </td>
                        <th scope="row">{a?.name ?? <span className="muted">(명단에 없음)</span>}</th>
                        <td className="small">{a?.affiliation}</td>
                        <td className="small">
                          <Badge tone="ok">서명 {hhmmKst(c.signed_at)}</Badge>
                          {c.affiliation_differs && <Badge tone="plain">소속 다름</Badge>}
                          {c.already_checked_in && <Badge tone="warn">종이·전자 양쪽</Badge>}
                          {c.reflected && <Badge tone="info">반영됨</Badge>}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          {view.offlist.length > 0 && (
            <fieldset>
              <legend>명단 외 서명 → 현장 추가</legend>
              <p className="small muted">
                명단과 묶이지 않은 서명입니다. 본인이 맞고 명단에 없는 사람이면 골라 현장 추가합니다(출처 &lsquo;전자서명&rsquo;). 명단 사람과 같은 사람이면 위 대조
                표에서 [고치기]로 묶으세요.
              </p>
              <ul className="plain-list">
                {view.offlist.map((o) => (
                  <li key={o.rid}>
                    <label className="check">
                      <input type="checkbox" checked={!!onsite[o.rid]} onChange={(e) => setOnsite((m) => ({ ...m, [o.rid]: e.target.checked }))} />
                      <span>
                        {o.name} {o.affiliation && <span className="muted small">({o.affiliation})</span>} <span className="muted small">{hhmmKst(o.signed_at)}</span>{' '}
                        {o.match === 'check' && <Badge tone="warn">확인 필요</Badge>}
                        {o.suggested_id && people.get(o.suggested_id) && <span className="small muted"> 후보: {people.get(o.suggested_id)!.name}</span>}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </fieldset>
          )}
          <div className="row-gap wrap">
            <button type="button" disabled={busy || (nPick === 0 && adds.length === 0)} onClick={() => void submit()}>
              {busy ? '반영하는 중…' : `출석 반영(${nPick}명${adds.length ? ` + 현장 추가 ${adds.length}명` : ''})`}
            </button>
            {done !== null && (
              <span className="small">
                <Badge tone="ok">반영함</Badge> 실제 참석 {done}명
              </span>
            )}
          </div>
        </>
      )}
      {view.findings.length > 0 && <FindingList findings={view.findings} />}
      {conflict && (
        <p className="small error-text" role="alert">
          다른 곳에서 명단을 먼저 바꿨습니다.{' '}
          <button type="button" className="secondary small-btn" onClick={() => void load()}>
            다시 불러오기
          </button>
        </p>
      )}
      {error && (
        <p className="small error-text" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
