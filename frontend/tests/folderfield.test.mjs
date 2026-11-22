// 폴더 칸(FolderField)의 순수 계산 시험(node:test). 표본 이름·경로는 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as F from '../src/components/folderLogic.ts'

const entry = (name, isDirectory) => ({ kind: 'file', webkitGetAsEntry: () => ({ name, isDirectory }) })

test('끌어다 놓은 폴더 이름과 폴더 여부', () => {
  assert.deepEqual(F.droppedThing({ items: [entry('2026 공유회', true)] }), { name: '2026 공유회', isFolder: true })
  assert.deepEqual(F.droppedThing({ items: [entry('명단.xlsx', false)] }), { name: '명단.xlsx', isFolder: false })
  // 항목을 못 읽으면 파일 목록 이름만
  assert.deepEqual(F.droppedThing({ items: [], files: [{ name: '자료' }] }), { name: '자료', isFolder: null })
  assert.deepEqual(F.droppedThing({ items: [{ kind: 'file', webkitGetAsEntry: () => { throw new Error('x') } }], files: [{ name: 'a' }] }), { name: 'a', isFolder: null })
  assert.deepEqual(F.droppedThing({ items: [{ kind: 'string' }] }), { name: null, isFolder: null })
  assert.deepEqual(F.droppedThing(null), { name: null, isFolder: null })
})

test('놓은 뒤 안내 문구는 쉬운 말', () => {
  assert.equal(F.dropNotice({ name: '2026 공유회', isFolder: true }), '"2026 공유회" 폴더를 찾는 창을 엽니다. 같은 폴더를 골라 주세요.')
  assert.equal(F.dropNotice({ name: '자료', isFolder: null }), '"자료" 폴더를 찾는 창을 엽니다. 같은 폴더를 골라 주세요.')
  assert.match(F.dropNotice({ name: '명단.xlsx', isFolder: false }), /파일이 든 폴더/)
  assert.match(F.dropNotice({ name: null, isFolder: null }), /폴더를 찾는 창/)
  assert.match(F.PICKING_TEXT, /다른 창 뒤에 있을 수 있어요/)
})

test('경로의 마지막 폴더 이름', () => {
  assert.equal(F.folderName('/Users/someone/Documents/행사도우미/'), '행사도우미')
  assert.equal(F.folderName('C:\\Users\\someone\\행사'), '행사')
  assert.equal(F.folderName('행사'), '행사')
})

test('손으로 넣는 칸: 행사 폴더는 창이 오류를 줄 때만 보인다', () => {
  assert.equal(F.showManualInput(false, null), 'none')
  assert.equal(F.showManualInput(false, ''), 'none')
  assert.equal(F.showManualInput(false, '창을 열 수 없습니다'), 'open')
  assert.equal(F.showManualInput(true, null), 'folded')
  assert.equal(F.showManualInput(true, '창을 열 수 없습니다'), 'folded')
  assert.match(F.MANUAL_FALLBACK_TEXT, /붙여 넣으세요/)
})
