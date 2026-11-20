// 기능 요청 탭으로 넘기는 것(화면 갈래 A, docs/stage7-design.md 3-3-3).
// - 본문 초안 넘기기: 회고의 [기능 요청으로 보내기] 등은 navigate(REQUESTS_SCREEN_PATH, { state: requestDraftState(글) })로
//   요청 탭을 연다. 요청 탭은 그 글을 본문 칸에 넣기만 하고(보내지 않음) 사람이 고친 뒤 보낸다. 행사 이름은 넣지 않는다.
// - 상황 정보의 '화면 경로 틀': 요청 탭으로 오기 직전 화면의 경로를 틀로만(행사 id → ':id', S17) 메모리에 둔다.
//   원래 경로·행사 id는 남기지 않는다. 브라우저 저장소·주소에 두지 않는다.
import { REQUESTS_SCREEN_PATH, routeTemplate } from '../../api'

export { draftFromState, moduleFromRoute, REQUEST_DRAFT_STATE_KEY, requestDraftState } from './frScreenLogic'

// ---- 직전 화면 경로 틀 -----------------------------------------------------------------

let lastRoute: string | null = null
let currentRoute: string | null = null

function hashPath(): string {
  if (typeof window === 'undefined') return '/'
  return window.location.hash.replace(/^#/, '') || '/'
}

function note(): void {
  const t = routeTemplate(hashPath())
  if (t === currentRoute) return
  // 요청 탭·요청함 화면 자신은 '직전 화면'으로 치지 않는다
  if (currentRoute && !currentRoute.startsWith(REQUESTS_SCREEN_PATH)) lastRoute = currentRoute
  currentRoute = t
}

if (typeof window !== 'undefined') {
  note()
  // 주소창에서 바꾼 경우만 hashchange가 온다. 앱 안 이동(HashRouter는 history.pushState)은 hashchange를 일으키지
  // 않으므로 App이 위치가 바뀔 때마다 noteRoute()를 부른다(useLocation 효과)
  window.addEventListener('hashchange', note)
  window.addEventListener('popstate', note)
}

/** 화면 위치가 바뀔 때 부른다(App의 useLocation 효과). 지금 경로 틀을 적고, 그 전 것을 '직전 화면'으로 둔다. */
export function noteRoute(): void {
  note()
}

/** 요청 탭을 열기 직전 화면의 경로 틀. 앱을 요청 탭에서 바로 열었으면 null. */
export function previousRouteTemplate(): string | null {
  note()
  return lastRoute
}
