// 설정 화면의 7단계 칸(stage7-design 6-3·6-5). SettingsPage가 모듈이 열렸을 때만 그린다.
// - '기능 요청 받는 곳'(동료 PC, feature_request): 요청 받는 곳 코드 붙여 넣기 → PUT /api/requests/connection.
//   화면은 저장 여부·요청자 번호만 보인다. 코드 입력 칸은 보내자마자 비우고, 코드·토큰 원문을 다시 보이지 않는다.
// - '요청함(관리자)'(관리자 PC, feature_inbox): 관리 열쇠 저장 여부 · 요청함 주소 · 이슈 저장소 · '관리자 화면 보기' ·
//   [연결 시험] · [스크립트 복사]. 열쇠 만들기·넣기는 요청함 화면(/requests/admin)에서.
// 둘 다 전용 경로로 따로 저장한다 — 저장 응답을 onSaved로 넘겨 [설정 저장]이 옛 feature_requests로 덮지 않게 한다.
// 1.8: 요청함 관리자 칸은 설정 화면 고급에서 요청함 화면(관리 열쇠가 있을 때만 보임) 안으로 옮긴다 — 그때는 inInbox로
//   '요청함 화면에서 합니다' 안내와 '관리자 화면 보기' 스위치(이미 요청함 화면이다)를 숨긴다. 받는 방식은 그대로.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  copyText,
  INBOX_SCREEN_PATH,
  REQUESTS_SCREEN_PATH,
  type FRConnectionView,
  type FeatureRequestSettings,
  type InboxAdminCheck,
} from '../../api'
import { Badge } from '../../components'
import { Stage7Error } from './common'
import './stage7.css'

const EMPTY_FR: FeatureRequestSettings = { inbox_url: null, label: null, show_admin: false, inbox_admin_url: null, issue_repo: null }

