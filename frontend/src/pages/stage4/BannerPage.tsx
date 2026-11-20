// 현수막·배너 화면(stage4-design 3-2·3-2-1·7-3 2 — 화면 갈래 B).
// [품목표] 프리셋·자유 치수·수량·위치·교내/교외·설치 방식·면·가공·거치대·QR, 품목별 시안 미리보기(서버 PNG)·
//          시안 출처(포스터 대표 시안 / 이 품목 AI 시안 고정)·[이 품목만 AI 시안]·[시안 출력](현수막 1:10·배너 1:1 PDF)
// [발주 지시서] 일정·철거 책임·연락·후원·자유 메모, 메일 본문 미리보기·[메일 본문 복사]·[지시서·붙임 내보내기]
// [업체 시안 확인] 품목 상태, 확정 전 점검(문구 원고·날짜요일·수량·치수 나란히 + 4항목 체크)
// 품목표 편집은 넓은 화면에서만(7-3 4). 좁은 화면은 보기·상태 바꾸기만 한다.
// AI HTML은 띄우지 않는다 — 미리보기는 서버가 그린 PNG(<img>)와 PDF(새 창)뿐이다(질문 33).
import { useEffect, useMemo, useState } from 'react'
import {
  api,
  BANNER_FINISHING,
  BANNER_KINDS,
  BANNER_MOUNTS,
  BANNER_STANDS,
  BANNER_STATUSES,
  bannerItemFormatId,
  errorMessage,
  isBannerDraftKind,
  latestPromoExport,
  promoFileUrl,
  promoThumbUrl,
  VENDOR_CHECKS,
  type BannerInputs,
  type BannerItem,
  type BannerKind,
  type BannerMount,
  type BannerPreset,
  type BannerReview,
  type BannerStand,
  type BannerStatus,
  type NameCandidate,
  type OrderSheet,
  type OrderView,
  type PromoView,
} from '../../api'
import { Badge, ErrorBox, InfoBox, newId } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import {
  CopyButton,
  DownloadButton,
  PdfOpenLink,
  PngPreview,
  PromoColumns,
  PromoFileList,
  PromoFindingCounts,
  PromoFindingsPanel,
  PromoJobLine,
  PromoLoadError,
  PromoShell,
  PromoTabs,
  PromoThumb,
  usePromoJob,
  useLoad,
  useWideScreen,
  type PromoJobState,
} from './common'
import { intIn, maskCandidates, moveTo, startErrorText, useDraft } from './commonB'
import MaskConfirm from '../doc/MaskConfirm'

type Tab = 'items' | 'order' | 'vendor'
const TABS = [
  { id: 'items', label: '품목표' },
  { id: 'order', label: '발주 지시서' },
  { id: 'vendor', label: '업체 시안 확인' },
] as const

const SIZE_FREE = '__free__'

/** 새 품목 기본값. 상태·업체 확인은 서버가 '준비'·빈 값으로 정한다. */
function newItem(kind: BannerKind = '가로 현수막', w = 5000, h = 900): BannerItem {
  return {
    id: newId('bi'),
    kind,
    w_mm: w,
    h_mm: h,
    qty: 1,
    place: '',
    outdoor: false,
    mount: kind === '가로등 배너' ? '지주' : kind === 'X배너' || kind === '입간판' ? '실내' : '벽면',
    sides: 1,
    finishing: kind === '가로 현수막' || kind === '세로 현수막' ? ['열재단', '아일렛'] : [],
    stand: kind === 'X배너' ? '실내' : '없음',
    install: true,
    show_qr: false,
    variant_source: 'poster',
    variant_id: null,
    status: '준비',
    vendor_checks: {},
    note: '',
  }
}

function sizeText(it: Pick<BannerItem, 'w_mm' | 'h_mm'>): string {
  return `${it.w_mm}×${it.h_mm}mm`
}

/** 시안 PDF 축척 표기(PromoExport.scale — 0.1이면 1:10). */
function scaleText(scale: number): string {
  if (!scale || scale >= 0.999) return '1:1'
  return `1:${Math.round(1 / scale)}`
}

function statusTone(s: BannerStatus): 'plain' | 'ok' | 'warn' | 'info' {
  if (s === '확정' || s === '설치') return 'ok'
  if (s === '수정 요청') return 'warn'
  if (s === '의뢰' || s === '업체 시안 받음') return 'info'
  return 'plain'
}

