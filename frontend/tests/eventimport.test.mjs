// 새 행사 '자료에서 가져오기'의 순수 계산 시험(node:test). 표본 행사·이름·경로는 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/event/importLogic.ts'
import { EMPTY } from '../src/pages/event/draftTypes.ts'

const v = (field, value, over = {}) => ({ field, value, source_id: 's1', evidence: '', confidence: 'high', method: 'ai', ...over })
const prow = (title, over = {}) => ({
  start: '14:00', end: '14:10', title, owner: '', section: '', note: '', affiliation: '', topic: '',
  source_id: 's1', evidence: '', confidence: 'medium', method: 'ai', ...over,
})
const brow = (name, unit_price, quantity, over = {}) => ({
  category: '', name, unit_price, quantity, unit: '명', basis: '', note: '', source_id: 's2', evidence: '',
  confidence: 'medium', method: 'rule', source_amount: null, warnings: [], ...over,
})
const src = (id, name, over = {}) => ({
  id, path: name, name, kind: 'hwpx', status: 'read', reason: '', chars: 100, truncated: false, sent_to_ai: true,
  images_sent: 0, doc_guess: 'plan', reusable: true, ...over,
})
const result = (over = {}) => ({
  import_id: 'imp_0123456789abcdef', mode: 'documents', values: [], program: [], budget_source: null, budget: [],
  budget_check: null, decisions: [], sources: [src('s1', '계획서.hwpx'), src('s2', '예산안.xlsx', { kind: 'xlsx', doc_guess: 'budget' })],
  prior: null, ai_used: true, ai_error: null, provider_id: null, model: null, warnings: [], ...over,
})
const draft = (over = {}) => ({ ...EMPTY, ...over })

test('체크 기본값: 빈 칸 켬, 다른 값 끔, 확실도 낮음 끔, 기본값(세미나·강의실·14:00)은 빈 칸으로 본다', () => {
  const r = result({
    values: [
      v('title', '2027 가상 공유회'),
      v('organizer.department', '가상연구처'),
      v('purpose', '성과 공유', { confidence: 'low' }),
      v('kind', '공유회'),
      v('venue.kind', '회의실'),
      v('start_time', '13:30'),
      v('venue.name', '가상관 101호'),
    ],
  })
  const c = L.defaultChecks(r, draft({ department: '가상지원팀', venueName: '가상관 101호' }))
  assert.equal(c.fields.title, true)
  assert.equal(c.fields['organizer.department'], false)
  assert.equal(c.fields.purpose, false)
  assert.equal(c.fields.kind, true)
  assert.equal(c.fields['venue.kind'], true)
  assert.equal(c.fields.start_time, true)
  assert.equal(c.fields['venue.name'], true) // 같은 값이면 켜도 지울 것이 없다
  // 시작이 14:00이 아니면 다른 값이다
  assert.equal(L.defaultChecks(r, draft({ startTime: '10:00' })).fields.start_time, false)
  assert.equal(L.defaultChecks(r, draft({ kind: '워크숍' })).fields.kind, false)
})

test('고르는 칸은 목록 안 값만 남긴다', () => {
  const r = result({ values: [v('kind', '포럼'), v('venue.kind', '회의실'), v('title', '이름')] })
  const k = L.keepKnownChoices(r, ['세미나', '공유회'], ['강의실', '회의실'])
  assert.deepEqual(k.values.map((x) => x.field), ['venue.kind', 'title'])
  const same = result({ values: [v('kind', '공유회')] })
  assert.equal(L.keepKnownChoices(same, ['공유회'], []), same)
})

test('덮어쓰기 판정과 지금 값 글자', () => {
  const d = draft({ department: '가상지원팀', coHosts: '가상학회' })
  assert.equal(L.willOverwrite(d, v('organizer.department', '가상연구처')), true)
  assert.equal(L.willOverwrite(d, v('organizer.department', '가상지원팀')), false)
  assert.equal(L.willOverwrite(d, v('title', '새 이름')), false)
  assert.equal(L.willOverwrite(d, v('kind', '공유회')), false) // 기본값 '세미나'
  assert.equal(L.willOverwrite(d, v('modules', ['plan'])), false)
  assert.equal(L.willOverwrite(d, v('notes', '메모')), false)
  assert.equal(L.currentText(d, 'organizer.co_hosts'), '가상학회')
  assert.equal(L.currentText(draft({ external: true }), 'audience.external'), '예')
})

