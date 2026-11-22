// 한글 편집기(rhwp) 화면 문구·다시 불러오기 열쇠·글꼴 목록·자동 보관 끄기 시험(node:test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/doc/hwpEditorLogic.ts'

test('상태 문구: 고친 것이 있으면 경고, 저장하면 시각', () => {
  assert.equal(L.editorStatusText('ready', true, null), '저장하지 않은 수정이 있습니다')
  assert.equal(L.editorStatusText('ready', false, '오후 3:10'), '저장됨 · 오후 3:10')
  assert.match(L.editorStatusText('saving', true, null), /검사/)
  assert.equal(L.editorStatusText('loading', false, null), '문서를 불러오는 중…')
})

test('초안이 바뀐 편집본에만 알림', () => {
  assert.equal(L.draftChangedNotice(null), null)
  assert.equal(L.draftChangedNotice({ draft_changed: false }), null)
  assert.match(L.draftChangedNotice({ draft_changed: true }), /AI 초안이 바뀌었습니다/)
})

test('다시 불러오기 열쇠: 편집본이 있으면 편집본 해시', () => {
  assert.equal(L.editorReloadKey({ sha256: 'm1', edited: null }), 'd:m1')
  assert.equal(L.editorReloadKey({ sha256: 'm1', edited: { sha256: 'h1' } }), 'e:h1')
})

test('글꼴 목록 → 편집기 face(첫 이름 대표, 나머지 별칭, 이름 없는 글꼴 뺌)', () => {
  const faces = L.facesOf([
    { name: 'YDYGO135.ttf', size: 10, families: ['YDYGO 135', '윤고딕 135'], weight: 400, italic: false },
    { name: 'x.ttf', size: 5, families: [], weight: 400, italic: false },
    { name: 'b.otf', size: 7, families: ['Bee Bold'], weight: 700, italic: true },
  ])
  assert.equal(faces.length, 2)
  assert.deepEqual(faces[0], {
    id: 'YDYGO135.ttf', family: 'YDYGO 135', fullName: 'YDYGO 135', postscriptName: 'YDYGO135',
    style: 'Regular', weight: 400, slant: 'normal', aliases: ['윤고딕 135'],
  })
  assert.equal(faces[1].style, 'Italic')
  assert.equal(faces[1].slant, 'italic')
  assert.equal(L.fontsRevision([]), 'empty')
  assert.equal(L.fontsRevision([{ name: 'a', size: 1, families: [], weight: 400, italic: false }]), 'a:1')
})

test('편집기 자동 보관 끄기: 다른 설정은 그대로 두고 두 칸만 끈다', () => {
  const box = new Map([['rhwp-settings', JSON.stringify({ theme: 'dark', autosave: { recoveryIntervalMinutes: 5 } })]])
  const storage = { getItem: (k) => box.get(k) ?? null, setItem: (k, v) => box.set(k, v) }
  L.disableStudioAutosave(storage)
  const got = JSON.parse(box.get('rhwp-settings'))
  assert.equal(got.theme, 'dark')
  assert.deepEqual(got.autosave, { recoveryIntervalMinutes: 5, recoveryEnabled: false, idleSaveEnabled: false })
  // 깨진 값이어도 멈추지 않는다
  const bad = { getItem: () => '{oops', setItem: () => { throw new Error('x') } }
  L.disableStudioAutosave(bad)
})

test('저장 중 더 고쳤는지: 같은 판일 때만 저장됨으로', () => {
  const a = { dirty: true, documentEpoch: 1, changeSeq: 5, documentSha256: 'x' }
  assert.equal(L.sameEditorState(a, { ...a }), true)
  // 저장하는 동안 더 친 글자(changeSeq·해시가 바뀜)는 저장되지 않은 것으로 남긴다
  assert.equal(L.sameEditorState(a, { ...a, changeSeq: 6, documentSha256: 'y' }), false)
  assert.equal(L.sameEditorState(a, { ...a, documentSha256: 'y' }), false)
  assert.equal(L.sameEditorState(a, { ...a, documentEpoch: 2 }), false)
  // 못 읽었거나 견줄 칸이 없으면 같다고 보지 않는다
  assert.equal(L.sameEditorState(null, a), false)
  assert.equal(L.sameEditorState(a, null), false)
  assert.equal(L.sameEditorState({ dirty: true }, { dirty: true }), false)
  // 해시가 없는 옛 판 편집기는 changeSeq만으로
  assert.equal(L.sameEditorState({ changeSeq: 3, documentEpoch: 1 }, { changeSeq: 3, documentEpoch: 1 }), true)
})

