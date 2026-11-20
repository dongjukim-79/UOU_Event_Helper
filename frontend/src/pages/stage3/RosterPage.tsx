// 명단 화면 /events/:id/roster (stage3-design 7-3 2·3, 2-3·2-4·2-10) — 화면 갈래 A.
// 표 편집(구분·소개 그룹·참석 여부·표지·명패 여부, 자세히: 영문 성명·연락처·차량번호·명패 문안·동의 3목적·비고·연결 끊기),
// 의전 순서 끌어 놓기(▲▼ 단추도), 오른쪽 검사 판(누르면 그 행으로), [파일 가져오기](RosterImport),
// [시나리오로 내빈 보내기], [선택한 사람에게 안내](→ /notice, 고른 id는 router state `{ attendeeIds }`로 — 주소에 넣지 않음),
// [당일 출석 반영](RosterCheckin), 행 삭제(기본 '불참으로', [명단에서 지우기]는 저장 때 서버가 묘비로 남김), 공유 폴더 경고 띠.
// 명단 값은 화면 상태에만 둔다 — localStorage·주소(URL)·console에 남기지 않는다.
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  ATTENDANCES,
  ATTENDEE_CATEGORIES,
  CONSENTS,
  CONSENT_PURPOSES,
  INTRO_GROUPS,
  PLATE_TEXTS,
  api,
  consentFor,
  emptyAttendee,
  errorMessage,
  isRosterConflict,
  nameplateDefault,
  type Attendance,
  type Attendee,
  type AttendeeCategory,
  type Consent,
  type Finding,
  type IntroGroup,
  type PlateText,
  type RosterView,
} from '../../api'
import { Badge, ErrorBox, InfoBox, newId } from '../../components'
import { ConflictBox, FindingCounts, LoadError, SharedFolderWarning, Stage3Page, formatStamp, useLoad } from './common'
import RosterCheckin from './RosterCheckin'
import RosterImport from './RosterImport'
import {
  addGuestsToOrder,
  addToOrder,
  blankNameRows,
  fieldLabel,
  moveInOrder,
  orderList,
  parseTags,
  removeFromOrder,
  sameAttendees,
} from './rosterUtil'
import './roster.css'

type Mode = 'edit' | 'import' | 'checkin'
type CatFilter = 'all' | AttendeeCategory