test('표·참고 자료·지난 행사 체크 기본값', () => {
  const r = result({
    program: [prow('개회')],
    budget: [brow('다과', 5000, 40)],
    budget_source: { value: '가상 사업비', source_id: 's2', evidence: '', confidence: 'high', method: 'rule' },
    sources: [src('s1', '계획서.hwpx'), src('s5', '포스터.jpg', { kind: 'image', reusable: false }), src('s6', '설명.txt', { status: 'failed', reusable: false })],
    prior: { title: 't', old_date_text: '', schedule_memos: [{ task_key: 'k', task_label: 'l', memo: 'm', offset_days: -3 }], inputs_modules: ['plan'], dropped_count: 0, bundle_note: '' },
  })
  const empty = L.defaultChecks(r, draft())
  assert.deepEqual(empty.program, [true])
  assert.deepEqual(empty.budget, [true])
  assert.equal(empty.programMode, 'replace')
  assert.equal(empty.budgetSource, true)
  assert.deepEqual(empty.references, { s1: true, s5: false, s6: false })
  assert.equal(empty.scheduleMemos, true)
  assert.equal(empty.scheduleOffsets, false) // 업무 날짜 간격은 기본 끔
  assert.equal(empty.inputsModules, true)
  const filled = L.defaultChecks(r, draft({ program: [{ ...EMPTY_ROW() }], budgetSource: '다른 사업비', notes: '기존 메모' }))
  assert.equal(filled.programMode, 'append')
  assert.equal(filled.budgetSource, false)
  assert.equal(filled.notesMode, 'append')
})

function EMPTY_ROW() {
  return { start: '10:00', end: '', title: '기존', owner: '', section: '', note: '', affiliation: '', topic: '', base: {} }
}

test('[채우기]: 대응표대로 넣고, 종료 날짜가 시작과 같으면 비우고, 공동 주최를 잇고, 문서는 합집합', () => {
  const r = result({
    values: [
      v('title', '2027 가상 공유회'),
      v('date', '2027-03-18'),
      v('end_date', '2027-03-18'),
      v('start_time', '13:30'),
      v('audience.capacity', 40),
      v('audience.external', true),
      v('organizer.co_hosts', ['가상학회', ' 가상센터 ']),
      v('modules', ['schedule', 'plan']),
      v('venue.map_url', 'https://example.invalid/map'),
      v('purpose', '안 넣음', { confidence: 'low' }),
    ],
  })
  const d0 = draft()
  const c = L.defaultChecks(r, d0)
  const out = L.applyImport(d0, r, c)
  const d = out.draft
  assert.equal(d.title, '2027 가상 공유회')
  assert.equal(d.date, '2027-03-18')
  assert.equal(d.endDate, '')
  assert.equal(d.startTime, '13:30')
  assert.equal(d.capacity, '40')
  assert.equal(d.external, true)
  assert.equal(d.coHosts, '가상학회, 가상센터')
  assert.deepEqual(d.modules, ['schedule', 'plan'])
  assert.equal(d.mapUrl, 'https://example.invalid/map')
  assert.equal(d.purpose, '') // 체크 안 됨
  assert.equal(d0.title, '') // 원래 Draft는 그대로(순수)
  assert.equal(out.filled, 9)
  // '가져옴' 표시: 출처 이름, 고치면 사라짐
  const m = L.markFor(out.marks, d, 'f-title')
  assert.equal(m?.source, '계획서.hwpx')
  assert.equal(L.markFor(out.marks, { ...d, title: '고친 이름' }, 'f-title'), null)
  assert.ok(L.markFor(out.marks, d, 'f-enddate')) // 비운 값 그대로면 표시
  assert.equal(L.markFor(out.marks, d, 'f-purpose'), null)
})

test('[채우기]: 메모는 덧붙이기와 바꾸기를 고를 수 있다', () => {
  const r = result({ values: [v('notes', '주차 안내 필요')] })
  const d0 = draft({ notes: '기존 메모\n' })
  const c = L.defaultChecks(r, d0)
  assert.equal(L.applyImport(d0, r, c).draft.notes, '기존 메모\n주차 안내 필요')
  assert.equal(L.applyImport(d0, r, { ...c, notesMode: 'replace' }).draft.notes, '주차 안내 필요')
})

