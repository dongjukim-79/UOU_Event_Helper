import { useEffect, useId, useRef, useState } from 'react'
import {
  api,
  API_PROVIDER_KINDS,
  CLI_PROVIDER_KINDS,
  defaultTimeoutFor,
  errorMessage,
  isCliKind,
  PROVIDER_KIND_LABELS,
  providerSecretName,
  type ModelList,
  type ProviderConfig,
  type ProviderKind,
  type ProviderStatus,
} from './api'
import { CUSTOM_MODEL, limitsChanged, modelChoices } from './aiSettingsLogic'
import { Badge } from './components'
import { splitErrorDetail } from './pages/doc/docText'

export function kindNeedsKey(kind: ProviderKind): 'required' | 'optional' | 'none' {
  if (kind.startsWith('api_')) return 'required'
  if (kind === 'openai_compat') return 'optional'
  return 'none'
}

/** 새 공급자 초기값 — 구독 CLI 클로드(기본, D1), 동시 1, 300초(D8). */
export function blankProvider(id: string, kind: ProviderKind = 'cli_claude'): ProviderConfig {
  return {
    id,
    name: '',
    kind,
    base_url: '',
    model: '',
    options: kind === 'openai_compat' ? { disable_thinking: true } : {},
    concurrency: defaultConcurrencyFor(kind),
    timeout_s: defaultTimeoutFor(kind),
  }
}

/** 종류별 동시 실행 수 기본값 — 구독 CLI 1, OpenAI 호환 주소 2, API 키 3. */
export function defaultConcurrencyFor(kind: ProviderKind): number {
  return isCliKind(kind) ? 1 : kind === 'openai_compat' ? 2 : 3
}

/** 종류를 바꿀 때 — 동시 실행 수는 새 종류의 기본값, 제한 시간은 옛 종류의 기본값 그대로였을 때만 새 기본값으로. */
export function switchKind(p: ProviderConfig, kind: ProviderKind): ProviderConfig {
  const timeout_s = p.timeout_s === defaultTimeoutFor(p.kind) ? defaultTimeoutFor(kind) : p.timeout_s
  const options =
    kind === 'openai_compat' && !('disable_thinking' in p.options) ? { ...p.options, disable_thinking: true } : p.options
  return { ...p, kind, concurrency: defaultConcurrencyFor(kind), timeout_s, options }
}

/** 종류 고르기 칸의 선택지 — 구독 CLI 셋(대등한 선택지)과 '고급·옵션' API 넷. only='api'면 API 넷만(처음 실행의 고급·옵션). */
export function ProviderKindOptions({ only }: { only?: 'api' } = {}) {
  const api = (
    <optgroup label="고급·옵션 (API)">
      {API_PROVIDER_KINDS.map((k) => (
        <option key={k} value={k}>
          {PROVIDER_KIND_LABELS[k]}
        </option>
      ))}
    </optgroup>
  )
  if (only === 'api') return api
  return (
    <>
      <optgroup label="구독 CLI (클로드가 기본)">
        {CLI_PROVIDER_KINDS.map((k) => (
          <option key={k} value={k}>
            {PROVIDER_KIND_LABELS[k]}
          </option>
        ))}
      </optgroup>
      {api}
    </>
  )
}

/** 모델 칸 자리표시(직접 입력할 때) — 회사 안내에 나오는 모델 이름 꼴의 예시. */
const MODEL_EXAMPLES: Partial<Record<ProviderKind, string>> = {
  api_anthropic: '예: claude-sonnet-4-5',
  api_openai: '예: gpt-5',
  api_gemini: '예: gemini-2.5-pro',
  openai_compat: '비워 두면 서버의 첫 모델',
}

/** [연결 시험]이 끝나면 위쪽 막대의 AI 상태 칩이 다시 읽도록 알린다(App.tsx가 듣는다). */
export const AI_STATUS_EVENT = 'uoueh:ai-status'

// 같은 화면에서 칸을 다시 그릴 때마다 서버에 묻지 않게(서버도 캐시한다) — 공급자·종류·키 유무별로 한 번
const modelCache = new Map<string, ModelList>()

/**
 * 모델 고르기(피드백 1.2) — 맨 위 '기본(권장)'(값 비움 = 지금 저장 형식), 설치된 프로그램·서버에서 읽은 목록,
 * 예전에 직접 적어 둔 값(목록에 없어도 보존), 맨 끝 '직접 입력…'.
 */
