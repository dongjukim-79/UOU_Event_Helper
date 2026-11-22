// 설정 화면 '바꾸면 바로 저장'(취향: 비서 앱의 즉시 저장·'저장됨' 표시)과 글꼴 칸의 순수 계산.
// node 시험(frontend/tests/settingssave.test.mjs)이 바로 읽으므로 다른 모듈을 import하지 않는다.
//
// 저장은 칸 묶음 단위다: 바꾼 묶음만 '저장된 설정' 위에 얹어 지금 PUT(/api/settings 전체)으로 보낸다.
// 그래서 다른 칸에서 고치는 중인 값(반쯤 바뀐 상태)이 함께 저장되지 않는다.
// 서로 걸린 칸(AI 종류 ↔ 모델 ↔ 문서별 AI)은 한 묶음이다. 비밀 칸(API 키)은 원래대로 그 칸의 [저장]으로,
// 확인이 필요한 칸(행사 폴더가 아직 없음)은 [폴더 만들고 저장]으로 한다.

type Obj = Record<string, unknown>

/** 묶음 → 설정 칸 이름들. */
export const SAVE_GROUPS = {
  root: ['events_root'],
  profile: ['profile'],
  ai: ['providers', 'default_provider', 'module_providers'],
  bundle: ['default_bundle'],
  exporter: ['exporter'],
  brand: ['brand_font_dir'],
  preview: ['preview_modules'],
  promo: ['promo'],
  accounting: ['accounting'],
  retro: ['retro_library_paths'],
  holidays: ['holidays_extra'],
} as const

export type SaveGroup = keyof typeof SAVE_GROUPS

export const SAVED_FLASH_MS = 1500

function uniqTrim(list: unknown): string[] {
  if (!Array.isArray(list)) return []
  return Array.from(new Set(list.map((d) => String(d).trim()).filter(Boolean)))
}

/** 저장하기 전 모양 맞추기(앞뒤 빈칸·빈 줄·중복·순서). [설정 저장] 전체 저장과 같은 규칙. */
export function normalizeSettings<T extends object>(input: T, normProvider: (p: Obj) => Obj = (p) => p): T {
  const s = input as unknown as Obj
  const out: Obj = { ...s }
  if (typeof s.events_root === 'string') out.events_root = s.events_root.trim()
  if (Array.isArray(s.providers)) {
    out.providers = (s.providers as Obj[]).map((p) => {
      const n = normProvider(p)
      return { ...n, name: (n.name as string) || (n.id as string) }
    })
  }
  if (Array.isArray(s.holidays_extra)) out.holidays_extra = [...(s.holidays_extra as string[])].sort()
  if ('brand_font_dir' in s) out.brand_font_dir = typeof s.brand_font_dir === 'string' && s.brand_font_dir.trim() ? s.brand_font_dir.trim() : null
  if (Array.isArray(s.retro_library_paths)) out.retro_library_paths = uniqTrim(s.retro_library_paths)
  if (s.exporter && typeof s.exporter === 'object') {
    const e = s.exporter as Obj
    out.exporter = {
      ...e,
      node_path: typeof e.node_path === 'string' && e.node_path.trim() ? e.node_path.trim() : null,
      font_dirs: uniqTrim(e.font_dirs),
    }
  }
  return out as unknown as T
}

/** 저장된 설정 위에 한 묶음만 얹는다(다른 칸은 저장된 값 그대로). */
export function withGroup<T extends object>(saved: T, draft: T, group: SaveGroup): T {
  const out: Obj = { ...(saved as unknown as Obj) }
  const d = draft as unknown as Obj
  for (const k of SAVE_GROUPS[group]) if (k in d) out[k] = d[k]
  return out as unknown as T
}