test('[채우기]: 프로그램·예산 붙이기와 바꾸기, 행 체크, 재원', () => {
  const r = result({
    program: [prow('개회'), prow('발표', { start: '14:10', end: '15:00' })],
    budget: [brow('다과', 5000, 40), brow('현수막', 80000, 1, { unit: '개' })],
    budget_source: { value: '가상 사업비', source_id: 's2', evidence: '', confidence: 'high', method: 'rule' },
  })
  const d0 = draft({ program: [EMPTY_ROW()] })
  const c = L.defaultChecks(r, d0)
  const appended = L.applyImport(d0, r, c).draft
  assert.deepEqual(appended.program.map((x) => x.title), ['기존', '개회', '발표'])
  assert.deepEqual(appended.program[1].base, {})
  assert.deepEqual(appended.budget.map((x) => [x.name, x.unit_price, x.quantity]), [['다과', '5000', '40'], ['현수막', '80000', '1']])
  assert.equal(appended.budgetSource, '가상 사업비')
  const replaced = L.applyImport(d0, r, { ...c, programMode: 'replace', program: [false, true], budget: [true, false] }).draft
  assert.deepEqual(replaced.program.map((x) => x.title), ['발표'])
  assert.deepEqual(replaced.budget.map((x) => x.name), ['다과'])
  const out = L.applyImport(d0, r, c)
  assert.equal(L.markFor(out.marks, out.draft, L.BUDGET_TARGET)?.source, '예산안.xlsx')
  // 채운 뒤 [다시 보기]: 이미 든 행은 꺼져 있어 두 번 붙지 않는다
  const again = L.defaultChecks(r, out.draft)
  assert.deepEqual(again.program, [false, false])
  assert.deepEqual(again.budget, [false, false])
})

test('첫 초점 칸: 지난 행사면 언제나 날짜, 아니면 정해야 할 것 첫 칸', () => {
  const dec = (key, reason = 'missing') => ({ key, label: '', reason, message: '', hint: '' })
  assert.equal(L.firstDecisionTarget({ mode: 'prior_event', decisions: [dec('audience.capacity')] }), 'f-date')
  assert.equal(L.firstDecisionTarget({ mode: 'documents', decisions: [dec('other'), dec('audience.capacity')] }), 'f-cap')
  assert.equal(L.firstDecisionTarget({ mode: 'documents', decisions: [dec('budget', 'conflict')] }), 'f-budget')
  assert.equal(L.firstDecisionTarget({ mode: 'documents', decisions: [] }), null)
  assert.equal(L.fieldIdOf('audience.external'), 'f-external')
  assert.equal(L.fieldIdOf('program'), 'f-program')
})

test('남은 정해야 할 것: 빈 칸 알림은 채우면 사라지고 다름 알림은 남는다', () => {
  const dec = (key, reason) => ({ key, label: '', reason, message: '', hint: '' })
  const list = [dec('date', 'old_date'), dec('audience.capacity', 'missing'), dec('budget', 'conflict')]
  assert.equal(L.openDecisions(list, draft()).length, 3)
  assert.deepEqual(L.openDecisions(list, draft({ date: '2027-03-18', capacity: '40' })).map((x) => x.key), ['budget'])
})

