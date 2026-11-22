// 설정 '바꾸면 바로 저장'(칸 묶음 단위)과 글꼴 칸 안내의 순수 계산 시험(node:test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/settingsSaveLogic.ts'

const saved = {
  events_root: '/x/행사',
  profile: { name: '가', department: '', phone: '', email: '' },
  providers: [{ id: 'claude', kind: 'cli_claude', name: '클로드', base_url: null, model: null }],
  default_provider: 'claude',
  module_providers: {},
  holidays_extra: ['2026-05-15'],
  brand_font_dir: null,
  exporter: { node_path: null, font_dirs: [] },
  retro_library_paths: ['/a'],
}

test('한 묶음만 저장된 설정 위에 얹는다 — 다른 칸의 고치는 중인 값은 함께 가지 않는다', () => {
  const draft = { ...saved, profile: { ...saved.profile, name: '나' }, default_provider: 'codex', events_root: '/y' }
  const next = L.withGroup(saved, draft, 'profile')
  assert.equal(next.profile.name, '나')
  assert.equal(next.default_provider, 'claude')
  assert.equal(next.events_root, '/x/행사')
})

test('AI 종류·모델·문서별 AI는 한 묶음', () => {
  assert.deepEqual([...L.SAVE_GROUPS.ai], ['providers', 'default_provider', 'module_providers'])
  const draft = { ...saved, default_provider: 'codex', module_providers: { plan: 'codex' } }
  const next = L.withGroup(saved, draft, 'ai')
  assert.equal(next.default_provider, 'codex')
  assert.deepEqual(next.module_providers, { plan: 'codex' })
})

test('응답의 한 묶음만 고치는 중인 값에 넣는다', () => {
  const draft = { ...saved, profile: { ...saved.profile, name: '나' }, holidays_extra: [] }
  const server = { ...saved, holidays_extra: [] }
  const out = L.takeGroup(draft, server, 'holidays')
  assert.deepEqual(out.holidays_extra, [])
  assert.equal(out.profile.name, '나')
})

test('바뀐 묶음 — 빈 줄·앞뒤 빈칸·순서만 다른 것은 바뀐 것으로 치지 않는다', () => {
  assert.deepEqual(L.dirtyGroups(saved, saved), [])
  assert.deepEqual(L.dirtyGroups(saved, { ...saved, retro_library_paths: ['/a', ''] }), [])
  assert.deepEqual(L.dirtyGroups(saved, { ...saved, events_root: ' /x/행사 ' }), [])
  assert.deepEqual(L.dirtyGroups(saved, { ...saved, profile: { ...saved.profile, phone: '010-1111-2222' } }), ['profile'])
  assert.deepEqual(L.dirtyGroups(saved, { ...saved, default_provider: 'codex', holidays_extra: [] }), ['ai', 'holidays'])
})

test('고르기 칸은 바꾸는 즉시, 글자 칸은 벗어날 때, 비밀 칸은 저절로 저장하지 않는다', () => {
  assert.equal(L.commitOn({ tagName: 'SELECT' }, 'change'), true)
  assert.equal(L.commitOn({ tagName: 'SELECT' }, 'blur'), false)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'checkbox' }, 'change'), true)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'radio' }, 'change'), true)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'text' }, 'change'), false)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'text' }, 'blur'), true)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'number' }, 'blur'), true)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'password' }, 'blur'), false)
  assert.equal(L.commitOn({ tagName: 'INPUT', type: 'password' }, 'change'), false)
  assert.equal(L.commitOn({ tagName: 'BUTTON' }, 'blur'), false)
  assert.equal(L.commitOn(null, 'blur'), false)
})

