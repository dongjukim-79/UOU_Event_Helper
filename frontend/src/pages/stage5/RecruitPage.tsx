// 모집 페이지 화면 /events/:id/pages/recruit_page(stage5-design 3-1·6-2·7-3 3 모집) — 화면 갈래 A.
// 틀(머리·상태 단추·남은 응답·검사 판)은 PageFrame, QR은 QrView. 왼쪽 입력(RecruitForm) · 탭 [설정] · [미리보기] · [접수].
// - 입력: 안내 한 줄·참석 응답 방식·정원/정원 초과 동작·마감·물을 칸·부대행사·사용자 문항(5개)·14세 미만 스위치(CAS 저장)
// - [설정]: 참석자에게 보일 행사 사실·동의 묶음 요약(①수집 ②연락 ③주차업체 ④국외 보관 ⑤14세)
// - [미리보기]: 웹 앱 Page.html과 같은 순서로 그린 참석자 화면 모양(아직 저장하지 않은 입력도 보인다). 실제 화면 확인은 시험 상태 주소로
// - [접수]: 시험 신청 관문 안내, 공개 QR, 포스터 QR 칸 넣기, [응답 가져오기] → 3단계 마법사(열 대응부터, 같은 import_id),
//   연락처 변경·취소 '확인 필요'(마법사 충돌 칸), 대기 목록과 [명단으로 올리기], 공개 주소 교체, 구글 쪽 모두 지우기
// 확정 뒤 구글 쪽 원본은 서버가 지운다(질문 8) — 화면은 [새로 보기]로 남은 수만 본다. 자동 주기 확인은 없다(질문 11).
// 응답 값(이름·연락처)은 화면 상태에만 둔다.
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  api,
  attendeeInputsOf,
  errorMessage,
  purgeConfirmText,
  RECRUIT_QUESTION_KINDS,
  type AttendeePageView,
  type EventDetail,
  type Finding,
  type JobView,
  type RecruitInputsView,
  type RecruitPageInputs,
  type RecruitPullResult,
  type RecruitQuestion,
  type RecruitQuestionKind,
  type RosterView,
  type WaitlistFile,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { formatDateKo } from '../../format'
import RosterImport from '../stage3/RosterImport'
import {
  AttendeeJobLine,
  ConfirmDialog,
  errorCode,
  FindingList,
  formatStamp,
  PageActionError,
  PullSummary,
  QrView,
  useAttendeeJob,
  useAttendeePage,
  useAttendeeSettings,
  useLoad,
  useWideScreen,
  type AttendeePageState,
} from './common'
import PageFrame, { type FrameTab } from './PageFrame'
import './recruit.css'

type Tab = 'setup' | 'preview' | 'intake'
const TABS: ReadonlyArray<FrameTab<Tab>> = [
  { id: 'setup', label: '설정' },
  { id: 'preview', label: '미리보기' },
  { id: 'intake', label: '접수' },
]

const QUESTION_IDS = ['q1', 'q2', 'q3', 'q4', 'q5'] as const
const QUESTION_KIND_LABELS: Record<RecruitQuestionKind, string> = {
  choice: '하나 고르기',
  multi: '여럿 고르기',
  short: '짧은 글(100자)',
}
/** 사용자 문항·부대행사 이름에 쓰면 안 되는 낱말(서버 recruit.sensitive_word의 화면 쪽 미리 알림 — 서버가 다시 막는다). */
const SENSITIVE_WORDS = ['주민', '생년월일', '생일', '주소', '계좌', '학번', '여권', '카드번호', '비밀번호']

// ---- 날짜(서버는 +09:00 ISO, 입력 칸은 datetime-local) ---------------------------------------

/** ISO → 한국 시각 'YYYY-MM-DDTHH:MM'(브라우저 시간대와 무관). */
function kstLocal(iso: string | null | undefined): string {
  if (!iso) return ''
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  return new Date(t + 9 * 3600_000).toISOString().slice(0, 16)
}

/** datetime-local 값 → '+09:00' ISO. 비면 null. */
function fromKstLocal(v: string): string | null {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(v) ? `${v}:00+09:00` : null
}

/** '2026. 12. 3.(목) 18:00' */
function kstText(iso: string | null | undefined): string {
  const l = kstLocal(iso)
  return l ? `${formatDateKo(l)} ${l.slice(11, 16)}` : ''
}

function addDaysText(iso: string | null | undefined, days: number): string {
  if (!iso) return ''
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  return formatDateKo(new Date(t + 9 * 3600_000 + days * 86400_000).toISOString().slice(0, 10), false)
}

function hasSensitive(s: string): boolean {
  const t = s.replace(/\s/g, '')
  return SENSITIVE_WORDS.some((w) => t.includes(w))
}

/** 저장 전 화면 쪽 확인(서버 recruit.question_errors와 같은 뜻 — 서버가 다시 본다). */
function recruitFormErrors(inp: RecruitPageInputs): string[] {
  const out: string[] = []
  inp.questions.forEach((q, i) => {
    const n = i + 1
    if (!q.label.trim()) out.push(`추가 문항 ${n}의 질문이 비었습니다.`)
    if (hasSensitive(q.label) || q.options.some(hasSensitive)) out.push(`추가 문항 ${n}에 주민번호·생년월일·주소·계좌·학번 같은 민감 정보를 묻는 낱말이 있습니다.`)
    if (q.kind !== 'short') {
      const opts = q.options.map((o) => o.trim()).filter(Boolean)
      if (opts.length < 2) out.push(`추가 문항 ${n}(고르기)에는 보기가 둘 이상 있어야 합니다.`)
      if (new Set(opts).size !== opts.length) out.push(`추가 문항 ${n}의 보기가 겹칩니다.`)
      if (opts.some((o) => o.length > 40 || o.includes('|') || o.includes(','))) out.push(`추가 문항 ${n}의 보기는 40자 이하, '|'·',' 없이 씁니다.`)
    }
  })
  const subs = inp.sub_events.map((s) => s.trim())
  if (subs.some((s) => !s || s.length > 40 || s.includes('|') || s.includes(',')) || new Set(subs).size !== subs.length)
    out.push("부대행사 이름은 비지 않고 겹치지 않게 40자 이하, '|'·',' 없이 씁니다.")
  if (subs.some(hasSensitive)) out.push('부대행사 이름에 민감 정보를 묻는 낱말이 있습니다.')
  if (inp.capacity !== null && inp.capacity < 1) out.push('모집인원(정원)은 1명 이상이어야 합니다.')
  return out
}