test('남길 것 본문: 참고 자료(reusable만)·지난 행사 메모·문서별 입력, 없으면 null', () => {
  const r = result({
    sources: [src('s1', '계획서.hwpx'), src('s2', '포스터.jpg', { kind: 'image', reusable: false })],
  })
  const c = L.defaultChecks(r, draft())
  assert.deepEqual(L.importApplyBody(r, { ...c, references: { s1: true, s2: true } }), {
    import_id: 'imp_0123456789abcdef', source_ids: ['s1'], schedule_memos: false, schedule_offsets: false, inputs_modules: [],
  })
  assert.equal(L.importApplyBody(r, { ...c, references: {} }), null)
  const rp = result({
    mode: 'prior_event', sources: [],
    prior: { title: 't', old_date_text: '', schedule_memos: [{ task_key: 'k', task_label: 'l', memo: 'm', offset_days: 2 }], inputs_modules: ['plan', 'notice'], dropped_count: 3, bundle_note: '' },
  })
  const cp = L.defaultChecks(rp, draft())
  assert.deepEqual(L.importApplyBody(rp, { ...cp, scheduleOffsets: true }), {
    import_id: 'imp_0123456789abcdef', source_ids: [], schedule_memos: true, schedule_offsets: true, inputs_modules: ['plan', 'notice'],
  })
  // 메모를 끄면 날짜 간격도 같이 꺼진다
  assert.equal(L.importApplyBody(rp, { ...cp, scheduleMemos: false, scheduleOffsets: true }).schedule_offsets, false)
  assert.deepEqual(L.sourceCounts([src('a', 'a'), src('b', 'b', { status: 'partial' }), src('c', 'c', { status: 'skipped' })]), { read: 2, failed: 1 })
})

test('고른 파일 거르기: 개인 자료 폴더·숨김·큰 파일·형식 밖을 빼고 이유를 단다', () => {
  const MB = 1024 * 1024
  const items = [
    { path: '2026 공유회/event.json', size: 1000 },
    { path: '2026 공유회/schedule.json', size: 1000 },
    { path: '2026 공유회/meta.json', size: 100 },
    { path: '2026 공유회/private/roster/roster.json', size: 100 },
    { path: '2026 공유회/receipts/r1.jpg', size: 100 },
    { path: '2026 공유회/exports/plan.hwpx', size: 100 },
    { path: '2026 공유회/outputs/plan/inputs.json', size: 100 },
    { path: '2026 공유회/outputs/plan/document.md', size: 100 },
    { path: '2026 공유회/outputs/plan/계획서.hwpx', size: 100 },
    { path: '2026 공유회/generations/g1.md', size: 100 },
    { path: '자료/계획서.hwpx', size: 100 },
    { path: '자료/.DS_Store', size: 10 },
    { path: '자료/~$계획서.docx', size: 10 },
    { path: '자료/log/a.txt', size: 10 },
    { path: '자료/지운 행사/x.hwpx', size: 10 },
    { path: '자료/큰 파일.pdf', size: 31 * MB },
    { path: '자료/묶음.zip', size: 40 * MB },
    { path: '자료/실행.exe', size: 10 },
    { path: '자료/설정.json', size: 10 },
    { path: '예산안.xlsx', size: 100 },
  ]
  const r = L.prefilterPaths(items)
  assert.deepEqual(r.keep.map((x) => x.path), [
    '2026 공유회/event.json',
    '2026 공유회/schedule.json',
    '2026 공유회/outputs/plan/inputs.json',
    '2026 공유회/outputs/plan/document.md',
    '자료/계획서.hwpx',
    '자료/묶음.zip',
    '예산안.xlsx',
  ])
  const why = Object.fromEntries(r.dropped.map((d) => [d.item.path, d.reason]))
  assert.equal(why['2026 공유회/private/roster/roster.json'], L.DROP_REASON.private)
  assert.equal(why['2026 공유회/receipts/r1.jpg'], L.DROP_REASON.private)
  assert.equal(why['2026 공유회/exports/plan.hwpx'], L.DROP_REASON.private)
  assert.equal(why['2026 공유회/generations/g1.md'], L.DROP_REASON.private)
  assert.equal(why['자료/log/a.txt'], L.DROP_REASON.private)
  assert.equal(why['자료/지운 행사/x.hwpx'], L.DROP_REASON.private)
  assert.equal(why['2026 공유회/meta.json'], L.DROP_REASON.prior)
  assert.equal(why['2026 공유회/outputs/plan/계획서.hwpx'], L.DROP_REASON.prior)
  assert.equal(why['자료/.DS_Store'], L.DROP_REASON.hidden)
  assert.equal(why['자료/~$계획서.docx'], L.DROP_REASON.hidden)
  assert.equal(why['자료/큰 파일.pdf'], L.DROP_REASON.big)
  assert.equal(why['자료/실행.exe'], L.DROP_REASON.format)
  assert.equal(why['자료/설정.json'], L.DROP_REASON.format)
  assert.equal(r.tooMany, false)
  // 200개를 넘으면 잡는다
  const many = Array.from({ length: 201 }, (_, i) => ({ path: `자료/f${i}.txt`, size: 1 }))
  assert.equal(L.prefilterPaths(many).tooMany, true)
  assert.equal(L.prefilterPaths(many.slice(0, 200)).tooMany, false)
  // 윈도우 구분자·앞 '/'도 같게 본다
  assert.equal(L.prefilterPaths([{ path: '\\자료\\private\\a.txt', size: 1 }]).dropped[0].reason, L.DROP_REASON.private)
})

