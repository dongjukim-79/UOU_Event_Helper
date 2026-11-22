import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  api,
  ApiError,
  CLI_PROVIDER_KINDS,
  errorMessage,
  isCliKind,
  PROVIDER_KIND_LABELS,
  providerSecretName,
  type Profile,
  type ProviderConfig,
  type ProviderKind,
  type SettingsView,
  type SetupDefaults,
} from '../api'
import { ErrorBox, InfoBox, newId } from '../components'
import { blankProvider, kindNeedsKey, normalizeProvider, ProviderCheckButton, ProviderFields } from '../ProviderEditor'
import { apiProviderProblem, isRootError, looksAbsolute, suggestUnderDocuments } from '../setupLogic'

// 구독 CLI 셋 — 클로드가 기본(D1), 코덱스·제미나이는 대등한 선택지. 자동으로 넘기지 않는다.
const CLI_IDS: Record<string, { id: string; name: string }> = {
  cli_claude: { id: 'claude', name: '클로드' },
  cli_codex: { id: 'codex', name: '코덱스' },
  cli_gemini: { id: 'gemini', name: '제미나이' },
}

type Choice = ProviderKind | 'advanced'

/** 고른 종류의 공급자 — 이미 설정에 있으면 그것, 없으면 새 기본값. */
function providerFor(kind: ProviderKind, existing: ProviderConfig[]): ProviderConfig {
  const cli = CLI_IDS[kind]
  if (cli) {
    const found = existing.find((p) => p.id === cli.id && p.kind === kind) ?? existing.find((p) => p.kind === kind)
    return found ?? { ...blankProvider(cli.id, kind), name: cli.name }
  }
  return existing.find((p) => p.kind === kind) ?? blankProvider(newId('p'), kind)
}

/** 처음 고를 공급자 — 설정의 전역 기본(새 설정이면 구독 CLI 클로드), 없으면 클로드. */
function initialProvider(view: SettingsView): ProviderConfig {
  const s = view.settings
  const def = s.providers.find((p) => p.id === s.default_provider) ?? s.providers[0]
  return def ?? providerFor('cli_claude', [])
}

