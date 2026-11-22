import { useCallback, useEffect, useRef, useState, type FocusEvent, type FormEvent, type ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  api,
  ApiError,
  CLI_PROVIDER_KINDS,
  errorMessage,
  fontsApi,
  isAttendeePageModule,
  isPromoModule,
  isAccountingModule,
  isCliKind,
  PROMO_VENDOR_FONT_LABELS,
  PROMO_VENDOR_FONTS,
  PROVIDER_KIND_LABELS,
  providerSecretName,
  type AttendeePageSettings,
  type FeatureRequestSettings,
  type BundleView,
  type ExporterCheck,
  type ExporterSettings,
  type HolidayList,
  type ModuleView,
  type PromoSettings,
  type PromoVendorFont,
  type ProviderConfig,
  type ProviderKind,
  type Settings,
  type SettingsView,
  type SetupDefaults,
  type ToolStatus,
} from '../api'
import { exportSummary, kindRadioLabel, overrideCount } from '../aiSettingsLogic'
import { commitOn, dirtyGroups, groupProblem, normalizeSettings, SAVE_GROUPS, SAVED_FLASH_MS, takeGroup, withGroup, type SaveGroup } from '../settingsSaveLogic'
import { Badge, ErrorBox, InfoBox, newId } from '../components'
import { FolderField } from '../components/FolderField'
import { LeaveGuardDialog, useLeaveGuard } from '../hooks/useLeaveGuard'
import { isRootError, looksAbsolute, removeProviderConfirm } from '../setupLogic'
import { formatDateKo } from '../format'
import {
  blankProvider,
  normalizeProvider,
  ProviderCheckButton,
  ProviderFields,
  ProviderKeyField,
} from '../ProviderEditor'
import FontsSettingsCard from './FontsSettingsCard'
import McpConnectorCard from './McpConnectorCard'
import WebappSettingsCard from './stage5/WebappSettingsCard'
import ReceiptSettingsCard from './stage6/ReceiptSettingsCard'
import { RequestConnectionCard } from './stage7/FeatureRequestSettingsCard'

