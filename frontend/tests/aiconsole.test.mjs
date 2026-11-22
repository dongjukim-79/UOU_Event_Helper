// AI 작업 화면(AiConsole)의 순수 계산 시험(node:test). 표본은 지어낸 값이다.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as C from '../src/components/aiConsoleLogic.ts'

test('경과 시간 글: 초 → 분·초 → 시간·분', () => {
  assert.equal(C.formatElapsed(0), '0초')
  assert.equal(C.formatElapsed(45.9), '45초')
  assert.equal(C.formatElapsed(60), '1분')
  assert.equal(C.formatElapsed(125), '2분 5초')
  assert.equal(C.formatElapsed(3600), '1시간')
  assert.equal(C.formatElapsed(3780), '1시간 3분')
  assert.equal(C.formatElapsed(-3), '0초')
})

test('시작 시각 → 경과 초(시작 전·이상한 값은 null)', () => {
  const t0 = Date.parse('2026-11-22T01:00:00Z')
  assert.equal(C.elapsedSeconds('2026-11-22T01:00:00Z', t0 + 12_400), 12)
  assert.equal(C.elapsedSeconds(null, t0), null)
  assert.equal(C.elapsedSeconds('언제', t0), null)
  assert.equal(C.elapsedSeconds('2026-11-22T01:00:05Z', t0), 0) // 시계가 조금 어긋나도 음수 없음
})

test('저절로 내림: 맨 아래(여유 24px 안)일 때만, 위로 올려 읽는 중이면 내리지 않는다', () => {
  // scrollHeight 1000, 보이는 높이 300 → 맨 아래 scrollTop 700
  assert.equal(C.isNearBottom(700, 1000, 300), true)
  assert.equal(C.isNearBottom(680, 1000, 300), true)
  assert.equal(C.isNearBottom(600, 1000, 300), false)
  assert.equal(C.isNearBottom(0, 200, 300), true) // 글이 상자보다 짧음
})

test('보일 글: 줄을 줄바꿈으로 잇고, 비었으면 null(자리 문구)', () => {
  assert.equal(C.consoleText(null), null)
  assert.equal(C.consoleText({ lines: [], seq: 0 }), null)
  assert.equal(C.consoleText({ lines: ['', ' '], seq: 2 }), null)
  assert.equal(C.consoleText({ lines: ['클로드 시작', '안녕하세요', '', '마무리'], seq: 5 }), '클로드 시작\n안녕하세요\n\n마무리')
  assert.match(C.CONSOLE_PLACEHOLDER, /10~30초/)
})

const job = (id, state, lines, started = '2026-11-22T01:00:00Z') => ({
  id,
  state,
  started_at: started,
  console: lines === null ? null : { lines, seq: lines.length },
})

test('한꺼번에 만들기: 글이 나오는 진행 중 작업 → 진행 중 → 마지막으로 끝난 작업', () => {
  assert.equal(C.pickConsoleJob([]), null)
  const a = job('a', 'done', ['마무리'])
  const b = job('b', 'drafting', [])
  const c = job('c', 'drafting', ['클로드 시작'])
  const d = job('d', 'queued', [], null)
  assert.equal(C.pickConsoleJob([a, b, c, d]).id, 'c')
  assert.equal(C.pickConsoleJob([a, b, d]).id, 'b')
  assert.equal(C.pickConsoleJob([a, job('e', 'failed', ['멈춤: …']), d]).id, 'e')
  assert.equal(C.pickConsoleJob([job('x', 'done', null), job('y', 'done', [])]), null)
})

test('끝난 상태 판정', () => {
  for (const s of ['done', 'failed', 'cancelled']) assert.equal(C.consoleFinished(s), true)
  for (const s of ['queued', 'blocked', 'drafting', 'reviewing']) assert.equal(C.consoleFinished(s), false)
})

test('공용 부품: 문구·자리(진행 화면들에 붙었는가)', () => {
  const src = readFileSync(new URL('../src/components/AiConsole.tsx', import.meta.url), 'utf8')
  assert.match(src, /작업 화면 접기/)
  assert.match(src, /작업 화면 보기/)
  for (const f of ['pages/event/ImportCard.tsx', 'pages/DocPage.tsx', 'pages/EventPage.tsx', 'pages/stage3/common.tsx']) {
    const page = readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8')
    assert.match(page, /<AiConsole /, f)
  }
  const css = readFileSync(new URL('../src/styles.css', import.meta.url), 'utf8')
  assert.ok(css.includes('/* ---- ai-console ---- */'))
})


test('작업 줄: 배지가 상태를 말하면 글은 같은 말을 되풀이하지 않는다(실패: 까닭만)', async () => {
  const A = await import('../src/api.ts')
  const job = (over) => ({ id: 'j1', module_id: 'plan', state: 'failed', step: '', error: null, ...over })
  assert.equal(A.jobBadgeText(job({ state: 'failed', error: 'AI 연결이 끊겼습니다 — 자세히: raw' })), 'AI 연결이 끊겼습니다')
  assert.ok(!A.jobBadgeText(job({ state: 'failed', error: '시간이 지났습니다' })).startsWith('실패'))
  assert.equal(A.jobBadgeText(job({ state: 'failed', error: null })), '')
  assert.equal(A.jobBadgeText(job({ state: 'done' })), '')
  assert.equal(A.jobBadgeText(job({ state: 'cancelled' })), '')
  assert.equal(A.jobBadgeText(job({ state: 'drafting', step: '초안 쓰는 중' })), '초안 쓰는 중')
  // 배지를 다는 작업 줄 세 곳이 이 글을 쓴다
  for (const f of ['pages/stage3/common.tsx', 'pages/EventPage.tsx', 'pages/BundlesPage.tsx']) {
    const s = readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8')
    assert.ok(s.includes('jobBadgeText('), f)
  }
})