/** 동료 PC — 요청 받는 곳 코드. */
export function RequestConnectionCard({
  value,
  onSaved,
}: {
  value: FeatureRequestSettings | undefined
  onSaved: () => void | Promise<void>
}) {
  const fr = value ?? EMPTY_FR
  const [code, setCode] = useState('')
  const [conn, setConn] = useState<FRConnectionView | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const connected = conn ? conn.connected : !!fr.inbox_url && !!fr.label

  const run = async (fn: () => Promise<FRConnectionView>) => {
    setBusy(true)
    setError(null)
    try {
      setConn(await fn())
      await onSaved()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  const connect = () => {
    const v = code.trim()
    setCode('') // 입력 칸에서 바로 지운다
    if (v) void run(() => api.connectRequests(v))
  }

  return (
    <section className="card" aria-labelledby="s-fr-conn-h">
      <h2 id="s-fr-conn-h">기능 요청 받는 곳</h2>
      <p className="small muted">
        관리자에게 받은 '요청 받는 곳 코드'를 붙여 넣으면 <Link to={REQUESTS_SCREEN_PATH}>기능 요청</Link> 탭에서 바로 보낼 수 있습니다. 코드는 이 PC 보안 저장소에만 둡니다.
      </p>
      <div className="s7-status small">
        {connected ? <Badge tone="ok">연결됨</Badge> : <Badge tone="plain">연결 안 됨</Badge>}
        {(conn?.label ?? fr.label) && <span>요청자 번호 {conn?.label ?? fr.label}</span>}
        {conn && !conn.token_saved && conn.connected === false && conn.token_error && (
          <span className="error-text">{conn.token_error}</span>
        )}
      </div>
      <label className="s7-field">
        <span className="small">요청 받는 곳 코드</span>
        <input
          type="password"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          autoComplete="off"
          spellCheck={false}
          placeholder={connected ? '새 코드로 바꿀 때만 넣으세요' : '관리자에게 받은 코드'}
        />
      </label>
      <div className="row-gap wrap">
        <button type="button" disabled={busy || !code.trim()} onClick={connect}>
          {connected ? '새 코드로 바꾸기' : '연결'}
        </button>
        {connected && (
          <button type="button" className="secondary" disabled={busy} onClick={() => void run(() => api.disconnectRequests())}>
            연결 끊기
          </button>
        )}
      </div>
      <Stage7Error error={error} what="기능 요청 받는 곳" />
    </section>
  )
}

/** 관리자 PC — 요청함 주소·이슈 저장소·'관리자 화면 보기'·연결 시험·스크립트 복사. */
export function InboxAdminSettingsCard({
  value,
  onSaved,
  inInbox = false,
}: {
  value: FeatureRequestSettings | undefined
  onSaved: (fr: FeatureRequestSettings) => void
  /** 요청함 화면 안에 그릴 때(1.8) — 요청함 화면 안내·'관리자 화면 보기'를 숨긴다. */
  inInbox?: boolean
}) {
  const fr = value ?? EMPTY_FR
  const [url, setUrl] = useState(fr.inbox_admin_url ?? '')
  const [repo, setRepo] = useState(fr.issue_repo ?? '')
  const [check, setCheck] = useState<InboxAdminCheck | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState<string | null>(null)
  const dirty = url.trim() !== (fr.inbox_admin_url ?? '') || repo.trim() !== (fr.issue_repo ?? '')

  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    setCopied(null)
    try {
      await fn()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  const save = (patch: { inbox_admin_url?: string; issue_repo?: string; show_admin?: boolean }) =>
    act(async () => {
      const next = await api.putInboxSettings(patch)
      setUrl(next.inbox_admin_url ?? '')
      setRepo(next.issue_repo ?? '')
      onSaved(next)
    })
  const runCheck = () => act(async () => setCheck(await api.inboxCheck()))
  const copyScript = () =>
    act(async () => {
      const s = await api.getInboxScript()
      const code = s.files['Code.gs'] ?? ''
      setCopied((await copyText(code)) ? `Code.gs(판 ${s.script_version})를 복사했습니다.` : '복사하지 못했습니다. 요청함 화면에서 다시 하세요.')
    })

  return (
    <section className="card" aria-labelledby="s-fr-admin-h">
      <h2 id="s-fr-admin-h">{inInbox ? '요청함 설정' : '요청함(관리자)'}</h2>
      {inInbox ? (
        <p className="small muted">요청함 주소를 넣고 [연결 시험]을 누르세요. 이 칸은 관리 열쇠가 있는 PC에서만 보입니다.</p>
      ) : (
        <p className="small muted">
          관리 열쇠가 이 PC 보안 저장소에 있는 사람이 관리자입니다. 열쇠 만들기·넣기와 동료 코드는 <Link to={INBOX_SCREEN_PATH}>요청함</Link> 화면에서 합니다.
        </p>
      )}
      {check && (
        <div className="s7-status small" role="status">
          {check.key_saved ? <Badge tone="ok">관리 열쇠 있음</Badge> : <Badge tone="warn">관리 열쇠 없음</Badge>}
          {check.reachable === true && <Badge tone="ok">요청함 응답함</Badge>}
          {check.reachable === false && <Badge tone="danger">요청함에 닿지 않음</Badge>}
          {check.version_ok === false && <Badge tone="warn">스크립트 갱신 필요</Badge>}
          <Badge tone="plain">{check.consent_state}</Badge>
          {check.error && <span className="error-text">{check.error}</span>}
        </div>
      )}
      <label className="s7-field">
        <span className="small">요청함 주소(구글에서 배포한 웹 앱 주소)</span>
        <input type="url" value={url} onChange={(e) => setUrl(e.target.value)} autoComplete="off" spellCheck={false} />
      </label>
      <label className="s7-field">
        <span className="small">개발 이슈 저장소(선택 — 예: 부서이름/행사도우미)</span>
        <input type="text" value={repo} onChange={(e) => setRepo(e.target.value)} autoComplete="off" spellCheck={false} />
      </label>
      {!inInbox && (
        <label className="check">
          <input type="checkbox" checked={fr.show_admin} disabled={busy} onChange={(e) => void save({ show_admin: e.target.checked })} />{' '}
          관리자 화면 보기(상단 메뉴에 '요청함') <span className="small muted">— 화면 묶음일 뿐 권한이 아닙니다</span>
        </label>
      )}
      <div className="row-gap wrap">
        <button type="button" disabled={busy || !dirty} onClick={() => void save({ inbox_admin_url: url.trim(), issue_repo: repo.trim() })}>
          저장
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void runCheck()}>
          연결 시험
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void copyScript()}>
          스크립트 복사
        </button>
      </div>
      {copied && <p className="small" role="status">{copied}</p>}
      <Stage7Error error={error} what="요청함" />
    </section>
  )
}
