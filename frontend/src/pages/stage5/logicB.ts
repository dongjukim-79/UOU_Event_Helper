// 5단계 화면 갈래 B(만족도·전자서명) 순수 도우미. React·api 호출 없이 값만 다룬다 —
// backend/tests/test_stage5_screens_b.py가 esbuild로 묶어 node로 돌리고 백엔드 규칙과 맞춰 본다.
// 값(이름·응답 원문)은 받은 그대로 돌려줄 뿐 어디에도 저장하지 않는다.
import type {
  EsignCheckinCandidate,
  EsignMatch,
  EsignRecord,
  Score100Formula,
  SurveyQuestion,
  SurveyQuestionKind,
} from '../../api'

// ---- 만족도: 척도 라벨·문항 번호 -------------------------------------------------------------

/** 5점 척도 화면 라벨(attendee/survey.LABEL_SETS와 같은 값). 저장 값은 1=가장 부정, 5=가장 긍정. */
export const SURVEY_LABEL_SETS: Record<'agree' | 'satisfy', readonly [string, string, string, string, string]> = {
  agree: ['전혀 그렇지 않다', '그렇지 않다', '보통이다', '그렇다', '매우 그렇다'],
  satisfy: ['매우 불만족', '불만족', '보통', '만족', '매우 만족'],
}
export const SURVEY_LABEL_SET_NAMES: Record<'agree' | 'satisfy', string> = {
  agree: '동의형(전혀 그렇지 않다 ~ 매우 그렇다)',
  satisfy: '만족형(매우 불만족 ~ 매우 만족)',
}
export const SURVEY_KIND_LABELS: Record<SurveyQuestionKind, string> = {
  scale5: '5점 척도',
  choice: '하나 고르기',
  text: '주관식',
}

/** 문항 상한(survey.MAX_QUESTIONS 60 — 웹 앱 상한, WARN_QUESTIONS 30 — 주의)과 문구 길이(LABEL_MAX). */
export const SURVEY_MAX_QUESTIONS = 60
export const SURVEY_WARN_QUESTIONS = 30
export const SURVEY_LABEL_MAX = 120

/** 번호를 규칙대로 다시 매긴다(survey.assign_ids): 척도 s1…, 주관식·고르기 t1…, 척도가 아니면 low_reason 끔. */
export function assignIds(questions: SurveyQuestion[]): SurveyQuestion[] {
  let s = 0
  let t = 0
  return questions.map((q) => {
    const id = q.kind === 'scale5' ? `s${++s}` : `t${++t}`
    return { ...q, id, low_reason: q.low_reason && q.kind === 'scale5' }
  })
}

/** 번호가 규칙대로인가(survey.input_findings의 id 규칙: s\d{1,2}·t\d{1,2}, 겹침 없음). */
export function idsOk(questions: SurveyQuestion[]): boolean {
  const seen = new Set<string>()
  for (const q of questions) {
    const re = q.kind === 'scale5' ? /^s\d{1,2}$/ : /^t\d{1,2}$/
    if (!re.test(q.id) || seen.has(q.id)) return false
    seen.add(q.id)
  }
  return true
}

/** 새 문항을 넣은 목록(척도는 마지막 척도 뒤, 나머지는 끝)과 번호를 다시 매긴 결과. */
export function withNewQuestion(existing: SurveyQuestion[], kind: SurveyQuestionKind): SurveyQuestion[] {
  const q: SurveyQuestion = { id: '', kind, label: '', group: '', options: [], low_reason: false, source: 'user' }
  const list = [...existing]
  if (kind === 'scale5') {
    const last = list.map((x) => x.kind).lastIndexOf('scale5')
    list.splice(last + 1, 0, q)
  } else list.push(q)
  return assignIds(list)
}

/** 목록 안에서 자리 옮기기(밖이면 그대로). */
export function moveItem<T>(list: T[], from: number, to: number): T[] {
  if (from < 0 || from >= list.length || to < 0 || to >= list.length || from === to) return list
  const out = [...list]
  const [x] = out.splice(from, 1)
  out.splice(to, 0, x)
  return out
}

/** 줄·쉼표로 나눈 선택지 글 → 목록(앞뒤 공백 제거, 빈 것 뺌, 같은 것 하나만). */
export function splitOptions(text: string): string[] {
  const out: string[] = []
  for (const part of text.split(/[\n,]/)) {
    const v = part.trim()
    if (v && !out.includes(v)) out.push(v)
  }
  return out
}

