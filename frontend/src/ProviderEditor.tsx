import { useId, useState } from 'react'
import {
  api,
  errorMessage,
  localityOf,
  PROVIDER_KIND_LABELS,
  PROVIDER_KINDS,
  providerSecretName,
  type ProviderConfig,
  type ProviderKind,
  type ProviderStatus,
} from './api'
import { Badge, LocalityBadge } from './components'

export function kindNeedsKey(kind: ProviderKind): 'required' | 'optional' | 'none' {
  if (kind.startsWith('api_')) return 'required'
  if (kind === 'openai_compat') return 'optional'
  return 'none'
}

export function blankProvider(id: string): ProviderConfig {
  return {
    id,
    name: '',
    kind: 'openai_compat',
    base_url: '',
    model: '',
    options: { disable_thinking: true },
    concurrency: 2,
    timeout_s: 180,
  }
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

export const EXTERNAL_NAME_NOTICE = '이름은 명단·프로필에 있는 것만 가려집니다. 자유 입력란에 적은 다른 사람 이름은 그대로 나갑니다.'

interface FieldsProps {
  value: ProviderConfig
  onChange: (p: ProviderConfig) => void
}

/** 종류별 입력칸 (이름·종류·주소·모델·옵션·동시 실행·제한 시간) */
export function ProviderFields({ value, onChange }: FieldsProps) {
  const uid = useId()
  const set = (patch: Partial<ProviderConfig>) => onChange({ ...value, ...patch })
  const locality = localityOf(value)
  const isCli = value.kind.startsWith('cli_')
  const isApi = value.kind.startsWith('api_')

  return (
    <div className="provider-fields">
      <div className="grid-2">
        <label htmlFor={`${uid}-name`}>
          표시 이름
          <input id={`${uid}-name`} value={value.name} onChange={(e) => set({ name: e.target.value })} placeholder="예: 내 온프레미스 모델" />
        </label>
        <label htmlFor={`${uid}-kind`}>
          종류
          <select
            id={`${uid}-kind`}
            value={value.kind}
            onChange={(e) => {
              const kind = e.target.value as ProviderKind
              set({ kind, concurrency: kind === 'openai_compat' ? 2 : kind.startsWith('cli_') ? 1 : 3 })
            }}
          >
            {PROVIDER_KINDS.map((k) => (
              <option key={k} value={k}>
                {PROVIDER_KIND_LABELS[k]}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="row-gap">
        <LocalityBadge locality={locality} />
        <span className="muted small">
          {locality === 'external'
            ? '학외로 요청이 나갑니다. 보내기 전에 개인정보를 가립니다.'
            : '주소가 학내·tailnet·사설망이면 온프레미스로 봅니다. 그 밖의 주소는 학외로 보고 개인정보를 가립니다. 주소로 자동 판정되며 바꿀 수 없습니다.'}
        </span>
      </p>
      {locality === 'external' && <p className="small warn-text">{EXTERNAL_NAME_NOTICE}</p>}

      {!isCli && (
        <label htmlFor={`${uid}-url`}>
          주소 {value.kind === 'openai_compat' ? '(필수)' : '(선택 — 비우면 공식 주소)'}
          <input
            id={`${uid}-url`}
            value={value.base_url ?? ''}
            onChange={(e) => set({ base_url: e.target.value })}
            placeholder={value.kind === 'openai_compat' ? 'http://서버주소:포트/v1' : ''}
            required={value.kind === 'openai_compat'}
            inputMode="url"
          />
        </label>
      )}
      <label htmlFor={`${uid}-model`}>
        모델 {isCli ? '(선택 — 비우면 CLI 기본)' : ''}
        <input id={`${uid}-model`} value={value.model ?? ''} onChange={(e) => set({ model: e.target.value })} />
      </label>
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
      {isCli && <p className="small muted">이 PC에 해당 CLI가 설치되고 로그인돼 있어야 합니다. 키를 따로 넣지 않습니다.</p>}
      {isApi && <p className="small muted">API 키는 아래 키 칸에서 따로 저장합니다(설정 파일에는 남지 않습니다).</p>}
      <div className="grid-2">
        <label htmlFor={`${uid}-conc`}>
          동시 실행 수
          <input
            id={`${uid}-conc`}
            type="number"
            min={1}
            max={8}
            value={value.concurrency}
            onChange={(e) => set({ concurrency: Math.min(8, Math.max(1, Number(e.target.value) || 1)) })}
          />
        </label>
        <label htmlFor={`${uid}-timeout`}>
          제한 시간(초)
          <input
            id={`${uid}-timeout`}
            type="number"
            min={5}
            step={5}
            value={value.timeout_s}
            onChange={(e) => set({ timeout_s: Math.max(5, Number(e.target.value) || 180) })}
          />
        </label>
      </div>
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

/** 연결 시험 버튼 — 저장된 공급자만 시험할 수 있다. */
export function ProviderCheckButton({ providerId, disabled, disabledReason }: { providerId: string; disabled?: boolean; disabledReason?: string }) {
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<ProviderStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const run = async () => {
    setBusy(true)
    setStatus(null)
    setErr(null)
    try {
      setStatus(await api.checkProvider(providerId))
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="check-result" aria-live="polite">
      <button type="button" onClick={() => void run()} disabled={busy || disabled}>
        {busy ? '시험 중…' : '연결 시험'}
      </button>
      {disabled && disabledReason && <span className="small muted"> {disabledReason}</span>}
      {status && (
        <p className="small">
          {status.ok ? <Badge tone="ok">연결됨</Badge> : <Badge tone="danger">실패</Badge>} {status.detail}
          {status.model && <> · 모델 {status.model}</>}
          {status.elapsed_s != null && <> · {status.elapsed_s.toFixed(1)}초</>}
        </p>
      )}
      {err && (
        <p className="small error-text" role="alert">
          {err}
        </p>
      )}
    </div>
  )
}
