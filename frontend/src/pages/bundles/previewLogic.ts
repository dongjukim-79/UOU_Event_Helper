// 양식 묶음 미리보기(대표 피드백 3.1)의 순수 계산 — 화면(BundlePreview.tsx)과 시험(tests/bundlepreview.test.mjs)이 같이 쓴다.
// AI 없이 지어낸 예시 원고를 묶음 견본·서식 규칙으로 그린 쪽 그림(SVG)을 다룬다.
import type { BundleOptions, OfficialHead } from '../../api'
import { josaRo } from '../../josa.ts'

/** 서식 규칙을 바꾼 뒤 다시 그리기까지 기다리는 시간(300~500ms 사이). */
export const PREVIEW_DEBOUNCE_MS = 400

export const PREVIEW_NOTE = '실제 한글 화면과 조금 다를 수 있습니다'

export const TEMPLATE_MAX_MB = 20

export interface PreviewKind {
  module_id: string
  label: string
}

/** 서버 목록을 못 받았을 때 쓰는 탭(서버 bundles/preview.py PREVIEW_KINDS와 같게). */
export const FALLBACK_KINDS: PreviewKind[] = [
  { module_id: 'plan', label: '계획서' },
  { module_id: 'budget_table', label: '예산표' },
  { module_id: 'coop_letter', label: '협조 공문' },
  { module_id: 'venue', label: '장소 확보' },
  { module_id: 'scenario', label: '시나리오' },
  { module_id: 'press', label: '보도자료' },
  { module_id: 'report', label: '결과보고' },
]

export interface PreviewPage {
  part: string // '본문' | '붙임'
  svg: string
}

export interface PreviewResult {
  module_id: string
  pages: PreviewPage[]
  total_pages: number
  template: boolean
  warnings: string[]
  cached: boolean
}

/** 편집 폼 가운데 미리보기 모양을 바꾸는 칸만. */
export interface DraftFields {
  total_row: BundleOptions['total_row']
  overview_style: BundleOptions['overview_style']
  money_hangul: Record<string, boolean>
  end_after_table: boolean
  font_fallback: string
}

/** 저장된 options에 편집 중인 값을 얹는다(저장 전 값으로 미리보기). 잘못된 값이 있어도 막지 않는다. */
export function draftOptions(base: BundleOptions, f: DraftFields): BundleOptions {
  return {
    ...base,
    total_row: f.total_row,
    overview_style: f.overview_style,
    money_hangul: { ...base.money_hangul, ...f.money_hangul },
    end_after_table: f.end_after_table,
    font_fallback: f.font_fallback.trim() || '신명조',
  }
}

/** 공문 두문 입력 → 미리보기에 넘길 값. */
export function draftOfficial(org: string, toDefault: string): OfficialHead {
  return { org: org.trim(), to_default: toDefault.trim() || '수신자 참조' }
}

/** 같은 요청인지 가리는 열쇠(키 순서와 무관하게). */
export function previewKey(parts: {
  bundleId: string
  module: string
  options: BundleOptions | null
  official: OfficialHead | null
  revision: string
  upload: { name: string; size: number; lastModified: number } | null
}): string {
  return stableJson(parts)
}

export function stableJson(v: unknown): string {
  if (v === null || typeof v !== 'object') return JSON.stringify(v ?? null)
  if (Array.isArray(v)) return '[' + v.map(stableJson).join(',') + ']'
  const o = v as Record<string, unknown>
  return (
    '{' +
    Object.keys(o)
      .filter((k) => o[k] !== undefined)
      .sort()
      .map((k) => JSON.stringify(k) + ':' + stableJson(o[k]))
      .join(',') +
    '}'
  )
}

/** 무엇이 바뀌었는지에 따라 기다릴 시간: 서식 규칙·두문만 바뀌면 잠깐 기다리고, 탭·묶음·견본이 바뀌면 바로. */
export function debounceFor(
  prev: { bundleId: string; module: string; revision: string; uploadKey: string } | null,
  next: { bundleId: string; module: string; revision: string; uploadKey: string },
): number {
  if (!prev) return 0
  if (prev.bundleId !== next.bundleId || prev.module !== next.module || prev.uploadKey !== next.uploadKey) return 0
  if (prev.revision !== next.revision) return 0
  return PREVIEW_DEBOUNCE_MS
}

/** 쪽 이름: '1쪽', 붙임이 있으면 '붙임 1쪽'. */
export function pageLabels(pages: PreviewPage[]): string[] {
  const count: Record<string, number> = {}
  return pages.map((p) => {
    count[p.part] = (count[p.part] ?? 0) + 1
    return p.part === '본문' ? `${count[p.part]}쪽` : `${p.part} ${count[p.part]}쪽`
  })
}

/** 앞 몇 쪽만 보낼 때 알림. 다 보이면 ''. */
export function morePagesText(shown: number, total: number): string {
  return total > shown ? `앞 ${shown}쪽만 보입니다(모두 ${total}쪽).` : ''
}

/** <img>로 그릴 SVG 주소. img로 그리면 SVG 안의 글·링크가 화면을 건드리지 못한다. */
export function svgDataUrl(svg: string): string {
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)
}

/** 견본으로 받을 수 있는 파일인가. 문제가 있으면 쉬운 말, 없으면 null. */
export function templateFileProblem(name: string, size: number): string | null {
  const lower = name.toLowerCase()
  if (!lower.endsWith('.hwpx') && !lower.endsWith('.hwp')) return '견본은 한글 파일(.hwpx 또는 .hwp)만 받습니다.'
  if (size > TEMPLATE_MAX_MB * 1024 * 1024) return `견본 파일이 ${TEMPLATE_MAX_MB}MB를 넘습니다.`
  return null
}

/** 미리보기 머리 한 줄: 무엇으로 그렸는지. */
export function sourceText(r: { template: boolean } | null, uploadName: string | null, draft: boolean): string {
  if (uploadName) return `올린 견본 '${uploadName}'${josaRo(uploadName)} 그렸습니다(아직 저장 안 함).`
  const base = r?.template ? '이 묶음의 견본 서식으로 그렸습니다.' : '견본이 없어 기본 서식으로 그렸습니다.'
  return draft ? `${base} 저장하지 않은 서식 규칙도 반영했습니다.` : base
}

/** 올린 견본으로 그리지 못했을 때 한 줄(그 견본은 뺐다). */
export function uploadFailText(name: string, reason: string): string {
  const r = reason.trim().replace(/[.。]$/, '')
  return `'${name}' 견본으로는 그리지 못해 뺐습니다. ${r}.`
}
