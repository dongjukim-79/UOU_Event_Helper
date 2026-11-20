// 결과보고 화면 /events/:id/docs/report (docs/stage7-design.md 3-1-4·6-3).
// 탭: [사실](앞 단계 산출물 메타·원천 상태) · [입력](프로필·part·분모·목표·결과물·사람 칸) · [사진](작성 사본) ·
//     [문서](상세·1장 요약·기안 본문 생성·검사·내보내기) · [확정](실적 한 줄 스냅샷·CSV).
// AI 글과 사람 입력은 글자로만 그린다(HTML 해석·자동 링크 없음, S18). 사진은 AI로 보내지 않는다(S3).
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api, errorMessage, type DocView } from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { AccountingConfirm } from '../stage6/common'
import ReportDocTab from './ReportDocTab'
import { Stage7Error } from './common'
import {
  PHOTO_SLOTS,
  PROFILE_PARTS,
  PROFILES,
  reportApi,
  reencodeForUpload,
  type ReportFactsView,
  type ReportInputs,
  type ReportPart,
  type ReportPhotosView,
  type ReportSnapshotView,
  normalizeReportInputs,
} from './reportApi'
import './stage7report.css'
import './stage7retro.css'

type Tab = 'facts' | 'inputs' | 'photos' | 'doc' | 'finalize'
const TABS: { id: Tab; label: string }[] = [
  { id: 'facts', label: '사실' },
  { id: 'inputs', label: '입력' },
  { id: 'photos', label: '사진' },
  { id: 'doc', label: '문서' },
  { id: 'finalize', label: '확정' },
]
const PART_LABELS: Record<ReportPart, string> = { main: '상세', summary: '1장 요약', approval_body: '기안 본문' }

export default function ReportPage({ eventId }: { eventId: string }) {
  const [tab, setTab] = useState<Tab>('facts')
  const [facts, setFacts] = useState<ReportFactsView | null>(null)
  const [doc, setDoc] = useState<DocView | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const reload = useCallback(async () => {
    setErr(null)
    try {
      const [f, d] = await Promise.all([reportApi.facts(eventId), api.getDoc(eventId, 'report')])
      setFacts(f)
      setDoc(d)
    } catch (e) {
      setErr(errorMessage(e))
    }
  }, [eventId])

  useEffect(() => {
    void reload()
  }, [reload])

  const inputs = useMemo(() => normalizeReportInputs(doc?.inputs ?? {}), [doc])

  return (
    <div className="page report-page">
      <p className="small">
        <Link to={`/events/${encodeURIComponent(eventId)}`}>← 행사로</Link>
      </p>
      <h1>결과보고</h1>
      {err && <ErrorBox message={err} />}
      <div role="tablist" aria-label="결과보고 탭" className="report-tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`report-tab-${t.id}`}
            aria-selected={tab === t.id}
            aria-controls="report-panel"
            className={tab === t.id ? '' : 'secondary'}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id="report-panel" aria-labelledby={`report-tab-${tab}`} className="report-panel">
        {tab === 'facts' && <FactsTab eventId={eventId} facts={facts} inputs={inputs} onChanged={() => void reload()} />}
        {tab === 'inputs' && doc && (
          <InputsTab eventId={eventId} inputs={inputs} facts={facts} onSaved={() => void reload()} />
        )}
        {tab === 'photos' && <PhotosTab eventId={eventId} inputs={inputs} onChanged={() => void reload()} />}
        {tab === 'doc' && doc && <ReportDocTab eventId={eventId} inputs={inputs} facts={facts} onFactsChanged={() => void reload()} />}
        {tab === 'finalize' && <FinalizeTab eventId={eventId} />}
      </div>
    </div>
  )
}

// ---- [사실] ---------------------------------------------------------------------------------

const pct = (r: number | null | undefined) => (r == null ? '—' : `${(Math.round(r * 1000) / 10).toFixed(1)}%`)
const ppl = (n: number | null | undefined) => (n == null ? '—' : `${n.toLocaleString()}명`)
const won = (n: number | null | undefined) => (n == null ? '—' : `${n.toLocaleString()}원`)

