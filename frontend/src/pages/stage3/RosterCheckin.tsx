// 당일 출석 반영(stage3-design 2-10) — 명단 화면 안의 모드. 화면 갈래 A.
// 서명부 순서(명단 순)대로 출석·당일 불참을 체크하고, 서명부 빈 행에 손으로 쓴 현장 추가자를 넣는다.
// 서명부 스캔본은 이 컴퓨터의 파일을 화면에만 띄워 사람이 보며 체크한다(올리지 않음, OCR·AI 판독 없음).
// 반영하면 실제 참석 인원이 명단 요약에 보이고, 사후형 보도자료의 실제 참석 인원이 비어 있으면 서버가 채운다.
// 5단계(stage5-design 3-2, 질문 15): 전자서명 모듈이 열려 있으면 '전자서명' 열에 일치 건을 보이고 미확인이면 출석
// 후보로 미리 체크한다(사람이 [출석 반영]을 눌러야 바뀜). 명단 외 서명은 [현장 추가]로 넣고 출처는 '전자서명'.
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ATTENDEE_CATEGORIES,
  api,
  emptyAttendee,
  errorMessage,
  isRosterConflict,
  type Attendee,
  type AttendeeCategory,
  type EsignCheckinView,
  type RosterView,
} from '../../api'
import { Badge, ErrorBox, InfoBox, newId } from '../../components'
import { ConflictBox } from './common'

interface Onsite {
  key: string
  name: string
  affiliation: string
  position: string
  category: AttendeeCategory
  rid?: string // 명단 외 전자서명에서 넣은 줄(onsite_source='esign')
}

const hhmm = (iso: string) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false })
}

