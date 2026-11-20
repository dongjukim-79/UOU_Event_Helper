import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, errorMessage, providerSecretName, type Profile, type ProviderConfig, type SettingsView } from '../api'
import { ErrorBox, InfoBox, newId } from '../components'
import { blankProvider, kindNeedsKey, normalizeProvider, ProviderFields } from '../ProviderEditor'

export default function SetupPage({ view, onDone }: { view: SettingsView; onDone: () => Promise<void> }) {
  const navigate = useNavigate()
  const s = view.settings
  const [root, setRoot] = useState(s.events_root ?? '')
  const [createRoot, setCreateRoot] = useState(true)
  const [profile, setProfile] = useState<Profile>(s.profile)
  const [addProvider, setAddProvider] = useState(s.providers.length === 0)
  const [provider, setProvider] = useState<ProviderConfig>(() => blankProvider(newId('p')))
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const setP = (patch: Partial<Profile>) => setProfile({ ...profile, ...patch })

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    if (!root.trim()) {
      setError('행사 루트 경로를 입력하세요.')
      return
    }
    const p = normalizeProvider(provider)
    if (addProvider && p.kind === 'openai_compat' && !p.base_url) {
      setError('온프레미스 공급자는 주소가 필요합니다. 나중에 등록하려면 "공급자 등록"을 끄세요.')
      return
    }
    setBusy(true)
    try {
      const providers = addProvider ? [...s.providers, { ...p, name: p.name || '기본 공급자' }] : s.providers
      // 루트 폴더를 먼저 정해(필요하면 만들어) 서버가 펼친 전체 경로를 받는다.
      const rooted = await api.setupEventsRoot(root.trim(), createRoot)
      await api.putSettings({
        ...rooted.settings,
        profile,
        providers,
        default_provider: rooted.settings.default_provider ?? (addProvider ? p.id : null),
      })
      if (addProvider && key && kindNeedsKey(p.kind) !== 'none') {
        await api.putSecret(providerSecretName(p.id), key)
      }
      setKey('')
      await onDone()
      navigate('/', { replace: true })
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="page narrow" onSubmit={(e) => void submit(e)}>
      <h1>처음 실행</h1>
      <p className="muted">행사 폴더를 둘 곳과 문서에 쓸 내 정보를 정합니다. 모두 설정 화면에서 나중에 바꿀 수 있습니다.</p>
      {error && <ErrorBox message={error} />}

      <section className="card">
        <h2>1. 행사 루트</h2>
        <label htmlFor="setup-root">
          행사 폴더를 모아 둘 경로
          <input
            id="setup-root"
            value={root}
            onChange={(e) => setRoot(e.target.value)}
            placeholder="예: 문서 폴더 아래 행사도우미"
            required
            spellCheck={false}
          />
        </label>
        <label className="check">
          <input type="checkbox" checked={createRoot} onChange={(e) => setCreateRoot(e.target.checked)} />
          폴더가 없으면 만들기
        </label>
        <p className="small muted">동료와 함께 쓰려면 OneDrive나 NAS 폴더 경로를 넣으세요.</p>
      </section>

      <section className="card">
        <h2>2. 내 정보 (프로필)</h2>
        <p className="small muted">문서의 담당자 칸에 씁니다. 외부 모델로 보낼 때는 가립니다.</p>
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
        <h2>3. 모델 공급자</h2>
        <label className="check">
          <input type="checkbox" checked={addProvider} onChange={(e) => setAddProvider(e.target.checked)} />
          지금 공급자 하나 등록하기
        </label>
        {!addProvider && (
          <InfoBox>건너뛰어도 됩니다. 1단계의 일정표는 모델 없이 동작하고, 공급자는 설정 화면에서 나중에 등록할 수 있습니다.</InfoBox>
        )}
        {addProvider && (
          <>
            <ProviderFields value={provider} onChange={setProvider} />
            {kindNeedsKey(provider.kind) !== 'none' && (
              <label htmlFor="setup-key">
                {provider.kind === 'openai_compat' ? '접근 토큰 (선택)' : 'API 키'}
                <input id="setup-key" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
              </label>
            )}
            <p className="small muted">연결 시험은 저장한 뒤 설정 화면에서 할 수 있습니다.</p>
          </>
        )}
      </section>

      <div className="actions">
        <button type="submit" disabled={busy}>
          {busy ? '저장 중…' : '시작하기'}
        </button>
      </div>
    </form>
  )
}
