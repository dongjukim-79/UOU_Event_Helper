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

/**
 * [닫기] 확인 창: 닫은 뒤 참석자에게 보이는 안내 문구(웹 앱 Page.html infoEndedText·HTML 판 ended_text와 같은 말).
 * 정상이면 행사가 끝났는지에 따라 둘로 나뉘므로 두 줄을 보인다(when: 언제 그 문구인지, 한 줄뿐이면 '').
 */
export function closedNoticeLines(eventStatus: EventPageInputs['event_status']): Array<{ when: string; text: string }> {
  if (eventStatus === '취소') return [{ when: '', text: '이 행사는 취소되었습니다.' }]
  if (eventStatus === '연기') return [{ when: '', text: '이 행사는 일정이 연기되었습니다. 새 일정은 추후 안내합니다.' }]
  return [
    { when: '행사가 끝나기 전', text: '지금은 이 행사 안내를 잠시 닫았습니다. 다시 열면 같은 주소에서 볼 수 있습니다.' },
    { when: '행사가 끝난 뒤', text: '이 행사 안내는 종료되었습니다.' },
  ]
}

/** 이 화면 안에서 고칠 곳(탭·칸) 또는 행사 기본정보 화면에서 고칠 것. */
export type FindingSpot = { place: FormPlace; field: string | null } | { basicsPage: true }

/** 찾아오는 길 칸 이름(서버 event_page_intro._DIRECTION_LABELS) → 칸 id 꼬리. */
const DIRECTION_FIELDS: Record<string, string> = {
  주소: 'address',
  주차: 'parking',
  대중교통: 'transit',
  도착: 'arrive_by',
  준비물: 'bring',
  기타: 'etc',
}

/**
 * 검사 판 한 줄(서버 gate_findings) → 고칠 곳. 서버가 붙이는 칸 이름 머리('한 줄 요약 · ', '찾아오는 길 주차 · ',
 * '알림 2 · ', '식순 순서명 · ' 등)와 종류로 찾는다. 모르면 null(누를 수 없는 줄).
 * 식순·대상·문의처(주관 부서)·식순 줄 수는 이 화면이 아니라 행사 기본정보에서 고친다.
 */
export function findingSpot(f: { kind: string; message: string }, idBase: string): FindingSpot | null {
  const m = (f.message ?? '').trim()
  const at = (place: FormPlace, field: string | null): FindingSpot => ({ place, field: field && `${idBase}-${field}` })
  if (m.startsWith('한 줄 요약 ·')) return at('basics', 'headline')
  if (m.startsWith('소개글')) return at('intro', 'intro-draft')
  if (m.startsWith('비용 ·')) return at('basics', 'fee')
  if (m.startsWith('상태 한 줄 ·') || m.startsWith('행사 상태가')) return at('scope', 'note')
  const notice = /^알림 (\d+) ·/.exec(m)
  if (notice) return at('notices', `notice-${Number(notice[1]) - 1}-text`)
  const dir = /^찾아오는 길 (\S+) ·/.exec(m)
  if (dir) return at('directions', DIRECTION_FIELDS[dir[1]] ? `d-${DIRECTION_FIELDS[dir[1]]}` : null)
  if (m.includes('지도 주소')) return at('directions', 'd-map')
  if (m.startsWith('식순') || m.startsWith('대상 ·') || f.kind === '문의처') return { basicsPage: true }
  // '접수 기간' 종류에는 모집 페이지 [접수 닫기] 권유도 있다 — 마지막 공개 시각 줄만 그 칸으로
  if (f.kind === '접수 기간' && m.includes('마지막 시각')) return at('basics', 'until')
  if (m.startsWith('신청 주소가 없습니다')) return at('basics', 'apply')
  if (f.kind === '동의') return at('scope', null)
  if (f.kind === '시험 제출' || f.kind === '웹 앱' || f.kind === 'QR' || f.kind === 'QR 토큰') return at('publish', null)
  return null
}

/**
 * 올리기 관문 오류 문구 → 이 화면에서 고칠 칸(그 칸으로 가기 단추용). 기본정보에서 고칠 것·모르는 것은 null.
 */
export function gateField(message: string | null | undefined, idBase: string): { place: FormPlace; field: string | null } | null {
  const spot = findingSpot({ kind: '', message: message ?? '' }, idBase)
  return spot && 'place' in spot ? spot : null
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
