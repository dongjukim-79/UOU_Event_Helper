// 만족도 화면의 입력(stage5-design 3-3·7-3 3 만족도 [문항]): 왼쪽 틀 칸(틀·라벨·세션별 문항·문항 은행·소속 구분·
// 목표 점수·접수 시간)과 가운데 [문항] 탭(문항 편집·검사·참석자 화면 미리보기).
// 익명 조사다 — 이름·연락처를 묻는 문항은 검사가 '주의'로 잡는다. 발표자 이름은 웹 앱 문항(국외 보관)으로 나가므로 기본 끔.
import { useEffect, useState } from 'react'
import {
  api,
  errorMessage,
  SURVEY_QUESTION_KINDS,
  SURVEY_TEMPLATE_LABELS,
  SURVEY_TEMPLATES,
  type Finding,
  type SurveyBank,
  type SurveyInputs,
  type SurveyQuestion,
  type SurveyQuestionKind,
  type SurveyTemplate,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { CautionBox, ConfirmDialog, FindingList } from './common'
import { EditorLoading, KstDateTime, NumberField, SaveBar, type InputsEditor } from './commonB'
import {
  cleanQuestions,
  idsOk,
  moveItem,
  sameQuestions,
  assignIds,
  SURVEY_KIND_LABELS,
  SURVEY_LABEL_MAX,
  SURVEY_LABEL_SET_NAMES,
  SURVEY_LABEL_SETS,
  SURVEY_MAX_QUESTIONS,
  SURVEY_WARN_QUESTIONS,
  withNewQuestion,
} from './logicB'

// ---- 왼쪽: 틀 칸 -------------------------------------------------------------------------------

export function SurveySetupPanel({ eventId, editor }: { eventId: string; editor: InputsEditor<'survey'> }) {
  const d = editor.draft
  const [bank, setBank] = useState<SurveyBank | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [presenter, setPresenter] = useState(false)
  const [built, setBuilt] = useState<SurveyQuestion[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    api.surveyBank(eventId).then(
      (b) => live && setBank(b),
      () => live && setBank(null),
    )
    return () => {
      live = false
    }
  }, [eventId])

  if (!d) {
    return (
      <section className="card" aria-labelledby="s5b-sv-setup-h">
        <h2 id="s5b-sv-setup-h">문항 틀</h2>
        <EditorLoading editor={editor} what="만족도 입력" />
      </section>
    )
  }

  const build = async () => {
    setBusy(true)
    setError(null)
    try {
      const qs = await api.surveyTemplate(eventId, { template: d.template, session: d.session_questions, presenter, bank: picked })
      // 고친 문항이 있으면 덮기 전에 묻는다
      if (d.questions.length > 0 && !sameQuestions(d.questions, qs)) setBuilt(qs)
      else editor.set({ questions: qs })
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="s5b-sv-setup-h">
      <h2 id="s5b-sv-setup-h">문항 틀</h2>
      <label>
        틀
        <select value={d.template} onChange={(e) => editor.set({ template: e.target.value as SurveyTemplate })}>
          {SURVEY_TEMPLATES.map((t) => (
            <option key={t} value={t}>
              {SURVEY_TEMPLATE_LABELS[t]}
            </option>
          ))}
        </select>
        <span className="small muted s5b-hint">
          행사 기본 7문항: 척도 6 + 주관식(좋았던 점·개선할 점). 사업단 영역형은 영역 묶음 + 5점 종합 문항(100점 환산으로 보고).
        </span>
      </label>
      <label className="check">
        <input type="checkbox" checked={d.session_questions} onChange={(e) => editor.set({ session_questions: e.target.checked })} />
        세션별 만족 문항(식순의 발표·세션 행마다 1문항)
      </label>
      {d.session_questions && (
        <label className="check s5b-indent">
          <input type="checkbox" checked={presenter} onChange={(e) => setPresenter(e.target.checked)} />
          세션 문항에 발표자 이름 넣기
        </label>
      )}
      {d.session_questions && presenter && (
        <p className="small warn-text s5b-indent">발표자 이름이 참석자 화면 문항으로 구글(국외)에 올라갑니다. 꼭 필요할 때만 켜세요.</p>
      )}
      <fieldset>
        <legend>문항 은행(더할 문항)</legend>
        {bank === null ? (
          <p className="small muted">문항 은행을 불러오지 못했습니다.</p>
        ) : (
          <div className="s5b-bank">
            {Object.entries(bank).map(([k, b]) => (
              <label key={k} className="check">
                <input
                  type="checkbox"
                  checked={picked.includes(k)}
                  onChange={(e) => setPicked((p) => (e.target.checked ? [...p, k] : p.filter((x) => x !== k)))}
                />
                <span>
                  {b.label} <span className="muted small">({SURVEY_KIND_LABELS[b.kind]})</span>
                </span>
              </label>
            ))}
          </div>
        )}
      </fieldset>
      <button type="button" className="secondary" disabled={busy} onClick={() => void build()}>
        {busy ? '만드는 중…' : '틀로 문항 다시 만들기'}
      </button>
      {error && <p className="small error-text">{error}</p>}

      <fieldset className="s5b-gap-top">
        <legend>척도 라벨(저장 값은 1=가장 부정, 5=가장 긍정)</legend>
        {(['agree', 'satisfy'] as const).map((ls) => (
          <label key={ls} className="check">
            <input type="radio" name="s5b-label-set" checked={d.label_set === ls} onChange={() => editor.set({ label_set: ls })} />
            {SURVEY_LABEL_SET_NAMES[ls]}
          </label>
        ))}
      </fieldset>
      <label>
        소속 구분(한 줄에 하나)
        <textarea
          rows={4}
          value={d.groups.join('\n')}
          onChange={(e) => editor.set({ groups: e.target.value.split('\n').map((g) => g.replace(/^\s+/, '')).slice(0, 12) })}
        />
        <span className="small muted s5b-hint">응답자가 고르는 소속(이름·연락처는 받지 않습니다). 3명 미만 구분은 평균을 내지 않습니다.</span>
      </label>
      <NumberField
        label="목표 점수(5점 만점, 결과보고용)"
        value={d.target_score}
        onChange={(v) => editor.set({ target_score: v })}
        min={1}
        max={5}
        step={0.1}
        hint="예: 4.5. 비우면 달성 여부를 내지 않습니다."
      />
      <KstDateTime
        label="접수 시작"
        value={d.window.opens_at}
        onChange={(v) => editor.set({ window: { ...d.window, opens_at: v } })}
        hint="비우면 행사 종료 30분 전"
      />
      <KstDateTime
        label="접수 끝"
        value={d.window.closes_at}
        onChange={(v) => editor.set({ window: { ...d.window, closes_at: v } })}
        hint="비우면 행사 종료 7일 뒤"
      />
      <NumberField
        label="응답 수 상한(봇 대응)"
        value={d.max_responses}
        onChange={(v) => editor.set({ max_responses: v === null ? null : Math.round(v) })}
        min={1}
        max={5000}
        hint="비우면 명단 인원 × 1.5 + 50"
      />
      <SaveBar editor={editor} prepare={(v) => ({ ...v, questions: cleanQuestions(v.questions), groups: v.groups.map((g) => g.trim()).filter(Boolean) })} />

      <ConfirmDialog
        open={built !== null}
        title="지금 문항을 틀로 바꿀까요?"
        confirmLabel="틀로 바꾸기"
        onConfirm={() => {
          if (built) editor.set({ questions: built })
          setBuilt(null)
        }}
        onCancel={() => setBuilt(null)}
      >
        <p className="small">고친 문구·더한 문항이 사라집니다. 바꾼 뒤에도 [저장]을 눌러야 파일에 남습니다.</p>
      </ConfirmDialog>
    </section>
  )
}

// ---- 가운데: [문항] 탭 ----------------------------------------------------------------------------

export function SurveyQuestionsTab({
  eventId,
  editor,
  imported,
}: {
  eventId: string
  editor: InputsEditor<'survey'>
  imported: number
}) {
  const d = editor.draft
  const [checked, setChecked] = useState<Finding[] | null>(null)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [view, setView] = useState<'edit' | 'preview'>('edit')
  useEffect(() => setChecked(null), [d?.questions])
  if (!d) return <EditorLoading editor={editor} what="만족도 문항" />
  const qs = d.questions
  const setQs = (next: SurveyQuestion[]) => editor.set({ questions: next })
  const patch = (i: number, p: Partial<SurveyQuestion>) => setQs(qs.map((q, j) => (j === i ? { ...q, ...p } : q)))
  const nScale = qs.filter((q) => q.kind === 'scale5').length

  const check = async () => {
    setCheckError(null)
    try {
      setChecked(await api.checkSurveyQuestions(eventId, { ...d, questions: cleanQuestions(qs) } as SurveyInputs))
    } catch (e) {
      setCheckError(errorMessage(e))
    }
  }

  return (
    <div>
      {imported > 0 && (
        <CautionBox>
          이미 응답 {imported}건을 받았습니다. 문항 번호·순서를 바꾸면 받은 응답과 집계가 어긋납니다. 문구 다듬기만 하세요.
        </CautionBox>
      )}
      <div className="row-gap wrap s5b-toolbar">
        <Badge tone="plain">문항 {qs.length}개</Badge>
        <Badge tone={nScale ? 'plain' : 'danger'}>척도 {nScale}개</Badge>
        {qs.length > SURVEY_WARN_QUESTIONS && <Badge tone="warn">{SURVEY_WARN_QUESTIONS}개 넘음</Badge>}
        {!idsOk(qs) && (
          <button type="button" className="secondary small-btn" onClick={() => setQs(assignIds(qs))}>
            번호 다시 매기기
          </button>
        )}
        <span className="s5b-grow" />
        <div className="s5b-seg" role="group" aria-label="문항 보기">
          <button type="button" className="secondary small-btn" aria-pressed={view === 'edit'} onClick={() => setView('edit')}>
            편집
          </button>
          <button type="button" className="secondary small-btn" aria-pressed={view === 'preview'} onClick={() => setView('preview')}>
            참석자 화면 미리보기
          </button>
        </div>
      </div>

      {view === 'preview' ? (
        <SurveyPreview inputs={d} />
      ) : (
        <>
          {qs.length === 0 && <InfoBox>문항이 없습니다. 왼쪽 [틀로 문항 다시 만들기] 또는 아래 [문항 더하기]로 시작하세요.</InfoBox>}
          <ol className="s5b-qlist">
            {qs.map((q, i) => (
              <li key={`${i}-${q.id}`} className="s5b-q">
                <div className="row-gap wrap s5b-q-head">
                  <Badge tone={q.kind === 'scale5' ? 'info' : 'plain'}>{q.id || '새 문항'}</Badge>
                  <select aria-label={`${i + 1}번 문항 종류`} value={q.kind} onChange={(e) => patch(i, { kind: e.target.value as SurveyQuestionKind })}>
                    {SURVEY_QUESTION_KINDS.map((k) => (
                      <option key={k} value={k}>
                        {SURVEY_KIND_LABELS[k]}
                      </option>
                    ))}
                  </select>
                  {q.source === 'program' && <Badge tone="plain">식순</Badge>}
                  {q.source === 'user' && <Badge tone="plain">직접</Badge>}
                  <span className="s5b-grow" />
                  <button type="button" className="secondary small-btn" aria-label={`${i + 1}번 문항 위로`} disabled={i === 0} onClick={() => setQs(moveItem(qs, i, i - 1))}>
                    ↑
                  </button>
                  <button type="button" className="secondary small-btn" aria-label={`${i + 1}번 문항 아래로`} disabled={i === qs.length - 1} onClick={() => setQs(moveItem(qs, i, i + 1))}>
                    ↓
                  </button>
                  <button type="button" className="secondary small-btn" aria-label={`${i + 1}번 문항 빼기`} onClick={() => setQs(qs.filter((_, j) => j !== i))}>
                    빼기
                  </button>
                </div>
                <label className="s5b-q-label">
                  <span className="sr-only">{i + 1}번 문항 문구</span>
                  <input value={q.label} maxLength={SURVEY_LABEL_MAX} placeholder="문항 문구" onChange={(e) => patch(i, { label: e.target.value })} />
                </label>
                <div className="s5b-q-more">
                  <label>
                    <span className="small">묶음(영역·세션, 선택)</span>
                    <input value={q.group} maxLength={40} onChange={(e) => patch(i, { group: e.target.value })} />
                  </label>
                  {q.kind === 'scale5' && (
                    <label className="check">
                      <input type="checkbox" checked={q.low_reason} onChange={(e) => patch(i, { low_reason: e.target.checked })} />
                      낮게(①②) 고르면 이유 칸
                    </label>
                  )}
                  {q.kind === 'choice' && (
                    <label>
                      <span className="small">선택지(한 줄에 하나)</span>
                      <textarea rows={3} value={q.options.join('\n')} onChange={(e) => patch(i, { options: e.target.value.split('\n') })} />
                    </label>
                  )}
                </div>
              </li>
            ))}
          </ol>
          <div className="row-gap wrap">
            <button type="button" className="secondary small-btn" disabled={qs.length >= SURVEY_MAX_QUESTIONS} onClick={() => setQs(withNewQuestion(qs, 'scale5'))}>
              척도 문항 더하기
            </button>
            <button type="button" className="secondary small-btn" disabled={qs.length >= SURVEY_MAX_QUESTIONS} onClick={() => setQs(withNewQuestion(qs, 'choice'))}>
              고르기 문항 더하기
            </button>
            <button type="button" className="secondary small-btn" disabled={qs.length >= SURVEY_MAX_QUESTIONS} onClick={() => setQs(withNewQuestion(qs, 'text'))}>
              주관식 문항 더하기
            </button>
          </div>
        </>
      )}

      <div className="s5b-gap-top">
        <div className="row-gap wrap">
          <button type="button" className="secondary" onClick={() => void check()}>
            문항 검사
          </button>
          <span className="small muted">저장하지 않고 검사만 합니다(척도 0개·문항 수·선택지·이름·연락처를 묻는 문구).</span>
        </div>
        {checkError && <p className="small error-text">{checkError}</p>}
        {checked && (checked.length ? <FindingList findings={checked} /> : <p className="small"><Badge tone="ok">검사 이상 없음</Badge></p>)}
      </div>
      <SaveBar editor={editor} label="문항 저장" prepare={(v) => ({ ...v, questions: cleanQuestions(v.questions) })} />
    </div>
  )
}

/** 참석자 화면 미리보기(정적 — 실제 페이지는 웹 앱 Page.html). 값을 받지 않는다. */
function SurveyPreview({ inputs }: { inputs: SurveyInputs }) {
  const labels = SURVEY_LABEL_SETS[inputs.label_set]
  const groups = inputs.groups.map((g) => g.trim()).filter(Boolean)
  return (
    <div className="s5b-preview" aria-label="참석자 화면 미리보기">
      <p className="small muted">실제 화면은 휴대전화 웹 앱이 그립니다. 여기서는 문항 순서와 문구만 봅니다(입력되지 않음).</p>
      {groups.length > 0 && (
        <fieldset disabled>
          <legend>소속</legend>
          <div className="s5b-scale">
            {groups.map((g) => (
              <label key={g} className="check">
                <input type="radio" name="s5b-pv-group" /> {g}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {cleanQuestions(inputs.questions).map((q, i) => (
        <fieldset key={q.id} disabled>
          <legend>
            {i + 1}. {q.label || <span className="muted">(문구 없음)</span>}
            {q.group && <span className="muted small"> · {q.group}</span>}
          </legend>
          {q.kind === 'scale5' && (
            <div className="s5b-scale">
              {labels.map((l, k) => (
                <label key={l} className="check">
                  <input type="radio" name={`s5b-pv-${q.id}`} /> {k + 1} {l}
                </label>
              ))}
            </div>
          )}
          {q.kind === 'choice' && (
            <div className="s5b-scale">
              {q.options.map((o) => (
                <label key={o} className="check">
                  <input type="radio" name={`s5b-pv-${q.id}`} /> {o}
                </label>
              ))}
            </div>
          )}
          {q.kind === 'text' && <textarea rows={2} aria-label={`${q.label} 답`} />}
          {q.low_reason && <p className="small muted">①·② 고르면 &lsquo;이유&rsquo; 칸이 펼쳐집니다.</p>}
        </fieldset>
      ))}
    </div>
  )
}