export default function RosterPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const roster = useLoad(() => api.getRoster(id), [id])
  const v = roster.data

  const [draft, setDraft] = useState<Attendee[] | null>(null)
  const [mode, setMode] = useState<Mode>('edit')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [info, setInfo] = useState<string | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [filter, setFilter] = useState<CatFilter>('all')
  const [query, setQuery] = useState('')
  const [flash, setFlash] = useState<string | null>(null)
  const [busyScenario, setBusyScenario] = useState(false)

  // 서버 값이 새로 오면 고침 초안을 그 값으로 맞춘다
  useEffect(() => {
    if (v) setDraft(v.attendees)
  }, [v])

  const people = draft ?? v?.attendees ?? []
  const dirty = !!v && !!draft && !sameAttendees(draft, v.attendees)

  // 저장하지 않은 고침이 있으면 창을 닫을 때 묻는다
  useEffect(() => {
    if (!dirty) return
    const h = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [dirty])

  // 검사 판에서 고른 행을 잠깐 강조
  useEffect(() => {
    if (!flash) return
    const t = setTimeout(() => setFlash(null), 2500)
    return () => clearTimeout(t)
  }, [flash])

  const accept = (nv: RosterView) => {
    roster.setData(nv)
    setDraft(nv.attendees)
    setSelected((s) => s.filter((x) => nv.attendees.some((a) => a.id === x)))
  }

  const reloadAll = async () => {
    setConflict(false)
    setError(null)
    const nv = await roster.reload()
    if (nv) setDraft(nv.attendees)
  }

  const update = (aid: string, patch: Partial<Attendee>) =>
    setDraft((d) => (d ?? []).map((a) => (a.id === aid ? { ...a, ...patch } : a)))

  const save = async () => {
    if (!v || !draft) return
    const blanks = blankNameRows(draft)
    if (blanks.length) {
      setError(`성명이 빈 행이 있습니다(${blanks.join(', ')}행). 성명을 적거나 그 행을 지우세요.`)
      setFilter('all')
      setQuery('')
      const first = draft[blanks[0] - 1]
      setTimeout(() => document.querySelector<HTMLInputElement>(`#rs-row-${first.id} input[aria-label$="성명"]`)?.focus(), 0)
      return
    }
    setSaving(true)
    setError(null)
    setInfo(null)
    try {
      const nv = await api.saveRoster(id, { base_revision: v.revision, attendees: draft })
      accept(nv)
      setInfo('저장했습니다.')
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else setError(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const addRow = () => {
    const a = emptyAttendee(newId('a'))
    setDraft((d) => [...(d ?? []), a])
    setOpenId(a.id)
    setFilter('all')
    setQuery('')
    setFlash(a.id)
  }

  const removeRow = (a: Attendee) => {
    const msg =
      `${a.name || '이 사람'}을(를) 명단에서 지울까요?\n` +
      '저장하면 값 없는 삭제 표시(묘비)만 남고, 같은 파일을 다시 가져와도 기본으로 다시 넣지 않습니다.\n' +
      '오지 않는 사람이면 [불참으로]를 쓰세요.'
    if (!window.confirm(msg)) return
    setDraft((d) => (d ?? []).filter((x) => x.id !== a.id))
    setSelected((s) => s.filter((x) => x !== a.id))
    if (openId === a.id) setOpenId(null)
  }

  const toScenario = async () => {
    if (!v) return
    const n = v.attendees.filter((a) => (a.category === '내빈' || a.category === '발표자') && a.attendance !== '불참').length
    if (
      !window.confirm(
        `내빈·발표자 ${n}명을 의전 순서대로 시나리오 내빈 칸으로 보냅니다. 이미 연결된 사람은 번호와 역할을 그대로 둡니다. 보낼까요?`,
      )
    )
      return
    setBusyScenario(true)
    setError(null)
    setInfo(null)
    try {
      await api.rosterToScenario(id)
      const nv = await roster.reload()
      if (nv) setDraft(nv.attendees)
      setInfo('시나리오 내빈 칸을 명단에서 채웠습니다.')
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else setError(errorMessage(e))
    } finally {
      setBusyScenario(false)
    }
  }

  const goNotice = () => {
    navigate(`/events/${encodeURIComponent(id)}/notice`, { state: { attendeeIds: selected } })
  }

  const jumpTo = (f: Finding) => {
    if (!v || !f.line) return
    const target = v.attendees[f.line - 1]
    if (!target || !people.some((a) => a.id === target.id)) return
    setFilter('all')
    setQuery('')
    setFlash(target.id)
    setTimeout(() => scrollToRow(target.id), 0)
  }

  const visible = useMemo(() => {
    const q = query.trim()
    return people
      .map((a, i) => ({ a, i }))
      .filter(({ a }) => (filter === 'all' || a.category === filter) && (!q || a.name.includes(q) || a.affiliation.includes(q) || a.position.includes(q)))
  }, [people, filter, query])

  const openPerson = openId ? (people.find((a) => a.id === openId) ?? null) : null
  const sel = new Set(selected)
  const allVisibleSelected = visible.length > 0 && visible.every(({ a }) => sel.has(a.id))
  const counts = v?.counts ?? {}

  return (
    <Stage3Page
      eventId={id}
      title="참석자 명단"
      badges={
        v && (
          <>
            <Badge tone="plain">{v.attendees.length}명</Badge>
            {(counts['출석'] ?? 0) > 0 && <Badge tone="info">당일 출석 {counts['출석']}명</Badge>}
            <FindingCounts findings={v.findings} />
            {dirty && <Badge tone="warn">저장 안 함</Badge>}
          </>
        )
      }
      actions={
        v &&
        mode === 'edit' && (
          <>
            <button type="button" className="secondary" disabled={dirty} title={dirty ? '먼저 저장하세요' : undefined} onClick={() => setMode('import')}>
              파일 가져오기
            </button>
            <button type="button" className="secondary" disabled={dirty} title={dirty ? '먼저 저장하세요' : undefined} onClick={() => setMode('checkin')}>
              당일 출석 반영
            </button>
            <Link className="button secondary" to={`/events/${encodeURIComponent(id)}/privacy`}>
              개인정보 보관·삭제
            </Link>
          </>
        )
      }
    >
      {roster.error != null && !v && <LoadError error={roster.error} onRetry={() => void roster.reload()} what="명단" />}
      {v && <SharedFolderWarning show={v.shared_folder_warning} />}
      {error && <ErrorBox message={error} />}
      {conflict && <ConflictBox onReload={() => void reloadAll()} />}
      {info && <InfoBox>{info}</InfoBox>}

      {v && mode === 'import' && (
        <RosterImport
          eventId={id}
          roster={v}
          onDone={(nv) => {
            accept(nv)
            setMode('edit')
            setInfo('명단에 반영했습니다. 원본 사본은 지웠습니다.')
          }}
          onClose={() => setMode('edit')}
          onReloadRoster={() => void reloadAll()}
        />
      )}

      {v && mode === 'checkin' && (
        <RosterCheckin
          eventId={id}
          roster={v}
          onDone={(nv) => accept(nv)}
          onClose={() => setMode('edit')}
          onReloadRoster={() => void reloadAll()}
        />
      )}

      {v && draft && mode === 'edit' && (
        <div className="rs-layout">
          <section className="card rs-main" aria-labelledby="rs-table-h">
            <h2 id="rs-table-h" className="sr-only">
              명단 표
            </h2>
            <Summary counts={counts} />

            <div className="row-gap wrap rs-toolbar">
              <label>
                구분
                <select value={filter} onChange={(e) => setFilter(e.target.value as CatFilter)}>
                  <option value="all">전체</option>
                  {ATTENDEE_CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="rs-search">
                찾기
                <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="성명·소속·직위" />
              </label>
              <button type="button" className="secondary small-btn" onClick={addRow}>
                한 사람 더하기
              </button>
            </div>

            {people.length === 0 ? (
              <div className="rs-empty">
                <p>명단이 비었습니다. 구글폼 응답·부서에서 받은 명단 파일을 가져오거나 한 사람씩 더하세요.</p>
                <button type="button" onClick={() => setMode('import')}>
                  파일 가져오기
                </button>
              </div>
            ) : (
              <div className="table-wrap">
                <table className="rs-table">
                  <thead>
                    <tr>
                      <th scope="col" className="rs-c-sel">
                        <input
                          type="checkbox"
                          aria-label="보이는 사람 모두 고르기"
                          checked={allVisibleSelected}
                          onChange={(e) => {
                            const ids = visible.map(({ a }) => a.id)
                            setSelected((s) => (e.target.checked ? [...new Set([...s, ...ids])] : s.filter((x) => !ids.includes(x))))
                          }}
                        />
                      </th>
                      <th scope="col" className="num">
                        행
                      </th>
                      <th scope="col">성명</th>
                      <th scope="col">구분</th>
                      <th scope="col">소속</th>
                      <th scope="col">직위</th>
                      <th scope="col">참석</th>
                      <th scope="col">명패</th>
                      <th scope="col">표지</th>
                      <th scope="col" className="num">
                        순서
                      </th>
                      <th scope="col">
                        <span className="sr-only">동작</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map(({ a, i }) => (
                      <RosterRow
                        key={a.id}
                        a={a}
                        row={i + 1}
                        isNew={!v.attendees.some((x) => x.id === a.id)}
                        open={openId === a.id}
                        flash={flash === a.id}
                        selected={sel.has(a.id)}
                        onSelect={(on) => setSelected((s) => (on ? [...s, a.id] : s.filter((x) => x !== a.id)))}
                        onToggle={() => setOpenId((o) => (o === a.id ? null : a.id))}
                        onChange={(patch) => update(a.id, patch)}
                      />
                    ))}
                    {visible.length === 0 && (
                      <tr>
                        <td colSpan={11} className="small muted">
                          조건에 맞는 사람이 없습니다.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}

            {openPerson && (
              <section className="rs-detail-card" aria-labelledby="rs-detail-h">
                <div className="rs-import-head">
                  <h3 id="rs-detail-h">
                    {openPerson.name || '(성명 없음)'} — 자세히
                  </h3>
                  <button type="button" className="secondary small-btn" onClick={() => setOpenId(null)}>
                    닫기
                  </button>
                </div>
                <RowDetail
                  a={openPerson}
                  onChange={(patch) => update(openPerson.id, patch)}
                  onOrder={(on) => setDraft((d) => (on ? addToOrder(d ?? [], openPerson.id) : removeFromOrder(d ?? [], openPerson.id)))}
                  onRemove={() => removeRow(openPerson)}
                />
              </section>
            )}

            <div className="actions sticky-actions rs-save-bar">
              {error && (
                <p className="small error-text rs-bar-error" role="alert">
                  {error}
                </p>
              )}
              <div className="row-gap wrap rs-sel-actions">
                <span className="small muted">고른 사람 {selected.length}명</span>
                <button
                  type="button"
                  className="secondary small-btn"
                  disabled={selected.length === 0}
                  onClick={() => setDraft((d) => (d ?? []).map((a) => (sel.has(a.id) ? { ...a, attendance: '참석' as Attendance } : a)))}
                >
                  참석으로
                </button>
                <button
                  type="button"
                  className="secondary small-btn"
                  disabled={selected.length === 0}
                  onClick={() => setDraft((d) => (d ?? []).map((a) => (sel.has(a.id) ? { ...a, attendance: '불참' as Attendance } : a)))}
                >
                  불참으로
                </button>
                <button
                  type="button"
                  className="secondary small-btn"
                  disabled={selected.length === 0 || dirty}
                  title={dirty ? '먼저 저장하세요' : undefined}
                  onClick={goNotice}
                >
                  선택한 사람에게 안내
                </button>
              </div>
              <div className="row-gap wrap">
                <button
                  type="button"
                  className="secondary"
                  disabled={dirty || busyScenario}
                  title={dirty ? '먼저 저장하세요' : undefined}
                  onClick={() => void toScenario()}
                >
                  {busyScenario ? '보내는 중…' : '시나리오로 내빈 보내기'}
                </button>
                {dirty && (
                  <button type="button" className="secondary" disabled={saving} onClick={() => setDraft(v.attendees)}>
                    고침 버리기
                  </button>
                )}
                <button type="button" disabled={!dirty || saving} onClick={() => void save()}>
                  {saving ? '저장하는 중…' : '저장'}
                </button>
              </div>
            </div>

            <Sources view={v} />
          </section>
          <aside className="rs-side" aria-label="검사·의전 순서">
            <RosterFindings findings={v.findings} onJump={jumpTo} stale={dirty} />
            <OrderPanel people={people} onChange={setDraft} />
          </aside>
        </div>
      )}
    </Stage3Page>
  )
}

/** 표 안의 그 사람 행이 화면 가운데 오게 창을 세로로만 굴린다(표의 가로 위치는 두고). */
function scrollToRow(aid: string) {
  const el = document.getElementById(`rs-row-${aid}`)
  if (!el) return
  const r = el.getBoundingClientRect()
  window.scrollTo({ top: window.scrollY + r.top - window.innerHeight / 2 + r.height / 2, behavior: 'smooth' })
}

// ---- 요약 ---------------------------------------------------------------------------------

function Summary({ counts }: { counts: Record<string, number> }) {
  const parts: Array<[string, number]> = [
    ...ATTENDEE_CATEGORIES.map((c): [string, number] => [c, counts[c] ?? 0]),
    ...ATTENDANCES.map((c): [string, number] => [c, counts[c] ?? 0]),
  ]
  const present = counts['출석'] ?? 0
  const noShow = counts['당일 불참'] ?? 0
  return (
    <div className="s3-counts rs-summary" aria-label="명단 요약">
      <span>
        전체 <strong>{counts['전체'] ?? 0}</strong>명
      </span>
      {parts
        .filter(([, n]) => n > 0)
        .map(([k, n]) => (
          <span key={k} className="small">
            {k} {n}
          </span>
        ))}
      {(present > 0 || noShow > 0) && (
        <span className="small">
          실제 참석 <strong>{present}</strong>명{noShow > 0 ? ` · 당일 불참 ${noShow}` : ''}
        </span>
      )}
    </div>
  )
}

// ---- 한 사람 행 -----------------------------------------------------------------------------

function RosterRow({
  a,
  row,
  isNew,
  open,
  flash,
  selected,
  onSelect,
  onToggle,
  onChange,
}: {
  a: Attendee
  row: number
  isNew: boolean
  open: boolean
  flash: boolean
  selected: boolean
  onSelect: (on: boolean) => void
  onToggle: () => void
  onChange: (patch: Partial<Attendee>) => void
}) {
  const plateDefault = nameplateDefault({ ...a, nameplate: null })
  const label = a.name || `${row}행`
  const cls = [a.attendance === '불참' ? 'rs-absent' : '', flash ? 'rs-flash' : '', open ? 'rs-open' : ''].filter(Boolean).join(' ')
  return (
    <>
      <tr id={`rs-row-${a.id}`} className={cls || undefined}>
        <td className="rs-c-sel">
          <input type="checkbox" aria-label={`${label} 고르기`} checked={selected} onChange={(e) => onSelect(e.target.checked)} />
        </td>
        <td className="num small">{isNew ? <Badge tone="info">새</Badge> : row}</td>
        <td>
          <input
            aria-label={`${row}행 성명`}
            className={a.name.trim() ? undefined : 'rs-invalid'}
            value={a.name}
            onChange={(e) => onChange({ name: e.target.value })}
          />
        </td>
        <td>
          <select aria-label={`${label} 구분`} value={a.category} onChange={(e) => onChange({ category: e.target.value as AttendeeCategory })}>
            {ATTENDEE_CATEGORIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </td>
        <td className="rs-c-aff">
          <input aria-label={`${label} 소속`} value={a.affiliation} onChange={(e) => onChange({ affiliation: e.target.value })} />
        </td>
        <td className="rs-c-pos">
          <input aria-label={`${label} 직위`} value={a.position} onChange={(e) => onChange({ position: e.target.value })} />
        </td>
        <td>
          <select aria-label={`${label} 참석 여부`} value={a.attendance} onChange={(e) => onChange({ attendance: e.target.value as Attendance })}>
            {ATTENDANCES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </td>
        <td className="rs-c-plate">
          <select
            aria-label={`${label} 명패 여부`}
            value={a.nameplate === null ? 'default' : a.nameplate ? 'on' : 'off'}
            onChange={(e) => onChange({ nameplate: e.target.value === 'default' ? null : e.target.value === 'on' })}
          >
            <option value="default">기본({plateDefault ? '만듦' : '안 만듦'})</option>
            <option value="on">만듦</option>
            <option value="off">안 만듦</option>
          </select>
        </td>
        <td>
          <TagsInput label={`${label} 표지`} tags={a.tags} onChange={(tags) => onChange({ tags })} />
        </td>
        <td className="num">{a.precedence ?? <span className="muted">—</span>}</td>
        <td>
          <button
            type="button"
            className="secondary small-btn"
            aria-expanded={open}
            onClick={() => {
              onToggle()
              if (!open) setTimeout(() => document.getElementById('rs-detail-h')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 0)
            }}
          >
            {open ? '접기' : '자세히'}
          </button>
        </td>
      </tr>
    </>
  )
}

function TagsInput({ label, tags, onChange }: { label: string; tags: string[]; onChange: (t: string[]) => void }) {
  const joined = tags.join(', ')
  const [text, setText] = useState(joined)
  useEffect(() => setText(joined), [joined])
  return (
    <input
      aria-label={label}
      className="rs-tags"
      value={text}
      placeholder="예: 오찬"
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        const next = parseTags(text)
        if (next.join(', ') !== joined) onChange(next)
        else setText(joined)
      }}
    />
  )
}

function RowDetail({
  a,
  onChange,
  onOrder,
  onRemove,
}: {
  a: Attendee
  onChange: (patch: Partial<Attendee>) => void
  onOrder: (on: boolean) => void
  onRemove: () => void
}) {
  const label = a.name || '이 사람'
  return (
    <div className="rs-detail">
      <div className="grid-3 rs-grid">
        <label>
          영문 성명
          <input value={a.name_en} onChange={(e) => onChange({ name_en: e.target.value })} />
        </label>
        <label>
          소개 그룹(시나리오)
          <select value={a.intro_group} onChange={(e) => onChange({ intro_group: e.target.value as IntroGroup })}>
            {INTRO_GROUPS.map((g) => (
              <option key={g}>{g}</option>
            ))}
          </select>
        </label>
        <label>
          명패 문안
          <select
            value={a.plate_text ?? ''}
            onChange={(e) => onChange({ plate_text: e.target.value ? (e.target.value as PlateText) : null })}
          >
            <option value="">기본(명패 설정)</option>
            {PLATE_TEXTS.map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </label>
        <label>
          휴대전화
          <input type="tel" inputMode="tel" value={a.phone} onChange={(e) => onChange({ phone: e.target.value })} placeholder="010-0000-0000" />
        </label>
        <label>
          이메일
          <input type="email" value={a.email} onChange={(e) => onChange({ email: e.target.value })} />
        </label>
        <label>
          차량번호
          <input value={a.car_plate} onChange={(e) => onChange({ car_plate: e.target.value })} placeholder="12가3456" />
        </label>
      </div>

      <fieldset className="rs-consent">
        <legend>목적별 동의</legend>
        <div className="grid-3 rs-grid">
          {CONSENT_PURPOSES.map((p) => (
            <label key={p}>
              {p === '수집' ? '명단 수집·이용' : p === '연락' ? '안내 연락' : '주차업체 입력'}
              <select
                value={consentFor(a, p)}
                onChange={(e) => onChange({ consent: { ...a.consent, [p]: e.target.value as Consent } })}
              >
                {CONSENTS.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <p className="hint">연락·주차업체가 미동의이면 연락처·차량번호를 지우세요(다른 근거가 없으면 검사 판에 주의가 뜹니다).</p>
      </fieldset>

      <label>
        비고
        <textarea rows={2} value={a.note} onChange={(e) => onChange({ note: e.target.value })} />
        <span className="hint">주민등록번호·계좌·학번 같은 값은 적지 마세요.</span>
      </label>

      <div className="row-gap wrap rs-detail-meta">
        {a.seat && <Badge tone="plain">좌석 {a.seat}</Badge>}
        {a.checked_in === true && <Badge tone="ok">당일 출석</Badge>}
        {a.checked_in === false && <Badge tone="warn">당일 불참</Badge>}
        {a.edited.length > 0 && (
          <span className="small muted">화면에서 고친 칸: {a.edited.map(fieldLabel).join(', ')} (다시 가져와도 덮지 않음)</span>
        )}
      </div>

      <div className="row-gap wrap rs-detail-actions">
        {a.precedence === null ? (
          <button type="button" className="secondary small-btn" onClick={() => onOrder(true)}>
            의전 순서에 넣기
          </button>
        ) : (
          <button type="button" className="secondary small-btn" onClick={() => onOrder(false)}>
            의전 순서에서 빼기({a.precedence}번)
          </button>
        )}
        {a.guest_no !== null && (
          <>
            <label className="check">
              <input type="checkbox" checked={a.send_affiliation} onChange={(e) => onChange({ send_affiliation: e.target.checked })} />
              외부 AI에 소속도 보냄
            </label>
            <button
              type="button"
              className="secondary small-btn"
              onClick={() => {
                if (window.confirm(`시나리오 내빈 ${a.guest_no}번과의 연결을 끊을까요? 끊으면 시나리오에서 직접 고칩니다.`)) onChange({ guest_no: null })
              }}
            >
              시나리오 연결 끊기(내빈 {a.guest_no}번)
            </button>
          </>
        )}
        <span className="rs-spacer" />
        {a.attendance !== '불참' && (
          <button type="button" className="secondary small-btn" onClick={() => onChange({ attendance: '불참' })}>
            불참으로
          </button>
        )}
        <button type="button" className="danger small-btn" onClick={onRemove}>
          {label} 명단에서 지우기
        </button>
      </div>
    </div>
  )
}

// ---- 오른쪽: 검사 판 ---------------------------------------------------------------------------

function RosterFindings({ findings, onJump, stale }: { findings: Finding[]; onJump: (f: Finding) => void; stale: boolean }) {
  const sorted = [...findings].sort((x, y) => (x.level === y.level ? 0 : x.level === '오류' ? -1 : 1))
  return (
    <section className="card" aria-labelledby="rs-findings-h">
      <h2 id="rs-findings-h">명단 검사</h2>
      <div className="s3-badges">
        <FindingCounts findings={findings} />
      </div>
      {stale && <p className="small warn-text">저장한 명단 기준입니다. 저장하면 다시 검사합니다.</p>}
      {sorted.length === 0 ? (
        <p className="small muted">걸린 것이 없습니다.</p>
      ) : (
        <ul className="s3-findings">
          {sorted.map((f, i) => (
            <li key={`${f.kind}-${i}`} className={f.level === '오류' ? 'err' : undefined}>
              <span className="small">
                {f.level === '오류' ? <Badge tone="danger">오류</Badge> : <Badge tone="warn">주의</Badge>} <strong>{f.kind}</strong>
              </span>
              <p className="small">{f.message}</p>
              {f.line ? (
                <button type="button" className="secondary small-btn" onClick={() => onJump(f)}>
                  {f.line}행으로
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// ---- 오른쪽: 의전 순서 ---------------------------------------------------------------------------

function OrderPanel({ people, onChange }: { people: Attendee[]; onChange: (p: Attendee[]) => void }) {
  const list = orderList(people)
  const [drag, setDrag] = useState<number | null>(null)
  const [over, setOver] = useState<number | null>(null)
  const missing = people.filter(
    (a) => a.precedence === null && (a.category === '내빈' || a.category === '발표자') && a.attendance !== '불참',
  ).length
  return (
    <section className="card rs-order" aria-labelledby="rs-order-h">
      <h2 id="rs-order-h">의전 순서</h2>
      <p className="small muted">끌어 놓거나 ▲▼로 바꿉니다. 1번이 가장 앞입니다. 명패·자리배치·시나리오 소개 순서가 이 순서를 씁니다.</p>
      {missing > 0 && (
        <button type="button" className="secondary small-btn" onClick={() => onChange(addGuestsToOrder(people))}>
          순서 없는 내빈·발표자 {missing}명 넣기
        </button>
      )}
      {list.length === 0 ? (
        <p className="small muted">아직 정한 순서가 없습니다.</p>
      ) : (
        <ol className="rs-order-list">
          {list.map((a, i) => (
            <li
              key={a.id}
              draggable
              className={`${drag === i ? 'dragging' : ''}${over === i && drag !== i ? ' over' : ''}` || undefined}
              onDragStart={(e) => {
                setDrag(i)
                e.dataTransfer.effectAllowed = 'move'
                e.dataTransfer.setData('text/plain', String(i))
              }}
              onDragOver={(e) => {
                e.preventDefault()
                setOver(i)
              }}
              onDragLeave={() => setOver((o) => (o === i ? null : o))}
              onDrop={(e) => {
                e.preventDefault()
                const from = drag ?? Number(e.dataTransfer.getData('text/plain'))
                setDrag(null)
                setOver(null)
                if (Number.isInteger(from)) onChange(moveInOrder(people, from, i))
              }}
              onDragEnd={() => {
                setDrag(null)
                setOver(null)
              }}
            >
              <span className="rs-grip" aria-hidden="true">
                ⋮⋮
              </span>
              <span className="rs-order-no">{i + 1}</span>
              <span className="rs-order-name">
                {a.name || '(성명 없음)'}
                <span className="small muted">{[a.affiliation, a.position].filter(Boolean).join(' ')}</span>
              </span>
              <span className="rs-order-btns">
                <button
                  type="button"
                  className="secondary small-btn"
                  aria-label={`${a.name} 위로`}
                  disabled={i === 0}
                  onClick={() => onChange(moveInOrder(people, i, i - 1))}
                >
                  ▲
                </button>
                <button
                  type="button"
                  className="secondary small-btn"
                  aria-label={`${a.name} 아래로`}
                  disabled={i === list.length - 1}
                  onClick={() => onChange(moveInOrder(people, i, i + 1))}
                >
                  ▼
                </button>
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

// ---- 출처 기록 ---------------------------------------------------------------------------------

function Sources({ view }: { view: RosterView }) {
  if (view.sources.length === 0) return null
  return (
    <details className="rs-sources">
      <summary>출처 기록 {view.sources.length}건(받은 곳·받은 날·용도)</summary>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">받은 곳</th>
              <th scope="col">받은 날</th>
              <th scope="col">용도</th>
              <th scope="col">형식</th>
              <th scope="col">가져온 때</th>
              <th scope="col" className="num">
                읽음·추가·바뀜
              </th>
              <th scope="col">저장 안 한 열</th>
            </tr>
          </thead>
          <tbody>
            {view.sources.map((s) => (
              <tr key={s.id}>
                <td>{s.label || <span className="muted">(적지 않음)</span>}</td>
                <td className="nowrap">{s.received_on ?? ''}</td>
                <td>{s.purpose}</td>
                <td>{s.file_kind === 'manual' ? '직접 입력' : s.file_kind.toUpperCase()}</td>
                <td className="nowrap small">{formatStamp(s.imported_at)}</td>
                <td className="num small">
                  {s.rows_read}·{s.added}·{s.updated}
                </td>
                <td className="small">
                  {s.columns_dropped.join(', ')}
                  {s.retain_basis && <div className="muted">미동의 값 보관 근거: {s.retain_basis}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}
