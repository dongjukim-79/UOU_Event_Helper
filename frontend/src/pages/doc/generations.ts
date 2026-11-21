// 생성 기록 고르기(글 문서 화면·결과보고 탭 공용). React·화면 부품에 기대지 않아 node로 바로 시험한다
// (backend/tests/test_doc_discarded_rewrite_screen.py → frontend/tests/docgen.test.mjs). 값 import는 하지 않는다(타입만).
import type { GenerationRecord } from '../../api'

/** 이 기록 자체가 버린 재작성본(보관만)인가. rejected_rewrite는 채택된 초안 기록에도 참이라 그것만으로는 못 가른다.
 * 새 기록은 discarded_rewrite로, 그 칸이 없는 옛 기록은 '같은 시각 rejected_rewrite 기록 가운데 뒤에 붙은 것'으로 본다
 * (보관본은 채택 기록 뒤에 meta.generations에 붙는다). */
export function isDiscardedRewrite(g: GenerationRecord, gens: GenerationRecord[]): boolean {
  if (typeof g.discarded_rewrite === 'boolean') return g.discarded_rewrite
  if (!g.rejected_rewrite) return false
  const i = gens.indexOf(g)
  return gens.some((o, j) => j < i && o.rejected_rewrite && o.created_at === g.created_at && typeof o.discarded_rewrite !== 'boolean')
}

/** 가장 최근 생성본(AI 또는 코드가 만든 예산표 — 새 생성본 알림에 쓴다). 사용자 수정본과 버린 재작성본은 뺀다
 * (버린 재작성본은 채택 판정 뒤에 보관되어 시각이 더 늦다 — generate.py). */
export function latestAiGeneration(gens: GenerationRecord[]): GenerationRecord | null {
  let best: GenerationRecord | null = null
  for (const g of gens)
    if (g.kind !== 'user' && !isDiscardedRewrite(g, gens) && (!best || g.created_at > best.created_at)) best = g
  return best
}

/** 바깥 Claude(MCP 커넥터) 출처 배지 문구. 앱이 쓴 생성본·사용자 수정본이면 null.
 * provider_id가 있으면 앱 공급자로 검토·재작성을 거친 것이다(docs/mcp-design.md 12장 4). 검토가 실패했으면 그대로 알린다. */
export function externalSourceLabel(g: Pick<GenerationRecord, 'kind' | 'provider_id' | 'review_failed'>): string | null {
  if (g.kind !== 'external') return null
  if (!g.provider_id) return '바깥 Claude 작성'
  return g.review_failed ? '바깥 Claude 작성 · 앱 검토 실패' : '바깥 Claude 작성 · 앱 검토 거침'
}