test('고른 것 목록 묶기·빼기·같은 경로 바꾸기·그림 안내', () => {
  const paths = ['2026 공유회/event.json', '2026 공유회/outputs/plan/inputs.json', '예산안.xlsx', '포스터.jpg']
  assert.deepEqual(L.groupPicked(paths), [
    { name: '2026 공유회', folder: true, count: 2 },
    { name: '예산안.xlsx', folder: false, count: 1 },
    { name: '포스터.jpg', folder: false, count: 1 },
  ])
  const items = paths.map((p) => ({ path: p, size: 1 }))
  assert.deepEqual(L.removeGroup(items, { name: '2026 공유회', folder: true }).map((x) => x.path), ['예산안.xlsx', '포스터.jpg'])
  assert.deepEqual(L.mergePicked([{ path: 'a.txt', size: 1 }], [{ path: 'a.txt', size: 2 }, { path: 'b.txt', size: 1 }]), [
    { path: 'a.txt', size: 2 },
    { path: 'b.txt', size: 1 },
  ])
  assert.equal(L.usesImages(paths), true)
  assert.equal(L.usesImages(['계획서.hwpx']), false)
  assert.equal(L.usesImages(['스캔.PDF']), true)
  assert.equal(L.jpgName('사진.HEIC'), '사진.jpg')
  assert.equal(L.jpgName('그림'), '그림.jpg')
})

// 가짜 파일 시스템 항목(webkitGetAsEntry 모양)
function fileEntry(fullPath) {
  const name = fullPath.split('/').pop()
  return { isFile: true, isDirectory: false, name, fullPath, file: (ok) => ok({ name }) }
}
function dirEntry(fullPath, children, batch = 100) {
  const name = fullPath.split('/').pop()
  return {
    isFile: false,
    isDirectory: true,
    name,
    fullPath,
    createReader() {
      let i = 0
      return {
        readEntries(ok) {
          const part = children.slice(i, i + batch)
          i += batch
          setTimeout(() => ok(part), 0)
        },
      }
    },
  }
}

test('끌어다 놓은 폴더: readEntries를 빈 배열까지 되풀이해 300개를 다 모은다', async () => {
  const kids = Array.from({ length: 300 }, (_, i) => fileEntry(`/자료/f${i}.txt`))
  const got = await L.readAllEntries([dirEntry('/자료', kids)])
  assert.equal(got.length, 300)
  assert.equal(got[0].path, '자료/f0.txt')
  assert.equal(got[299].path, '자료/f299.txt')
})

test('끌어다 놓은 폴더 안 폴더, 앞 / 떼기, 읽기 실패 건너뛰기, 개수 상한', async () => {
  const inner = dirEntry('/2026 공유회/outputs/plan', [fileEntry('/2026 공유회/outputs/plan/inputs.json')])
  const outputs = dirEntry('/2026 공유회/outputs', [inner])
  const bad = { isFile: true, isDirectory: false, name: 'x', fullPath: '/2026 공유회/x', file: (_ok, fail) => fail(new Error('no')) }
  const root = dirEntry('/2026 공유회', [fileEntry('/2026 공유회/event.json'), outputs, bad])
  const got = await L.readAllEntries([root, fileEntry('/예산안.xlsx')])
  assert.deepEqual(got.map((x) => x.path), ['2026 공유회/event.json', '2026 공유회/outputs/plan/inputs.json', '예산안.xlsx'])
  assert.equal(got[2].file.name, '예산안.xlsx')
  const capped = await L.readAllEntries([dirEntry('/a', Array.from({ length: 50 }, (_, i) => fileEntry(`/a/${i}.txt`)))], 10)
  assert.equal(capped.length, 10)
})
