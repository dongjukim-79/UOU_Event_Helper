// 주차 화면 /events/:id/parking (stage3-design 7-3 6, 3-4, 4장) — 화면 갈래 B.
// 점검 띠 → 대상 표(명단에서 불러오기·동의 확인하고 넣기·수동 추가·제외) → [대상 확정] → 할인 고르기 → [등록 실행]·[중지]·
// [미발견 다시] → 결과 표(상태별)·현장 확인 목록(여러 대 걸림·실패·진행 중 끊김 — 사람이 nicepark 화면을 본 뒤 골라서 다시) →
// 실행 기록. 실패(fail)는 할인 버튼을 누른 뒤일 수 있어 자동으로 다시 돌리지 않는다.
// 차량번호는 이 화면 상태에만 둔다(주소·저장소·console에 남기지 않는다).
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  consentFor,
  errorMessage,
  isParkingBusy,
  isRosterConflict,
  PARKING_STATUS_LABELS,
  PARKING_STATUSES,
  type Attendee,
  type JobView,
  type ParkingCheck,
  type ParkingRunRequest,
  type ParkingStatus,
  type ParkingTarget,
  type ParkingView,
} from '../../api'
import { Badge, InfoBox, newId } from '../../components'
import { useJob } from '../../hooks/useJob'
import {
  CautionBox,
  ConflictBox,
  FindingCounts,
  FindingsPanel,
  formatStamp,
  JobLine,
  LoadError,
  Stage3Columns,
  Stage3Page,
  useLoad,
} from './common'
import { addManualTarget, duplicatePlateIds, plateOk, sameTargets, siteCheckTargets, statusCounts } from './screenLogicB'
import './screensB.css'

const STATUS_TONE: Record<ParkingStatus, 'ok' | 'warn' | 'danger' | 'plain' | 'info'> = {
  success: 'ok',
  notfound: 'plain',
  ambiguous: 'warn',
  fail: 'danger',
  check: 'warn',
}

const RUN_ERRORS: Record<string, string> = {
  login_failed: '로그인 실패(계정 확인)',
  login_timeout: '로그인 시간 초과',
  session_lost: '세션 끊김(세션을 다시 만드세요)',
}

export default function ParkingPage() {
  const { id = '' } = useParams()
  return <ParkingScreen key={id} eventId={id} />
}

