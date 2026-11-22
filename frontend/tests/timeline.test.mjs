// 행사 화면 D-day 타임라인·새 행사 접이식의 순수 계산 시험(node:test). 표본은 지어낸 값이다.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as T from '../src/pages/event/timelineLogic.ts'
import * as F from '../src/pages/eventFormLogic.ts'

const EV = '2026-12-10'
const task = (key, due, over = {}) => ({
  key,
  title: `업무 ${key}`,
  due,
  status: '예정',
  overdue: false,
  is_today: false,
  depends_on: [],
  ...over,
})

test('상태 → 점 모양: 완료·건너뜀이 기한 지남보다 앞서고, 진행 중·예정을 가른다', () => {
  assert.equal(T.toneOf({ status: '완료', overdue: true }), 'done')
  assert.equal(T.toneOf({ status: '건너뜀', overdue: false }), 'skip')
  assert.equal(T.toneOf({ status: '진행 중', overdue: true }), 'late')
  assert.equal(T.toneOf({ status: '진행 중', overdue: false }), 'doing')
  assert.equal(T.toneOf({ status: '예정', overdue: false }), 'todo')
  // 색만으로 가르지 않게 모양 글자가 모두 다르다
  assert.equal(new Set(Object.values(T.TONE_MARK)).size, 6)
  assert.equal(T.worstTone(['done', 'todo', 'late']), 'late')
  assert.equal(T.worstTone(['done', 'skip']), 'done')
})

test('날 수 계산·D 글자', () => {
  assert.equal(T.dayDiff(EV, '2026-10-26'), -45)
  assert.equal(T.dayDiff(EV, '2026-12-24'), 14)
  assert.equal(T.addDays(EV, -45), '2026-10-26')
  assert.equal(T.addDays('2026-12-31', 1), '2027-01-01')
  assert.equal(T.relLabel(-40), 'D-40')
  assert.equal(T.relLabel(0), 'D-day')
  assert.equal(T.relLabel(3), 'D+3')
})

test('가로축 범위: 업무가 없으면 D-45~D+14, 있으면 업무 범위(+하루 여유)와 행사일을 품는다', () => {
  assert.deepEqual(T.axisRange([], null), { from: -45, to: 14 })
  assert.deepEqual(T.axisRange([-40, -10, 7], null), { from: -41, to: 8 })
  // 행사 전 업무만 있어도 행사일(0)은 들어간다
  assert.deepEqual(T.axisRange([-30, -20], null), { from: -31, to: 2 })
  // 오늘이 가까우면 넣고, 아주 멀면 넣지 않는다
  assert.deepEqual(T.axisRange([-30, 5], -35), { from: -36, to: 6 })
  assert.deepEqual(T.axisRange([-30, 5], -200), { from: -31, to: 6 })
  const r = { from: -40, to: 10 }
  assert.equal(T.xPct(-40, r), 0)
  assert.equal(T.xPct(10, r), 100)
  assert.equal(T.xPct(-15, r), 50)
  assert.equal(T.xPct(11, r), null)
})

test('같은 날 업무는 한 점으로 묶고(+N), 가까운 점은 다른 줄로 내린다', () => {
  const tasks = [
    task('a', '2026-11-01', { status: '완료' }),
    task('b', '2026-11-01', { overdue: true }),
    task('c', '2026-11-02'),
    task('d', '2026-12-10'),
  ]
  const tl = T.buildTimeline(tasks, EV, '2026-11-20')
  assert.equal(tl.clusters.length, 3)
  const first = tl.clusters[0]
  assert.deepEqual(
    first.tasks.map((t) => t.key),
    ['a', 'b'],
  )
  assert.equal(first.tone, 'late') // 묶음은 가장 급한 상태로
  assert.equal(tl.clusterOf.b, first.id)
  // 하루 차이(c)는 같은 줄에 두면 겹치므로 다음 줄
  assert.equal(first.lane, 0)
  assert.equal(tl.clusters[1].lane, 1)
  // 행사일 점은 멀리 있어 첫 줄로 돌아온다
  assert.equal(tl.clusters[2].lane, 0)
  assert.equal(tl.lanes, 2)
  assert.ok(Math.abs(tl.eventX - (100 * (0 - tl.range.from)) / (tl.range.to - tl.range.from)) < 1e-9)
  assert.ok(tl.todayX !== null && tl.todayX > 0 && tl.todayX < tl.eventX)
})

