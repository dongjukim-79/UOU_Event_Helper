// 7단계 화면 갈래 A(기능 요청 탭·요청함) 순수 계산 시험(node:test). 프런트에 시험 도구가 없어 node의 타입 지우기로 .ts를 바로 읽는다.
// 실행: node --experimental-strip-types --test frontend/tests/stage7fr.test.mjs (backend pytest가 대신 부른다)
// 표본은 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as L from '../src/pages/stage7/frScreenLogic.ts'

const hit = (level, over = {}) => ({ kind: '학번꼴', level, start: 0, end: 1, excerpt: '', field: 'text', replace_with: null, ...over })
const check = (over = {}) => ({
  ok: true, blocked: false, needs_confirm: false, hits: [], text: '글', length: 1, context: null, notice: '', consent_state: '', ...over,
})
const item = (id, over = {}) => ({
  fr_id: id, at: `2026-11-${id}T01:00:00+00:00`, label: 'c01', source: 'webapp', file_label: null, kind_user: 'feature',
  ai_kind: 'feature', kind_mismatch: false, module_hint: null, ai_module: 'roster', summary: '요약', summary_state: 'ok',
  difficulty: 'S', injection: false, personal_info: false, needs_clarification: false, clarification_question: '', scope_note: '',
  status: '접수', reply: '', reply_pushed: false, issue_no: null, blocks_release: false, text: '원문',
  text_expired: false, app_version: null, route: null, last_error_code: null, ...over,
})

test('초안 넘기기: state 키로만, 빈 글·다른 꼴은 무시', () => {
  assert.deepEqual(L.requestDraftState('명단 열 순서'), { frDraft: '명단 열 순서' })
  assert.equal(L.draftFromState(L.requestDraftState('명단 열 순서')), '명단 열 순서')
  assert.equal(L.draftFromState({ frDraft: '   ' }), null)
  assert.equal(L.draftFromState({ frDraft: 3 }), null)
  assert.equal(L.draftFromState(null), null)
  assert.equal(L.draftFromState('frDraft'), null)
})

test('경로 틀에서 모듈 짐작: 목록에 있는 id만', () => {
  const ids = new Set(['plan', 'roster', 'nameplate'])
  assert.equal(L.moduleFromRoute('/events/:id/docs/plan', ids), 'plan')
  assert.equal(L.moduleFromRoute('/events/:id/roster', ids), 'roster')
  assert.equal(L.moduleFromRoute('/events/:id/print/nameplate', ids), 'nameplate')
  assert.equal(L.moduleFromRoute('/events/:id/docs/unknown', ids), null)
  assert.equal(L.moduleFromRoute('/settings', ids), null)
  assert.equal(L.moduleFromRoute(null, ids), null)
})

test('보내기 조건: 지금 글의 미리보기·막힘 없음·경고는 확인 뒤', () => {
  assert.equal(L.canSend(null, true, false), false)
  assert.equal(L.canSend(check(), false, false), false) // 글을 고친 뒤 낡은 미리보기
  assert.equal(L.canSend(check(), true, false), true)
  assert.equal(L.canSend(check({ blocked: true, hits: [hit('block')] }), true, true), false)
  assert.equal(L.canSend(check({ needs_confirm: true, hits: [hit('warn')] }), true, false), false)
  assert.equal(L.canSend(check({ needs_confirm: true, hits: [hit('warn')] }), true, true), true)
  // 경고가 섞인 막힘은 확인해도 못 보냄
  assert.equal(L.canSend(check({ blocked: true, hits: [hit('warn'), hit('block')] }), true, true), false)
})

test('보낸 요청은 새것이 위, 상태 색', () => {
  const s = (fr_id, at) => ({ fr_id, at, text: '', kind_user: 'bug', status: '접수', reply: '', updated_at: null })
  assert.deepEqual(L.sentNewestFirst([s('a', '2026-11-01'), s('b', '2026-11-03'), s('c', '2026-11-02')]).map((x) => x.fr_id), ['b', 'c', 'a'])
  assert.equal(L.statusTone('채택'), 'ok')
  assert.equal(L.statusTone('범위 밖'), 'warn')
  assert.equal(L.statusTone('검토 중'), 'info')
  assert.equal(L.statusTone('접수'), 'plain')
})

