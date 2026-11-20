// 화면 갈래 B 순수 계산 시험(node:test). 프런트에 시험 도구가 없어 node의 타입 지우기로 .ts를 바로 읽는다.
// 실행: node --experimental-strip-types --test frontend/tests/stage3b.test.mjs (backend pytest가 대신 부른다)
// 표본은 모두 지어낸 값(가상NN, 지어낸 번호판)이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/stage3/screenLogicB.ts'

const person = (id, over = {}) => ({
  id, category: '참석자', name: `가상${id}`, attendance: '미정', nameplate: null, precedence: null, tags: [], ...over,
})

test('명패 대상: 구분 기본값·불참 제외·명패 여부 우선', () => {
  const list = [
    person('01', { category: '내빈' }),
    person('02'),
    person('03', { category: '발표자', attendance: '불참' }),
    person('04', { nameplate: true }),
    person('05', { category: '내빈', nameplate: false }),
  ]
  assert.deepEqual(L.nameplateTargets(list, false).map((a) => a.id), ['01', '04'])
  assert.deepEqual(L.nameplateTargets(list, true).map((a) => a.id), ['01', '02', '04'])
})

test('명패 순서: 의전 순서가 앞, 없으면 명단 순', () => {
  const list = [
    person('01', { category: '내빈' }),
    person('02', { category: '내빈', precedence: 2 }),
    person('03', { category: '내빈', precedence: 1 }),
    person('04', { category: '발표자' }),
  ]
  assert.deepEqual(L.nameplateTargets(list, false).map((a) => a.id), ['03', '02', '01', '04'])
})

test('명패 대조 표시: 사람 id 기준(바뀜 판정의 people + 압축), 명단 추가 = 명패 누락', () => {
  const marks = L.plateMarksById({ a1: ['바뀜'], a2: ['추가'], a3: ['빠짐'] }, ['a1', 'a4'])
  assert.deepEqual(marks.get('a1'), ['바뀜', '압축'])
  assert.deepEqual(marks.get('a2'), ['누락'])   // 검사 '명패 누락'·대조표 PDF '누락'과 같은 말
  assert.deepEqual(marks.get('a3'), ['빠짐'])
  assert.deepEqual(marks.get('a4'), ['압축'])
  assert.equal(marks.has('a5'), false)
  assert.equal(L.plateMarksById(undefined, undefined).size, 0)
})

test('누락·바뀜 고르기: 지금 대상 중 누락·바뀜인 사람만(빠짐·압축 제외)', () => {
  const marks = L.plateMarksById({ a1: ['바뀜'], a2: ['추가'], a3: ['빠짐'], a9: ['추가'] }, ['a4'])
  assert.deepEqual(L.reprintPicks(['a1', 'a2', 'a3', 'a4'], marks), ['a1', 'a2'])
})

test('최근 출력 파일 고르기', () => {
  const files = ['명패_2026-12-04_01.pdf', '명패_2026-12-04_02.pdf', '명패_대조표.pdf', '명패_재출력_a_x.pdf']
  assert.equal(L.latestFile(files, L.MAIN_FILE_PATTERNS.nameplate), '명패_2026-12-04_02.pdf')
  assert.equal(L.latestFile(['서명부_2026-12-04_01.hwpx'], L.MAIN_FILE_PATTERNS.signin_paper), null)
  assert.equal(L.latestFile([], /x/), null)
})

const plan = () => ({
  revision: 3,
  kind: 'banquet',
  paper: 'A3',
  tables: [{ id: 'H', label: 'HEAD', shape: 'row', seats: 3, x_mm: 210, y_mm: 40 }],
  seats: [
    { id: 'H-1', code: 'H1', table_id: 'H', order: 1, x_mm: 210, y_mm: 40, pinned: false },
    { id: 'H-2', code: 'H2', table_id: 'H', order: 2, x_mm: 172, y_mm: 40, pinned: false },
    { id: 'H-3', code: 'H3', table_id: 'H', order: 3, x_mm: 248, y_mm: 40, pinned: false },
  ],
  assignments: { 'H-1': 'a1', 'H-2': 'a2' },
  confirmed_at: null,
})