/** 저장 응답의 한 묶음만 고치는 중인 값에 넣는다(다른 칸의 편집은 그대로). */
export function takeGroup<T extends object>(draft: T, saved: T, group: SaveGroup): T {
  const out: Obj = { ...(draft as unknown as Obj) }
  const v = saved as unknown as Obj
  for (const k of SAVE_GROUPS[group]) if (k in v) out[k] = v[k]
  return out as unknown as T
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

/** 저장되지 않은 묶음들(모양을 맞춘 뒤 비교 — 빈 줄 하나 더한 것은 바뀐 것으로 치지 않는다). */
export function dirtyGroups<T extends object>(saved: T, draft: T, normProvider?: (p: Obj) => Obj): SaveGroup[] {
  const a = normalizeSettings(saved, normProvider) as unknown as Obj
  const b = normalizeSettings(draft, normProvider) as unknown as Obj
  return (Object.keys(SAVE_GROUPS) as SaveGroup[]).filter((g) => SAVE_GROUPS[g].some((k) => !same(a[k], b[k])))
}

/** 이 칸 아래에서 바뀌면 바로 저장할지: 고르기 칸(선택·체크·라디오·날짜)은 바꾸는 즉시, 글자 칸은 벗어날 때. */
export function commitOn(el: { tagName?: string; type?: string } | null | undefined, event: 'change' | 'blur'): boolean {
  if (!el || !el.tagName) return false
  const tag = el.tagName.toUpperCase()
  const type = (el.type ?? '').toLowerCase()
  if (tag === 'SELECT') return event === 'change'
  if (tag === 'INPUT' && ['checkbox', 'radio', 'date', 'range', 'color'].includes(type)) return event === 'change'
  if (tag === 'INPUT' && ['password', 'file', 'button', 'submit'].includes(type)) return false   // 비밀 칸은 그 칸의 [저장]으로
  if (tag === 'INPUT' || tag === 'TEXTAREA') return event === 'blur'
  return false
}

/** 저장 전 검사. 문제가 있으면 쉬운 한국어 한 줄(저장하지 않는다). */
export function groupProblem<T extends object>(input: T, group: SaveGroup): string | null {
  const draft = input as unknown as Obj
  if (group === 'ai') {
    const bad = ((draft.providers as Obj[] | undefined) ?? []).find(
      (p) => p.kind === 'openai_compat' && !(typeof p.base_url === 'string' && p.base_url.trim()),
    )
    if (bad) return bad.name ? `'${String(bad.name).trim()}'의 주소를 넣으면 저장됩니다.` : '새로 넣은 AI의 주소를 넣으면 저장됩니다.'
  }
  if (group === 'root') {
    const r = typeof draft.events_root === 'string' ? draft.events_root.trim() : ''
    if (!r) return '행사 폴더를 고르세요. [폴더 선택]을 누르면 됩니다.'
  }
  return null
}

// ---- 글꼴 칸 -----------------------------------------------------------------------------------

export const FONT_ACCEPT = '.ttf,.otf,.ttc'
export const BRAND_FILES = ['YDYGO135.ttf', 'YDYGO155.ttf', 'YDYGO165.ttf']
const BRAND_WEIGHT_LABEL: Record<number, string> = { 400: '보통', 600: '조금 굵게', 700: '굵게' }

export interface FontLite {
  name: string
  families: string[]
  weight: number
  italic: boolean
  brand_weight: number | null
}

/** 목록 한 줄의 이름: 글꼴 안의 한글 이름이 있으면 그것(없으면 첫 이름, 그것도 없으면 파일 이름). */
export function fontTitle(f: FontLite): string {
  const ko = f.families.find((n) => /[가-힣]/.test(n))
  return ko ?? f.families[0] ?? f.name
}

/** 목록 한 줄의 덧말: '학교 서체 · 보통' / '굵게 · 기울임'. */
export function fontNote(f: FontLite): string {
  const parts: string[] = []
  if (f.brand_weight != null) parts.push(`학교 서체 · ${BRAND_WEIGHT_LABEL[f.brand_weight] ?? '보통'}`)
  else if (f.weight >= 600) parts.push('굵게')
  if (f.italic) parts.push('기울임')
  return parts.join(' · ')
}

/** 학교 서체 세 굵기 중 빠진 것(이름). */
export function missingBrand(names: string[]): string[] {
  return BRAND_FILES.filter((b) => !names.includes(b))
}

export type FontSaveStatus = 'added' | 'same' | 'renamed' | 'replaced'

/** 한 번에 넣은 결과 한 줄: '글꼴 3개를 넣었습니다(1개는 이미 있음).' */
export function fontUploadSummary(results: FontSaveStatus[], failed: number): string {
  const added = results.filter((r) => r === 'added' || r === 'renamed').length
  const replaced = results.filter((r) => r === 'replaced').length
  const same = results.filter((r) => r === 'same').length
  const parts: string[] = []
  if (added) parts.push(`글꼴 ${added}개를 넣었습니다`)
  if (replaced) parts.push(`학교 서체 ${replaced}개를 새 파일로 바꿨습니다`)
  if (!added && !replaced && same) parts.push('이미 넣은 글꼴입니다')
  let line = parts.join(', ')
  if (same && (added || replaced)) line += `(${same}개는 이미 있음)`
  if (failed) line += `${line ? '. ' : ''}${failed}개는 넣지 못했습니다`
  return line ? `${line}.` : ''
}