/** 저장 전 정리: 선택지는 splitOptions로, 고르기가 아니면 선택지를 비운다, 문구 앞뒤 공백 제거, 번호 다시 매김. */
export function cleanQuestions(questions: SurveyQuestion[]): SurveyQuestion[] {
  return assignIds(
    questions.map((q) => ({
      ...q,
      label: q.label.trim().slice(0, SURVEY_LABEL_MAX),
      group: q.group.trim(),
      options: q.kind === 'choice' ? splitOptions(q.options.join('\n')) : [],
    })),
  )
}

/** 두 문항 목록이 같은가(틀을 다시 만들 때 '고친 것을 덮을까요?'를 물을지). */
export function sameQuestions(a: SurveyQuestion[], b: SurveyQuestion[]): boolean {
  if (a.length !== b.length) return false
  return a.every((q, i) => {
    const r = b[i]
    return q.id === r.id && q.kind === r.kind && q.label === r.label && q.group === r.group && q.low_reason === r.low_reason && q.options.join('\n') === r.options.join('\n')
  })
}

// ---- 만족도: 집계 표시 ---------------------------------------------------------------------

/** 100점 환산(survey.score100과 같은 식, 소수 첫째 자리 반올림). 평균이 없으면 null. */
export function score100(mean5: number | null, formula: Score100Formula): number | null {
  if (mean5 === null || Number.isNaN(mean5)) return null
  const v = formula === 'linear_1_5' ? ((mean5 - 1) / 4) * 100 : (mean5 / 5) * 100
  return Math.round(v * 10) / 10
}

/** 1~5 빈도 → 비율(%) 소수 첫째 자리. 응답이 없으면 0. */
export function freqPercents(freq: number[]): number[] {
  const f = [0, 1, 2, 3, 4].map((i) => Math.max(0, freq[i] ?? 0))
  const n = f.reduce((a, b) => a + b, 0)
  return f.map((x) => (n ? Math.round((x / n) * 1000) / 10 : 0))
}

export interface BarSegment {
  value: number // 1~5
  count: number
  x: number
  w: number
}

/** 쌓인 막대 한 줄(가로 width 안). 0건 칸은 뺀다. 마지막 칸이 반올림 오차를 흡수해 끝이 width에 맞는다. */
export function barSegments(freq: number[], width: number): BarSegment[] {
  const f = [0, 1, 2, 3, 4].map((i) => Math.max(0, freq[i] ?? 0))
  const n = f.reduce((a, b) => a + b, 0)
  if (!n) return []
  const out: BarSegment[] = []
  let x = 0
  f.forEach((c, i) => {
    if (!c) return
    const w = Math.round((c / n) * width * 10) / 10
    out.push({ value: i + 1, count: c, x: Math.round(x * 10) / 10, w })
    x += w
  })
  const last = out[out.length - 1]
  last.w = Math.round((width - last.x) * 10) / 10
  return out
}

/** 평균·표준편차 표시(소수 둘째 자리). 없으면 '—'. */
export function fmt2(v: number | null | undefined): string {
  return v === null || v === undefined || Number.isNaN(v) ? '—' : v.toFixed(2)
}

/** 응답률(0~1 이상) → '45.0%'. */
export function fmtRate(v: number | null | undefined): string {
  return v === null || v === undefined ? '—' : `${(Math.round(v * 1000) / 10).toFixed(1)}%`
}

/** 파일 가져오기 열 대응 고르기 항목: 문항 id · 'group'(소속 구분) · 'at'(응답 시각) · '버림'. */
export function mappingOptions(questions: SurveyQuestion[]): Array<{ value: string; label: string }> {
  return [
    { value: '버림', label: '쓰지 않음' },
    { value: 'group', label: '소속 구분' },
    { value: 'at', label: '응답 시각' },
    ...questions.map((q) => ({ value: q.id, label: `${q.id} ${q.label.slice(0, 40)}` })),
  ]
}

// ---- 날짜·시각(행사 시간대 KST) --------------------------------------------------------------

const KST_MS = 9 * 3600 * 1000

/** ISO 일시 → <input type="datetime-local"> 값(KST 'YYYY-MM-DDTHH:MM'). 비거나 못 읽으면 ''. */
export function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return ''
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?\+09:00$/.test(iso)) return iso.slice(0, 16)
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  return new Date(t + KST_MS).toISOString().slice(0, 16)
}

/** datetime-local 값 → '+09:00' ISO. 비면 null(모듈 기본값). */
export function fromLocalInput(v: string): string | null {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})$/.exec(v.trim())
  return m ? `${m[1]}T${m[2]}:00+09:00` : null
}

/** ISO 일시 → KST 'HH:MM'. */
export function hhmmKst(iso: string | null | undefined): string {
  const v = toLocalInput(iso)
  return v ? v.slice(11, 16) : ''
}