function ParkingScreen({ eventId }: { eventId: string }) {
  const parking = useLoad(() => api.getParking(eventId), [eventId])
  const roster = useLoad(() => api.getRoster(eventId), [eventId])
  const check = useLoad(() => api.parkingCheck(), [])
  const v = parking.data

  const [work, setWork] = useState<ParkingTarget[] | null>(null)
  const [proposalNotes, setProposalNotes] = useState<ParkingView['findings'] | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [discount, setDiscount] = useState('')
  const [headless, setHeadless] = useState(true)
  const [reregister, setReregister] = useState(false)
  const [sitePicked, setSitePicked] = useState<Set<string>>(new Set())
  const [manualPlate, setManualPlate] = useState('')
  const [manualNote, setManualNote] = useState('')

  useEffect(() => {
    if (v) setWork((w) => (w === null ? v.targets.targets : w))
  }, [v])
  useEffect(() => {
    const ds = check.data?.discounts ?? []
    if (ds.length && !ds.includes(discount)) setDiscount(ds[0])
  }, [check.data, discount])

  const savedTargets = v?.targets.targets ?? []
  const dirty = !!work && !sameTargets(work, savedTargets)

  // 실행 작업(화면을 다시 열면 running_job을 이어서 본다)
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)
  useEffect(() => {
    if (v?.running_job && !jobId) {
      setJobInitial(v.running_job)
      setJobId(v.running_job.id)
    }
  }, [v, jobId])
  const { job, active: running, cancel, cancelling, error: pollError } = useJob(jobId, jobInitial, {
    onFinish: () => {
      void parking.reload()
    },
  })
  // 진행 중에는 결과를 몇 초마다 다시 읽는다(래퍼가 차량마다 디스크에 쓴다)
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => void parking.reload(), 4000)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running])

  const people = useMemo(() => new Map((roster.data?.attendees ?? []).map((a) => [a.id, a])), [roster.data])
  const dup = useMemo(() => duplicatePlateIds(work ?? []), [work])
  const lastStatus = v?.last_status ?? {}
  const registered = new Set(v?.registered ?? [])
  const site = siteCheckTargets(savedTargets, lastStatus)
  const savedDup = useMemo(() => duplicatePlateIds(savedTargets), [savedTargets])
  const counts = statusCounts(savedTargets, lastStatus, savedDup)

  // '동의 확인 안 됨' — 차량번호가 있고 불참이 아닌데 주차업체 동의가 '모름'이고 아직 대상이 아닌 사람
  const consentUnknown: Attendee[] = useMemo(() => {
    const inTargets = new Set((work ?? []).map((t) => t.attendee_id).filter(Boolean))
    return (roster.data?.attendees ?? []).filter(
      (a) => a.car_plate && a.attendance !== '불참' && consentFor(a, '주차업체') === '모름' && !inTargets.has(a.id),
    )
  }, [roster.data, work])

  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      await fn()
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else if (isParkingBusy(e)) setErr('주차 엔진이 다른 실행이나 세션 만들기로 바쁩니다. 끝난 뒤 다시 하세요.')
      else if (e instanceof ApiError && e.code === 'engine') setErr(`${e.message} — 설정 > 주차에서 엔진 폴더와 점검을 확인하세요.`)
      else if (e instanceof ApiError && e.code === 'job') {
        setErr('이 행사의 주차 실행이 이미 돌고 있습니다.')
        const nv = await parking.reload()
        if (nv?.running_job) {
          setJobInitial(nv.running_job)
          setJobId(nv.running_job.id)
        }
      } else setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const propose = () =>
    act(async () => {
      if (dirty && !window.confirm('저장하지 않은 대상 변경이 있습니다. 명단에서 다시 불러오면 바뀝니다. 계속할까요?')) return
      const pv = await api.proposeParkingTargets(eventId)
      setWork(pv.targets.targets)
      setProposalNotes(pv.findings)
      setMsg('명단에서 불러왔습니다(아직 저장 전). 확인한 뒤 [대상 확정]을 누르세요.')
    })

  const saveTargets = () =>
    act(async () => {
      if (!v || !work) return
      const nv = await api.saveParkingTargets(eventId, { ...v.targets, targets: work })
      parking.setData(nv)
      setWork(nv.targets.targets)
      setProposalNotes(null)
      setMsg('대상을 확정했습니다.')
    })

  const addManual = () => {
    if (!work) return
    const r = addManualTarget(work, manualPlate, manualNote.trim() || '수동 추가', newId('p'))
    if (r.error) {
      setErr(r.error)
      return
    }
    setErr(null)
    setWork(r.targets)
    setManualPlate('')
    setManualNote('')
  }

  const addConsented = (a: Attendee) => {
    if (!work) return
    const r = addManualTarget(work, a.car_plate, '동의 확인: 사용자', newId('p'), a.id)
    if (r.error) setErr(r.error)
    else {
      setErr(null)
      setWork(r.targets)
    }
  }

  const startRun = (req: Omit<ParkingRunRequest, 'discount' | 'headless' | 'reregister'>, confirmText?: string) =>
    act(async () => {
      if (dirty) {
        setErr('대상 변경을 먼저 확정(저장)하세요.')
        return
      }
      if (!discount) {
        setErr('할인 종류를 고르세요.')
        return
      }
      if (confirmText && !window.confirm(confirmText)) return
      const j = await api.startParkingRun(eventId, { ...req, discount, headless, reregister })
      setJobInitial(j)
      setJobId(j.id)
      setSitePicked(new Set())
    })

  const ck = check.data
  const ready = !!ck && ck.engine_found && !!ck.node && ck.chromium && (ck.session || ck.account_saved)

  const right = (
    <>
      {v && <FindingsPanel findings={[...(proposalNotes ?? []), ...v.findings]} headingId="pk-f-h" />}
      <section className="card" aria-labelledby="pk-runs-h">
        <h2 id="pk-runs-h">실행 기록</h2>
        {!v || v.runs.length === 0 ? (
          <p className="small muted">아직 실행하지 않았습니다.</p>
        ) : (
          <ul className="plain-list small">
            {[...v.runs].reverse().map((r) => (
              <li key={r.id} className="b-aud">
                <strong>{formatStamp(r.started_at)}</strong> · {r.discount}
                <div className="b-strip">
                  {PARKING_STATUSES.map((s) =>
                    r.counts[s] ? (
                      <Badge key={s} tone={STATUS_TONE[s]}>
                        {PARKING_STATUS_LABELS[s]} {r.counts[s]}
                      </Badge>
                    ) : null,
                  )}
                  {r.cancelled && <Badge tone="plain">중지함</Badge>}
                  {r.unfinished && <Badge tone="warn">끝나지 않음</Badge>}
                  {r.error_code && <Badge tone="danger">{RUN_ERRORS[r.error_code] ?? r.error_code}</Badge>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  )

  return (
    <Stage3Page
      eventId={eventId}
      title="주차등록"
      badges={
        v && (
          <>
            <FindingCounts findings={v.findings} />
            <Badge tone="plain">
              대상 {savedTargets.filter((t) => !t.excluded && !savedDup.has(t.id)).length}대 · 등록 {counts.success}대
            </Badge>
            {v.consent_unknown > 0 && <Badge tone="warn">동의 확인 안 됨 {v.consent_unknown}명</Badge>}
            {v.roster_changed && <Badge tone="warn">명단 바뀜</Badge>}
          </>
        )
      }
      actions={
        <Link className="button secondary" to="/settings/parking">
          주차 설정·점검
        </Link>
      }
    >
      {parking.error != null && <LoadError error={parking.error} onRetry={() => void parking.reload()} what="주차등록" />}
      <CheckStrip check={ck} loading={check.loading} error={check.error} onRecheck={() => void check.reload()} />
      {conflict && (
        <ConflictBox
          what="주차 대상"
          onReload={() => {
            setConflict(false)
            setWork(null)
            void parking.reload()
          }}
        />
      )}
      {v?.roster_changed && (
        <CautionBox>
          <strong>명단 바뀜:</strong> 대상을 확정한 뒤 명단의 차량번호·참석·동의가 바뀌었습니다. [명단에서 불러오기]로 다시 확인하세요.
        </CautionBox>
      )}
      {err && <p className="error-text">{err}</p>}
      {msg && (
        <p className="small muted" role="status">
          {msg}
        </p>
      )}
      {v && work && (
        <Stage3Columns right={right}>
          <section className="card" aria-labelledby="pk-t-h">
            <div className="b-head-row">
              <h2 id="pk-t-h">등록 대상</h2>
              <div className="row-gap wrap">
                <button type="button" className="secondary small-btn" disabled={busy || running} onClick={() => void propose()}>
                  명단에서 불러오기
                </button>
                <button type="button" disabled={busy || running || !dirty} onClick={() => void saveTargets()}>
                  대상 확정
                </button>
              </div>
            </div>
            <p className="small muted">
              명단에서 차량번호가 있고 불참이 아니며 <strong>주차업체 입력에 동의한</strong> 사람만 불러옵니다. 같은 번호는 한 번만 등록합니다.
              {v.targets.confirmed_at && ` 마지막 확정 ${formatStamp(v.targets.confirmed_at)}.`}
            </p>
            {dirty && <p className="small warn-text">저장하지 않은 대상 변경이 있습니다.</p>}
            <TargetsTable
              targets={work}
              people={people}
              dup={dup}
              lastStatus={lastStatus}
              registered={registered}
              onChange={setWork}
              disabled={running}
            />
            <fieldset className="b-gap-top">
              <legend>명단에 없는 차량 더하기(운영 차량 등)</legend>
              <div className="row-gap wrap">
                <label>
                  차량번호
                  <input value={manualPlate} onChange={(e) => setManualPlate(e.target.value)} placeholder="예: 12가3456" autoComplete="off" />
                </label>
                <label>
                  메모
                  <input value={manualNote} maxLength={200} onChange={(e) => setManualNote(e.target.value)} placeholder="예: 운영 차량" />
                </label>
                <button type="button" className="secondary" disabled={running || !manualPlate.trim()} onClick={addManual}>
                  더하기
                </button>
              </div>
            </fieldset>
            {consentUnknown.length > 0 && (
              <details className="b-gap-top">
                <summary>
                  동의 확인 안 됨 {consentUnknown.length}명 — 동의를 확인했으면 하나씩 넣기
                </summary>
                <p className="small muted">
                  차량번호를 주차 관리 업체 시스템에 넣는 것은 제3자 제공일 수 있어 동의가 필요합니다. 직접 확인한 사람만 넣으세요. 넣으면 메모에 '동의
                  확인: 사용자'가 남습니다.
                </p>
                <ul className="plain-list small">
                  {consentUnknown.map((a) => (
                    <li key={a.id} className="b-strip">
                      <span>
                        {a.category} · {a.name} · {a.car_plate}
                      </span>
                      <button type="button" className="secondary small-btn" disabled={running} onClick={() => addConsented(a)}>
                        동의 확인하고 넣기
                      </button>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>

          <section className="card" aria-labelledby="pk-run-h">
            <h2 id="pk-run-h">등록 실행</h2>
            <p className="small muted">행사 당일, 차량이 들어온 뒤에 실행하세요. 이미 이 행사에서 등록된 차량은 빼고 돕니다.</p>
            <div className="row-gap wrap">
              <label>
                할인 종류
                <select value={discount} onChange={(e) => setDiscount(e.target.value)} disabled={!ck?.discounts.length}>
                  {!ck?.discounts.length && <option value="">점검 결과 없음</option>}
                  {ck?.discounts.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="b-check-grid">
              <label className="check">
                <input type="checkbox" checked={headless} onChange={(e) => setHeadless(e.target.checked)} />
                창 없이 실행
              </label>
              <label className="check">
                <input type="checkbox" checked={reregister} onChange={(e) => setReregister(e.target.checked)} />
                이미 등록된 차량도 다시
              </label>
            </div>
            <div className="row-gap wrap">
              <button type="button" disabled={busy || running || dirty || !ready || !discount} onClick={() => void startRun({ scope: 'pending' })}>
                등록 실행(미실행 {counts.pending}대)
              </button>
              <button
                type="button"
                className="secondary"
                disabled={busy || running || dirty || !ready || !discount || counts.notfound === 0}
                onClick={() => void startRun({ scope: 'retry' })}
              >
                미발견 다시({counts.notfound}대)
              </button>
            </div>
            {!ready && ck && <p className="small warn-text">점검을 통과해야 실행할 수 있습니다(위 점검 띠 참고).</p>}
            <JobLine job={job} error={pollError} onCancel={() => void cancel()} cancelling={cancelling} />
            {running && <p className="small muted">[중지]를 누르면 지금 처리 중인 한 대를 마친 뒤 멈춥니다(최대 40초).</p>}
            <div className="b-strip b-gap-top">
              {PARKING_STATUSES.map((s) => (
                <Badge key={s} tone={STATUS_TONE[s]}>
                  {PARKING_STATUS_LABELS[s]} {counts[s]}
                </Badge>
              ))}
              <Badge tone="plain">미실행 {counts.pending}</Badge>
            </div>
            {counts.notfound > 0 && <p className="small muted">입차 기록 없음은 아직 들어오지 않은 차일 수 있습니다. 나중에 [미발견 다시]를 누르세요.</p>}
          </section>

          <section className="card" aria-labelledby="pk-site-h">
            <h2 id="pk-site-h">현장 확인 목록 ({site.length}대)</h2>
            {site.length === 0 ? (
              <p className="small muted">확인할 차량이 없습니다.</p>
            ) : (
              <>
                <InfoBox>
                  여러 대가 걸렸거나, 실패했거나, 진행 중 끊긴 차량입니다. 실패는 할인 버튼을 누른 뒤일 수 있어 자동으로 다시 돌리지 않습니다. nicepark
                  화면에서 할인이 적용됐는지 직접 본 뒤, 다시 돌릴 차량만 고르세요.
                </InfoBox>
                <div className="table-wrap">
                  <table className="b-table">
                    <thead>
                      <tr>
                        <th scope="col">
                          <span className="sr-only">고르기</span>
                        </th>
                        <th scope="col">차량번호</th>
                        <th scope="col">사람</th>
                        <th scope="col">결과</th>
                      </tr>
                    </thead>
                    <tbody>
                      {site.map((t) => (
                        <tr key={t.id}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`${t.plate} 다시 돌리기`}
                              checked={sitePicked.has(t.id)}
                              onChange={(e) => {
                                const n = new Set(sitePicked)
                                if (e.target.checked) n.add(t.id)
                                else n.delete(t.id)
                                setSitePicked(n)
                              }}
                            />
                          </td>
                          <td>
                            <strong>{t.plate}</strong>
                          </td>
                          <td className="small">{personLabel(t, people)}</td>
                          <td>
                            <Badge tone={STATUS_TONE[lastStatus[t.id]]}>{PARKING_STATUS_LABELS[lastStatus[t.id]]}</Badge>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <button
                  type="button"
                  className="secondary"
                  disabled={busy || running || dirty || !ready || sitePicked.size === 0}
                  onClick={() =>
                    void startRun(
                      { scope: 'selected', target_ids: [...sitePicked] },
                      `고른 ${sitePicked.size}대를 다시 돌립니다. nicepark 화면에서 할인이 아직 적용되지 않은 것을 확인했습니까?`,
                    )
                  }
                >
                  확인한 {sitePicked.size}대 다시 돌리기
                </button>
              </>
            )}
          </section>
        </Stage3Columns>
      )}
    </Stage3Page>
  )
}

function personLabel(t: ParkingTarget, people: Map<string, Attendee>): string {
  if (!t.attendee_id) return t.note || '명단 밖'
  const a = people.get(t.attendee_id)
  return a ? `${a.category} · ${a.name}` : '명단에서 빠짐'
}

function TargetsTable({
  targets,
  people,
  dup,
  lastStatus,
  registered,
  onChange,
  disabled,
}: {
  targets: ParkingTarget[]
  people: Map<string, Attendee>
  dup: Set<string>
  lastStatus: Record<string, ParkingStatus>
  registered: Set<string>
  onChange: (t: ParkingTarget[]) => void
  disabled: boolean
}) {
  if (targets.length === 0) return <p className="small muted">대상이 없습니다. [명단에서 불러오기]를 누르거나 아래에서 더하세요.</p>
  const set = (id: string, patch: Partial<ParkingTarget>) => onChange(targets.map((t) => (t.id === id ? { ...t, ...patch } : t)))
  return (
    <div className="table-wrap">
      <table className="b-table">
        <thead>
          <tr>
            <th scope="col">차량번호</th>
            <th scope="col">사람·메모</th>
            <th scope="col">결과</th>
            <th scope="col">등록</th>
          </tr>
        </thead>
        <tbody>
          {targets.map((t) => {
            const s = lastStatus[t.id]
            return (
              <tr key={t.id} className={t.excluded ? 'b-dim' : undefined}>
                <td>
                  <strong>{t.plate}</strong>
                  {!plateOk(t.plate) && (
                    <>
                      {' '}
                      <Badge tone="danger">형식 아님</Badge>
                    </>
                  )}
                  {dup.has(t.id) && (
                    <>
                      {' '}
                      <Badge tone="warn">같은 번호</Badge>
                    </>
                  )}
                </td>
                <td className="small">
                  {personLabel(t, people)}
                  {t.attendee_id && t.note && <div className="muted">{t.note}</div>}
                </td>
                <td>
                  {s ? <Badge tone={STATUS_TONE[s]}>{PARKING_STATUS_LABELS[s]}</Badge> : <span className="small muted">미실행</span>}
                  {registered.has(t.id) && s !== 'success' && (
                    <>
                      {' '}
                      <Badge tone="ok">등록됨</Badge>
                    </>
                  )}
                </td>
                <td>
                  {t.attendee_id ? (
                    <label className="check">
                      <input type="checkbox" checked={!t.excluded} disabled={disabled} onChange={(e) => set(t.id, { excluded: !e.target.checked })} />
                      {t.excluded ? '뺌' : '넣음'}
                    </label>
                  ) : (
                    <button type="button" className="secondary small-btn" disabled={disabled} onClick={() => onChange(targets.filter((x) => x.id !== t.id))}>
                      빼기
                    </button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** 점검 띠: 엔진·node·Playwright·Chromium·세션·계정. 문제가 있으면 설정 > 주차로 보낸다. */
function CheckStrip({ check, loading, error, onRecheck }: { check: ParkingCheck | null; loading: boolean; error: unknown; onRecheck: () => void }) {
  if (error != null) return <LoadError error={error} what="주차 점검" onRetry={onRecheck} />
  if (!check) return <p className="small muted">{loading ? '주차 엔진을 점검하는 중…' : ''}</p>
  const ok = check.problems.length === 0
  return (
    <div className={`notice ${ok ? 'notice-info' : 's3-caution'}`} role="status">
      <div className="b-strip">
        <strong>점검</strong>
        <Badge tone={check.engine_found ? 'ok' : 'danger'}>엔진 {check.engine_found ? (check.engine_verified ? '확인' : '찾음(판 확인 안 됨)') : '없음'}</Badge>
        <Badge tone={check.node ? 'ok' : 'danger'}>Node {check.node ?? '없음'}</Badge>
        <Badge tone={check.chromium ? 'ok' : 'danger'}>Chromium {check.chromium ? '있음' : '없음'}</Badge>
        <Badge tone={check.session ? 'ok' : 'warn'}>세션 {check.session ? '있음' : '없음'}</Badge>
        <Badge tone={check.account_saved ? 'ok' : 'plain'}>계정 {check.account_saved ? '저장됨' : '없음'}</Badge>
        <button type="button" className="secondary small-btn" disabled={loading} onClick={onRecheck}>
          {loading ? '점검 중…' : '다시 점검'}
        </button>
      </div>
      {!ok && (
        <ul className="small">
          {check.problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      {!ok && (
        <p className="small">
          <Link to="/settings/parking">설정 &gt; 주차</Link>에서 고치세요.
        </p>
      )}
    </div>
  )
}