export default function SetupPage({ view, onDone }: { view: SettingsView; onDone: () => Promise<void> }) {
  const navigate = useNavigate()
  const s = view.settings
  const [root, setRoot] = useState(s.events_root ?? '')
  const [defaults, setDefaults] = useState<SetupDefaults | null>(null)
  const [rootError, setRootError] = useState<string | null>(null)
  const [createRoot, setCreateRoot] = useState(true)
  const [profile, setProfile] = useState<Profile>(s.profile)
  const [provider, setProvider] = useState<ProviderConfig>(() => initialProvider(view))
  const [choice, setChoice] = useState<Choice>(() => (isCliKind(provider.kind) ? provider.kind : 'advanced'))
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const topErrorRef = useRef<HTMLDivElement>(null)
  const rootRef = useRef<HTMLInputElement>(null)
  const errorOnRoot = useRef(false)
  const [showError, setShowError] = useState(0) // 오류가 날 때마다 늘려 그 자리로 스크롤·초점을 옮긴다

  // 이 PC의 기본 행사 루트(문서 폴더/행사도우미)를 칸에 미리 채운다. 이미 정해 둔 값이 있으면 그대로 둔다
  useEffect(() => {
    let alive = true
    api
      .getSetupDefaults()
      .then((d) => {
        if (!alive) return
        setDefaults(d)
        setRoot((cur) => (cur.trim() ? cur : d.events_root))
      })
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [])

  useEffect(() => {
    if (!showError) return
    // 행사 루트 오류는 그 칸으로, 나머지는 맨 위 오류 상자로 옮긴다(버튼 근처에도 같은 글이 보인다)
    const target = errorOnRoot.current ? rootRef.current : topErrorRef.current
    target?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    target?.focus({ preventScroll: true })
    // 오류가 새로 났을 때만 옮긴다 — 칸을 고치는 동안(rootError가 지워질 때) 초점을 빼앗지 않게
  }, [showError])

  const fail = (message: string, onRoot = false) => {
    setError(message)
    setRootError(onRoot ? message : null)
    errorOnRoot.current = onRoot
    setShowError((n) => n + 1)
  }
  const suggestion = defaults ? suggestUnderDocuments(root, defaults.documents_dir, defaults.sep) : null
  const rootExample = defaults?.events_root ?? ''

  const setP = (patch: Partial<Profile>) => setProfile({ ...profile, ...patch })
  const choose = (c: Choice) => {
    setChoice(c)
    setKey('')
    setProvider(providerFor(c === 'advanced' ? 'api_anthropic' : c, s.providers))
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    setRootError(null)
    if (!root.trim()) {
      fail('행사 폴더를 둘 경로를 입력하세요.', true)
      return
    }
    if (!looksAbsolute(root)) {
      fail(
        `행사 폴더는 전체 경로로 적어야 합니다${rootExample ? ` (예: ${rootExample})` : ''}. 아래 [문서 폴더 아래로 하기]를 누르면 바꿔 드립니다.`,
        true,
      )
      return
    }
    const p = normalizeProvider(provider)
    if (p.kind === 'openai_compat' && !p.base_url) {
      fail('OpenAI 호환 API 주소를 입력하세요. 주소가 없으면 구독 CLI(클로드·코덱스·제미나이)를 고르세요.')
      return
    }
    const apiProblem = apiProviderProblem(p.kind, p.model, !!key || !!view.secrets_present[p.id])
    if (apiProblem) {
      fail(`${apiProblem} 키가 없으면 위에서 구독 CLI(클로드·코덱스·제미나이)를 고르세요.`)
      return
    }
    setBusy(true)
    try {
      const named = { ...p, name: p.name || CLI_IDS[p.kind]?.name || p.id }
      const providers = s.providers.some((x) => x.id === named.id)
        ? s.providers.map((x) => (x.id === named.id ? named : x))
        : [...s.providers, named]
      // 루트 폴더를 먼저 정해(필요하면 만들어) 서버가 펼친 전체 경로를 받는다.
      const rooted = await api.setupEventsRoot(root.trim(), createRoot)
      await api.putSettings({
        ...rooted.settings,
        profile,
        providers,
        default_provider: named.id, // 처음 실행에서 고른 공급자가 전역 기본
      })
      if (key && kindNeedsKey(p.kind) !== 'none') {
        await api.putSecret(providerSecretName(p.id), key)
      }
      setKey('')
      await onDone()
      navigate('/', { replace: true })
    } catch (err) {
      const msg = errorMessage(err)
      fail(msg, isRootError(err instanceof ApiError ? err.code : undefined, msg))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="page narrow" onSubmit={(e) => void submit(e)}>
      <h1>처음 실행</h1>
      <p className="muted">행사 폴더를 둘 곳, 문서에 쓸 내 정보, AI 공급자를 정합니다. 모두 설정 화면에서 나중에 바꿀 수 있습니다.</p>
      {error && (
        <div ref={topErrorRef} tabIndex={-1} className="focus-target">
          <ErrorBox message={error} />
        </div>
      )}

      <section className="card">
        <h2>1. 행사 루트</h2>
        <label htmlFor="setup-root">
          행사 폴더를 모아 둘 경로
          <input
            id="setup-root"
            ref={rootRef}
            value={root}
            onChange={(e) => {
              setRoot(e.target.value)
              setRootError(null)
            }}
            placeholder={rootExample ? `예: ${rootExample}` : '예: /Users/내이름/Documents/행사도우미'}
            required
            spellCheck={false}
            aria-invalid={rootError ? true : undefined}
            aria-describedby="setup-root-help"
          />
        </label>
        {rootError && (
          <p className="small error-text" role="alert">
            {rootError}
          </p>
        )}
        {suggestion && (
          <p className="small row-gap wrap">
            <span>
              전체 경로가 아닙니다. 문서 폴더 아래로 볼까요? <strong className="path-text">{suggestion}</strong>
            </span>
            <button
              type="button"
              className="secondary small-btn"
              onClick={() => {
                setRoot(suggestion)
                setRootError(null)
              }}
            >
              문서 폴더 아래로 하기
            </button>
          </p>
        )}
        <p id="setup-root-help" className="small muted">
          처음에는 이 PC의 문서 폴더 아래 &lsquo;행사도우미&rsquo; 폴더가 채워져 있습니다. 그대로 두면 됩니다. 바꾸려면 맥은 /Users/…, 윈도우는
          C:\Users\… 처럼 맨 앞부터 적은 전체 경로를 넣으세요(맥은 ~/Documents/… 처럼 써도 됩니다).
          {defaults && rootExample !== root.trim() && (
            <>
              {' '}
              <button type="button" className="linklike" onClick={() => setRoot(defaults.events_root)}>
                기본 경로로 되돌리기
              </button>
            </>
          )}
        </p>
        <label className="check">
          <input type="checkbox" checked={createRoot} onChange={(e) => setCreateRoot(e.target.checked)} />
          폴더가 없으면 만들기
        </label>
        <p className="small muted">동료와 함께 쓰려면 OneDrive나 NAS 폴더 경로를 넣으세요.</p>
      </section>

      <section className="card">
        <h2>2. 내 정보 (프로필)</h2>
        <p className="small muted">문서의 담당자 칸에 씁니다.</p>
        <div className="grid-2">
          <label htmlFor="setup-name">
            이름
            <input id="setup-name" value={profile.name} onChange={(e) => setP({ name: e.target.value })} autoComplete="off" />
          </label>
          <label htmlFor="setup-dept">
            부서
            <input id="setup-dept" value={profile.department} onChange={(e) => setP({ department: e.target.value })} />
          </label>
          <label htmlFor="setup-phone">
            전화
            <input id="setup-phone" value={profile.phone} onChange={(e) => setP({ phone: e.target.value })} inputMode="tel" autoComplete="off" />
          </label>
          <label htmlFor="setup-email">
            이메일
            <input id="setup-email" type="email" value={profile.email} onChange={(e) => setP({ email: e.target.value })} autoComplete="off" />
          </label>
        </div>
      </section>

      <section className="card">
        <h2>3. AI 공급자</h2>
        <p className="small muted">
          기본은 이 PC에 설치한 구독 CLI <strong>클로드</strong>입니다. 코덱스·제미나이도 같은 자리의 선택지입니다. 아래 [연결 시험]이 설치·판 번호·로그인을 짧은 실제
          호출로 확인합니다.
        </p>
        <fieldset className="radio-row">
          <legend className="sr-only">공급자 종류</legend>
          {CLI_PROVIDER_KINDS.map((k) => (
            <label key={k} className="check">
              <input type="radio" name="setup-kind" checked={choice === k} onChange={() => choose(k)} />
              {PROVIDER_KIND_LABELS[k]}
            </label>
          ))}
          <label className="check">
            <input type="radio" name="setup-kind" checked={choice === 'advanced'} onChange={() => choose('advanced')} />
            고급·옵션 (API 키 · OpenAI 호환 API 주소)
          </label>
        </fieldset>

        {choice === 'advanced' ? (
          <>
            <ProviderFields value={provider} onChange={setProvider} kinds="api" />
            {kindNeedsKey(provider.kind) !== 'none' && (
              <label htmlFor="setup-key">
                {provider.kind === 'openai_compat'
                  ? '접근 토큰 (선택)'
                  : view.secrets_present[provider.id]
                    ? 'API 키 (저장돼 있음 — 바꿀 때만 넣으세요)'
                    : 'API 키 (필수)'}
                <input
                  id="setup-key"
                  type="password"
                  autoComplete="off"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                  required={provider.kind.startsWith('api_') && !view.secrets_present[provider.id]}
                />
              </label>
            )}
            <p className="small muted">API 키 공급자의 연결 시험은 키를 저장한 뒤 설정 화면에서 할 수 있습니다.</p>
          </>
        ) : (
          <p className="small muted">
            {provider.name || CLI_IDS[provider.kind]?.name} CLI는 키를 넣지 않습니다. 설치하고 구독 계정으로 로그인만 해 두면 됩니다.
          </p>
        )}

        {(isCliKind(provider.kind) || provider.kind === 'openai_compat') && (
          <ProviderCheckButton
            key={`${provider.id}:${provider.kind}`}
            provider={provider}
            useSaved={false}
            autoRun={isCliKind(provider.kind)}
          />
        )}
        <InfoBox>
          연결 시험이 실패해도 시작할 수 있습니다. 일정표 등 AI 없이 되는 기능은 그대로 쓰고, 설치·로그인을 마친 뒤 설정 &gt; 모델 공급자에서 [연결 시험]을 다시
          누르세요. 다른 CLI나 고급·옵션 API도 그곳에서 추가할 수 있습니다.
        </InfoBox>
      </section>

      <div className="actions">
        {error && (
          <p className="small error-text near-action" role="status">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy}>
          {busy ? '저장 중…' : '시작하기'}
        </button>
      </div>
    </form>
  )
}
