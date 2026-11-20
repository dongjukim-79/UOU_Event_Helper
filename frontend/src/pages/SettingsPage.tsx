import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  errorMessage,
  isAttendeePageModule,
  isPromoModule,
  isAccountingModule,
  localityOf,
  PROMO_VENDOR_FONT_LABELS,
  PROMO_VENDOR_FONTS,
  PROVIDER_KIND_LABELS,
  providerSecretName,
  type AttendeePageSettings,
  type FeatureRequestSettings,
  type BundleView,
  type ExporterCheck,
  type ExporterSettings,
  type ModuleView,
  type PromoSettings,
  type PromoVendorFont,
  type ProviderConfig,
  type Settings,
  type SettingsView,
  type ToolStatus,
} from '../api'
import { Badge, ErrorBox, InfoBox, LocalityBadge, newId } from '../components'
import { formatDateKo } from '../format'
import {
  blankProvider,
  EXTERNAL_NAME_NOTICE,
  normalizeProvider,
  ProviderCheckButton,
  ProviderFields,
  ProviderKeyField,
} from '../ProviderEditor'
import WebappSettingsCard from './stage5/WebappSettingsCard'
import ReceiptSettingsCard from './stage6/ReceiptSettingsCard'
import { InboxAdminSettingsCard, RequestConnectionCard } from './stage7/FeatureRequestSettingsCard'

// 옛 서버(4단계 전) 설정에는 promo가 없다 — 화면에서 고칠 때만 이 기본값(contracts.PromoSettings)으로 채운다
const DEFAULT_PROMO_SETTINGS: PromoSettings = {
  png_max_pixels: 18_000_000,
  variant_keep: 12,
  max_tokens: 9_000,
  min_pt: {},
  qr_min: {},
  safe_mm: {},
  qr_min_module_px: 6,
  fit_floor: 0.5,
  vendor_font: 'brand',
  post_approval: '',
}

