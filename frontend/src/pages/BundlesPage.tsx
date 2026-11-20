// 설정 > 양식 묶음 (docs/stage2-design.md 4-3)
// 목록 · 새 묶음(빈 묶음/복제) · zip 가져오기·내보내기 · 삭제 · 묶음 편집(이름·표시명·서식 옵션·공문 두문)
// · 문서 종류별 칸(견본 올리기, 골격 절 제목·순서 덮어쓰기, 추가 지침, 견본 시험 생성).
// 내장 묶음은 읽기 전용이다(복제·내보내기·시험 생성만).
import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  bundleExportUrl,
  bundleTrialFileUrl,
  DOC_MODULE_LABELS,
  DOC_MODULES,
  downloadFile,
  errorMessage,
  isMaskCheckError,
  maskViewFromError,
  isJobFinished,
  jobStatusText,
  type BundleDetail,
  type BundleOptions,
  type BundleUpdate,
  type BundleView,
  type DocModuleId,
  type KindUploadResult,
  type MaskCheckView,
  type SkeletonView,
  type TrialView,
} from '../api'
import { Badge, ErrorBox, InfoBox } from '../components'
import { MarkdownView } from '../components/MarkdownView'
import { useJob } from '../hooks/useJob'

// 공문 본문 문서 — 기안문 꼴 견본 대신 '공문 두문'(official.json)을 쓴다
const OFFICIAL_MODULES: ReadonlySet<string> = new Set(['coop_letter', 'venue'])
const GUIDE_MAX_CHARS = 4000 // bundles/store.py GUIDE_MAX_CHARS
const SKELETON_MAX_CHARS = 8000 // bundles/skeleton.py MAX_SKELETON_CHARS
const TEMPLATE_MAX_MB = 20
const ZIP_MAX_MB = 50

const TOTAL_ROW_LABELS: Record<BundleOptions['total_row'], string> = {
  bottom: '표 맨 아래 (기본)',
  top: '머리행 바로 아래',
  keep: '원고에 쓴 자리 그대로',
}

const MONEY_HANGUL_KEYS: Array<[string, string]> = [
  ['plan', '계획서 본문'],
  ['coop_letter', '협조 공문 본문'],
  ['in_tables', '표 안 금액'],
]

function moduleLabel(m: string): string {
  return (DOC_MODULE_LABELS as Record<string, string>)[m] ?? m
}

function modulesText(ids: string[]): string {
  return ids.length ? ids.map(moduleLabel).join(', ') : '없음'
}

// ---- 편집 폼 (BundleOptions의 사전·목록을 화면 행으로 펼친다) ---------------------------------

interface LimitRow {
  name: string
  amount: string
}

interface VenueRow {
  facility: string
  manager_dept: string
  lead_days: string
  method: string
  via: string
}

interface BundleForm {
  name: string
  org_label: string
  dept_label: string
  funding_label: string
  total_row: BundleOptions['total_row']
  overview_style: BundleOptions['overview_style']
  money_hangul: Record<string, boolean>
  end_after_table: boolean
  font_fallback: string
  banned: string // 한 줄에 하나
  limits: LimitRow[]
  venues: VenueRow[]
}

function toForm(d: BundleDetail): BundleForm {
  const b = d.bundle
  const o = b.options
  return {
    name: b.name,
    org_label: b.org_label,
    dept_label: b.dept_label,
    funding_label: b.funding_label,
    total_row: o.total_row,
    overview_style: o.overview_style,
    money_hangul: { ...o.money_hangul },
    end_after_table: o.end_after_table,
    font_fallback: o.font_fallback,
    banned: o.banned_phrases.join('\n'),
    limits: Object.entries(o.unit_limits).map(([name, v]) => ({ name, amount: String(v) })),
    venues: o.venue_rules_extra.map((r) => ({
      facility: r.facility,
      manager_dept: r.manager_dept,
      lead_days: r.lead_days == null ? '' : String(r.lead_days),
      method: r.method,
      via: r.via,
    })),
  }
}

/** 폼 → 저장 본문. 잘못된 값이면 Error(한국어)를 던진다. 화면에 없는 옵션(numbering·coop_presets 등)은 그대로 둔다. */
function fromForm(f: BundleForm, base: BundleOptions): BundleUpdate {
  const name = f.name.trim()
  if (!name) throw new Error('묶음 이름을 입력하세요.')
  const unit_limits: Record<string, number> = {}
  for (const r of f.limits) {
    const k = r.name.trim()
    const raw = r.amount.replace(/[,\s원]/g, '')
    if (!k && !raw) continue
    if (!k) throw new Error('1인당 한도에 항목명(또는 비목)이 빈 행이 있습니다.')
    if (!/^\d+$/.test(raw)) throw new Error(`1인당 한도 '${k}'의 금액을 0 이상의 정수(원)로 입력하세요.`)
    if (k in unit_limits) throw new Error(`1인당 한도에 '${k}'가 두 번 있습니다.`)
    unit_limits[k] = Number(raw)
  }
  const venue_rules_extra = f.venues
    .filter((r) => r.facility.trim() || r.manager_dept.trim() || r.lead_days.trim() || r.method.trim() || r.via.trim())
    .map((r) => {
      const facility = r.facility.trim()
      if (!facility) throw new Error('추가 시설 규칙에 시설명이 빈 행이 있습니다.')
      const ld = r.lead_days.trim()
      if (ld && !/^\d+$/.test(ld)) throw new Error(`'${facility}'의 신청 기한은 0 이상의 일수(정수)로 입력하세요.`)
      return {
        facility,
        manager_dept: r.manager_dept.trim(),
        lead_days: ld ? Number(ld) : null,
        method: r.method.trim(),
        via: r.via.trim(),
      }
    })
  return {
    name,
    org_label: f.org_label.trim(),
    dept_label: f.dept_label.trim(),
    funding_label: f.funding_label.trim(),
    options: {
      ...base,
      total_row: f.total_row,
      overview_style: f.overview_style,
      money_hangul: { ...base.money_hangul, ...f.money_hangul },
      end_after_table: f.end_after_table,
      font_fallback: f.font_fallback.trim() || '신명조',
      banned_phrases: f.banned
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean),
      unit_limits,
      venue_rules_extra,
    },
  }
}