test('요청 표 거르기·주의 표시·보내지 못한 수', () => {
  const list = [
    item('03', { injection: true }),
    item('01', { status: '답변', reply: '답', reply_pushed: true }),
    item('02', { summary_state: 'summary_failed', status: '보류' }),
    item('04', { source: 'file', status: '답변', reply: '메일로' }),
    item('05', { kind_mismatch: true, status: '채택' }),
  ]
  assert.deepEqual(L.filterItems(list, 'all').map((i) => i.fr_id), ['01', '02', '03', '04', '05'])
  assert.deepEqual(L.filterItems(list, 'open').map((i) => i.fr_id), ['02', '03', '05'])
  assert.deepEqual(L.filterItems(list, 'flag').map((i) => i.fr_id), ['02', '03', '05'])
  // 03(접수·답 없음)은 보낼 것이 없고, 04는 파일이라 메일로 — 02·05만
  assert.equal(L.unpushedCount(list), 2)
  assert.equal(L.adoptable('채택') && L.adoptable('반영됨'), true)
  assert.equal(L.adoptable('보류'), false)
})

test('이슈 번호 칸', () => {
  assert.deepEqual(L.parseIssueNo(''), { num: null, bad: false })
  assert.deepEqual(L.parseIssueNo(' 12 '), { num: 12, bad: false })
  assert.equal(L.parseIssueNo('0').bad, true)
  assert.equal(L.parseIssueNo('-3').bad, true)
  assert.equal(L.parseIssueNo('1.5').bad, true)
  assert.equal(L.parseIssueNo('#4').bad, true)
})

test('요청 저장 본문: 바뀐 칸만, 상태·답은 함께, 이슈 번호 지우기', () => {
  const i = item('01', { status: '검토 중', reply: '', issue_no: 7 })
  const e = L.itemEditOf(i)
  assert.deepEqual(L.itemPatchOf(i, e), {})
  assert.deepEqual(L.itemPatchOf(i, { ...e, reply: '다음 판에 넣습니다' }), { status: '검토 중', reply: '다음 판에 넣습니다' })
  assert.deepEqual(L.itemPatchOf(i, { ...e, status: '채택' }), { status: '채택', reply: '' })
  assert.deepEqual(L.itemPatchOf(i, { ...e, issueNo: '' }), { clear_issue_no: true })
  assert.deepEqual(L.itemPatchOf(i, { ...e, issueNo: '9' }), { issue_no: 9 })
  assert.equal(L.itemPatchOf(i, { ...e, issueNo: 'x' }), null)
  assert.deepEqual(L.itemPatchOf(i, { ...e, blocksRelease: true }), { blocks_release: true })
  // 요약 칸: AI 요약이면 빈 칸에서 시작, 고친 요약이면 그 글 — 비우면 AI 요약으로 되돌림('')
  assert.equal(e.summary, '')
  assert.deepEqual(L.itemPatchOf(i, { ...e, summary: '열 순서 바꾸기' }), { summary_edit: '열 순서 바꾸기' })
  const ed = item('02', { summary_state: 'edited', summary: '고친 요약' })
  assert.equal(L.itemEditOf(ed).summary, '고친 요약')
  assert.deepEqual(L.itemPatchOf(ed, { ...L.itemEditOf(ed), summary: '' }), { summary_edit: '' })
})

// ---- 1.8 [AI로 정리]·판별 추천 ----

