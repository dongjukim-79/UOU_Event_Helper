// 포스터 [판형] 탭(stage4-design 2-7 4·4-3·5장·7-3 2). 대표 시안을 판형별 틀로 옮겨 렌더·검사한 결과를 본다.
// - 판형마다: PNG(서버 그림)·PDF(새 창)·HTML 묶음(zip 내려받기), 틀·맞춤 걸음·글자 배율·검사 목록
// - 판형 고정: '이 판형만 AI 시안'으로 만든 시안(또는 다른 시안)을 그 판형에 고정하거나 푼다
// - 판형별 문구 덮어쓰기(질문 15): 머리말·제목·부제·행동 문구만, 원래 블록과 같은 표식을 지켜야 받는다
// - [출력]: 고른 판형 × 형식(PNG·PDF·HTML 묶음)을 한 작업으로 만든다(공급자 줄을 서지 않음)
import { useEffect, useState } from 'react'
import {
  api,
  errorMessage,
  PROMO_FORMAT_IDS,
  PROMO_FORMAT_LABELS,
  promoFileUrl,
  promoFormatLabel,
  type PromoExport,
  type PromoFormatResult,
  type PromoInputs,
  type PromoView,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { DownloadButton, PdfOpenLink, PngPreview } from './common'
import {
  FRAME_LABELS,
  formatVariants,
  issueLine,
  OVERRIDE_ROLES,
  overrideDefaults,
  overrideOk,
  resultCounts,
  resultFor,
  ROLE_LABELS,
} from './posterLogic'

type Output = 'png' | 'pdf' | 'html'
const OUTPUTS: ReadonlyArray<readonly [Output, string]> = [
  ['png', 'PNG'],
  ['pdf', 'PDF'],
  ['html', 'HTML 묶음(zip)'],
]

export interface PosterFormatsProps {
  eventId: string
  view: PromoView<PromoInputs>
  wide: boolean
  running: boolean
  busy: boolean
  /** 이 화면에서 알게 된 판형 고정(서버 응답에 고정 표가 없어 [고정]·판형 AI 시안 뒤 값을 기억한다). undefined = 모름 */
  pins: Record<string, string | null>
  onPin: (fid: string, vid: string | null) => Promise<void>
  onFormatAi: (fid: string) => void
  onRender: (formats: string[], outputs: Output[]) => void
  setView: (v: PromoView<PromoInputs>) => void
}

function latest(files: PromoExport[], format: PromoExport['format'], fid: string): PromoExport | null {
  let best: PromoExport | null = null
  for (const f of files) if (f.format === format && f.format_id === fid && (!best || f.at > best.at)) best = f
  return best
}

export default function PosterFormats(p: PosterFormatsProps) {
  const { view: v, eventId } = p
  const saved = v.inputs.formats.filter((f) => (PROMO_FORMAT_IDS as readonly string[]).includes(f))
  const [pickedFormats, setPickedFormats] = useState<string[]>(saved)
  const [outputs, setOutputs] = useState<Output[]>(['png', 'pdf'])
  const [defaults, setDefaults] = useState<Record<string, string> | null>(null)
  const [defaultsErr, setDefaultsErr] = useState<string | null>(null)
  // 저장한 입력의 판형이 바뀌면 출력 고르기도 따라간다
  const savedKey = saved.join(',')
  useEffect(() => setPickedFormats(saved), [savedKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // 덮어쓰기 칸의 기본 글자: 대표 시안 원문에서 블록 글자(사실은 표식)를 뽑는다 — 글자로만 읽는다
  useEffect(() => {
    if (!v.current_sha256) {
      setDefaults(null)
      return
    }
    let off = false
    api
      .getPosterCurrent(eventId)
      .then((r) => !off && setDefaults(overrideDefaults(r.html)))
      .catch((e) => !off && setDefaultsErr(errorMessage(e)))
    return () => {
      off = true
    }
  }, [eventId, v.current_sha256])

  if (!v.chosen_variant) {
    return <InfoBox>대표 시안을 먼저 고르세요. 판형은 대표 시안을 틀로 옮겨 만듭니다.</InfoBox>
  }
  const shown = PROMO_FORMAT_IDS.filter((f) => saved.includes(f) || v.formats.some((r) => r.format_id === f))
  const togglePick = (fid: string, on: boolean) =>
    setPickedFormats(on ? PROMO_FORMAT_IDS.filter((f) => f === fid || pickedFormats.includes(f)) : pickedFormats.filter((f) => f !== fid))
  const toggleOut = (o: Output, on: boolean) => setOutputs(on ? OUTPUTS.map(([k]) => k).filter((k) => k === o || outputs.includes(k)) : outputs.filter((k) => k !== o))

  return (
    <div className="p4p-formats-tab">
      <section className="card" aria-labelledby="p4p-render-h">
        <h2 id="p4p-render-h">출력</h2>
        <div className="p4p-formats">
          {PROMO_FORMAT_IDS.map((fid) => (
            <label key={fid} className="check">
              <input type="checkbox" checked={pickedFormats.includes(fid)} disabled={p.running} onChange={(e) => togglePick(fid, e.target.checked)} />
              {PROMO_FORMAT_LABELS[fid]}
            </label>
          ))}
        </div>
        <div className="row-gap wrap" role="group" aria-label="출력 형식">
          {OUTPUTS.map(([k, label]) => (
            <label key={k} className="check">
              <input type="checkbox" checked={outputs.includes(k)} disabled={p.running} onChange={(e) => toggleOut(k, e.target.checked)} />
              {label}
            </label>
          ))}
        </div>
        <button
          type="button"
          id="p4p-render"
          disabled={p.running || p.busy || pickedFormats.length === 0 || outputs.length === 0}
          onClick={() => p.onRender(pickedFormats, outputs)}
        >
          출력({pickedFormats.length}판형 × {outputs.length}형식)
        </button>
        <p className="small muted">판형마다 틀로 옮긴 뒤 글자가 넘치면 8%씩 줄여 다시 잽니다(맞춤 고리). 시안을 다시 만들지 않으므로 AI를 부르지 않습니다.</p>
      </section>

      {shown.length === 0 && <InfoBox>출력 판형이 없습니다. 왼쪽 [출력 판형]에서 고르고 저장하세요.</InfoBox>}
      {shown.map((fid) => (
        <FormatCard key={fid} fid={fid} {...p} defaults={defaults} defaultsErr={defaultsErr} result={resultFor(v.formats, fid)} />
      ))}
    </div>
  )
}

function FormatCard({
  fid,
  eventId,
  view: v,
  wide,
  running,
  busy,
  pins,
  onPin,
  onFormatAi,
  setView,
  defaults,
  defaultsErr,
  result,
}: PosterFormatsProps & { fid: string; defaults: Record<string, string> | null; defaultsErr: string | null; result: PromoFormatResult | null }) {
  const png = latest(v.files, 'png', fid)
  const pdf = latest(v.files, 'pdf', fid)
  const zip = latest(v.files, 'zip', fid)
  const own = formatVariants(v.variants, fid)
  // 서버의 판형 고정 표(format_variants)가 기준이다. pins는 방금 이 화면에서 바꾼 값(응답 전 반영)
  const known = fid in pins ? pins[fid] : (v.format_variants?.[fid] ?? null)
  // 그 판형의 지금 원고(고정 시안 또는 대표 현재본 + 그 판형 문구 덮어쓰기)에서 나온 PNG여야 지금 판이다 — 바뀜 띠의
  // '내보낸 파일 오래됨(판형)'과 같은 값(서버 PromoView.format_sources = app/changes/promo.format_source_sha). 고정을
  // 바꾸면 pins는 서버 응답(load.setData) 뒤에 적히므로 이 표도 이미 새 고정 기준이다
  const sourceSha = v.format_sources[fid] ?? null
  const fresh = !!png && !!sourceSha && png.from_sha256 === sourceSha
  const counts = result ? resultCounts(result) : null
  const [pinErr, setPinErr] = useState<string | null>(null)
  const [pinBusy, setPinBusy] = useState(false)
  const hid = `p4p-f-${fid}-h`

  const pin = async (vid: string | null) => {
    setPinBusy(true)
    setPinErr(null)
    try {
      await onPin(fid, vid)
    } catch (e) {
      setPinErr(errorMessage(e))
    } finally {
      setPinBusy(false)
    }
  }
  const pinOptions = own

  return (
    <section className="card p4p-fcard" aria-labelledby={hid}>
      <div className="p4p-fhead">
        <h2 id={hid}>{promoFormatLabel(fid)}</h2>
        {result && <Badge tone="plain">{FRAME_LABELS[result.frame] ?? result.frame}</Badge>}
        {counts && counts.errors > 0 && <Badge tone="danger">오류 {counts.errors}</Badge>}
        {counts && counts.cautions > 0 && <Badge tone="warn">주의 {counts.cautions}</Badge>}
        {counts && counts.errors === 0 && counts.cautions === 0 && <Badge tone="ok">검사 이상 없음</Badge>}
        {known && <Badge tone="info">판형 시안 고정</Badge>}
      </div>
      <div className="p4p-fbody">
        <div className="p4p-fpreview">
          {png ? (
            <PngPreview src={promoFileUrl(eventId, 'poster', png.file, true)} alt={`${promoFormatLabel(fid)} 미리보기`} caption={!fresh ? <Badge tone="warn">이전 출력 — 다시 출력하세요</Badge> : undefined} />
          ) : (
            <div className="p4-thumb missing">아직 PNG가 없습니다</div>
          )}
          <div className="row-gap wrap">
            {pdf && <PdfOpenLink eventId={eventId} module="poster" file={pdf.file} />}
            {zip && <DownloadButton url={promoFileUrl(eventId, 'poster', zip.file)} name={zip.file} label="HTML 묶음 받기" />}
          </div>
        </div>
        <div className="p4p-finfo">
          {result ? (
            <>
              <p className="small">
                맞춤 {result.fit_steps}걸음 · 글자 배율 {Math.round(result.fs_scale * 100)}%
                {result.floor_hits > 0 && <> · 바닥에 닿은 글자 {result.floor_hits}</>}
                {result.png_dpi ? <> · PNG {Math.round(result.png_dpi)}dpi</> : null}
              </p>
              {result.issues.length === 0 ? (
                <p className="small muted">걸린 것이 없습니다.</p>
              ) : (
                <ul className="s3-findings p4p-issues">
                  {result.issues.map((i, n) => {
                    const l = issueLine(i)
                    return (
                      <li key={`${i.check}-${n}`} className={l.level === '오류' ? 'err' : l.level === '정보' ? 'info' : undefined}>
                        <span className="small">
                          <Badge tone={l.level === '오류' ? 'danger' : l.level === '정보' ? 'plain' : 'warn'}>{l.level}</Badge> <strong>{l.kind}</strong>
                        </span>
                        <p className="small">{l.text}</p>
                      </li>
                    )
                  })}
                </ul>
              )}
            </>
          ) : (
            <p className="small muted">아직 이 판형을 출력하지 않았습니다.</p>
          )}

          {/* ---- 판형 고정 ---- */}
          <div className="p4p-pin">
            <p className="small">
              쓰는 시안: <strong>{known ? `판형 시안 ${known}` : '대표 시안을 틀로 옮김'}</strong>
            </p>
            <div className="row-gap wrap">
              {pinOptions.length > 0 && (
                <select aria-label={`${promoFormatLabel(fid)} 판형 시안`} value={known ?? ''} disabled={pinBusy || running} onChange={(e) => void pin(e.target.value || null)}>
                  <option value="">대표 시안을 틀로 옮김(고정 없음)</option>
                  {pinOptions.map((x) => (
                    <option key={x.id} value={x.id}>
                      판형 시안 {x.id} {x.summary['오류'] ? `(오류 ${x.summary['오류']})` : ''}
                    </option>
                  ))}
                </select>
              )}
              {known && (
                <button type="button" className="secondary small-btn" disabled={pinBusy || running} onClick={() => void pin(null)}>
                  고정 풀기
                </button>
              )}
              <button type="button" className="secondary small-btn" disabled={running || busy} onClick={() => onFormatAi(fid)}>
                이 판형만 AI 시안
              </button>
            </div>
            {own.length === 0 && <p className="small muted">틀로 옮긴 결과가 어색하면 이 판형 비율로 AI 시안을 하나 만들어 고정할 수 있습니다.</p>}
            {pinErr && <p className="small error-text">{pinErr}</p>}
          </div>

          <OverrideEditor fid={fid} eventId={eventId} wide={wide} running={running} defaults={defaults} defaultsErr={defaultsErr} setView={setView} pinned={!!known} />
        </div>
      </div>
    </section>
  )
}

// ---- 판형별 문구 덮어쓰기 ----------------------------------------------------------------------

function OverrideEditor({
  fid,
  eventId,
  wide,
  running,
  defaults,
  defaultsErr,
  setView,
  pinned,
}: {
  fid: string
  eventId: string
  wide: boolean
  running: boolean
  defaults: Record<string, string> | null
  defaultsErr: string | null
  setView: (v: PromoView<PromoInputs>) => void
  pinned: boolean
}) {
  const [open, setOpen] = useState(false)
  const [texts, setTexts] = useState<Record<string, string>>({})
  // 이 화면에서 저장한 덮어쓰기(서버 응답에 덮어쓰기 표가 없어 화면이 기억한다)
  const [applied, setApplied] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const keys = defaults ? Object.keys(defaults).filter((k) => (OVERRIDE_ROLES as readonly string[]).includes(k.split('#')[0])) : []

  const save = async (key: string, text: string) => {
    const [role, idx] = key.split('#')
    setSaving(true)
    setErr(null)
    setMsg(null)
    try {
      const nv = await api.savePosterOverrides(eventId, fid, { roles: [{ role, index: Number(idx), text }] })
      setView(nv)
      setApplied((a) => {
        const n = { ...a }
        if (text.trim()) n[key] = text
        else delete n[key]
        return n
      })
      setMsg(text.trim() ? '덮어쓰기를 저장했습니다. 다음 출력부터 이 판형에 씁니다.' : '덮어쓰기를 지웠습니다.')
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  if (!wide) return null
  return (
    <div className="p4p-override">
      {!open ? (
        <button type="button" className="secondary small-btn" disabled={running} onClick={() => setOpen(true)}>
          이 판형 문구 덮어쓰기
        </button>
      ) : (
        <fieldset>
          <legend>이 판형만 다른 문구</legend>
          <p className="small muted">덮어쓰기가 있는 판형은 늘 판형 틀로 다시 짓습니다{pinned ? '(고정한 판형 시안의 꾸밈도 빠집니다)' : ''}. 시안 고유의 꾸밈(class 모양) 일부가 빠질 수 있습니다.</p>
          {defaultsErr && <p className="small error-text">{defaultsErr}</p>}
          {!defaults && !defaultsErr && <p className="small muted">대표 시안 문구를 읽는 중…</p>}
          {defaults && keys.length === 0 && <p className="small muted">덮어쓸 수 있는 블록(머리말·제목·부제·행동 문구)이 없습니다.</p>}
          {keys.map((key) => {
            const orig = defaults?.[key] ?? ''
            const val = texts[key] ?? applied[key] ?? orig
            const ok = overrideOk(orig, val)
            const [role, idx] = key.split('#')
            return (
              <div key={key} className="p4p-ov-row">
                <label>
                  {ROLE_LABELS[role] ?? role}
                  {Number(idx) > 0 ? ` ${Number(idx) + 1}` : ''} {applied[key] !== undefined && <Badge tone="info">덮어씀</Badge>}
                  <textarea rows={2} maxLength={300} value={val} disabled={saving || running} onChange={(e) => setTexts({ ...texts, [key]: e.target.value })} />
                </label>
                {!ok && <p className="small error-text">{'{{…}}'} 표식은 원래 블록과 같게 두세요({orig.match(/\{\{[^{}]+\}\}/g)?.join(' ') || '표식 없음'}). 꺾쇠(&lt; &gt;)는 쓸 수 없습니다.</p>}
                <div className="row-gap wrap">
                  <button type="button" className="small-btn" disabled={!ok || saving || running || val === orig || !val.trim()} onClick={() => void save(key, val)}>
                    저장
                  </button>
                  <button
                    type="button"
                    className="secondary small-btn"
                    disabled={saving || running}
                    onClick={() => {
                      setTexts({ ...texts, [key]: orig })
                      void save(key, '')
                    }}
                  >
                    원래대로
                  </button>
                </div>
              </div>
            )
          })}
          <p className="small muted">줄바꿈은 그대로 줄바꿈이 됩니다. 이 화면을 다시 열면 저장한 덮어쓰기는 '덮어씀' 표시 없이 보입니다(출력에는 쓰입니다).</p>
          {msg && <p className="small muted">{msg}</p>}
          {err && <p className="small error-text">{err}</p>}
          <button type="button" className="secondary small-btn" onClick={() => setOpen(false)}>
            닫기
          </button>
        </fieldset>
      )}
    </div>
  )
}
