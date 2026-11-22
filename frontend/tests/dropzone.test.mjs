// 파일 받는 칸 공용 부품(DropZone)의 순수 계산 시험(node:test). 파일·폴더 이름은 모두 지어낸 값이다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as D from '../src/components/dropLogic.ts'
import * as L from '../src/pages/event/importLogic.ts'

const file = (name, size = 10, type = '') => ({ name, size, type })
const fileEntry = (fullPath, size = 10, type = '') => {
  const name = fullPath.split('/').pop()
  return { isFile: true, isDirectory: false, name, fullPath, file: (ok) => setTimeout(() => ok(file(name, size, type)), 0) }
}
const dirEntry = (fullPath, children, batch = 100) => ({
  isFile: false,
  isDirectory: true,
  name: fullPath.split('/').pop(),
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
})
const item = (path, size = 10, type = '') => ({ file: file(path.split('/').pop(), size, type), path })

test('폴더 훑기: readEntries를 빈 배열까지 되풀이하고, 안쪽 폴더의 상대 경로를 지킨다', async () => {
  const kids = Array.from({ length: 250 }, (_, i) => fileEntry(`/자료/f${i}.pdf`))
  const inner = dirEntry('/자료/안/더 안', [fileEntry('/자료/안/더 안/계획.hwpx')])
  const got = await D.readAllEntries([dirEntry('/자료', [...kids, dirEntry('/자료/안', [inner])], 40), fileEntry('/낱개.png')])
  assert.equal(got.length, 252)
  assert.equal(got[0].path, '자료/f0.pdf')
  assert.equal(got[250].path, '자료/안/더 안/계획.hwpx')
  assert.equal(got[251].path, '낱개.png')
  assert.equal(got[251].file.name, '낱개.png')
})

test('폴더 훑기: 읽지 못한 파일·폴더는 건너뛰고, 상한에서 멈춘다', async () => {
  const badFile = { isFile: true, isDirectory: false, name: 'x', fullPath: '/a/x', file: (_ok, fail) => fail(new Error('no')) }
  const badDir = { isFile: false, isDirectory: true, name: 'b', fullPath: '/a/b', createReader: () => ({ readEntries: (_ok, fail) => fail(new Error('no')) }) }
  const got = await D.readAllEntries([dirEntry('/a', [badFile, badDir, fileEntry('/a/ok.txt')])])
  assert.deepEqual(got.map((g) => g.path), ['a/ok.txt'])
  const capped = await D.readAllEntries([dirEntry('/c', Array.from({ length: 30 }, (_, i) => fileEntry(`/c/${i}.txt`)))], 7)
  assert.equal(capped.length, 7)
})

test('가져오기 화면의 옛 이름(importLogic)이 공용 부품과 같은 함수를 가리킨다', () => {
  assert.equal(L.readAllEntries, D.readAllEntries)
  assert.equal(L.readDir, D.readDir)
  assert.equal(L.normPath, D.normPath)
  assert.equal(D.normPath('\\\\a\\b/c.pdf'), 'a/b/c.pdf')
})

test('놓은 순간 항목 꺼내기: entry가 있으면 entry, 없으면 files(폴더 선택의 상대 경로 포함)', () => {
  const e1 = fileEntry('/a.pdf')
  const dt = { items: [{ kind: 'string' }, { kind: 'file', webkitGetAsEntry: () => e1 }], files: [file('a.pdf')] }
  const g = D.grabEntries(dt)
  assert.deepEqual(g.entries, [e1])
  assert.deepEqual(g.files, [])
  const old = D.grabEntries({ items: [{ kind: 'file' }], files: [{ ...file('b.pdf'), webkitRelativePath: '폴더/b.pdf' }, file('c.png')] })
  assert.deepEqual(old.entries, [])
  assert.deepEqual(old.files.map((x) => x.path), ['폴더/b.pdf', 'c.png'])
  assert.equal(D.hasFolder([e1, dirEntry('/d', [])]), true)
  assert.equal(D.hasFolder([e1]), false)
  assert.deepEqual(D.grabEntries({}).files, [])
})

test('붙여넣기: 클립보드의 파일만 꺼내고, 글자만 있으면 빈 목록', () => {
  const shot = file('image.png', 100, 'image/png')
  const cd = { items: [{ kind: 'string', type: 'text/plain' }, { kind: 'file', type: 'image/png', getAsFile: () => shot }], files: [] }
  assert.deepEqual(D.filesFromClipboard(cd), [shot])
  assert.deepEqual(D.filesFromClipboard({ items: [{ kind: 'string', type: 'text/plain' }], files: [] }), [])
  assert.deepEqual(D.filesFromClipboard({ items: [], files: [shot] }), [shot])
  assert.deepEqual(D.filesFromClipboard(null), [])
})

test('붙여넣은 캡처 이름: image.png는 시각 이름으로, 여러 장은 번호, 제 이름은 그대로', () => {
  const now = new Date(2026, 10, 22, 14, 30, 5)
  assert.equal(D.pastedName('image.png', 'image/png', now), '붙여넣은 그림 20261122-143005.png')
  assert.equal(D.pastedName('', 'image/jpeg', now), '붙여넣은 그림 20261122-143005.jpg')
  assert.equal(D.pastedName('blob', 'application/pdf', now), '붙여넣은 파일 20261122-143005.pdf')
  assert.equal(D.pastedName('공문 사진.jpg', 'image/jpeg', now), '공문 사진.jpg')
  const two = D.pastedItems([file('image.png', 1, 'image/png'), file('image.png', 1, 'image/png')], now)
  assert.deepEqual(two.map((x) => x.path), ['붙여넣은 그림 20261122-143005.png', '붙여넣은 그림 20261122-143005-2.png'])
})