export function ModelSelect({
  providerId,
  kind,
  value,
  onChange,
  keyPresent = false,
}: {
  providerId: string
  kind: ProviderKind
  value: string
  onChange: (model: string) => void
  keyPresent?: boolean
}) {
  const uid = useId()
  const cacheKey = `${providerId}|${kind}|${keyPresent ? 'k' : ''}`
  const [list, setList] = useState<ModelList | null>(() => modelCache.get(cacheKey) ?? null)
  const [custom, setCustom] = useState(false)
  useEffect(() => {
    const hit = modelCache.get(cacheKey)
    if (hit) {
      setList(hit)
      return
    }
    let alive = true
    setList(null)
    api
      .providerModels(providerId, kind)
      .then((l) => {
        modelCache.set(cacheKey, l)
        if (alive) setList(l)
      })
      .catch(() => {
        if (alive) setList({ kind, models: [], source: 'none', note: '모델 목록을 받지 못했습니다. 기본(권장)으로 두면 됩니다.' })
      })
    return () => {
      alive = false
    }
  }, [cacheKey, providerId, kind])

  const choices = modelChoices(kind, list?.models ?? [], value)
  return (
    <div className="model-select">
      <label htmlFor={`${uid}-model`}>
        모델
        <select
          id={`${uid}-model`}
          value={custom ? CUSTOM_MODEL : value}
          onChange={(e) => {
            if (e.target.value === CUSTOM_MODEL) {
              setCustom(true)
              return
            }
            setCustom(false)
            onChange(e.target.value)
          }}
        >
          {choices.map((c) => (
            <option key={c.value} value={c.value}>
              {c.label}
            </option>
          ))}
        </select>
      </label>
      {!list && <p className="small muted">목록을 읽는 중…</p>}
      {list?.note && <p className="small muted">{list.note}</p>}
      {custom && (
        <label htmlFor={`${uid}-custom`}>
          모델 이름 직접 입력 (고급)
          <input
            id={`${uid}-custom`}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder={MODEL_EXAMPLES[kind] ?? ''}
            spellCheck={false}
            autoFocus
          />
        </label>
      )}
    </div>
  )
}

/** 동시 실행 수·제한 시간(피드백 1.3) — 평소에는 접어 두고, 기본값과 다르면 머리에 '바꾼 값 있음'. */
export function ProviderLimits({ value, onChange }: { value: ProviderConfig; onChange: (p: ProviderConfig) => void }) {
  const uid = useId()
  const defConc = defaultConcurrencyFor(value.kind)
  const defTimeout = defaultTimeoutFor(value.kind)
  const changed = limitsChanged(value.concurrency, value.timeout_s, defConc, defTimeout)
  return (
    <details className="fold provider-limits">
      <summary>
        고급 — 동시 실행 수·제한 시간 (문제가 있을 때만){changed && <span className="warn-text"> · 바꾼 값 있음</span>}
      </summary>
      <div className="grid-2">
        <label htmlFor={`${uid}-conc`}>
          동시 실행 수
          <input
            id={`${uid}-conc`}
            type="number"
            min={1}
            max={8}
            value={value.concurrency}
            onChange={(e) => onChange({ ...value, concurrency: Math.min(8, Math.max(1, Number(e.target.value) || 1)) })}
          />
          <span className="small muted">AI에게 동시에 몇 개까지 맡길지. 구독은 1 권장 (기본 {defConc})</span>
        </label>
        <label htmlFor={`${uid}-timeout`}>
          제한 시간(초)
          <input
            id={`${uid}-timeout`}
            type="number"
            min={5}
            step={5}
            value={value.timeout_s}
            onChange={(e) => onChange({ ...value, timeout_s: Math.max(5, Number(e.target.value) || defTimeout) })}
          />
          <span className="small muted">이 시간 안에 답이 없으면 실패로 처리 (기본 {defTimeout}초)</span>
        </label>
      </div>
      {changed && (
        <button type="button" className="secondary small-btn" onClick={() => onChange({ ...value, concurrency: defConc, timeout_s: defTimeout })}>
          기본값으로 되돌리기
        </button>
      )}
    </details>
  )
}

/** 안내 한 줄 — `…`로 감싼 명령은 역따옴표 없이 명령 상자(code)로 그린다. */
export function GuideLine({ text }: { text: string }) {
  const parts = text.split('`')
  if (parts.length < 3) return <>{text}</>
  return (
    <>
      {parts.map((part, i) => (i % 2 === 1 && i < parts.length - 1 ? <code key={i} className="cmd">{part}</code> : <span key={i}>{part}</span>))}
    </>
  )
}

/** 빈 문자열을 null로 바꿔 저장 형태를 맞춘다. */
export function normalizeProvider(p: ProviderConfig): ProviderConfig {
  return {
    ...p,
    name: p.name.trim(),
    base_url: p.base_url && p.base_url.trim() ? p.base_url.trim() : null,
    model: p.model && p.model.trim() ? p.model.trim() : null,
  }
}

