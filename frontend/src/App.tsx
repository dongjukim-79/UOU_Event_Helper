import { useCallback, useEffect, useState } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import {
  api,
  appModuleOpen,
  errorMessage,
  FEATURE_INBOX_MODULE,
  isSessionExpired,
  FEATURE_REQUEST_MODULE,
  INBOX_SCREEN_PATH,
  REQUESTS_SCREEN_PATH,
  showInboxMenu,
  type ModuleView,
  type SettingsView,
} from './api'
import { ErrorBox } from './components'
import { AiStatusChip } from './components/AiStatusChip'
import SetupPage from './pages/SetupPage'
import EventListPage from './pages/EventListPage'
import EventFormPage from './pages/EventFormPage'
import EventPage from './pages/EventPage'
import SettingsPage from './pages/SettingsPage'
import DocPage from './pages/DocPage'
import BundlesPage from './pages/BundlesPage'
// 3단계 화면(stage3-design 7-3). 갈래 A: 명단·개인정보 / 갈래 B: 인쇄·자리배치·주차·안내·설정 > 주차
import RosterPage from './pages/stage3/RosterPage'
import PrivacyPage from './pages/stage3/PrivacyPage'
import PrintPage from './pages/stage3/PrintPage'
import SeatingPage from './pages/stage3/SeatingPage'
import ParkingPage from './pages/stage3/ParkingPage'
import NoticePage from './pages/stage3/NoticePage'
import ParkingSettingsPage from './pages/stage3/ParkingSettingsPage'
// 4단계 화면(stage4-design 7-3). 홍보물 4모듈(포스터, 현수막·배너, 안내 표시판, 진행 슬라이드)은 한 라우트에서 모듈로 고른다
import PromoPage from './pages/stage4/PromoPage'
// 5단계 화면(stage5-design 7-3). 참석자 페이지 3모듈(모집·전자서명·만족도)은 한 라우트에서 모듈로 고른다.
// 갈래 A: 설정·설치 안내 + 모집 / 갈래 B: 만족도 + 전자서명·출석 반영
import AttendeePage from './pages/stage5/AttendeePage'
import AttendeeSettingsPage from './pages/stage5/AttendeeSettingsPage'
// 6단계 화면(stage6-design 7-3). 회계 모듈(영수증 인식)은 /events/:id/accounting/:module 한 라우트로 연다.
import AccountingPage from './pages/stage6/AccountingPage'
// 7단계 화면(stage7-design 6-3). 결과보고는 문서 화면(/events/:id/docs/report → DocPage가 ReportPage로)이 연다.
// 갈래 A: 기능 요청 탭 /requests + 요청함 /requests/admin(상단 메뉴, scope 'app') / 갈래 B: 회고 /events/:id/retro·결과보고·지난 회고 카드
import RequestsPage from './pages/stage7/RequestsPage'
import { noteRoute } from './pages/stage7/requestDraft'
import InboxPage from './pages/stage7/InboxPage'
import RetroPage from './pages/stage7/RetroPage'

