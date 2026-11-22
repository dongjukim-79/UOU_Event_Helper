// 글 문서 화면 표시 문구 시험(node:test, 타입 지우기로 .ts를 바로 읽는다). 표본은 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as T from '../src/pages/doc/docText.ts'

test('필수 기본정보: 내부 칸 이름 대신 화면 이름, 같은 이름은 한 번', () => {
  assert.deepEqual(T.fieldLabels(['venue.name', 'venue', 'starts_at', 'zzz.q']), ['장소', '일시', '기타 기본정보'])
})

test('실패 글: 쉬운 안내와 원문(자세히)을 가른다', () => {
  const r = T.splitErrorDetail('클로드(claude) 로그인이 필요합니다. 설정 화면의 [연결 시험] — 자세히: claude CLI 실행 실패 (종료 코드 1): Not logged in')
  assert.equal(r.head, '클로드(claude) 로그인이 필요합니다. 설정 화면의 [연결 시험]')
  assert.equal(r.detail, 'claude CLI 실행 실패 (종료 코드 1): Not logged in')
  assert.ok(T.pointsToSettings(r.head))
  // 공급자를 못 정한 실패('설정에서 … 고르세요')도 설정 화면 링크를 단다
  assert.ok(T.pointsToSettings('사용할 AI 공급자가 정해지지 않았습니다 — 설정에서 전역 기본 공급자를 고르세요'))
  assert.ok(!T.pointsToSettings('작업이 중단됐습니다'))
  assert.deepEqual(T.splitErrorDetail('작업이 중단됐습니다'), { head: '작업이 중단됐습니다', detail: null })
  assert.deepEqual(T.splitErrorDetail(null), { head: '', detail: null })
})

test('내려받기 이름: 행사명_문서 이름[_부분].확장자, 못 쓰는 글자는 _', () => {
  const rec = (role, format, file) => ({ role, format, file })
  assert.equal(T.exportFileName('2026 가상/공유회', '계획서', rec('main', 'hwpx', 'plan_1.hwpx')), '2026 가상_공유회_계획서.hwpx')
  assert.equal(T.exportFileName('가상', '협조 공문', rec('main', 'txt', 'coop_letter_1_본문.txt')), '가상_협조 공문_전자결재 본문.txt')
  assert.equal(T.exportFileName('가상', '계획서', rec('approval_body', 'txt', 'plan_1_내부결재_본문.txt')), '가상_계획서_내부결재 기안 본문.txt')
  assert.equal(T.exportFileName('가상', '협조 공문', rec('attachment', 'hwpx', 'c_1_붙임1.hwpx')), '가상_협조 공문_붙임1.hwpx')
  assert.equal(T.exportFileName('', '', rec('main', 'pdf', 'plan_1.pdf')), 'plan_1.pdf')
})

test('[확인 필요] 자리: 개수와 줄 번호', () => {
  const f = (kind, line) => ({ level: '주의', kind, message: '', excerpt: '', line })
  assert.deepEqual(T.confirmSpots([f('확인 필요', 30), f('확인 필요', 12), f('확인 필요', 12), f('상투구', 3)]), { count: 3, lines: [12, 30] })
  assert.equal(T.findingKindLabel('고정 블록'), '자동 채움 표')
  assert.equal(T.findingKindLabel('요일'), '요일')
})