/** 저장 본문: 보기 칸의 빈 줄을 걷는다(짧은 글은 보기를 두지 않는다). */
/** 서버가 지키는 칸(올리기·상태·교체가 바꾸는 것)만. */
function pickServerRecruit(v: RecruitPageInputs): Partial<RecruitPageInputs> {
  const o = v as unknown as Record<string, unknown>
  const keys = ['page_id', 'tokens', 'prev_tokens', 'last_seq', 'test_checked_at', 'consent_version', 'status']
  return Object.fromEntries(keys.filter((k) => k in o).map((k) => [k, o[k]])) as Partial<RecruitPageInputs>
}

function cleanInputs(inp: RecruitPageInputs): RecruitPageInputs {
  return {
    ...inp,
    intro: inp.intro.trim(),
    sub_events: inp.sub_events.map((s) => s.trim()),
    questions: inp.questions.map((q) => ({
      ...q,
      label: q.label.trim(),
      options: q.kind === 'short' ? [] : q.options.map((o) => o.trim()).filter(Boolean),
      to_tag: q.kind === 'short' ? false : q.to_tag,
    })),
  }
}

// ---- 화면 -------------------------------------------------------------------------------

export default function RecruitPage({ eventId }: { eventId: string }) {
  const state = useAttendeePage(eventId, 'recruit_page')
  const [tab, setTab] = useState<Tab>('setup')
  const wide = useWideScreen()
  const event = useLoad<EventDetail>(() => api.getEvent(eventId), [eventId])
  const form = useRecruitInputs(eventId, state)
  const view = state.data
  return (
    <PageFrame
      eventId={eventId}
      module="recruit_page"
      state={state}
      tabs={TABS}
      tab={tab}
      onTab={setTab}
      left={<RecruitForm form={form} readOnly={!wide} />}
      dirty={form.dirty}
    >
      {tab === 'setup' && <SetupTab form={form} detail={event.data} view={view} />}
      {tab === 'preview' && <PreviewTab form={form} detail={event.data} />}
      {tab === 'intake' && view && <IntakeTab eventId={eventId} state={state} view={view} readOnly={!wide} />}
    </PageFrame>
  )
}

// ---- 입력 상태(왼쪽 칸과 [설정]·[미리보기] 탭이 함께 본다) ------------------------------------

interface RecruitInputsState {
  saved: RecruitInputsView | null
  draft: RecruitPageInputs | null
  /** 일부 칸만 바꾼다(앞 변경 위에 차례로 쌓인다 — 한 번에 여러 단추를 눌러도 덮지 않게). */
  patch: (p: Partial<RecruitPageInputs>) => void
  dirty: boolean
  busy: boolean
  loadError: string | null
  saveError: unknown
  clearSaveError: () => void
  note: string | null
  save: () => Promise<void>
  revert: () => void
  reload: () => Promise<void>
}

function useRecruitInputs(eventId: string, page: AttendeePageState): RecruitInputsState {
  const [saved, setSaved] = useState<RecruitInputsView | null>(null)
  const [draft, setDraft] = useState<RecruitPageInputs | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<unknown>(null)
  const [note, setNote] = useState<string | null>(null)
  const { reload: reloadPage, inputsSeq } = page
  const savedRef = useRef(saved)
  savedRef.current = saved

  // [페이지 올리기]·[접수 열기/닫기]·[공개 주소 바꾸기]는 서버가 입력 파일(status·page_id·tokens)을 다시 쓴다 —
  // CAS 기준(sha256)과 서버 칸만 다시 받고 고치던 칸은 지킨다(안 그러면 다음 [저장]이 409)
  useEffect(() => {
    if (!inputsSeq) return
    void api.getRecruitInputs(eventId).then(
      (v) => {
        const old = savedRef.current
        setDraft((d) => {
          if (!d) return v.inputs
          if (old && JSON.stringify(cleanInputs(d)) === JSON.stringify(cleanInputs(old.inputs))) return v.inputs
          return { ...d, ...pickServerRecruit(v.inputs) }
        })
        setSaved(v)
      },
      () => undefined,
    )
  }, [inputsSeq, eventId])

  const reload = useCallback(async () => {
    setLoadError(null)
    try {
      const v = await api.getRecruitInputs(eventId)
      setSaved(v)
      setDraft(v.inputs)
    } catch (e) {
      setLoadError(errorMessage(e))
    }
  }, [eventId])
  useEffect(() => {
    void reload()
  }, [reload])

  const dirty = !!saved && !!draft && JSON.stringify(cleanInputs(draft)) !== JSON.stringify(cleanInputs(saved.inputs))

  const save = async () => {
    if (!saved || !draft) return
    setBusy(true)
    setSaveError(null)
    setNote(null)
    const before = saved.inputs.under14
    try {
      const v = await api.saveRecruitInputs(eventId, { inputs: cleanInputs(draft), base_sha256: saved.sha256 })
      setSaved(v)
      setDraft(v.inputs)
      let msg = '저장했습니다.'
      // 14세 미만 스위치는 행사 단위 — 전자서명 입력도 같은 값으로(stage5-design 2-8, 질문 5)
      if (v.inputs.under14 !== before) msg += ' ' + (await syncUnder14(eventId, v.inputs.under14))
      setNote(msg)
      void reloadPage()
    } catch (e) {
      setSaveError(e)
    } finally {
      setBusy(false)
    }
  }

  return {
    saved,
    draft,
    patch: (p) => {
      setNote(null)
      setDraft((d) => (d ? { ...d, ...p } : d))
    },
    dirty,
    busy,
    loadError,
    saveError,
    clearSaveError: () => setSaveError(null),
    note,
    save,
    revert: () => saved && setDraft(saved.inputs),
    reload,
  }
}