interface FieldsProps {
  value: ProviderConfig
  onChange: (p: ProviderConfig) => void
  /** 'api'면 종류 고르기에 API 넷만 보인다(처음 실행의 고급·옵션 — 위 라디오의 구독 CLI와 겹치지 않게). */
  kinds?: 'api'
  /** 이름·종류 칸을 숨긴다(설정 'AI' 칸 — 종류는 위 라디오로 고른다). */
  compact?: boolean
  /** API 키가 저장돼 있는가 — 바뀌면 모델 목록을 다시 받는다 */
  keyPresent?: boolean
}

/** 종류별 입력칸 (이름·종류·주소·모델·옵션, 접힌 고급: 동시 실행·제한 시간) */
export function ProviderFields({ value, onChange, kinds, compact, keyPresent }: FieldsProps) {
  const uid = useId()
  const set = (patch: Partial<ProviderConfig>) => onChange({ ...value, ...patch })
  const isCli = isCliKind(value.kind)
  const isApi = value.kind.startsWith('api_')

  return (
    <div className="provider-fields">
      {!compact && (
      <div className="grid-2">
        <label htmlFor={`${uid}-name`}>
          표시 이름
          <input id={`${uid}-name`} value={value.name} onChange={(e) => set({ name: e.target.value })} placeholder="예: 클로드" />
        </label>
        <label htmlFor={`${uid}-kind`}>
          종류
          <select
            id={`${uid}-kind`}
            value={value.kind}
            onChange={(e) => onChange(switchKind(value, e.target.value as ProviderKind))}
          >
            <ProviderKindOptions only={kinds} />
          </select>
        </label>
      </div>
      )}
      {!isCli && (
        <label htmlFor={`${uid}-url`}>
          주소 {value.kind === 'openai_compat' ? '(필수)' : '(선택 — 비우면 공식 주소)'}
          <input
            id={`${uid}-url`}
            value={value.base_url ?? ''}
            onChange={(e) => set({ base_url: e.target.value })}
            placeholder={value.kind === 'openai_compat' ? 'https://주소/v1' : ''}
            required={value.kind === 'openai_compat'}
            inputMode="url"
          />
        </label>
      )}
      <ModelSelect
        key={value.kind}
        providerId={value.id}
        kind={value.kind}
        value={value.model ?? ''}
        onChange={(model) => set({ model })}
        keyPresent={keyPresent}
      />
      {value.kind === 'openai_compat' && (
        <label className="check">
          <input
            type="checkbox"
            checked={Boolean(value.options.disable_thinking)}
            onChange={(e) => set({ options: { ...value.options, disable_thinking: e.target.checked } })}
          />
          생각 모드 끄기 (응답이 빨라집니다)
        </label>
      )}
      {isCli && <p className="small muted">이 PC에 프로그램을 설치하고 구독 계정으로 로그인해 두면 됩니다. 키는 넣지 않습니다.</p>}
      {isApi && <p className="small muted">고급·옵션: API 키는 아래 키 칸에서 따로 저장합니다(설정 파일에는 남지 않습니다). 사용량만큼 요금이 듭니다.</p>}
      {value.kind === 'openai_compat' && <p className="small muted">고급·옵션: OpenAI 호환 API를 내는 주소라면 어디든 씁니다.</p>}
      <ProviderLimits value={value} onChange={onChange} />
    </div>
  )
}

interface KeyProps {
  providerId: string
  kind: ProviderKind
  present: boolean
  onChanged: () => void
}

