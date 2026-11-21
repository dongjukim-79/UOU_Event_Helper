// 행사 소개 페이지 화면(EventInfoPage.tsx)의 순수 계산 — node 시험(frontend/tests/eventpage.test.mjs)이 타입 지우기로 바로 읽는다.
// 값 import 없이 타입만 쓴다(node가 api.ts를 읽지 않게).
import type { EventPageInputs, EventPageNotice, PageStatus, PosterQrState, QrTarget } from '../../api'

export type Tab = 'intro' | 'directions' | 'notices' | 'scope' | 'preview' | 'publish'
/** 입력 오류가 있는 곳: 탭이거나 왼쪽 '첫 화면' 칸. */
export type FormPlace = Tab | 'basics'

export const PLACE_LABELS: Record<FormPlace, string> = {
  basics: '첫 화면',
  intro: '소개글',
  directions: '찾아오는 길',
  notices: '알림',
  scope: '공개 범위',
  preview: '미리보기',
  publish: '올리기',
}

/** 소개 페이지 상태 글(모집의 '접수 중' 대신 '공개 중'). 행사 화면 카드도 같은 글을 쓴다. */
export const EVENT_PAGE_STATUS_LABELS: Record<PageStatus, string> = {
  draft: '준비',
  test: '시험 중',
  open: '공개 중',
  closed: '닫힘(안내만)',
}

export function eventPageStatusTone(status: PageStatus): 'ok' | 'info' | 'plain' {
  return status === 'open' ? 'ok' : status === 'test' ? 'info' : 'plain'
}

/** 비었거나 https:// 로 시작하는 주소만(javascript:·data:·http: 막음, 4-1). */
export function isHttpsOrEmpty(u: string): boolean {
  const t = u.trim()
  return !t || /^https:\/\/[^\s<>"']+$/i.test(t)
}

export interface FormError {
  place: FormPlace
  /** 누르면 초점을 줄 칸의 id(없으면 탭만 옮긴다). */
  field: string | null
  text: string
}

/** 글을 아직 쓰지 않은 알림(새로 더한 빈 줄) — 저장할 때 빼고, 오류로 세지 않는다. */
export function isBlankNotice(n: { text: string }): boolean {
  return !n.text.trim()
}

/** 입력 오류(서버가 다시 본다). 칸 id는 화면의 `${idBase}-…` 규칙을 따른다. */
export function eventFormErrors(inp: EventPageInputs, idBase: string): FormError[] {
  const out: FormError[] = []
  const add = (place: FormPlace, field: string | null, text: string) => out.push({ place, field: field && `${idBase}-${field}`, text })
  if (!isHttpsOrEmpty(inp.apply_url)) add('basics', 'apply', '외부 신청 주소는 https:// 로 시작해야 합니다.')
  if (!isHttpsOrEmpty(inp.directions.map_url)) add('directions', 'd-map', '지도 주소는 https:// 로 시작해야 합니다.')
  inp.directions.links.forEach((l, i) => {
    if (!l.name.trim() || !l.url.trim()) add('directions', `link-${i}-${l.name.trim() ? 'url' : 'name'}`, `링크 ${i + 1}의 이름과 주소를 모두 쓰세요.`)
    else if (!isHttpsOrEmpty(l.url)) add('directions', `link-${i}-url`, `링크 ${i + 1}의 주소는 https:// 로 시작해야 합니다.`)
  })
  inp.notices.forEach((n, i) => {
    if (isBlankNotice(n)) return
    if (!/^\d{4}-\d{2}-\d{2}$/.test(n.date)) add('notices', `notice-${i}-date`, `알림 ${i + 1}의 날짜를 고르세요.`)
  })
  if (inp.event_status !== '정상' && !inp.status_note.trim())
    add('scope', 'note', `행사 ${inp.event_status} 안내 한 줄을 쓰세요(예: 일정은 추후 안내드립니다).`)
  if (!isHttpsOrEmpty(inp.export_base_url)) add('publish', 'base', '올린 주소(HTML 판)는 https:// 로 시작해야 합니다.')
  return out
}

/** 오류 한 줄: 앞에 [탭 이름]을 붙인다. */
export function formErrorText(e: FormError): string {
  return `[${PLACE_LABELS[e.place]}] ${e.text}`
}

/** 저장 본문: 앞뒤 빈칸을 걷고, 글을 쓰지 않은 알림은 뺀다. */
export function cleanInputs(inp: EventPageInputs): EventPageInputs {
  const d = inp.directions
  return {
    ...inp,
    headline: inp.headline.trim(),
    fee: inp.fee.trim(),
    apply_url: inp.apply_url.trim(),
    status_note: inp.status_note.trim(),
    export_base_url: inp.export_base_url.trim(),
    directions: {
      ...d,
      address: d.address.trim(),
      map_url: d.map_url.trim(),
      parking: d.parking.trim(),
      transit: d.transit.trim(),
      arrive_by: d.arrive_by.trim(),
      bring: d.bring.trim(),
      etc: d.etc.trim(),
      links: d.links.map((l) => ({ name: l.name.trim(), url: l.url.trim() })),
    },
    notices: inp.notices.filter((n) => !isBlankNotice(n)).map((n) => ({ ...n, text: n.text.trim() })),
  }
}

/** 새 알림은 맨 아래에 더한다(있던 알림 번호가 밀리지 않게). */
export function addBlankNotice(list: EventPageNotice[], today: string): EventPageNotice[] {
  return [...list, { date: today, text: '' }]
}

/**
 * 포스터 QR 카드의 상태 경고.
 * - 'not_open': 시험 중이고 포스터 QR이 웹 앱판 소개 주소 — QR로 들어오면 '시험 중' 띠가 보인다.
 * - 'closed': 닫은 페이지를 가리킴 — QR로 들어오면 안내만 화면.
 * - 'stale': 소개 주소이긴 하지만 지금 QR이 가리켜야 할 주소(새 주소·고른 판)와 다르다.
 */
export type PosterCaution = 'not_open' | 'closed' | 'stale' | null

export function posterCaution(st: PosterQrState, status: PageStatus, qrTarget: QrTarget): PosterCaution {
  if (st === 'stale') return 'stale'
  if (st !== 'event_page') return null
  if (status === 'closed') return 'closed'
  if (status === 'test' && qrTarget === 'webapp') return 'not_open'
  return null
}

/** 외부 주소 옮기기 확인 창의 설명 — 모집 페이지가 연결된 행사면 주소는 어디에도 남지 않는다(서버가 외부 신청 주소에 적지 않음). */
export function externalMoveText(recruitLinked: boolean): string {
  return recruitLinked
    ? '이 행사는 모집 페이지가 있어 소개 페이지의 [신청하기]는 모집 페이지로 갑니다. 포스터 QR에 있던 기존 주소는 버려지고, 포스터 QR은 소개 주소로 바뀝니다.'
    : '포스터 QR에 있던 바깥 신청 주소를 소개 페이지의 ‘외부 신청 주소’에 적고, 포스터 QR은 소개 주소로 바꿉니다.'
}

/** 앱 안 이동을 막을지 볼 링크 주소(HashRouter: '#/…'). 이 화면 안 링크·새 창·내려받기는 막지 않는다. */
export function leaveTarget(href: string | null, target: string | null, download: boolean, currentHash: string): string | null {
  if (!href || download || (target && target !== '_self')) return null
  if (!href.startsWith('#/')) return null
  const to = href.slice(1)
  const cur = currentHash.startsWith('#') ? currentHash.slice(1) : currentHash
  return to === cur ? null : to
}
