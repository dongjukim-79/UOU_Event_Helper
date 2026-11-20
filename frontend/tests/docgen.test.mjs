// 글 문서 화면 생성 기록 순수 계산 시험(node:test). 프런트에 시험 도구가 없어 node의 타입 지우기로 .ts를 바로 읽는다.
// 실행: node --experimental-strip-types --test frontend/tests/docgen.test.mjs (backend pytest가 대신 부른다)
// 표본은 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/doc/generations.ts'

const gen = (id, created_at, over = {}) => ({
  id, created_at, kind: 'ai', sha256: `s${id}`, rejected_rewrite: false, ...over,
})

test('새 생성본 알림: 채택 뒤 보관한 버린 재작성본(더 늦은 시각)은 고르지 않는다', () => {
  const kept = gen('g1', '2026-11-19T10:00:00+09:00', { rejected_rewrite: true, discarded_rewrite: false })
  const thrown = gen('g2', '2026-11-19T10:00:01+09:00', { rejected_rewrite: true, discarded_rewrite: true })
  assert.equal(L.latestAiGeneration([kept, thrown]), kept)
})

test('새 생성본 알림: 옛 기록(discarded_rewrite 칸 없음)도 같은 시각 뒤에 붙은 것은 버린 판', () => {
  const kept = gen('g1', '2026-11-19T10:00:00+09:00', { rejected_rewrite: true })
  const thrown = gen('g2', '2026-11-19T10:00:00+09:00', { rejected_rewrite: true })
  assert.equal(L.isDiscardedRewrite(kept, [kept, thrown]), false)
  assert.equal(L.isDiscardedRewrite(thrown, [kept, thrown]), true)
  assert.equal(L.latestAiGeneration([thrown, kept].reverse()), kept)
})

test('새 생성본 알림: 사용자 수정본은 빼고 가장 늦은 생성본, 없으면 null', () => {
  const a = gen('g1', '2026-11-19T09:00:00+09:00')
  const b = gen('g2', '2026-11-19T11:00:00+09:00', { kind: 'code' })
  const u = gen('u1', '2026-11-19T12:00:00+09:00', { kind: 'user' })
  assert.equal(L.latestAiGeneration([a, b, u]), b)
  assert.equal(L.latestAiGeneration([u]), null)
  assert.equal(L.latestAiGeneration([gen('g3', '2026-11-19T12:00:00+09:00', { discarded_rewrite: true, rejected_rewrite: true })]), null)
})