test('좌석 끌어 놓기: 빈 자리로 옮기면 옮긴 자리만 고정', () => {
  const p = L.moveAssignment(plan(), { kind: 'seat', seatId: 'H-1' }, 'H-3')
  assert.deepEqual(p.assignments, { 'H-2': 'a2', 'H-3': 'a1' })
  assert.equal(p.seats.find((s) => s.id === 'H-3').pinned, true)
  assert.equal(p.seats.find((s) => s.id === 'H-1').pinned, false)
})

test('좌석 끌어 놓기: 사람 있는 자리면 서로 바꾸고 둘 다 고정', () => {
  const p = L.moveAssignment(plan(), { kind: 'seat', seatId: 'H-1' }, 'H-2')
  assert.deepEqual(p.assignments, { 'H-1': 'a2', 'H-2': 'a1' })
  assert.deepEqual(p.seats.filter((s) => s.pinned).map((s) => s.id).sort(), ['H-1', 'H-2'])
})

test('미배정 사람을 놓으면 있던 사람은 미배정이 되고, 다른 자리에 있던 같은 사람은 빠진다', () => {
  let p = L.moveAssignment(plan(), { kind: 'person', attendeeId: 'a3' }, 'H-1')
  assert.deepEqual(p.assignments, { 'H-1': 'a3', 'H-2': 'a2' })
  p = L.moveAssignment(p, { kind: 'person', attendeeId: 'a2' }, 'H-3')
  assert.deepEqual(p.assignments, { 'H-1': 'a3', 'H-3': 'a2' })
  assert.equal(p.seats.find((s) => s.id === 'H-2').pinned, false)
  // 원본은 그대로
  assert.deepEqual(plan().assignments, { 'H-1': 'a1', 'H-2': 'a2' })
})

test('좌석 비우기·고정 바꾸기·같은 자리 놓기', () => {
  const base = plan()
  assert.equal(L.moveAssignment(base, { kind: 'seat', seatId: 'H-1' }, 'H-1'), base)
  assert.equal(L.moveAssignment(base, { kind: 'seat', seatId: 'H-1' }, '없음'), base)
  const c = L.clearSeat(base, 'H-2')
  assert.deepEqual(c.assignments, { 'H-1': 'a1' })
  assert.equal(L.togglePin(base, 'H-2').seats.find((s) => s.id === 'H-2').pinned, true)
})

test('새 배치 틀로 배정 옮기기: 없는 좌석의 사람 수를 센다', () => {
  const old = L.togglePin(plan(), 'H-2')
  const next = { ...plan(), revision: 0, assignments: {}, seats: plan().seats.slice(0, 2), tables: [{ ...plan().tables[0], seats: 2 }] }
  const moved = L.carryAssignments({ ...old, assignments: { 'H-1': 'a1', 'H-2': 'a2', 'H-3': 'a3' } }, next)
  assert.equal(moved.dropped, 1)
  assert.deepEqual(moved.plan.assignments, { 'H-1': 'a1', 'H-2': 'a2' })
  assert.equal(moved.plan.revision, 3)
  assert.equal(moved.plan.seats.find((s) => s.id === 'H-2').pinned, true)
  assert.equal(L.samePlan(moved.plan, moved.plan), true)
  assert.equal(L.samePlan(moved.plan, old), false)
})

test('자리배치 대상과 미배정', () => {
  const list = [
    person('a1', { category: '내빈' }),
    person('a2'),
    person('a3', { tags: ['단상'] }),
    person('a4', { category: '발표자', attendance: '불참' }),
  ]
  assert.deepEqual(L.seatingEligible(list, 'stage').map((a) => a.id), ['a1', 'a3'])
  assert.deepEqual(L.unassignedPeople(list, { kind: 'banquet', assignments: { x: 'a1' } }).map((a) => a.id), ['a2', 'a3'])
})