test('저장 전 검사 — 주소 없는 OpenAI 호환 AI, 빈 행사 폴더', () => {
  const bad = { ...saved, providers: [...saved.providers, { id: 'p1', kind: 'openai_compat', name: '사내', base_url: ' ' }] }
  assert.match(L.groupProblem(bad, 'ai'), /'사내'의 주소를 넣으면 저장됩니다/)
  assert.equal(L.groupProblem(bad, 'profile'), null)
  assert.match(L.groupProblem({ ...saved, events_root: '' }, 'root'), /폴더 선택/)
  assert.equal(L.groupProblem(saved, 'ai'), null)
})

test('저장 전 모양 맞추기는 [설정 저장]과 같은 규칙', () => {
  const n = L.normalizeSettings({
    ...saved,
    holidays_extra: ['2026-12-01', '2026-03-03'],
    brand_font_dir: '  ',
    exporter: { node_path: ' ', font_dirs: [' /f ', '/f', ''] },
    providers: [{ id: 'p', kind: 'cli_claude', name: '' }],
  })
  assert.deepEqual(n.holidays_extra, ['2026-03-03', '2026-12-01'])
  assert.equal(n.brand_font_dir, null)
  assert.deepEqual(n.exporter, { node_path: null, font_dirs: ['/f'] })
  assert.equal(n.providers[0].name, 'p')
})

test("'저장됨'은 1.5초", () => {
  assert.equal(L.SAVED_FLASH_MS, 1500)
})

// ---- 글꼴 칸 ----

test('글꼴 목록 이름은 글꼴 안의 한글 이름 먼저', () => {
  const f = { name: 'HCRBatang.ttf', families: ['HCR Batang', '함초롬바탕'], weight: 400, italic: false, brand_weight: null }
  assert.equal(L.fontTitle(f), '함초롬바탕')
  assert.equal(L.fontTitle({ ...f, families: ['Pretendard'] }), 'Pretendard')
  assert.equal(L.fontTitle({ ...f, families: [] }), 'HCRBatang.ttf')
  assert.equal(L.fontNote({ ...f, weight: 700, italic: true }), '굵게 · 기울임')
  assert.equal(L.fontNote({ ...f, brand_weight: 600 }), '학교 서체 · 조금 굵게')
})

test('학교 서체 빠진 굵기', () => {
  assert.deepEqual(L.missingBrand(['YDYGO135.ttf']), ['YDYGO155.ttf', 'YDYGO165.ttf'])
  assert.deepEqual(L.missingBrand(L.BRAND_FILES), [])
})

test('넣은 결과 한 줄', () => {
  assert.equal(L.fontUploadSummary(['added', 'renamed', 'same'], 0), '글꼴 2개를 넣었습니다(1개는 이미 있음).')
  assert.equal(L.fontUploadSummary(['same'], 0), '이미 넣은 글꼴입니다.')
  assert.equal(L.fontUploadSummary(['replaced'], 1), '학교 서체 1개를 새 파일로 바꿨습니다. 1개는 넣지 못했습니다.')
  assert.equal(L.fontUploadSummary([], 2), '2개는 넣지 못했습니다.')
  assert.equal(L.fontUploadSummary([], 0), '')
  assert.equal(L.FONT_ACCEPT, '.ttf,.otf,.ttc')
})

test('글꼴 칸 안내 문구에 영어 낱말·경로가 없다', async () => {
  const { readFileSync } = await import('node:fs')
  const src = readFileSync(new URL('../src/pages/FontsSettingsCard.tsx', import.meta.url), 'utf8')
  const code = src.replace(/\/\/[^\n]*/g, '')
  const texts = [...code.matchAll(/>([^<>{}]*[가-힣][^<>{}]*)</g)].map((m) => m[1]).filter((t) => !/[=;()]/.test(t))
  assert.ok(texts.length >= 5)
  for (const t of texts) {
    assert.doesNotMatch(t.replace(/Pretendard|PDF|\.ttf|\.otf|\.ttc/g, ''), /[A-Za-z]{3,}/, t)
    assert.doesNotMatch(t, /[/\\]Users|C:\\/, t)
  }
  assert.match(src, /사용권을 가진 글꼴만 넣으세요/)
})
