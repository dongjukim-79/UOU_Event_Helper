// 설정 > 주차 /settings/parking (stage3-design 7-3 9, 4-3·4-7) — 화면 갈래 B.
// 점검(ParkingCheck), 엔진 폴더·주소·창 없이 실행(Settings.engines — ...draft로 보내 모르는 값도 지킨다),
// nicepark 계정 저장·삭제(보안 저장소. 값은 돌려받지 않고 입력 칸은 저장 뒤 비운다),
// 로그인 세션 만들기(202 JobView kind parking_session, '@global' → 폴링)·지우기.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, api, errorMessage, isParkingBusy, type JobView, type Settings } from '../../api'
import { Badge, InfoBox } from '../../components'
import { useJob } from '../../hooks/useJob'
import { JobLine, LoadError, useLoad } from './common'
import './stage3.css'
import './screensB.css'

export default function ParkingSettingsPage() {
  const check = useLoad(() => api.parkingCheck(), [])
  const settings = useLoad(() => api.getSettings(), [])
  const ck = check.data

  return (
    <div className="page s3-page">
      <div className="page-head">
        <div>
          <p className="small s3-back">
            <Link to="/settings">← 설정</Link>
          </p>
          <h1>주차등록 설정</h1>
        </div>
      </div>
      <InfoBox>
        주차 등록은 설치된 주차 엔진(nicepark 자동화)을 이 앱이 불러서 합니다. 엔진 폴더는 고치지 않고 읽기만 합니다. 행사별 등록 기록은 행사 폴더의
        개인정보 하위 폴더에 따로 남습니다.
      </InfoBox>

      <section className="card" aria-labelledby="ps-ck-h">
        <div className="b-head-row">
          <h2 id="ps-ck-h">점검</h2>
          <button type="button" className="secondary small-btn" disabled={check.loading} onClick={() => void check.reload()}>
            {check.loading ? '점검 중…' : '다시 점검'}
          </button>
        </div>
        {check.error != null && <LoadError error={check.error} onRetry={() => void check.reload()} what="주차 설정" />}
        {ck && (
          <>
            <dl className="b-dl">
              <dt>엔진</dt>
              <dd>
                {ck.engine_found ? <Badge tone="ok">찾음</Badge> : <Badge tone="danger">없음</Badge>}{' '}
                {ck.engine_found && (ck.engine_verified ? <Badge tone="ok">확인한 판</Badge> : <Badge tone="warn">확인하지 않은 판</Badge>)}
                {ck.engine_sha256 && <span className="small muted"> {ck.engine_sha256.slice(0, 12)}…</span>}
              </dd>
              <dt>Node</dt>
              <dd>{ck.node ?? <Badge tone="danger">없음</Badge>}</dd>
              <dt>Playwright</dt>
              <dd>{ck.playwright ?? <Badge tone="danger">없음</Badge>}</dd>
              <dt>Chromium</dt>
              <dd>{ck.chromium ? <Badge tone="ok">있음</Badge> : <Badge tone="danger">없음</Badge>}</dd>
              <dt>로그인 세션</dt>
              <dd>{ck.session ? <Badge tone="ok">있음</Badge> : <Badge tone="warn">없음</Badge>}</dd>
              <dt>계정</dt>
              <dd>{ck.account_saved ? <Badge tone="ok">저장됨</Badge> : <Badge tone="plain">없음</Badge>}</dd>
              <dt>할인 종류</dt>
              <dd>{ck.discounts.length ? ck.discounts.join(', ') : '—'}</dd>
            </dl>
            {ck.problems.length > 0 ? (
              <ul className="small error-text">
                {ck.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            ) : (
              <p className="small">
                <Badge tone="ok">이상 없음</Badge>
              </p>
            )}
          </>
        )}
      </section>

      <EngineCard settings={settings.data?.settings ?? null} error={settings.error} onSaved={() => void Promise.all([settings.reload(), check.reload()])} />
      <AccountCard saved={!!ck?.account_saved} onChanged={() => void check.reload()} />
      <SessionCard hasSession={!!ck?.session} canStart={!!ck?.account_saved} onChanged={() => void check.reload()} />
    </div>
  )
}

function EngineCard({ settings, error, onSaved }: { settings: Settings | null; error: unknown; onSaved: () => void }) {
  const [dir, setDir] = useState('')
  const [url, setUrl] = useState('')
  const [headless, setHeadless] = useState(true)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    if (!settings) return
    setDir(settings.engines.parking_engine_dir ?? '')
    setUrl(settings.engines.parking_base_url ?? '')
    setHeadless(settings.engines.parking_headless ?? true)
  }, [settings])

  const save = async () => {
    if (!settings) return
    setBusy(true)
    setMsg(null)
    setErr(null)
    try {
      const engines = { ...settings.engines, parking_engine_dir: dir.trim() || null, parking_headless: headless }
      if (url.trim()) engines.parking_base_url = url.trim()
      await api.putSettings({ ...settings, engines })
      setMsg('저장했습니다. 점검을 다시 했습니다.')
      onSaved()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="ps-en-h">
      <h2 id="ps-en-h">엔진 폴더</h2>
      {error != null && <LoadError error={error} what="설정" />}
      <label>
        주차 엔진 폴더(안에 automation/nicepark.js가 있는 폴더)
        <input value={dir} onChange={(e) => setDir(e.target.value)} placeholder="예: C:\Users\나\Parking" spellCheck={false} />
      </label>
      <label>
        웹할인 주소(비우면 엔진 기본값)
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" spellCheck={false} />
      </label>
      <label className="check">
        <input type="checkbox" checked={headless} onChange={(e) => setHeadless(e.target.checked)} />
        등록 실행은 창 없이(문제가 생기면 끄고 창을 보며 확인)
      </label>
      <div className="b-save-line">
        <button type="button" disabled={busy || !settings} onClick={() => void save()}>
          {busy ? '저장 중…' : '저장'}
        </button>
        {msg && <span className="small muted">{msg}</span>}
        {err && <span className="small error-text">{err}</span>}
      </div>
    </section>
  )
}

