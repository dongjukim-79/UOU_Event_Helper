// 받침에 따른 조사 고르기(이탈 확인 창·MCP 카드 문구) 시험(node:test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { josa, josaRo } from '../src/josa.ts'

test('을/를: 받침 있으면 을, 없으면 를', () => {
  assert.equal(josa('만들기', '을', '를'), '를')
  assert.equal(josa('설정 저장', '을', '를'), '을')
  assert.equal(josa('이 범위로 적용', '을', '를'), '을')
  assert.equal(josa('메모 저장 ', '을', '를'), '을')
})

test('이/가: 확인 창의 사라지는 것', () => {
  assert.equal(josa('고친 내용', '이', '가'), '이')
  assert.equal(josa('적고 있던 메모', '이', '가'), '가')
  assert.equal(josa('PDF', '이', '가'), '가')
})

test('로/으로: ㄹ 받침과 받침 없음은 로', () => {
  assert.equal(josaRo('읽기만'), '으로')
  assert.equal(josaRo('읽기 + 작성 지침·검사 + 초안 저장'), '으로')
  assert.equal(josaRo('서울'), '로')
  assert.equal(josaRo('학교'), '로')
})
