// 양식 묶음 미리보기(3.1)의 순수 계산 시험(node:test). 값은 모두 지어낸 것이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as P from '../src/pages/bundles/previewLogic.ts'

const BASE = {
  numbering: ['1.', '가.'],
  bullets_allowed: ['□', 'ㅇ'],
  overview_style: 'table',
  total_row: 'bottom',
  money_hangul: { plan: true, coop_letter: true, in_tables: false },
  require_end_mark: {},
  end_after_table: true,
  banned_phrases: ['가상표현'],
  unit_limits: { 다과비: 5000 },
  venue_rules_extra: [],
  coop_presets: {},
  font_fallback: '신명조',
  report_banned_words: [],
}

test('저장 전 값: 미리보기 칸만 얹고 나머지는 저장값 그대로', () => {
  const o = P.draftOptions(BASE, {
    total_row: 'top',
    overview_style: 'lines',
    money_hangul: { in_tables: true },
    end_after_table: false,
    font_fallback: '  ',
  })
  assert.equal(o.total_row, 'top')
  assert.equal(o.overview_style, 'lines')
  assert.deepEqual(o.money_hangul, { plan: true, coop_letter: true, in_tables: true })
  assert.equal(o.font_fallback, '신명조')
  assert.deepEqual(o.unit_limits, { 다과비: 5000 })
  assert.deepEqual(o.banned_phrases, ['가상표현'])
  assert.equal(BASE.total_row, 'bottom') // 원본을 바꾸지 않음
})

test('공문 두문: 빈 수신은 기본값', () => {
  assert.deepEqual(P.draftOfficial(' 가상대학교 ', ' '), { org: '가상대학교', to_default: '수신자 참조' })
})

test('열쇠는 키 순서와 무관하고 값이 바뀌면 달라진다', () => {
  const a = P.previewKey({ bundleId: 'b', module: 'plan', options: BASE, official: null, revision: 'r', upload: null })
  const shuffled = Object.fromEntries(Object.entries(BASE).reverse())
  const b = P.previewKey({ upload: null, revision: 'r', official: null, options: shuffled, module: 'plan', bundleId: 'b' })
  assert.equal(a, b)
  const c = P.previewKey({ bundleId: 'b', module: 'plan', options: { ...BASE, total_row: 'top' }, official: null, revision: 'r', upload: null })
  assert.notEqual(a, c)
})

test('기다리는 시간: 서식 규칙만 바뀌면 300~500ms, 탭·묶음·견본이 바뀌면 바로', () => {
  const s = { bundleId: 'b', module: 'plan', revision: 'r', uploadKey: '' }
  assert.equal(P.debounceFor(null, s), 0)
  const d = P.debounceFor(s, { ...s })
  assert.ok(d >= 300 && d <= 500)
  assert.equal(P.debounceFor(s, { ...s, module: 'budget_table' }), 0)
  assert.equal(P.debounceFor(s, { ...s, bundleId: 'c' }), 0)
  assert.equal(P.debounceFor(s, { ...s, uploadKey: 'x' }), 0)
  assert.equal(P.debounceFor(s, { ...s, revision: 'r2' }), 0)
})

test('쪽 이름과 쪽 수 알림', () => {
  const pages = [
    { part: '본문', svg: '' },
    { part: '본문', svg: '' },
    { part: '붙임', svg: '' },
  ]
  assert.deepEqual(P.pageLabels(pages), ['1쪽', '2쪽', '붙임 1쪽'])
  assert.equal(P.morePagesText(3, 3), '')
  assert.equal(P.morePagesText(8, 12), '앞 8쪽만 보입니다(모두 12쪽).')
})

test('SVG는 img 주소로(그대로 인코딩)', () => {
  const url = P.svgDataUrl('<svg xmlns="http://www.w3.org/2000/svg"><text>가#</text></svg>')
  assert.ok(url.startsWith('data:image/svg+xml;charset=utf-8,'))
  assert.ok(!url.includes('#'))
  assert.equal(decodeURIComponent(url.split(',')[1]), '<svg xmlns="http://www.w3.org/2000/svg"><text>가#</text></svg>')
})

test('견본 파일 거르기', () => {
  assert.equal(P.templateFileProblem('견본.hwpx', 10), null)
  assert.equal(P.templateFileProblem('견본.HWP', 10), null)
  assert.match(P.templateFileProblem('견본.pdf', 10), /한글 파일/)
  assert.match(P.templateFileProblem('견본.hwpx', 21 * 1024 * 1024), /20MB/)
})

test('무엇으로 그렸는지 한 줄(조사 포함)', () => {
  assert.equal(P.sourceText({ template: true }, null, false), '이 묶음의 견본 서식으로 그렸습니다.')
  assert.match(P.sourceText({ template: false }, null, true), /기본 서식.*저장하지 않은 서식 규칙/)
  assert.equal(P.sourceText(null, '우리 견본.hwpx', false), "올린 견본 '우리 견본.hwpx'로 그렸습니다(아직 저장 안 함).")
  assert.equal(P.sourceText(null, '견본본', false), "올린 견본 '견본본'으로 그렸습니다(아직 저장 안 함).")
})

test('화면 문구에 영어 낱말이 없다', () => {
  const texts = [
    P.PREVIEW_NOTE,
    ...P.FALLBACK_KINDS.map((k) => k.label),
    P.sourceText({ template: true }, null, true),
    P.sourceText({ template: false }, null, false),
    P.morePagesText(8, 12),
    P.templateFileProblem('a.pdf', 1),
  ]
  for (const t of texts) assert.doesNotMatch(t.replace(/\.hwpx?|MB/g, ''), /[A-Za-z]{2,}/, t)
  assert.equal(P.PREVIEW_NOTE, '실제 한글 화면과 조금 다를 수 있습니다')
})

test('탭 목록이 서버 목록과 같은 순서', () => {
  assert.deepEqual(
    P.FALLBACK_KINDS.map((k) => k.module_id),
    ['plan', 'budget_table', 'coop_letter', 'venue', 'scenario', 'press', 'report'],
  )
})

test('올린 견본으로 그리지 못하면 쉬운 한 줄로 알리고 영어 낱말이 없다', () => {
  const t = P.uploadFailText('망가진.hwpx', '한글 파일을 읽지 못했습니다. 파일이 손상되었는지 확인하세요.')
  assert.equal(t, "'망가진.hwpx' 견본으로는 그리지 못해 뺐습니다. 한글 파일을 읽지 못했습니다. 파일이 손상되었는지 확인하세요.")
  assert.doesNotMatch(t.replace('망가진.hwpx', ''), /[A-Za-z]/)
})
