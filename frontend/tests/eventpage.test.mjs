// 행사 소개 페이지 화면의 순수 계산 시험(node:test). 프런트에 시험 도구가 없어 node의 타입 지우기로 .ts를 바로 읽는다.
// 실행: node --experimental-strip-types --test frontend/tests/eventpage.test.mjs
// 표본은 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/stage5/eventPageLogic.ts'

const inputs = (over = {}) => ({
  headline: '',
  fee: '무료',
  apply_url: '',
  event_status: '정상',
  status_note: '',
  intro: '',
  intro_draft: '',
  intro_confirmed_at: null,
  intro_source_hash: '',
  show_speaker_names: false,
  speaker_consent_at: null,
  directions: { address: '', map_url: '', parking: '', transit: '', arrive_by: '', bring: '', links: [], etc: '' },
  directions_imported_sha: '',
  notices: [],
  visible_until: null,
  export_base_url: '',
  export_marker: '',
  export_verified_at: null,
  qr_target: 'webapp',
  noindex: true,
  ...over,
})

test('입력 오류: 앞에 탭 이름을 붙이고, 누르면 갈 탭과 칸 id를 준다', () => {
  const errs = L.eventFormErrors(
    inputs({
      apply_url: 'http://x',
      directions: { ...inputs().directions, links: [{ name: '배치도', url: '' }] },
      export_base_url: 'ftp://x',
      event_status: '연기',
    }),
    's5e',
  )
  assert.deepEqual(
    errs.map((e) => [e.place, e.field]),
    [
      ['basics', 's5e-apply'],
      ['directions', 's5e-link-0-url'],
      ['scope', 's5e-note'],
      ['publish', 's5e-base'],
    ],
  )
  assert.equal(L.formErrorText(errs[1]), '[찾아오는 길] 링크 1의 이름과 주소를 모두 쓰세요.')
  assert.equal(L.formErrorText(errs[0]), '[첫 화면] 외부 신청 주소는 https:// 로 시작해야 합니다.')
  assert.match(L.formErrorText(errs[3]), /^\[올리기\] /)
})

test('빈 새 알림은 오류로 세지 않고, 저장 본문에서 뺀다', () => {
  const inp = inputs({ notices: [{ date: '2026-11-01', text: ' 주차 안내 ' }, { date: '2026-11-21', text: '  ' }] })
  assert.deepEqual(L.eventFormErrors(inp, 's5e'), [])
  assert.deepEqual(L.cleanInputs(inp).notices, [{ date: '2026-11-01', text: '주차 안내' }])
  // 글이 있는데 날짜가 없으면 오류
  const bad = L.eventFormErrors(inputs({ notices: [{ date: '', text: '공지' }] }), 's5e')
  assert.deepEqual(bad.map((e) => [e.place, e.field]), [['notices', 's5e-notice-0-date']])
})

test('새 알림은 맨 아래에 더한다(있던 번호가 밀리지 않음)', () => {
  const list = [{ date: '2026-11-01', text: '첫째' }]
  assert.deepEqual(L.addBlankNotice(list, '2026-11-21'), [
    { date: '2026-11-01', text: '첫째' },
    { date: '2026-11-21', text: '' },
  ])
  assert.equal(list.length, 1)
})

test('소개 페이지 상태 글: 접수 중이 아니라 공개 중·닫힘(안내만)', () => {
  assert.equal(L.EVENT_PAGE_STATUS_LABELS.open, '공개 중')
  assert.equal(L.EVENT_PAGE_STATUS_LABELS.closed, '닫힘(안내만)')
  assert.equal(L.eventPageStatusTone('open'), 'ok')
  assert.equal(L.eventPageStatusTone('test'), 'info')
  assert.equal(L.eventPageStatusTone('closed'), 'plain')
})

test('포스터 QR 경고: 공개 전 경고는 시험 중·웹 앱판일 때만, 닫힘·옛 주소는 따로', () => {
  assert.equal(L.posterCaution('event_page', 'test', 'webapp'), 'not_open')
  assert.equal(L.posterCaution('event_page', 'test', 'export'), null)
  assert.equal(L.posterCaution('event_page', 'open', 'webapp'), null)
  assert.equal(L.posterCaution('event_page', 'closed', 'webapp'), 'closed')
  assert.equal(L.posterCaution('stale', 'open', 'webapp'), 'stale')
  assert.equal(L.posterCaution('stale', 'test', 'webapp'), 'stale')
  assert.equal(L.posterCaution('recruit', 'test', 'webapp'), null)
})

test('외부 주소 옮기기 창: 모집 페이지가 있으면 기존 주소가 버려진다고 사실대로', () => {
  assert.match(L.externalMoveText(true), /모집 페이지로 갑니다/)
  assert.match(L.externalMoveText(true), /기존 주소는 버려지고/)
  assert.match(L.externalMoveText(false), /외부 신청 주소/)
  assert.doesNotMatch(L.externalMoveText(false), /버려/)
})

test('떠나기 확인: 앱 안 다른 화면 링크만 잡는다', () => {
  assert.equal(L.leaveTarget('#/events/e1', null, false, '#/events/e1/pages/event_page'), '/events/e1')
  assert.equal(L.leaveTarget('#/events/e1/pages/event_page', null, false, '#/events/e1/pages/event_page'), null)
  assert.equal(L.leaveTarget('https://x.example/', '_blank', false, '#/a'), null)
  assert.equal(L.leaveTarget('#/a', '_blank', false, '#/b'), null)
  assert.equal(L.leaveTarget('/api/file.zip', null, true, '#/b'), null)
  assert.equal(L.leaveTarget(null, null, false, '#/b'), null)
})