/** ISO 일시 → KST 'MM. DD. HH:MM'. */
export function stampKst(iso: string | null | undefined): string {
  const v = toLocalInput(iso)
  return v ? `${v.slice(5, 7)}. ${v.slice(8, 10)}. ${v.slice(11, 16)}` : ''
}

// ---- 전자서명: 대조 표 ---------------------------------------------------------------------

export type RecordFilter = 'all' | EsignMatch | 'affiliation' | 'unreflected'

export const RECORD_FILTER_LABELS: Record<RecordFilter, string> = {
  all: '전체',
  matched: '일치',
  check: '확인 필요',
  offlist: '명단 외',
  dup: '중복(앞 서명)',
  affiliation: '소속 다름',
  unreflected: '출석 미반영',
}

/** 대조 표 거르기. '소속 다름'은 일치 건 중 소속 표기가 다른 것, '출석 미반영'은 일치인데 아직 반영 안 한 것. */
export function filterRecords(records: EsignRecord[], f: RecordFilter): EsignRecord[] {
  switch (f) {
    case 'all':
      return records
    case 'affiliation':
      return records.filter((r) => r.match === 'matched' && r.affiliation_differs)
    case 'unreflected':
      return records.filter((r) => r.match === 'matched' && !r.reflected)
    default:
      return records.filter((r) => r.match === f)
  }
}

/** 거르기 칸마다 건수. */
export function recordFilterCounts(records: EsignRecord[]): Record<RecordFilter, number> {
  const keys = Object.keys(RECORD_FILTER_LABELS) as RecordFilter[]
  return Object.fromEntries(keys.map((k) => [k, filterRecords(records, k).length])) as Record<RecordFilter, number>
}

/** 서명 시각 순(같으면 rid 순)으로. 원본 배열은 바꾸지 않는다. */
export function sortRecords(records: EsignRecord[]): EsignRecord[] {
  return [...records].sort((a, b) => (a.signed_at === b.signed_at ? (a.rid < b.rid ? -1 : 1) : a.signed_at < b.signed_at ? -1 : 1))
}

/** 대조 고치기 본문 검사: '일치'면 명단 사람이 있어야 하고, '명단 외'면 사람이 없어야 한다. 문제가 없으면 null. */
export function matchUpdateProblem(match: EsignMatch, attendeeId: string | null): string | null {
  if (match === 'matched' && !attendeeId) return "'일치'로 두려면 명단에서 사람을 고르세요."
  if (match === 'offlist' && attendeeId) return "'명단 외'는 명단 사람을 고르지 않습니다. 사람을 비우세요."
  return null
}

// ---- 전자서명: 출석 반영 ---------------------------------------------------------------------

/**
 * 출석 반영 후보 미리 체크(질문 15): 아직 반영하지 않은 일치 건만. 종이 쪽에서 이미 출석(already_checked_in)이어도
 * 체크해 둔다 — 반영해야 기록이 '반영됨'이 된다(출석 값은 그대로).
 */
export function preselectCandidates(candidates: EsignCheckinCandidate[]): Record<string, boolean> {
  return Object.fromEntries(candidates.map((c) => [c.attendee_id, !c.reflected]))
}

/** 고른 후보 → CheckinRequest.checked_in(모두 true). */
export function checkinMarks(picked: Record<string, boolean>): Record<string, boolean> {
  return Object.fromEntries(Object.entries(picked).filter(([, v]) => v).map(([k]) => [k, true]))
}

// ---- 붙여 넣기용 표 ---------------------------------------------------------------------------

/** 표 계산기에 붙일 때 수식으로 읽히지 않게(app/textsafe.neutralize_formula와 같은 규칙). */
export function neutralizeCell(v: string): string {
  let formula = false
  if (v && !v.startsWith("'")) {
    if (/^[\t\r\n]/.test(v)) formula = true
    else {
      const s = v.replace(/^\s+/, '')
      formula = s !== '' && '=+-@＝＋－＠'.includes(s.charAt(0))
    }
  }
  // 탭 구분 글이라 칸 안의 탭·줄바꿈은 공백 하나로
  const flat = v.replace(/[\t\r\n]+/g, ' ')
  return formula ? `'${flat}` : flat
}

/** 명단 id → 개인 서명 링크를 '성명·소속·링크' 탭 구분 글로(명단 순서). 명단에 없는 id는 뺀다. */
export function personalLinksTsv(
  links: Record<string, string>,
  attendees: Array<{ id: string; name: string; affiliation: string }>,
): string {
  const rows = ['성명\t소속\t서명 링크']
  for (const a of attendees) {
    const link = links[a.id]
    if (link) rows.push([neutralizeCell(a.name), neutralizeCell(a.affiliation), link].join('\t'))
  }
  return rows.join('\n')
}
