// 안내 표시판 화면(stage4-design 3-3·7-3 2 — 화면 갈래 B). AI를 쓰지 않는다.
// 왼쪽 장 목록(종류·주제어·장소·화살표·판형·부수·행사명/시각 넣기), 가운데 장별 PNG, [출력](판형별 묶음 PDF + 장별 PNG).
// 미리보기는 서버가 그린 PNG(<img>)와 PDF(새 창)뿐이다(질문 33).
import { useState } from 'react'
import {
  api,
  ARROWS,
  errorMessage,
  latestPromoExport,
  PROMO_FORMAT_LABELS,
  promoFileUrl,
  SIGN_FORMAT_IDS,
  SIGN_KINDS,
  type Arrow,
  type PromoView,
  type SignageInputs,
  type SignFormatId,
  type SignItem,
  type SignKind,
} from '../../api'
import { Badge, ErrorBox, InfoBox, newId } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import {
  PdfOpenLink,
  PngPreview,
  PromoColumns,
  PromoFileList,
  PromoFindingCounts,
  PromoFindingsPanel,
  PromoJobLine,
  PromoLoadError,
  PromoShell,
  usePromoJob,
  useLoad,
} from './common'
import { intIn, moveTo, startErrorText, useDraft } from './commonB'

/** 한 번에 내는 묶음 쪽 수 상한(promo/signage.MAX_PAGES). */
const MAX_PAGES = 300
const ARROW_NAMES: Record<Arrow, string> = {
  '': '없음',
  '←': '왼쪽',
  '↑': '위(앞)',
  '→': '오른쪽',
  '↓': '아래',
  '↖': '왼쪽 위',
  '↗': '오른쪽 위',
  '↙': '왼쪽 아래',
  '↘': '오른쪽 아래',
}
/** 종류를 고르면 주제어가 비었을 때 넣는 말(입구·화살표·자유는 비워 두면 행사명 등 서버 기본). */
const KIND_MAIN: Partial<Record<SignKind, string>> = {
  등록: '등록',
  주차: '주차',
  대기실: '대기실',
  화장실: '화장실',
  '출입 제한': '관계자 외 출입 금지',
}

function newSign(): SignItem {
  return { id: newId('sg'), kind: '화살표', main: '', sub: '', arrow: '→', format_id: 'a4_l', copies: 1, show_title: true, show_time: false }
}