test('줄은 maxLanes까지만 — 넘치면 가장 덜 붐비는 줄에 겹친다', () => {
  const tasks = ['01', '02', '03', '04', '05'].map((d, i) => task(`k${i}`, `2026-11-${d}`))
  const tl = T.buildTimeline(tasks, EV, null, { minGapPct: 50, maxLanes: 2 })
  assert.equal(tl.lanes, 2)
  assert.ok(tl.clusters.every((c) => c.lane < 2))
  assert.equal(tl.todayX, null)
})

test('선행 업무가 있으면 선행 기한 → 내 기한 막대를 내 줄에 그린다(목록에 없는 선행은 뺀다)', () => {
  const tasks = [
    task('plan', '2026-10-31'),
    task('approve', '2026-11-05', { depends_on: ['plan', 'ghost'] }),
    task('weird', '2026-10-20', { depends_on: ['approve'] }),
  ]
  const tl = T.buildTimeline(tasks, EV, null)
  assert.equal(tl.bars.length, 2)
  const bar = tl.bars.find((b) => b.key === 'plan→approve')
  assert.ok(bar && bar.fromX < bar.toX && !bar.late)
  const lane = tl.clusters.find((c) => c.tasks.some((t) => t.key === 'approve')).lane
  assert.equal(bar.lane, lane)
  // 선행 기한이 더 늦게 잡힌 업무는 표시(late)
  assert.equal(tl.bars.find((b) => b.key === 'approve→weird').late, true)
})

test('눈금은 행사일(0)에 맞춰 찍힌다', () => {
  const tl = T.buildTimeline([task('a', '2026-10-26'), task('b', '2026-12-24')], EV, null)
  assert.ok(tl.ticks.some((k) => k.rel === 0 && k.label === 'D-day'))
  assert.ok(tl.ticks.every((k) => k.rel % 7 === 0))
})

test('휴대폰 폭 주 단위: 행사 전은 D-day로 끝나는 주, 행사 뒤는 D+1부터 끊고 빈 주는 뺀다', () => {
  const tasks = [
    task('a', '2026-12-10'), // D-day
    task('b', '2026-12-04'), // D-6
    task('c', '2026-12-03'), // D-7
    task('d', '2026-12-11'), // D+1
    task('e', '2026-12-24'), // D+14
  ]
  const ws = T.weekGroups(tasks, EV, '2026-12-05')
  assert.deepEqual(
    ws.map((w) => [w.label, w.tasks.map((t) => t.key)]),
    [
      ['D-13 ~ D-7', ['c']],
      ['D-6 ~ D-day', ['b', 'a']],
      ['D+1 ~ D+7', ['d']],
      ['D+8 ~ D+14', ['e']],
    ],
  )
  assert.equal(ws[1].hasToday, true)
  assert.equal(ws[1].hasEvent, true)
  assert.equal(ws[0].startDate, '2026-11-27')
  assert.equal(ws[0].endDate, '2026-12-03')
})

test('휴대폰 폭 주 단위: 오늘이 든 주는 업무가 없어도 업무 범위 안이면 빈 주로 넣는다', () => {
  const tasks = [task('a', '2026-10-26'), task('b', '2026-12-09')] // D-45, D-1
  const ws = T.weekGroups(tasks, EV, '2026-11-22') // D-18
  const today = ws.find((w) => w.hasToday)
  assert.ok(today)
  assert.equal(today.label, 'D-20 ~ D-14')
  assert.deepEqual(today.tasks, [])
  assert.deepEqual(ws.map((w) => w.fromRel), [...ws.map((w) => w.fromRel)].sort((x, y) => x - y))
  // 업무 범위 밖의 오늘은 넣지 않는다
  assert.equal(T.weekGroups(tasks, EV, '2027-03-01').some((w) => w.hasToday), false)
  assert.equal(T.weekGroups([], EV, '2026-11-22').length, 0)
})

test('상태별 개수', () => {
  const c = T.toneCounts([
    { status: '완료', overdue: false },
    { status: '예정', overdue: true },
    { status: '예정', overdue: false },
  ])
  assert.deepEqual(c, { done: 1, doing: 0, todo: 1, late: 1, past: 0, skip: 0 })
})