/** 파일 고르기 버튼(숨은 input). 고른 뒤 값을 비워 같은 파일도 다시 고를 수 있게 한다. */
function FilePickButton({
  label,
  accept,
  disabled,
  className = 'secondary',
  onPick,
}: {
  label: string
  accept: string
  disabled?: boolean
  className?: string
  onPick: (f: File) => void
}) {
  const ref = useRef<HTMLInputElement>(null)
  const onChange = (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (f) onPick(f)
  }
  return (
    <>
      <input ref={ref} type="file" accept={accept} hidden tabIndex={-1} aria-hidden="true" onChange={onChange} />
      <button type="button" className={className} disabled={disabled} onClick={() => ref.current?.click()}>
        {label}
      </button>
    </>
  )
}

// =============================================================================
// 화면
// =============================================================================

export default function BundlesPage() {
  // 경로: #/bundles (목록) · #/bundles/:bid (그 묶음을 열어 둠)
  const { bid } = useParams<{ bid?: string }>()
  const navigate = useNavigate()
  const selected = bid ?? null
  const [bundles, setBundles] = useState<BundleView[] | null>(null)
  const [defaultBundle, setDefaultBundle] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [warnings, setWarnings] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [newName, setNewName] = useState('')
  const [newFrom, setNewFrom] = useState('')

  const select = useCallback(
    (id: string | null) => navigate(id ? `/bundles/${encodeURIComponent(id)}` : '/bundles', { replace: true }),
    [navigate],
  )

  const loadList = useCallback(async () => {
    try {
      setBundles(await api.listBundles())
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [])

  useEffect(() => {
    void loadList()
    api
      .getSettings()
      .then((v) => setDefaultBundle(v.settings.default_bundle ?? 'example-default'))
      .catch(() => setDefaultBundle(null))
  }, [loadList])

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    setNotice(null)
    setWarnings([])
    try {
      await fn()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const create = () =>
    run(async () => {
      const name = newName.trim()
      if (!name) throw new Error('새 묶음 이름을 입력하세요.')
      const d = await api.createBundle({ name, from: newFrom || null })
      setNewName('')
      setNewFrom('')
      await loadList()
      setNotice(newFrom ? `'${name}' 묶음을 복제해 만들었습니다.` : `빈 묶음 '${name}'을 만들었습니다.`)
      select(d.bundle.id)
    })

  const clone = (b: BundleView) =>
    run(async () => {
      const d = await api.createBundle({ name: `${b.name} 사본`, from: b.id })
      await loadList()
      setNotice(`'${b.name}'을 복제했습니다. 복제본은 고칠 수 있습니다.`)
      select(d.bundle.id)
    })

  const exportZip = (b: BundleView) => run(() => downloadFile(bundleExportUrl(b.id), `bundle-${b.id}.zip`))

  const importZip = (f: File) =>
    run(async () => {
      if (f.size > ZIP_MAX_MB * 1024 * 1024) throw new Error(`묶음 zip이 ${ZIP_MAX_MB}MB를 넘습니다.`)
      const r = await api.importBundle(f, f.name)
      await loadList()
      setWarnings(r.warnings)
      setNotice(`'${r.view.name}' 묶음을 가져왔습니다.`)
      select(r.view.id)
    })

  const remove = (b: BundleView) => {
    const isDefault = defaultBundle === b.id
    const msg =
      `'${b.name}' 묶음을 지울까요? 견본·골격·추가 지침이 모두 지워지며 되돌릴 수 없습니다.` +
      (isDefault ? '\n이 묶음은 새 행사의 기본 묶음입니다. 지우면 내장 묶음으로 만듭니다.' : '') +
      '\n이 묶음을 쓰던 행사는 내보낼 때 내장 묶음을 씁니다.'
    if (!window.confirm(msg)) return
    void run(async () => {
      await api.deleteBundle(b.id)
      if (selected === b.id) select(null)
      await loadList()
      setNotice(`'${b.name}' 묶음을 지웠습니다.`)
    })
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>양식 묶음</h1>
        <div className="row-gap wrap">
          <Link to="/settings" className="button secondary">
            설정으로
          </Link>
          <FilePickButton label="zip 가져오기" accept=".zip,application/zip" disabled={busy} onPick={(f) => void importZip(f)} />
        </div>
      </div>
      <p className="muted">
        문서 종류별 견본 서식(HWPX), 출력 골격의 절 제목·순서, 추가 지침, 서식 규칙을 한 묶음으로 둡니다. 묶음은 이 PC의 설정 폴더에만 저장되고,
        동료와는 zip으로 주고받습니다. 내장 묶음은 고칠 수 없으니 복제해서 고치세요.
      </p>

      {error && <ErrorBox message={error} />}
      {notice && (
        <div className="notice notice-info" role="status">
          {notice}
          {warnings.length > 0 && (
            <ul>
              {warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      <section className="card">
        <h2>묶음 목록</h2>
        {!bundles && !error && <p className="muted">불러오는 중…</p>}
        {bundles && bundles.length === 0 && <p className="muted">묶음이 없습니다.</p>}
        {bundles && bundles.length > 0 && (
          <div className="table-wrap">
            <table className="list stack">
              <caption className="sr-only">양식 묶음 목록</caption>
              <thead>
                <tr>
                  <th scope="col">이름</th>
                  <th scope="col">견본</th>
                  <th scope="col">추가 지침</th>
                  <th scope="col">골격 바꿈</th>
                  <th scope="col">동작</th>
                </tr>
              </thead>
              <tbody>
                {bundles.map((b) => (
                  <tr key={b.id} aria-current={selected === b.id ? 'true' : undefined}>
                    <td className="stack-title" data-label="이름">
                      <button
                        type="button"
                        className="secondary small-btn"
                        aria-pressed={selected === b.id}
                        onClick={() => select(selected === b.id ? null : b.id)}
                      >
                        {selected === b.id ? '닫기' : '열기'}
                      </button>{' '}
                      <strong>{b.name}</strong>{' '}
                      {b.builtin && (
                        <Badge tone="info" title="내장 묶음은 고치거나 지울 수 없습니다">
                          내장 · 수정 불가
                        </Badge>
                      )}{' '}
                      {defaultBundle === b.id && <Badge tone="ok">새 행사 기본</Badge>}
                    </td>
                    <td data-label="견본">{modulesText(b.kinds)}</td>
                    <td data-label="추가 지침">{modulesText(b.guidance)}</td>
                    <td data-label="골격 바꿈">{modulesText(b.skeleton_overrides)}</td>
                    <td data-label="동작">
                      <div className="row-gap wrap">
                        <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void clone(b)}>
                          복제
                        </button>
                        <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void exportZip(b)}>
                          zip 내보내기
                        </button>
                        {!b.builtin && (
                          <button type="button" className="danger small-btn" disabled={busy} onClick={() => remove(b)}>
                            삭제
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <h3>새 묶음</h3>
        <div className="row-gap wrap">
          <label htmlFor="bn-name">
            이름
            <input id="bn-name" value={newName} maxLength={60} onChange={(e) => setNewName(e.target.value)} />
          </label>
          <label htmlFor="bn-from">
            시작
            <select id="bn-from" value={newFrom} onChange={(e) => setNewFrom(e.target.value)}>
              <option value="">빈 묶음</option>
              {(bundles ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  '{b.name}' 복제
                </option>
              ))}
            </select>
          </label>
          <button type="button" disabled={busy || !newName.trim()} onClick={() => void create()}>
            만들기
          </button>
        </div>
        <p className="hint">
          zip 가져오기는 이 앱에서 내보낸 묶음 zip({ZIP_MAX_MB}MB 이하)만 받습니다. 가져올 때 견본을 다시 정제하고 골격을 검사합니다.
        </p>
      </section>

      {selected && (
        <BundleEditor
          key={selected}
          bundleId={selected}
          onListChanged={() => void loadList()}
          onClone={(b) => void clone(b)}
          onExport={(b) => void exportZip(b)}
          onDelete={remove}
          busy={busy}
        />
      )}
    </div>
  )
}

// =============================================================================
// 묶음 하나 편집
// =============================================================================

function BundleEditor({
  bundleId,
  onListChanged,
  onClone,
  onExport,
  onDelete,
  busy: outerBusy,
}: {
  bundleId: string
  onListChanged: () => void
  onClone: (b: BundleView) => void
  onExport: (b: BundleView) => void
  onDelete: (b: BundleView) => void
  busy: boolean
}) {
  const [detail, setDetail] = useState<BundleDetail | null>(null)
  const [form, setForm] = useState<BundleForm | null>(null)
  const [base, setBase] = useState<BundleForm | null>(null)
  const [official, setOfficial] = useState({ org: '', to_default: '수신자 참조' })
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const apply = useCallback((d: BundleDetail, resetForm: boolean) => {
    setDetail(d)
    if (resetForm) {
      const f = toForm(d)
      setForm(f)
      setBase(f)
      setOfficial({ org: d.official?.org ?? '', to_default: d.official?.to_default ?? '수신자 참조' })
    }
  }, [])

  const load = useCallback(
    async (resetForm = true) => {
      try {
        apply(await api.getBundle(bundleId), resetForm)
      } catch (e) {
        setError(errorMessage(e))
      }
    },
    [apply, bundleId],
  )

  useEffect(() => {
    void load(true)
  }, [load])

  // 견본·골격·지침이 바뀌면 view(견본 목록·없는 역할·해시)만 새로 받는다 — 편집 중인 폼은 그대로
  const refreshView = useCallback(() => {
    void load(false)
    onListChanged()
  }, [load, onListChanged])

  if (error && !detail) return <ErrorBox message={error} />
  if (!detail || !form || !base) return <p className="muted">묶음을 불러오는 중…</p>

  const b = detail.bundle
  const ro = b.builtin
  const dirty = JSON.stringify(form) !== JSON.stringify(base)
  const set = (patch: Partial<BundleForm>) => {
    setSaved(null)
    setForm({ ...form, ...patch })
  }

  const save = async () => {
    setBusy(true)
    setError(null)
    setSaved(null)
    try {
      const d = await api.updateBundle(bundleId, fromForm(form, b.options))
      apply(d, true)
      onListChanged()
      setSaved('묶음 설정을 저장했습니다.')
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const saveOfficial = async (clear: boolean) => {
    setBusy(true)
    setError(null)
    setSaved(null)
    try {
      const body: BundleUpdate = clear
        ? { clear_official: true }
        : { official: { org: official.org.trim(), to_default: official.to_default.trim() || '수신자 참조' } }
      const d = await api.updateBundle(bundleId, body)
      setDetail(d)
      setOfficial({ org: d.official?.org ?? '', to_default: d.official?.to_default ?? '수신자 참조' })
      onListChanged()
      setSaved(clear ? '공문 두문을 지웠습니다.' : '공문 두문을 저장했습니다.')
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const setLimit = (i: number, patch: Partial<LimitRow>) =>
    set({ limits: form.limits.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  const setVenue = (i: number, patch: Partial<VenueRow>) =>
    set({ venues: form.venues.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  const officialDirty =
    official.org !== (detail.official?.org ?? '') || official.to_default !== (detail.official?.to_default ?? '수신자 참조')

  return (
    <>
      <section className="card" aria-labelledby="be-title">
        <div className="page-head">
          <h2 id="be-title">
            {b.name}{' '}
            {ro && <Badge tone="info">내장 · 수정 불가</Badge>}
          </h2>
          <div className="row-gap wrap">
            <button type="button" className="secondary" disabled={outerBusy} onClick={() => onClone(detail.view)}>
              복제
            </button>
            <button type="button" className="secondary" disabled={outerBusy} onClick={() => onExport(detail.view)}>
              zip 내보내기
            </button>
            {!ro && (
              <button type="button" className="danger" disabled={outerBusy} onClick={() => onDelete(detail.view)}>
                삭제
              </button>
            )}
          </div>
        </div>
        {ro && (
          <InfoBox>
            내장 묶음은 지어낸 예시 묶음이라 고치거나 지울 수 없습니다. 골격·지침은 볼 수 있고 견본 시험도 할 수 있습니다. 고치려면 [복제]하세요.
          </InfoBox>
        )}
        {error && <ErrorBox message={error} />}
        {saved && (
          <div className="notice notice-info" role="status">
            {saved}
          </div>
        )}
        <p className="small muted">
          kordoc {b.kordoc_version || '버전 기록 없음'} · 마지막 수정 {new Date(b.updated_at).toLocaleString('ko-KR')}
        </p>

        <h3>표시 이름</h3>
        <fieldset disabled={ro} style={{ border: 'none', padding: 0, margin: 0, minWidth: 0 }}>
          <div className="grid-2">
            <label htmlFor="be-name">
              묶음 이름
              <input id="be-name" value={form.name} maxLength={60} onChange={(e) => set({ name: e.target.value })} />
            </label>
            <label htmlFor="be-org">
              기관 표시명
              <input id="be-org" value={form.org_label} placeholder="예: 가상대학교" onChange={(e) => set({ org_label: e.target.value })} />
            </label>
            <label htmlFor="be-dept">
              부서 표시명
              <input id="be-dept" value={form.dept_label} placeholder="예: 가상지원팀" onChange={(e) => set({ dept_label: e.target.value })} />
            </label>
            <label htmlFor="be-fund">
              재원 표시명
              <input id="be-fund" value={form.funding_label} placeholder="예: 가상사업비" onChange={(e) => set({ funding_label: e.target.value })} />
            </label>
          </div>

          <h3>서식 규칙</h3>
          <p className="small muted">학교 규정에 없는 관행만 여기서 켜고 끕니다. 규정에 있는 서식 규칙은 앱이 항상 검사합니다.</p>
          <div className="grid-2">
            <label htmlFor="be-total">
              예산표 합계 행 위치
              <select id="be-total" value={form.total_row} onChange={(e) => set({ total_row: e.target.value as BundleOptions['total_row'] })}>
                {(Object.keys(TOTAL_ROW_LABELS) as Array<BundleOptions['total_row']>).map((k) => (
                  <option key={k} value={k}>
                    {TOTAL_ROW_LABELS[k]}
                  </option>
                ))}
              </select>
            </label>
            <label htmlFor="be-overview">
              계획서 개요 모양
              <select
                id="be-overview"
                value={form.overview_style}
                onChange={(e) => set({ overview_style: e.target.value as BundleOptions['overview_style'] })}
              >
                <option value="table">2열 표</option>
                <option value="lines">개조식 줄</option>
              </select>
            </label>
          </div>
          <fieldset style={{ border: 'none', padding: 0, margin: '0 0 var(--space-md)', minWidth: 0 }}>
            <legend className="small" style={{ fontWeight: 600 }}>
              금액 한글 병기 — 예: 금200,000원(금이십만원)
            </legend>
            <div className="check-list">
              {MONEY_HANGUL_KEYS.map(([k, label]) => (
                <label key={k} className="check">
                  <input
                    type="checkbox"
                    checked={Boolean(form.money_hangul[k])}
                    onChange={(e) => set({ money_hangul: { ...form.money_hangul, [k]: e.target.checked } })}
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>
          <label className="check">
            <input type="checkbox" checked={form.end_after_table} onChange={(e) => set({ end_after_table: e.target.checked })} />
            본문이 표로 끝나면 표 아래 '끝.' 또는 표 안 '이하 빈칸'을 인정
          </label>
          <div className="grid-2">
            <label htmlFor="be-font">
              견본이 없을 때 글꼴
              <input id="be-font" value={form.font_fallback} onChange={(e) => set({ font_fallback: e.target.value })} />
            </label>
            <label htmlFor="be-banned">
              쓰지 않을 표현 (한 줄에 하나)
              <textarea id="be-banned" rows={3} value={form.banned} onChange={(e) => set({ banned: e.target.value })} />
            </label>
          </div>

          <h3>1인당 한도</h3>
          <p className="small muted">
            규정집에 없는 회의비·다과비 등의 1인당 상한(원)입니다. 항목명이나 비목으로 적습니다. 비어 있으면 AI 항목 제안의 단가는 [확인 필요]로 둡니다.
          </p>
          {form.limits.length > 0 && (
            <div className="table-wrap">
              <table className="edit-table">
                <caption className="sr-only">1인당 한도</caption>
                <thead>
                  <tr>
                    <th scope="col">항목명 또는 비목</th>
                    <th scope="col">1인당 상한(원)</th>
                    <th scope="col">
                      <span className="sr-only">빼기</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {form.limits.map((r, i) => (
                    <tr key={i}>
                      <td data-label="항목명 또는 비목">
                        <input aria-label={`${i + 1}번째 한도 항목명`} value={r.name} placeholder="예: 다과비" onChange={(e) => setLimit(i, { name: e.target.value })} />
                      </td>
                      <td data-label="1인당 상한(원)">
                        <input
                          aria-label={`${i + 1}번째 한도 금액`}
                          inputMode="numeric"
                          value={r.amount}
                          placeholder="예: 10000"
                          onChange={(e) => setLimit(i, { amount: e.target.value })}
                        />
                      </td>
                      <td className="row-remove">
                        {!ro && (
                          <button
                            type="button"
                            className="secondary small-btn"
                            aria-label={`${i + 1}번째 한도 빼기`}
                            onClick={() => set({ limits: form.limits.filter((_, j) => j !== i) })}
                          >
                            빼기
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {!ro && (
            <button type="button" className="secondary small-btn" onClick={() => set({ limits: [...form.limits, { name: '', amount: '' }] })}>
              한도 추가
            </button>
          )}

          <h3>추가 시설 규칙</h3>
          <p className="small muted">
            규정에 없는 강의실·세미나실을 등록하면 장소 확보 기한 알림과 공문 수신이 채워집니다. 등록이 없으면 일정표의 D-7 기본값으로 알리고 '관리부서 확인' 할
            일을 만듭니다.
          </p>
          {form.venues.length > 0 && (
            <div className="table-wrap">
              <table className="edit-table">
                <caption className="sr-only">추가 시설 규칙</caption>
                <thead>
                  <tr>
                    <th scope="col">시설명</th>
                    <th scope="col">관리부서(제출처)</th>
                    <th scope="col">신청 기한(일 전)</th>
                    <th scope="col">신청 방법</th>
                    <th scope="col">경유</th>
                    <th scope="col">
                      <span className="sr-only">빼기</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {form.venues.map((r, i) => (
                    <tr key={i}>
                      <td data-label="시설명">
                        <input aria-label={`${i + 1}번째 시설명`} value={r.facility} placeholder="예: 가상관 101호" onChange={(e) => setVenue(i, { facility: e.target.value })} />
                      </td>
                      <td data-label="관리부서(제출처)">
                        <input aria-label={`${i + 1}번째 관리부서`} value={r.manager_dept} placeholder="예: 가상행정팀" onChange={(e) => setVenue(i, { manager_dept: e.target.value })} />
                      </td>
                      <td data-label="신청 기한(일 전)">
                        <input
                          className="short"
                          aria-label={`${i + 1}번째 신청 기한 일수`}
                          inputMode="numeric"
                          value={r.lead_days}
                          placeholder="7"
                          onChange={(e) => setVenue(i, { lead_days: e.target.value })}
                        />
                      </td>
                      <td data-label="신청 방법">
                        <input
                          aria-label={`${i + 1}번째 신청 방법`}
                          list="be-venue-methods"
                          value={r.method}
                          placeholder="공문"
                          onChange={(e) => setVenue(i, { method: e.target.value })}
                        />
                      </td>
                      <td data-label="경유">
                        <input aria-label={`${i + 1}번째 경유`} value={r.via} placeholder="없음" onChange={(e) => setVenue(i, { via: e.target.value })} />
                      </td>
                      <td className="row-remove">
                        {!ro && (
                          <button
                            type="button"
                            className="secondary small-btn"
                            aria-label={`${i + 1}번째 시설 빼기`}
                            onClick={() => set({ venues: form.venues.filter((_, j) => j !== i) })}
                          >
                            빼기
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <datalist id="be-venue-methods">
                <option value="공문" />
                <option value="예약 화면" />
                <option value="전화" />
              </datalist>
            </div>
          )}
          {!ro && (
            <button
              type="button"
              className="secondary small-btn"
              onClick={() => set({ venues: [...form.venues, { facility: '', manager_dept: '', lead_days: '', method: '', via: '' }] })}
            >
              시설 추가
            </button>
          )}
          {Object.keys(b.options.coop_presets).length > 0 && (
            <p className="small muted">
              행사 종류별 기본 협조 요청 {Object.keys(b.options.coop_presets).length}종이 들어 있습니다(이 화면에서는 고치지 않고 그대로 둡니다).
            </p>
          )}
        </fieldset>

        {!ro && (
          <div className="actions" style={{ marginTop: 'var(--space-md)' }}>
            {dirty ? <span className="small warn-text">저장하지 않은 변경이 있습니다</span> : <span className="small muted">변경 없음</span>}
            {dirty && (
              <button type="button" className="secondary" disabled={busy} onClick={() => setForm(base)}>
                되돌리기
              </button>
            )}
            <button type="button" disabled={busy || !dirty} onClick={() => void save()}>
              {busy ? '저장 중…' : '묶음 설정 저장'}
            </button>
          </div>
        )}
      </section>

      <section className="card">
        <h2>공문 두문 (미리보기용)</h2>
        <p className="small muted">
          협조 공문·장소 공문의 확인용 HWPX·PDF에 넣을 기관명과 수신 기본값입니다. 결문(발신 명의·결재 직위·결재자)은 전자결재가 붙이므로 받지 않습니다.
          전자결재에 붙여 넣는 본문 평문에는 영향이 없습니다.
        </p>
        <fieldset disabled={ro} style={{ border: 'none', padding: 0, margin: 0, minWidth: 0 }}>
          <div className="grid-2">
            <label htmlFor="be-off-org">
              기관명
              <input id="be-off-org" value={official.org} placeholder="예: 가상대학교" onChange={(e) => setOfficial({ ...official, org: e.target.value })} />
            </label>
            <label htmlFor="be-off-to">
              수신 기본값
              <input id="be-off-to" value={official.to_default} onChange={(e) => setOfficial({ ...official, to_default: e.target.value })} />
            </label>
          </div>
        </fieldset>
        {!ro && (
          <div className="row-gap wrap">
            <button type="button" disabled={busy || !officialDirty} onClick={() => void saveOfficial(false)}>
              두문 저장
            </button>
            {detail.official && (
              <button type="button" className="secondary" disabled={busy} onClick={() => void saveOfficial(true)}>
                두문 지우기
              </button>
            )}
            {!detail.official && <span className="small muted">아직 없음 — 기관명 칸을 비운 기안문으로 미리보기를 만듭니다.</span>}
          </div>
        )}
      </section>

      <section className="card">
        <h2>문서 종류별 설정</h2>
        <p className="small muted">각 문서를 펼쳐 견본 서식, 골격, 추가 지침을 다루고 지어낸 예시 행사로 시험 생성해 볼 수 있습니다.</p>
        {DOC_MODULES.map((m) => (
          <ModuleSection key={m} bundleId={bundleId} module={m} builtin={ro} view={detail.view} onChanged={refreshView} />
        ))}
      </section>
    </>
  )
}

// =============================================================================
// 문서 종류 하나
// =============================================================================

function ModuleSection({
  bundleId,
  module,
  builtin,
  view,
  onChanged,
}: {
  bundleId: string
  module: DocModuleId
  builtin: boolean
  view: BundleView
  onChanged: () => void
}) {
  const [open, setOpen] = useState(false)
  const hasKind = view.kinds.includes(module)
  const missing = view.missing_roles[module] ?? []
  const hasGuide = view.guidance.includes(module)
  const hasSkel = view.skeleton_overrides.includes(module)
  const label = moduleLabel(module)

  return (
    <details className="module-card" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>
        <span className="module-head" style={{ flex: 1 }}>
          <span>{label}</span>
          <span className="row-gap wrap">
            {hasKind ? <Badge tone="ok">견본 있음</Badge> : <Badge>견본 없음</Badge>}
            {hasKind && missing.length > 0 && <Badge tone="warn">없는 역할 {missing.length}</Badge>}
            {hasSkel && <Badge tone="info">골격 바꿈</Badge>}
            {hasGuide && <Badge tone="info">추가 지침</Badge>}
          </span>
        </span>
      </summary>
      {open && (
        <div>
          <TemplatePanel bundleId={bundleId} module={module} builtin={builtin} hasKind={hasKind} missing={missing} onChanged={onChanged} />
          <SkeletonPanel bundleId={bundleId} module={module} builtin={builtin} onChanged={onChanged} />
          <GuidePanel bundleId={bundleId} module={module} builtin={builtin} onChanged={onChanged} />
          <TrialPanel bundleId={bundleId} module={module} />
        </div>
      )}
    </details>
  )
}

// ---- 견본 ----------------------------------------------------------------------

function TemplatePanel({
  bundleId,
  module,
  builtin,
  hasKind,
  missing,
  onChanged,
}: {
  bundleId: string
  module: DocModuleId
  builtin: boolean
  hasKind: boolean
  missing: string[]
  onChanged: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<{ message: string; official: boolean } | null>(null)
  const [result, setResult] = useState<KindUploadResult | null>(null)
  const official = OFFICIAL_MODULES.has(module)

  const upload = async (f: File) => {
    setError(null)
    setResult(null)
    const lower = f.name.toLowerCase()
    if (!lower.endsWith('.hwpx') && !lower.endsWith('.hwp')) {
      setError({ message: '견본은 .hwpx 또는 .hwp 파일만 올릴 수 있습니다.', official: false })
      return
    }
    if (f.size > TEMPLATE_MAX_MB * 1024 * 1024) {
      setError({ message: `견본 파일이 ${TEMPLATE_MAX_MB}MB를 넘습니다.`, official: false })
      return
    }
    setBusy(true)
    try {
      setResult(await api.putBundleKind(bundleId, module, f, f.name))
      onChanged()
    } catch (e) {
      setError({ message: errorMessage(e), official: e instanceof ApiError && e.code === 'official_form' })
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!window.confirm(`${moduleLabel(module)} 견본을 지울까요? 지우면 기본 서식(프리셋)으로 만듭니다.`)) return
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      await api.deleteBundleKind(bundleId, module)
      onChanged()
    } catch (e) {
      setError({ message: errorMessage(e), official: false })
    } finally {
      setBusy(false)
    }
  }

  const removed = result ? Object.entries(result.removed_elements).filter(([, n]) => n > 0) : []

  return (
    <div className="check-result">
      <h3>견본 서식</h3>
      <p className="small muted">
        {hasKind ? '견본이 있습니다. 내보낼 때 이 견본의 여백·글꼴·줄간격을 입힙니다.' : '견본이 없으면 기본 서식(신명조)으로 만듭니다.'}
        {official && ' 공문은 기안문 꼴 견본을 쓸 수 없습니다 — 기관명·수신은 위 공문 두문 칸에 넣으세요. 붙임 표 서식만 견본으로 올릴 수 있습니다.'}
      </p>
      {hasKind && missing.length > 0 && (
        <p className="small warn-text">견본에 없는 역할(가까운 서식으로 대신): {missing.join(', ')}</p>
      )}
      {!builtin && (
        <>
          <details>
            <summary>올린 견본은 어떻게 저장되나요</summary>
            <ul className="small">
              <li>.hwp(HWP 5.x)는 HWPX로 바꿉니다. HWP 3.x는 받지 않으니 한글에서 HWPX로 다시 저장해 올리세요.</li>
              <li>
                서식(글꼴·문단·여백)만 남기고 본문 글, 작성자·제목·날짜 메타데이터, 미리보기, 그림, 머리말·꼬리말을 지운 <strong>정제본만</strong> 저장합니다. 원본은
                저장하지 않습니다.
              </li>
              <li>그래도 실제 결재 문서보다는 빈 양식이나 지어낸 내용의 문서를 올리는 편이 안전합니다.</li>
              <li>크기 상한은 {TEMPLATE_MAX_MB}MB입니다.</li>
            </ul>
          </details>
          <div className="row-gap wrap">
            <FilePickButton
              label={busy ? '정제하는 중…' : hasKind ? '견본 바꾸기' : '견본 올리기'}
              accept=".hwpx,.hwp"
              disabled={busy}
              className={hasKind ? 'secondary' : ''}
              onPick={(f) => void upload(f)}
            />
            {hasKind && (
              <button type="button" className="danger" disabled={busy} onClick={() => void remove()}>
                견본 지우기
              </button>
            )}
          </div>
        </>
      )}
      {error && (
        <ErrorBox message={error.message}>
          {error.official && <span className="small">기안문 꼴은 공문 두문(기관명·수신 기본값) 칸으로 대신합니다.</span>}
        </ErrorBox>
      )}
      {result && (
        <div className="notice notice-info" role="status">
          <strong>정제본을 저장했습니다.</strong>
          {removed.length > 0 && <p className="small">지운 것: {removed.map(([k, n]) => `${k} ${n}개`).join(', ')}</p>}
          {result.dropped_files.length > 0 && <p className="small">뺀 파일: {result.dropped_files.join(', ')}</p>}
          {result.missing_roles.length > 0 && <p className="small">없는 역할(가까운 서식으로 대신): {result.missing_roles.join(', ')}</p>}
          {result.warnings.length > 0 && (
            <ul className="small">
              {result.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

// ---- 골격 ----------------------------------------------------------------------

const MARKER_RE = /〔[^〕\n]+〕/g

function markersOf(text: string): string[] {
  return Array.from(new Set(text.match(MARKER_RE) ?? []))
}

/** 422 메시지 '골격을 저장하지 않았습니다 — 문제1 / 문제2'를 문제 목록으로 나눈다. */
function splitProblems(msg: string): string[] {
  const head = '골격을 저장하지 않았습니다 — '
  const body = msg.startsWith(head) ? msg.slice(head.length) : msg
  return body
    .split(' / ')
    .map((s) => s.trim())
    .filter(Boolean)
}

function problemLine(p: string): number | null {
  const m = /^(\d+)번째 줄/.exec(p)
  return m ? Number(m[1]) : null
}

function SkeletonPanel({
  bundleId,
  module,
  builtin,
  onChanged,
}: {
  bundleId: string
  module: DocModuleId
  builtin: boolean
  onChanged: () => void
}) {
  const [sk, setSk] = useState<SkeletonView | null>(null)
  const [text, setText] = useState('')
  const [problems, setProblems] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [showDefault, setShowDefault] = useState(false)
  const areaRef = useRef<HTMLTextAreaElement>(null)
  const id = `sk-${module}`

  useEffect(() => {
    let alive = true
    api
      .getBundleSkeleton(bundleId, module)
      .then((v) => {
        if (!alive) return
        setSk(v)
        setText(v.text)
      })
      .catch((e) => alive && setError(errorMessage(e)))
    return () => {
      alive = false
    }
  }, [bundleId, module])

  // 저장 전 미리 보는 필수 표식 검사(최종 판정은 서버) — 기본 골격의 표식이 빠졌는지
  const missingMarkers = useMemo(() => {
    if (!sk || sk.locked_reason) return []
    const have = new Set(markersOf(text))
    return markersOf(sk.default).filter((m) => !have.has(m))
  }, [sk, text])

  if (error && !sk) return <ErrorBox message={error} />
  if (!sk) return <p className="small muted">골격을 불러오는 중…</p>

  if (sk.locked_reason) {
    return (
      <div className="check-result">
        <h3>출력 골격</h3>
        <p className="small muted">{sk.locked_reason}</p>
      </div>
    )
  }

  const dirty = text !== sk.text
  const readOnly = builtin

  const goLine = (line: number) => {
    const ta = areaRef.current
    if (!ta) return
    const lines = text.split('\n')
    const start = lines.slice(0, line - 1).reduce((n, l) => n + l.length + 1, 0)
    const end = start + (lines[line - 1]?.length ?? 0)
    ta.focus()
    ta.setSelectionRange(start, end)
  }

  const save = async () => {
    setBusy(true)
    setError(null)
    setProblems([])
    setSaved(false)
    try {
      if (text.length > SKELETON_MAX_CHARS) throw new Error(`골격이 너무 깁니다(${SKELETON_MAX_CHARS}자 이하).`)
      const v = await api.putBundleSkeleton(bundleId, module, text)
      setSk(v)
      setText(v.text)
      setSaved(true)
      onChanged()
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) setProblems(splitProblems(e.message))
      else setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const reset = async () => {
    if (!window.confirm('덮어쓴 골격을 지우고 기본 골격으로 되돌릴까요?')) return
    setBusy(true)
    setError(null)
    setProblems([])
    setSaved(false)
    try {
      const v = await api.deleteBundleSkeleton(bundleId, module)
      setSk(v)
      setText(v.text)
      onChanged()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="check-result">
      <h3>
        출력 골격 {sk.overridden ? <Badge tone="info">바꾼 골격</Badge> : <Badge>기본 골격</Badge>}
      </h3>
      <p className="small muted">
        절 제목과 순서만 바꿀 수 있습니다. 〔표:…〕 같은 고정 블록 표식과 그 표식이 딸린 제목, {'{{…}}'} 자리표시자, {'<!-- section: … -->'} 구획 줄은 지우거나
        새로 만들 수 없고, 저장할 때 검사해 빠졌으면 저장을 막습니다.
      </p>
      <label htmlFor={id}>
        <span className="sr-only">{moduleLabel(module)} 출력 골격</span>
        <textarea
          id={id}
          ref={areaRef}
          rows={Math.min(24, Math.max(8, text.split('\n').length + 1))}
          value={text}
          readOnly={readOnly}
          spellCheck={false}
          aria-invalid={problems.length > 0 || undefined}
          aria-describedby={problems.length ? `${id}-problems` : undefined}
          onChange={(e) => {
            setSaved(false)
            setText(e.target.value)
          }}
        />
      </label>
      {missingMarkers.length > 0 && !readOnly && (
        <p className="small warn-text" role="status">
          기본 골격에 있는 표식이 빠졌습니다: {missingMarkers.join(' ')} — 이대로는 저장되지 않습니다.
        </p>
      )}
      {problems.length > 0 && (
        <div id={`${id}-problems`} className="notice notice-error" role="alert">
          <strong>골격을 저장하지 않았습니다.</strong> 다음을 고치세요.
          <ul className="small">
            {problems.map((p, i) => {
              const line = problemLine(p)
              return (
                <li key={i}>
                  {p}{' '}
                  {line != null && (
                    <button type="button" className="secondary small-btn" onClick={() => goLine(line)}>
                      {line}번째 줄로
                    </button>
                  )}
                </li>
              )
            })}
          </ul>
        </div>
      )}
      {error && <ErrorBox message={error} />}
      <div className="row-gap wrap">
        {!readOnly && (
          <>
            <button type="button" disabled={busy || !dirty} onClick={() => void save()}>
              {busy ? '검사하는 중…' : '골격 검사 후 저장'}
            </button>
            {dirty && (
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => {
                  setText(sk.text)
                  setProblems([])
                }}
              >
                고친 것 되돌리기
              </button>
            )}
            {sk.overridden && (
              <button type="button" className="secondary" disabled={busy} onClick={() => void reset()}>
                기본 골격으로
              </button>
            )}
          </>
        )}
        {sk.overridden && (
          <button type="button" className="secondary" aria-expanded={showDefault} onClick={() => setShowDefault(!showDefault)}>
            {showDefault ? '기본 골격 닫기' : '기본 골격 보기'}
          </button>
        )}
        {saved && !dirty && <Badge tone="ok">저장됨</Badge>}
      </div>
      {showDefault && sk.overridden && (
        <label htmlFor={`${id}-default`}>
          기본 골격 (읽기 전용)
          <textarea id={`${id}-default`} rows={Math.min(20, sk.default.split('\n').length + 1)} value={sk.default} readOnly spellCheck={false} />
        </label>
      )}
    </div>
  )
}

// ---- 추가 지침 -------------------------------------------------------------------

function GuidePanel({
  bundleId,
  module,
  builtin,
  onChanged,
}: {
  bundleId: string
  module: DocModuleId
  builtin: boolean
  onChanged: () => void
}) {
  const [orig, setOrig] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)
  const id = `gd-${module}`

  useEffect(() => {
    let alive = true
    api
      .getBundleGuide(bundleId, module)
      .then((v) => {
        if (!alive) return
        setOrig(v.text)
        setText(v.text)
      })
      .catch((e) => alive && setError(errorMessage(e)))
    return () => {
      alive = false
    }
  }, [bundleId, module])

  if (orig == null) return error ? <ErrorBox message={error} /> : <p className="small muted">추가 지침을 불러오는 중…</p>

  const save = async () => {
    setBusy(true)
    setError(null)
    setSaved(false)
    try {
      if (text.length > GUIDE_MAX_CHARS) throw new Error(`추가 지침은 ${GUIDE_MAX_CHARS}자 이하로 써 주세요.`)
      const v = await api.putBundleGuide(bundleId, module, text)
      setOrig(v.text)
      setText(v.text)
      setSaved(true)
      onChanged()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const over = text.length > GUIDE_MAX_CHARS
  return (
    <div className="check-result">
      <h3>추가 지침</h3>
      <label htmlFor={id}>
        <span className="small muted" style={{ fontWeight: 400 }}>
          앱 지침 뒤에 덧붙입니다(앱 지침 본문은 고칠 수 없습니다). 외부 공급자로 보낼 때는 여기 쓴 이름도 확인합니다. 실명·전화번호는 쓰지 마세요.
        </span>
        <textarea
          id={id}
          rows={4}
          value={text}
          readOnly={builtin}
          aria-invalid={over || undefined}
          onChange={(e) => {
            setSaved(false)
            setText(e.target.value)
          }}
        />
      </label>
      <div className="row-gap wrap">
        <span className={`small ${over ? 'error-text' : 'muted'}`}>
          {text.length.toLocaleString('ko-KR')} / {GUIDE_MAX_CHARS.toLocaleString('ko-KR')}자
        </span>
        {!builtin && (
          <button type="button" disabled={busy || text === orig || over} onClick={() => void save()}>
            {busy ? '저장 중…' : '지침 저장'}
          </button>
        )}
        {saved && text === orig && <Badge tone="ok">저장됨</Badge>}
      </div>
      {error && <ErrorBox message={error} />}
    </div>
  )
}

// ---- 견본 시험 생성 ----------------------------------------------------------------

function TrialPanel({ bundleId, module }: { bundleId: string; module: DocModuleId }) {
  const [extra, setExtra] = useState('')
  const [jobId, setJobId] = useState<string | null>(null)
  const [trial, setTrial] = useState<TrialView | null>(null)
  const [mask, setMask] = useState<MaskCheckView | null>(null)
  const lastMask = useRef<MaskCheckView | null>(null) // 422 mask_check의 후보를 얹을 직전 학외 판정
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [external, setExternal] = useState<string | null>(null)
  const id = `tr-${module}`

  const { job, active, cancel, cancelling, error: pollError } = useJob(jobId, null, {
    onFinish: (j) => {
      api
        .getBundleTrial(j.id)
        .then(setTrial)
        .catch((e) => setError(errorMessage(e)))
    },
  })

  const start = async (confirmed: boolean) => {
    setBusy(true)
    setError(null)
    try {
      const body = { extra_instruction: extra.trim() || undefined }
      if (!confirmed) {
        const mc = await api.bundleTryMaskCheck(bundleId, module, body)
        lastMask.current = mc
        setExternal(mc.external ? mc.provider_name || mc.provider_id || '외부 공급자' : null)
        if (mc.external && mc.candidates.length > 0) {
          setMask(mc)
          return
        }
      }
      setMask(null)
      setTrial(null)
      const v = await api.bundleTry(bundleId, module, { ...body, names_confirmed: confirmed })
      setJobId(v.id)
    } catch (e) {
      if (isMaskCheckError(e)) {
        // 서버가 이름 확인을 요구하면 응답에 실린 후보로(없으면 다시 받아) 묻는다
        try {
          const mc = await maskViewFromError(e, lastMask.current, () =>
            api.bundleTryMaskCheck(bundleId, module, { extra_instruction: extra.trim() || undefined }),
          )
          lastMask.current = mc
          setMask(mc)
        } catch (e2) {
          setError(errorMessage(e2))
        }
      } else setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const download = async (file: string) => {
    if (!jobId) return
    try {
      await downloadFile(bundleTrialFileUrl(jobId, file), file)
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <div className="check-result">
      <h3>견본 시험 생성</h3>
      <p className="small muted">
        지어낸 예시 행사(가상 연구성과 공유회)로 이 묶음의 골격·추가 지침·견본을 써서 문서를 만들고 HWPX·PDF로 내보냅니다. 실제 행사 폴더에는 남지 않습니다. 설정의
        모델 공급자를 그대로 쓰므로 시간이 걸릴 수 있습니다.
      </p>
      <label htmlFor={id}>
        이번 시험에만 덧붙일 지침 (선택)
        <input id={id} value={extra} maxLength={2000} disabled={active} onChange={(e) => setExtra(e.target.value)} />
      </label>
      <div className="row-gap wrap">
        <button type="button" disabled={busy || active || !!mask} onClick={() => void start(false)}>
          {active ? '만드는 중…' : busy ? '확인하는 중…' : '시험 생성'}
        </button>
        {active && (
          <button type="button" className="secondary" disabled={cancelling} onClick={() => void cancel()}>
            {cancelling ? '취소하는 중…' : '취소'}
          </button>
        )}
      </div>
      {external && !mask && (job || busy) && <p className="small muted">외부 공급자 '{external}'로 보냅니다.</p>}

      {mask && (
        <div className="notice notice-error" role="alert">
          <strong>외부 공급자 '{mask.provider_name || mask.provider_id}'로 보낼 글에 사람 이름으로 보이는 말이 있습니다.</strong>
          <p className="small">추가 지침·묶음 지침·골격에서 찾았습니다. 실명이면 고친 뒤 다시 시도하세요.</p>
          <ul className="small">
            {mask.candidates.map((c, i) => (
              <li key={i}>
                <strong>
                  {c.name}
                  {c.title && ` ${c.title}`}
                </strong>{' '}
                — {c.source}
                {c.excerpt && <span className="muted"> · “{c.excerpt}”</span>}
              </li>
            ))}
          </ul>
          <div className="notice-actions row-gap wrap">
            <button type="button" className="secondary" onClick={() => setMask(null)}>
              돌아가 고치기
            </button>
            <button type="button" className="danger" disabled={busy} onClick={() => void start(true)}>
              실명이 아님 — 그대로 보내기
            </button>
          </div>
        </div>
      )}

      {job && (
        <p className="small" role="status" aria-live="polite">
          {job.state === 'done' ? <Badge tone="ok">끝</Badge> : job.state === 'failed' ? <Badge tone="danger">실패</Badge> : job.state === 'cancelled' ? <Badge>취소됨</Badge> : <Badge tone="info">진행 중</Badge>}{' '}
          {/* 끝·취소는 배지로 충분하다(같은 말을 두 번 쓰지 않는다). 실패는 이유를 붙인다. */}
          {(!isJobFinished(job) || job.state === 'failed') && jobStatusText(job)}
        </p>
      )}
      {pollError && <ErrorBox message={pollError} />}
      {error && <ErrorBox message={error} />}

      {trial && (
        <div>
          {trial.export_error && <ErrorBox message={`내보내기를 하지 못했습니다(원고는 아래에 있습니다): ${trial.export_error}`} />}
          {trial.exports.length > 0 && (
            <ul className="plain-list">
              {trial.exports.map((r) => (
                <li key={r.file} className="row-gap wrap">
                  <Badge>{r.format.toUpperCase()}</Badge>
                  <span className="small" style={{ overflowWrap: 'anywhere', minWidth: 0 }}>{r.file}</span>
                  <button type="button" className="secondary small-btn" onClick={() => void download(r.file)}>
                    받기
                  </button>
                  {r.warnings.length > 0 && <span className="small warn-text">{r.warnings.join(' / ')}</span>}
                </li>
              ))}
            </ul>
          )}
          <details open>
            <summary>원고 미리보기</summary>
            <div className="card">
              <MarkdownView markdown={trial.markdown} showBoundaries emptyText="만든 원고가 없습니다." />
            </div>
          </details>
        </div>
      )}
    </div>
  )
}
