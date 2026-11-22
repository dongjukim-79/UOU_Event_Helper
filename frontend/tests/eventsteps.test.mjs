// 행사 화면 단계 카드·업무 배지와 새 행사 '만들 문서 고르기' 미리 체크의 순수 계산 시험(node:test).
// 실행: node --test tests/eventsteps.test.mjs (frontend 폴더에서)
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as S from '../src/pages/event/stepsLogic.ts'
import * as L from '../src/pages/eventFormLogic.ts'

const src = (rel) => readFileSync(new URL(`../src/${rel}`, import.meta.url), 'utf8')

const sm = (id, stage, over = {}) => ({
  id,
  name: id,
  stage,
  implemented: true,
  doc: stage <= 2,
  made: false,
  running: false,
  issues: 0,
  href: `/x/${id}`,
  ...over,
})

test('단계 묶기: 등록부 stage → STEP, 일정표는 빼고 빈 단계는 숨긴다', () => {
  assert.equal(S.stepOf(1), 1)
  assert.equal(S.stepOf(2), 1)
  assert.equal(S.stepOf(3), 2)
  assert.equal(S.stepOf(4), 3)
  assert.equal(S.stepOf(5), 4)
  assert.equal(S.stepOf(6), 5)
  assert.equal(S.stepOf(7), 5)
  const steps = S.buildSteps([sm('schedule', 1), sm('plan', 2), sm('budget_table', 2), sm('report', 7, { doc: true })])
  assert.deepEqual(steps.map((s) => s.n), [1, 5])
  assert.deepEqual(steps[0].moduleIds, ['plan', 'budget_table'])
  assert.equal(S.buildSteps([sm('schedule', 1)]).length, 0)
})

test('큰 버튼 하나: 만들기 → 이어서 고치기 → 내려받기', () => {
  let [st] = S.buildSteps([sm('plan', 2, { name: '계획서(안)' }), sm('budget_table', 2, { name: '행사 예산표' })])
  assert.deepEqual(st.action, { kind: 'make', label: '계획서(안) 만들기', href: '/x/plan' })
  assert.equal(st.status, '2개 중 0개 만듦')
  assert.equal(st.done, false)
  ;[st] = S.buildSteps([sm('plan', 2, { made: true, issues: 2 }), sm('budget_table', 2, { running: true })])
  assert.equal(st.action.kind, 'fix')
  assert.equal(st.action.label, '이어서 고치기')
  assert.equal(st.status, '2개 중 1개 만듦 · 만드는 중 1개 · 확인할 곳 2곳')
  ;[st] = S.buildSteps([sm('plan', 2, { made: true }), sm('budget_table', 2, { running: true })])
  assert.equal(st.action.kind, 'wait')
  ;[st] = S.buildSteps([sm('plan', 2, { made: true }), sm('budget_table', 2, { made: true })])
  assert.equal(st.action.kind, 'download')
  assert.equal(st.action.label, '내려받기')
  assert.equal(st.done, true)
  assert.equal(S.currentStep([st]), null)
})

test('단계 카드: 공개 전 기능만 있으면 버튼 없음, 화면 없는 모듈은 큰 버튼으로 고르지 않는다', () => {
  const [a] = S.buildSteps([sm('roster', 3, { implemented: false })])
  assert.equal(a.action, null)
  assert.equal(a.status, '아직 공개 전인 기능입니다.')
  const [b] = S.buildSteps([sm('seating', 3, { doc: false, href: null }), sm('roster', 3, { doc: false })])
  assert.equal(b.action.label, 'roster 열기')
  assert.equal(b.status, '2개 중 0개 시작함')
  // 지금 할 단계 = 끝나지 않은 첫 단계
  const steps = S.buildSteps([sm('plan', 2, { made: true }), sm('roster', 3, { doc: false })])
  assert.equal(S.currentStep(steps), 2)
})