export default function SettingsPage({ onSaved }: { onSaved: (v: SettingsView) => void }) {
  const [view, setView] = useState<SettingsView | null>(null)
  const [draft, setDraft] = useState<Settings | null>(null)
  const [modules, setModules] = useState<ModuleView[]>([])
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [newHoliday, setNewHoliday] = useState('')
  const [bundles, setBundles] = useState<BundleView[] | null>(null)
  const [newFontDir, setNewFontDir] = useState('')
  const [check, setCheck] = useState<ExporterCheck | null>(null)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)

  // 내보내기 점검은 저장된 설정(node 경로)으로 서버가 돌린다
  const runCheck = useCallback(async () => {
    setChecking(true)
    setCheckError(null)
    try {
      setCheck(await api.exporterCheck())
    } catch (e) {
      setCheckError(errorMessage(e))
    } finally {
      setChecking(false)
    }
  }, [])

  const load = useCallback(async () => {
    setError(null)
    try {
      const v = await api.getSettings()
      setView(v)
      setDraft(v.settings)
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [])

  // 키 저장·삭제 뒤에는 '저장됨' 표시만 새로 받는다(편집 중인 내용은 유지).
  const refreshSecrets = useCallback(async () => {
    try {
      const v = await api.getSettings()
      setView((old) => (old ? { ...old, secrets_present: v.secrets_present } : v))
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [])

  useEffect(() => {
    void load()
    api
      .getModules()
      .then(setModules)
      .catch(() => setModules([]))
    api
      .listBundles()
      .then(setBundles)
      .catch(() => setBundles([]))
    void runCheck()
  }, [load, runCheck])

  if (error && !draft) return <ErrorBox message={error} />
  if (!view || !draft) return <p className="muted">불러오는 중…</p>

  const savedIds = new Set(view.settings.providers.map((p) => p.id))
  const dirty = JSON.stringify(draft) !== JSON.stringify(view.settings)
  const set = (patch: Partial<Settings>) => {
    setSaved(false)
    setDraft({ ...draft, ...patch })
  }
  const providerById = new Map(draft.providers.map((p) => [p.id, p]))
  const exporter: ExporterSettings = draft.exporter ?? { node_path: null, font_dirs: [] }
  const setExporter = (patch: Partial<ExporterSettings>) => set({ exporter: { ...exporter, ...patch } })
  const exporterDirty = JSON.stringify(draft.exporter ?? null) !== JSON.stringify(view.settings.exporter ?? null)
  const defaultBundle = draft.default_bundle ?? 'example-default'
  const preciseProvider = draft.precise_provider ? providerById.get(draft.precise_provider) : undefined
  // 4단계 홍보물 설정 — 홍보물 모듈이 하나라도 열렸을 때만 보인다. 옛 서버(promo 없음)는 고칠 때만 기본값으로 채운다
  const promoOpen = modules.some((m) => isPromoModule(m.id) && m.implemented)
  // 5단계 참석자 페이지(웹 앱) 칸은 모듈 하나라도 열렸을 때만(설정 API도 그때만 열린다)
  const attendeeOpen = modules.some((m) => isAttendeePageModule(m.id) && m.implemented)
  // 6단계 영수증 인식 칸 — 영수증 모듈이 열렸을 때만. 값은 draft.accounting에 두고 [설정 저장]으로 함께 저장한다
  const receiptsOpen = modules.some((m) => isAccountingModule(m.id) && m.implemented)
  // 웹 앱 칸은 PUT /api/attendee-pages/settings로 따로 저장한다. 저장 응답을 view·draft 양쪽에 넣어
  // [설정 저장]이 옛 attendee_pages로 덮지 않게 한다(다른 칸의 편집 중인 내용은 그대로).
  const onAttendeeSaved = (s: AttendeePageSettings) => {
    setView((old) => (old ? { ...old, settings: { ...old.settings, attendee_pages: s } } : old))
    setDraft((old) => (old ? { ...old, attendee_pages: s } : old))
  }
  // 7단계 기능 요청·요청함 칸(scope 'app') — 모듈이 열렸을 때만(API도 그때만 열린다). 전용 경로로 따로 저장하고
  // 응답을 view·draft 양쪽(과 App의 상단 메뉴)에 넣어 [설정 저장]이 옛 feature_requests로 덮지 않게 한다
  const requestsOpen = modules.some((m) => m.id === 'feature_request' && m.implemented)
  const inboxOpen = modules.some((m) => m.id === 'feature_inbox' && m.implemented)
  const retroOpen = modules.some((m) => m.id === 'retro' && m.implemented)
  const onFeatureRequestsSaved = (fr: FeatureRequestSettings) => {
    const v = { ...view, settings: { ...view.settings, feature_requests: fr } }
    setView(v)
    onSaved(v) // 상단 메뉴('요청함')가 show_admin을 다시 본다
    setDraft((old) => (old ? { ...old, feature_requests: fr } : old))
  }
  // 요청 받는 곳 코드 연결·끊기는 연결 상태만 돌려준다 — 저장된 설정을 다시 읽어 feature_requests만 바꾼다
  const onConnectionSaved = async () => {
    try {
      const v = await api.getSettings()
      if (v.settings.feature_requests) onFeatureRequestsSaved(v.settings.feature_requests)
    } catch {
      /* 다음 [설정 저장] 전에 화면을 다시 열면 된다 */
    }
  }
  const retroPaths = draft.retro_library_paths ?? []
  // 7단계 '미리 써 보기 모듈'(stage7-design 9-4): 단계 공개로 열리지 않은 모듈만 고른다(환경변수로 연 것도 보임)
  const previewIds = draft.preview_modules ?? []
  const previewCandidates = modules.filter((m) => !m.implemented || m.preview || previewIds.includes(m.id))
  const promo: PromoSettings = draft.promo ?? DEFAULT_PROMO_SETTINGS
  const setPromo = (patch: Partial<PromoSettings>) => set({ promo: { ...promo, ...patch } })

  const setProvider = (i: number, p: ProviderConfig) => set({ providers: draft.providers.map((x, j) => (j === i ? p : x)) })
  const removeProvider = (id: string) => {
    const mp = Object.fromEntries(Object.entries(draft.module_providers).filter(([, pid]) => pid !== id))
    set({
      providers: draft.providers.filter((p) => p.id !== id),
      default_provider: draft.default_provider === id ? null : draft.default_provider,
      precise_provider: draft.precise_provider === id ? null : draft.precise_provider,
      module_providers: mp,
    })
  }

  const save = async () => {
    setBusy(true)
    setError(null)
    setSaved(false)
    try {
      const providers = draft.providers.map(normalizeProvider)
      const bad = providers.find((p) => p.kind === 'openai_compat' && !p.base_url)
      if (bad) throw new Error(`'${bad.name || bad.id}' 공급자의 주소를 입력하세요.`)
      if (!draft.events_root?.trim()) throw new Error('행사 루트 경로를 입력하세요.')
      const next: Settings = {
        ...draft,
        events_root: draft.events_root.trim(),
        providers: providers.map((p) => ({ ...p, name: p.name || p.id })),
        holidays_extra: [...draft.holidays_extra].sort(),
        brand_font_dir: draft.brand_font_dir?.trim() || null,
      }
      if (draft.retro_library_paths) {
        next.retro_library_paths = Array.from(new Set(draft.retro_library_paths.map((d) => d.trim()).filter(Boolean)))
      }
      if (draft.exporter) {
        next.exporter = {
          ...draft.exporter,
          node_path: draft.exporter.node_path?.trim() || null,
          font_dirs: Array.from(new Set(draft.exporter.font_dirs.map((d) => d.trim()).filter(Boolean))),
        }
      }
      // 지운 공급자를 정밀 모드 공급자로 가리키고 있으면 '같은 공급자'로 되돌린다
      if (next.precise_provider && !next.providers.some((p) => p.id === next.precise_provider)) next.precise_provider = null
      const removed = view.settings.providers.filter((p) => !next.providers.some((q) => q.id === p.id))
      const res = await api.putSettings(next)
      // 지운 공급자의 키는 보안 저장소에서도 지운다.
      for (const p of removed) {
        if (view.secrets_present[p.id]) await api.deleteSecret(providerSecretName(p.id)).catch(() => undefined)
      }
      const v = res && 'settings' in res ? res : await api.getSettings()
      setView(v)
      setDraft(v.settings)
      onSaved(v)
      setSaved(true)
      // 7단계 '미리 써 보기 모듈'이 바뀌었을 수 있다 — 열림 표시를 다시 받는다
      api
        .getModules()
        .then(setModules)
        .catch(() => undefined)
      // node 경로가 바뀌었으면 저장한 값으로 다시 점검한다
      if (JSON.stringify(next.exporter ?? null) !== JSON.stringify(view.settings.exporter ?? null)) void runCheck()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const effectiveProvider = (moduleId: string): ProviderConfig | undefined => {
    const pid = draft.module_providers[moduleId] ?? draft.default_provider
    return pid ? providerById.get(pid) : undefined
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>설정</h1>
        <div className="row-gap">
          {dirty && <span className="small warn-text">저장하지 않은 변경이 있습니다</span>}
          {saved && !dirty && <Badge tone="ok">저장됨</Badge>}
          <button type="button" onClick={() => void save()} disabled={busy || !dirty}>
            {busy ? '저장 중…' : '설정 저장'}
          </button>
        </div>
      </div>
      {error && <ErrorBox message={error} />}

      <section className="card">
        <h2>행사 루트</h2>
        <label htmlFor="s-root">
          행사 폴더를 모아 둘 경로
          <input id="s-root" value={draft.events_root ?? ''} onChange={(e) => set({ events_root: e.target.value })} spellCheck={false} />
        </label>
        <p className="small muted">바꾸면 새 경로 아래의 행사만 목록에 보입니다. 기존 폴더는 옮기지 않습니다.</p>
      </section>

      <section className="card">
        <h2>내 정보 (프로필)</h2>
        <div className="grid-2">
          {(
            [
              ['name', '이름'],
              ['department', '부서'],
              ['phone', '전화'],
              ['email', '이메일'],
            ] as const
          ).map(([k, label]) => (
            <label key={k} htmlFor={`s-p-${k}`}>
              {label}
              <input
                id={`s-p-${k}`}
                value={draft.profile[k]}
                autoComplete="off"
                onChange={(e) => set({ profile: { ...draft.profile, [k]: e.target.value } })}
              />
            </label>
          ))}
        </div>
      </section>

      <section className="card">
        <div className="page-head">
          <h2>모델 공급자</h2>
          <button
            type="button"
            className="secondary"
            onClick={() => set({ providers: [...draft.providers, blankProvider(newId('p'))] })}
          >
            공급자 추가
          </button>
        </div>
        {draft.providers.length === 0 && <p className="muted">등록된 공급자가 없습니다.</p>}
        {draft.providers.some((p) => localityOf(p) === 'external') && <InfoBox>외부 공급자: {EXTERNAL_NAME_NOTICE}</InfoBox>}
        {draft.providers.map((p, i) => {
          const isSaved = savedIds.has(p.id)
          return (
            <div key={p.id} className="provider-card">
              <div className="module-head">
                <strong>{p.name || '(이름 없음)'}</strong>
                <span className="row-gap">
                  <LocalityBadge locality={localityOf(p)} />
                  {draft.default_provider === p.id && <Badge tone="info">전역 기본</Badge>}
                  {!isSaved && <Badge tone="warn">저장 전</Badge>}
                </span>
              </div>
              <ProviderFields value={p} onChange={(np) => setProvider(i, np)} />
              <ProviderKeyField providerId={p.id} kind={p.kind} present={Boolean(view.secrets_present[p.id])} onChanged={() => void refreshSecrets()} />
              <div className="row-gap wrap">
                <ProviderCheckButton
                  providerId={p.id}
                  disabled={!isSaved || dirty}
                  disabledReason={!isSaved || dirty ? '설정을 저장한 뒤 시험할 수 있습니다.' : undefined}
                />
                <button
                  type="button"
                  className="danger"
                  onClick={() => {
                    if (window.confirm(`'${p.name || p.id}' 공급자를 지울까요? 설정을 저장하면 저장된 키도 함께 지워집니다.`)) removeProvider(p.id)
                  }}
                >
                  공급자 삭제
                </button>
              </div>
            </div>
          )
        })}
      </section>

      <section className="card">
        <h2>모델 지정</h2>
        <label htmlFor="s-default">
          전역 기본
          <select id="s-default" value={draft.default_provider ?? ''} onChange={(e) => set({ default_provider: e.target.value || null })}>
            <option value="">(없음)</option>
            {draft.providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name || p.id} — {PROVIDER_KIND_LABELS[p.kind]}
                {localityOf(p) === 'external' ? ' [외부]' : ''}
              </option>
            ))}
          </select>
        </label>
        {modules.length > 0 && (
          <div className="table-wrap">
            <table className="list stack">
              <caption className="sr-only">모듈별 공급자 지정</caption>
              <thead>
                <tr>
                  <th scope="col">모듈</th>
                  <th scope="col">단계</th>
                  <th scope="col">외부 모델</th>
                  <th scope="col">공급자</th>
                </tr>
              </thead>
              <tbody>
                {modules.map((m) => {
                  const eff = effectiveProvider(m.id)
                  const blocked = eff && !m.external_model_allowed && localityOf(eff) === 'external'
                  return (
                    <tr key={m.id}>
                      <td className="stack-title" data-label="모듈">
                        <strong>{m.name}</strong>
                        {!m.uses_llm && <div className="small muted">AI를 쓰지 않음</div>}
                        {m.handles_personal_data && <div className="small muted">개인정보 다룸 — 외부 전송 시 가림</div>}
                      </td>
                      <td className="nowrap" data-label="단계">{m.implemented ? '사용 가능' : `${m.stage}단계 예정`}</td>
                      <td className="nowrap" data-label="외부 모델">{m.external_model_allowed ? '허용' : <Badge tone="warn">금지</Badge>}</td>
                      <td data-label="공급자">
                        <label className="sr-only" htmlFor={`s-mod-${m.id}`}>
                          {m.name} 공급자
                        </label>
                        <select
                          id={`s-mod-${m.id}`}
                          value={draft.module_providers[m.id] ?? ''}
                          disabled={!m.uses_llm}
                          onChange={(e) => {
                            const mp = { ...draft.module_providers }
                            if (e.target.value) mp[m.id] = e.target.value
                            else delete mp[m.id]
                            set({ module_providers: mp })
                          }}
                        >
                          <option value="">(전역 기본 따름)</option>
                          {draft.providers.map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name || p.id}
                              {localityOf(p) === 'external' ? ' [외부]' : ''}
                            </option>
                          ))}
                        </select>
                        {blocked && (
                          <p className="small error-text">이 모듈은 외부 모델을 쓸 수 없어 호출이 막힙니다. 온프레미스 공급자를 고르세요.</p>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {previewCandidates.length > 0 && (
        <section className="card" aria-labelledby="s-preview-head">
          <h2 id="s-preview-head">미리 써 보기 모듈</h2>
          <p className="small muted">
            아직 공개 전인 모듈입니다. 이 PC에서만 열립니다. 써 본 뒤 기능 요청 탭으로 알려 주세요.
          </p>
          <div className="check-list">
            {previewCandidates.map((m) => (
              <label key={m.id} className="check">
                <input
                  type="checkbox"
                  checked={previewIds.includes(m.id) || !!m.env_flag}
                  disabled={!!m.env_flag}
                  onChange={(e) =>
                    set({
                      preview_modules: e.target.checked
                        ? [...previewIds, m.id]
                        : previewIds.filter((x) => x !== m.id),
                    })
                  }
                />{' '}
                {m.name} <span className="small muted">({m.stage}단계)</span>
                {m.env_flag && <span className="small muted"> — 환경변수(UOU_EVENT_HELPER_MODULES)로 열려 있어 여기서는 닫을 수 없습니다</span>}
              </label>
            ))}
          </div>
        </section>
      )}

      <section className="card">
        <div className="page-head">
          <h2>글 문서</h2>
          <Link to="/bundles" className="button secondary">
            양식 묶음 관리
          </Link>
        </div>
        <label htmlFor="s-bundle">
          새 행사의 기본 양식 묶음
          <select id="s-bundle" value={defaultBundle} onChange={(e) => set({ default_bundle: e.target.value })}>
            {bundles && !bundles.some((b) => b.id === defaultBundle) && <option value={defaultBundle}>{defaultBundle} (이 PC에 없음)</option>}
            {(bundles ?? []).map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
                {b.builtin ? ' (내장)' : ''}
              </option>
            ))}
          </select>
        </label>
        <p className="small muted">
          새 행사를 만들 때 이 묶음의 견본 서식·골격·추가 지침을 씁니다. 이미 만든 행사는 바뀌지 않습니다. 묶음이 이 PC에 없으면 내장 묶음으로 만듭니다.
        </p>
        {bundles && !bundles.some((b) => b.id === defaultBundle) && (
          <p className="small warn-text">지정한 기본 묶음 '{defaultBundle}'이 이 PC에 없습니다. 목록에서 다시 고르세요.</p>
        )}

        <label htmlFor="s-precise">
          정밀 모드 공급자
          <select id="s-precise" value={draft.precise_provider ?? ''} onChange={(e) => set({ precise_provider: e.target.value || null })}>
            <option value="">(문서에 지정한 공급자 그대로)</option>
            {draft.providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name || p.id} — {PROVIDER_KIND_LABELS[p.kind]}
                {localityOf(p) === 'external' ? ' [외부]' : ''}
              </option>
            ))}
          </select>
        </label>
        <p className="small muted">
          정밀 모드는 짧은 문서(공문·계획서·보도자료)를 생각(thinking)을 켜고 더 오래 기다려 만드는 선택지입니다. 시나리오에는 쓸 수 없습니다. 다른 공급자로 보내려면
          여기서 고르세요.
        </p>
        {preciseProvider && preciseProvider.kind !== 'openai_compat' && (
          <p className="small error-text">
            '{preciseProvider.name || preciseProvider.id}'는 정밀 모드(thinking)를 반영하지 않는 공급자라 정밀 모드 요청이 막힙니다. OpenAI 호환 공급자를 고르세요.
          </p>
        )}
        {preciseProvider && localityOf(preciseProvider) === 'external' && (
          <p className="small warn-text">외부 공급자입니다. 정밀 모드로 보낼 때도 이름 확인과 가림을 거칩니다.</p>
        )}
      </section>

      <section className="card">
        <div className="page-head">
          <h2>내보내기 (HWPX·PDF)</h2>
          <button type="button" className="secondary" disabled={checking} onClick={() => void runCheck()}>
            {checking ? '점검하는 중…' : '다시 점검'}
          </button>
        </div>
        <label htmlFor="s-node">
          Node.js 실행 파일 경로 (선택)
          <input
            id="s-node"
            value={exporter.node_path ?? ''}
            placeholder="비워 두면 PATH의 node"
            spellCheck={false}
            onChange={(e) => setExporter({ node_path: e.target.value || null })}
          />
        </label>
        <p className="small muted">Node.js 20 이상이 필요합니다. 여러 버전이 깔려 있으면 쓸 node의 전체 경로를 넣으세요.</p>

        <div className="row-gap wrap">
          <label htmlFor="s-fontdir">
            글꼴 폴더 추가
            <input id="s-fontdir" value={newFontDir} spellCheck={false} placeholder="이 PC의 글꼴 폴더 전체 경로" onChange={(e) => setNewFontDir(e.target.value)} />
          </label>
          <button
            type="button"
            className="secondary"
            disabled={!newFontDir.trim() || exporter.font_dirs.includes(newFontDir.trim())}
            onClick={() => {
              setExporter({ font_dirs: [...exporter.font_dirs, newFontDir.trim()] })
              setNewFontDir('')
            }}
          >
            폴더 추가
          </button>
        </div>
        <p className="small muted">
          PDF를 그릴 때 찾아볼 글꼴 폴더입니다. 한컴 글꼴(신명조 등)은 앱에 들어 있지 않으니, 한글이 깔린 PC의 글꼴 폴더를 넣으면 PDF 모양이 HWPX와 더
          비슷해집니다.
        </p>
        {exporter.font_dirs.length > 0 && (
          <ul className="plain-list">
            {exporter.font_dirs.map((d) => (
              <li key={d} className="row-gap" style={{ minWidth: 0 }}>
                <span className="small" style={{ overflowWrap: 'anywhere', minWidth: 0 }}>
                  {d}
                </span>
                <button
                  type="button"
                  className="secondary small-btn"
                  aria-label={`글꼴 폴더 ${d} 빼기`}
                  onClick={() => setExporter({ font_dirs: exporter.font_dirs.filter((x) => x !== d) })}
                >
                  빼기
                </button>
              </li>
            ))}
          </ul>
        )}

        <h3>내보내기 점검</h3>
        {exporterDirty && <p className="small warn-text">점검은 저장된 설정으로 합니다. 바꾼 경로는 설정을 저장한 뒤 다시 점검됩니다.</p>}
        {checkError && <ErrorBox message={checkError} />}
        {!check && !checkError && <p className="muted">점검하는 중…</p>}
        {check && <ExporterCheckView check={check} />}
      </section>

      <section className="card">
        <h2>화면 서체</h2>
        <label htmlFor="s-font">
          학교 서체 폴더 (선택)
          <input
            id="s-font"
            value={draft.brand_font_dir ?? ''}
            placeholder="비워 두면 앱 폴더의 Claude_Design_MD_UOU/UOU_CI_font"
            onChange={(e) => set({ brand_font_dir: e.target.value || null })}
            spellCheck={false}
          />
        </label>
        <p className="small muted">
          윤고딕(YDYGO135·155·165.ttf)이 든 폴더의 전체 경로입니다. 윤고딕은 상용 서체라 앱에 들어 있지 않으므로, 학교에서 받은 서체 파일이 있는 PC에서만
          적용됩니다. 폴더나 파일이 없으면 Pretendard·맑은 고딕 같은 대체 서체로 보입니다. 저장한 뒤 화면을 새로 고치면 반영됩니다.
        </p>
      </section>

      {promoOpen && (
        <section className="card" aria-labelledby="s-promo-h">
          <h2 id="s-promo-h">홍보물</h2>
          <label htmlFor="s-vendor-font">
            업체·배포 파일 글꼴
            <select
              id="s-vendor-font"
              value={promo.vendor_font}
              onChange={(e) => setPromo({ vendor_font: e.target.value as PromoVendorFont })}
            >
              {PROMO_VENDOR_FONTS.map((f) => (
                <option key={f} value={f}>
                  {PROMO_VENDOR_FONT_LABELS[f]}
                </option>
              ))}
            </select>
          </label>
          <p className="small muted">
            현수막·배너 시안, 발주 지시서, 진행 슬라이드, 배포용 PNG처럼 앱 밖으로 나가는 파일의 글꼴입니다. 기본은 학교 서체(윤고딕)이고, 윤고딕 파일은
            위 <strong>화면 서체 → 학교 서체 폴더</strong>에 넣은 경로에서만 찾습니다(상용 서체라 앱에 들어 있지 않습니다). 그 폴더에 윤고딕이 없으면 앱에
            들어 있는 Pretendard로 대신 만들고, 검사 판에 &lsquo;글꼴 대체&rsquo;로 알립니다. 업체에 윤고딕 파일을 보내지 않으려면 Pretendard를 고르세요.
          </p>
          <label htmlFor="s-post-approval">
            교내 게시 승인처 (선택)
            <input
              id="s-post-approval"
              value={promo.post_approval}
              placeholder="예: 학생지원팀 — 비워 두면 지시서에 [확인 필요]"
              onChange={(e) => setPromo({ post_approval: e.target.value })}
            />
          </label>
          <p className="small muted">교내 현수막 게시를 승인하는 부서입니다. 발주 지시서의 안내 줄에 들어갑니다.</p>
        </section>
      )}

      {attendeeOpen && <WebappSettingsCard value={view.settings.attendee_pages} onSaved={onAttendeeSaved} />}

      {receiptsOpen && <ReceiptSettingsCard value={draft.accounting} onChange={(a) => set({ accounting: a })} />}

      {requestsOpen && <RequestConnectionCard value={view.settings.feature_requests} onSaved={onConnectionSaved} />}
      {inboxOpen && (
        <InboxAdminSettingsCard
          key={view.settings.feature_requests?.inbox_admin_url ?? ''}
          value={view.settings.feature_requests}
          onSaved={onFeatureRequestsSaved}
        />
      )}

      {retroOpen && (
        <section className="card" aria-labelledby="s-retro-lib-h">
          <h2 id="s-retro-lib-h">지난 회고 공유 폴더</h2>
          <p className="small muted">
            다른 PC에서 내보낸 확정 회고(.uouretro.json)를 둔 폴더입니다. 행사 화면 '지난 회고' 후보에 함께 뜹니다. [설정 저장]으로 저장합니다.
          </p>
          {retroPaths.map((path, i) => (
            <div key={i} className="row-gap wrap">
              <input
                type="text"
                value={path}
                aria-label={`공유 폴더 ${i + 1}`}
                onChange={(e) => set({ retro_library_paths: retroPaths.map((x, j) => (j === i ? e.target.value : x)) })}
              />
              <button
                type="button"
                className="secondary small-btn"
                onClick={() => set({ retro_library_paths: retroPaths.filter((_, j) => j !== i) })}
              >
                빼기
              </button>
            </div>
          ))}
          <button type="button" className="secondary small-btn" onClick={() => set({ retro_library_paths: [...retroPaths, ''] })}>
            폴더 더하기
          </button>
        </section>
      )}

      <section className="card">
        <h2>공휴일 추가</h2>
        <p className="small muted">법정 공휴일은 앱에 들어 있습니다. 개교기념일·대체휴일 등 더 쉬는 날을 넣으면 행사 전 업무는 앞 평일로, 행사 뒤 업무는 다음 평일로 옮깁니다. 내장 목록에 없는 연도의 공휴일도 여기에 넣으세요.</p>
        <div className="row-gap wrap">
          <label htmlFor="s-hol">
            날짜
            <input id="s-hol" type="date" value={newHoliday} onChange={(e) => setNewHoliday(e.target.value)} />
          </label>
          <button
            type="button"
            className="secondary"
            disabled={!newHoliday || draft.holidays_extra.includes(newHoliday)}
            onClick={() => {
              set({ holidays_extra: [...draft.holidays_extra, newHoliday].sort() })
              setNewHoliday('')
            }}
          >
            휴일 추가
          </button>
        </div>
        {draft.holidays_extra.length > 0 && (
          <ul className="plain-list">
            {draft.holidays_extra.map((d) => (
              <li key={d} className="row-gap">
                {formatDateKo(d)}
                <button
                  type="button"
                  className="secondary small-btn"
                  aria-label={`${formatDateKo(d)} 휴일 빼기`}
                  onClick={() => set({ holidays_extra: draft.holidays_extra.filter((x) => x !== d) })}
                >
                  빼기
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="actions sticky-actions">
        {dirty ? <span className="small warn-text">저장하지 않은 변경이 있습니다</span> : <span className="small muted">변경 없음</span>}
        <button type="button" onClick={() => void save()} disabled={busy || !dirty}>
          {busy ? '저장 중…' : '설정 저장'}
        </button>
      </div>
    </div>
  )
}

// ---- 내보내기 점검 결과 (GET /api/exporter/check, docs/stage2-design.md 5-3) ----

function ToolBadge({ s }: { s: ToolStatus }) {
  return s.ok ? <Badge tone="ok">정상</Badge> : <Badge tone="danger">문제</Badge>
}

function ExporterCheckView({ check }: { check: ExporterCheck }) {
  const rows: Array<[string, string, ToolStatus, string?]> = [
    ['node', 'Node.js', check.node, '20 이상'],
    ['kordoc', 'kordoc (HWPX 만들기)', check.kordoc, check.kordoc_expected ? `${check.kordoc_expected} 고정` : undefined],
    ['playwright', 'Playwright', check.playwright],
    ['chromium', '헤드리스 Chromium (PDF 인쇄)', check.chromium],
  ]
  return (
    <div className="check-result" role="status" aria-live="polite">
      <div className="row-gap wrap">
        <span>
          HWPX {check.hwpx_ok ? <Badge tone="ok">만들 수 있음</Badge> : <Badge tone="danger">만들 수 없음</Badge>}
        </span>
        <span>
          PDF {check.pdf_ok ? <Badge tone="ok">만들 수 있음</Badge> : <Badge tone="danger">만들 수 없음</Badge>}
        </span>
      </div>
      <div className="table-wrap">
        <table className="list stack">
          <caption className="sr-only">내보내기 도구 점검</caption>
          <thead>
            <tr>
              <th scope="col">도구</th>
              <th scope="col">상태</th>
              <th scope="col">버전</th>
              <th scope="col">설명</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([key, label, s, need]) => (
              <tr key={key}>
                <td className="stack-title" data-label="도구">
                  <strong>{label}</strong>
                  {need && <div className="small muted">필요: {need}</div>}
                </td>
                <td className="nowrap" data-label="상태">
                  <ToolBadge s={s} />
                </td>
                <td className="nowrap" data-label="버전">
                  {s.version ?? '—'}
                </td>
                <td data-label="설명">
                  <span className="small">{s.detail || '—'}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {check.messages.length > 0 && (
        <ul className="small">
          {check.messages.map((m, i) => (
            <li key={i}>{m}</li>
          ))}
        </ul>
      )}
      {!check.ok && (
        <p className="small muted">
          설치 방법은 앱 폴더의 설치 스크립트(scripts/install.sh, install.ps1)를 보세요. 내보내기가 안 돼도 원고 쓰기·본문 복사는 됩니다.
        </p>
      )}
    </div>
  )
}
