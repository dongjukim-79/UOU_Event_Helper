// 화면 갈래 A(기능 요청 탭·요청함)의 순수 계산. React·화면 부품에 기대지 않아 node로 바로 시험한다
// (backend/tests/test_stage7_screens_a.py → frontend/tests/stage7fr.test.mjs). 값 import는 하지 않는다(타입만).
// 요청 글·답은 화면 상태에서만 다루고 여기서 저장하거나 기록하지 않는다.
import type { FRCheckView, FROrganized, FRStatus, InboxItemPatch, InboxItemRow, SentRequest } from '../../api'

// ---- 요청 탭으로 본문 초안 넘기기 -----------------------------------------------------------

/** location.state 키 — 요청 탭 본문 초안(회고의 [기능 요청으로 보내기] 등). */
export const REQUEST_DRAFT_STATE_KEY = 'frDraft'

/** 요청 탭으로 넘길 state. navigate(REQUESTS_SCREEN_PATH, { state: requestDraftState(글) }). 글은 사람이 쓴 초안이다. */
export function requestDraftState(text: string): Record<string, string> {
  return { [REQUEST_DRAFT_STATE_KEY]: text }
}

/** location.state에서 초안 글을 꺼낸다. 없거나 빈 글이면 null. */
export function draftFromState(state: unknown): string | null {
  if (!state || typeof state !== 'object') return null
  const v = (state as Record<string, unknown>)[REQUEST_DRAFT_STATE_KEY]
  return typeof v === 'string' && v.trim() ? v : null
}

/** 경로 틀에서 모듈 id를 짐작한다('/events/:id/docs/plan' → 'plan', '/events/:id/roster' → 'roster'). 목록에 있을 때만. */
export function moduleFromRoute(route: string | null, ids: Set<string>): string | null {
  if (!route) return null
  const m = /^\/events\/:id\/(?:docs\/|print\/)?([a-z0-9_]+)/.exec(route)
  return m && ids.has(m[1]) ? m[1] : null
}

/** 경로 틀 → 쉬운 화면 이름(미리보기·요청함에 보인다). nameOf는 모듈 id → 화면 이름(모르면 null). */
const FIXED_SCREENS: Record<string, string> = {
  '/': '행사 목록',
  '/setup': '처음 설정',
  '/events/new': '새 행사 만들기',
  '/events/:id': '행사 화면',
  '/events/:id/edit': '행사 기본정보 고치기',
  '/events/:id/roster': '명단',
  '/events/:id/seating': '자리 배치',
  '/events/:id/parking': '주차 등록',
  '/events/:id/notice': '안내문',
  '/events/:id/privacy': '개인정보 점검',
  '/events/:id/retro': '회고',
  '/bundles': '양식 묶음',
  '/settings': '설정',
  '/settings/parking': '주차 설정',
  '/settings/attendee-pages': '참석자 페이지 설정',
  '/requests': '기능 요청',
  '/requests/admin': '요청함',
}

export function screenLabel(route: string | null | undefined, nameOf: (id: string) => string | null = () => null): string {
  if (!route) return '—'
  const r = route.length > 1 ? route.replace(/\/+$/, '') : route
  if (FIXED_SCREENS[r]) return FIXED_SCREENS[r]
  if (/^\/bundles\/[^/]+$/.test(r)) return '양식 묶음'
  const m = /^\/events\/:id\/(docs|print|promo|pages|accounting)\/([a-z0-9_]+)$/.exec(r)
  if (m) {
    const name = nameOf(m[2])
    const what = { docs: '문서', print: '인쇄', promo: '홍보', pages: '참석자 페이지', accounting: '회계' }[m[1]] ?? '화면'
    return name ? `${name} ${what}` : `${what} 화면`
  }
  if (r.startsWith('/events/:id/')) return '행사 안의 화면'
  return '그 밖의 화면'
}

// ---- 요청 탭 ----------------------------------------------------------------------------------

/** 미리보기가 지금 글의 것이고, 막힘이 없고, 경고가 있으면 확인했을 때만 보내기·파일 내보내기. */
export function canSend(check: FRCheckView | null, fresh: boolean, confirmed: boolean): boolean {
  if (!check || !fresh || check.blocked) return false
  const hasWarn = check.hits.some((h) => h.level === 'warn')
  return !hasWarn || confirmed
}

/** 상태 → 배지 색. */
export function statusTone(s: string): 'ok' | 'warn' | 'plain' | 'info' {
  if (s === '채택' || s === '반영됨' || s === '답변') return 'ok'
  if (s === '보류' || s === '범위 밖' || s === '중복') return 'warn'
  if (s === '검토 중') return 'info'
  return 'plain'
}

/** 보낸 요청 — 새것이 위. */
export function sentNewestFirst(list: SentRequest[]): SentRequest[] {
  return [...list].sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0))
}

// ---- 요청함 요청 표 -----------------------------------------------------------------------------

export type ItemFilter = 'all' | 'open' | 'flag'

/** 주의 표시(주입 표시·종류 불일치·요약 실패·분석 실패). */
export function isFlagged(i: Pick<InboxItemRow, 'injection' | 'kind_mismatch' | 'summary_state'>): boolean {
  return i.injection || i.kind_mismatch || i.summary_state === 'summary_failed' || i.summary_state === 'failed'
}

/** 할 일이 남은 상태(접수·검토 중·채택·보류). */
export function isOpenStatus(s: string): boolean {
  return s === '접수' || s === '검토 중' || s === '채택' || s === '보류'
}