test('업무 배지는 상태+기한 하나, 나머지 성격은 펼친 칸 글자로', () => {
  assert.deepEqual(S.taskBadge({ status: '예정', overdue: true, is_today: false }), { tone: 'danger', text: '기한 지남' })
  assert.deepEqual(S.taskBadge({ status: '진행 중', overdue: true, is_today: false }), { tone: 'danger', text: '진행 중 · 기한 지남' })
  assert.deepEqual(S.taskBadge({ status: '예정', overdue: false, is_today: true }), { tone: 'today', text: '오늘까지' })
  assert.deepEqual(S.taskBadge({ status: '진행 중', overdue: false, is_today: false }), { tone: 'info', text: '진행 중' })
  assert.deepEqual(S.taskBadge({ status: '완료', overdue: true, is_today: true }), { tone: 'ok', text: '완료' })
  assert.deepEqual(S.taskBadge({ status: '건너뜀', overdue: false, is_today: false }), { tone: 'plain', text: '건너뜀' })
  // 만들기 전 지난 업무는 일정표 범례와 같은 이름(기한 지남으로 세지 않음)
  assert.deepEqual(S.taskBadge({ status: '예정', overdue: false, is_today: false, before_created: true }), { tone: 'plain', text: '만들기 전 지난 업무' })
  const tr = S.taskTraits({ human_only: true, module_name: '계획서(안)', custom: true, before_created: true, status: '예정' })
  assert.ok(tr.includes('사람이 처리하는 업무') && tr.includes('계획서(안)') && tr.includes('직접 추가한 업무') && tr.includes('기한이 지남'))
  assert.equal(S.taskTraits({ human_only: false, module_name: null, custom: false, before_created: true, status: '완료' }), '')
})

test('행사 화면: 업무 줄의 배지 7개를 하나로, 오늘 할 일·업무 표에 [하러 가기]', () => {
  const s = src('pages/EventPage.tsx')
  assert.ok(!s.includes('STATUS_TONE'))
  assert.ok(!s.includes('<Badge tone="plain">사람 처리</Badge>'))
  assert.ok(s.includes('taskBadge(t)'))
  assert.equal(s.match(/하러 가기\n/g)?.length, 2) // FocusRow·TaskRow
  assert.ok(s.includes('className="step-flow"') && s.includes('buildSteps(stepMods)'))
  // 기존 기능 유지: 한꺼번에 만들기·위험 구역·폴더 열기·타임라인
  for (const k of ['<GenerateAllPanel', '위험 구역', 'api.openFolder', '<ScheduleTimeline']) assert.ok(s.includes(k), k)
})

// 시험용 표 — 백엔드 등록부(registry.KIND_DEFAULT_MODULES)를 읽어 서버가 내려 주는 꼴로 만든다
const py = readFileSync(new URL('../../backend/app/modules/registry.py', import.meta.url), 'utf8')
const tuple = (body) => [...body.matchAll(/"([a-z_]+)"/g)].map((m) => m[1])
const TABLE = (() => {
  const base = py.match(/BASE_DEFAULT_MODULES: tuple\[str, \.\.\.\] = \(([^)]*)\)/)
  const block = py.match(/KIND_DEFAULT_MODULES: dict\[str, tuple\[str, \.\.\.\]\] = \{([\s\S]*?)\n\}/)
  const kinds = {}
  for (const m of block[1].matchAll(/"([^"]+)": \(([^)]*)\)/g)) kinds[m[1]] = tuple(m[2])
  return { base: tuple(base[1]), kinds }
})()

