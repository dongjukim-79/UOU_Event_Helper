// 문서별 입력(outputs/<모듈>/inputs.json) 폼. 서버는 통째로 바꿔 저장하므로 늘 전체를 보낸다.
// 시나리오의 내빈·사회자 이름은 inputs가 아니라 private/names.json(이 PC에만)에 따로 저장한다.
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  api,
  errorMessage,
  VENUE_KINDS,
  type Attachment,
  type CoopRequest,
  type DocInputsMap,
  type DocModuleId,
  type DocView,
  type Guest,
  type PlanExtraSection,
  type PrivateNames,
  type VenueRuleRow,
} from '../../api'
import { ErrorBox } from '../../components'
import { normalizeInputs } from './util'

export interface InputsFormProps {
  eventId: string
  module: DocModuleId
  inputs: Record<string, unknown>
  eventKind: string
  onSaved: (doc: DocView) => void
}

export default function InputsForm({ eventId, module, inputs, eventKind, onSaved }: InputsFormProps) {
  // 다시 읽을 때마다 새 객체가 오므로 내용으로 비교한다(작업이 끝나 다시 읽어도 쓰던 입력을 지우지 않게)
  const inputsKey = JSON.stringify(inputs ?? {})
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const initial = useMemo(() => normalizeInputs(module, JSON.parse(inputsKey) as Record<string, unknown>), [module, inputsKey])
  const [draft, setDraft] = useState<DocInputsMap[DocModuleId]>(initial)
  const [names, setNames] = useState<PrivateNames | null>(null)
  const [namesBase, setNamesBase] = useState<string>('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => setDraft(initial), [initial])

  useEffect(() => {
    if (module !== 'scenario') return
    api
      .getPrivateNames(eventId)
      .then((n) => {
        setNames(n)
        setNamesBase(JSON.stringify(n))
      })
      .catch((e) => setErr(errorMessage(e)))
  }, [eventId, module])

  const dirty = JSON.stringify(draft) !== JSON.stringify(initial) || (names !== null && JSON.stringify(names) !== namesBase)

  const save = async () => {
    setBusy(true)
    setErr(null)
    setSaved(false)
    try {
      if (module === 'scenario' && names) {
        // 사라진 내빈 번호의 이름은 지운다
        const nos = new Set((draft as DocInputsMap['scenario']).guests.map((g) => String(g.no)))
        const guests = Object.fromEntries(Object.entries(names.guests).filter(([k]) => nos.has(k)))
        const n = await api.putPrivateNames(eventId, { ...names, guests })
        setNames(n)
        setNamesBase(JSON.stringify(n))
      }
      let body = draft
      if (module === 'coop_letter') {
        const c = draft as DocInputsMap['coop_letter']
        body = { ...c, recipients: c.recipients.map((s) => s.trim()).filter(Boolean) }
      }
      const doc = await api.saveDocInputs(eventId, module, body as never)
      setSaved(true)
      onSaved(doc)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  let body: ReactNode = null
  switch (module) {
    case 'plan':
      body = <PlanFields v={draft as DocInputsMap['plan']} set={setDraft} showAwards={eventKind === '경진대회'} />
      break
    case 'budget_table':
      body = <BudgetFields v={draft as DocInputsMap['budget_table']} set={setDraft} />
      break
    case 'coop_letter':
      body = <CoopFields v={draft as DocInputsMap['coop_letter']} set={setDraft} />
      break
    case 'venue':
      body = <VenueFields v={draft as DocInputsMap['venue']} set={setDraft} />
      break
    case 'scenario':
      body = <ScenarioFields v={draft as DocInputsMap['scenario']} set={setDraft} names={names} setNames={setNames} />
      break
    case 'press':
      body = <PressFields v={draft as DocInputsMap['press']} set={setDraft} />
      break
  }

  return (
    <div className="doc-inputs">
      {body}
      {err && <ErrorBox message={err} />}
      <div className="row-gap wrap">
        <button type="button" disabled={busy || !dirty} onClick={() => void save()}>
          {busy ? '저장 중…' : '입력 저장'}
        </button>
        {dirty && <span className="small warn-text">저장하지 않은 입력이 있습니다.</span>}
        {!dirty && saved && (
          <span className="small muted" role="status">
            저장했습니다. 원고에 반영하려면 다시 만들거나 표를 다시 채우세요.
          </span>
        )}
      </div>
    </div>
  )
}

type Setter = (fn: (d: never) => never) => void
// 각 폼은 자기 모양만 안다. 상위 상태는 합집합 타입이라 여기서 좁혀 쓴다.
function patcher<T>(set: unknown) {
  return (patch: Partial<T>) => (set as Setter)(((d: T) => ({ ...d, ...patch })) as never)
}

// ---- 공용 목록 편집 ----

function AttachmentList({ items, onChange, idp }: { items: Attachment[]; onChange: (v: Attachment[]) => void; idp: string }) {
  const upd = (i: number, p: Partial<Attachment>) => onChange(items.map((a, j) => (j === i ? { ...a, ...p } : a)))
  return (
    <fieldset>
      <legend>붙임</legend>
      {items.length > 0 && (
        <div className="table-wrap">
          <table className="edit-table">
            <thead>
              <tr>
                <th>붙임 이름</th>
                <th>부수</th>
                <th>
                  <span className="sr-only">빼기</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((a, i) => (
                <tr key={i}>
                  <td data-label="붙임 이름">
                    <input aria-label={`붙임 ${i + 1} 이름`} value={a.name} onChange={(e) => upd(i, { name: e.target.value })} placeholder="예: 행사 포스터" />
                  </td>
                  <td data-label="부수">
                    <input
                      className="short"
                      type="number"
                      min={1}
                      aria-label={`붙임 ${i + 1} 부수`}
                      value={a.count}
                      onChange={(e) => upd(i, { count: Math.max(1, Number(e.target.value) || 1) })}
                    />
                  </td>
                  <td className="row-remove">
                    <button type="button" className="secondary small-btn" onClick={() => onChange(items.filter((_, j) => j !== i))}>
                      빼기
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <button type="button" className="secondary small-btn" id={`${idp}-add`} onClick={() => onChange([...items, { name: '', count: 1 }])}>
        붙임 추가
      </button>
    </fieldset>
  )
}

function RequestList({
  items,
  onChange,
  legend,
  addLabel,
}: {
  items: CoopRequest[]
  onChange: (v: CoopRequest[]) => void
  legend: string
  addLabel: string
}) {
  const upd = (i: number, p: Partial<CoopRequest>) => onChange(items.map((a, j) => (j === i ? { ...a, ...p } : a)))
  return (
    <fieldset>
      <legend>{legend}</legend>
      {items.length > 0 && (
        <div className="table-wrap">
          <table className="edit-table">
            <thead>
              <tr>
                <th>부서</th>
                <th>요청 내용</th>
                <th>기한</th>
                <th>회신 방법</th>
                <th>
                  <span className="sr-only">빼기</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((r, i) => (
                <tr key={i}>
                  <td data-label="부서">
                    <input aria-label={`${i + 1}번 부서`} value={r.department} onChange={(e) => upd(i, { department: e.target.value })} placeholder="예: 시설팀" />
                  </td>
                  <td data-label="요청 내용">
                    <input aria-label={`${i + 1}번 요청 내용`} value={r.request} onChange={(e) => upd(i, { request: e.target.value })} placeholder="예: 무선 마이크 2대" />
                  </td>
                  <td data-label="기한">
                    <input type="date" aria-label={`${i + 1}번 기한`} value={r.due ?? ''} onChange={(e) => upd(i, { due: e.target.value || null })} />
                  </td>
                  <td data-label="회신 방법">
                    <input aria-label={`${i + 1}번 회신 방법`} value={r.reply_method} onChange={(e) => upd(i, { reply_method: e.target.value })} />
                  </td>
                  <td className="row-remove">
                    <button type="button" className="secondary small-btn" onClick={() => onChange(items.filter((_, j) => j !== i))}>
                      빼기
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <button
        type="button"
        className="secondary small-btn"
        onClick={() => onChange([...items, { department: '', request: '', due: null, reply_method: '' }])}
      >
        {addLabel}
      </button>
    </fieldset>
  )
}

// ---- 계획서 ----

const PLAN_SECTIONS: PlanExtraSection[] = ['배경·목적', '고려사항', '기대효과']

function PlanFields({ v, set, showAwards }: { v: DocInputsMap['plan']; set: unknown; showAwards: boolean }) {
  const p = patcher<DocInputsMap['plan']>(set)
  const updAward = (i: number, patch: Partial<DocInputsMap['plan']['awards'][number]>) =>
    p({ awards: v.awards.map((a, j) => (j === i ? { ...a, ...patch } : a)) })
  return (
    <>
      <fieldset>
        <legend>더 넣을 절</legend>
        <div className="check-list">
          {PLAN_SECTIONS.map((s) => (
            <label key={s} className="check">
              <input
                type="checkbox"
                checked={v.extra_sections.includes(s)}
                onChange={(e) =>
                  p({ extra_sections: e.target.checked ? [...v.extra_sections, s] : v.extra_sections.filter((x) => x !== s) })
                }
              />
              {s}
            </label>
          ))}
        </div>
      </fieldset>
      <label htmlFor="pi-period">
        운영기간 (내부결재)
        <input id="pi-period" value={v.operation_period} onChange={(e) => p({ operation_period: e.target.value })} placeholder="비우면 행사 일시" />
      </label>
      <label htmlFor="pi-main">
        주요내용 (내부결재)
        <textarea id="pi-main" rows={3} value={v.main_content} onChange={(e) => p({ main_content: e.target.value })} placeholder="비우면 프로그램 요약" />
      </label>
      {(showAwards || v.awards.length > 0) && (
        <fieldset>
          <legend>시상 내역</legend>
          {v.awards.length > 0 && (
            <div className="table-wrap">
              <table className="edit-table">
                <thead>
                  <tr>
                    <th>상명</th>
                    <th>팀 수</th>
                    <th>상금(원)</th>
                    <th>
                      <span className="sr-only">빼기</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {v.awards.map((a, i) => (
                    <tr key={i}>
                      <td data-label="상명">
                        <input aria-label={`${i + 1}번 상명`} value={a.name} onChange={(e) => updAward(i, { name: e.target.value })} placeholder="예: 최우수상" />
                      </td>
                      <td data-label="팀 수">
                        <input className="short" type="number" min={1} aria-label={`${i + 1}번 팀 수`} value={a.teams} onChange={(e) => updAward(i, { teams: Math.max(1, Number(e.target.value) || 1) })} />
                      </td>
                      <td data-label="상금(원)" className="num">
                        <input type="number" min={0} step={1000} aria-label={`${i + 1}번 상금`} value={a.prize} onChange={(e) => updAward(i, { prize: Math.max(0, Number(e.target.value) || 0) })} />
                      </td>
                      <td className="row-remove">
                        <button type="button" className="secondary small-btn" onClick={() => p({ awards: v.awards.filter((_, j) => j !== i) })}>
                          빼기
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <button type="button" className="secondary small-btn" onClick={() => p({ awards: [...v.awards, { name: '', teams: 1, prize: 0 }] })}>
            상 추가
          </button>
        </fieldset>
      )}
      <AttachmentList idp="pi-att" items={v.attachments} onChange={(attachments) => p({ attachments })} />
    </>
  )
}

// ---- 예산표 ----

function BudgetFields({ v, set }: { v: DocInputsMap['budget_table']; set: unknown }) {
  const p = patcher<DocInputsMap['budget_table']>(set)
  return (
    <label htmlFor="bi-fund">
      예산부서·회계구분·계정과목
      <input id="bi-fund" value={v.funding_detail} onChange={(e) => p({ funding_detail: e.target.value })} placeholder="예: ○○팀 / 교비 / 행사비" />
      <span className="hint">계획서의 내부결재 기안 본문에 들어갑니다.</span>
    </label>
  )
}

// ---- 협조 공문 ----

function CoopFields({ v, set }: { v: DocInputsMap['coop_letter']; set: unknown }) {
  const p = patcher<DocInputsMap['coop_letter']>(set)
  return (
    <>
      <label htmlFor="ci-ref">
        관련 내부결재
        <input id="ci-ref" value={v.approval_ref} onChange={(e) => p({ approval_ref: e.target.value })} placeholder="예: ○○팀-123(2026. 11. 2.)" />
        <span className="hint">비우면 '관련' 줄을 비우고 주의로 알려 줍니다.</span>
      </label>
      <label htmlFor="ci-to">
        수신 (한 줄에 하나)
        <textarea
          id="ci-to"
          rows={3}
          value={v.recipients.join('\n')}
          onChange={(e) => p({ recipients: e.target.value.split('\n') })}
          onBlur={() => p({ recipients: v.recipients.map((s) => s.trim()).filter(Boolean) })}
          placeholder={'예: 시설팀장\n총무팀장'}
        />
      </label>
      <RequestList legend="협조 요청" addLabel="요청 추가" items={v.requests} onChange={(requests) => p({ requests })} />
      <p className="hint">장비 요청은 '장소 확보' 문서의 입력에서 받아 함께 씁니다.</p>
      <div className="grid-2">
        <label htmlFor="ci-due">
          회신 기한
          <input id="ci-due" type="date" value={v.reply_due ?? ''} onChange={(e) => p({ reply_due: e.target.value || null })} />
        </label>
        <label htmlFor="ci-how">
          회신 방법
          <input id="ci-how" value={v.reply_method} onChange={(e) => p({ reply_method: e.target.value })} placeholder="예: 전자우편" />
        </label>
      </div>
      <AttachmentList idp="ci-att" items={v.attachments} onChange={(attachments) => p({ attachments })} />
    </>
  )
}

// ---- 장소 확보 ----

function VenueFields({ v, set }: { v: DocInputsMap['venue']; set: unknown }) {
  const p = patcher<DocInputsMap['venue']>(set)
  const [rules, setRules] = useState<VenueRuleRow[]>([])
  useEffect(() => {
    api.venueRules().then(setRules).catch(() => setRules([]))
  }, [])
  const options = useMemo(() => {
    const m = new Map<string, string>()
    for (const r of rules) m.set(r.key, r.name)
    for (const k of VENUE_KINDS) if (!m.has(k)) m.set(k, k)
    if (v.facility && !m.has(v.facility)) m.set(v.facility, v.facility)
    return [...m.entries()]
  }, [rules, v.facility])
  return (
    <>
      <div className="grid-2">
        <label htmlFor="vi-fac">
          시설
          <select id="vi-fac" value={v.facility ?? ''} onChange={(e) => p({ facility: e.target.value || null })}>
            <option value="">행사 장소 종류로 정함</option>
            {options.map(([k, name]) => (
              <option key={k} value={k}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor="vi-role">
          신청자 신분
          <select id="vi-role" value={v.applicant_role} onChange={(e) => p({ applicant_role: e.target.value as DocInputsMap['venue']['applicant_role'] })}>
            {(['전임교원', '비전임교원', '직원', '학생'] as const).map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
        </label>
        <label htmlFor="vi-setup">
          준비 시작
          <input id="vi-setup" type="time" value={v.setup_from ?? ''} onChange={(e) => p({ setup_from: e.target.value || null })} />
        </label>
        <label htmlFor="vi-tear">
          정리 끝
          <input id="vi-tear" type="time" value={v.teardown_to ?? ''} onChange={(e) => p({ teardown_to: e.target.value || null })} />
        </label>
      </div>
      <label className="check doc-check-gap">
        <input type="checkbox" checked={v.external_org_user} onChange={(e) => p({ external_org_user: e.target.checked })} />
        외부 기관이 시설을 씀
      </label>
      <RequestList legend="장비 요청" addLabel="장비 추가" items={v.equipment} onChange={(equipment) => p({ equipment })} />
      <p className="hint">장비 요청은 협조 공문에도 쓰입니다.</p>
    </>
  )
}

// ---- 시나리오 ----

function ScenarioFields({
  v,
  set,
  names,
  setNames,
}: {
  v: DocInputsMap['scenario']
  set: unknown
  names: PrivateNames | null
  setNames: (n: PrivateNames) => void
}) {
  const p = patcher<DocInputsMap['scenario']>(set)
  const upd = (i: number, patch: Partial<Guest>) => p({ guests: v.guests.map((g, j) => (j === i ? { ...g, ...patch } : g)) })
  const nextNo = v.guests.reduce((m, g) => Math.max(m, g.no), 0) + 1
  const setName = (no: number, name: string) => names && setNames({ ...names, guests: { ...names.guests, [String(no)]: name } })
  return (
    <>
      <label htmlFor="si-nc">
        국민의례
        <select id="si-nc" value={v.national_ceremony} onChange={(e) => p({ national_ceremony: e.target.value as DocInputsMap['scenario']['national_ceremony'] })}>
          <option>없음</option>
          <option>약식</option>
          <option>정식</option>
        </select>
      </label>
      <fieldset>
        <legend>사회자</legend>
        <div className="grid-3">
          <label htmlFor="si-mc-name">
            {/* 이름표 글과 안내를 한 줄(한 flex 항목)로 묶어 옆 칸(소속·직위)과 입력칸 높이를 맞춘다 */}
            <span>
              이름 <span className="hint">이 PC에만 저장</span>
            </span>
            <input id="si-mc-name" value={names?.mc ?? ''} disabled={!names} onChange={(e) => names && setNames({ ...names, mc: e.target.value })} />
          </label>
          <label htmlFor="si-mc-aff">
            소속
            <input id="si-mc-aff" value={v.mc.affiliation} onChange={(e) => p({ mc: { ...v.mc, affiliation: e.target.value } })} />
          </label>
          <label htmlFor="si-mc-pos">
            직위
            <input id="si-mc-pos" value={v.mc.position} onChange={(e) => p({ mc: { ...v.mc, position: e.target.value } })} />
          </label>
        </div>
      </fieldset>
      <fieldset>
        <legend>내빈</legend>
        <p className="hint">
          이름은 이 PC의 행사 폴더(private)에만 저장하고, 원고에는 〔내빈:번호〕 표식으로 들어갑니다. 내보낼 때 이름으로 바뀝니다.
        </p>
        {v.guests.length > 0 && (
          <div className="table-wrap">
            <table className="edit-table">
              <thead>
                <tr>
                  <th>번호</th>
                  <th>이름 (이 PC에만)</th>
                  <th>소속</th>
                  <th>직위</th>
                  <th>구분</th>
                  <th>소개 순위</th>
                  <th>역할</th>
                  <th title="학외 AI에는 기본으로 직위만 보내고 소속은 표식으로 바꿉니다">외부 AI에 소속</th>
                  <th>
                    <span className="sr-only">빼기</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {v.guests.map((g, i) => (
                  <tr key={g.no}>
                    <td data-label="번호" className="nowrap">
                      〔내빈:{g.no}〕
                    </td>
                    <td data-label="이름 (이 PC에만)">
                      <input aria-label={`내빈 ${g.no} 이름`} disabled={!names} value={names?.guests[String(g.no)] ?? ''} onChange={(e) => setName(g.no, e.target.value)} />
                    </td>
                    <td data-label="소속">
                      <input aria-label={`내빈 ${g.no} 소속`} value={g.affiliation} onChange={(e) => upd(i, { affiliation: e.target.value })} />
                    </td>
                    <td data-label="직위">
                      <input aria-label={`내빈 ${g.no} 직위`} value={g.position} onChange={(e) => upd(i, { position: e.target.value })} />
                    </td>
                    <td data-label="구분">
                      <input aria-label={`내빈 ${g.no} 구분`} value={g.group} onChange={(e) => upd(i, { group: e.target.value })} placeholder="외부 내빈·본교" />
                    </td>
                    <td data-label="소개 순위">
                      <input className="short" type="number" aria-label={`내빈 ${g.no} 소개 순위`} value={g.rank} onChange={(e) => upd(i, { rank: Number(e.target.value) || 0 })} />
                    </td>
                    <td data-label="역할">
                      <select aria-label={`내빈 ${g.no} 역할`} value={g.role} onChange={(e) => upd(i, { role: e.target.value as Guest['role'] })}>
                        <option>없음</option>
                        <option>인사말씀</option>
                        <option>축사</option>
                      </select>
                    </td>
                    <td data-label="외부 AI에 소속">
                      <label className="check">
                        <input
                          type="checkbox"
                          aria-label={`내빈 ${g.no} 외부 AI에 소속도 보냄`}
                          checked={!!g.send_affiliation}
                          onChange={(e) => upd(i, { send_affiliation: e.target.checked })}
                        />
                        <span>보냄</span>
                      </label>
                    </td>
                    <td className="row-remove">
                      <button type="button" className="secondary small-btn" onClick={() => p({ guests: v.guests.filter((_, j) => j !== i) })}>
                        빼기
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="hint">소개 순위는 높을수록 먼저 소개합니다.</p>
        <p className="hint">
          학외 AI로 만들 때는 내빈의 직위만 보내고 소속은 표식으로 바꿔 끼웁니다. [보냄]을 켠 내빈만 소속도 보냅니다. 명단에서 가져온 내빈은 명단의 설정을 따릅니다.
        </p>
        <button
          type="button"
          className="secondary small-btn"
          onClick={() => p({ guests: [...v.guests, { no: nextNo, affiliation: '', position: '', group: '', rank: 0, role: '없음', send_affiliation: false }] })}
        >
          내빈 추가
        </button>
      </fieldset>
    </>
  )
}

// ---- 보도자료 ----

function PressFields({ v, set }: { v: DocInputsMap['press']; set: unknown }) {
  const p = patcher<DocInputsMap['press']>(set)
  return (
    <>
      <fieldset>
        <legend>유형</legend>
        <div className="check-list">
          {(['사전', '사후'] as const).map((m) => (
            <label key={m} className="check">
              <input type="radio" name="press-mode" checked={v.mode === m} onChange={() => p({ mode: m })} />
              {m === '사전' ? '사전형 (행사 알림)' : '사후형 (결과 보도)'}
            </label>
          ))}
        </div>
      </fieldset>
      <label htmlFor="pr-date">
        배포일
        <input id="pr-date" type="date" value={v.release_date ?? ''} onChange={(e) => p({ release_date: e.target.value || null })} />
      </label>
      {v.mode === '사후' && (
        <>
          <label htmlFor="pr-att">
            실제 참석 인원 (필수)
            <input
              id="pr-att"
              type="number"
              min={0}
              value={v.actual_attendance ?? ''}
              onChange={(e) => p({ actual_attendance: e.target.value === '' ? null : Math.max(0, Number(e.target.value) || 0) })}
            />
          </label>
          <fieldset>
            <legend>결과 (필수)</legend>
            <p className="hint">예: '최우수상 ○○팀'. 실명은 넣지 마세요.</p>
            {v.results.map((r, i) => (
              <div key={i} className="row-gap doc-result-row">
                <input
                  aria-label={`결과 ${i + 1}`}
                  value={r.text}
                  onChange={(e) => p({ results: v.results.map((x, j) => (j === i ? { text: e.target.value } : x)) })}
                />
                <button type="button" className="secondary small-btn" onClick={() => p({ results: v.results.filter((_, j) => j !== i) })}>
                  빼기
                </button>
              </div>
            ))}
            <button type="button" className="secondary small-btn" onClick={() => p({ results: [...v.results, { text: '' }] })}>
              결과 추가
            </button>
          </fieldset>
        </>
      )}
    </>
  )
}