/** 거르고 받은 날 순으로. */
export function filterItems(items: InboxItemRow[], mode: ItemFilter): InboxItemRow[] {
  const all = [...items].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0))
  if (mode === 'open') return all.filter((i) => isOpenStatus(i.status))
  if (mode === 'flag') return all.filter(isFlagged)
  return all
}

/** 요청함에 아직 보내지 못한 상태·답 수(파일로 받은 것은 메일로 답하므로 뺀다). */
export function unpushedCount(items: Pick<InboxItemRow, 'source' | 'reply_pushed' | 'status' | 'reply'>[]): number {
  return items.filter((i) => i.source !== 'file' && !i.reply_pushed && (i.status !== '접수' || !!i.reply)).length
}

/** 이슈 초안을 만들 수 있는 상태. */
export function adoptable(status: string): boolean {
  return status === '채택' || status === '반영됨'
}

/** 이슈 번호 칸 → 숫자(비면 null). bad = 1 이상의 정수가 아님. */
export function parseIssueNo(text: string): { num: number | null; bad: boolean } {
  const t = text.trim()
  if (!t) return { num: null, bad: false }
  if (!/^[0-9]{1,9}$/.test(t)) return { num: null, bad: true }
  const n = Number(t)
  return n >= 1 ? { num: n, bad: false } : { num: null, bad: true }
}

export interface ItemEdit {
  status: string
  reply: string
  summary: string // 고친 요약(빈 글 = AI 요약으로 되돌림)
  issueNo: string
  blocksRelease: boolean
}

/** 편집 칸 첫 값. 요약 칸은 고친 요약일 때만 채운다. */
export function itemEditOf(i: InboxItemRow): ItemEdit {
  return {
    status: i.status,
    reply: i.reply,
    summary: i.summary_state === 'edited' ? i.summary : '',
    issueNo: i.issue_no != null ? String(i.issue_no) : '',
    blocksRelease: i.blocks_release,
  }
}

/**
 * 바뀐 칸만 담은 PATCH 본문. 상태·답은 함께 보낸다(op=reply가 둘 다 쓴다). 이슈 번호를 지우면 clear_issue_no.
 * 이슈 번호 칸이 숫자가 아니면 null(저장 막음).
 */
export function itemPatchOf(i: InboxItemRow, e: ItemEdit): InboxItemPatch | null {
  const orig = itemEditOf(i)
  const issue = parseIssueNo(e.issueNo)
  if (issue.bad) return null
  const p: InboxItemPatch = {}
  if (e.status !== orig.status || e.reply !== orig.reply) {
    p.status = e.status as InboxItemPatch['status']
    p.reply = e.reply
  }
  if (e.summary !== orig.summary) p.summary_edit = e.summary
  if (issue.num !== (i.issue_no ?? null)) {
    if (issue.num == null) p.clear_issue_no = true
    else p.issue_no = issue.num
  }
  if (e.blocksRelease !== orig.blocksRelease) p.blocks_release = e.blocksRelease
  return p
}

// ---- 1.8 보내는 쪽 [AI로 정리] ------------------------------------------------------------------

export type OrganizedTextKey = 'title' | 'problem' | 'wish' | 'steps' | 'screen'

/** 요청서 칸(화면 순서). 여러 줄 칸은 글 상자, 나머지는 한 줄 칸. 봉투 이름은 서버(organize.FIELDS)와 같다. */
export const ORGANIZED_FIELDS: { key: OrganizedTextKey; label: string; multiline: boolean }[] = [
  { key: 'title', label: '제목', multiline: false },
  { key: 'problem', label: '무엇이 불편한가', multiline: true },
  { key: 'wish', label: '바라는 것', multiline: true },
  { key: 'steps', label: '재현 순서', multiline: true },
  { key: 'screen', label: '관련 화면', multiline: false },
]

export const EMPTY_ORGANIZED: FROrganized = { title: '', problem: '', wish: '', steps: '', screen: '', kind_guess: null }

/** 글 칸이 모두 비었는가(종류 추정만 있으면 빈 것으로 본다 — 서버 organize.is_empty와 같다). */
export function isOrganizedEmpty(o: FROrganized | null | undefined): boolean {
  return !o || ORGANIZED_FIELDS.every((f) => !(o[f.key] ?? '').trim())
}

/** 보낼 때 넘길 요청서. 비었으면 null(원문만 보냄). */
export function organizedForSend(o: FROrganized | null | undefined): FROrganized | null {
  return o && !isOrganizedEmpty(o) ? o : null
}

// ---- 1.8 받는 쪽 판별 추천 -----------------------------------------------------------------------

export const VERDICT_LABELS: Record<string, string> = {
  fix: '고칠 만함',
  review: '검토 필요',
  hold: '보류',
  out_of_scope: '범위 밖',
  duplicate: '중복 추정',
}

export function verdictTone(v: string | null | undefined): 'ok' | 'warn' | 'plain' | 'info' {
  if (v === 'fix') return 'ok'
  if (v === 'review') return 'info'
  if (v === 'duplicate') return 'warn'
  return 'plain'
}

/** [추천대로 고르기] — 추천을 상태 칸에 넣기만 한다(저장은 관리자가 누른다). 모르는 추천이면 null. */
export function statusForVerdict(v: string | null | undefined): FRStatus | null {
  switch (v) {
    case 'fix':
      return '채택'
    case 'review':
      return '검토 중'
    case 'hold':
      return '보류'
    case 'out_of_scope':
      return '범위 밖'
    case 'duplicate':
      return '중복'
    default:
      return null
  }
}