function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <tr>
      <th scope="row">{k}</th>
      <td>{v}</td>
    </tr>
  )
}

/** 원천 상태 줄 → 그 화면(있을 때만). */
const SOURCE_PATHS: Record<string, string> = {
  출석: 'roster',
  만족도: 'pages/survey',
  집행: 'accounting/receipts',
  회고: 'retro',
  계획서: 'docs/plan',
}

function FactsTab({
  eventId,
  facts,
  inputs,
  onChanged,
}: {
  eventId: string
  facts: ReportFactsView | null
  inputs: ReportInputs
  onChanged: () => void
}) {
  const [ask, setAsk] = useState<'finalize' | 'memo' | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const [msg, setMsg] = useState<string | null>(null)
  if (!facts) return <p className="muted">불러오는 중…</p>
  const f = facts.facts
  const a = f.attendance
  const s = f.survey
  const sp = f.spend
  const ev = `/events/${encodeURIComponent(eventId)}`
  const run = async (fn: () => Promise<void>, done: string) => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      await fn()
      setMsg(done)
      onChanged()
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
      setAsk(null)
    }
  }
  const finalizeRetro = () =>
    run(async () => {
      await reportApi.retroFinalize(eventId)
    }, '회고를 확정했습니다. 이제 결과보고가 확정 회고를 씁니다 — [문서]에서 다시 만들거나 표를 다시 채우세요.')
  const setMemoUse = (on: boolean) =>
    run(async () => {
      await api.saveReportInputs(eventId, { ...inputs, retro_use_memo: on })
    }, on ? "메모 항목으로 씁니다. 결과보고에 '회고 미확정'이 표시됩니다." : '메모 항목을 쓰지 않습니다.')
  const setSkip = (on: boolean) =>
    run(async () => {
      await api.saveReportInputs(eventId, { ...inputs, retro_skip: on, retro_use_memo: on ? false : inputs.retro_use_memo })
    }, on ? '회고 없이 씁니다. 만들기 전 회고 확인을 더 묻지 않습니다.' : '회고 쓰는 방법을 다시 고릅니다.')
  return (
    <div className="report-facts">
      {facts.needs_confirm.length > 0 && (
        <InfoBox>
          <strong>만들기 전에 확인할 것</strong>
          <ul>
            {facts.needs_confirm.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </InfoBox>
      )}
      {facts.roster_suggest && (
        <InfoBox>이 프로필은 참석자 명단 붙임을 켜기를 권합니다 — [입력]에서 켜면 서명부 파일을 붙임으로 안내합니다.</InfoBox>
      )}
      {f.missing_required.length > 0 && <ErrorBox message={`필수 붙임 누락: ${f.missing_required.join(', ')}`} />}

      <section className="card report-retro" aria-labelledby="rf-retro-h">
        <h2 id="rf-retro-h">
          회고 <Badge tone={f.retro_state === '확정' ? 'ok' : f.retro_state === '메모' ? 'warn' : 'plain'}>{f.retro_state}</Badge>
        </h2>
        {f.retro_state === '확정' && (
          <p className="small">
            확정 회고의 '다음에 바꿀 점' {f.retro?.next_items.length ?? 0}개, 결과보고에 넣을 잘된 점 {f.retro?.good_for_report.length ?? 0}개·아쉬운 점{' '}
            {f.retro?.bad_for_report.length ?? 0}개를 6절 재료로 씁니다.
          </p>
        )}
        {f.retro_state === '메모' && (
          <>
            <p className="small">
              결과보고는 확정 회고만 읽습니다. 지금 확정하거나, 확정하지 않고 이번 생성에만 메모 항목을 쓸 수 있습니다.
              {inputs.retro_use_memo && " 지금은 메모 항목으로 씁니다(결과보고에 '회고 미확정' 표시)."}
              {inputs.retro_skip && ' 지금은 회고 없이 씁니다.'}
            </p>
            <div className="row-gap wrap">
              <button type="button" disabled={busy} onClick={() => setAsk('finalize')}>
                회고 지금 확정하고 쓰기
              </button>
              {inputs.retro_use_memo ? (
                <button type="button" className="secondary" disabled={busy} onClick={() => void setMemoUse(false)}>
                  메모 항목 쓰지 않기
                </button>
              ) : (
                <button type="button" className="secondary" disabled={busy} onClick={() => setAsk('memo')}>
                  메모 항목으로 쓰기
                </button>
              )}
              {inputs.retro_skip ? (
                <button type="button" className="secondary" disabled={busy} onClick={() => void setSkip(false)}>
                  회고 쓰는 방법 다시 고르기
                </button>
              ) : (
                <button type="button" className="secondary" disabled={busy} onClick={() => void setSkip(true)}>
                  회고 없이
                </button>
              )}
              <Link className="button secondary" to={`${ev}/retro`}>
                회고 화면 열기
              </Link>
            </div>
          </>
        )}
        {f.retro_state === '없음' && (
          <p className="small">
            회고가 없습니다 — 평가 및 개선 사항은 직접 쓰게 됩니다. <Link to={`${ev}/retro`}>회고 화면</Link>에서 적고 확정하면 6절 재료가 됩니다.
          </p>
        )}
        {err ? <Stage7Error error={err} what="회고" /> : null}
        {msg && (
          <p className="small" role="status">
            {msg}
          </p>
        )}
      </section>

      <h2>원천 상태</h2>
      <ul className="report-sources">
        {Object.entries(f.sources).map(([k, v]) => (
          <li key={k}>
            <strong>{k}</strong>: {v}
            {SOURCE_PATHS[k] && (
              <>
                {' '}
                <Link className="small" to={`${ev}/${SOURCE_PATHS[k]}`} aria-label={`${k} 화면 열기`}>
                  열기
                </Link>
              </>
            )}
          </li>
        ))}
      </ul>
      <h2>수(코드가 계산 — 표에 들어감)</h2>
      <table className="report-table">
        <tbody>
          <Row k="정원" v={ppl(a.capacity)} />
          <Row k="신청" v={ppl(a.applied)} />
          <Row k="출석" v={a.used == null ? '출석 반영 전' : `${ppl(a.used)}${a.walk_in ? ` (현장 추가 ${a.walk_in}명 포함)` : ''}`} />
          <Row k="출석률" v={pct(a.rate)} />
          {Object.keys(a.by_role).length > 0 && (
            <Row k="구분별 출석" v={Object.entries(a.by_role).map(([r, n]) => `${r} ${n}명`).join(' · ')} />
          )}
          <Row
            k="만족도"
            v={
              s ? (
                <>
                  응답 {s.responses}명 · 응답률 {pct(s.response_rate)} · 5점 평균 {s.mean5 ?? '—'}
                  {s.score100 != null && ` · 100점 ${s.score100}`}
                  {s.warnings.map((w) => (
                    <Badge key={w} tone="warn">
                      {w}
                    </Badge>
                  ))}
                </>
              ) : (
                '없음'
              )
            }
          />
          <Row k="예산 합계(계획서)" v={won(sp.budget_total)} />
          <Row
            k="집행액(확정 영수증 합)"
            v={sp.receipts_confirmed ? `${won(sp.receipts_total)} (확정 영수증 ${sp.receipts_confirmed}건)` : '확정 영수증 없음'}
          />
          <Row k="집행률" v={pct(sp.rate)} />
          <Row k="회고" v={facts.retro_state} />
          <Row k="서명부 파일" v={`${f.signin_files}개`} />
        </tbody>
      </table>
      {facts.changes.length > 0 && (
        <>
          <h2>계획 대비 바뀐 칸</h2>
          <ul>
            {facts.changes.map((c) => (
              <li key={c.field}>
                {c.label}: {c.before ?? '(변경 전 값 직접 입력)'} → {c.after}
              </li>
            ))}
          </ul>
          <p className="small muted">변경 사유는 [입력] 탭에 적습니다(코드가 표에 그대로 끼움).</p>
        </>
      )}
      <AccountingConfirm
        open={ask === 'finalize'}
        title="회고를 지금 확정할까요?"
        confirmLabel="확정하고 쓰기"
        busy={busy}
        onConfirm={() => void finalizeRetro()}
        onCancel={() => setAsk(null)}
      >
        <p className="small">
          지금 적힌 회고 항목으로 확정합니다(회고 화면의 [확정]과 같은 검사). 붙여 넣은 의견 원문은 지웁니다. 확정본은 다음 행사도 읽습니다.
        </p>
      </AccountingConfirm>
      <AccountingConfirm
        open={ask === 'memo'}
        title="확정하지 않은 메모 항목을 쓸까요?"
        confirmLabel="메모 항목으로 쓰기"
        busy={busy}
        onConfirm={() => void setMemoUse(true)}
        onCancel={() => setAsk(null)}
      >
        <p className="small">회고를 확정하지 않고 지금 메모 항목을 결과보고 재료로 씁니다. 결과보고에 '회고 미확정'이 표시됩니다.</p>
      </AccountingConfirm>
    </div>
  )
}

