// 요청함 /requests/admin (docs/stage7-design.md 3-3-4~3-3-7·6-3, 화면 갈래 A). 상단 메뉴 '요청함'(관리 열쇠가 있거나 '관리자 화면 보기').
// 설치 안내(동의 대신 미리 알림) · 동료 코드 · 가져오기 · 분석 보고서(요청 표 기본) · (선택) 묶기 · 상태·답(저장 = 보냄) ·
// 이슈 초안([gh 명령 복사]는 파일 경로만 — 앱은 gh를 실행하지 않음) · 보관함 내보내기·가져오기.
// 관리자 = 이 PC 보안 저장소에 관리 열쇠가 있는 사람(S15). 열쇠가 없으면 설치 안내만 — 관리자 API는 409 inbox_key.
// 관리 열쇠·동료 코드 원문은 만들기 응답에 한 번만 온다(OnceSecretBox). 요청 원문·AI 요약은 글자로만(S18).
// 1.8: 요청함 주소·이슈 저장소 칸(InboxAdminSettingsCard)은 설정 화면이 아니라 여기, 관리 열쇠가 있을 때만 보인다.
import { useState } from 'react'
import { api, type ColleagueView, type FeatureRequestSettings, type InboxAdminCheck, type SettingsView } from '../../api'
import { Badge } from '../../components'
import { useLoad } from '../stage3/common'
import { Stage7Error } from './common'
import { InboxAdminSettingsCard } from './FeatureRequestSettingsCard'
import { InboxColleagues } from './InboxColleagues'
import { InboxBox, InboxImport } from './InboxImport'
import { InboxReport } from './InboxReport'
import { InboxSetupGuide, KeyCreate, ScriptCopyButtons } from './InboxSetup'
import './stage7fr.css'

export default function InboxPage() {
  const check = useLoad<InboxAdminCheck>(() => api.inboxCheck(), [])
  const c = check.data
  const settings = useLoad<SettingsView>(() => api.getSettings(), [])
  const fr = settings.data?.settings.feature_requests
  const onSettingsSaved = (next: FeatureRequestSettings) => {
    if (settings.data) settings.setData({ ...settings.data, settings: { ...settings.data.settings, feature_requests: next } })
    void check.reload()
  }
  const [colleagues, setColleagues] = useState<ColleagueView[]>([])
  const [reportKey, setReportKey] = useState(0)
  const bump = () => setReportKey((k) => k + 1)
  const urlReady = !!c && (c.url_kind === 'exec' || c.url_kind === 'workspace')

  return (
    <div className="page s7-page">
      <div className="page-head">
        <div>
          <h1>요청함</h1>
          <p className="small muted">동료가 보낸 기능 요청을 가져와 AI로 분류하고, 상태·답을 돌려보냅니다.</p>
        </div>
        {c && (
          <div className="s7-status">
            <Badge tone="plain">{c.consent_state}</Badge>
            {c.key_saved ? <Badge tone="ok">관리 열쇠 있음</Badge> : <Badge tone="warn">관리 열쇠 없음</Badge>}
          </div>
        )}
      </div>
      {check.error ? <Stage7Error error={check.error} onRetry={() => void check.reload()} what="요청함" /> : null}
      {!c && !check.error && <p className="muted">불러오는 중…</p>}
      {c && (
        <>
          <section className="card" aria-labelledby="ib-check-h">
            <div className="page-head">
              <h2 id="ib-check-h">연결 상태</h2>
              <button type="button" className="secondary small-btn" disabled={check.loading} onClick={() => void check.reload()}>
                {check.loading ? '확인하는 중…' : '다시 확인'}
              </button>
            </div>
            <div className="s7-status small">
              <span>요청함 주소: {c.url_kind === 'none' ? '없음' : c.url_kind === 'other' ? '형식이 다름' : '있음'}</span>
              {c.reachable === true && <Badge tone="ok">응답함</Badge>}
              {c.reachable === false && <Badge tone="danger">닿지 않음</Badge>}
              {c.version_ok === true && <Badge tone="ok">스크립트 판 {c.script_version}</Badge>}
              {c.version_ok === false && <Badge tone="warn">스크립트 갱신 필요</Badge>}
              {c.trigger === false && <Badge tone="warn">정리 트리거 없음</Badge>}
              {c.rows != null && <span>시트 {c.rows}줄</span>}
              <span>AI {c.ai_available ? '쓸 수 있음' : '고르지 않음(요청 표만)'}</span>
              {c.issue_repo ? <span>이슈 저장소 {c.issue_repo}</span> : <span className="muted">이슈 저장소 없음</span>}
            </div>
            {c.key_error && <p className="small error-text">{c.key_error}</p>}
            {c.error && <p className="small error-text">{c.error}</p>}
            {c.version_ok === false && (
              <p className="small">
                새 원본을 붙여 넣고 다시 배포하세요(배포 관리 → 새 버전): <ScriptCopyButtons />
              </p>
            )}
            {c.key_saved && <p className="small muted">요청함 주소·이슈 저장소는 아래 '요청함 설정' 칸에서 고칩니다.</p>}
          </section>
          {!c.key_saved ? (
            <InboxSetupGuide check={c} onChanged={() => void check.reload()} />
          ) : (
            <>
              {settings.data && (
                <InboxAdminSettingsCard key={fr?.inbox_admin_url ?? ''} value={fr} onSaved={onSettingsSaved} inInbox />
              )}
              {settings.error ? <Stage7Error error={settings.error} onRetry={() => void settings.reload()} what="요청함 설정" /> : null}
              <InboxColleagues onChanged={setColleagues} reloadKey={reportKey} />
              <InboxImport colleagues={colleagues} urlReady={urlReady} onImported={bump} />
              <InboxReport aiAvailable={c.ai_available} reloadKey={reportKey} />
              <InboxBox onImported={bump} />
              <section className="card" aria-labelledby="ib-key-h">
                <h2 id="ib-key-h">관리 열쇠</h2>
                <p className="small muted">
                  열쇠는 이 PC 보안 저장소에만 있습니다. 새어 나갔다고 생각되면 바꾸세요 — 요청함의 ADMIN_KEY도 함께 바뀌고 새 열쇠는 한 번만 보입니다.
                </p>
                <KeyCreate rotate onDone={() => void check.reload()} />
              </section>
            </>
          )}
        </>
      )}
    </div>
  )
}