test('받는 형식: 확장자·MIME·image/* 와 형식 비어 온 그림', () => {
  const r = D.parseAccept('.PDF, hwpx ,image/*,application/zip')
  assert.deepEqual(r, { exts: ['.pdf', '.hwpx'], mimes: ['application/zip'], mimeGroups: ['image'] })
  assert.equal(D.parseAccept(''), null)
  assert.equal(D.matchesAccept('계획.pdf', '', r), true)
  assert.equal(D.matchesAccept('계획.HWPX', '', r), true)
  assert.equal(D.matchesAccept('묶음.bin', 'application/zip', r), true)
  assert.equal(D.matchesAccept('캡처', 'image/png', r), true)
  assert.equal(D.matchesAccept('사진.heic', '', r), true)
  assert.equal(D.matchesAccept('표.xlsx', 'application/vnd.ms-excel', r), false)
  assert.equal(D.matchesAccept('아무거나.exe', '', null), true)
})

test('거르기: 숨김 → 형식 → 크기 → 합계 → 개수 순, 남은 것은 순서 그대로', () => {
  const items = [
    item('폴더/.DS_Store'),
    item('a.pdf', 5),
    item('b.exe', 5),
    item('c.pdf', 50),
    item('d.pdf', 8),
    item('e.pdf', 8),
    item('f.pdf', 1),
    item('g.pdf', 1),
  ]
  const s = D.screenItems(items, { accept: '.pdf', maxFileSize: 20, maxTotalSize: 15, maxFiles: 2 })
  assert.deepEqual(s.keep.map((x) => x.path), ['a.pdf', 'd.pdf'])
  assert.deepEqual(
    s.rejected.map((x) => [x.item.path, x.kind]),
    [['폴더/.DS_Store', 'hidden'], ['b.exe', 'format'], ['c.pdf', 'big'], ['e.pdf', 'total'], ['f.pdf', 'count'], ['g.pdf', 'count']],
  )
  // 하나만 받는 칸
  assert.deepEqual(D.screenItems([item('a.pdf'), item('b.pdf')], { multiple: false }).keep.map((x) => x.path), ['a.pdf'])
  // 숨김 파일을 받는 화면이 직접 거르는 경우(가져오기 카드)
  assert.equal(D.screenItems([item('.hidden'), item('~$임시.docx')], { skipHidden: false }).keep.length, 2)
  assert.equal(D.isHiddenPath('a/Thumbs.db'), true)
  assert.equal(D.isHiddenPath('a/~$임시.docx'), true)
  assert.equal(D.isHiddenPath('2026 공유회/계획.hwpx'), false)
})

test('안내 문구: 쉬운 말, 받는 형식·한도를 같이 알린다', () => {
  assert.equal(D.describeAccept('.pdf,.hwp,.hwpx,image/*'), 'PDF·한글·그림')
  assert.equal(D.describeAccept('.ttf,.otf'), '글꼴')
  assert.equal(D.describeAccept(''), '')
  assert.equal(D.formatBytes(10 * 1024 * 1024), '10MB')
  assert.equal(D.formatBytes(1536), '2KB')
  const lim = { accept: '.pdf,image/*', maxFileSize: 10 * 1024 * 1024, maxFiles: 3 }
  const rej = [
    { item: item('a.exe'), kind: 'format' },
    { item: item('b.pdf'), kind: 'big' },
    { item: item('c.pdf'), kind: 'count' },
  ]
  assert.equal(
    D.rejectNotice(rej, lim),
    '3개는 넣지 않았습니다 — 받지 않는 형식 1개(PDF·그림만 받습니다), 너무 큼 1개(하나에 10MB까지), 너무 많음 1개(한 번에 3개까지).',
  )
  assert.equal(D.rejectNotice([{ item: item('b.pdf'), kind: 'count' }], { multiple: false }), '1개는 넣지 않았습니다 — 한 번에 하나만 받아 1개를 뺐습니다.')
  assert.equal(D.rejectNotice([], lim), '')
  for (const s of [D.rejectNotice(rej, lim), D.FOLDER_NOT_ALLOWED, D.defaultHint({ folders: true, paste: true, pasteKey: '⌘V' })]) {
    assert.doesNotMatch(s, /[A-Za-z]{4,}/, `영어 낱말 없음: ${s}`)
  }
})

test('기본 안내·단축키·글자 칸 판별', () => {
  assert.equal(D.defaultHint({}), '파일을 여기로 끌어다 놓으세요')
  assert.equal(D.defaultHint({ folders: true, paste: true, pasteKey: '⌘V' }), '파일·폴더를 여기로 끌어다 놓거나 붙여 넣으세요(⌘V)')
  assert.equal(D.pasteKeyLabel('MacIntel'), '⌘V')
  assert.equal(D.pasteKeyLabel('Win32'), 'Ctrl+V')
  assert.equal(D.pasteKeyLabel(''), '⌘V·Ctrl+V')
  assert.equal(D.isEditableTarget({ tagName: 'INPUT', type: 'text' }), true)
  assert.equal(D.isEditableTarget({ tagName: 'INPUT', type: 'checkbox' }), false)
  assert.equal(D.isEditableTarget({ tagName: 'TEXTAREA' }), true)
  assert.equal(D.isEditableTarget({ tagName: 'DIV', isContentEditable: true }), true)
  assert.equal(D.isEditableTarget({ tagName: 'DIV' }), false)
  assert.equal(D.isEditableTarget(null), false)
})