test('요청서: 글 칸이 모두 비면 빈 것 — 보낼 때는 null(원문만)', () => {
  assert.equal(L.isOrganizedEmpty(null), true)
  assert.equal(L.isOrganizedEmpty({ ...L.EMPTY_ORGANIZED, kind_guess: 'bug' }), true)
  assert.equal(L.isOrganizedEmpty({ ...L.EMPTY_ORGANIZED, wish: '  앞으로 옮기기 ' }), false)
  assert.equal(L.organizedForSend({ ...L.EMPTY_ORGANIZED, title: '   ' }), null)
  const o = { ...L.EMPTY_ORGANIZED, title: '명단 열 순서' }
  assert.equal(L.organizedForSend(o), o)
  // 칸 순서·이름은 서버 봉투(organize.FIELDS)와 같다
  assert.deepEqual(L.ORGANIZED_FIELDS.map((f) => f.label), ['제목', '무엇이 불편한가', '바라는 것', '재현 순서', '관련 화면'])
})

test('판별 추천: 쉬운 이름·색·상태 넣기(추천일 뿐 저장은 관리자)', () => {
  assert.deepEqual(Object.keys(L.VERDICT_LABELS), ['fix', 'review', 'hold', 'out_of_scope', 'duplicate'])
  for (const label of Object.values(L.VERDICT_LABELS)) assert.doesNotMatch(label, /[A-Za-z]/)
  assert.equal(L.statusForVerdict('fix'), '채택')
  assert.equal(L.statusForVerdict('review'), '검토 중')
  assert.equal(L.statusForVerdict('hold'), '보류')
  assert.equal(L.statusForVerdict('out_of_scope'), '범위 밖')
  assert.equal(L.statusForVerdict('duplicate'), '중복')
  assert.equal(L.statusForVerdict(null), null)
  assert.equal(L.statusForVerdict('adopt'), null)
  assert.equal(L.verdictTone('fix'), 'ok')
  assert.equal(L.verdictTone('duplicate'), 'warn')
  assert.equal(L.verdictTone(undefined), 'plain')
})


test('쓰던 화면: 경로 틀 대신 쉬운 화면 이름', () => {
  const nameOf = (id) => ({ plan: '계획서(안)', poster: '포스터' })[id] ?? null
  assert.equal(L.screenLabel('/events/:id/docs/plan', nameOf), '계획서(안) 문서')
  assert.equal(L.screenLabel('/events/:id/promo/poster', nameOf), '포스터 홍보')
  assert.equal(L.screenLabel('/events/:id/docs/zzz', nameOf), '문서 화면')
  assert.equal(L.screenLabel('/events/:id', nameOf), '행사 화면')
  assert.equal(L.screenLabel('/settings/'), '설정')
  assert.equal(L.screenLabel('/events/:id/roster'), '명단')
  assert.equal(L.screenLabel('/bundles/:bid'), '양식 묶음')
  assert.equal(L.screenLabel('/weird/path'), '그 밖의 화면')
  assert.equal(L.screenLabel(null), '—')
  for (const r of ['/', '/events/:id/retro', '/requests']) assert.ok(!/[/:a-z]/.test(L.screenLabel(r)), r)
})

test('기능 요청·요청함 화면에 개발자 말이 없다', () => {
  const read = (f) => readFileSync(new URL(`../src/pages/stage7/${f}`, import.meta.url), 'utf8')
  const req = read('RequestsPage.tsx')
  for (const w of ['앱 판', '<dt>OS</dt>', '화면 경로 틀', '행사 이름·id', '<dt>모듈</dt>', '최근 오류 코드']) assert.ok(!req.includes(w), w)
  assert.ok(req.includes('screenLabel(check.context.route, nameOfModule)'))
  const setup = read('InboxSetup.tsx')
  assert.ok(!setup.includes('고지로 운영') && !setup.includes('확인 전이라'))
  const rep = read('InboxReport.tsx')
  for (const w of ['<dt>앱 판</dt>', '<th>모듈</th>', '코드 표', 'AI 공급자', '>주입 표시<', '공급자 ${']) assert.ok(!rep.includes(w), w)
  assert.ok(!read('InboxPage.tsx').includes('코드 표만'))
})