test('만들기 전 지난 업무: 기한 지남과 따로 세고, 범례·오늘 할 일 문구가 서로 맞는다', () => {
  // 서버가 만들기 전에 지난 업무는 overdue=false, before_created=true로 준다(planner.plan)
  const tasks = [
    { status: '예정', overdue: false, before_created: true },
    { status: '진행 중', overdue: false, before_created: true },
    { status: '완료', overdue: false, before_created: false },
    { status: '예정', overdue: false },
  ]
  assert.equal(T.toneOf(tasks[0]), 'past')
  assert.equal(T.toneOf({ status: '완료', overdue: false, before_created: true }), 'done') // 끝낸 일은 끝남
  const c = T.toneCounts(tasks)
  assert.equal(c.late, 0)
  assert.equal(c.past, 2)
  assert.equal(T.TONE_LABEL.past, '만들기 전 지난 업무')
  // 범례: '기한 지남 0' 옆에 '만들기 전 지난 업무 2'가 함께 보인다
  const legend = T.legendTones(c).map((t) => `${T.TONE_LABEL[t]} ${c[t]}`)
  assert.ok(legend.includes('기한 지남 0') && legend.includes('만들기 전 지난 업무 2'), legend.join(' · '))
  // 없으면 범례에서 뺀다(건너뜀처럼)
  assert.ok(!T.legendTones(T.toneCounts([{ status: '예정', overdue: false }])).includes('past'))
  // 오늘 할 일 칸: 만들기 전 지난 업무가 있으면 '없습니다'로만 끝내지 않고 그 수를 짚는다
  assert.equal(T.focusEmptyText(0), '오늘 할 일과 기한이 지난 일이 없습니다.')
  const msg = T.focusEmptyText(4)
  assert.ok(msg.includes('4건') && msg.includes('만들기 전'), msg)
  assert.equal(T.worstTone(['todo', 'past']), 'past')
  assert.equal(T.worstTone(['past', 'late']), 'late')
  // 화면이 이 계산을 쓴다
  const page = readFileSync(new URL('../src/pages/EventPage.tsx', import.meta.url), 'utf8')
  assert.ok(page.includes('focusEmptyText(lateStartTasks(schedule.tasks).length)'))
  assert.ok(page.includes('만들기 전 지난 업무 {late.length}건'))
  const tl = readFileSync(new URL('../src/pages/event/ScheduleTimeline.tsx', import.meta.url), 'utf8')
  assert.ok(tl.includes('legendTones(counts)'))
})

// ---- 새 행사·기본정보 접이식 ----

const blank = {
  kind: '세미나',
  purpose: '',
  summary: '',
  endDate: '',
  endTime: '',
  venueKind: '강의실',
  mapUrl: '',
  audienceDesc: '',
  capacity: '',
  external: false,
  department: '',
  coHosts: '',
  notes: '',
  program: [],
  budgetSource: '',
  budget: [],
  templateBundle: '',
}

test('새 행사(빈 값)는 모두 접고, 값이 든 묶음만 펼친다', () => {
  assert.deepEqual(F.foldOpen(blank, 'example-default'), { more: false, program: false, budget: false, advanced: false })
  assert.equal(F.foldOpen({ ...blank, capacity: '30' }, '').more, true)
  assert.equal(F.foldOpen({ ...blank, kind: '워크숍' }, '').more, true)
  assert.equal(F.foldOpen({ ...blank, notes: '  ' }, '').more, false)
  assert.equal(F.foldOpen({ ...blank, external: true }, '').more, true)
  assert.equal(F.foldOpen({ ...blank, program: [{}] }, '').program, true)
  assert.equal(F.foldOpen({ ...blank, budgetSource: '○○사업비' }, '').budget, true)
})

test('고급(문서 서식)은 기본 묶음과 다를 때만 펼치고, 한 줄 글자는 기본/이름', () => {
  assert.equal(F.foldOpen({ ...blank, templateBundle: 'example-default' }, 'example-default').advanced, false)
  assert.equal(F.foldOpen({ ...blank, templateBundle: 'my' }, 'example-default').advanced, true)
  assert.equal(F.foldOpen({ ...blank, templateBundle: 'my' }, '').advanced, false) // 기본을 모르면 아직 펼치지 않는다
  const name = (id) => ({ my: '우리 팀 서식' })[id]
  assert.equal(F.bundleLine('', 'example-default', name), '기본')
  assert.equal(F.bundleLine('example-default', 'example-default', name), '기본')
  assert.equal(F.bundleLine('my', 'example-default', name), '우리 팀 서식')
  assert.equal(F.bundleLine('gone', 'example-default', name), '목록에 없는 서식')
})