export default function BannerPage({ eventId }: { eventId: string }) {
  const load = useLoad<PromoView<BannerInputs>>(() => api.getBanner(eventId), [eventId])
  const job = usePromoJob(load.data?.running_job, () => void load.reload())
  const [tab, setTab] = useState<Tab>('items')
  const v = load.data
  // 바뀜 띠의 [다시 출력] = 품목표의 [시안 출력(전체)] — 품목표 초안이 저장 안 됐으면 막는다(품목표 탭이 알려 준다)
  const [itemsDirty, setItemsDirty] = useState(false)
  const [bandError, setBandError] = useState<string | null>(null)
  const reprintAll = async () => {
    setBandError(null)
    try {
      job.start(await api.renderBannerItems(eventId, {}))
    } catch (e) {
      setBandError(startErrorText(e))
    }
  }
  const draftCount = v ? v.inputs.items.filter((it) => isBannerDraftKind(it.kind)).length : 0

  return (
    <PromoShell
      eventId={eventId}
      title="현수막·배너"
      badges={
        v && (
          <>
            <PromoFindingCounts findings={v.findings} />
            <Badge tone="plain">품목 {v.inputs.items.length}개</Badge>
          </>
        )
      }
    >
      {load.error ? (
        <PromoLoadError error={load.error} onRetry={() => void load.reload()} what="현수막·배너" />
      ) : !v ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          <ChangeBand
            changes={v.changes}
            actions={{ reprint: () => void reprintAll() }}
            busy={job.active}
            blocked={{ reprint: itemsDirty ? '품목표를 먼저 저장하세요' : draftCount === 0 ? '시안을 내는 품목이 없습니다' : null }}
          />
          {bandError && <ErrorBox message={bandError} />}
          <PromoJobLine state={job} />
          <PromoColumns
            right={
              <>
                <PromoFindingsPanel findings={v.findings} />
                <section className="card" aria-labelledby="p4-banner-files-h">
                  <h2 id="p4-banner-files-h">출력 파일</h2>
                  <PromoFileList eventId={eventId} module="banner" files={v.files} />
                </section>
              </>
            }
          >
            <PromoTabs tabs={TABS} value={tab} onChange={setTab} label="현수막·배너 화면" idBase="p4-banner" />
            {/* 탭을 바꿔도 저장하지 않은 품목표·지시서 초안(useDraft)이 사라지지 않게 세 탭을 모두 붙여 두고 숨긴다 */}
            <div id="p4-banner-panel" role="tabpanel" aria-labelledby={`p4-banner-tab-${tab}`}>
              <div hidden={tab !== 'items'}>
                <ItemsTab eventId={eventId} view={v} setView={load.setData} job={job} onDirtyChange={setItemsDirty} />
              </div>
              <div hidden={tab !== 'order'}>
                <OrderTab eventId={eventId} items={v.inputs.items} jobActive={job.active} onExported={() => void load.reload()} />
              </div>
              <div hidden={tab !== 'vendor'}>
                <VendorTab eventId={eventId} view={v} setView={load.setData} />
              </div>
            </div>
          </PromoColumns>
        </>
      )}
    </PromoShell>
  )
}

// ---- 품목표 -------------------------------------------------------------------------------

