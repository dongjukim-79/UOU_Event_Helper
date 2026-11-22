// 설정 'AI' 칸·내보내기 점검·위쪽 막대 칩의 순수 계산 시험(node:test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/aiSettingsLogic.ts'

const models = [
  { id: 'fable', label: 'Fable', hint: '최고 품질 — 가장 새 모델' },
  { id: 'sonnet', label: 'Sonnet', hint: '' },
]

test('모델 선택지: 기본(권장)이 맨 위(값 비움), 직접 입력이 맨 끝', () => {
  const c = L.modelChoices('cli_claude', models, '')
  assert.deepEqual(c[0], { value: '', label: '기본(권장)' })
  assert.deepEqual(c[1], { value: 'fable', label: 'Fable — 최고 품질 — 가장 새 모델' })
  assert.deepEqual(c[2], { value: 'sonnet', label: 'Sonnet' })
  assert.deepEqual(c.at(-1), { value: L.CUSTOM_MODEL, label: '직접 입력…' })
  assert.equal(c.length, 4)
})

test('예전에 직접 적어 둔 값은 목록에 없어도 선택지로 남긴다', () => {
  const c = L.modelChoices('cli_claude', models, 'claude-old-1')
  assert.deepEqual(c[1], { value: 'claude-old-1', label: 'claude-old-1 (예전에 적어 둔 값)' })
  // 목록에 있으면 겹치지 않는다
  assert.equal(L.modelChoices('cli_claude', models, 'sonnet').filter((x) => x.value === 'sonnet').length, 1)
  // 목록을 못 받아도(빈 목록) 기본과 직접 입력은 있다
  assert.deepEqual(L.modelChoices('cli_gemini', [], '').map((x) => x.value), ['', L.CUSTOM_MODEL])
})

test('맨 위 문구는 종류마다', () => {
  assert.equal(L.defaultModelLabel('cli_codex'), '기본(권장)')
  assert.equal(L.defaultModelLabel('openai_compat'), '기본 — 서버의 첫 모델')
  assert.equal(L.defaultModelLabel('api_openai'), '— 모델을 고르세요 —')
})

test('동시 실행 수·제한 시간이 기본값과 다를 때만 바꾼 값 있음', () => {
  assert.equal(L.limitsChanged(1, 300, 1, 300), false)
  assert.equal(L.limitsChanged(2, 300, 1, 300), true)
  assert.equal(L.limitsChanged(1, 120, 1, 300), true)
})

test('따로 지정 수는 지금 있는 AI 모듈만 센다', () => {
  assert.equal(L.overrideCount({ plan: 'codex', gone: 'codex', budget: '' }, ['plan', 'budget']), 1)
  assert.equal(L.overrideCount({}, ['plan']), 0)
})

test('위쪽 막대 칩: 진행 중이 우선, 그다음 준비됨/확인 필요', () => {
  assert.equal(L.aiChip(null), null)
  const base = { state: 'ready', detail: '마지막 연결 시험이 성공했습니다.', provider_name: '클로드', active_jobs: 0 }
  assert.deepEqual(L.aiChip(base), { text: 'AI 준비됨', tone: 'ok', title: '클로드: 마지막 연결 시험이 성공했습니다.' })
  const chk = L.aiChip({ ...base, state: 'check', detail: '아직 연결 시험을 하지 않았습니다.' })
  assert.equal(chk.text, 'AI 확인 필요')
  assert.equal(chk.tone, 'warn')
  assert.match(chk.title, /설정의 AI 칸/)
  assert.equal(L.aiChip({ ...base, state: 'check', active_jobs: 2 }).text, '진행 중 2건')
})

test('내보내기 점검 요약: 두 줄과 안 될 때만 할 일 한 줄(파일 경로·영어 원문 없음)', () => {
  const ok = { ok: true }
  const bad = { ok: false }
  const all = L.exportSummary({ hwpx_ok: true, pdf_ok: true, node: ok, kordoc: ok, chromium: ok })
  assert.deepEqual(all, { hwpx: 'HWPX 만들 수 있음', pdf: 'PDF 만들 수 있음', todo: null, nodeProblem: false })
  const noNode = L.exportSummary({ hwpx_ok: false, pdf_ok: false, node: bad, kordoc: bad, chromium: ok })
  assert.equal(noNode.hwpx, 'HWPX 만들 수 없음')
  assert.equal(noNode.nodeProblem, true)
  assert.match(noNode.todo, /Node\.js 20 이상/)
  const noPdf = L.exportSummary({ hwpx_ok: true, pdf_ok: false, node: ok, kordoc: ok, chromium: bad })
  assert.match(noPdf.todo, /크롬이나 엣지/)
  for (const s of [noNode.todo, noPdf.todo]) assert.doesNotMatch(s, /scripts\/|\.sh|\.ps1/)
})

test('종류 라디오 이름: 개발자 말(CLI) 대신 쉬운 이름, 모르는 종류는 원래 이름', () => {
  assert.equal(L.kindRadioLabel('cli_claude', 'x'), '클로드 (기본 · 구독 계정)')
  for (const k of ['cli_claude', 'cli_codex', 'cli_gemini']) assert.ok(!L.kindRadioLabel(k, '').includes('CLI'))
  assert.equal(L.kindRadioLabel('api_openai', 'OpenAI API 키'), 'OpenAI API 키')
})