test('행사 종류별 기본 문서: 표는 백엔드 하나 — 프런트에는 표가 없고 서버에서 받는다', () => {
  assert.equal(L.KIND_DEFAULT_MODULES, undefined)
  assert.deepEqual(TABLE.base, [...L.BASE_DEFAULT_MODULES]) // 받기 전 안전한 기본은 서버 기본과 같다
  assert.ok(src('api.ts').includes("'/api/modules/kind-defaults'"))
  const page = src('pages/EventFormPage.tsx')
  assert.ok(page.includes('api\n      .getKindDefaults()') || page.includes('.getKindDefaults()'))
  assert.ok(page.includes('.catch(() => setKindTable(null))'))
  // 종류는 새 행사 '종류' 선택지 안에 있고, 특강이 있다
  const kindsTs = src('api.ts').match(/export const EVENT_KINDS = \[([^\]]*)\]/)[1]
  for (const k of Object.keys(TABLE.kinds)) assert.ok(kindsTs.includes(`'${k}'`), k)
  assert.ok(kindsTs.includes("'특강'"))
  assert.ok(TABLE.kinds['특강'])
  // 백엔드 저장 꼴(EventKind)과 선택지가 같다 — 옛 값도 그대로 있다
  const schema = readFileSync(new URL('../../backend/app/events/schema.py', import.meta.url), 'utf8')
  const lit = [...schema.match(/EventKind = Literal\[([^\]]*)\]/)[1].matchAll(/"([^"]+)"/g)].map((m) => m[1])
  const ts = [...kindsTs.matchAll(/'([^']+)'/g)].map((m) => m[1])
  assert.deepEqual(ts, lit)
  for (const old of ['세미나', '공유회', '경진대회', '설명회', '워크숍', '기타']) assert.ok(lit.includes(old), old)
})

const mod = (id, implemented = true, preview = false) => ({ id, implemented, preview })
const OPEN = ['schedule', 'plan', 'budget_table', 'coop_letter', 'venue', 'scenario', 'press'].map((id) => mod(id))
const ALL = [...OPEN, mod('roster', false), mod('poster', true, true), mod('report', false)]

test('종류별 기본 구성: 공개된 모듈만 미리 체크, 종류 없음·기타는 계획서·예산표·일정표', () => {
  assert.deepEqual(L.kindDefaultModules(null, ALL, TABLE), ['schedule', 'plan', 'budget_table'])
  assert.deepEqual(L.kindDefaultModules('기타', ALL, TABLE), ['schedule', 'plan', 'budget_table'])
  assert.deepEqual(L.kindDefaultModules('세미나', ALL, TABLE), ['schedule', 'plan', 'budget_table', 'venue', 'scenario', 'press'])
  assert.deepEqual(L.kindDefaultModules('경진대회', ALL, TABLE), ['schedule', 'plan', 'budget_table', 'venue', 'coop_letter', 'scenario', 'press'])
  assert.deepEqual(L.kindDefaultModules('특강', ALL, TABLE), ['schedule', 'plan', 'budget_table', 'venue', 'scenario'])
  // 미리 써 보기(poster)·공개 전(roster)은 체크하지 않는다
  assert.ok(!L.kindDefaultModules('세미나', ALL, TABLE).includes('poster'))
  // 모듈 목록을 못 읽으면 기본 구성 그대로(만든 직후 '고른 글 문서가 없습니다'가 뜨지 않게)
  assert.deepEqual(L.kindDefaultModules('세미나', [], TABLE), ['schedule', 'plan', 'budget_table'])
  // 표를 받기 전·못 받았으면 어떤 종류든 기본 구성(안전한 기본)
  assert.deepEqual(L.kindDefaultModules('세미나', ALL, null), ['schedule', 'plan', 'budget_table'])
  assert.deepEqual(L.kindDefaultModules('세미나', ALL), ['schedule', 'plan', 'budget_table'])
  assert.ok(L.hasKindKit('세미나', TABLE))
  assert.ok(!L.hasKindKit('세미나', null))
  assert.ok(!L.hasKindKit('기타', TABLE))
  // 기본 구성만으로도 [한꺼번에 만들기] 대상이 생긴다
  assert.deepEqual(L.genAllTargets(OPEN, L.kindDefaultModules(null, OPEN)), ['budget_table', 'plan'])
})