export default function SignagePage({ eventId }: { eventId: string }) {
  const load = useLoad<PromoView<SignageInputs>>(() => api.getSignage(eventId), [eventId])
  const job = usePromoJob(load.data?.running_job, () => void load.reload())
  const v = load.data
  const { draft, setDraft, dirty, reset } = useDraft<SignageInputs>(v?.inputs, v)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sel, setSel] = useState<string | null>(null)

  const items = draft?.items ?? []
  const pages = items.reduce((s, it) => s + it.copies, 0)
  const setItems = (next: SignItem[]) => draft && setDraft({ ...draft, items: next })
  const patch = (id: string, p: Partial<SignItem>) => setItems(items.map((it) => (it.id === id ? { ...it, ...p } : it)))

  const save = async (): Promise<boolean> => {
    if (!draft) return false
    setSaving(true)
    setError(null)
    try {
      const saved = await api.saveSignageInputs(eventId, draft)
      reset(saved)
      const nv = await load.reload()
      if (nv) reset(nv.inputs)
      return true
    } catch (e) {
      setError(errorMessage(e))
      return false
    } finally {
      setSaving(false)
    }
  }

  const render = async () => {
    if (dirty && !(await save())) return
    setError(null)
    try {
      job.start(await api.renderSignage(eventId, { outputs: ['pdf', 'png'] }))
    } catch (e) {
      setError(startErrorText(e))
    }
  }

  const starter = async () => {
    if (!draft) return
    setError(null)
    try {
      const list = await api.signageStarter(eventId)
      // 제안 id(s1·s2…)가 기존 장과 겹치지 않게 새 id를 준다
      setDraft({ ...draft, items: [...items, ...list.map((it) => ({ ...it, id: newId('sg') }))] })
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  const selected = items.find((it) => it.id === sel) ?? null

  const left = draft && (
    <section className="card" aria-labelledby="p4b-sign-list-h">
      <h2 id="p4b-sign-list-h">장 목록</h2>
      {items.length === 0 && (
        <InfoBox>
          아직 표시판이 없습니다.{' '}
          <button type="button" className="secondary small-btn" onClick={() => void starter()}>
            처음 제안 목록 불러오기
          </button>
        </InfoBox>
      )}
      <ol className="p4b-list">
        {items.map((it, i) => (
          <li key={it.id} className={`p4b-row${sel === it.id ? ' selected' : ''}`}>
            <div className="p4b-row-head stack-text">
              <button type="button" className="secondary small-btn" aria-pressed={sel === it.id} onClick={() => setSel(sel === it.id ? null : it.id)}>
                {i + 1}
              </button>
              <span className="grow small">
                {it.arrow && <strong>{it.arrow} </strong>}
                {it.main || <span className="muted">({it.kind})</span>}
                {it.sub && <span className="muted"> ({it.sub})</span>}
                <br />
                <span className="muted">
                  {PROMO_FORMAT_LABELS[it.format_id]} · {it.copies}부
                </span>
              </span>
              <button type="button" className="secondary small-btn" disabled={i === 0} aria-label={`${i + 1}번 장 위로`} onClick={() => setItems(moveTo(items, i, i - 1))}>
                ↑
              </button>
              <button type="button" className="secondary small-btn" disabled={i === items.length - 1} aria-label={`${i + 1}번 장 아래로`} onClick={() => setItems(moveTo(items, i, i + 1))}>
                ↓
              </button>
            </div>
            {sel === it.id && <SignEditor item={it} onChange={(p) => patch(it.id, p)} onRemove={() => { setItems(items.filter((x) => x.id !== it.id)); setSel(null) }} />}
          </li>
        ))}
      </ol>
      <div className="row-gap wrap" style={{ marginTop: 'var(--space-sm)' }}>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            const n = newSign()
            setItems([...items, n])
            setSel(n.id)
          }}
        >
          장 더하기
        </button>
        {items.length > 0 && (
          <button type="button" className="secondary" onClick={() => void starter()}>
            제안 목록 더하기
          </button>
        )}
      </div>
      <label className="check" style={{ marginTop: 'var(--space-sm)' }}>
        <input type="checkbox" checked={draft.theme_from_poster} onChange={(e) => setDraft({ ...draft, theme_from_poster: e.target.checked })} />
        포스터 대표 시안 색을 따름(없으면 학교 기본)
      </label>
      <p className={`small ${pages > MAX_PAGES ? 'error-text' : 'muted'}`}>
        모두 {pages}쪽(부수 포함) — 한 번에 {MAX_PAGES}쪽까지 냅니다.
      </p>
      {selected == null && items.length > 0 && <p className="small muted">번호를 누르면 그 장을 고칩니다.</p>}
    </section>
  )

  return (
    <PromoShell
      eventId={eventId}
      title="안내 표시판"
      badges={
        v && (
          <>
            <PromoFindingCounts findings={v.findings} />
            <Badge tone="plain">{v.inputs.items.length}장</Badge>
          </>
        )
      }
    >
      {load.error ? (
        <PromoLoadError error={load.error} onRetry={() => void load.reload()} what="안내 표시판" />
      ) : !v ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          {/* 바뀜 띠 [다시 출력] = 출력(PDF·PNG). 띠에서는 저장하지 않은 고침을 몰래 저장하지 않는다 — 먼저 저장하게 막는다 */}
          <ChangeBand
            changes={v.changes}
            actions={{ reprint: () => void render() }}
            busy={job.active || saving}
            blocked={{
              reprint: dirty
                ? '고친 것을 먼저 저장하세요'
                : items.length === 0
                  ? '표시판 장이 없습니다'
                  : pages > MAX_PAGES
                    ? `쪽수가 ${MAX_PAGES}쪽을 넘습니다`
                    : null,
            }}
          />
          <PromoJobLine state={job} />
          <PromoColumns
            left={left}
            right={
              <>
                <PromoFindingsPanel findings={v.findings} />
                <section className="card" aria-labelledby="p4-signage-files-h">
                  <h2 id="p4-signage-files-h">출력 파일</h2>
                  <PromoFileList eventId={eventId} module="signage" files={v.files} />
                </section>
              </>
            }
          >
            <section className="card" aria-labelledby="p4b-sign-prev-h">
              <h2 id="p4b-sign-prev-h">장별 미리보기</h2>
              {error && <ErrorBox message={error} />}
              <div className="p4b-sticky" style={{ marginTop: 0, marginBottom: 'var(--space-sm)', position: 'static' }}>
                <button type="button" disabled={!dirty || saving} onClick={() => void save()}>
                  {saving ? '저장 중…' : '저장'}
                </button>
                <button type="button" className="secondary" disabled={!dirty || saving} onClick={() => reset()}>
                  고친 것 버리기
                </button>
                <button type="button" className="secondary" disabled={job.active || saving || items.length === 0 || pages > MAX_PAGES} onClick={() => void render()}>
                  {dirty ? '저장하고 출력(PDF·PNG)' : '출력(PDF·PNG)'}
                </button>
              </div>
              <BundleLinks eventId={eventId} view={v} />
              {v.inputs.items.length === 0 ? (
                <p className="small muted">장을 넣고 저장한 뒤 [출력]을 누르면 장마다 그림이 생깁니다.</p>
              ) : (
                <div className="p4b-previews">
                  {v.inputs.items.map((it, i) => {
                    const png = latestPromoExport(v.files, 'png', `${it.format_id}@${it.id}`)
                    return (
                      <PngPreview
                        key={it.id}
                        src={png ? `${promoFileUrl(eventId, 'signage', png.file, true)}&t=${encodeURIComponent(png.at)}` : null}
                        alt={`${i + 1}번 표시판 ${it.main || it.kind}`}
                        caption={
                          <span>
                            {i + 1}. {it.main || it.kind} · {PROMO_FORMAT_LABELS[it.format_id]} · {it.copies}부
                          </span>
                        }
                      />
                    )
                  })}
                </div>
              )}
              {dirty && <p className="small warn-text">저장하지 않은 고침은 미리보기에 아직 없습니다.</p>}
            </section>
          </PromoColumns>
        </>
      )}
    </PromoShell>
  )
}

