// 포스터 화면 왼쪽 입력(stage4-design 3-1·7-3 2). 행사 사실(행사명·일시·장소·주최·대상)은 행사 기본정보에서 읽으므로
// 여기서는 받지 않는다. AI로 보내는 글은 '행사 성격 한 줄'·머리 문구·부제·콘셉트뿐이다(2-6) —
// 행사 성격 한 줄은 사용자가 확인해야 보낸다(brief_confirmed), 날짜·장소·행사명이 섞이면 서버가 422로 멈춘다.
import { useEffect, useState } from 'react'
import {
  api,
  errorMessage,
  PROMO_FORMAT_IDS,
  PROMO_FORMAT_LABELS,
  type EventSummary,
  type PromoInputs,
  type PromoSignature,
  type PromoView,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { DEFAULT_CONCEPTS, conceptNames, mergeImported, type LeakField } from './posterLogic'

export interface PosterInputsProps {
  eventId: string
  view: PromoView<PromoInputs>
  draft: PromoInputs
  setDraft: (d: PromoInputs) => void
  dirty: boolean
  saving: boolean
  saveError: string | null
  savedMsg: string | null
  onSave: () => void
  /** 422 promo_fact_leak으로 짚힌 칸 → 걸린 종류 */
  leak: Partial<Record<LeakField, string[]>>
  /** 작업이 도는 동안 막는다 */
  locked: boolean
  /** 이전 행사 가져오기 응답(화면 새 값) */
  onImported: (view: PromoView<PromoInputs>, note: string) => void
}

const SECTION_LABEL: Record<string, string> = { '개편 후': '개편 후', '개편 전': '개편 전', 기본: '기본 로고' }
const MATCH_LABEL: Record<string, string> = { exact: '부서 이름과 일치', user: '직접 고름', fallback: '기본 로고(대신)' }

export function signatureName(s: PromoSignature | null | undefined): string {
  if (!s) return '자동(주관 부서로 고름)'
  const base = s.file.split('/').pop() ?? s.file
  return base.replace(/\.svg$/i, '')
}

function LeakNote({ kinds }: { kinds?: string[] }) {
  if (!kinds || kinds.length === 0) return null
  return (
    <span className="small error-text" role="alert">
      행사 사실({kinds.join('·')})이 들어 있습니다. 사실은 앱이 끼우니 이 칸에서 지우세요.
    </span>
  )
}

export default function PosterInputs(props: PosterInputsProps) {
  const { eventId, view, draft: d, setDraft, dirty, saving, onSave, leak, locked } = props
  const [suggestion, setSuggestion] = useState<string | null>(null)
  const [suggestErr, setSuggestErr] = useState<string | null>(null)
  const dis = saving || locked

  // 행사 성격 한 줄이 비어 있으면 제안값을 한 번 받아 둔다(확인 전에는 보내지 않는다)
  useEffect(() => {
    if (d.brief.trim() || suggestion !== null) return
    let off = false
    api
      .posterBriefSuggestion(eventId)
      .then((r) => !off && setSuggestion(r.brief))
      .catch((e) => !off && setSuggestErr(errorMessage(e)))
    return () => {
      off = true
    }
    // 처음 한 번만
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eventId])

  const set = <K extends keyof PromoInputs>(k: K, v: PromoInputs[K]) => setDraft({ ...d, [k]: v })
  const toggleFormat = (fid: string, on: boolean) =>
    set('formats', on ? [...d.formats.filter((x) => x !== fid), fid].sort((a, b) => PROMO_FORMAT_IDS.indexOf(a as never) - PROMO_FORMAT_IDS.indexOf(b as never)) : d.formats.filter((x) => x !== fid))
  const names = conceptNames(d.concept, d.variants)

  return (
    <>
      <section className="card p4p-inputs" aria-labelledby="p4p-in-h">
        <h2 id="p4p-in-h">입력</h2>
        <p className="small muted">행사명·일시·장소·주최·대상은 행사 기본정보에서 앱이 끼웁니다. 아래 칸에는 쓰지 마세요.</p>

        {/* ---- 행사 성격 한 줄 ---- */}
        <fieldset className="p4p-brief">
          <legend>행사 성격 한 줄</legend>
          <p className="small muted">AI로 보내는 유일한 행사 설명입니다. 날짜·시각·장소·행사명·연락처는 앱이 표식 자리에 끼우므로 넣지 마세요.</p>
          <textarea
            id="p4p-brief"
            rows={2}
            maxLength={200}
            value={d.brief}
            disabled={dis}
            aria-invalid={!!leak.brief}
            className={leak.brief ? 'p4p-bad' : undefined}
            onChange={(e) => setDraft({ ...d, brief: e.target.value, brief_confirmed: false })}
          />
          <LeakNote kinds={leak.brief} />
          {!d.brief.trim() && suggestion && (
            <div className="p4p-suggest">
              <span className="small">
                <Badge tone="info">제안</Badge> {suggestion}
              </span>
              <button type="button" className="secondary small-btn" disabled={dis} onClick={() => setDraft({ ...d, brief: suggestion, brief_confirmed: false })}>
                이 문장 쓰기
              </button>
            </div>
          )}
          {!d.brief.trim() && suggestion === '' && <p className="small muted">제안할 문장이 없습니다. 직접 한 줄로 적어 주세요.</p>}
          {suggestErr && <p className="small error-text">{suggestErr}</p>}
          <label className="check">
            <input
              id="p4p-brief-ok"
              type="checkbox"
              checked={d.brief_confirmed}
              disabled={dis || !d.brief.trim()}
              onChange={(e) => set('brief_confirmed', e.target.checked)}
            />
            이 한 줄을 AI에 보내도 됩니다(사실·이름이 없음을 확인함)
          </label>
        </fieldset>

        {/* ---- 문구 초안 ---- */}
        <label>
          머리 문구(비우면 AI가 씀)
          <input
            id="p4p-headline"
            maxLength={80}
            value={d.headline}
            disabled={dis}
            aria-invalid={!!leak.headline}
            className={leak.headline ? 'p4p-bad' : undefined}
            onChange={(e) => set('headline', e.target.value)}
          />
        </label>
        <LeakNote kinds={leak.headline} />
        <label>
          부제(선택)
          <input
            id="p4p-subtitle"
            maxLength={120}
            value={d.subtitle}
            disabled={dis}
            aria-invalid={!!leak.subtitle}
            className={leak.subtitle ? 'p4p-bad' : undefined}
            onChange={(e) => set('subtitle', e.target.value)}
          />
        </label>
        <LeakNote kinds={leak.subtitle} />

        {/* ---- 신청·문의·QR (앱이 끼우는 값 — AI로 보내지 않음) ---- */}
        <label>
          신청 방법·기한
          <input id="p4p-apply" maxLength={120} value={d.apply_text} disabled={dis} onChange={(e) => set('apply_text', e.target.value)} />
        </label>
        <label>
          문의처
          <input id="p4p-contact" maxLength={120} placeholder="부서 052-000-0000" value={d.contact} disabled={dis} onChange={(e) => set('contact', e.target.value)} />
        </label>
        <label>
          모집 QR 주소(선택)
          <input
            id="p4p-qr"
            type="url"
            inputMode="url"
            maxLength={500}
            placeholder="https://"
            value={d.qr_url ?? ''}
            disabled={dis}
            onChange={(e) => set('qr_url', e.target.value)}
          />
        </label>
        <p className="small muted">신청·문의·QR은 앱이 표식 자리에 끼웁니다(AI로 보내지 않음).</p>

        <label className="check">
          <input type="checkbox" checked={d.show_program} disabled={dis} onChange={(e) => set('show_program', e.target.checked)} />
          식순 넣기
        </label>
        {d.show_program && (
          <label className="check">
            <input type="checkbox" checked={d.show_program_owner} disabled={dis} onChange={(e) => set('show_program_owner', e.target.checked)} />
            식순에 발표자 이름도
          </label>
        )}
      </section>

      <SignaturePicker draft={d} view={view} disabled={dis} onPick={(s) => set('signature', s)} />

      <section className="card" aria-labelledby="p4p-concept-h">
        <h2 id="p4p-concept-h">시안 수·콘셉트</h2>
        <label>
          시안 수
          <select id="p4p-count" value={d.variants} disabled={dis} onChange={(e) => set('variants', Number(e.target.value))}>
            {[1, 2, 3, 4].map((n) => (
              <option key={n} value={n}>
                {n}개
              </option>
            ))}
          </select>
        </label>
        <p className="small muted">한 번에 하나씩 차례로 만듭니다. 시안 하나에 1~2분쯤 걸립니다.</p>
        <label>
          콘셉트 지시(선택)
          <textarea
            id="p4p-concept"
            rows={2}
            maxLength={300}
            value={d.concept}
            disabled={dis}
            aria-invalid={!!leak.concept}
            className={leak.concept ? 'p4p-bad' : undefined}
            onChange={(e) => set('concept', e.target.value)}
          />
        </label>
        <LeakNote kinds={leak.concept} />
        <div className="row-gap wrap p4p-chips" role="group" aria-label="콘셉트 예시">
          {DEFAULT_CONCEPTS.map(([name, text]) => (
            <button key={name} type="button" className="secondary small-btn" disabled={dis} aria-pressed={d.concept === text} onClick={() => set('concept', d.concept === text ? '' : text)}>
              {name}
            </button>
          ))}
        </div>
        <p className="small muted">만들 순서: {names.join(' → ')}</p>
      </section>

      <section className="card" aria-labelledby="p4p-fmt-h">
        <h2 id="p4p-fmt-h">출력 판형</h2>
        <div className="p4p-formats">
          {PROMO_FORMAT_IDS.map((fid) => (
            <label key={fid} className="check">
              <input type="checkbox" checked={d.formats.includes(fid)} disabled={dis} onChange={(e) => toggleFormat(fid, e.target.checked)} />
              {PROMO_FORMAT_LABELS[fid]}
            </label>
          ))}
        </div>
        <p className="small muted">시안은 A4 세로로 만들고, 고른 대표 시안을 판형마다 틀로 옮깁니다.</p>
      </section>

      <div className="p4p-save">
        <button type="button" id="p4p-save" disabled={!dirty || dis} onClick={onSave}>
          {saving ? '저장하는 중…' : '입력 저장'}
        </button>
        {dirty && !saving && <span className="small warn-text">저장하지 않은 입력이 있습니다.</span>}
        {props.savedMsg && !dirty && <span className="small muted">{props.savedMsg}</span>}
        {props.saveError && <span className="small error-text">{props.saveError}</span>}
      </div>

      <ImportBox eventId={eventId} draft={d} disabled={dis} onDone={(v, inputs, note) => {
        setDraft(inputs)
        props.onImported(v, note)
      }} />
    </>
  )
}

// ---- 시그니처 -----------------------------------------------------------------------------

function SignaturePicker({ draft, view, disabled, onPick }: { draft: PromoInputs; view: PromoView<PromoInputs>; disabled: boolean; onPick: (s: PromoSignature | null) => void }) {
  const [q, setQ] = useState('')
  const [found, setFound] = useState<PromoSignature[] | null>(null)
  const [warn, setWarn] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const cur = draft.signature

  const search = async () => {
    setBusy(true)
    setErr(null)
    try {
      const r = await api.promoSignatures(q.trim())
      const list = [...(r.exact ? [r.exact] : []), ...r.candidates.filter((c) => c.file !== r.exact?.file)]
      setFound(list)
      setWarn(r.warning)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  const options = found ?? view.signature_candidates
  return (
    <section className="card" aria-labelledby="p4p-sig-h">
      <h2 id="p4p-sig-h">시그니처(로고)</h2>
      <p className="small">
        지금: <strong>{signatureName(cur)}</strong>{' '}
        {cur && <Badge tone={cur.matched === 'fallback' ? 'warn' : 'plain'}>{MATCH_LABEL[cur.matched] ?? cur.matched}</Badge>}{' '}
        {cur && <span className="muted">{SECTION_LABEL[cur.section] ?? cur.section}</span>}
      </p>
      {cur?.matched === 'fallback' && <p className="small warn-text">부서 시그니처를 찾지 못해 기본 로고를 씁니다. 아래에서 찾아 고르세요.</p>}
      <div className="row-gap wrap">
        <input aria-label="시그니처 찾기" placeholder="부서 이름" value={q} maxLength={60} disabled={disabled} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && q.trim() && void search()} />
        <button type="button" className="secondary small-btn" disabled={disabled || busy || !q.trim()} onClick={() => void search()}>
          찾기
        </button>
        {cur && (
          <button type="button" className="secondary small-btn" disabled={disabled} onClick={() => onPick(null)}>
            자동으로
          </button>
        )}
      </div>
      {warn && <p className="small warn-text">{warn}</p>}
      {err && <p className="small error-text">{err}</p>}
      {options.length > 0 && (
        <ul className="p4p-sigs">
          {options.slice(0, 12).map((s) => (
            <li key={s.file}>
              <span className="small name">{signatureName(s)}</span> <span className="small muted">{SECTION_LABEL[s.section] ?? s.section}</span>
              <button type="button" className="secondary small-btn" disabled={disabled || cur?.file === s.file} onClick={() => onPick({ ...s, matched: s.matched === 'exact' ? 'exact' : 'user' })}>
                {cur?.file === s.file ? '고름' : '고르기'}
              </button>
            </li>
          ))}
        </ul>
      )}
      {found && found.length === 0 && <p className="small muted">찾은 시그니처가 없습니다.</p>}
    </section>
  )
}

// ---- 이전 행사에서 가져오기(질문 30) ---------------------------------------------------------

function ImportBox({
  eventId,
  draft,
  disabled,
  onDone,
}: {
  eventId: string
  draft: PromoInputs
  disabled: boolean
  onDone: (v: PromoView<PromoInputs>, inputs: PromoInputs, note: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [events, setEvents] = useState<EventSummary[] | null>(null)
  const [from, setFrom] = useState('')
  const [withVariant, setWithVariant] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    if (!open || events) return
    api
      .listEvents()
      .then((r) => setEvents(r.events.filter((e) => e.id !== eventId)))
      .catch((e) => setErr(errorMessage(e)))
  }, [open, events, eventId])

  const run = async () => {
    setBusy(true)
    setErr(null)
    try {
      const r = await api.importPoster(eventId, { from_event_id: from, with_variant: withVariant })
      const note = r.variant_id
        ? '입력과 대표 시안을 가져왔습니다. 시안은 [시안] 탭에 새로 들어갔습니다. 입력을 확인하고 저장하세요.'
        : '입력을 가져왔습니다. 행사 성격 한 줄을 다시 확인하고 저장하세요.'
      onDone(r.view, mergeImported(draft, r.inputs), note)
      setOpen(false)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="p4p-imp-h">
      <h2 id="p4p-imp-h">이전 행사에서 가져오기</h2>
      {!open ? (
        <button type="button" className="secondary" disabled={disabled} onClick={() => setOpen(true)}>
          행사 고르기
        </button>
      ) : (
        <>
          {err && <ErrorBox message={err} />}
          {events === null && !err && <p className="small muted">행사 목록을 읽는 중…</p>}
          {events && events.length === 0 && <InfoBox>가져올 다른 행사가 없습니다.</InfoBox>}
          {events && events.length > 0 && (
            <>
              <label>
                가져올 행사
                <select id="p4p-import-from" value={from} disabled={busy || disabled} onChange={(e) => setFrom(e.target.value)}>
                  <option value="">고르세요</option>
                  {events.map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.starts_at.slice(0, 10)} {e.title}
                    </option>
                  ))}
                </select>
              </label>
              <label className="check">
                <input type="checkbox" checked={withVariant} disabled={busy || disabled} onChange={(e) => setWithVariant(e.target.checked)} />
                그 행사 대표 시안도 시안으로 가져오기(AI를 부르지 않음)
              </label>
              <p className="small muted">입력은 화면에만 채우고 저장하지 않습니다. 날짜·장소 같은 사실은 이 행사 값으로 끼웁니다.</p>
            </>
          )}
          <div className="row-gap wrap">
            <button type="button" id="p4p-import-run" disabled={busy || disabled || !from} onClick={() => void run()}>
              {busy ? '가져오는 중…' : '가져오기'}
            </button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setOpen(false)}>
              닫기
            </button>
          </div>
        </>
      )}
    </section>
  )
}
