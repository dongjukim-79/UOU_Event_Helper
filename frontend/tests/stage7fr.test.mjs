// 7단계 화면 갈래 A(기능 요청 탭·요청함) 순수 계산 시험(node:test). 프런트에 시험 도구가 없어 node의 타입 지우기로 .ts를 바로 읽는다.
// 실행: node --experimental-strip-types --test frontend/tests/stage7fr.test.mjs (backend pytest가 대신 부른다)
// 표본은 모두 지어낸 값이다.
import assert from 'node:assert/strict'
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
  masked_counts: {}, status: '접수', reply: '', reply_pushed: false, issue_no: null, blocks_release: false, text: '원문',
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

test('가림 횟수 한 줄', () => {
  assert.equal(L.maskedText({ 전화: 1, 이름: 0, 메일: 2 }), '전화 1 · 메일 2')
  assert.equal(L.maskedText({}), '')
})
