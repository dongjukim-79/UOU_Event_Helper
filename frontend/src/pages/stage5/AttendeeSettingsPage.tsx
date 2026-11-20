// 설정 > 참석자 페이지 /settings/attendee-pages(stage5-design 2-4·7-3 1) — 설치 안내 마법사(화면 갈래 A).
// 3단계 주차 설정 화면(ParkingSettingsPage: 점검 → 계정 저장 → 세션)을 본떠 2-4 걸음 순서대로 카드를 둔다.
//   0 계정 고르기 → 1 시트·Apps Script 열기 → 2 매니페스트 표시 + [스크립트 복사] → 3 관리 열쇠 → 4 배포(실행: 나, 액세스: 모든 사용자,
//   확인되지 않은 앱 화면) → 5 주소 붙여 넣기 → 6 [연결 시험] → 7 삭제 트리거 켜기 → 8 고지 연락처·확인 기록 → 9 참석자 화면 띠·주소 공지
//   → (행사마다) 시험 제출, 그리고 스크립트 갱신·PC 교체·인수인계.
// 걸음 완료 표시는 저장된 설정·열쇠 저장 여부·마지막 [연결 시험] 결과로만 정한다(화면 상태에만, 저장하지 않음).
// [연결 시험]은 사람이 누를 때만 웹 앱을 부른다(자동 확인 없음, 질문 11). 관리 열쇠 원문은 WebappKeyPanel 안에만 있다.
// 화면 그림은 사용자 확인 절차(B-2)로 찍은 뒤 넣는다 — 그때까지는 글로 안내한다.
import { useCallback, useEffect, useState, type MouseEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  DEFAULT_ATTENDEE_PAGE_SETTINGS,
  errorMessage,
  isModuleClosed,
  WEBAPP_ACCOUNT_KIND_LABELS,
  WEBAPP_ACCOUNT_KINDS,
  type AttendeePageSettings,
  type WebappAccountKind,
  type WebappCheck,
  type WebappKeyStatus,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import {
  EvidenceAcksEditor,
  PrivacyAckEditor,
  ScriptCopyPanel,
  WebappCheckTable,
  WebappKeyPanel,
  webappUrlHint,
} from './WebappSettingsCard'
import './setup.css'

/** 걸음 상태: 끝남 · 할 일 · 확인 전(연결 시험을 해야 앎) · 안내(완료 개념 없음). */
type StepState = 'done' | 'todo' | 'unknown' | 'info'

interface Step {
  id: string
  title: string
  state: StepState
  body: ReactNode
}

/** 연결 시험이 '설치 끝'을 뜻하는가: 닿고, JSON이 오고, 판·시간대가 맞고, 오류 검사가 없다. */
function checkPassed(c: WebappCheck | null): boolean {
  return (
    !!c &&
    // Workspace 도메인 주소(/a/macros/…)는 서버가 '주의'로만 받는다 — 나머지가 맞으면 설치 끝으로 본다
    (c.url_kind === 'exec' || c.url_kind === 'workspace') &&
    c.key_saved &&
    c.reachable === true &&
    c.access === 'ok' &&
    c.script_version === c.expected_version &&
    c.page_version === c.expected_page_version &&
    c.timezone_ok === true &&
    // 고지 연락처(국외 보관)는 8번 걸음이 따로 본다
    !c.findings.some((f) => f.level === '오류' && f.kind !== '국외 보관')
  )
}

function scriptOk(c: WebappCheck | null): boolean | null {
  // 열쇠가 맞지 않으면 웹 앱이 ping을 거부해 판·시간대를 알 수 없다 — 스크립트 탓으로 돌리지 않는다(3번 걸음이 할 일)
  if (!c || c.access !== 'ok' || c.key_ok === false) return null
  return c.script_version === c.expected_version && c.page_version === c.expected_page_version && c.code_sha_ok !== false && c.timezone_ok === true
}

function keyOk(c: WebappCheck | null, status: WebappKeyStatus | null): boolean | null {
  if (status && !status.saved) return false
  if (!c) return null
  if (c.key_ok === false) return false
  // 열쇠가 없거나 스크립트 속성과 다르면 연결 시험 검사에 '열쇠' 오류가 온다(ping 거부)
  if (!c.key_saved || c.findings.some((f) => f.level === '오류' && /열쇠/.test(f.message))) return false
  return c.access === 'ok' ? true : null
}

const STATE_BADGE: Record<StepState, ReactNode> = {
  done: <Badge tone="ok">끝남</Badge>,
  todo: <Badge tone="warn">할 일</Badge>,
  unknown: <Badge tone="plain">연결 시험으로 확인</Badge>,
  info: <Badge tone="info">안내</Badge>,
}

export default function AttendeeSettingsPage() {
  const [value, setValue] = useState<AttendeePageSettings | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [keyStatus, setKeyStatus] = useState<WebappKeyStatus | null>(null)
  const [check, setCheck] = useState<WebappCheck | null>(null)
  const [checkBusy, setCheckBusy] = useState(false)
  const [checkError, setCheckError] = useState<string | null>(null)
  // 5단계 모듈 플래그가 꺼져 있으면 설치 API가 모두 404 — 걸음 카드를 그리지 않고 안내만
  const [closed, setClosed] = useState(false)

  useEffect(() => {
    let alive = true
    api
      .getSettings()
      .then((v) => alive && setValue(v.settings.attendee_pages ?? DEFAULT_ATTENDEE_PAGE_SETTINGS))
      .catch((e) => alive && setError(errorMessage(e)))
    return () => {
      alive = false
    }
  }, [])

  const loadKey = useCallback(async () => {
    try {
      setKeyStatus(await api.webappKeyStatus())
    } catch (e) {
      if (isModuleClosed(e)) setClosed(true)
      setKeyStatus(null)
    }
  }, [])
  useEffect(() => {
    void loadKey()
  }, [loadKey])

  const runCheck = async () => {
    setCheckBusy(true)
    setCheckError(null)
    try {
      setCheck(await api.attendeePagesCheck())
    } catch (e) {
      setCheckError(errorMessage(e))
    } finally {
      setCheckBusy(false)
    }
  }

  /** 설정 일부만 바꿔 저장(PUT /api/attendee-pages/settings). 주소·열쇠가 바뀌면 옛 시험 결과를 지운다. */
  const save = async (patch: Partial<AttendeePageSettings>): Promise<string | null> => {
    const base = value ?? DEFAULT_ATTENDEE_PAGE_SETTINGS
    try {
      const s = await api.saveAttendeePageSettings({ ...base, ...patch })
      setValue(s)
      if ('webapp_url' in patch) setCheck(null)
      return null
    } catch (e) {
      return errorMessage(e)
    }
  }

  const head = (
    <div className="page-head">
      <div>
        <p className="small s3-back">
          <Link to="/settings">← 설정</Link>
        </p>
        <h1>참석자 페이지(웹 앱) 설치</h1>
      </div>
    </div>
  )
  if (closed) {
    return (
      <div className="page">
        {head}
        <InfoBox>참석자 페이지(5단계) 기능이 아직 열리지 않았습니다. 5단계 모듈은 설정에서 열린 뒤에 쓸 수 있습니다.</InfoBox>
      </div>
    )
  }
  if (error) {
    return (
      <div className="page">
        {head}
        <ErrorBox message={error} />
      </div>
    )
  }
  if (!value) {
    return (
      <div className="page">
        {head}
        <p className="muted">불러오는 중…</p>
      </div>
    )
  }

  const passed = checkPassed(check)
  const reached = check?.access === 'ok'
  const sOk = scriptOk(check)
  const kOk = keyOk(check, keyStatus)
  const steps: Step[] = [
    {
      id: 'account',
      title: '배포할 구글 계정 고르기',
      state: value.account_kind ? 'done' : 'todo',
      body: <AccountStep value={value} onSave={save} />,
    },
    {
      id: 'sheet',
      title: '새 스프레드시트에서 Apps Script 열기',
      state: reached ? 'done' : 'unknown',
      body: (
        <>
          <ol className="small s5-steps">
            <li>위 계정으로 구글 드라이브에 들어가 새 스프레드시트를 만듭니다. 이름은 <code>행사도우미-&lt;담당 약칭&gt;</code>(같은 계정을 여럿이 쓰면 사람마다 하나).</li>
            <li>시트 메뉴 <strong>확장 프로그램 → Apps Script</strong>를 엽니다.</li>
            <li>
              이 시트·스크립트는 <strong>누구와도 공유하지 않습니다(편집자·뷰어 0명)</strong>. 시트 편집자는 곧 스크립트 편집자라 관리 열쇠와 모든 응답·서명을 볼 수
              있습니다.
            </li>
          </ol>
          <ShotPlaceholder what="확장 프로그램 메뉴와 Apps Script 편집기" />
        </>
      ),
    },
    {
      id: 'script',
      title: '매니페스트 표시를 켜고 스크립트 세 파일 붙여 넣기',
      state: sOk === null ? 'unknown' : sOk ? 'done' : 'todo',
      body: (
        <>
          <ol className="small s5-steps">
            <li>
              편집기 왼쪽 <strong>프로젝트 설정(톱니)</strong> → <strong>&lsquo;편집기에 appsscript.json 매니페스트 파일 표시&rsquo;</strong>를 체크합니다(기본은
              숨김).
            </li>
            <li>아래 단추로 파일을 하나씩 복사해 같은 이름의 파일에 통째로 붙여 넣습니다. <code>Page.html</code>은 [+] → HTML로 만듭니다. 저장(Ctrl/⌘+S).</li>
            <li>appsscript.json을 빠뜨리면 시간대가 Asia/Seoul이 아니게 되어 [연결 시험]이 잡아냅니다.</li>
          </ol>
          <ScriptCopyPanel />
          {sOk === false && <p className="small error-text">연결 시험에서 판·내용·시간대가 맞지 않았습니다. 세 파일을 다시 붙여 넣고 새 버전으로 배포하세요(아래 &lsquo;스크립트 갱신&rsquo;).</p>}
        </>
      ),
    },
    {
      id: 'key',
      title: '관리 열쇠를 스크립트 속성 ADMIN_KEY에 넣기',
      state: kOk === null ? (keyStatus?.saved ? 'unknown' : 'todo') : kOk ? 'done' : 'todo',
      body: (
        <>
          <ol className="small s5-steps">
            <li>[관리 열쇠 만들기]를 누르면 열쇠가 이 PC의 보안 저장소에 들어가고 화면에 <strong>한 번만</strong> 보입니다.</li>
            <li>
              편집기 <strong>프로젝트 설정 → 스크립트 속성 → 속성 추가</strong>: 이름 <code>ADMIN_KEY</code>, 값에 그 열쇠를 붙여 넣고 저장합니다.
            </li>
            <li>붙여 넣었으면 화면에서 지웁니다. 다시 볼 수 없으니 잃어버리면 새로 만듭니다. 열쇠를 넣기 전에는 모든 관리 요청이 거부됩니다.</li>
          </ol>
          <WebappKeyPanel
            onChanged={() => {
              void loadKey()
              setCheck(null)
            }}
          />
        </>
      ),
    },
    {
      id: 'deploy',
      title: '웹 앱으로 배포(실행: 나 · 액세스: 모든 사용자)',
      state: reached ? 'done' : check && check.reachable && check.access !== 'ok' ? 'todo' : 'unknown',
      body: <DeployStep check={check} />,
    },
    {
      id: 'url',
      title: '웹 앱 주소(…/exec) 붙여 넣기',
      state: value.webapp_url && !webappUrlHint(value.webapp_url) ? 'done' : 'todo',
      body: <UrlStep value={value} onSave={save} />,
    },
    {
      id: 'check',
      title: '연결 시험',
      state: passed ? 'done' : check ? 'todo' : 'unknown',
      body: (
        <>
          <p className="small">
            형식 · 도달 · 접근(로그인 화면이 오면 액세스가 &lsquo;모든 사용자&rsquo;가 아님) · 관리 열쇠 · 스크립트·페이지 판 · 시간대 · 삭제 트리거를 봅니다. 웹 앱을 한
            번 부릅니다.
          </p>
          <button type="button" disabled={checkBusy || !value.webapp_url} onClick={() => void runCheck()}>
            {checkBusy ? '시험 중…' : '연결 시험'}
          </button>
          {!value.webapp_url && <span className="small muted"> 웹 앱 주소를 저장한 뒤 시험하세요.</span>}
          {checkError && <ErrorBox message={checkError} />}
          {check && <WebappCheckTable check={check} />}
          {passed && (
            <p className="small" role="status">
              <Badge tone="ok">설치 끝</Badge> 이제 행사 화면에서 모집·전자서명·만족도 페이지를 올릴 수 있습니다.
            </p>
          )}
        </>
      ),
    },
    {
      id: 'trigger',
      title: '삭제 트리거 켜기(고지한 삭제 기한 지키기)',
      state: !value.purge_trigger ? 'info' : check?.trigger_installed === true ? 'done' : check?.trigger_installed === false ? 'todo' : 'unknown',
      body: <TriggerStep value={value} onSave={save} installed={check?.trigger_installed ?? null} />,
    },
    {
      id: 'notice',
      title: '국외 보관 고지 연락처와 담당 부서 확인 기록',
      state: value.google_contact.trim() ? 'done' : 'todo',
      body: <NoticeStep value={value} onSave={save} />,
    },
    {
      id: 'banner',
      title: '참석자 화면의 구글 띠와 주소 공지',
      state: 'info',
      body: <BannerStep />,
    },
    {
      id: 'test',
      title: '(행사·페이지마다) 시험 제출 1건',
      state: 'info',
      body: (
        <ol className="small s5-steps">
          <li>행사 화면에서 모집·전자서명·만족도 페이지를 [페이지 올리기(시험)]로 올립니다.</li>
          <li>그 페이지의 실제 주소를 휴대전화로 열어 지어낸 값(예: 가상01)으로 1건 냅니다. 화면 위에 &lsquo;시험 접수 중&rsquo;이 보입니다.</li>
          <li>[응답 가져오기]에 시험 제출이 보이면 확인 시각이 적히고 바로 지워집니다. 그다음에야 [접수 열기]가 열립니다.</li>
        </ol>
      ),
    },
  ]
  const current = steps.find((s) => s.state === 'todo')?.id

  return (
    <div className="page s5w-page">
      {head}
      <p className="small muted">
        모집 신청·전자서명·만족도 페이지는 부서 업무 전용 gmail 계정에 한 번 배포한 Google Apps Script 웹 앱이 받습니다(울산대는 Microsoft 365를 써서 학교 구글
        계정이 없습니다). 응답은 사람이 [가져오기]를 누를 때만 이 PC로 옵니다.
      </p>
      <nav className="card s5w-toc" aria-label="설치 걸음">
        <ol>
          {steps.map((s, i) => (
            <li key={s.id} className={s.id === current ? 'now' : undefined}>
              <a href={`#s5w-${s.id}`} onClick={(e) => jumpTo(e, s.id)}>
                {i}. {s.title}
              </a>{' '}
              {STATE_BADGE[s.state]}
            </li>
          ))}
        </ol>
        {!check && <p className="small muted">[연결 시험]을 하면 &lsquo;연결 시험으로 확인&rsquo; 걸음의 완료 여부가 표시됩니다.</p>}
      </nav>
      {steps.map((s, i) => (
        <section key={s.id} id={`s5w-${s.id}`} className={`card s5w-step${s.id === current ? ' now' : ''}`} aria-labelledby={`s5w-${s.id}-h`}>
          <h2 id={`s5w-${s.id}-h`}>
            <span className="s5w-no">{i}</span> {s.title} {STATE_BADGE[s.state]}
          </h2>
          {s.body}
        </section>
      ))}
      <MaintenanceCard />
    </div>
  )
}

/** HashRouter라 #앵커 링크가 경로를 바꾸므로 직접 굴린다. */
function jumpTo(e: MouseEvent, id: string) {
  e.preventDefault()
  document.getElementById(`s5w-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function ShotPlaceholder({ what }: { what: string }) {
  return (
    <p className="small muted s5w-shot" role="note">
      화면 그림 자리: {what} — 사용자 확인 절차(B-2)에서 찍어 넣습니다.
    </p>
  )
}

type SaveFn = (patch: Partial<AttendeePageSettings>) => Promise<string | null>

function SaveLine({ busy, dirty, ok, onSave, error, saved }: { busy: boolean; dirty: boolean; ok: boolean; onSave: () => void; error: string | null; saved: boolean }) {
  return (
    <div className="row-gap wrap s5w-save">
      <button type="button" disabled={busy || !dirty || !ok} onClick={onSave}>
        {busy ? '저장 중…' : '저장'}
      </button>
      {saved && !dirty && (
        <span className="small" role="status">
          저장했습니다.
        </span>
      )}
      {error && <span className="small error-text">{error}</span>}
    </div>
  )
}

/** 저장 단추 하나짜리 걸음의 공통 상태. */
function useStepSave(onSave: SaveFn) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const run = async (patch: Partial<AttendeePageSettings>) => {
    setBusy(true)
    setError(null)
    const err = await onSave(patch)
    setBusy(false)
    setError(err)
    setSaved(!err)
  }
  return { busy, error, saved, run, touch: () => setSaved(false) }
}

function AccountStep({ value, onSave }: { value: AttendeePageSettings; onSave: SaveFn }) {
  const [kind, setKind] = useState<WebappAccountKind | ''>(value.account_kind ?? '')
  const st = useStepSave(onSave)
  return (
    <>
      <ul className="small s5-steps">
        <li>
          <strong>부서 업무 전용 gmail</strong>을 권합니다. 개인 gmail도 되지만 담당자가 바뀌면 옮기기 어렵습니다. 학과 Google Workspace가 따로 있으면 관리자 정책이
          익명 배포를 막는지 먼저 확인하세요.
        </li>
        <li>그 계정에 <strong>2단계 인증</strong>을 켭니다. 계정을 빼앗기면 모든 응답·서명이 넘어갑니다.</li>
        <li>부서 공용 계정이면 비밀번호와 2단계 인증 기기를 누가 보관하는지 정해 둡니다.</li>
      </ul>
      <label htmlFor="s5w-account">
        배포 계정 종류(주소·이름은 적지 않습니다)
        <select
          id="s5w-account"
          value={kind}
          onChange={(e) => {
            st.touch()
            setKind(e.target.value as WebappAccountKind | '')
          }}
        >
          <option value="">고르지 않음</option>
          {WEBAPP_ACCOUNT_KINDS.map((k) => (
            <option key={k} value={k}>
              {WEBAPP_ACCOUNT_KIND_LABELS[k]}
            </option>
          ))}
        </select>
      </label>
      <SaveLine
        busy={st.busy}
        dirty={(kind || null) !== value.account_kind}
        ok
        error={st.error}
        saved={st.saved}
        onSave={() => void st.run({ account_kind: kind || null })}
      />
    </>
  )
}

function DeployStep({ check }: { check: WebappCheck | null }) {
  return (
    <>
      <ol className="small s5-steps">
        <li>
          편집기 오른쪽 위 <strong>배포 → 새 배포</strong> → 유형 톱니에서 <strong>웹 앱</strong>.
        </li>
        <li>
          <strong>다음 사용자 인증 정보로 실행: 나</strong>, <strong>액세스 권한이 있는 사용자: 모든 사용자</strong>를 고르고 [배포].
        </li>
        <li>
          &lsquo;Google 계정이 있는 모든 사용자&rsquo;를 고르면 <strong>참석자에게 로그인 화면이 뜹니다</strong>. 반드시 &lsquo;모든 사용자&rsquo;.
        </li>
      </ol>
      <ShotPlaceholder what="새 배포 대화상자(실행: 나 · 액세스: 모든 사용자)" />
      <h3 className="s5w-sub">확인되지 않은 앱 화면(배포하는 사람만 한 번)</h3>
      <ol className="small s5-steps">
        <li>[액세스 승인]을 누르고 배포 계정을 고릅니다.</li>
        <li>
          &lsquo;Google에서 확인하지 않은 앱&rsquo; 화면이 뜹니다. 이 스크립트는 지금 계정이 직접 붙여 넣은 것이라 구글 검토를 받지 않았을 뿐입니다. 왼쪽 아래{' '}
          <strong>고급</strong> → <strong>(프로젝트 이름)(으)로 이동(안전하지 않음)</strong>을 누릅니다.
        </li>
        <li>권한 목록(이 스프레드시트 보기·수정, 외부 요청 없음, 트리거)을 읽고 [허용]합니다.</li>
        <li>이 화면은 배포하는 계정에만 뜹니다. 참석자에게는 뜨지 않습니다.</li>
      </ol>
      <ShotPlaceholder what="확인되지 않은 앱 경고 → 고급 → 이동" />
      {check?.access === 'login_required' && (
        <ErrorBox message="연결 시험에 로그인 화면이 왔습니다.">
          <p className="small">배포 관리 → 연필(편집) → 액세스 권한이 있는 사용자: 모든 사용자 → 새 버전으로 배포하세요.</p>
        </ErrorBox>
      )}
    </>
  )
}

function UrlStep({ value, onSave }: { value: AttendeePageSettings; onSave: SaveFn }) {
  const [url, setUrl] = useState(value.webapp_url ?? '')
  const st = useStepSave(onSave)
  const hint = webappUrlHint(url)
  const norm = url.trim() || null
  return (
    <>
      <p className="small">배포를 마치면 나오는 <strong>웹 앱 URL</strong>을 복사해 붙여 넣습니다. <code>/exec</code>로 끝나야 합니다(편집자용 <code>/dev</code>는 안 됨).</p>
      <label htmlFor="s5w-url">
        웹 앱 주소
        <input
          id="s5w-url"
          value={url}
          placeholder="https://script.google.com/macros/s/…/exec"
          spellCheck={false}
          autoComplete="off"
          onChange={(e) => {
            st.touch()
            setUrl(e.target.value)
          }}
        />
      </label>
      {hint && <p className="small warn-text">{hint}</p>}
      {/\/a\/macros\//.test(url) && <p className="small warn-text">Workspace 도메인 주소입니다. 참석자에게 로그인이 뜨는지 시크릿 창으로 확인하세요.</p>}
      <SaveLine busy={st.busy} dirty={norm !== value.webapp_url} ok={!norm || !hint} error={st.error} saved={st.saved} onSave={() => void st.run({ webapp_url: norm })} />
      <p className="small muted">주소는 비밀이 아니라 설정 파일에 둡니다. 주소를 바꾸면 이미 인쇄한 QR이 옛 주소를 가리킵니다.</p>
    </>
  )
}

function TriggerStep({ value, onSave, installed }: { value: AttendeePageSettings; onSave: SaveFn; installed: boolean | null }) {
  const st = useStepSave(onSave)
  return (
    <>
      <p className="small">
        동의 문구에 적은 &lsquo;늦어도 ○월 ○일 삭제&rsquo;를 아무도 접속하지 않아도 지키려면, 매일 한 번 도는 시간 기반 트리거를 켭니다.
      </p>
      <ol className="small s5-steps">
        <li>
          Apps Script 편집기 위쪽 함수 고르기에서 <code>installTrigger</code>를 고르고 [실행]합니다(이미 있으면 그대로 둡니다).
        </li>
        <li>권한 승인 화면이 다시 뜨면 위 &lsquo;확인되지 않은 앱&rsquo; 순서대로 허용합니다.</li>
        <li>[연결 시험]의 &lsquo;삭제 트리거&rsquo;가 &lsquo;켜짐&rsquo;이면 끝입니다.</li>
      </ol>
      <label className="check">
        <input type="checkbox" checked={value.purge_trigger} disabled={st.busy} onChange={(e) => void st.run({ purge_trigger: e.target.checked })} /> 트리거로 삭제
        기한 지키기(권장)
      </label>
      {!value.purge_trigger && (
        <p className="small warn-text">
          끄면 페이지를 열 때마다 확인하는 방식만 남습니다. 행사가 끝나고 아무도 접속하지 않으면 지워지지 않으니 D+9 업무로 [구글 쪽 지우기]를 직접 하세요.
        </p>
      )}
      {value.purge_trigger && installed === false && <p className="small warn-text">연결 시험에서 트리거가 꺼져 있었습니다. installTrigger를 실행하세요.</p>}
      {st.error && <p className="small error-text">{st.error}</p>}
    </>
  )
}

function NoticeStep({ value, onSave }: { value: AttendeePageSettings; onSave: SaveFn }) {
  const pick = (v: AttendeePageSettings) => ({
    google_contact: v.google_contact,
    privacy_ack: v.privacy_ack,
    esign_evidence_acks: v.esign_evidence_acks,
    rate_per_min: v.rate_per_min,
  })
  const [d, setD] = useState(pick(value))
  const st = useStepSave(onSave)
  const set = (patch: Partial<typeof d>) => {
    st.touch()
    setD({ ...d, ...patch })
  }
  const dirty = JSON.stringify(d) !== JSON.stringify(pick(value))
  const ackOk = (a: { dept: string; on: string } | null) => !a || (a.dept.trim() !== '' && /^\d{4}-\d{2}-\d{2}$/.test(a.on))
  const ok = ackOk(d.privacy_ack) && d.esign_evidence_acks.every((a) => ackOk(a.ack))
  return (
    <>
      <label htmlFor="s5w-contact">
        국외 보관 고지 — 이전받는 자(Google LLC) 연락처
        <input id="s5w-contact" value={d.google_contact} placeholder="구글 공식 개인정보 문의 경로(직접 확인해 넣으세요)" onChange={(e) => set({ google_contact: e.target.value })} />
      </label>
      <p className="small muted">앱이 지어 넣지 않습니다. 비어 있으면 모집·전자서명·만족도 페이지를 올릴 수 없습니다.</p>
      <h3 className="s5w-sub">개인정보 처리 확인(담당 부서)</h3>
      <PrivacyAckEditor value={d.privacy_ack} onChange={(v) => set({ privacy_ack: v })} />
      <h3 className="s5w-sub">전자서명부 지출 증빙 인정(재원 구분별)</h3>
      <EvidenceAcksEditor value={d.esign_evidence_acks} onChange={(v) => set({ esign_evidence_acks: v })} />
      <label htmlFor="s5w-rate" className="small s5w-rate">
        분당 제출 상한(행사 하나)
        <input
          id="s5w-rate"
          type="number"
          min={1}
          max={600}
          value={d.rate_per_min}
          onChange={(e) => set({ rate_per_min: Math.min(600, Math.max(1, Number(e.target.value) || 1)) })}
        />
      </label>
      {!ok && <p className="small warn-text">확인 기록에는 부서와 날짜가 있어야 합니다.</p>}
      <SaveLine
        busy={st.busy}
        dirty={dirty}
        ok={ok}
        error={st.error}
        saved={st.saved}
        onSave={() => void st.run({ ...d, google_contact: d.google_contact.trim() })}
      />
    </>
  )
}

function BannerStep() {
  return (
    <>
      <ul className="small s5-steps">
        <li>
          참석자 화면 맨 위에 구글이 붙이는 띠(&ldquo;This application was created by a Google Apps Script user&rdquo;)가 보입니다. 없앨 수 없고, 휴대전화에서는 화면이
          조금 줄어 보일 수 있습니다.
        </li>
        <li>
          페이지 첫 줄은 &lsquo;울산대학교 ○○부서 ○○행사 신청 페이지입니다. 이 주소가 맞는지는 부서 공지에 실린 주소와 비교하거나 문의처로 확인하세요.&rsquo;입니다. 띠를
          무시하라고 안내하지 않습니다 — 같은 문구를 베낀 가짜 페이지도 똑같이 믿게 되기 때문입니다.
        </li>
        <li>
          그래서 <strong>모집 주소를 공문·부서 홈페이지 공지에 함께 싣습니다.</strong> 참석자가 비교할 근거입니다. 외부 단축 주소는 쓰지 않습니다.
        </li>
      </ul>
      <ShotPlaceholder what="휴대전화에서 본 참석자 화면 맨 위 띠(B-3)" />
    </>
  )
}

function MaintenanceCard() {
  return (
    <section className="card s5w-step" aria-labelledby="s5w-maint-h">
      <h2 id="s5w-maint-h">스크립트 갱신 · PC 교체 · 인수인계</h2>
      <InfoBox>
        앱이 &lsquo;스크립트 갱신 필요&rsquo;를 띄우면 위 2번 걸음(세 파일 붙여 넣기)을 되풀이하고 <strong>배포 관리 → 연필(편집) → 버전: 새 버전 → 배포</strong>를
        합니다. 주소(…/exec)는 그대로입니다. 판이 다를 때도 가져오기·삭제·접수 닫기는 됩니다.
      </InfoBox>
      <ul className="small s5-steps">
        <li>PC를 바꾸면 새 PC 앱에서 [기존 열쇠 넣기]로 같은 관리 열쇠를 넣거나, 열쇠를 회전합니다.</li>
        <li>
          담당자가 바뀌면 계정 비밀번호·2단계 인증 기기·관리 열쇠를 <strong>모두</strong> 바꿉니다. 열쇠를 회전하면 이미 보낸 개인 서명 링크가 모두 무효가 됩니다.
        </li>
      </ul>
    </section>
  )
}