export default function App() {
  const [view, setView] = useState<SettingsView | null>(null)
  const [error, setError] = useState<string | null>(null)
  // 접속 확인이 끊긴 오류는 [다시 시도]로 풀리지 않는다 — 단추 대신 다시 여는 방법만 보인다
  const [sessionLost, setSessionLost] = useState(false)
  const location = useLocation()
  // 기능 요청 상황 정보의 '직전 화면 경로 틀' — 앱 안 이동(pushState)마다 적는다(hashchange는 오지 않음)
  useEffect(() => {
    noteRoute()
  }, [location.pathname])

  const reload = useCallback(async () => {
    setError(null)
    setSessionLost(false)
    try {
      setView(await api.getSettings())
    } catch (e) {
      setError(errorMessage(e))
      setSessionLost(isSessionExpired(e))
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  // 7단계 상단 메뉴(scope 'app' 모듈 — 단계 공개와 따로 열림, stage7-design 6-1). 설정을 저장하면('미리 써 보기') 다시 읽는다
  const [modules, setModules] = useState<ModuleView[]>([])
  const ready = !!view && !view.needs_setup
  useEffect(() => {
    if (!ready) return
    let alive = true
    api
      .getModules()
      .then((ms) => {
        if (alive) setModules(ms)
      })
      .catch(() => {
        if (alive) setModules([])
      })
    return () => {
      alive = false
    }
  }, [ready, view])
  const requestsOpen = appModuleOpen(modules, FEATURE_REQUEST_MODULE)
  const inboxOpen = appModuleOpen(modules, FEATURE_INBOX_MODULE)
  const showAdmin = !!view?.settings.feature_requests?.show_admin
  // '요청함' 메뉴: '관리자 화면 보기'를 켰거나 이 PC에 관리 열쇠가 있을 때(경계가 아니다, S15).
  // 스위치가 꺼져 있을 때만 앱을 열 때 한 번 열쇠 유무를 묻는다(열쇠 원문은 오지 않음)
  const [inboxKey, setInboxKey] = useState<boolean | null>(null)
  // 스위치를 켜 둔 사이 열쇠를 만들거나 지웠을 수 있다 — 켜면 답을 버려 두고, 끄면 다시 묻는다
  useEffect(() => {
    if (showAdmin) setInboxKey(null)
  }, [showAdmin])
  useEffect(() => {
    if (!inboxOpen || showAdmin || inboxKey !== null) return
    let alive = true
    api
      .inboxCheck()
      .then((c) => {
        if (alive) setInboxKey(c.key_saved)
      })
      .catch(() => {
        if (alive) setInboxKey(false)
      })
    return () => {
      alive = false
    }
  }, [inboxOpen, showAdmin, inboxKey])
  const inboxMenu = inboxOpen && showInboxMenu(view?.settings.feature_requests, inboxKey)

  const onSetup = location.pathname === '/setup'
  // 행사 화면(#/events/:id)·수정 화면(#/events/:id/edit)·문서 화면(#/events/:id/docs/:module)과
  // 3단계 화면(roster·print/:module·seating·parking·notice·privacy)과 4단계 홍보물(promo/:module)·
  // 5단계 참석자 페이지(pages/:module)·6단계 회계 화면(accounting/:module)·7단계 회고(retro)도 '행사 목록' 영역으로 본다.
  const inList =
    location.pathname === '/' ||
    /^\/events\/(?!new$)[^/]+(\/edit|\/docs\/[^/]+|\/print\/[^/]+|\/promo\/[^/]+|\/pages\/[^/]+|\/accounting\/[^/]+|\/(roster|seating|parking|notice|privacy|retro))?$/.test(location.pathname)

  return (
    <div className="app">
      {/* 학교 홈페이지의 상단 메뉴·푸터는 흉내 내지 않는다(DESIGN-UOU.md). 시그니처 + 앱 이름만. */}
      <header className="topbar">
        <span className="brand">
          <img className="brand-signature" src="/brand/uou-signature-uou-horizontal.svg" alt="울산대학교" width={150} height={30} />
          <span className="brand-name">행사도우미</span>
        </span>
        {view && !view.needs_setup && (
          <nav aria-label="주 메뉴">
            <Link to="/" className={inList ? 'active' : undefined} aria-current={inList ? 'page' : undefined}>
              행사 목록
            </Link>
            <NavLink to="/events/new">새 행사</NavLink>
            <NavLink to="/bundles">양식 묶음</NavLink>
            {requestsOpen && (
              <NavLink to={REQUESTS_SCREEN_PATH} end>
                기능 요청
              </NavLink>
            )}
            {inboxMenu && <NavLink to={INBOX_SCREEN_PATH}>요청함</NavLink>}
            <NavLink to="/settings">설정</NavLink>
          </nav>
        )}
        {/* AI 상태 칩 하나(준비됨·확인 필요·진행 중 N건) — 누르면 설정의 AI 칸 */}
        {view && !view.needs_setup && <AiStatusChip refreshKey={view} />}
      </header>
      <main className="content">
        {error && (
          <ErrorBox message={error}>
            {!sessionLost && (
              <button type="button" onClick={() => void reload()}>
                다시 시도
              </button>
            )}
          </ErrorBox>
        )}
        {!error && !view && <p className="muted">불러오는 중…</p>}
        {view && (
          <Routes>
            <Route path="/setup" element={<SetupPage view={view} onDone={reload} />} />
            {view.needs_setup && !onSetup ? (
              <Route path="*" element={<Navigate to="/setup" replace />} />
            ) : (
              <>
                <Route path="/" element={<EventListPage />} />
                <Route path="/events/new" element={<EventFormPage />} />
                <Route path="/events/:id/edit" element={<EventFormPage />} />
                <Route path="/events/:id" element={<EventPage />} />
                <Route path="/events/:id/docs/:module" element={<DocPage />} />
                <Route path="/events/:id/roster" element={<RosterPage />} />
                <Route path="/events/:id/print/:module" element={<PrintPage />} />
                <Route path="/events/:id/seating" element={<SeatingPage />} />
                <Route path="/events/:id/parking" element={<ParkingPage />} />
                <Route path="/events/:id/notice" element={<NoticePage />} />
                <Route path="/events/:id/privacy" element={<PrivacyPage />} />
                <Route path="/events/:id/promo/:module" element={<PromoPage />} />
                <Route path="/events/:id/pages/:module" element={<AttendeePage />} />
                <Route path="/events/:id/accounting/:module" element={<AccountingPage />} />
                <Route path="/events/:id/retro" element={<RetroPage />} />
                <Route path="/bundles" element={<BundlesPage />} />
                <Route path="/bundles/:bid" element={<BundlesPage />} />
                <Route path="/settings" element={<SettingsPage onSaved={setView} />} />
                <Route path="/settings/parking" element={<ParkingSettingsPage />} />
                <Route path="/settings/attendee-pages" element={<AttendeeSettingsPage />} />
                <Route path="/requests" element={<RequestsPage />} />
                <Route path="/requests/admin" element={<InboxPage />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </>
            )}
          </Routes>
        )}
      </main>
    </div>
  )
}