test('새 판이 오면: 고치던 것이 있으면 덮지 않는다', () => {
  // 이미 그 판
  assert.equal(L.reloadDecision({ openedKey: 'd:1', reloadKey: 'd:1', dirty: false, liveDirty: false }), 'skip')
  assert.equal(L.reloadDecision({ openedKey: 'd:1', reloadKey: 'd:1', dirty: true, liveDirty: true }), 'skip')
  // 처음 여는 것
  assert.equal(L.reloadDecision({ openedKey: null, reloadKey: 'd:1', dirty: false, liveDirty: null }), 'load')
  // 표시상 고친 것 있음
  assert.equal(L.reloadDecision({ openedKey: 'd:1', reloadKey: 'd:2', dirty: true, liveDirty: false }), 'hold')
  // 1초 확인 전이라 표시는 깨끗하지만 편집기에 물으니 고친 것 있음
  assert.equal(L.reloadDecision({ openedKey: 'd:1', reloadKey: 'd:2', dirty: false, liveDirty: true }), 'hold')
  // 못 물었으면 덮지 않는다
  assert.equal(L.reloadDecision({ openedKey: 'd:1', reloadKey: 'd:2', dirty: false, liveDirty: null }), 'hold')
  assert.equal(L.reloadDecision({ openedKey: 'd:1', reloadKey: 'd:2', dirty: false, liveDirty: false }), 'load')
  assert.match(L.pendingReloadNotice('d:2'), /새 AI 초안/)
  assert.match(L.pendingReloadNotice('e:2'), /편집본이 바뀌었습니다/)
})

test('줄로 가기: 편집기 화면이면 고급 칸을 먼저 펼친다, 편집본이 있으면 단추 없음', () => {
  assert.deepEqual(L.goToLinePlan({ editorMode: true, edited: false, mdOpen: false }), { openMd: true })
  assert.deepEqual(L.goToLinePlan({ editorMode: true, edited: false, mdOpen: true }), { openMd: false })
  assert.deepEqual(L.goToLinePlan({ editorMode: false, edited: false, mdOpen: false }), { openMd: false })
  assert.equal(L.goToLinePlan({ editorMode: true, edited: true, mdOpen: false }), null)
})

test('내보낸 파일 낡음: 본문은 편집본, 붙임은 초안, 기안 본문은 그 part와', () => {
  const doc = { sha256: 'md2', edited: { sha256: 'ed1' } }
  // 본문: 편집본과 같으면 최신
  assert.equal(L.isExportStale({ role: 'main', from_sha256: 'ed1' }, doc), false)
  assert.equal(L.isExportStale({ role: 'main', from_sha256: 'md2' }, doc), true)
  // 붙임: 편집본이 있어도 초안 해시와 — 초안이 바뀌면 '바뀜'
  assert.equal(L.isExportStale({ role: 'attachment', from_sha256: 'md1' }, doc), true)
  assert.equal(L.isExportStale({ role: 'attachment', from_sha256: 'md2' }, doc), false)
  assert.equal(L.isExportStale({ role: 'attachment', from_sha256: 'ed1' }, doc), true)
  // 편집본이 없으면 본문도 초안과
  assert.equal(L.isExportStale({ role: 'main', from_sha256: 'md2' }, { sha256: 'md2', edited: null }), false)
  // 기안 본문: 그 part 해시를 모르면 낡았다고 하지 않는다
  assert.equal(L.isExportStale({ role: 'approval_body', from_sha256: 'a1' }, doc), false)
  assert.equal(L.isExportStale({ role: 'approval_body', from_sha256: 'a1' }, doc, 'a2'), true)
  assert.equal(L.isExportStale({ role: 'approval_body', from_sha256: 'a2' }, doc, 'a2'), false)
  // 초안 평문으로 대신 만든 본문 txt(경고가 붙은 기록)는 편집본이 있어도 초안 해시와
  const fb = { role: 'main', format: 'txt', warnings: [L.EDITED_PLAIN_FALLBACK] }
  assert.equal(L.isExportStale({ ...fb, from_sha256: 'md2' }, doc), false)
  assert.equal(L.isExportStale({ ...fb, from_sha256: 'md1' }, doc), true)
  // 경고 없는 옛 초안 txt는 편집본과 견준다(편집 뒤 다시 내보내야 함)
  assert.equal(L.isExportStale({ role: 'main', format: 'txt', warnings: [], from_sha256: 'md2' }, doc), true)
})