export default function RosterCheckin({
  eventId,
  roster,
  onDone,
  onClose,
  onReloadRoster,
}: {
  eventId: string
  roster: RosterView
  onDone: (v: RosterView) => void
  onClose: () => void
  onReloadRoster: () => void
}) {
  const [marks, setMarks] = useState<Record<string, boolean | null>>(() =>
    Object.fromEntries(roster.attendees.map((a) => [a.id, a.checked_in])),
  )
  const [showAbsent, setShowAbsent] = useState(false)
  const [onsite, setOnsite] = useState<Onsite[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [done, setDone] = useState<number | null>(null)
  const [scan, setScan] = useState<{ url: string; pdf: boolean } | null>(null)
  const [esign, setEsign] = useState<EsignCheckinView | null>(null)

  // 전자서명 후보(모듈이 닫혀 있거나 서명이 없으면 열을 숨긴다). 미확인인 일치 건만 출석 후보로 미리 체크
  useEffect(() => {
    let live = true
    api
      .esignCheckin(eventId)
      .then((v) => {
        if (!live) return
        setEsign(v)
        setMarks((m) => {
          const next = { ...m }
          for (const c of v.candidates) if (!c.reflected && (next[c.attendee_id] ?? null) === null) next[c.attendee_id] = true
          return next
        })
      })
      .catch(() => live && setEsign(null))
    return () => {
      live = false
    }
  }, [eventId, roster.revision])
  const esignBy = useMemo(() => new Map((esign?.candidates ?? []).map((c) => [c.attendee_id, c])), [esign])
  const usedRids = new Set(onsite.map((o) => o.rid).filter(Boolean))

  // 명단을 다시 읽으면(충돌 뒤) 저장된 출석으로 다시 맞춘다 — 고른 것은 남긴다
  useEffect(() => {
    setMarks((m) => {
      const next: Record<string, boolean | null> = {}
      for (const a of roster.attendees) next[a.id] = a.id in m ? m[a.id] : a.checked_in
      return next
    })
  }, [roster])

  // 띄운 스캔본 주소는 화면을 떠날 때 푼다
  useEffect(() => () => {
    if (scan) URL.revokeObjectURL(scan.url)
  }, [scan])

  const people = useMemo(
    () => roster.attendees.filter((a) => showAbsent || a.attendance !== '불참'),
    [roster.attendees, showAbsent],
  )

  const saved = useMemo(() => new Map(roster.attendees.map((a) => [a.id, a.checked_in])), [roster.attendees])
  const changes: Record<string, boolean> = {}
  for (const [aid, v] of Object.entries(marks)) {
    if (v !== null && saved.has(aid) && saved.get(aid) !== v) changes[aid] = v
  }
  const nChanges = Object.keys(changes).length
  const validOnsite = onsite.filter((o) => o.name.trim())
  const present = Object.values(marks).filter((v) => v === true).length + validOnsite.length
  const absent = Object.values(marks).filter((v) => v === false).length
  const unknown = people.filter((a) => marks[a.id] === null || marks[a.id] === undefined).length

  const setAllVisible = (v: boolean) =>
    setMarks((m) => {
      const next = { ...m }
      for (const a of people) if (next[a.id] === null || next[a.id] === undefined) next[a.id] = v
      return next
    })

  const submit = async () => {
    if (onsite.some((o) => !o.name.trim() && (o.affiliation || o.position))) {
      setError('현장 추가자의 성명이 비었습니다.')
      return
    }
    setBusy(true)
    setError(null)
    setConflict(false)
    try {
      const toAttendee = (o: Onsite): Attendee => ({
        ...emptyAttendee(newId('a'), o.name.trim(), o.category),
        affiliation: o.affiliation.trim(),
        position: o.position.trim(),
        checked_in: true,
      })
      const paper = validOnsite.filter((o) => !o.rid)
      const signed = validOnsite.filter((o) => o.rid)
      // 출처가 다르면 두 번 보낸다(종이 → '현장 서명부', 전자서명 → '전자서명')
      let v: RosterView | null = null
      if (nChanges > 0 || paper.length > 0 || signed.length === 0) {
        v = await api.rosterCheckin(eventId, {
          base_revision: roster.revision,
          checked_in: changes,
          onsite: paper.map(toAttendee),
        })
      }
      if (signed.length > 0) {
        v = await api.rosterCheckin(eventId, {
          base_revision: v?.revision ?? roster.revision,
          checked_in: {},
          onsite: signed.map(toAttendee),
          onsite_source: 'esign',
          onsite_rids: signed.map((o) => o.rid ?? null),
        })
      }
      if (!v) return
      setOnsite([])
      setDone(v.counts['출석'] ?? 0)
      onDone(v)
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const pickScan = (f: File | null) => {
    if (scan) URL.revokeObjectURL(scan.url)
    setScan(f ? { url: URL.createObjectURL(f), pdf: f.type === 'application/pdf' || /\.pdf$/i.test(f.name) } : null)
  }

  return (
    <section className="card rs-checkin" aria-labelledby="rs-checkin-h">
      <div className="rs-import-head">
        <h2 id="rs-checkin-h">당일 출석 반영</h2>
        <button type="button" className="secondary small-btn" onClick={onClose} disabled={busy}>
          명단으로 돌아가기
        </button>
      </div>
      <p className="small muted">
        서명부 연번 순서(명단 순)대로 출석·당일 불참을 고르세요. 사전 참석 의사(참석 여부)는 그대로 두고 당일 실제 출석만 따로 적습니다. 한 번 고른
        출석은 &lsquo;미확인&rsquo;으로 되돌릴 수 없고 출석·불참 사이로만 바꿀 수 있습니다.
      </p>

      {error && <ErrorBox message={error} />}
      {conflict && (
        <ConflictBox
          onReload={() => {
            setConflict(false)
            onReloadRoster()
          }}
        />
      )}
      {done !== null && (
        <InfoBox>
          반영했습니다. 실제 참석 인원 <strong>{done}명</strong>. 사후형 보도자료의 실제 참석 인원이 비어 있었으면 이 값으로 채웠습니다(
          <Link to={`/events/${encodeURIComponent(eventId)}/docs/press`}>보도자료 열기</Link>).
        </InfoBox>
      )}

      <div className="rs-checkin-layout">
        <div className="rs-checkin-main">
          <div className="row-gap wrap rs-checkin-bar">
            <Badge tone="ok">출석 {present}</Badge>
            <Badge tone="warn">당일 불참 {absent}</Badge>
            <Badge tone="plain">미확인 {unknown}</Badge>
            <label className="check">
              <input type="checkbox" checked={showAbsent} onChange={(e) => setShowAbsent(e.target.checked)} />
              사전 불참도 보기
            </label>
            <button type="button" className="secondary small-btn" onClick={() => setAllVisible(true)}>
              미확인 모두 출석
            </button>
          </div>

          <div className="table-wrap">
            <table className="rs-checkin-table">
              <thead>
                <tr>
                  <th scope="col" className="num">
                    연번
                  </th>
                  <th scope="col">성명</th>
                  <th scope="col">소속·직위</th>
                  {esign && <th scope="col">전자서명</th>}
                  <th scope="col">당일 출석</th>
                </tr>
              </thead>
              <tbody>
                {people.map((a, i) => {
                  const v = marks[a.id] ?? null
                  return (
                    <tr key={a.id} className={v === true ? 'rs-in' : v === false ? 'rs-out' : undefined}>
                      <td className="num">{i + 1}</td>
                      <th scope="row">
                        {a.name}
                        {a.attendance === '불참' && (
                          <>
                            {' '}
                            <Badge tone="plain">사전 불참</Badge>
                          </>
                        )}
                      </th>
                      <td className="small">{[a.affiliation, a.position].filter(Boolean).join(' · ')}</td>
                      {esign && (
                        <td className="small">
                          {esignBy.get(a.id) ? (
                            <>
                              <Badge tone="ok">서명 {hhmm(esignBy.get(a.id)!.signed_at)}</Badge>
                              {esignBy.get(a.id)!.affiliation_differs && <Badge tone="plain">소속 다름</Badge>}
                              {esignBy.get(a.id)!.already_checked_in && <Badge tone="warn">종이·전자 양쪽</Badge>}
                            </>
                          ) : (
                            ''
                          )}
                        </td>
                      )}
                      <td>
                        <div className="rs-seg" role="radiogroup" aria-label={`${a.name} 당일 출석`}>
                          {([true, false] as const).map((b) => (
                            <label key={String(b)} className={`rs-seg-opt${v === b ? ' on' : ''}`}>
                              <input
                                type="radio"
                                name={`rs-ci-${a.id}`}
                                checked={v === b}
                                onChange={() => setMarks((m) => ({ ...m, [a.id]: b }))}
                              />
                              {b ? '출석' : '불참'}
                            </label>
                          ))}
                        </div>
                      </td>
                    </tr>
                  )
                })}
                {people.length === 0 && (
                  <tr>
                    <td colSpan={esign ? 5 : 4} className="muted small">
                      명단이 비었습니다.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {esign && esign.offlist.length > 0 && (
            <fieldset>
              <legend>명단 외 전자서명</legend>
              <p className="small muted">
                명단과 묶이지 않은 서명입니다(명단 외·확인 필요). 본인이 맞으면 [현장 추가]로 넣고, 출처는 &lsquo;전자서명&rsquo;으로 남습니다.
                명단 사람과 같은 사람이면 전자서명 화면에서 대조를 고치세요.
              </p>
              <ul className="plain-list">
                {esign.offlist.map((o) => (
                  <li key={o.rid} className="row-gap wrap">
                    <span>
                      {o.name} {o.affiliation && <span className="muted small">({o.affiliation})</span>}{' '}
                      <span className="muted small">{hhmm(o.signed_at)}</span>
                    </span>
                    {o.match === 'check' && <Badge tone="warn">확인 필요</Badge>}
                    <button
                      type="button"
                      className="secondary small-btn"
                      disabled={usedRids.has(o.rid)}
                      onClick={() =>
                        setOnsite((l) => [
                          ...l,
                          { key: newId('o'), name: o.name, affiliation: o.affiliation, position: o.position, category: '참석자', rid: o.rid },
                        ])
                      }
                    >
                      현장 추가
                    </button>
                  </li>
                ))}
              </ul>
            </fieldset>
          )}

          <fieldset>
            <legend>현장 추가자(서명부 빈 행에 손으로 쓴 사람)</legend>
            <p className="small muted">출석으로 넣습니다. 출처는 &lsquo;현장 서명부&rsquo;로 남습니다.</p>
            {onsite.length > 0 && (
              <div className="table-wrap">
                <table className="edit-table">
                  <thead>
                    <tr>
                      <th scope="col">성명</th>
                      <th scope="col">소속</th>
                      <th scope="col">직위</th>
                      <th scope="col">구분</th>
                      <th scope="col">
                        <span className="sr-only">빼기</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {onsite.map((o) => {
                      const set = (patch: Partial<Onsite>) =>
                        setOnsite((l) => l.map((x) => (x.key === o.key ? { ...x, ...patch } : x)))
                      return (
                        <tr key={o.key}>
                          <td>
                            <input aria-label="현장 추가자 성명" value={o.name} onChange={(e) => set({ name: e.target.value })} />
                            {o.rid && <Badge tone="plain">전자서명</Badge>}
                          </td>
                          <td>
                            <input aria-label="현장 추가자 소속" value={o.affiliation} onChange={(e) => set({ affiliation: e.target.value })} />
                          </td>
                          <td>
                            <input aria-label="현장 추가자 직위" value={o.position} onChange={(e) => set({ position: e.target.value })} />
                          </td>
                          <td>
                            <select
                              aria-label="현장 추가자 구분"
                              value={o.category}
                              onChange={(e) => set({ category: e.target.value as AttendeeCategory })}
                            >
                              {ATTENDEE_CATEGORIES.map((c) => (
                                <option key={c}>{c}</option>
                              ))}
                            </select>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="secondary small-btn"
                              onClick={() => setOnsite((l) => l.filter((x) => x.key !== o.key))}
                            >
                              빼기
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <button
              type="button"
              className="secondary small-btn"
              onClick={() =>
                setOnsite((l) => [...l, { key: newId('o'), name: '', affiliation: '', position: '', category: '참석자' }])
              }
            >
              현장 추가자 한 줄 더하기
            </button>
          </fieldset>

          <div className="actions sticky-actions">
            <span className="small muted">
              바뀐 출석 {nChanges}명 · 현장 추가 {validOnsite.length}명
            </span>
            <button type="button" disabled={busy || (nChanges === 0 && validOnsite.length === 0)} onClick={() => void submit()}>
              {busy ? '반영하는 중…' : '출석 반영'}
            </button>
          </div>
        </div>

        <aside className="rs-scan" aria-label="서명부 스캔본 보기">
          <h3>서명부 스캔본 보기</h3>
          <p className="small muted">이 컴퓨터의 스캔 파일을 이 화면에만 띄웁니다. 올리거나 저장하지 않습니다.</p>
          <input type="file" accept="image/*,.pdf" aria-label="서명부 스캔본 파일" onChange={(e) => pickScan(e.target.files?.[0] ?? null)} />
          {scan &&
            (scan.pdf ? (
              <iframe className="rs-scan-view" src={scan.url} title="서명부 스캔본" />
            ) : (
              <img className="rs-scan-view" src={scan.url} alt="서명부 스캔본" />
            ))}
        </aside>
      </div>
    </section>
  )
}