// ---- [입력] ---------------------------------------------------------------------------------

function InputsTab({
  eventId,
  inputs,
  facts,
  onSaved,
}: {
  eventId: string
  inputs: ReportInputs
  facts: ReportFactsView | null
  onSaved: () => void
}) {
  const [v, setV] = useState<ReportInputs>(inputs)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [events, setEvents] = useState<{ id: string; title: string }[]>([])
  useEffect(() => setV(inputs), [inputs])
  useEffect(() => {
    api
      .listEvents()
      .then((l) => setEvents(((l as unknown as { events?: { id: string; title: string }[] }).events ?? []).filter((e) => e.id !== eventId)))
      .catch(() => setEvents([]))
  }, [eventId])
  const p = (patch: Partial<ReportInputs>) => setV((d) => ({ ...d, ...patch }))
  const parts = v.parts ?? PROFILE_PARTS[v.profile]
  const save = async () => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      await api.saveReportInputs(eventId, v)
      setMsg('저장했습니다. 원고에 반영하려면 다시 만들거나 표를 다시 채우세요.')
      onSaved()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const importPress = async () => {
    try {
      const d = await api.getDoc(eventId, 'press')
      const res = ((d.inputs as { results?: { text: string }[] }).results ?? []).filter((r) => r.text?.trim())
      p({ results: [...v.results, ...res.map((r) => ({ text: r.text }))] })
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  const sign = (k: string, val: string) => p({ sign_block: { ...v.sign_block, [k]: val } })
  return (
    <div className="doc-inputs">
      <label>
        재원 프로필
        <select value={v.profile} onChange={(e) => p({ profile: e.target.value as ReportInputs['profile'], parts: null })}>
          {PROFILES.map((x) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
      </label>
      <fieldset>
        <legend>만들 부분(기본: 프로필 기본)</legend>
        {(['main', 'summary', 'approval_body'] as const).map((x) => (
          <label key={x} className="check">
            <input
              type="checkbox"
              checked={parts.includes(x)}
              onChange={(e) => p({ parts: e.target.checked ? [...parts, x] : parts.filter((y) => y !== x) })}
            />
            {PART_LABELS[x]}
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend>참석(원천은 명단 출석)</legend>
        <label>
          출석 고침 값(비우면 명단 출석)
          <input type="number" min={0} value={v.attendance_override ?? ''}
            onChange={(e) => p({ attendance_override: e.target.value === '' ? null : Math.max(0, Number(e.target.value) || 0) })} />
        </label>
        <label>
          고친 사유(이름 대신 역할로)
          <input maxLength={60} value={v.attendance_note} onChange={(e) => p({ attendance_note: e.target.value })} />
        </label>
        <label>
          참여율 분모(대상 모집단 수)
          <input type="number" min={0} value={v.population ?? ''}
            onChange={(e) => p({ population: e.target.value === '' ? null : Math.max(0, Number(e.target.value) || 0) })} />
        </label>
      </fieldset>
      <fieldset>
        <legend>정량 목표</legend>
        {v.targets.map((t, i) => (
          <div key={i} className="row-gap">
            <input aria-label={`목표 ${i + 1} 항목`} maxLength={40} placeholder="참여 인원" value={t.label}
              onChange={(e) => p({ targets: v.targets.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} />
            <input aria-label={`목표 ${i + 1} 값`} maxLength={20} placeholder="60명 이상" value={t.target}
              onChange={(e) => p({ targets: v.targets.map((x, j) => (j === i ? { ...x, target: e.target.value } : x)) })} />
            <input aria-label={`목표 ${i + 1} 실적`} maxLength={20} placeholder="실적(비우면 코드가 채울 수 있는 것만)" value={t.actual ?? ''}
              onChange={(e) => p({ targets: v.targets.map((x, j) => (j === i ? { ...x, actual: e.target.value || null } : x)) })} />
            <button type="button" className="secondary small-btn" onClick={() => p({ targets: v.targets.filter((_, j) => j !== i) })}>빼기</button>
          </div>
        ))}
        <button type="button" className="secondary small-btn" onClick={() => p({ targets: [...v.targets, { label: '', target: '', actual: null }] })}>
          목표 추가
        </button>
      </fieldset>
      <fieldset>
        <legend>결과물(실명 대신 팀·소속)</legend>
        {v.results.map((r, i) => (
          <div key={i} className="row-gap">
            <input aria-label={`결과물 ${i + 1}`} value={r.text}
              onChange={(e) => p({ results: v.results.map((x, j) => (j === i ? { text: e.target.value } : x)) })} />
            <button type="button" className="secondary small-btn" onClick={() => p({ results: v.results.filter((_, j) => j !== i) })}>빼기</button>
          </div>
        ))}
        <div className="row-gap">
          <button type="button" className="secondary small-btn" onClick={() => p({ results: [...v.results, { text: '' }] })}>결과물 추가</button>
          <button type="button" className="secondary small-btn" onClick={() => void importPress()}>보도자료에서 가져오기</button>
        </div>
      </fieldset>
      {(facts?.changes.length ?? 0) > 0 && (
        <fieldset>
          <legend>변경 사유(코드가 표에 그대로 끼움, AI로 보내지 않음)</legend>
          {facts!.changes.map((c) => {
            const cur = v.changes.find((x) => x.field === c.field) ?? { field: c.field, before: '', reason: '' }
            const put = (patch: Partial<typeof cur>) =>
              p({ changes: [...v.changes.filter((x) => x.field !== c.field), { ...cur, ...patch }] })
            return (
              <div key={c.field} className="row-gap">
                <span>{c.label}</span>
                {c.before == null && (
                  <input aria-label={`${c.label} 변경 전 값`} maxLength={60} placeholder="변경 전 값" value={cur.before}
                    onChange={(e) => put({ before: e.target.value })} />
                )}
                <input aria-label={`${c.label} 사유`} maxLength={80} placeholder="사유" value={cur.reason}
                  onChange={(e) => put({ reason: e.target.value })} />
              </div>
            )
          })}
        </fieldset>
      )}
      {v.profile === '국가R&D' && (
        <fieldset>
          <legend>질의응답 요지(그대로 끼움)</legend>
          <textarea rows={4} value={v.qna.join('\n')} onChange={(e) => p({ qna: e.target.value.split('\n') })} />
        </fieldset>
      )}
      {(v.profile === '사업단' || v.profile === '대학혁신') && (
        <fieldset>
          <legend>{v.profile === '사업단' ? '표지 칸' : '책임자·작성자'}(그대로 끼움)</legend>
          {(v.profile === '사업단' ? ['신청인', '사업단명', '보고일'] : ['책임자', '작성자']).map((k) => (
            <label key={k}>
              {k}
              <input value={v.sign_block[k] ?? ''} onChange={(e) => sign(k, e.target.value)} />
            </label>
          ))}
        </fieldset>
      )}
      <fieldset>
        <legend>실적·붙임</legend>
        <label>
          지난 회차(전년 대비)
          <select value={v.previous_event_id ?? ''} onChange={(e) => p({ previous_event_id: e.target.value || null })}>
            <option value="">없음</option>
            {events.map((e) => (
              <option key={e.id} value={e.id}>
                {e.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          참여기관(기업) 수
          <input type="number" min={0} value={v.org_count ?? ''} onChange={(e) => p({ org_count: e.target.value === '' ? null : Number(e.target.value) })} />
        </label>
        <label>
          언론보도 건수
          <input type="number" min={0} value={v.press_count ?? ''} onChange={(e) => p({ press_count: e.target.value === '' ? null : Number(e.target.value) })} />
        </label>
        <label className="check">
          <input type="checkbox" checked={v.roster_attachment === true} onChange={(e) => p({ roster_attachment: e.target.checked })} />
          참석자 명단 붙임(서명부 파일을 결재에 함께 붙임)
        </label>
        <label className="check">
          <input type="checkbox" checked={v.retro_use_memo} onChange={(e) => p({ retro_use_memo: e.target.checked })} />
          회고가 메모 상태면 메모 항목으로 쓰기(결과보고에 '회고 미확정' 표시)
        </label>
      </fieldset>
      {facts?.save_warnings.map((w) => <p key={w} className="small warn-text">{w}</p>)}
      {err && <ErrorBox message={err} />}
      <div className="row-gap">
        <button type="button" disabled={busy} onClick={() => void save()}>{busy ? '저장 중…' : '입력 저장'}</button>
        {msg && <span className="small muted" role="status">{msg}</span>}
      </div>
    </div>
  )
}

// ---- [사진] ---------------------------------------------------------------------------------

function PhotosTab({ eventId, inputs, onChanged }: { eventId: string; inputs: ReportInputs; onChanged: () => void }) {
  const [view, setView] = useState<ReportPhotosView | null>(null)
  const [slot, setSlot] = useState<string>('행사장')
  const [ident, setIdent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => reportApi.photos(eventId).then(setView).catch((e) => setErr(errorMessage(e))), [eventId])
  useEffect(() => {
    void load()
  }, [load])
  const upload = async (file: File) => {
    setBusy(true)
    setErr(null)
    try {
      const { blob, takenOn } = await reencodeForUpload(file)
      await reportApi.uploadPhoto(eventId, blob, { slot, identifiable: ident, taken_on: takenOn })
      await load()
      onChanged()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const savePhotos = async (photos: ReportInputs['photos']) => {
    try {
      await api.saveReportInputs(eventId, { ...inputs, photos })
      await load()
      onChanged()
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  const photos = view?.photos ?? []
  return (
    <div>
      <p className="hint">
        사진은 이 PC에서 줄인 사본(긴 변 2,000px JPEG)으로 올리고, 서버가 위치 등 메타데이터를 걷어 저장합니다. 사진은 AI로 보내지 않습니다.
        촬영일은 사진의 촬영 정보에서만 채우고, 없으면 비워 둡니다(행사일로 채우지 않음).
      </p>
      {view?.under14 && <InfoBox>만 14세 미만 행사입니다 — 얼굴이 식별되는 근접 사진은 기본으로 빼고 단체·원경 사진을 권합니다.</InfoBox>}
      <div className="row-gap wrap">
        <select aria-label="사진 칸" value={slot} onChange={(e) => setSlot(e.target.value)}>
          {PHOTO_SLOTS.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <label className="check">
          <input type="checkbox" checked={ident} onChange={(e) => setIdent(e.target.checked)} />
          얼굴이 식별되는 근접 사진
        </label>
        <input type="file" accept="image/jpeg,image/png,image/heic" disabled={busy}
          onChange={(e) => e.target.files?.[0] && void upload(e.target.files[0])} />
      </div>
      {(view?.receipt_photos.length ?? 0) > 0 && (
        <p className="small">
          영수증 저장소의 행사 사진에서 가져오기:{' '}
          {view!.receipt_photos.map((r) => (
            <button key={r.id} type="button" className="secondary small-btn"
              onClick={() => void reportApi.photoFromReceipt(eventId, r.id, slot).then(() => { void load(); onChanged() }).catch((e) => setErr(errorMessage(e)))}>
              {r.uploaded_at.slice(0, 10)}
            </button>
          ))}
        </p>
      )}
      {err && <ErrorBox message={err} />}
      <div className="report-photos">
        {photos.map((ph, i) => (
          <figure key={ph.id}>
            <img src={reportApi.photoUrl(eventId, ph.id)} alt={`사진 ${i + 1}`} />
            <figcaption>
              <select aria-label="칸" value={ph.slot} onChange={(e) => void savePhotos(photos.map((x) => (x.id === ph.id ? { ...x, slot: e.target.value as typeof x.slot } : x)))}>
                {PHOTO_SLOTS.map((s) => <option key={s}>{s}</option>)}
              </select>
              <input aria-label="캡션" maxLength={40} defaultValue={ph.caption} placeholder="캡션(이름 대신 역할)"
                onBlur={(e) => e.target.value !== ph.caption && void savePhotos(photos.map((x) => (x.id === ph.id ? { ...x, caption: e.target.value } : x)))} />
              <input aria-label="촬영일" type="date" defaultValue={ph.taken_on ?? ''}
                onBlur={(e) => (e.target.value || null) !== ph.taken_on && void savePhotos(photos.map((x) => (x.id === ph.id ? { ...x, taken_on: e.target.value || null, taken_on_source: e.target.value ? 'human' : null } : x)))} />
              <label className="check">
                <input type="checkbox" checked={ph.use_in_report} onChange={(e) => void savePhotos(photos.map((x) => (x.id === ph.id ? { ...x, use_in_report: e.target.checked } : x)))} />
                결과보고에 넣기
              </label>
              {ph.identifiable && <Badge tone="warn">얼굴 식별</Badge>}
              <button type="button" className="secondary small-btn"
                onClick={() => void reportApi.deletePhoto(eventId, ph.id).then(() => { void load(); onChanged() }).catch((e) => setErr(errorMessage(e)))}>
                지우기
              </button>
            </figcaption>
          </figure>
        ))}
      </div>
    </div>
  )
}

// ---- [확정] ---------------------------------------------------------------------------------

function FinalizeTab({ eventId }: { eventId: string }) {
  const [view, setView] = useState<ReportSnapshotView | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    reportApi.snapshot(eventId).then(setView).catch((e) => setErr(errorMessage(e)))
  }, [eventId])
  const finalize = async () => {
    try {
      setView(await reportApi.finalize(eventId))
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  const s = view?.snapshot
  return (
    <div>
      <p className="hint">확정하면 지금 사실 묶음으로 실적 한 줄(출석·만족도·집행·결과물 수)을 남깁니다. 다시 확정하면 이전 판은 이력에 남습니다.</p>
      <div className="row-gap">
        <button type="button" onClick={() => void finalize()}>결과보고 확정</button>
        {s && <a className="button secondary" href={reportApi.snapshotCsvUrl(eventId)}>실적 한 줄 내보내기(CSV)</a>}
      </div>
      {err && <ErrorBox message={err} />}
      {s && (
        <table className="report-table">
          <tbody>
            <Row k="확정 시각" v={s.finalized_at.slice(0, 16).replace('T', ' ')} />
            <Row k="출석" v={ppl(s.checked_in)} />
            <Row k="만족도" v={s.responses == null ? '없음' : `응답 ${s.responses}명 · 5점 평균 ${s.mean5 ?? '—'}${s.survey_warning ? ' · 경고 있음' : ''}`} />
            <Row k="집행액" v={won(s.spend_amount)} />
            <Row k="결과물·사진" v={`${s.results_count}건 · ${s.photos}장`} />
            <Row k="이전 판" v={`${view!.history}개`} />
          </tbody>
        </table>
      )}
    </div>
  )
}