/** 판형별 묶음 PDF(부수만큼 쪽을 늘린 인쇄용) — 판형마다 가장 최근 것. */
function BundleLinks({ eventId, view }: { eventId: string; view: PromoView<SignageInputs> }) {
  const pdfs = SIGN_FORMAT_IDS.map((fid) => latestPromoExport(view.files, 'pdf', fid)).filter((x) => x != null)
  if (pdfs.length === 0) return null
  return (
    <div className="row-gap wrap" style={{ marginBottom: 'var(--space-sm)' }}>
      <span className="small">묶음 PDF:</span>
      {pdfs.map((f) => (
        <PdfOpenLink key={f.file} eventId={eventId} module="signage" file={f.file} label={`${PROMO_FORMAT_LABELS[(f.format_id ?? 'a4_l') as SignFormatId] ?? f.format_id} 묶음`} />
      ))}
    </div>
  )
}

function SignEditor({ item, onChange, onRemove }: { item: SignItem; onChange: (p: Partial<SignItem>) => void; onRemove: () => void }) {
  return (
    <div style={{ marginTop: 'var(--space-xs)' }}>
      <div className="p4b-fields">
        <label>
          종류
          <select
            value={item.kind}
            onChange={(e) => {
              const kind = e.target.value as SignKind
              onChange({ kind, ...(item.main.trim() === '' && KIND_MAIN[kind] ? { main: KIND_MAIN[kind] } : {}) })
            }}
          >
            {SIGN_KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label>
          판형
          <select value={item.format_id} onChange={(e) => onChange({ format_id: e.target.value as SignFormatId })}>
            {SIGN_FORMAT_IDS.map((f) => (
              <option key={f} value={f}>
                {PROMO_FORMAT_LABELS[f]}
              </option>
            ))}
          </select>
        </label>
        <label className="span-2">
          주제어(크게)
          <input value={item.main} maxLength={40} placeholder="예: 등록, 세미나실" onChange={(e) => onChange({ main: e.target.value })} />
        </label>
        <label className="span-2">
          장소(작게, 괄호로)
          <input value={item.sub} maxLength={60} placeholder="예: 2층 대회의실" onChange={(e) => onChange({ sub: e.target.value })} />
        </label>
        <label>
          부수
          <input type="number" min={1} max={50} value={item.copies} onChange={(e) => onChange({ copies: intIn(e.target.value, item.copies, 1, 50) })} />
        </label>
      </div>
      <fieldset>
        <legend>화살표</legend>
        <div className="p4b-arrows" role="group" aria-label="화살표">
          {ARROWS.map((a) => (
            <button key={a || 'none'} type="button" aria-pressed={item.arrow === a} aria-label={ARROW_NAMES[a]} title={ARROW_NAMES[a]} onClick={() => onChange({ arrow: a })}>
              {a || '없음'}
            </button>
          ))}
        </div>
      </fieldset>
      <div className="p4b-checks">
        <label className="check">
          <input type="checkbox" checked={item.show_title} onChange={(e) => onChange({ show_title: e.target.checked })} />
          행사명 넣기
        </label>
        <label className="check">
          <input type="checkbox" checked={item.show_time} onChange={(e) => onChange({ show_time: e.target.checked })} />
          시각 넣기(식순이 바뀌면 다시 출력)
        </label>
      </div>
      <button type="button" className="danger small-btn" onClick={onRemove}>
        이 장 빼기
      </button>
    </div>
  )
}