// 'AI' 칸의 종류 라디오로 고를 때 새로 만드는 구독 CLI 공급자(처음 실행 화면과 같은 id·이름)
const CLI_IDS: Record<string, { id: string; name: string }> = {
  cli_claude: { id: 'claude', name: '클로드' },
  cli_codex: { id: 'codex', name: '코덱스' },
  cli_gemini: { id: 'gemini', name: '제미나이' },
}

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
  const [, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [newHoliday, setNewHoliday] = useState('')
  const [bundles, setBundles] = useState<BundleView[] | null>(null)
  const [holidayList, setHolidayList] = useState<HolidayList | null>(null)
  // 바꾸면 바로 저장(칸 묶음 단위) — 저장한 묶음 옆에 '저장됨'을 잠깐, 저장 못 한 까닭은 그 칸 옆에
  const [flash, setFlash] = useState<Partial<Record<SaveGroup, number>>>({})
  const [groupError, setGroupError] = useState<Partial<Record<SaveGroup, string>>>({})
  const [pending, setPending] = useState<SaveGroup[]>([])
  const [editing, setEditing] = useState<SaveGroup | null>(null)
  const viewRef = useRef<SettingsView | null>(null)
  const chain = useRef<Promise<void>>(Promise.resolve())
  const [check, setCheck] = useState<ExporterCheck | null>(null)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)
  // 저장 실패 — 누른 자리(아래 고정 막대)에도 보이고, 행사 루트 오류는 그 칸으로 스크롤·초점을 옮긴다
  const [rootError, setRootError] = useState<string | null>(null)
  const [rootMissing, setRootMissing] = useState(false) // 없는 폴더 — [폴더 만들고 저장]을 보인다
  const [showError, setShowError] = useState(0)
  const [saveFailed, setSaveFailed] = useState(false)
  const [defaults, setDefaults] = useState<SetupDefaults | null>(null)
  const topErrorRef = useRef<HTMLDivElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const aiRef = useRef<HTMLElement>(null)
  const errorOnRoot = useRef(false)
  // 접힌 칸 속 칸이 틀렸을 때 — 그 칸을 펼쳐 이리로 옮긴다(맨 위 오류 상자 대신)
  const errorTarget = useRef<HTMLElement | null>(null)
  const location = useLocation()
  // 위쪽 막대의 AI 상태 칩을 누르면 이 화면의 'AI' 칸으로 옮긴다(App.tsx가 state.focus = 'ai'로 연다)
  const focusAi = (location.state as { focus?: string } | null)?.focus === 'ai'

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
    api
      .getSetupDefaults()
      .then(setDefaults)
      .catch(() => undefined)
    fontsApi
      .holidays()
      .then(setHolidayList)
      .catch(() => setHolidayList(null))
  }, [load, runCheck])

  viewRef.current = view

  // ---- 바꾸면 바로 저장 ----
  // 한 묶음만 '저장된 설정' 위에 얹어 지금 PUT으로 보낸다(다른 칸의 고치는 중인 값은 함께 가지 않는다).
  // 차례대로 하나씩 보낸다(앞 저장의 응답 위에 다음 묶음을 얹는다).
  const commitGroup = useCallback(
    (group: SaveGroup, snapshot: Settings) => {
      chain.current = chain.current.then(async () => {
        const base = viewRef.current
        if (!base) return
        const norm = (x: Settings) => normalizeSettings(x, (p) => normalizeProvider(p as unknown as ProviderConfig) as unknown as Record<string, unknown>)
        if (!dirtyGroups(base.settings, snapshot, (p) => normalizeProvider(p as unknown as ProviderConfig) as unknown as Record<string, unknown>).includes(group)) return
        const problem = groupProblem(snapshot, group)
        if (problem) {
          setGroupError((g) => ({ ...g, [group]: problem }))
          return
        }
        setGroupError((g) => ({ ...g, [group]: undefined }))
        const next = norm(withGroup(base.settings, snapshot, group))
        try {
          const v = await api.putSettings(next)
          if (group === 'ai') {
            // 지운 공급자의 키는 보안 저장소에서도 지운다
            for (const p of base.settings.providers) {
              if (!v.settings.providers.some((q) => q.id === p.id) && base.secrets_present[p.id])
                await api.deleteSecret(providerSecretName(p.id)).catch(() => undefined)
            }
          }
          viewRef.current = v
          setView(v)
          // 저장하는 동안 그 묶음을 또 고쳤으면 고친 값을 지킨다
          setDraft((old) => {
            if (!old) return v.settings
            const keys = SAVE_GROUPS[group] as readonly string[]
            const o = old as unknown as Record<string, unknown>
            const sn = snapshot as unknown as Record<string, unknown>
            const unchanged = keys.every((k) => JSON.stringify(o[k] ?? null) === JSON.stringify(sn[k] ?? null))
            return unchanged ? takeGroup(old, v.settings, group) : old
          })
          onSaved(v)
          setSaveFailed(false)
          if (group === 'root') {
            setRootError(null)
            setRootMissing(false)
            setError(null)
          }
          const at = Date.now()
          setFlash((f) => ({ ...f, [group]: at }))
          window.setTimeout(() => setFlash((f) => (f[group] === at ? { ...f, [group]: undefined } : f)), SAVED_FLASH_MS)
          if (group === 'preview')
            api
              .getModules()
              .then(setModules)
              .catch(() => undefined)
          if (group === 'exporter') void runCheck()
        } catch (e) {
          const msg = errorMessage(e)
          const code = e instanceof ApiError ? e.code : undefined
          if (group === 'root') {
            // 없는 폴더는 확인이 필요하다 — [폴더 만들고 저장]을 보인다(저절로 만들지 않는다)
            setRootError(msg)
            setRootMissing(code === 'folder_missing')
          } else {
            setGroupError((g) => ({ ...g, [group]: msg }))
          }
        }
      })
    },
    [onSaved, runCheck],
  )

  // 칸을 바꾼 바로 그 화면(바뀐 값이 draft에 들어간 뒤)에서 보낸다
  useEffect(() => {
    if (pending.length === 0 || !draft) return
    const groups = pending
    setPending([])
    for (const g of groups) commitGroup(g, draft)
  }, [pending, draft, commitGroup])

  useEffect(() => {
    if (!showError) return
    const target = errorTarget.current ?? (errorOnRoot.current ? rootRef.current : topErrorRef.current)
    target?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    target?.focus({ preventScroll: true })
    // 오류가 새로 났을 때만 옮긴다 — 칸을 고치는 동안(rootError가 지워질 때) 초점을 빼앗지 않게
  }, [showError])

  const loaded = !!view
  useEffect(() => {
    if (!loaded || !focusAi) return
    aiRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    aiRef.current?.focus({ preventScroll: true })
  }, [loaded, focusAi, location.key])

  // 저장하지 않은 고침이 있으면 창 닫기·다른 메뉴 이동을 붙잡는다(공용 훅)
  // 바로 저장하므로 대부분 비어 있다 — 남는 것은 저장 전 검사에 걸린 칸(주소 없는 AI 등)이나 고치는 중인 글자 칸
  const dirtyList =
    view && draft
      ? dirtyGroups(view.settings, draft, (p) => normalizeProvider(p as unknown as ProviderConfig) as unknown as Record<string, unknown>)
      : []
  const dirty = dirtyList.length > 0
  // MCP 칸은 [설정 저장]과 따로 [이 범위로 적용]으로 적용된다 — 고르기만 하고 적용 안 한 것도 함께 묻는다
  const [mcpPending, setMcpPending] = useState(false)
  const guard = useLeaveGuard(dirty || mcpPending)
  // 아래 저장 막대는 저장 안 된 것이 남았을 때만 — 지금 글자를 치고 있는 칸(벗어나면 저장됨)은 세지 않는다
  const barDirty = dirtyList.some((g) => g !== editing)

  if (error && !draft) return <ErrorBox message={error} />
  if (!view || !draft) return <p className="muted">불러오는 중…</p>

  const savedIds = new Set(view.settings.providers.map((p) => p.id))
  const set = (patch: Partial<Settings>) => {
    setSaved(false)
    setDraft({ ...draft, ...patch })
  }
  const commitNow = (group: SaveGroup) => setPending((p) => [...p, group])
  // 칸 묶음: 고르기 칸은 바꾸는 즉시, 글자 칸은 벗어날 때 그 묶음만 저장한다(비밀 칸·버튼은 빼고)
  const zone = (group: SaveGroup) => ({
    onChange: (e: FormEvent) => {
      if (commitOn(e.target as HTMLInputElement, 'change')) commitNow(group)
    },
    onFocus: () => setEditing(group),
    onBlur: (e: FocusEvent) => {
      if (commitOn(e.target as HTMLInputElement, 'blur')) commitNow(group)
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setEditing((g) => (g === group ? null : g))
    },
  })
  // 폴더 선택 창으로 고른 값은 바로, '직접 입력' 칸에 치는 중이면 벗어날 때(zone의 onBlur) 저장한다
  const commitUnlessTyping = (group: SaveGroup) =>
    window.setTimeout(() => {
      const a = document.activeElement
      if (!(a instanceof HTMLInputElement && commitOn(a, 'blur'))) commitNow(group)
    }, 0)
  // 칸 옆 '저장됨'(1.5초) 또는 저장하지 못한 까닭
  const mark = (group: SaveGroup): ReactNode =>
    groupError[group] ? (
      <span className="small error-text saved-mark" role="status">
        저장 안 됨: {groupError[group]}
      </span>
    ) : flash[group] ? (
      <span className="small saved-mark is-saved" role="status">
        저장됨
      </span>
    ) : null
  const providerById = new Map(draft.providers.map((p) => [p.id, p]))
  const exporter: ExporterSettings = draft.exporter ?? { node_path: null, font_dirs: [] }
  const setExporter = (patch: Partial<ExporterSettings>) => set({ exporter: { ...exporter, ...patch } })
  const exporterDirty = JSON.stringify(draft.exporter ?? null) !== JSON.stringify(view.settings.exporter ?? null)
  const defaultBundle = draft.default_bundle ?? 'example-default'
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
  // 7단계 기능 요청 칸(scope 'app'; 요청함 관리자 설정은 요청함 화면 안으로 옮김) — 모듈이 열렸을 때만(API도 그때만 열린다). 전용 경로로 따로 저장하고
  // 응답을 view·draft 양쪽(과 App의 상단 메뉴)에 넣어 [설정 저장]이 옛 feature_requests로 덮지 않게 한다
  const requestsOpen = modules.some((m) => m.id === 'feature_request' && m.implemented)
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
  // 7단계 '미리 써 보기 모듈'(stage7-design 9-4): 단계 공개로 열리지 않은 모듈만 고른다(환경변수로 연 것도 보임).
  // 2단계 글 문서는 2026-11-21부터 모두 공개(docs/mcp-design.md 12장 2) — 예전에 골라 둔 id가 남아 있어도 후보에서 뺀다
  // (implemented이고 preview가 아니면 단계 공개로 열린 것). 저장된 값은 그대로 두어 지우지 않는다.
  const previewIds = draft.preview_modules ?? []
  const previewCandidates = modules.filter((m) => !m.implemented || m.preview)
  const promo: PromoSettings = draft.promo ?? DEFAULT_PROMO_SETTINGS
  const setPromo = (patch: Partial<PromoSettings>) => set({ promo: { ...promo, ...patch } })

  const setProvider = (i: number, p: ProviderConfig) => set({ providers: draft.providers.map((x, j) => (j === i ? p : x)) })
  const removeProvider = (id: string) => {
    const mp = Object.fromEntries(Object.entries(draft.module_providers).filter(([, pid]) => pid !== id))
    set({
      providers: draft.providers.filter((p) => p.id !== id),
      default_provider: draft.default_provider === id ? null : draft.default_provider,
      module_providers: mp,
    })
  }

  const fail = (message: string, onRoot: boolean, missing = false) => {
    errorTarget.current = null
    setError(message)
    setRootError(onRoot ? message : null)
    errorOnRoot.current = onRoot
    setRootMissing(missing)
    setSaveFailed(true)
    setShowError((n) => n + 1)
  }
  const rootExample = defaults?.events_root ?? ''

  const save = async (opts?: { createRoot?: boolean }) => {
    setError(null)
    setRootError(null)
    setRootMissing(false)
    setSaveFailed(false)
    setSaved(false)
    const providers = draft.providers.map(normalizeProvider)
    const bad = providers.find((p) => p.kind === 'openai_compat' && !p.base_url)
    if (bad) {
      fail(bad.name ? `'${bad.name}'의 주소를 입력하세요.` : '새로 넣은 AI(이름 없음)의 주소를 입력하세요.', false)
      // 주소 칸이 접힌 '고급' 안에 있으면 보이지 않는다 — 감싼 접이식을 모두 펼치고 그 칸으로 옮긴다
      const card = document.getElementById(bad.id === draft.default_provider ? 's-prov-main' : `s-prov-${bad.id}`)
      for (let el = card?.parentElement; el; el = el.parentElement) if (el instanceof HTMLDetailsElement) el.open = true
      errorTarget.current = card?.querySelector<HTMLElement>('input[inputmode="url"]') ?? card ?? null
      return
    }
    if (!draft.events_root?.trim()) return fail('행사 폴더를 고르세요. [폴더 선택]을 누르면 됩니다.', true)
    if (!looksAbsolute(draft.events_root))
      return fail(`행사 폴더 위치가 올바르지 않습니다. [폴더 선택]으로 다시 고르세요${rootExample ? ` (예: ${rootExample})` : ''}.`, true)
    setBusy(true)
    try {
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
      const removed = view.settings.providers.filter((p) => !next.providers.some((q) => q.id === p.id))
      const res = await api.putSettings(next, opts)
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
      const msg = errorMessage(e)
      const code = e instanceof ApiError ? e.code : undefined
      fail(msg, isRootError(code, msg), code === 'folder_missing')
    } finally {
      setBusy(false)
    }
  }


  const effectiveProvider = (moduleId: string): ProviderConfig | undefined => {
    const pid = draft.module_providers[moduleId] ?? draft.default_provider
    return pid ? providerById.get(pid) : undefined
  }
  // 저장된 것과 같은 공급자는 저장된 설정으로 시험한다(연결 시험 기록이 위쪽 막대 칩에 쓰인다)
  const unchangedSaved = (p: ProviderConfig) =>
    savedIds.has(p.id) && JSON.stringify(p) === JSON.stringify(view.settings.providers.find((q) => q.id === p.id))

  // ---- 'AI' 칸 기본 화면: 종류 라디오 · 모델 · [연결 시험] (피드백 1.4) ----
  const defaultIndex = draft.providers.findIndex((p) => p.id === draft.default_provider)
  const defaultP = defaultIndex >= 0 ? draft.providers[defaultIndex] : undefined
  const chooseKind = (kind: ProviderKind) => {
    // 같은 종류가 이미 있으면 그것을 기본으로, 없으면 처음 실행과 같은 id·이름으로 새로 만든다
    const cli = CLI_IDS[kind]
    const existing = draft.providers.find((p) => p.id === cli?.id && p.kind === kind) ?? draft.providers.find((p) => p.kind === kind)
    if (existing) return set({ default_provider: existing.id })
    const id = cli && !draft.providers.some((p) => p.id === cli.id) ? cli.id : newId('p')
    set({ providers: [...draft.providers, { ...blankProvider(id, kind), name: cli?.name ?? '' }], default_provider: id })
  }

  const providerCard = (p: ProviderConfig, i: number) => {
    const isSaved = savedIds.has(p.id)
    return (
      <div key={p.id} id={`s-prov-${p.id}`} className="provider-card">
        <div className="module-head">
          <strong>{p.name || '(이름 없음)'}</strong>
          <span className="row-gap">
            <Badge tone="plain">{PROVIDER_KIND_LABELS[p.kind]}</Badge>
            {draft.default_provider === p.id && <Badge tone="info">기본</Badge>}
            {!isSaved && <Badge tone="warn">저장 전</Badge>}
          </span>
        </div>
        <ProviderFields value={p} onChange={(np) => setProvider(i, np)} keyPresent={Boolean(view.secrets_present[p.id])} />
        <ProviderKeyField providerId={p.id} kind={p.kind} present={Boolean(view.secrets_present[p.id])} onChanged={() => void refreshSecrets()} />
        <div className="row-gap wrap">
          <ProviderCheckButton provider={p} useSaved={unchangedSaved(p)} />
          {draft.default_provider !== p.id && (
            <button
              type="button"
              className="secondary"
              onClick={() => {
                set({ default_provider: p.id })
                commitNow('ai')
              }}
            >
              기본으로 쓰기
            </button>
          )}
          <button
            type="button"
            className="danger"
            onClick={() => {
              const msg = removeProviderConfirm(p.name || p.id, draft.providers.length, draft.default_provider === p.id)
              if (window.confirm(msg)) {
                removeProvider(p.id)
                commitNow('ai')
              }
            }}
          >
            빼기
          </button>
        </div>
      </div>
    )
  }

  // 모듈 표 — 열린 모듈은 바로 보이고, 공개 전 모듈은 접어 둔다(설정 화면이 지나치게 길어지지 않게)
  const openModules = modules.filter((m) => m.implemented)
  const closedModules = modules.filter((m) => !m.implemented)
  const llmModuleIds = modules.filter((m) => m.uses_llm).map((m) => m.id)
  const overridesNow = overrideCount(draft.module_providers, llmModuleIds)
  // 숨은 지정 때문에 놀라지 않게, 저장된 지정이 있으면 펼친 채로 연다(고치는 중에는 저절로 닫지 않게 저장된 값 기준)
  const overridesSaved = overrideCount(view.settings.module_providers, llmModuleIds)
  const moduleTable = (list: ModuleView[], caption: string) => (
    <div className="table-wrap">
      <table className="list stack">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">문서</th>
            <th scope="col">단계</th>
            <th scope="col">쓸 AI</th>
          </tr>
        </thead>
        <tbody>
          {list.map((m) => {
            const eff = effectiveProvider(m.id)
            return (
              <tr key={m.id}>
                <td className="stack-title" data-label="문서">
                  <strong>{m.name}</strong>
                </td>
                <td className="nowrap" data-label="단계">
                  {m.implemented && m.preview ? (
                    <Badge tone="warn" title="완성 전 모듈을 이 PC에서만 미리 열었습니다">
                      미리 써 보기
                    </Badge>
                  ) : m.implemented ? (
                    '사용 가능'
                  ) : (
                    `${m.stage}단계 예정`
                  )}
                </td>
                <td data-label="쓸 AI">
                  {!m.uses_llm ? (
                    <span className="small muted">AI를 쓰지 않음</span>
                  ) : (
                    <>
                      <label className="sr-only" htmlFor={`s-mod-${m.id}`}>
                        {m.name}에 쓸 AI
                      </label>
                      <select
                        id={`s-mod-${m.id}`}
                        value={draft.module_providers[m.id] ?? ''}
                        onChange={(e) => {
                          const mp = { ...draft.module_providers }
                          if (e.target.value) mp[m.id] = e.target.value
                          else delete mp[m.id]
                          set({ module_providers: mp })
                        }}
                      >
                        <option value="">(기본 AI 따름)</option>
                        {draft.providers.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name || p.id}
                          </option>
                        ))}
                      </select>
                      {!draft.module_providers[m.id] && eff && <span className="small muted"> 지금: {eff.name || eff.id}</span>}
                    </>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
  const previewOnCount = previewCandidates.filter((m) => previewIds.includes(m.id) || m.env_flag).length
  const apiCount = draft.providers.filter((p) => !isCliKind(p.kind)).length

  return (
    <div className="page">
      <div className="page-head">
        <h1>설정</h1>
        <span className="small muted">바꾸면 바로 저장됩니다.</span>
      </div>
      {error && (
        <div ref={topErrorRef} tabIndex={-1} className="focus-target">
          <ErrorBox message={error} />
        </div>
      )}
      <LeaveGuardDialog
        guard={guard}
        saveLabel={[...(dirty ? ['설정 저장'] : []), ...(mcpPending ? ['이 범위로 적용'] : [])]}
        what={dirty && mcpPending ? '바꾼 설정과 적용하지 않은 연결 범위 선택' : dirty ? '바꾼 설정' : '아직 적용하지 않은 연결 범위 선택'}
      />

      <section className="card" aria-labelledby="s-root-h" {...zone('root')}>
        <div className="card-head-mark">
          <h2 id="s-root-h">행사 폴더</h2>
          {mark('root')}
        </div>
        <div ref={rootRef} tabIndex={-1} className="focus-target">
          <FolderField
            purpose="events_root"
            allowManual={false}
            label="행사 폴더를 모아 둘 곳"
            value={draft.events_root ?? ''}
            onChange={(path) => {
              set({ events_root: path })
              setRootError(null)
              setRootMissing(false)
              commitUnlessTyping('root')
            }}
            error={rootError}
            disabled={busy}
            hint="바꾸면 새 폴더 안의 행사만 목록에 보입니다. 이미 만든 행사 폴더는 옮기지 않습니다."
          />
        </div>
        {rootMissing && (
          <div className="row-gap wrap">
            <span className="small">아직 없는 폴더입니다.</span>
            <button type="button" disabled={busy} onClick={() => void save({ createRoot: true })}>
              폴더 만들고 저장
            </button>
          </div>
        )}
      </section>

      <section className="card" {...zone('profile')}>
        <div className="card-head-mark">
          <h2>내 정보 (프로필)</h2>
          {mark('profile')}
        </div>
        <p className="small muted">문서의 담당자 칸에 씁니다.</p>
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

      <section className="card focus-target" id="s-ai" ref={aiRef} tabIndex={-1} aria-labelledby="s-ai-h" {...zone('ai')}>
        <div className="card-head-mark">
          <h2 id="s-ai-h">AI</h2>
          {mark('ai')}
        </div>
        <p className="small muted">문서 초안을 쓰는 AI입니다. 기본은 이 PC에 설치한 클로드입니다. 하나가 안 돼도 다른 AI로 저절로 넘기지 않습니다.</p>
        {draft.providers.length === 0 && (
          <InfoBox>
            <p>등록된 AI가 없어 계획서·공문 초안 등 AI 기능을 쓸 수 없습니다.</p>
            <button
              type="button"
              onClick={() => {
                // 공급자가 하나도 없으니 id가 겹치지 않는다 — 처음 설정과 같은 클로드(구독 CLI)를 전역 기본으로 되살린다
                set({ providers: [{ ...blankProvider('claude', 'cli_claude'), name: '클로드' }], default_provider: 'claude' })
                commitNow('ai')
              }}
            >
              클로드 다시 추가
            </button>
          </InfoBox>
        )}
        <fieldset className="radio-row">
          <legend className="sr-only">쓸 AI 종류</legend>
          {CLI_PROVIDER_KINDS.map((k) => (
            <label key={k} className="check">
              <input type="radio" name="s-ai-kind" checked={defaultP?.kind === k} onChange={() => chooseKind(k)} />
              {kindRadioLabel(k, PROVIDER_KIND_LABELS[k])}
            </label>
          ))}
          {defaultP && !isCliKind(defaultP.kind) && (
            <label className="check">
              <input type="radio" name="s-ai-kind" checked readOnly />
              {defaultP.name || PROVIDER_KIND_LABELS[defaultP.kind]} (고급·옵션)
            </label>
          )}
        </fieldset>
        {defaultP ? (
          <div className="provider-card" id="s-prov-main">
            <ProviderFields
              value={defaultP}
              onChange={(np) => setProvider(defaultIndex, np)}
              compact
              keyPresent={Boolean(view.secrets_present[defaultP.id])}
            />
            <ProviderKeyField
              providerId={defaultP.id}
              kind={defaultP.kind}
              present={Boolean(view.secrets_present[defaultP.id])}
              onChanged={() => void refreshSecrets()}
            />
            <ProviderCheckButton key={defaultP.id} provider={defaultP} useSaved={unchangedSaved(defaultP)} />
          </div>
        ) : (
          draft.providers.length > 0 && <p className="small warn-text">위에서 쓸 AI를 고르세요.</p>
        )}

        <details className="fold" open={overridesSaved > 0}>
          <summary>
            고급 — 문서마다 다른 AI 쓰기{overridesNow > 0 && <span className="muted"> · 따로 지정 {overridesNow}개</span>}
          </summary>
          <p className="small muted">비워 두면 모든 문서가 위의 기본 AI를 씁니다.</p>
          {openModules.length > 0 && moduleTable(openModules, '문서별로 쓸 AI')}
          {closedModules.length > 0 && (
            <details className="fold">
              <summary>공개 전 모듈 {closedModules.length}개 — 아직 쓸 수 없음</summary>
              <p className="small muted">다음 단계에서 열릴 모듈입니다. 쓸 AI를 미리 정해 둘 수도 있습니다.</p>
              {moduleTable(closedModules, '공개 전 모듈별로 쓸 AI')}
            </details>
          )}
        </details>

        <details className="fold">
          <summary>
            고급 — AI 여러 개 관리 <span className="muted">({draft.providers.length}개)</span>
          </summary>
          <p className="small muted">코덱스·제미나이를 함께 두거나 이름을 바꿀 때 씁니다. 평소에는 위에서 종류만 고르면 됩니다.</p>
          {draft.providers.map((p, i) => (isCliKind(p.kind) ? providerCard(p, i) : null))}
          <button
            type="button"
            className="secondary"
            onClick={() => set({ providers: [...draft.providers, blankProvider(newId('p'))] })}
          >
            구독 AI 추가
          </button>
          <details className="advanced-providers" open={draft.providers.some((p) => !isCliKind(p.kind))}>
            <summary>고급·옵션 — API 키로 쓰기 ({apiCount})</summary>
            <p className="small muted">개인 API 키나 OpenAI 호환 주소로 부릅니다. 쓴 만큼 요금이 들 수 있고, 키는 이 PC의 보안 저장소에만 둡니다.</p>
            {draft.providers.map((p, i) => (isCliKind(p.kind) ? null : providerCard(p, i)))}
            <button
              type="button"
              className="secondary"
              onClick={() => set({ providers: [...draft.providers, blankProvider(newId('p'), 'api_anthropic')] })}
            >
              API 공급자 추가
            </button>
          </details>
        </details>
      </section>

      <section className="card" aria-labelledby="s-export-h" {...zone('exporter')}>
        <div className="page-head">
          <h2 id="s-export-h">문서 만들기 상태</h2>
          {mark('exporter')}
          <button type="button" className="secondary" disabled={checking} onClick={() => void runCheck()}>
            {checking ? '점검하는 중…' : '다시 점검'}
          </button>
        </div>
        {checkError && <ErrorBox message={checkError} />}
        {!check && !checkError && <p className="muted">점검하는 중…</p>}
        {check && (
          <ExporterCheckView
            check={check}
            nodePath={exporter.node_path ?? ''}
            onNodePath={(v) => setExporter({ node_path: v || null })}
            pending={exporterDirty}
          />
        )}
      </section>

      <details className="fold card advanced-fold settings-advanced">
        <summary>
          고급 설정 — 필요할 때만 <span className="small muted adv-sub">문서 서식·글꼴·공휴일·클로드 데스크톱 연결 등</span>
        </summary>

        <section className="card" {...zone('bundle')}>
          <div className="page-head">
            <h2>문서 서식</h2>
            {mark('bundle')}
            <Link to="/bundles" className="button secondary">
              양식 묶음 관리
            </Link>
          </div>
          <label htmlFor="s-bundle">
            새 행사에 쓰는 문서 서식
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
          <p className="small muted">새 행사를 만들 때 쓰는 서식입니다. 이미 만든 행사는 바뀌지 않습니다.</p>
          {bundles && !bundles.some((b) => b.id === defaultBundle) && (
            <p className="small warn-text">지정한 문서 서식 '{defaultBundle}'이 이 PC에 없습니다. 목록에서 다시 고르세요.</p>
          )}
        </section>

        <FontsSettingsCard
          legacyBrand={!!view.settings.brand_font_dir}
          legacyDirs={view.settings.exporter?.font_dirs.length ?? 0}
          onStopLegacyBrand={() => {
            set({ brand_font_dir: null })
            commitNow('brand')
          }}
          onStopLegacyDirs={() => {
            setExporter({ font_dirs: [] })
            commitNow('exporter')
          }}
        />

        {previewCandidates.length > 0 && (
          <section className="card" aria-labelledby="s-preview-head" {...zone('preview')}>
            <div className="card-head-mark">
              <h2 id="s-preview-head">미리 써 보기 모듈</h2>
              {mark('preview')}
            </div>
            <p className="small muted">아직 공개 전인 모듈을 이 PC에서만 열어 봅니다. 써 본 뒤 기능 요청 탭으로 알려 주세요.</p>
            <p className="small warn-text">완성 전이라 화면·저장 형식이 바뀔 수 있습니다. 실제 행사에 쓸 때는 결과를 꼭 직접 확인하세요.</p>
            <details className="fold" open={previewOnCount > 0}>
              <summary>
                모듈 고르기 ({previewOnCount > 0 ? `${previewOnCount}개 켜짐` : '모두 꺼짐'} · 후보 {previewCandidates.length}개)
              </summary>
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
                    {m.env_flag && <span className="small muted"> — 앱을 켤 때 따로 열어 두어 여기서는 닫을 수 없습니다</span>}
                  </label>
                ))}
              </div>
            </details>
          </section>
        )}

        {promoOpen && (
          <section className="card" aria-labelledby="s-promo-h" {...zone('promo')}>
            <div className="card-head-mark">
              <h2 id="s-promo-h">홍보물</h2>
              {mark('promo')}
            </div>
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
            <p className="small muted">현수막·배너 시안, 발주 지시서처럼 앱 밖으로 나가는 파일의 글꼴입니다.</p>
            <details className="small muted">
              <summary>자세히</summary>
              <p>
                기본은 학교 서체(윤고딕)이고, 윤고딕 파일은 위 <strong>글꼴</strong> 칸에 넣은 파일에서만 찾습니다(상용 서체라 앱에 들어 있지 않습니다). 넣은
                글꼴에 윤고딕이 없으면 앱에 들어 있는 Pretendard로 대신 만들고, 검사 판에 &lsquo;글꼴 대체&rsquo;로 알립니다. 업체에 윤고딕 파일을 보내지
                않으려면 Pretendard를 고르세요.
              </p>
            </details>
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

        {receiptsOpen && (
          <div {...zone('accounting')}>
            {mark('accounting')}
            <ReceiptSettingsCard value={draft.accounting} onChange={(a) => set({ accounting: a })} />
          </div>
        )}

        {requestsOpen && <RequestConnectionCard value={view.settings.feature_requests} onSaved={onConnectionSaved} />}

        {retroOpen && (
          <section className="card" aria-labelledby="s-retro-lib-h" {...zone('retro')}>
            <div className="card-head-mark">
              <h2 id="s-retro-lib-h">지난 회고 공유 폴더</h2>
              {mark('retro')}
            </div>
            <p className="small muted">다른 PC에서 내보낸 확정 회고를 둔 폴더입니다. 행사 화면 &lsquo;지난 회고&rsquo; 후보에 함께 뜹니다.</p>
            {retroPaths.map((path, i) => (
              <div key={i} className="retro-path-row">
                <FolderField
                  purpose="retro_share"
                  label={`공유 폴더 ${i + 1}`}
                  value={path}
                  onChange={(v) => {
                    set({ retro_library_paths: retroPaths.map((x, j) => (j === i ? v : x)) })
                    commitUnlessTyping('retro')
                  }}
                />
                <button
                  type="button"
                  className="secondary small-btn"
                  aria-label={`공유 폴더 ${i + 1} 빼기`}
                  onClick={() => {
                    set({ retro_library_paths: retroPaths.filter((_, j) => j !== i) })
                    commitNow('retro')
                  }}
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

        <McpConnectorCard onPendingChange={setMcpPending} />

        <section className="card" aria-labelledby="s-hol-h" {...zone('holidays')}>
          <div className="card-head-mark">
            <h2 id="s-hol-h">학교 휴일</h2>
            {mark('holidays')}
          </div>
          <p className="small muted">
            법정 공휴일과 대체공휴일은 앱에 들어 있어 따로 넣지 않아도 됩니다
            {holidayList && holidayList.covered_years.length > 0 ? `(${holidayList.covered_years.join('·')}년)` : ''}. 개교기념일처럼 학교만 쉬는 날이
            있으면 여기에 넣으세요. 그날을 피해 일정을 잡습니다.
          </p>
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
                commitNow('holidays')
              }}
            >
              학교 휴일 추가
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
                    onClick={() => {
                      set({ holidays_extra: draft.holidays_extra.filter((x) => x !== d) })
                      commitNow('holidays')
                    }}
                  >
                    빼기
                  </button>
                </li>
              ))}
            </ul>
          )}
          {holidayList && holidayList.items.length > 0 && (
            <details className="small muted">
              <summary>앱에 든 공휴일 보기</summary>
              <p>해마다 앱을 새 판으로 바꾸면 다음 해 공휴일이 더해집니다. 넣은 날이 겹치면 행사 전 업무는 앞 평일로, 행사 뒤 업무는 다음 평일로 옮깁니다.</p>
              <ul className="plain-list holiday-list">
                {holidayList.items.map((h) => (
                  <li key={h.date}>
                    {formatDateKo(h.date)} {h.name}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>
      </details>

      {(barDirty || mcpPending || (saveFailed && !!error)) && (
        <div className="actions sticky-actions">
          {saveFailed && error ? (
            <span className="small error-text near-action" role="status">
              저장하지 못했습니다: {error}
              {rootMissing && (
                <>
                  {' '}
                  <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void save({ createRoot: true })}>
                    폴더 만들고 저장
                  </button>
                </>
              )}
            </span>
          ) : dirty && mcpPending ? (
            // 둘 다 남았으면 한 줄로 — 휴대폰 폭에서 막대가 세 줄로 불어나 아래 칸을 덮지 않게
            <span className="small warn-text" role="status">
              저장하지 않은 변경과 MCP 칸에서 적용하지 않은 범위가 있습니다
            </span>
          ) : dirty ? (
            <span className="small warn-text">저장하지 않은 변경이 있습니다</span>
          ) : mcpPending ? (
            // MCP 범위만 골라 두었으면 '변경 없음'은 숨긴다(둘이 함께 나오면 헷갈린다)
            <span className="small warn-text" role="status">
              MCP 칸의 [이 범위로 적용]을 아직 누르지 않았습니다
            </span>
          ) : (
            <span className="small muted">변경 없음</span>
          )}
          {saveFailed && error && mcpPending && (
            <span className="small warn-text">· MCP 칸의 [이 범위로 적용]도 아직 누르지 않았습니다</span>
          )}
          <button type="button" onClick={() => void save()} disabled={busy || !dirty}>
            {busy ? '저장 중…' : '설정 저장'}
          </button>
        </div>
      )}
    </div>
  )
}

// ---- 내보내기 점검 결과 (GET /api/exporter/check, docs/stage2-design.md 5-3) — 피드백 1.5·1.7 ----
// 기본 화면에는 'HWPX·PDF 만들 수 있음' 두 줄과, 안 될 때만 할 일 한 줄. 도구 표는 '자세히'에 접는다.
// Node.js 위치 칸은 Node가 없거나 낮을 때만 '문제 해결'에 보인다(설정에 저절로 적지 않는다).

function ToolBadge({ s }: { s: ToolStatus }) {
  return s.ok ? <Badge tone="ok">정상</Badge> : <Badge tone="danger">문제</Badge>
}

function ExporterCheckView({
  check,
  nodePath,
  onNodePath,
  pending,
}: {
  check: ExporterCheck
  nodePath: string
  onNodePath: (v: string) => void
  pending: boolean
}) {
  const sum = exportSummary(check)
  const rows: Array<[string, string, ToolStatus, string?]> = [
    ['node', 'Node.js', check.node, '20 이상'],
    ['kordoc', 'kordoc (HWPX 만들기)', check.kordoc, check.kordoc_expected ? `${check.kordoc_expected} 고정` : undefined],
    ['playwright', 'Playwright', check.playwright],
    ['chromium', '헤드리스 Chromium (PDF 인쇄)', check.chromium],
  ]
  const nodeField = (
    <label htmlFor="s-node">
      Node.js 위치 직접 입력 (고급)
      <input
        id="s-node"
        value={nodePath}
        placeholder="비워 두면 이 PC에 설치된 것을 찾아 씁니다"
        spellCheck={false}
        onChange={(e) => onNodePath(e.target.value)}
      />
    </label>
  )
  return (
    <div className="check-result" role="status" aria-live="polite">
      <ul className="plain-list export-lines">
        <li>{check.hwpx_ok ? <Badge tone="ok">{sum.hwpx}</Badge> : <Badge tone="danger">{sum.hwpx}</Badge>}</li>
        <li>{check.pdf_ok ? <Badge tone="ok">{sum.pdf}</Badge> : <Badge tone="danger">{sum.pdf}</Badge>}</li>
      </ul>
      {sum.todo && <p className="small">할 일: {sum.todo}</p>}
      {!check.ok && <p className="small muted">문서 만들기가 안 돼도 원고 쓰기·본문 복사는 됩니다.</p>}
      {pending && <p className="small warn-text">바꾼 값은 설정을 저장한 뒤 다시 점검됩니다.</p>}
      {sum.nodeProblem && (
        <details className="fold">
          <summary>문제 해결 — Node.js</summary>
          <p className="small">Node.js 20 이상(LTS)을 설치한 뒤 앱 설치를 다시 하면 대부분 해결됩니다. 이미 설치했는데도 이 줄이 보이면 아래에 위치를 넣으세요.</p>
          {nodeField}
        </details>
      )}
      <details className="small muted">
        <summary>자세히(문제를 물어볼 때 보여 주세요)</summary>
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
        {!sum.nodeProblem && nodePath && nodeField}
      </details>
    </div>
  )
}