function AccountCard({ saved, onChanged }: { saved: boolean; onChanged: () => void }) {
  const [id, setId] = useState('')
  const [pw, setPw] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const save = async () => {
    setBusy(true)
    setMsg(null)
    setErr(null)
    try {
      await api.saveParkingAccount({ id: id.trim(), pw })
      setId('')
      setPw('')
      setMsg('계정을 이 PC의 보안 저장소에 저장했습니다.')
      onChanged()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const remove = async () => {
    if (!window.confirm('저장한 주차 계정을 지울까요?')) return
    setBusy(true)
    setMsg(null)
    setErr(null)
    try {
      await api.deleteParkingAccount()
      setMsg('계정을 지웠습니다.')
      onChanged()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="ps-ac-h">
      <div className="b-head-row">
        <h2 id="ps-ac-h">nicepark 계정</h2>
        {saved ? <Badge tone="ok">저장됨</Badge> : <Badge tone="plain">없음</Badge>}
      </div>
      <p className="small muted">아이디·비밀번호는 이 PC의 보안 저장소에만 둡니다. 저장한 값은 화면에 다시 보이지 않습니다.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <div className="grid-2">
          <label>
            아이디
            <input value={id} onChange={(e) => setId(e.target.value)} autoComplete="off" spellCheck={false} />
          </label>
          <label>
            비밀번호
            <input type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" />
          </label>
        </div>
        <div className="row-gap wrap">
          <button type="submit" disabled={busy || !id.trim() || !pw}>
            {saved ? '계정 바꾸기' : '계정 저장'}
          </button>
          {saved && (
            <button type="button" className="danger" disabled={busy} onClick={() => void remove()}>
              계정 지우기
            </button>
          )}
        </div>
      </form>
      {msg && <p className="small muted">{msg}</p>}
      {err && <p className="small error-text">{err}</p>}
    </section>
  )
}

function SessionCard({ hasSession, canStart, onChanged }: { hasSession: boolean; canStart: boolean; onChanged: () => void }) {
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const { job, active, cancel, cancelling, error: pollError } = useJob(jobId, jobInitial, { onFinish: () => onChanged() })

  const explain = (e: unknown): string => {
    if (isParkingBusy(e)) return '주차 엔진이 다른 실행으로 바쁩니다. 끝난 뒤 다시 하세요.'
    if (e instanceof ApiError && e.code === 'engine') return `${e.message} — 위 엔진 폴더를 확인하세요.`
    return errorMessage(e)
  }

  const start = async () => {
    setBusy(true)
    setErr(null)
    try {
      const j = await api.startParkingSession()
      setJobInitial(j)
      setJobId(j.id)
    } catch (e) {
      setErr(explain(e))
    } finally {
      setBusy(false)
    }
  }
  const remove = async () => {
    if (!window.confirm('로그인 세션을 지울까요? 다음 실행 전에 다시 만들어야 합니다.')) return
    setBusy(true)
    setErr(null)
    try {
      await api.deleteParkingSession()
      onChanged()
    } catch (e) {
      setErr(explain(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="ps-se-h">
      <div className="b-head-row">
        <h2 id="ps-se-h">로그인 세션</h2>
        {hasSession ? <Badge tone="ok">있음</Badge> : <Badge tone="warn">없음</Badge>}
      </div>
      <p className="small muted">
        [세션 만들기]를 누르면 브라우저 창이 열리고 저장한 계정으로 로그인합니다. 보안 문자 등이 나오면 그 창에서 직접 마치세요. 세션은 앱 데이터 폴더에만
        남습니다.
      </p>
      <div className="row-gap wrap">
        <button type="button" disabled={busy || active || !canStart} onClick={() => void start()}>
          세션 만들기
        </button>
        {hasSession && (
          <button type="button" className="secondary" disabled={busy || active} onClick={() => void remove()}>
            세션 지우기
          </button>
        )}
      </div>
      {!canStart && <p className="small muted">계정을 먼저 저장하세요.</p>}
      <JobLine job={job} error={pollError ?? err} onCancel={() => void cancel()} cancelling={cancelling} />
    </section>
  )
}