/** 키 입력 — 값은 보여주지 않고 '저장됨'만 표시한다. */
export function ProviderKeyField({ providerId, kind, present, onChanged }: KeyProps) {
  const uid = useId()
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const need = kindNeedsKey(kind)
  if (need === 'none') return null

  const save = async () => {
    if (!value) return
    setBusy(true)
    setMsg(null)
    try {
      await api.putSecret(providerSecretName(providerId), value)
      setValue('')
      onChanged()
    } catch (e) {
      setMsg(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const remove = async () => {
    setBusy(true)
    setMsg(null)
    try {
      await api.deleteSecret(providerSecretName(providerId))
      onChanged()
    } catch (e) {
      setMsg(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="key-field">
      <label htmlFor={`${uid}-key`}>
        {kind === 'openai_compat' ? '접근 토큰 (선택)' : 'API 키 (필수)'}{' '}
        {present ? <Badge tone="ok">저장됨</Badge> : <Badge tone="plain">없음</Badge>}
        <input
          id={`${uid}-key`}
          type="password"
          autoComplete="off"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={present ? '바꾸려면 새 값을 넣으세요' : ''}
        />
      </label>
      <div className="row-gap">
        <button type="button" onClick={() => void save()} disabled={busy || !value}>
          키 저장
        </button>
        {present && (
          <button type="button" className="secondary" onClick={() => void remove()} disabled={busy}>
            키 지우기
          </button>
        )}
      </div>
      <p className="small muted">키는 이 PC의 보안 저장소(맥 키체인·윈도우 자격 증명 관리자)에만 저장됩니다.</p>
      {msg && (
        <p className="small error-text" role="alert">
          {msg}
        </p>
      )}
    </div>
  )
}

/** 점검 결과 — 설치·판 번호·로그인, 실패면 설치·로그인 방법과 다른 선택지(D7). */
export function ProviderStatusView({ status }: { status: ProviderStatus }) {
  const guide = status.guide ?? []
  const alts = status.alternatives ?? []
  const yesNo = (v: boolean | null | undefined, yes: string, no: string) =>
    v == null ? null : v ? <Badge tone="ok">{yes}</Badge> : <Badge tone="danger">{no}</Badge>
  // 서버가 쉬운 안내 뒤에 붙인 프로그램 원문(' — 자세히: …', app/llm/cli.py check_hint)은 접어 둔다
  const { head, detail } = splitErrorDetail(status.detail)
  return (
    <div className="provider-status">
      <p className="small">
        {status.ok ? <Badge tone="ok">연결됨</Badge> : <Badge tone="danger">실패</Badge>} {head}
        {status.model && <> · 모델 {status.model}</>}
        {status.elapsed_s != null && <> · {status.elapsed_s.toFixed(1)}초</>}
      </p>
      {detail && (
        <details className="small muted provider-status-detail">
          <summary>자세히(문제를 물어볼 때 보여 주세요)</summary>
          <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all', margin: 0 }}>{detail}</pre>
        </details>
      )}
      {(status.installed != null || status.version || status.logged_in != null) && (
        <p className="small row-gap wrap">
          {yesNo(status.installed, '설치됨', '설치 안 됨')}
          {status.version && <span className="muted">판 {status.version}</span>}
          {yesNo(status.logged_in, '로그인됨', '로그인 필요')}
        </p>
      )}
      {!status.ok && guide.length > 0 && (
        <ul className="small plain-list">
          {guide.map((g) => (
            <li key={g}>
              <GuideLine text={g} />
            </li>
          ))}
        </ul>
      )}
      {!status.ok && alts.length > 0 && (
        <>
          <p className="small muted">다른 선택지</p>
          <ul className="small plain-list muted">
            {alts.map((a) => (
              <li key={a}>
                <GuideLine text={a} />
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

/**
 * 연결 시험 버튼(D7) — 설치·판 번호·로그인을 짧은 실제 호출로 확인한다.
 * 저장된 공급자는 저장된 설정으로(POST /api/providers/{id}/check), 저장 전이거나 고치는 중이면
 * 지금 칸의 값으로(POST /api/providers/check) 시험한다. 키는 같은 id로 저장된 것을 쓴다.
 */
export function ProviderCheckButton({
  provider,
  useSaved,
  disabled,
  disabledReason,
  onResult,
  autoRun = false,
}: {
  provider: ProviderConfig
  useSaved: boolean
  disabled?: boolean
  disabledReason?: string
  onResult?: (s: ProviderStatus) => void
  /** 처음 그릴 때 한 번 저절로 시험한다(처음 실행 화면). */
  autoRun?: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<ProviderStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const ran = useRef(false)

  const run = async () => {
    setBusy(true)
    setStatus(null)
    setErr(null)
    try {
      const st = useSaved ? await api.checkProvider(provider.id) : await api.checkProviderConfig(normalizeProvider(provider))
      setStatus(st)
      onResult?.(st)
      window.dispatchEvent(new Event(AI_STATUS_EVENT)) // 위쪽 막대 상태 칩을 다시 읽게
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    if (!autoRun || ran.current) return
    ran.current = true
    void run()
    // 처음 한 번만 — run은 그릴 때마다 새로 만들어지므로 의존성에 넣지 않는다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoRun])

  return (
    <div className="check-result" aria-live="polite">
      <button type="button" onClick={() => void run()} disabled={busy || disabled}>
        {busy ? '시험 중… (최대 1분 30초)' : '연결 시험'}
      </button>
      {disabled && disabledReason && <span className="small muted"> {disabledReason}</span>}
      {status && <ProviderStatusView status={status} />}
      {err && (
        <p className="small error-text" role="alert">
          {err}
        </p>
      )}
    </div>
  )
}
