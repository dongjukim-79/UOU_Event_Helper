// 바뀜 항목(docs/changes-design.md 2장)의 화면 쪽 순수 계산 — 카드 문구 잇기, 띠 단추 고르기.
// 종류·문구·처방은 백엔드 app.changes가 완성해 낸다. 여기서는 문구를 감싸거나 처방을 다시 고르지 않는다.
// React에 기대지 않아 node로 바로 시험한다(frontend/tests/changes.test.mjs). 값 import는 하지 않는다(타입만).
import type { Changes, Remedy } from '../api'

/** 띠 단추 이름. */
export const REMEDY_LABELS: Record<Remedy, string> = {
  refill: '표 다시 채우기',
  regenerate: '다시 만들기',
  reexport: '다시 내보내기',
  reprint: '다시 출력',
  republish: '다시 올리기',
}

/** 카드 한 줄: 항목 문구를 그대로 ' · '로 잇는다. 여러 산출물이면 이어 붙이고 같은 문구는 한 번만. */
export function cardText(changes: Changes | null | undefined | Array<Changes | null | undefined>): string {
  const list = Array.isArray(changes) ? changes : [changes]
  const texts = list.flatMap((c) => (c ? c.items.map((i) => i.text) : []))
  return Array.from(new Set(texts)).join(' · ')
}

/** 띠를 그릴지 — 항목이나 안내 한 줄이 있을 때. */
export function hasChanges(changes: Changes | null | undefined): boolean {
  return !!changes && (changes.items.length > 0 || !!changes.note)
}

export interface BandButton {
  remedy: Remedy
  label: string
  partial: string | null // 일부만 푸는 처방이면 무엇이 풀리는지('예산만')
}

/**
 * 띠 단추: changes.remedies 중 화면에 처리 함수가 있는 것만, 받은 순서(무거운 순) 그대로.
 * missing은 처리 함수가 없는 처방 — 백엔드 처방 능력표와 화면이 어긋난 것이라 개발 중 알린다.
 */
export function bandButtons(
  changes: Changes,
  actions: Partial<Record<Remedy, unknown>>,
): { buttons: BandButton[]; missing: Remedy[] } {
  const buttons: BandButton[] = []
  const missing: Remedy[] = []
  for (const r of changes.remedies) {
    if (typeof actions[r] !== 'function') {
      missing.push(r)
      continue
    }
    buttons.push({ remedy: r, label: REMEDY_LABELS[r], partial: changes.partial[r] ?? null })
  }
  return { buttons, missing }
}

/**
 * 행사 화면에서 모듈을 '쓰는 모듈' 카드로 보일지. 고른 모듈은 늘. 고르지 않았어도 산출물(글 문서·홍보물 출력·올린
 * 참석자 페이지)이 있으면 보인다 — 접힘 안에 들어가면 바뀜 항목이 카드에 나오지 않아 '카드 = 띠'가 깨진다(11-8 검토 보완).
 * 글 문서는 만드는 중이어도 보인다.
 */
export function shownOnEvent(
  m: { screen: string | null | undefined; docScreen: boolean },
  s: { inUse: boolean; hasArtifact: boolean; hasJob: boolean },
): boolean {
  if (s.inUse) return true
  if (m.docScreen) return s.hasArtifact || s.hasJob
  return (m.screen === 'promo' || m.screen === 'attendee') && s.hasArtifact
}