test('사용자가 직접 바꾼 체크는 미리 고른 구성을 바꿔도 그대로', () => {
  let c = { on: [], off: [] }
  c = L.toggleUserChoice('plan', false, c)
  c = L.toggleUserChoice('coop_letter', true, c)
  assert.deepEqual(c, { on: ['coop_letter'], off: ['plan'] })
  const seminar = L.kindDefaultModules('세미나', ALL, TABLE)
  assert.deepEqual(L.resolveModules(seminar, c.on, c.off), ['schedule', 'budget_table', 'venue', 'scenario', 'press', 'coop_letter'])
  const base = L.kindDefaultModules(null, ALL, TABLE)
  assert.deepEqual(L.resolveModules(base, c.on, c.off), ['schedule', 'budget_table', 'coop_letter'])
  // 다시 켜면 끈 목록에서 빠진다
  c = L.toggleUserChoice('plan', true, c)
  assert.deepEqual(c, { on: ['coop_letter', 'plan'], off: [] })
  assert.ok(L.sameModules(['a', 'b'], ['b', 'a']))
  assert.ok(!L.sameModules(['a'], ['a', 'b']))
})

test('가져온 자료의 문서 종류 → 체크할 문서(읽지 못한 자료·기타는 뺀다)', () => {
  const src = [
    { status: 'read', doc_guess: 'plan' },
    { status: 'partial', doc_guess: 'budget' },
    { status: 'failed', doc_guess: 'press' },
    { status: 'skipped', doc_guess: 'venue' },
    { status: 'read', doc_guess: 'other' },
    { status: 'read', doc_guess: null },
    { status: 'read', doc_guess: 'plan' },
  ]
  assert.deepEqual(L.guessedModules(src), ['plan', 'budget_table'])
})

test('새 행사 화면: 종류를 고르면 미리 체크, 가져오기 채우기에서 문서 종류 반영', () => {
  const s = src('pages/EventFormPage.tsx')
  assert.ok(s.includes('setKindChosen(true)'))
  assert.ok(s.includes('kindDefaultModules(kindChosen ? draft.kind : null, modules, kindTable)'))
  assert.ok(s.includes('guessedModules(result.sources)'))
  assert.ok(s.includes('toggleUserChoice(m.id, on, c)'))
  // 체크 상자가 draft.modules를 직접 덮지 않는다(사용자 선택은 choice로)
  assert.ok(!s.includes('set({ modules: e.target.checked'))
})

test('새 행사 종류: 고르기 전에는 고르지 않음을 보이고, 종류 단추로도 고를 수 있다', () => {
  const f = src('pages/EventFormPage.tsx')
  // '세미나'가 미리 보이면 다시 골라도 바뀜이 없어 세미나 구성이 적용되지 않던 문제
  assert.match(f, /value=\{kindUnset \? '' : draft\.kind\}/)
  assert.match(f, /<option value="">고르지 않음<\/option>/)
  assert.match(f, /className="kind-chips/)
  assert.match(f, /onClick=\{\(\) => pickKind\(k\)\}/)
  // 체크 표시는 사용자 선택을 적는 것과 같이 바로 바뀐다
  assert.match(f, /set\(\{ modules: on \?/)
})


test('STEP 1 카드: [문서 한꺼번에 만들기]의 머리와 버튼이 같은 말을 두 번 하지 않는다', () => {
  const page = src('pages/EventPage.tsx')
  assert.ok(page.includes('<h3 id="gen-all-h">문서 한꺼번에 만들기</h3>'))
  assert.ok(!page.includes('<h3 id="gen-all-h">{label}</h3>'))
  // 버튼만 '고른 문서 N개 만들기'를 쓴다
  assert.equal((page.match(/\{busy \? '보내는 중…' : running \? '만드는 중…' : label\}/g) ?? []).length, 1)
})

test('모듈 설명(화면에 보이는 등록부 문구)에 개발자 말이 없다', () => {
  const py = readFileSync(new URL('../../backend/app/modules/registry.py', import.meta.url), 'utf8')
  const descs = [...py.matchAll(/description=((?:"[^"]*"\s*)+)/g)].map((m) => m[1])
  assert.ok(descs.length > 20)
  for (const d of descs) {
    for (const w of ['코드가', 'HTML', 'Apps Script', 'GitHub', '이슈', '엔진', 'CSV', 'XLSX']) assert.ok(!d.includes(w), `${w}: ${d}`)
  }
})