// ---- 화면 계약(소스 확인) ----

const src = (p) => readFileSync(new URL(`../src/pages/${p}`, import.meta.url), 'utf8')

test('새 행사 화면: 양식 묶음 칸은 고급 안 한 줄, 모듈 이름은 만들 문서 고르기', () => {
  const s = src('EventFormPage.tsx')
  assert.ok(s.includes('만들 문서 고르기'))
  assert.ok(!s.includes('이 행사에서 쓸 모듈'))
  assert.ok(s.includes("foldProps('advanced')") && s.includes('문서 서식:'))
  assert.ok(s.indexOf('id="f-bundle"') > s.indexOf("foldProps('advanced')"))
  // 처음 보이는 칸(행사명·날짜·시작 시각·장소)은 '더 적기'보다 앞
  const more = s.indexOf("foldProps('more')")
  for (const id of ['id="f-title"', 'id="f-date"', 'id="f-start"', 'id="f-venue"']) assert.ok(s.indexOf(id) < more, id)
  for (const id of ['id="f-end"', 'id="f-aud"', 'id="f-cap"', 'id="f-notes"']) assert.ok(s.indexOf(id) > more, id)
  // 오류 칸이 접힌 곳에 있으면 바깥 접이식까지 모두 편다
  assert.ok(s.includes("det.parentElement?.closest('details')"))
})

test('행사 화면: 타임라인이 먼저, 목록은 접이식, 지우기는 위험 구역, 경로 글자 대신 폴더 열기', () => {
  const s = src('EventPage.tsx')
  assert.ok(s.indexOf('<ScheduleTimeline') < s.indexOf('전체 업무 표로 보기'))
  assert.ok(s.includes('api.openFolder({ eventId: id })'))
  assert.ok(!s.includes('폴더: {detail.folder}'))
  // 2026-11-22 단계 카드 흐름: 위험 구역은 단계 카드·일정표 뒤(맨 아래)
  assert.ok(s.indexOf('위험 구역') > s.indexOf('전체 업무 표로 보기'))
  assert.ok(s.indexOf('위험 구역') > s.indexOf('className="step-flow"'))
  assert.equal(s.match(/setTrashOpen\(true\)/g).length, 1)
  const list = src('EventListPage.tsx')
  assert.ok(!list.includes('event.json'))
  assert.ok(!list.includes('{ev.kind} · {ev.folder}'))
  assert.ok(list.includes('행사 정보 파일이 손상됐습니다'))
  // 손상 폴더는 이름만 보내고 서버가 행사 폴더 아래에서 찾는다(운영체제별 구분자를 프런트가 잇지 않는다)
  assert.ok(list.includes('api.openFolder({ folder })'))
})

test('양식 묶음 화면: 쓰이지 않는 표시 이름·협조 기본값 칸은 화면에서 빼되 저장값은 실어 보낸다', () => {
  const s = src('BundlesPage.tsx')
  for (const id of ['be-org', 'be-dept', 'be-fund']) assert.ok(!s.includes(`id="${id}"`), id)
  assert.ok(!s.includes('기본 협조 요청'))
  assert.ok(s.includes('org_label: f.org_label.trim()'))
  assert.ok(s.includes('고급 — 서식 바꾸기'))
  assert.ok(s.includes('우리 부서 문서 모양 세트'))
})

test('점 아래 제목: 하나면 이름, 여럿이면 외 N건', () => {
  assert.equal(T.clusterTitle({ tasks: [{ title: '계획(안) 작성' }] }), '계획(안) 작성')
  assert.equal(T.clusterTitle({ tasks: [{ title: '가' }, { title: '나' }, { title: '다' }] }), '가 외 2건')
})

test('제목이 겹치면 그림을 넓혀 겹치지 않게 한다', () => {
  const days = ['2026-11-01', '2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05', '2026-11-06']
  const tasks = days.map((d, i) => task('t' + i, d))
  const narrow = T.fitTimeline(tasks, EV, null, 400, { labelPx: 104, maxLanes: 3 })
  assert.ok(narrow.widthPx > 400)
  assert.equal(narrow.tl.overlaps, 0)
  const roomy = T.fitTimeline([task('a', '2026-10-26'), task('b', '2026-12-09')], EV, null, 1200, { labelPx: 104 })
  assert.equal(roomy.widthPx, 1200)
  assert.equal(roomy.tl.overlaps, 0)
})