function ItemsTab({
  eventId,
  view,
  setView,
  job,
  onDirtyChange,
}: {
  eventId: string
  view: PromoView<BannerInputs>
  setView: (v: PromoView<BannerInputs>) => void
  job: PromoJobState
  onDirtyChange: (dirty: boolean) => void
}) {
  const wide = useWideScreen()
  const presets = useLoad(() => api.bannerPresets(), [])
  const { draft, setDraft, dirty, reset } = useDraft<BannerInputs>(view.inputs, view)
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [startErr, setStartErr] = useState<string | null>(null)
  const [names, setNames] = useState<{ item: string; list: NameCandidate[] } | null>(null)
  const [aiBusy, setAiBusy] = useState<string | null>(null)
  const items = draft?.items ?? []
  const editable = wide

  const setItems = (next: BannerItem[]) => draft && setDraft({ ...draft, items: next })
  const patch = (i: number, p: Partial<BannerItem>) => setItems(items.map((it, k) => (k === i ? { ...it, ...p } : it)))

  const save = async () => {
    if (!draft) return
    setSaving(true)
    setError(null)
    try {
      const nv = await api.saveBannerItems(eventId, draft)
      setView(nv)
      reset(nv.inputs)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const render = async (only?: string) => {
    setStartErr(null)
    try {
      job.start(await api.renderBannerItems(eventId, only ? { items: [only] } : {}))
    } catch (e) {
      setStartErr(startErrorText(e))
    }
  }

  const ai = async (itemId: string, confirmed = false) => {
    setStartErr(null)
    setAiBusy(itemId)
    try {
      job.start(await api.bannerItemAi(eventId, itemId, { count: 1, names_confirmed: confirmed }))
      setNames(null)
    } catch (e) {
      const cands = maskCandidates(e)
      if (cands) setNames({ item: itemId, list: cands })
      else setStartErr(startErrorText(e))
    } finally {
      setAiBusy(null)
    }
  }

  const pin = async (itemId: string, vid: string | null) => {
    setStartErr(null)
    try {
      const nv = await api.setBannerItemVariant(eventId, itemId, vid)
      setView(nv)
      if (!dirty) reset(nv.inputs)
    } catch (e) {
      setStartErr(errorMessage(e))
    }
  }

  const draftCount = view.inputs.items.filter((it) => isBannerDraftKind(it.kind)).length
  const busy = job.active || saving

  return (
    <section className="card" aria-labelledby="p4b-items-h">
      <h2 id="p4b-items-h">품목표</h2>
      {!wide && <InfoBox>좁은 화면에서는 품목을 볼 수만 있습니다. 품목표를 고치려면 넓은 화면(창을 넓히거나 PC)에서 여세요.</InfoBox>}
      {presets.error != null && <p className="small warn-text">치수 프리셋을 읽지 못했습니다 — 치수를 직접 적으세요.</p>}
      {items.length === 0 && <p className="small muted">아직 품목이 없습니다. 아래 [품목 더하기]로 현수막·배너를 넣으세요.</p>}
      <ol className="p4b-list">
        {items.map((it, i) => (
          <li key={it.id} className="p4b-row">
            <div className="p4b-row-head">
              <strong>{i + 1}번</strong>
              <span className="grow">
                {it.kind} · {sizeText(it)} · {it.qty}개{it.place ? ` · ${it.place}` : ''}
              </span>
              <Badge tone={statusTone(it.status)}>{it.status}</Badge>
              {it.outdoor && <Badge tone="warn">교외 게시</Badge>}
              {editable && (
                <>
                  <button type="button" className="secondary small-btn" disabled={i === 0} onClick={() => setItems(moveTo(items, i, i - 1))} aria-label={`${i + 1}번 품목 위로`}>
                    ↑
                  </button>
                  <button type="button" className="secondary small-btn" disabled={i === items.length - 1} onClick={() => setItems(moveTo(items, i, i + 1))} aria-label={`${i + 1}번 품목 아래로`}>
                    ↓
                  </button>
                  <button type="button" className="danger small-btn" onClick={() => setItems(items.filter((_, k) => k !== i))}>
                    빼기
                  </button>
                </>
              )}
            </div>
            {editable && <ItemEditor item={it} presets={presets.data?.presets ?? []} onChange={(p) => patch(i, p)} />}
            {isBannerDraftKind(it.kind) ? (
              <ItemDraft
                eventId={eventId}
                view={view}
                item={view.inputs.items.find((x) => x.id === it.id) ?? null}
                busy={busy || dirty}
                aiBusy={aiBusy === it.id}
                onRender={() => void render(it.id)}
                onAi={() => void ai(it.id)}
                onPin={(vid) => void pin(it.id, vid)}
              />
            ) : (
              <p className="small muted">이 품목({it.kind})은 시안을 만들지 않고 발주 지시서의 품목 행에만 들어갑니다.</p>
            )}
            {names && names.item === it.id && (
              // 포스터와 같은 확인 판: 고른 이름은 가림 사전에 넣어 표식으로 바꿔 보낸다
              <MaskConfirm
                eventId={eventId}
                view={{ external: true, provider_id: null, provider_name: '학외 공급자', candidates: names.list, masked: [] }}
                what="현수막 품목 AI 시안"
                onCancel={() => setNames(null)}
                onProceed={() => {
                  setNames(null)
                  void ai(it.id, true)
                }}
              />
            )}
          </li>
        ))}
      </ol>
      {editable && <AddItem presets={presets.data?.presets ?? []} onAdd={(it) => setItems([...items, it])} />}
      {error && <ErrorBox message={error} />}
      {startErr && <ErrorBox message={startErr} />}
      <div className="p4b-sticky">
        {editable && (
          <>
            <button type="button" disabled={!dirty || saving} onClick={() => void save()}>
              {saving ? '저장 중…' : '품목표 저장'}
            </button>
            <button type="button" className="secondary" disabled={!dirty || saving} onClick={() => reset()}>
              고친 것 버리기
            </button>
          </>
        )}
        <button type="button" className="secondary" disabled={busy || dirty || draftCount === 0} onClick={() => void render()}>
          시안 출력(전체 {draftCount}개)
        </button>
        <span className="small muted">
          {dirty ? '저장하지 않은 고침이 있습니다 — 저장해야 시안을 만들 수 있습니다.' : '가로·세로 현수막은 1:10 축척 PDF, X배너·가로등 배너·입간판은 1:1 PDF로 냅니다.'}
        </span>
      </div>
    </section>
  )
}

function ItemEditor({ item, presets, onChange }: { item: BannerItem; presets: BannerPreset[]; onChange: (p: Partial<BannerItem>) => void }) {
  const mine = presets.filter((p) => p.kind === item.kind)
  const presetIdx = mine.findIndex((p) => p.w_mm === item.w_mm && p.h_mm === item.h_mm)
  const draftKind = isBannerDraftKind(item.kind)
  return (
    <>
      <div className="p4b-fields">
        <label>
          종류
          <select
            value={item.kind}
            onChange={(e) => {
              const kind = e.target.value as BannerKind
              const first = presets.find((p) => p.kind === kind)
              onChange({ kind, ...(first ? { w_mm: first.w_mm, h_mm: first.h_mm } : {}), ...(isBannerDraftKind(kind) ? {} : { show_qr: false }) })
            }}
          >
            {BANNER_KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label>
          치수 프리셋
          <select
            value={presetIdx >= 0 ? String(presetIdx) : SIZE_FREE}
            onChange={(e) => {
              if (e.target.value === SIZE_FREE) return
              const p = mine[Number(e.target.value)]
              if (p) onChange({ w_mm: p.w_mm, h_mm: p.h_mm })
            }}
          >
            <option value={SIZE_FREE}>직접 입력</option>
            {mine.map((p, k) => (
              <option key={p.label} value={String(k)}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          가로(mm)
          <input type="number" min={1} max={100000} value={item.w_mm} onChange={(e) => onChange({ w_mm: intIn(e.target.value, item.w_mm, 1, 100000) })} />
        </label>
        <label>
          세로(mm)
          <input type="number" min={1} max={100000} value={item.h_mm} onChange={(e) => onChange({ h_mm: intIn(e.target.value, item.h_mm, 1, 100000) })} />
        </label>
        <label>
          수량
          <input type="number" min={1} max={999} value={item.qty} onChange={(e) => onChange({ qty: intIn(e.target.value, item.qty, 1, 999) })} />
        </label>
        <label className="span-2">
          설치 위치
          <input value={item.place} maxLength={200} placeholder="예: 정문 게시대, 본관 입구" onChange={(e) => onChange({ place: e.target.value })} />
        </label>
        <label>
          설치 방식
          <select value={item.mount} onChange={(e) => onChange({ mount: e.target.value as BannerMount })}>
            {BANNER_MOUNTS.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>
        <label>
          면
          <select value={item.sides} onChange={(e) => onChange({ sides: Number(e.target.value) === 2 ? 2 : 1 })}>
            <option value={1}>단면</option>
            <option value={2}>양면</option>
          </select>
        </label>
        <label>
          거치대
          <select value={item.stand} onChange={(e) => onChange({ stand: e.target.value as BannerStand })}>
            {BANNER_STANDS.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      </div>
      <fieldset>
        <legend>가공</legend>
        <div className="p4b-checks">
          {BANNER_FINISHING.map((f) => (
            <label key={f} className="check">
              <input
                type="checkbox"
                checked={item.finishing.includes(f)}
                onChange={(e) => onChange({ finishing: e.target.checked ? [...item.finishing, f] : item.finishing.filter((x) => x !== f) })}
              />
              {f}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="p4b-checks">
        <label className="check">
          <input type="checkbox" checked={item.outdoor} onChange={(e) => onChange({ outdoor: e.target.checked })} />
          교외(옥외) 게시
        </label>
        <label className="check">
          <input type="checkbox" checked={item.install} onChange={(e) => onChange({ install: e.target.checked })} />
          업체 설치 요청
        </label>
        {draftKind && (
          <label className="check">
            <input type="checkbox" checked={item.show_qr} onChange={(e) => onChange({ show_qr: e.target.checked })} />
            QR 넣기(포스터 QR 주소)
          </label>
        )}
      </div>
      <label>
        비고
        <input value={item.note} maxLength={500} onChange={(e) => onChange({ note: e.target.value })} />
      </label>
    </>
  )
}

function AddItem({ presets, onAdd }: { presets: BannerPreset[]; onAdd: (it: BannerItem) => void }) {
  const [pick, setPick] = useState('0')
  const choices = presets.length > 0 ? presets : [{ kind: '가로 현수막' as BannerKind, w_mm: 5000, h_mm: 900, label: '가로 현수막 5000×900mm' }]
  return (
    <div className="row-gap wrap" style={{ marginTop: 'var(--space-sm)' }}>
      <label>
        새 품목
        <select value={pick} onChange={(e) => setPick(e.target.value)}>
          {choices.map((p, k) => (
            <option key={p.label} value={String(k)}>
              {p.label}
            </option>
          ))}
          <option value="free">기타(치수 직접 입력)</option>
        </select>
      </label>
      <button
        type="button"
        className="secondary"
        onClick={() => {
          if (pick === 'free') onAdd(newItem('기타', 1000, 1000))
          else {
            const p = choices[Number(pick)] ?? choices[0]
            onAdd(newItem(p.kind, p.w_mm, p.h_mm))
          }
        }}
      >
        품목 더하기
      </button>
    </div>
  )
}

/** 품목 한 줄의 시안 영역: 최근 PNG·PDF(축척)·문구 txt, 시안 출처(포스터 / 이 품목 AI 시안 고정). */
function ItemDraft({
  eventId,
  view,
  item,
  busy,
  aiBusy,
  onRender,
  onAi,
  onPin,
}: {
  eventId: string
  view: PromoView<BannerInputs>
  item: BannerItem | null
  busy: boolean
  aiBusy: boolean
  onRender: () => void
  onAi: () => void
  onPin: (vid: string | null) => void
}) {
  if (!item) return <p className="small muted">새 품목입니다 — 품목표를 저장하면 시안을 만들 수 있습니다.</p>
  const fid = bannerItemFormatId(item)
  const png = latestPromoExport(view.files, 'png', fid)
  const pdf = latestPromoExport(view.files, 'pdf', fid)
  const txt = latestPromoExport(view.files, 'txt', fid)
  const result = view.formats.find((r) => r.format_id === fid)
  const own = view.variants.filter((x) => x.for_format === fid)
  const pinned = item.variant_source === 'own' ? item.variant_id : null
  return (
    <div className="p4b-item-draft">
      <PngPreview
        src={png ? `${promoFileUrl(eventId, 'banner', png.file, true)}&t=${encodeURIComponent(png.at)}` : null}
        alt={`${item.kind} ${sizeText(item)} 시안`}
        caption={png ? <span className="muted">확인용 PNG(축척)</span> : undefined}
      />
      <div>
        <p className="small">
          시안 출처:{' '}
          {pinned ? <Badge tone="info">이 품목 AI 시안</Badge> : <Badge tone="plain">포스터 대표 시안(없으면 학교 기본 띠)</Badge>}
          {result && result.issues.length > 0 && (
            <>
              {' '}
              <Badge tone="warn">측정 {result.issues.length}건</Badge>
            </>
          )}
        </p>
        {own.length > 0 && (
          <>
            <p className="small muted">이 품목 치수로 만든 AI 시안 — 눌러서 고정합니다.</p>
            <div className="p4b-variants" role="group" aria-label="품목 시안 고르기">
              {own.map((x) => (
                <button key={x.id} type="button" aria-pressed={pinned === x.id} disabled={busy} onClick={() => onPin(pinned === x.id ? null : x.id)} title={x.concept || x.id}>
                  <PromoThumb src={promoThumbUrl(eventId, 'banner', x.id)} alt={`시안 ${x.id}`} chosen={pinned === x.id} />
                </button>
              ))}
            </div>
            {pinned && (
              <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onPin(null)}>
                고정 풀기(포스터 시안 쓰기)
              </button>
            )}
          </>
        )}
        <div className="row-gap wrap" style={{ marginTop: 'var(--space-xs)' }}>
          <button type="button" className="secondary small-btn" disabled={busy} onClick={onRender}>
            이 품목만 출력
          </button>
          <button type="button" className="secondary small-btn" disabled={busy || aiBusy} onClick={onAi}>
            {aiBusy ? '보내는 중…' : '이 품목만 AI 시안'}
          </button>
          {pdf && <PdfOpenLink eventId={eventId} module="banner" file={pdf.file} label={`시안 PDF(${scaleText(pdf.scale)})`} />}
          {txt && <DownloadButton url={promoFileUrl(eventId, 'banner', txt.file)} name={txt.file} label="문구 원고(txt)" />}
        </div>
        <p className="small muted">AI 시안은 포스터의 행사 성격 한 줄을 씁니다. 끝나면 첫 시안이 이 품목에 고정됩니다.</p>
      </div>
    </div>
  )
}

// ---- 발주 지시서 ----------------------------------------------------------------------------

const ORDER_DATES: ReadonlyArray<{ key: keyof OrderSheet; label: string }> = [
  { key: 'draft_due', label: '시안 회신 희망일' },
  { key: 'confirm_due', label: '시안 확정일' },
  { key: 'install_on', label: '설치일' },
  { key: 'post_from', label: '게시 시작' },
  { key: 'post_to', label: '게시 끝' },
  { key: 'remove_on', label: '철거일' },
]

function OrderTab({ eventId, items, jobActive, onExported }: { eventId: string; items: BannerItem[]; jobActive: boolean; onExported: () => void }) {
  const load = useLoad<OrderView>(() => api.getBannerOrder(eventId), [eventId])
  const ov = load.data
  const { draft, setDraft, dirty, reset } = useDraft<OrderSheet>(ov?.order, ov)
  const [sponsorText, setSponsorText] = useState('')
  const [saving, setSaving] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [changed, setChanged] = useState<string[] | null>(null)

  useEffect(() => {
    if (!dirty && ov) setSponsorText(ov.order.sponsors.join('\n'))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ov])

  if (load.error) return <PromoLoadError error={load.error} onRetry={() => void load.reload()} what="발주 지시서" />
  if (!ov || !draft) return <p className="muted">불러오는 중…</p>

  const set = (p: Partial<OrderSheet>) => setDraft({ ...draft, ...p })
  const save = async (): Promise<boolean> => {
    setSaving(true)
    setError(null)
    try {
      const nv = await api.saveBannerOrder(eventId, { ...draft, sponsors: sponsorText.split('\n').map((s) => s.trim()).filter(Boolean) })
      load.setData(nv)
      reset(nv.order)
      return true
    } catch (e) {
      setError(errorMessage(e))
      return false
    } finally {
      setSaving(false)
    }
  }
  const doExport = async () => {
    if (dirty && !(await save())) return
    setExporting(true)
    setError(null)
    try {
      const nv = await api.exportBannerOrder(eventId)
      load.setData(nv)
      reset(nv.order)
      setChanged(nv.changed_items)
      onExported()
    } catch (e) {
      setError(startErrorText(e))
    } finally {
      setExporting(false)
    }
  }
  const nameOf = (id: string) => {
    const k = items.findIndex((it) => it.id === id)
    return k >= 0 ? `${k + 1}번 ${items[k].kind}` : id
  }
  const pdf = latestPromoExport(ov.files, 'pdf')
  const zip = latestPromoExport(ov.files, 'zip')
  const txt = latestPromoExport(ov.files, 'txt')

  return (
    <>
      <section className="card" aria-labelledby="p4b-order-h">
        <h2 id="p4b-order-h">발주 지시서</h2>
        <p className="small muted">업체 이름·주소는 저장하지 않습니다. 메일은 사람이 직접 보냅니다(본문 복사 → 메일 앱).</p>
        <div className="p4b-fields">
          {ORDER_DATES.map((d) => (
            <label key={d.key}>
              {d.label}
              <input type="date" value={(draft[d.key] as string | null) ?? ''} onChange={(e) => set({ [d.key]: e.target.value || null } as Partial<OrderSheet>)} />
            </label>
          ))}
          <label>
            철거 책임(부서)
            <input value={draft.remove_by} maxLength={100} onChange={(e) => set({ remove_by: e.target.value })} />
          </label>
          <label className="span-2">
            담당 부서·연락
            <input value={draft.contact_line} maxLength={200} placeholder="예: 행사지원팀 052-000-0000" onChange={(e) => set({ contact_line: e.target.value })} />
          </label>
        </div>
        <label>
          후원(한 줄에 하나)
          <textarea
            rows={2}
            value={sponsorText}
            onChange={(e) => {
              setSponsorText(e.target.value)
              setDraft({ ...draft })
            }}
          />
        </label>
        <label>
          자유 메모
          <textarea rows={2} value={draft.free_note} maxLength={1000} placeholder="예: 작년 형식 유지, 바뀌는 부분만" onChange={(e) => set({ free_note: e.target.value })} />
        </label>
        {ov.notices.length > 0 && (
          <>
            <h3>안내 줄(지시서·메일에 들어감)</h3>
            <ul className="small">
              {ov.notices.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          </>
        )}
        {error && <ErrorBox message={error} />}
        {changed && changed.length > 0 && (
          <InfoBox>
            이번 내보내기로 &lsquo;의뢰&rsquo;가 된 품목: {changed.map(nameOf).join(', ')}
          </InfoBox>
        )}
        <div className="p4b-sticky">
          <button type="button" disabled={!dirty || saving} onClick={() => void save()}>
            {saving ? '저장 중…' : '지시서 저장'}
          </button>
          <button type="button" className="secondary" disabled={saving || exporting || jobActive || items.length === 0} onClick={() => void doExport()}>
            {exporting ? '내보내는 중…' : '지시서 PDF·붙임 묶음 내보내기'}
          </button>
          {jobActive && <span className="small muted">시안 출력이 끝난 뒤 내보낼 수 있습니다.</span>}
        </div>
      </section>

      <section className="card" aria-labelledby="p4b-mail-h">
        <h2 id="p4b-mail-h">메일 본문</h2>
        <div className="row-gap wrap">
          <CopyButton label="메일 본문 복사" getText={() => ov.mail_text} disabled={dirty || !ov.mail_text} />
          {pdf && <PdfOpenLink eventId={eventId} module="banner" file={pdf.file} label="지시서 PDF" />}
          {zip && <DownloadButton url={promoFileUrl(eventId, 'banner', zip.file)} name={zip.file} label="붙임 묶음(zip)" />}
          {txt && <DownloadButton url={promoFileUrl(eventId, 'banner', txt.file)} name={txt.file} label="메일 본문(txt)" />}
        </div>
        {dirty && <p className="small warn-text">고친 내용을 저장하면 본문이 새로 바뀝니다.</p>}
        <pre className="p4b-mail" aria-label="메일 본문 미리보기">
          {ov.mail_text || '품목과 일정을 채우면 본문이 만들어집니다.'}
        </pre>
      </section>

      <PromoFindingsPanel findings={ov.findings} title="지시서 검사" headingId="p4b-order-findings-h" />
    </>
  )
}

// ---- 업체 시안 확인 --------------------------------------------------------------------------

function VendorTab({ eventId, view, setView }: { eventId: string; view: PromoView<BannerInputs>; setView: (v: PromoView<BannerInputs>) => void }) {
  const items = view.inputs.items
  const [sel, setSel] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const current = items.find((it) => it.id === sel) ?? null

  const setStatus = async (it: BannerItem, status: BannerStatus, checks?: Record<string, boolean>) => {
    setBusy(it.id)
    setError(null)
    try {
      setView(await api.setBannerItemStatus(eventId, it.id, { status, vendor_checks: checks ?? null }))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  if (items.length === 0) {
    return <InfoBox>품목이 없습니다. [품목표]에서 먼저 품목을 넣으세요.</InfoBox>
  }
  return (
    <>
      <section className="card" aria-labelledby="p4b-vendor-h">
        <h2 id="p4b-vendor-h">품목 상태</h2>
        <p className="small muted">준비 → 의뢰 → 업체 시안 받음 → 수정 요청 → 확정 → 설치 → 철거. 확정 전에는 [점검]으로 업체 시안을 원고와 나란히 봅니다.</p>
        {error && <ErrorBox message={error} />}
        <div className="table-wrap">
          <table className="list stack p4b-status-table">
            <thead>
              <tr>
                <th>품목</th>
                <th>상태</th>
                <th>업체 시안 확인</th>
                <th aria-label="점검" />
              </tr>
            </thead>
            <tbody>
              {items.map((it, i) => {
                const done = VENDOR_CHECKS.filter((c) => it.vendor_checks[c]).length
                return (
                  <tr key={it.id}>
                    <td data-label="품목">
                      {i + 1}번 {it.kind} · {sizeText(it)} · {it.qty}개
                    </td>
                    <td data-label="상태">
                      <select
                        aria-label={`${i + 1}번 품목 상태`}
                        value={it.status}
                        disabled={busy === it.id}
                        onChange={(e) => void setStatus(it, e.target.value as BannerStatus)}
                      >
                        {BANNER_STATUSES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td data-label="업체 시안 확인">
                      <Badge tone={done === VENDOR_CHECKS.length ? 'ok' : done > 0 ? 'warn' : 'plain'}>
                        {done}/{VENDOR_CHECKS.length}
                      </Badge>
                    </td>
                    <td>
                      <button type="button" className="secondary small-btn" aria-pressed={sel === it.id} onClick={() => setSel(sel === it.id ? null : it.id)}>
                        {sel === it.id ? '점검 닫기' : '점검'}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
      {current && (
        <ReviewCard
          key={current.id}
          eventId={eventId}
          item={current}
          number={items.findIndex((x) => x.id === current.id) + 1}
          busy={busy === current.id}
          onSave={(status, checks) => void setStatus(current, status, checks)}
          version={view}
        />
      )}
    </>
  )
}

function ReviewCard({
  eventId,
  item,
  number,
  busy,
  onSave,
  version,
}: {
  eventId: string
  item: BannerItem
  number: number
  busy: boolean
  onSave: (status: BannerStatus, checks: Record<string, boolean>) => void
  version: unknown
}) {
  const load = useLoad<BannerReview>(() => api.getBannerReview(eventId, item.id), [eventId, item.id, version])
  const [checks, setChecks] = useState<Record<string, boolean>>(() => ({ ...item.vendor_checks }))
  useEffect(() => setChecks({ ...item.vendor_checks }), [item.vendor_checks])
  const r = load.data
  const allChecked = useMemo(() => VENDOR_CHECKS.every((c) => checks[c]), [checks])
  const changed = VENDOR_CHECKS.some((c) => !!checks[c] !== !!item.vendor_checks[c])

  return (
    <section className="card" aria-labelledby="p4b-review-h">
      <h2 id="p4b-review-h">
        {number}번 품목 점검 — {item.kind}
      </h2>
      {load.error ? (
        <PromoLoadError error={load.error} onRetry={() => void load.reload()} what="점검" />
      ) : !r ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          <p className="small muted">업체가 보낸 시안을 옆에 띄우고, 아래 원고·사실과 하나씩 맞춰 본 뒤 네 항목을 체크하세요.</p>
          <div className="p4b-side">
            <div>
              <h3>문구 원고</h3>
              {r.manuscript.length === 0 ? (
                <p className="small muted">원고가 아직 없습니다 — [품목표]에서 이 품목 시안을 출력하면 생깁니다.</p>
              ) : (
                <ol className="p4b-manuscript small">
                  {r.manuscript.map((line, k) => (
                    <li key={k}>{line}</li>
                  ))}
                </ol>
              )}
              {r.manuscript_file && (
                <DownloadButton url={promoFileUrl(eventId, 'banner', r.manuscript_file)} name={r.manuscript_file} label="원고 txt 받기" />
              )}
            </div>
            <div>
              <h3>사실·수량·치수</h3>
              <dl className="small">
                {r.facts.map((f) => (
                  <FactRow key={f.label} label={f.label} value={f.value} />
                ))}
                <FactRow label="수량" value={`${r.qty}개`} />
                <FactRow label="치수" value={r.size} />
                <FactRow label="방향" value={r.orientation} />
              </dl>
            </div>
          </div>
          <fieldset style={{ marginTop: 'var(--space-sm)' }}>
            <legend>업체 시안 확인 4항목</legend>
            <div className="p4b-checks">
              {VENDOR_CHECKS.map((c) => (
                <label key={c} className="check">
                  <input type="checkbox" checked={!!checks[c]} onChange={(e) => setChecks({ ...checks, [c]: e.target.checked })} />
                  {c}
                  {r.required.includes(c) && !checks[c] ? <span className="small warn-text">(필수)</span> : null}
                </label>
              ))}
            </div>
          </fieldset>
          {!allChecked && <p className="small warn-text">네 항목을 다 체크하지 않고 확정하면 검사 판에 &lsquo;주의&rsquo;가 남습니다.</p>}
          <div className="row-gap wrap">
            <button type="button" className="secondary" disabled={busy || !changed} onClick={() => onSave(item.status, checks)}>
              체크 저장
            </button>
            <button type="button" disabled={busy || item.status === '확정'} onClick={() => onSave('수정 요청', checks)} className="secondary">
              수정 요청으로
            </button>
            <button type="button" disabled={busy || item.status === '확정'} onClick={() => onSave('확정', checks)}>
              확정
            </button>
          </div>
          {r.findings.length > 0 && <PromoFindingsPanel findings={r.findings} title="이 품목 점검" headingId="p4b-review-findings-h" />}
        </>
      )}
    </section>
  )
}

function FactRow({ label, value }: { label: string; value: string }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{value || <span className="muted">(비었음)</span>}</dd>
    </>
  )
}
