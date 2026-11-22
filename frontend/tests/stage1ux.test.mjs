// 1단계 화면 순수 계산 시험(node:test). 실행: node --experimental-strip-types --test frontend/tests/stage1ux.test.mjs
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/eventFormLogic.ts'

const mod = (id, implemented, preview = false) => ({ id, implemented, preview })

test('모듈 고르기 묶음: 공개 / 미리 써 보기 / 공개 전', () => {
  const g = L.groupModules([mod('schedule', true), mod('plan', true), mod('roster', true, true), mod('poster', false)])
  assert.deepEqual(g.open.map((m) => m.id), ['schedule', 'plan'])
  assert.deepEqual(g.preview.map((m) => m.id), ['roster'])
  assert.deepEqual(g.closed.map((m) => m.id), ['poster'])
})

test('문서 한꺼번에 만들기 대상: 이 행사에서 고른 열린 문서만, 만드는 순서대로', () => {
  const ms = ['budget_table', 'plan', 'venue', 'coop_letter', 'scenario', 'press'].map((id) => mod(id, true))
  assert.deepEqual(L.genAllTargets(ms, ['schedule']), [])
  assert.deepEqual(L.genAllTargets(ms, ['press', 'schedule', 'plan']), ['plan', 'press'])
  assert.deepEqual(L.genAllTargets(ms, ['schedule', ...L.GEN_ALL_ORDER]), [...L.GEN_ALL_ORDER])
  // 닫힌 모듈·모듈 목록에 없는 모듈은 뺀다
  assert.deepEqual(L.genAllTargets([mod('plan', false)], ['plan']), [])
  assert.deepEqual(L.genAllTargets([], ['plan']), [])
})

test('만들기 전에 지난 업무: 끝나지 않은 before_created만', () => {
  const tasks = [
    { key: 'a', status: '예정', before_created: true },
    { key: 'b', status: '완료', before_created: true },
    { key: 'c', status: '진행 중', before_created: true },
    { key: 'd', status: '예정', before_created: false },
    { key: 'e', status: '예정' },
  ]
  assert.deepEqual(L.lateStartTasks(tasks).map((t) => t.key), ['a', 'c'])
})