/** 전자서명 입력의 under14를 같은 값으로. 전자서명 모듈이 닫혀 있으면(404) 할 일이 없다. */
async function syncUnder14(eventId: string, value: boolean): Promise<string> {
  try {
    const cur = await api.getAttendeeInputs(eventId, 'esign')
    if (cur.inputs.under14 === value) return ''
    await api.saveAttendeeInputs(eventId, 'esign', { inputs: { ...cur.inputs, under14: value }, base_sha256: cur.sha256 })
    return '전자서명 입력의 14세 미만 스위치도 같은 값으로 바꿨습니다.'
  } catch (e) {
    if (errorCode(e) === 'not_found') return ''
    return `전자서명 입력의 14세 미만 스위치는 바꾸지 못했습니다(${errorMessage(e)}). 전자서명 화면에서 같은 값으로 맞추세요.`
  }
}

// ---- 왼쪽: 모집 입력 ---------------------------------------------------------------------

function RecruitForm({ form, readOnly }: { form: RecruitInputsState; readOnly: boolean }) {
  const { draft, saved } = form
  if (form.loadError) return <ErrorBox message={form.loadError} />
  if (!draft || !saved) return <p className="muted small">입력을 읽는 중…</p>
  const sug = saved.suggestions
  const set = form.patch
  const errors = recruitFormErrors(draft)
  const carAuto = draft.ask_car === null
  const carOn = carAuto ? sug.ask_car : draft.ask_car
  const free = QUESTION_IDS.filter((id) => !draft.questions.some((q) => q.id === id))
  const setQ = (i: number, q: RecruitQuestion) => set({ questions: draft.questions.map((x, j) => (j === i ? q : x)) })

  return (
    <section className="card s5r-form" aria-labelledby="s5r-form-h">
      <h2 id="s5r-form-h">모집 입력</h2>
      {readOnly && <p className="small muted">좁은 화면에서는 보기만 합니다. 고치려면 넓은 화면에서 여세요.</p>}
      <fieldset disabled={readOnly || form.busy} className="s5r-fs">
        <label htmlFor="s5r-intro">
          안내 한 줄 <span className="small muted">({draft.intro.length}/200)</span>
          <textarea id="s5r-intro" rows={2} maxLength={200} value={draft.intro} onChange={(e) => set({ intro: e.target.value })} />
        </label>
        {sug.intro && sug.intro !== draft.intro && (
          <p className="small">
            제안: <span className="muted">{sug.intro}</span>{' '}
            <button type="button" className="secondary small-btn" onClick={() => set({ intro: sug.intro })}>
              제안값 넣기
            </button>
          </p>
        )}

        <fieldset>
          <legend>참석 응답</legend>
          <label className="check">
            <input type="radio" name="s5r-mode" checked={draft.attendance_mode === 'apply'} onChange={() => set({ attendance_mode: 'apply' })} /> 공개 모집(신청 = 참석)
          </label>
          <label className="check">
            <input type="radio" name="s5r-mode" checked={draft.attendance_mode === 'rsvp'} onChange={() => set({ attendance_mode: 'rsvp' })} /> 초대 회신(참석·불참 고르기)
          </label>
        </fieldset>

        <div className="s5r-2col">
          <label htmlFor="s5r-cap">
            모집인원(정원)
            <input
              id="s5r-cap"
              type="number"
              min={1}
              inputMode="numeric"
              value={draft.capacity ?? ''}
              placeholder="없음"
              onChange={(e) => set({ capacity: e.target.value === '' ? null : Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
            />
          </label>
          <label htmlFor="s5r-full">
            정원이 차면
            <select id="s5r-full" value={draft.on_full} disabled={draft.capacity === null} onChange={(e) => set({ on_full: e.target.value as 'close' | 'waitlist' })}>
              <option value="close">신청 마감(기본)</option>
              <option value="waitlist">대기자로 받기</option>
            </select>
          </label>
        </div>
        {draft.on_full === 'waitlist' && draft.capacity !== null && (
          <p className="small muted">대기자는 명단에 넣지 않고 따로 둡니다. 자리가 나면 [접수] 탭에서 사람이 [명단으로 올리기]를 누릅니다(자동 승격 없음).</p>
        )}

        <label htmlFor="s5r-deadline">
          신청 마감 일시
          <input
            id="s5r-deadline"
            type="datetime-local"
            value={kstLocal(draft.deadline)}
            onChange={(e) => set({ deadline: fromKstLocal(e.target.value) })}
          />
        </label>
        {sug.deadline && kstLocal(sug.deadline) !== kstLocal(draft.deadline) && (
          <p className="small">
            제안: {kstText(sug.deadline)}(모집 마감·명단 정리 업무 날짜){' '}
            <button type="button" className="secondary small-btn" onClick={() => set({ deadline: sug.deadline })}>
              제안값 넣기
            </button>
          </p>
        )}

        <fieldset>
          <legend>물을 칸</legend>
          <p className="small muted">성명·소속은 늘 묻습니다(필수). 전화·이메일은 &lsquo;안내 연락 동의&rsquo;를 한 사람만 저장합니다.</p>
          <label className="check">
            <input type="checkbox" checked={draft.ask_position} onChange={(e) => set({ ask_position: e.target.checked })} /> 직위
          </label>
          <label className="check">
            <input type="checkbox" checked={draft.ask_phone} onChange={(e) => set({ ask_phone: e.target.checked })} /> 휴대전화
          </label>
          <label className="check">
            <input type="checkbox" checked={draft.ask_email} onChange={(e) => set({ ask_email: e.target.checked })} /> 이메일
          </label>
          <label htmlFor="s5r-car">
            차량번호
            <select
              id="s5r-car"
              value={carAuto ? 'auto' : draft.ask_car ? 'on' : 'off'}
              onChange={(e) => set({ ask_car: e.target.value === 'auto' ? null : e.target.value === 'on' })}
            >
              <option value="auto">자동 — 주차 모듈이 켜진 행사면 묻기(지금: {sug.ask_car ? '묻기' : '묻지 않음'})</option>
              <option value="on">묻기</option>
              <option value="off">묻지 않기</option>
            </select>
          </label>
          {carOn && <p className="small muted">차량번호 칸은 &lsquo;주차 관리 업체 제공 동의&rsquo;를 한 사람에게만 열립니다.</p>}
        </fieldset>

        <fieldset>
          <legend>부대행사 참석(3개까지)</legend>
          <p className="small muted">오찬·만찬처럼 따로 묻는 것. 응답은 명단 표지(tags)로 들어갑니다.</p>
          {draft.sub_events.map((s, i) => (
            <div key={i} className="row-gap s5r-line">
              <input
                aria-label={`부대행사 ${i + 1}`}
                value={s}
                maxLength={40}
                placeholder="예: 오찬"
                onChange={(e) => set({ sub_events: draft.sub_events.map((x, j) => (j === i ? e.target.value : x)) })}
              />
              <button type="button" className="secondary small-btn" onClick={() => set({ sub_events: draft.sub_events.filter((_, j) => j !== i) })}>
                빼기
              </button>
            </div>
          ))}
          {draft.sub_events.length < 3 && (
            <button type="button" className="secondary small-btn" onClick={() => set({ sub_events: [...draft.sub_events, ''] })}>
              부대행사 더하기
            </button>
          )}
        </fieldset>

        <fieldset>
          <legend>추가 문항(5개까지)</legend>
          <p className="small muted">
            주민번호·생년월일·주소·계좌·학번은 묻지 않습니다. 고르기 답은 명단 표지로, 짧은 글은 명단 밖 곁 기록으로 갑니다.
          </p>
          {draft.questions.map((q, i) => (
            <QuestionEditor
              key={q.id}
              n={i + 1}
              q={q}
              onChange={(nq) => setQ(i, nq)}
              onRemove={() => set({ questions: draft.questions.filter((_, j) => j !== i) })}
            />
          ))}
          {free.length > 0 && (
            <button
              type="button"
              className="secondary small-btn"
              onClick={() =>
                set({ questions: [...draft.questions, { id: free[0], label: '', kind: 'choice', options: ['', ''], required: false, to_tag: true }] })
              }
            >
              문항 더하기
            </button>
          )}
        </fieldset>

        <fieldset>
          <legend>참석자 나이</legend>
          <label className="check">
            <input type="checkbox" checked={draft.under14} onChange={(e) => set({ under14: e.target.checked })} /> 만 14세 미만이 참석하는 행사
          </label>
          {draft.under14 && (
            <p className="small warn-text" role="note">
              켜면 웹 신청과 전자서명을 모두 막습니다. 종이 동의서(법정대리인 서명)로 받으세요. 저장하면 전자서명 입력도 같은 값으로 바꿉니다.
            </p>
          )}
        </fieldset>
      </fieldset>

      {errors.length > 0 && (
        <ul className="small error-text s5r-errors">
          {errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
      <PageActionError error={form.saveError} onClose={form.clearSaveError} onReload={() => void form.reload()} />
      {!readOnly && (
        <div className="row-gap wrap">
          <button type="button" disabled={form.busy || !form.dirty || errors.length > 0} onClick={() => void form.save()}>
            {form.busy ? '저장 중…' : '입력 저장'}
          </button>
          {form.dirty && (
            <button type="button" className="secondary" disabled={form.busy} onClick={form.revert}>
              되돌리기
            </button>
          )}
          {form.note && !form.dirty && (
            <span className="small" role="status">
              {form.note}
            </span>
          )}
        </div>
      )}
      {form.dirty && <p className="small muted">저장한 뒤 [페이지 올리기]·[다시 올리기]를 해야 참석자 화면이 바뀝니다.</p>}
    </section>
  )
}

function QuestionEditor({ n, q, onChange, onRemove }: { n: number; q: RecruitQuestion; onChange: (q: RecruitQuestion) => void; onRemove: () => void }) {
  const set = (patch: Partial<RecruitQuestion>) => onChange({ ...q, ...patch })
  const idBase = `s5r-q-${q.id}`
  return (
    <div className="s5r-q" role="group" aria-label={`추가 문항 ${n}`}>
      <label htmlFor={`${idBase}-label`}>
        문항 {n} 질문 <span className="small muted">({q.label.length}/60)</span>
        <input id={`${idBase}-label`} value={q.label} maxLength={60} onChange={(e) => set({ label: e.target.value })} />
      </label>
      <div className="s5r-2col">
        <label htmlFor={`${idBase}-kind`}>
          종류
          <select
            id={`${idBase}-kind`}
            value={q.kind}
            onChange={(e) => {
              const kind = e.target.value as RecruitQuestionKind
              set({ kind, options: kind === 'short' ? [] : q.options.length ? q.options : ['', ''], to_tag: kind !== 'short' })
            }}
          >
            {RECRUIT_QUESTION_KINDS.map((k) => (
              <option key={k} value={k}>
                {QUESTION_KIND_LABELS[k]}
              </option>
            ))}
          </select>
        </label>
        <label className="check s5r-req">
          <input type="checkbox" checked={q.required} onChange={(e) => set({ required: e.target.checked })} /> 필수
        </label>
      </div>
      {q.kind !== 'short' && (
        <>
          <label htmlFor={`${idBase}-opts`}>
            보기(한 줄에 하나, 10개까지)
            <textarea
              id={`${idBase}-opts`}
              rows={3}
              value={q.options.join('\n')}
              onChange={(e) => set({ options: e.target.value.split('\n').slice(0, 10) })}
            />
          </label>
          <label className="check">
            <input type="checkbox" checked={q.to_tag} onChange={(e) => set({ to_tag: e.target.checked })} /> 고른 답을 명단 표지로 넣기
          </label>
        </>
      )}
      <button type="button" className="secondary small-btn" onClick={onRemove}>
        문항 빼기
      </button>
    </div>
  )
}

// ---- [설정] 탭: 참석자에게 보일 사실·동의 묶음 ------------------------------------------------

function SetupTab({ form, detail, view }: { form: RecruitInputsState; detail: EventDetail | null; view: AttendeePageView | null }) {
  const settings = useAttendeeSettings()
  const inp = form.draft
  if (!inp || !form.saved) return <p className="muted small">입력을 읽는 중…</p>
  const ev = detail?.event
  const carOn = inp.ask_car === null ? form.saved.suggestions.ask_car : inp.ask_car
  const contactAsked = inp.ask_phone || inp.ask_email
  const purgeText = addDaysText(inp.window.closes_at ?? inp.deadline, 7)
  const facts: Array<[string, ReactNode]> = [
    ['행사명', ev?.title ?? '…'],
    ['일시', ev ? `${kstText(ev.starts_at)}${ev.ends_at ? ` ~ ${kstLocal(ev.ends_at).slice(11, 16)}` : ''}` : '…'],
    ['장소', ev?.venue.name || <span className="muted">(없음)</span>],
    ['대상', ev?.audience.description || <span className="muted">(없음)</span>],
    ['모집인원', inp.capacity ? `${inp.capacity}명${inp.on_full === 'waitlist' ? ' · 차면 대기 접수' : ' · 차면 마감'}` : <span className="muted">정하지 않음</span>],
    ['신청 기간', inp.deadline ? `${kstText(inp.deadline)}까지` : <span className="error-text">마감 일시 없음</span>],
    ['주관 부서', ev?.organizer.department || <span className="error-text">없음 — 행사 기본정보에서 넣으세요</span>],
  ]
  const bundles: Array<{ title: string; req: boolean; on: boolean; detail: string }> = [
    { title: '① 개인정보 수집·이용 동의', req: true, on: true, detail: '목적·항목·보유 기간·거부권과 불이익(보유 기간은 명단 파기 규칙의 날짜로 끼움)' },
    { title: '② 안내 연락(문자·메일) 연락처 수집·이용 동의', req: false, on: contactAsked, detail: '동의하지 않으면 전화·이메일 칸을 비우게 하고 서버도 저장하지 않음' },
    { title: '③ 차량번호 주차 관리 업체 제공 동의', req: false, on: !!carOn, detail: '제공받는 자·목적·항목·보유 기간·거부권(법 제17조② 5항목)' },
    {
      title: '④ 개인정보 국외 보관 동의',
      req: true,
      on: true,
      detail: `Google LLC(미국 등) · 제출 즉시 · 늦어도 ${purgeText || '마감 + 7일'} 삭제 · 이전받는 자 연락처 ${settings?.google_contact ? '있음' : '없음'}`,
    },
    { title: '⑤ 만 14세 이상입니다', req: true, on: true, detail: '필수 확인' },
  ]
  return (
    <div className="s5r-tab">
      {inp.under14 && (
        <ErrorBox message="만 14세 미만 참석 행사입니다 — 웹 신청을 열 수 없습니다.">
          <p className="small">종이 동의서(법정대리인 서명)로 신청을 받으세요. 스위치는 왼쪽 &lsquo;참석자 나이&rsquo;에서 끕니다.</p>
        </ErrorBox>
      )}
      <section className="card" aria-labelledby="s5r-facts-h">
        <h3 id="s5r-facts-h">페이지 머리(행사 기본정보에서)</h3>
        <dl className="s5r-facts">
          {facts.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
        <p className="small muted">
          올린 뒤 행사 사실·문항·고지 등이 바뀌면 &lsquo;올린 페이지 바뀜(…)&rsquo; 띠와 [다시 올리기]가 뜹니다. 자동으로 다시
          올리지 않습니다.
          {view?.published_at && ` 마지막으로 올린 때: ${formatStamp(view.published_at)}.`}
        </p>
      </section>
      <section className="card" aria-labelledby="s5r-consent-h">
        <h3 id="s5r-consent-h">동의 묶음(모두 체크하지 않은 채로 시작)</h3>
        <ul className="s5r-bundles">
          {bundles.map((b) => (
            <li key={b.title} className={b.on ? undefined : 's5r-off'}>
              <strong>{b.title}</strong> {b.on ? <Badge tone={b.req ? 'warn' : 'plain'}>{b.req ? '필수' : '선택'}</Badge> : <Badge tone="plain">이 페이지에 없음</Badge>}
              <p className="small muted">{b.detail}</p>
            </li>
          ))}
        </ul>
        {!settings?.google_contact && (
          <p className="small error-text">국외 보관 고지의 &lsquo;이전받는 자 연락처&rsquo;가 비어 있어 올릴 수 없습니다. 설정 &gt; 참석자 페이지에서 넣으세요.</p>
        )}
        <p className="small muted">동의 문구 원문은 웹 앱 페이지(Page.html)가 그립니다. 확인 메일·문자는 보내지 않습니다.</p>
      </section>
    </div>
  )
}

// ---- [미리보기] 탭: Page.html과 같은 순서로 그린 참석자 화면 모양 ------------------------------

function PreviewTab({ form, detail }: { form: RecruitInputsState; detail: EventDetail | null }) {
  const inp = form.draft
  if (!inp || !form.saved) return <p className="muted small">입력을 읽는 중…</p>
  const ev = detail?.event
  const dept = ev?.organizer.department || '(주관 부서)'
  const title = ev?.title || '(행사명)'
  const carOn = inp.ask_car === null ? form.saved.suggestions.ask_car : inp.ask_car
  const contactAsked = inp.ask_phone || inp.ask_email
  return (
    <div className="s5r-tab">
      <InfoBox>
        참석자 화면의 <strong>모양</strong>만 보입니다(저장 전 입력 포함). 동의 문구의 날짜·연락처는 올릴 때 정해집니다. 실제 화면은 [접수] 탭의 주소를 시험 상태에서 열어 확인하세요.
      </InfoBox>
      <div className="s5r-phone" aria-label="참석자 화면 미리보기">
        <p className="s5r-pv-banner">
          울산대학교 {dept} {title} 신청 페이지입니다. 이 주소가 맞는지는 부서 공지(공문·홈페이지)에 실린 주소와 비교하거나 문의처로 확인하세요.
        </p>
        <h4 className="s5r-pv-title">{title}</h4>
        <p className="small muted">{[ev ? kstText(ev.starts_at) : '', ev?.venue.name, '참가 신청'].filter(Boolean).join(' · ')}</p>
        {inp.deadline && <p className="small">접수 기간: {kstText(inp.deadline)}까지</p>}
        {inp.intro && <p>{inp.intro}</p>}
        {inp.under14 ? (
          <p className="s5r-pv-notice">이 행사는 웹 신청을 받지 않습니다(만 14세 미만 참석 행사 — 종이 동의서).</p>
        ) : (
          <div className="s5r-pv-form">
            <PvField label="성명" req />
            <PvField label="소속" req />
            {inp.ask_position && <PvField label="직위" />}
            {inp.ask_phone && <PvField label="휴대전화" hint="안내 연락 동의를 한 경우에만 저장합니다." />}
            {inp.ask_email && <PvField label="이메일" hint="안내 연락 동의를 한 경우에만 저장합니다." />}
            {inp.attendance_mode === 'rsvp' && <PvChoice legend="참석 여부 (필수)" options={['참석', '불참']} />}
            {inp.sub_events.length > 0 && <PvChoice legend="부대행사 참석 (해당하는 것만)" options={inp.sub_events.map((s) => s || '(이름 없음)')} multi />}
            {inp.questions.map((q) =>
              q.kind === 'short' ? (
                <PvField key={q.id} label={q.label || '(질문 없음)'} req={q.required} />
              ) : (
                <PvChoice
                  key={q.id}
                  legend={`${q.label || '(질문 없음)'} ${q.required ? '(필수)' : '(선택)'}`}
                  options={q.options.filter((o) => o.trim())}
                  multi={q.kind === 'multi'}
                />
              ),
            )}
            <PvConsent title="개인정보 수집·이용 동의" req />
            {contactAsked && <PvConsent title="안내 연락(문자·메일)을 위한 연락처 수집·이용 동의" />}
            {carOn && (
              <>
                <PvConsent title="차량번호의 주차 관리 업체 제공 동의" />
                <PvField label="차량번호" hint="주차 관리 업체 제공에 동의하면 적을 수 있습니다." />
              </>
            )}
            <PvConsent title="개인정보 국외 보관 동의" req />
            <PvConsent title="만 14세 이상입니다" req />
            <span className="s5r-pv-btn">{inp.attendance_mode === 'rsvp' ? '회신하기' : '신청하기'}</span>
            <p className="small muted s5r-pv-cancel">▸ 이미 신청했고 취소하려면</p>
          </div>
        )}
      </div>
    </div>
  )
}

function PvField({ label, req = false, hint }: { label: string; req?: boolean; hint?: string }) {
  return (
    <div className="s5r-pv-field">
      <span>
        {label} <span className="small muted">{req ? '(필수)' : '(선택)'}</span>
      </span>
      <span className="s5r-pv-input" aria-hidden="true" />
      {hint && <span className="small muted">{hint}</span>}
    </div>
  )
}

function PvChoice({ legend, options, multi = false }: { legend: string; options: string[]; multi?: boolean }) {
  return (
    <div className="s5r-pv-field">
      <span>{legend}</span>
      <span className="s5r-pv-opts">
        {options.map((o, i) => (
          <span key={`${o}-${i}`}>
            {multi ? '☐' : '○'} {o}
          </span>
        ))}
      </span>
    </div>
  )
}

function PvConsent({ title, req = false }: { title: string; req?: boolean }) {
  return (
    <div className="s5r-pv-consent">
      ☐ {title} {req ? '(필수)' : '(선택)'}
    </div>
  )
}

// ---- [접수] 탭 -------------------------------------------------------------------------

function IntakeTab({ eventId, state, view, readOnly }: { eventId: string; state: AttendeePageState; view: AttendeePageView; readOnly: boolean }) {
  const inputs = attendeeInputsOf('recruit_page', view)
  const link = view.links.apply
  const [pull, setPull] = useState<RecruitPullResult | null>(null)
  const [pullError, setPullError] = useState<string | null>(null)
  const [roster, setRoster] = useState<RosterView | null>(null)
  const [wizardOpen, setWizardOpen] = useState(false)
  const [startError, setStartError] = useState<unknown>(null)
  const [waitKey, setWaitKey] = useState(0)
  const { reload } = state

  const loadRoster = useCallback(async () => {
    try {
      setRoster(await api.getRoster(eventId))
    } catch (e) {
      setPullError(errorMessage(e))
    }
  }, [eventId])

  const onFinish = useCallback(
    async (j: JobView) => {
      void reload()
      if (j.state !== 'done') return
      try {
        const r = await api.getRecruitPull(eventId, j.id)
        setPull(r)
        setWaitKey((k) => k + 1)
        if (r.import_id && r.preview) {
          await loadRoster()
          setWizardOpen(true)
        }
      } catch (e) {
        setPullError(errorMessage(e))
      }
    },
    [eventId, reload, loadRoster],
  )
  const job = useAttendeeJob(view.running_job, (j) => void onFinish(j))

  const startPull = async () => {
    setStartError(null)
    setPullError(null)
    setPull(null)
    setWizardOpen(false)
    try {
      job.start(await api.startRecruitPull(eventId))
    } catch (e) {
      setStartError(e)
    }
  }

  const canPull = view.status !== 'draft' && !!inputs.page_id
  return (
    <div className="s5r-tab">
      {view.status === 'draft' && (
        <InfoBox>
          먼저 위의 [페이지 올리기(시험)]를 누르세요. 처음 올리면 &lsquo;시험 중&rsquo; 상태가 되고 아래에 신청 주소와 QR이 생깁니다.
        </InfoBox>
      )}
      {view.status === 'test' && <TestGate link={link} checked={!!inputs.test_checked_at} />}

      <section className="card" aria-labelledby="s5r-qr-h">
        <h3 id="s5r-qr-h">신청 주소·QR</h3>
        <QrView
          eventId={eventId}
          module="recruit_page"
          access="apply"
          link={link}
          caption={inputs.capacity ? `정원 ${inputs.capacity}명` : undefined}
        />
        {link && <PublicNoticeHint />}
        {link && !readOnly && <PosterQrButton eventId={eventId} />}
        {link && !readOnly && <RotateButton state={state} />}
      </section>

      <section className="card" aria-labelledby="s5r-pull-h">
        <h3 id="s5r-pull-h">응답 가져오기</h3>
        <p className="small">
          가져온 신청 <strong>{view.imported}</strong>명{inputs.capacity ? ` / 정원 ${inputs.capacity}명` : ''}
          {view.last_pulled_at && <span className="muted"> · 마지막 가져오기 {formatStamp(view.last_pulled_at)}</span>}
        </p>
        <p className="small muted">
          새 응답만 받아(가져오기 커서) 3단계 명단 가져오기 마법사의 열 대응·병합 미리보기로 넘깁니다. 시험 신청은 병합에서 빠지고 바로 지웁니다. [명단에 반영]으로 확정하면
          가져온 응답을 구글 쪽에서 지웁니다.
        </p>
        {!readOnly && (
          <button type="button" disabled={!canPull || job.active || wizardOpen} onClick={() => void startPull()}>
            {job.active ? '가져오는 중…' : '응답 가져오기'}
          </button>
        )}
        {readOnly && <p className="small muted">가져오기·명단 반영은 넓은 화면에서 합니다.</p>}
        <AttendeeJobLine state={job} />
        <PageActionError error={startError} onClose={() => setStartError(null)} />
        {pullError && <ErrorBox message={pullError} />}
        {pull && (
          <PullSummary result={pull}>
            {pull.import_id && !wizardOpen && (
              <p className="small muted">마법사를 닫았습니다. 확정하지 않은 응답은 다음 [응답 가져오기]에 다시 들어옵니다.</p>
            )}
          </PullSummary>
        )}
      </section>

      {wizardOpen && pull?.preview && roster && (
        <RosterImport
          key={pull.preview.import_id}
          eventId={eventId}
          roster={roster}
          initial={pull.preview}
          title="모집 응답을 명단에 반영"
          onDone={(v) => {
            setRoster(v)
            setWizardOpen(false)
            setPull(null)
            setWaitKey((k) => k + 1)
            void reload()
          }}
          onClose={() => setWizardOpen(false)}
          onReloadRoster={() => void loadRoster()}
        />
      )}

      <WaitlistCard eventId={eventId} refreshKey={waitKey} capacity={inputs.capacity} readOnly={readOnly} />

      {inputs.page_id && !readOnly && <RemotePurgeCard eventId={eventId} pageId={inputs.page_id} onDone={() => void reload()} />}
    </div>
  )
}

/** 시험 신청 관문(질문 22): 시험 상태 주소로 1건 → [응답 가져오기]에 보이면 [접수 열기]가 열린다. */
function TestGate({ link, checked }: { link: string | undefined; checked: boolean }) {
  return (
    <section className={`card s5r-gate${checked ? ' done' : ''}`} aria-labelledby="s5r-gate-h">
      <h3 id="s5r-gate-h">
        시험 신청 {checked ? <Badge tone="ok">확인함</Badge> : <Badge tone="warn">아직</Badge>}
      </h3>
      {checked ? (
        <p className="small">시험 신청이 들어온 것을 확인했습니다. 위의 [접수 열기]로 참석자 신청을 받으세요.</p>
      ) : (
        <ol className="small s5-steps">
          <li>
            아래 신청 주소를 휴대전화나 다른 브라우저로 엽니다{link ? ' — ' : ''}
            {link && (
              <a href={link} target="_blank" rel="noopener noreferrer">
                새 창에서 열기
              </a>
            )}
            . 화면 위에 &lsquo;시험 접수 중&rsquo; 띠가 보입니다.
          </li>
          <li>지어낸 이름(예: 가상01)으로 신청 1건을 냅니다. 시험 표시가 붙어 명단에 들어가지 않습니다.</li>
          <li>[응답 가져오기]를 누릅니다. 시험 신청이 보이면 확인 시각이 적히고 구글 쪽에서 바로 지웁니다.</li>
          <li>[접수 열기]가 열립니다.</li>
        </ol>
      )}
    </section>
  )
}

function PublicNoticeHint() {
  return (
    <p className="small muted">
      이 주소를 공문·부서 홈페이지 공지에도 함께 싣으세요. 참석자는 공지에 실린 주소와 비교해 부서 페이지가 맞는지 확인합니다. 외부 단축 주소는 쓰지 않습니다.
    </p>
  )
}

/** 모집 주소를 포스터 QR 칸에(비어 있을 때만, 다른 주소가 있으면 바꿀지 묻는다). */
function PosterQrButton({ eventId }: { eventId: string }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [ask, setAsk] = useState(false)
  const go = async (replace: boolean) => {
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      const r = await api.recruitPosterQr(eventId, { replace })
      if (r.result === 'other' && !replace) {
        setAsk(true)
        return
      }
      setAsk(false)
      setMsg(
        r.result === 'filled'
          ? '포스터 QR 칸에 모집 주소를 넣었습니다. 포스터·현수막·슬라이드에 ‘바뀜’이 뜨면 다시 만드세요.'
          : r.result === 'same'
            ? '포스터 QR 칸에 이미 모집 주소가 들어 있습니다.'
            : '넣을 주소가 없습니다.',
      )
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="s5r-subline">
      <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void go(false)}>
        포스터 QR 칸에 넣기
      </button>
      {msg && (
        <span className="small" role="status">
          {msg}
        </span>
      )}
      {error && <span className="small error-text">{error}</span>}
      <ConfirmDialog
        open={ask}
        title="포스터 QR 칸에 다른 주소가 있습니다 — 모집 주소로 바꿀까요?"
        confirmLabel="모집 주소로 바꾸기"
        busy={busy}
        onConfirm={() => void go(true)}
        onCancel={() => setAsk(false)}
      >
        <p className="small">바꾸면 이미 만든 포스터·현수막·슬라이드에 &lsquo;바뀜&rsquo;이 뜹니다. 이미 인쇄한 것은 다시 인쇄해야 합니다.</p>
      </ConfirmDialog>
    </div>
  )
}

/** 공개 주소 교체(유출 때만). 옛 주소는 24시간 받아 준 뒤 막힌다. */
function RotateButton({ state }: { state: AttendeePageState }) {
  const [open, setOpen] = useState(false)
  // 바꾼 뒤 새로 생긴 알림(행사 소개 페이지 다시 올림·실패·HTML 판 다시 내보내기 등) — 단추 바로 아래에 보인다
  const [notes, setNotes] = useState<Finding[]>([])
  const go = async () => {
    const before = new Set((state.data?.findings ?? []).map((f) => f.message))
    setNotes([])
    const v = await state.rotate({})
    if (v) {
      setOpen(false)
      setNotes(v.findings.filter((f) => !before.has(f.message)))
    }
  }
  return (
    <div className="s5r-subline">
      <button type="button" className="secondary small-btn" disabled={state.busy !== null} onClick={() => setOpen(true)}>
        신청 주소 바꾸기
      </button>
      {notes.length > 0 && (
        <div role="status">
          <p className="small">신청 주소를 바꿨습니다. 함께 확인할 것:</p>
          <FindingList findings={notes} />
        </div>
      )}
      <ConfirmDialog
        open={open}
        title="신청 주소를 바꿀까요?"
        confirmLabel="새 주소로 바꾸기"
        danger
        busy={state.busy === 'rotate'}
        onConfirm={() => void go()}
        onCancel={() => setOpen(false)}
      >
        <p className="small">
          주소가 엉뚱한 곳에 퍼졌을 때만 바꿉니다. 옛 주소는 24시간 동안 받아 준 뒤 막힙니다. 포스터·현수막·슬라이드 QR과 공지에 실은 주소를 모두 새 주소로 다시
          내야 합니다.
        </p>
      </ConfirmDialog>
    </div>
  )
}

/** 대기 목록(질문 20). 명단 밖에 두고, 자리가 나면 사람이 [명단으로 올리기]. 연락은 사람이 한다. */
function WaitlistCard({ eventId, refreshKey, capacity, readOnly }: { eventId: string; refreshKey: number; capacity: number | null; readOnly: boolean }) {
  const [wl, setWl] = useState<WaitlistFile | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const load = useCallback(async () => {
    try {
      setWl(await api.getWaitlist(eventId))
      setError(null)
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [eventId])
  useEffect(() => {
    void load()
  }, [load, refreshKey])

  const promote = async (root: string) => {
    setBusy(root)
    setError(null)
    setNote(null)
    try {
      const r = await api.getRoster(eventId)
      await api.promoteWaitlist(eventId, root, r.revision)
      setNote('명단에 올렸습니다. 참가 확정 연락은 담당자가 합니다.')
      await load()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  if (!wl) return error ? <ErrorBox message={error} /> : null
  const waiting = wl.entries.filter((e) => !e.promoted_at).sort((a, b) => a.wl_no - b.wl_no)
  const promoted = wl.entries.filter((e) => e.promoted_at)
  if (!wl.entries.length) {
    return (
      <section className="card" aria-labelledby="s5r-wl-h">
        <h3 id="s5r-wl-h">대기 목록</h3>
        <p className="small muted">대기자가 없습니다{capacity ? '' : '(정원을 정하지 않음)'}.</p>
      </section>
    )
  }
  return (
    <section className="card" aria-labelledby="s5r-wl-h">
      <h3 id="s5r-wl-h">
        대기 목록 <Badge tone={waiting.length ? 'info' : 'plain'}>{waiting.length}명 대기</Badge>
      </h3>
      <p className="small muted">대기자는 명단·서명부·자리배치·안내 문안에 들어가지 않습니다. 자리가 나면 순번대로 연락한 뒤 [명단으로 올리기]를 누르세요.</p>
      {error && <ErrorBox message={error} />}
      {note && (
        <p className="small" role="status">
          {note}
        </p>
      )}
      <div className="table-wrap">
        <table className="s5r-wl">
          <thead>
            <tr>
              <th scope="col">순번</th>
              <th scope="col">성명</th>
              <th scope="col">소속</th>
              <th scope="col">접수</th>
              <th scope="col">
                <span className="sr-only">올리기</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {waiting.map((e) => (
              <tr key={e.root}>
                <td>{e.wl_no}</td>
                <td>{String(e.values.name ?? '')}</td>
                <td>{String(e.values.affiliation ?? '')}</td>
                <td className="small">{formatStamp(e.received_at)}</td>
                <td>
                  {!readOnly && (
                    <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => void promote(e.root)}>
                      {busy === e.root ? '올리는 중…' : '명단으로 올리기'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {promoted.length > 0 && <p className="small muted">이미 명단으로 올린 대기자 {promoted.length}명</p>}
    </section>
  )
}

/** 구글 쪽 모두 지우기(행사 끝·사고 때). 'DELETE <page_id>'를 그대로 쳐야 한다. 공개 링크는 그때부터 '링크가 올바르지 않습니다'. */
function RemotePurgeCard({ eventId, pageId, onDone }: { eventId: string; pageId: string; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const phrase = purgeConfirmText(pageId)
  const go = async () => {
    setBusy(true)
    setError(null)
    try {
      const r = await api.purgeAttendeeRemote(eventId, 'recruit_page', { all: true, confirm: phrase })
      setOpen(false)
      setMsg(r.applicable ? `구글 쪽에서 ${r.deleted}건을 지웠습니다${r.remaining !== null ? `(남은 응답 ${r.remaining}건)` : ''}. 삭제 기록에 남겼습니다.` : '웹 앱을 쓰지 않은 행사입니다(해당 없음).')
      onDone()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="card s5r-danger">
      <summary>구글 쪽 응답·페이지 모두 지우기</summary>
      <p className="small">
        가져오지 않은 응답까지 구글 시트에서 지우고 이 행사의 페이지 설정을 없앱니다. 신청 주소는 그때부터 열리지 않습니다. 보통은 확정 직후·삭제 기한에 저절로 지워지므로
        행사가 끝났거나 사고가 났을 때만 씁니다.
      </p>
      <button type="button" className="danger small-btn" onClick={() => setOpen(true)}>
        모두 지우기…
      </button>
      {msg && (
        <p className="small" role="status">
          {msg}
        </p>
      )}
      {error && <ErrorBox message={error} />}
      <ConfirmDialog
        open={open}
        title="구글 쪽 응답과 페이지를 모두 지울까요?"
        confirmLabel="모두 지우기"
        danger
        busy={busy}
        confirmPhrase={phrase}
        onConfirm={() => void go()}
        onCancel={() => setOpen(false)}
      >
        <p className="small">되돌릴 수 없습니다. 아직 가져오지 않은 신청은 사라집니다.</p>
      </ConfirmDialog>
    </details>
  )
}