test('https 검사: 비었거나 https만', () => {
  assert.equal(L.isHttpsOrEmpty(''), true)
  assert.equal(L.isHttpsOrEmpty(' https://a.example/x '), true)
  assert.equal(L.isHttpsOrEmpty('http://a.example'), false)
  assert.equal(L.isHttpsOrEmpty('javascript:alert(1)'), false)
})

test('닫기 확인 창: 참석자에게 보일 문구 — 취소·연기는 그 상태, 정상은 행사 전 잠시 닫음·끝난 뒤 종료', () => {
  assert.deepEqual(L.closedNoticeLines('취소').map((l) => l.text), ['이 행사는 취소되었습니다.'])
  assert.match(L.closedNoticeLines('연기')[0].text, /연기되었습니다.*추후 안내/)
  const n = L.closedNoticeLines('정상')
  assert.equal(n.length, 2)
  assert.match(n[0].when, /끝나기 전/)
  assert.ok(!n[0].text.includes('종료'))
  assert.match(n[1].text, /종료되었습니다/)
})

test('gateField: 올리기 관문 오류에서 이 화면의 고칠 칸 찾기', () => {
  assert.deepEqual(L.gateField('한 줄 요약 · 한 줄 요약에 날짜가 들어 있습니다.', 'ep'), { place: 'basics', field: 'ep-headline' })
  assert.deepEqual(L.gateField('소개글 · 장소가 다릅니다.', 'ep'), { place: 'intro', field: 'ep-intro-draft' })
  assert.equal(L.gateField('문의처(주관 부서)가 없습니다.', 'ep'), null)
  assert.equal(L.gateField(null, 'ep'), null)
})

test('findingSpot: 검사 판 줄 → 탭·칸, 기본정보에서 고칠 것은 기본정보 화면', () => {
  const S = (kind, message) => L.findingSpot({ kind, message }, 'ep')
  assert.deepEqual(S('날짜 섞임', '한 줄 요약 · 한 줄 요약에 날짜가 들어 있습니다.'), { place: 'basics', field: 'ep-headline' })
  assert.deepEqual(S('장소 섞임', '소개글 · 소개글에 장소가 들어 있습니다.'), { place: 'intro', field: 'ep-intro-draft' })
  assert.deepEqual(S('확인 필요', '소개글의 바탕 사실(행사명·목적·개요·식순 주제)이 확인 뒤 바뀌었습니다.'), { place: 'intro', field: 'ep-intro-draft' })
  assert.deepEqual(S('문의처', '찾아오는 길 주차 · 문의처가 휴대전화 형태입니다.'), { place: 'directions', field: 'ep-d-parking' })
  assert.deepEqual(S('이름', '알림 2 · 이름 사전의 이름이 들어 있습니다.'), { place: 'notices', field: 'ep-notice-1-text' })
  assert.deepEqual(S('문의처', '비용 · 문의처가 개인 메일 주소 형태입니다.'), { place: 'basics', field: 'ep-fee' })
  assert.deepEqual(S('확인 필요', '상태 한 줄 · …'), { place: 'scope', field: 'ep-note' })
  assert.deepEqual(S('확인 필요', "행사 상태가 '취소'입니다. 맨 위 띠에 붙일 한 줄"), { place: 'scope', field: 'ep-note' })
  assert.deepEqual(S('확인 필요', '행사 장소의 지도 주소가 https가 아니거나'), { place: 'directions', field: 'ep-d-map' })
  assert.deepEqual(S('접수 기간', "'전체 내용을 보여 줄 마지막 시각'이 이미 지났습니다."), { place: 'basics', field: 'ep-until' })
  assert.deepEqual(S('동의', '발표자 이름 공개를 켰는데 공개 동의 확인 기록이 없습니다.'), { place: 'scope', field: null })
  assert.deepEqual(S('시험 제출', '올린 주소를 휴대폰으로 열어 본 뒤'), { place: 'publish', field: null })
  // 식순·대상·문의처(주관 부서)는 행사 기본정보 화면에서 고친다
  assert.deepEqual(S('날짜 섞임', '식순 순서명 · 식순 이름에 날짜가 들어 있습니다.'), { basicsPage: true })
  assert.deepEqual(S('이름', '식순 1번째 줄 주제 · 이름 사전의 이름이 들어 있습니다.'), { basicsPage: true })
  assert.deepEqual(S('이름', '대상 · 이름 사전의 이름이 들어 있습니다.'), { basicsPage: true })
  assert.deepEqual(S('문의처', '문의처(주관 부서)가 없습니다.'), { basicsPage: true })
  assert.equal(S('표식', '알 수 없는 줄'), null)
  // 같은 '접수 기간' 종류라도 모집 페이지 [접수 닫기] 권유는 이 화면 칸이 아니다
  assert.equal(S('접수 기간', "행사가 '취소' 상태입니다. 모집 페이지 [접수 닫기]를 권합니다."), null)
  assert.deepEqual(S('확인 필요', '신청 주소가 없습니다. 모집 페이지를 올리거나 외부 신청 주소·포스터 신청 방법을 넣으세요.'), { place: 'basics', field: 'ep-apply' })
  assert.deepEqual(S('QR 토큰', '서명 토큰이 든 주소입니다.'), { place: 'publish', field: null })
})
