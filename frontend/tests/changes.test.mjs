// 바뀜 항목(docs/changes-design.md 2장)의 화면 쪽 순수 계산 시험(node:test). 프런트에 시험 도구가 없어 node의 타입 지우기로 .ts를 바로 읽는다.
// 실행: node --experimental-strip-types --test frontend/tests/changes.test.mjs (backend pytest가 대신 부른다)
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/components/changeLogic.ts'

const changes = (over = {}) => ({ items: [], remedies: [], partial: {}, note: null, people: {}, ...over })
const item = (kind, text, remedy = null) => ({ kind, text, remedy })

test('카드 문구: 항목 문구를 그대로 · 로 잇는다(다시 감싸지 않음)', () => {
  const c = changes({
    items: [item('기본정보', '기본정보 바뀜(행사명, 장소)', 'regenerate'), item('명단', '명단 바뀜(1명 직위)', 'reprint')],
  })
  assert.equal(L.cardText(c), '기본정보 바뀜(행사명, 장소) · 명단 바뀜(1명 직위)')
  assert.equal(L.cardText(changes()), '')
  assert.equal(L.cardText(undefined), '')
  assert.equal(L.cardText(null), '')
})

test('카드 문구: 여러 산출물이면 이어 붙이되 같은 문구는 한 번', () => {
  const a = changes({ items: [item('기본정보', '기본정보 바뀜(일시)')] })
  const b = changes({ items: [item('기본정보', '기본정보 바뀜(일시)'), item('앞선 산출물', '앞선 산출물 바뀜(계획서(안))')] })
  assert.equal(L.cardText([a, b]), '기본정보 바뀜(일시) · 앞선 산출물 바뀜(계획서(안))')
  assert.equal(L.cardText([]), '')
})

test('띠 단추: 처리 함수가 있는 처방만, 받은 순서(무거운 순) 그대로', () => {
  const c = changes({
    items: [item('기본정보', '기본정보 바뀜(행사명, 예산)', 'regenerate'), item('내보낸 파일', '내보낸 파일 오래됨(HWPX)', 'reexport')],
    remedies: ['regenerate', 'refill', 'reexport'],
    partial: { refill: '예산만' },
  })
  const noop = () => {}
  const { buttons, missing } = L.bandButtons(c, { regenerate: noop, refill: noop })
  assert.deepEqual(buttons.map((b) => b.remedy), ['regenerate', 'refill'])
  assert.deepEqual(buttons.map((b) => b.label), ['다시 만들기', '표 다시 채우기'])
  assert.deepEqual(buttons.map((b) => b.partial), [null, '예산만'])
  assert.deepEqual(missing, ['reexport'])
})

test('띠 단추: 처방 없는 항목만 있으면 단추 없음, 빠진 처리 함수도 없음', () => {
  const c = changes({ items: [item('명단', '명단 바뀜(명단을 읽을 수 없음)')] })
  assert.deepEqual(L.bandButtons(c, { reprint: () => {} }), { buttons: [], missing: [] })
})

test('띠 단추 이름표: 처방 다섯', () => {
  assert.deepEqual(L.REMEDY_LABELS, {
    refill: '표 다시 채우기',
    regenerate: '다시 만들기',
    reexport: '다시 내보내기',
    reprint: '다시 출력',
    republish: '다시 올리기',
  })
})

test('띠 단추: 참석자 페이지 — 다시 올리기는 처리 함수가 있을 때만', () => {
  const c = changes({ items: [item('올린 페이지', '올린 페이지 바뀜(행사 사실)', 'republish')], remedies: ['republish'] })
  assert.deepEqual(
    L.bandButtons(c, { republish: () => {} }).buttons.map((b) => [b.remedy, b.label]),
    [['republish', '다시 올리기']],
  )
  assert.deepEqual(L.bandButtons(c, {}), { buttons: [], missing: ['republish'] })
  assert.equal(L.cardText(c), '올린 페이지 바뀜(행사 사실)')
})

test('띠 단추: 홍보물 — 종류가 여럿이어도 다시 출력 한 단추, 카드와 같은 문구', () => {
  const c = changes({
    items: [
      item('기본정보', '기본정보 바뀜(장소)', 'reprint'),
      item('내보낸 파일', '내보낸 파일 오래됨(3번 품목)', 'reprint'),
    ],
    remedies: ['reprint'],
  })
  const { buttons, missing } = L.bandButtons(c, { reprint: () => {} })
  assert.deepEqual(buttons.map((b) => b.label), ['다시 출력'])
  assert.deepEqual(missing, [])
  assert.equal(L.cardText(c), '기본정보 바뀜(장소) · 내보낸 파일 오래됨(3번 품목)')
})

test('띠를 그릴지: 항목이나 안내가 있을 때만', () => {
  assert.equal(L.hasChanges(changes()), false)
  assert.equal(L.hasChanges(undefined), false)
  assert.equal(L.hasChanges(changes({ items: [item('양식 묶음', '양식 묶음 바뀜', 'regenerate')] })), true)
  assert.equal(L.hasChanges(changes({ note: '안내' })), true)
})

test('행사 화면: 고르지 않은 모듈도 산출물(출력·올린 페이지)이 있으면 쓰는 모듈 카드로 — 카드 = 띠', () => {
  const m = (screen, docScreen = false) => ({ screen, docScreen })
  // 고른 모듈은 늘 보인다
  assert.equal(L.shownOnEvent(m('promo'), { inUse: true, hasArtifact: false, hasJob: false }), true)
  // 홍보물·참석자 페이지·글 문서는 산출물이 있으면 보인다(바뀜 항목이 카드에 나와야 한다)
  for (const x of [m('promo'), m('attendee'), m('doc', true)]) {
    assert.equal(L.shownOnEvent(x, { inUse: false, hasArtifact: true, hasJob: false }), true)
    assert.equal(L.shownOnEvent(x, { inUse: false, hasArtifact: false, hasJob: false }), false)
  }
  // 글 문서는 만드는 중이어도 보인다(지금 규칙 그대로)
  assert.equal(L.shownOnEvent(m('doc', true), { inUse: false, hasArtifact: false, hasJob: true }), true)
  // 그 밖 화면은 고른 것만
  assert.equal(L.shownOnEvent(m('print'), { inUse: false, hasArtifact: true, hasJob: false }), false)
})