test('좌석 칸 크기와 그림 범위', () => {
  const box = L.seatBox(plan().seats)
  assert.equal(box.h, 13)
  assert.ok(box.w <= 36 && box.w >= 16)
  const [x0, y0, w, h] = L.seatingViewBox(plan().seats, box.w, box.h)
  assert.equal(y0, 0)
  assert.ok(Math.abs(w / h - 420 / 297) < 1e-9)
  assert.ok(x0 <= 0)
})

test('번호판 정규화·형식', () => {
  assert.equal(L.normalizePlate('12 가 3456'), '12가3456')
  assert.equal(L.normalizePlate('서울 123나-4567'), '123나4567')
  assert.equal(L.normalizePlate('없음'), '없음')
  assert.equal(L.plateOk('12가3456'), true)
  assert.equal(L.plateOk('가3456'), false)
})

test('수동 추가: 형식·겹침을 막는다', () => {
  let r = L.addManualTarget([], '12가 3456', '운영 차량', 'p_test01')
  assert.equal(r.error, null)
  assert.deepEqual(r.targets[0], { id: 'p_test01', plate: '12가3456', attendee_id: null, note: '운영 차량', excluded: false })
  const again = L.addManualTarget(r.targets, '12가-3456', '', 'p_test02')
  assert.match(again.error, /이미/)
  assert.match(L.addManualTarget([], '12345', '', 'p_x').error, /형식/)
  assert.match(L.addManualTarget([], '  ', '', 'p_x').error, /적으세요/)
  r = L.addManualTarget(r.targets, '34다5678', '동의 확인: 사용자', 'p_test03', 'a_1')
  assert.equal(r.targets[1].attendee_id, 'a_1')
})

test('겹친 번호·현장 확인 목록·상태별 대수', () => {
  const t = [
    { id: 'p1', plate: '12가3456', attendee_id: null, note: '', excluded: false },
    { id: 'p2', plate: '12가 3456', attendee_id: null, note: '', excluded: false },
    { id: 'p3', plate: '34다5678', attendee_id: null, note: '', excluded: false },
    { id: 'p4', plate: '56라7890', attendee_id: null, note: '', excluded: true },
    { id: 'p5', plate: '45마6789', attendee_id: null, note: '', excluded: false },
  ]
  assert.deepEqual([...L.duplicatePlateIds(t)], ['p2'])
  const last = { p1: 'success', p3: 'fail', p4: 'ambiguous', p5: 'check' }
  assert.deepEqual(L.siteCheckTargets(t, last).map((x) => x.id), ['p3', 'p5'])
  assert.deepEqual(L.statusCounts(t, last), { success: 1, notfound: 0, ambiguous: 0, fail: 1, check: 1, pending: 1 })
  // 같은 번호의 뒤 대상은 실행에서 빠지므로 '미실행'으로 세지 않는다
  assert.equal(L.statusCounts(t, last, L.duplicatePlateIds(t)).pending, 0)
  assert.equal(L.sameTargets(t, t.map((x) => ({ ...x }))), true)
  assert.equal(L.sameTargets(t, t.slice(1)), false)
})

test('안내 목록 잇기·표지·링크', () => {
  assert.equal(L.joinPhones(['010-0000-0001', '', '010-0000-0002'], 'newline'), '010-0000-0001\n010-0000-0002')
  assert.equal(L.joinPhones(['010-0000-0001', '010-0000-0002'], 'comma'), '010-0000-0001, 010-0000-0002')
  assert.equal(L.joinEmails(['a@example.com', 'b@example.com']), 'a@example.com; b@example.com')
  assert.deepEqual(L.parseTags('오찬, 단상,오찬\n'), ['오찬', '단상'])
  const links = L.parseLinks('배치도 | https://example.com/a\n\nhttps://example.com/b')
  assert.deepEqual(links, [['배치도', 'https://example.com/a'], ['https://example.com/b', 'https://example.com/b']])
  assert.equal(L.formatLinks(links), '배치도 | https://example.com/a\nhttps://example.com/b | https://example.com/b')
})
