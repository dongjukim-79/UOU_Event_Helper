// 처음 실행·설정 화면의 순수 계산 시험(node:test). 표본 경로는 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/setupLogic.ts'

test('전체 경로 판정 — 맥·홈·윈도우·네트워크 경로', () => {
  assert.equal(L.looksAbsolute('/Users/someone/Documents/행사도우미'), true)
  assert.equal(L.looksAbsolute('~/Documents/행사도우미'), true)
  assert.equal(L.looksAbsolute('C:\\Users\\someone\\Documents'), true)
  assert.equal(L.looksAbsolute('\\\\nas\\공유\\행사'), true)
  assert.equal(L.looksAbsolute('문서/행사도우미'), false)
  assert.equal(L.looksAbsolute('행사도우미'), false)
})

test('상대 경로는 문서 폴더 아래 전체 경로로 제안한다', () => {
  const docs = '/Users/someone/Documents'
  assert.equal(L.suggestUnderDocuments('문서/행사도우미', docs, '/'), '/Users/someone/Documents/행사도우미')
  assert.equal(L.suggestUnderDocuments('행사도우미', docs, '/'), '/Users/someone/Documents/행사도우미')
  assert.equal(L.suggestUnderDocuments('Documents/a/b', docs + '/', '/'), '/Users/someone/Documents/a/b')
  assert.equal(L.suggestUnderDocuments('문서\\행사', 'C:\\Users\\someone\\Documents', '\\'), 'C:\\Users\\someone\\Documents\\행사')
  assert.equal(L.suggestUnderDocuments('/abs/path', docs, '/'), null)
  assert.equal(L.suggestUnderDocuments('   ', docs, '/'), null)
})

test('행사 루트 오류 판정', () => {
  assert.equal(L.isRootError('folder_missing', '행사 폴더가 없습니다: /x'), true)
  assert.equal(L.isRootError('invalid', '행사 폴더는 전체 경로로 적어야 합니다: a'), true)
  assert.equal(L.isRootError('invalid', "OpenAI 호환 공급자 'x'에 API 주소가 없습니다."), false)
})

test('마지막 공급자·전역 기본 삭제는 결과를 분명히 알린다', () => {
  assert.match(L.removeProviderConfirm('클로드', 1, true), /AI 기능을 쓸 수 없게 됩니다/)
  assert.match(L.removeProviderConfirm('클로드', 1, true), /\[클로드 다시 추가\]/)
  assert.match(L.removeProviderConfirm('코덱스', 2, true), /전역 기본/)
  assert.doesNotMatch(L.removeProviderConfirm('코덱스', 2, false), /쓸 수 없게/)
})

test('전역 기본 선택지는 이름과 종류가 겹치면 한 번만 쓴다', () => {
  assert.equal(L.providerOptionLabel('클로드', 'claude', '클로드 (기본 · 구독 CLI)'), '클로드 (기본 · 구독 CLI)')
  assert.equal(L.providerOptionLabel('내 키', 'p1', 'OpenAI API 키'), '내 키 — OpenAI API 키')
  assert.equal(L.providerOptionLabel('', 'p1', 'OpenAI API 키'), 'p1 — OpenAI API 키')
})

test('API 키 공급자는 처음 실행에서 모델과 키가 있어야 한다', () => {
  assert.match(L.apiProviderProblem('api_openai', '', true), /모델/)
  assert.match(L.apiProviderProblem('api_openai', 'gpt-x', false), /키/)
  assert.equal(L.apiProviderProblem('api_openai', 'gpt-x', true), null)
  assert.equal(L.apiProviderProblem('openai_compat', '', false), null)
  assert.equal(L.apiProviderProblem('cli_claude', null, false), null)
})
