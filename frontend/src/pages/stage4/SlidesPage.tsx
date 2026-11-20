// 진행 슬라이드 화면(stage4-design 3-4·7-3 2 — 화면 갈래 B). AI를 쓰지 않는다(질문 25).
// 왼쪽 장 목록(끌어서 순서 + 위/아래 단추, 종류 9종별 칸), 가운데 16:9 장별 PNG,
// [출력](16:9 PDF + 발표 보기 묶음 zip + 장별 PNG)·[PDF 보기]·[발표 보기 묶음]·[이 화면에서 미리 발표].
// '미리 발표'는 앱이 렌더한 장별 PNG(slidesPageUrl)만 넘기는 보기다 — AI HTML을 띄우지 않는다(질문 33).
import { useCallback, useEffect, useState } from 'react'
import {
  api,
  errorMessage,
  latestPromoExport,
  promoFileUrl,
  SLIDE_KINDS,
  slidesPageUrl,
  type ProgramItem,
  type SlideKind,
  type SlidePage,
  type SlideSpec,
  type SlidesInputs,
  type SlidesView,
} from '../../api'
import { Badge, ErrorBox, InfoBox, newId } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import {
  DownloadButton,
  PdfOpenLink,
  PromoColumns,
  PromoFileList,
  PromoFindingCounts,
  PromoFindingsPanel,
  PromoJobLine,
  PromoLoadError,
  PromoShell,
  PromoThumb,
  usePromoJob,
  useLoad,
} from './common'
import { moveTo, startErrorText, useDragOrder, useDraft } from './commonB'

/** 종류마다 쓰는 칸(promo/slides.build_slide). 표지는 포스터 대표 시안 변환이라 칸이 없다. */
interface KindFields {
  program?: 'need' | 'optional'
  title?: string // 칸 이름(빈 칸이면 서버 기본 문구)
  body?: string
  qr?: 'need' | 'optional'
  qrLabel?: boolean
  owner?: string
  hint: string
}
const KIND_FIELDS: Record<SlideKind, KindFields> = {
  대기: { title: '위 작은 줄(비우면 주최)', body: '안내 문구(비우면 기본)', qr: 'optional', hint: '행사명·일시·장소를 띄우고 시작을 기다립니다.' },
  표지: { hint: '포스터 대표 시안을 16:9로 옮깁니다(없으면 학교 기본 표지).' },
  식순: { title: '제목(비우면 “식순”)', owner: '담당자 이름 보이기', hint: '행사 정보의 식순 전체를 표로 보입니다.' },
  '식순 강조': { program: 'need', title: '제목(비우면 “식순”)', owner: '담당자 이름 보이기', hint: '식순 표에서 한 줄을 강조합니다.' },
  발표자: { program: 'need', owner: '발표자 이름 보이기', hint: '식순 줄의 담당·소속·주제로 발표자 장을 만듭니다.' },
  QR: { title: '제목(비우면 기본)', body: '설명', qr: 'need', qrLabel: true, hint: 'QR 주소가 없으면 이 장은 빠집니다.' },
  휴식: { program: 'optional', title: '제목(비우면 식순 이름·“휴식”)', body: '설명', hint: '쉬는 시간 장입니다.' },
  자유: { title: '제목', body: '본문', hint: '제목·본문이 모두 비면 빠집니다.' },
  폐회: { title: '제목(비우면 기본)', body: '마무리 문구', hint: '행사명과 함께 마무리 장을 띄웁니다.' },
}

function newSlide(kind: SlideKind): SlideSpec {
  return { id: newId('sl'), kind, program_index: null, title: '', body: '', qr_url: null, qr_label: '', show_owner: true }
}

/** 기본 구성(펼친 장 목록)을 고칠 수 있는 장 목록으로 바꾼다. 자동 강조 장(auto-hl-*)은 '식순 강조 자동'이 다시 넣으므로 뺀다. */
function specsFromPages(pages: SlidePage[], autoHighlight: boolean, qrUrl: string | null): SlideSpec[] {
  return pages
    .filter((p) => !(autoHighlight && p.id.startsWith('auto-hl-')))
    .map((p) => ({
      ...newSlide(p.kind),
      id: p.id,
      program_index: p.program_index,
      qr_url: p.kind === 'QR' ? qrUrl : null,
    }))
}

function programLabel(program: ProgramItem[], i: number | null): string {
  if (i == null) return ''
  const p = program[i]
  if (!p) return `${i + 1}번(식순에 없음)`
  return `${i + 1}. ${p.start}${p.title ? ` ${p.title}` : ''}${p.owner ? ` — ${p.owner}` : ''}`
}

export default function SlidesPage({ eventId }: { eventId: string }) {
  const load = useLoad<SlidesView>(() => api.getSlides(eventId), [eventId])
  const job = usePromoJob(load.data?.running_job, () => void load.reload())
  const v = load.data
  const ev = useLoad(() => api.getEvent(eventId), [eventId])
  const program = ev.data?.event.program ?? []
  const { draft, setDraft, dirty, reset } = useDraft<SlidesInputs>(v?.inputs, v)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sel, setSel] = useState<string | null>(null)
  const [addKind, setAddKind] = useState<SlideKind>('자유')
  const [show, setShow] = useState<number | null>(null)

  const slides = draft?.slides ?? []
  const usingDefault = !!draft && slides.length === 0
  const setSlides = (next: SlideSpec[]) => draft && setDraft({ ...draft, slides: next })
  const patch = (id: string, p: Partial<SlideSpec>) => setSlides(slides.map((s) => (s.id === id ? { ...s, ...p } : s)))
  const drag = useDragOrder((from, to) => setSlides(moveTo(slides, from, to)), !usingDefault)

  const save = async (): Promise<boolean> => {
    if (!draft) return false
    setSaving(true)
    setError(null)
    try {
      const nv = await api.saveSlidesInputs(eventId, draft)
      load.setData(nv)
      reset(nv.inputs)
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
      job.start(await api.renderSlides(eventId))
    } catch (e) {
      setError(startErrorText(e))
    }
  }

  const customize = async () => {
    if (!draft || !v) return
    // 기본 구성의 QR 장 주소는 포스터 모집 QR이다 — 포스터가 닫혀 있으면 비워 두고 사용자가 적는다
    let qr: string | null = null
    try {
      qr = (await api.getPosterInputs(eventId)).qr_url
    } catch {
      qr = null
    }
    setDraft({ ...draft, slides: specsFromPages(v.pages, draft.auto_highlight, qr) })
  }

  const selected = slides.find((s) => s.id === sel) ?? null
  const pdf = v ? latestPromoExport(v.files, 'pdf') : null
  const zip = v ? latestPromoExport(v.files, 'zip') : null
  const stamp = v ? latestPromoExport(v.files)?.at ?? '' : ''
  const shown = v ? v.pages.filter((p) => p.png) : []
  const pageSrc = (p: SlidePage) => (p.png ? `${slidesPageUrl(eventId, p.n)}?t=${encodeURIComponent(stamp)}` : null)

  const left = draft && v && (
    <section className="card" aria-labelledby="p4b-slide-list-h">
      <h2 id="p4b-slide-list-h">장 목록</h2>
      {usingDefault ? (
        <>
          <InfoBox>
            기본 구성(대기·표지·식순·발표자·QR·폐회)을 쓰고 있습니다.{' '}
            <button type="button" className="secondary small-btn" onClick={() => void customize()}>
              기본 구성을 고쳐 쓰기
            </button>
          </InfoBox>
          <ol className="p4b-list">
            {v.pages.map((p) => (
              <li key={p.id} className="p4b-row small">
                {p.n}. <strong>{p.kind}</strong> {p.label && p.label !== p.kind ? <span className="muted">{p.label}</span> : null}
              </li>
            ))}
          </ol>
        </>
      ) : (
        <>
          <p className="small muted">끌어서 순서를 바꾸거나 ↑·↓ 단추를 쓰세요. 번호를 누르면 그 장을 고칩니다.</p>
          <ol className="p4b-list">
            {slides.map((s, i) => (
              <li key={s.id} className={`p4b-row${sel === s.id ? ' selected' : ''}${drag.rowClass(i)}`} {...drag.rowProps(i)}>
                <div className="p4b-row-head stack-text">
                  <span className="p4b-handle" aria-hidden="true">
                    ⠿
                  </span>
                  <button type="button" className="secondary small-btn" aria-pressed={sel === s.id} onClick={() => setSel(sel === s.id ? null : s.id)}>
                    {i + 1}
                  </button>
                  <span className="grow small">
                    <strong>{s.kind}</strong>{' '}
                    <span className="muted">{s.title || (s.program_index != null ? programLabel(program, s.program_index) : '')}</span>
                  </span>
                  <button type="button" className="secondary small-btn" disabled={i === 0} aria-label={`${i + 1}번 장 위로`} onClick={() => setSlides(moveTo(slides, i, i - 1))}>
                    ↑
                  </button>
                  <button type="button" className="secondary small-btn" disabled={i === slides.length - 1} aria-label={`${i + 1}번 장 아래로`} onClick={() => setSlides(moveTo(slides, i, i + 1))}>
                    ↓
                  </button>
                </div>
                {sel === s.id && (
                  <SlideEditor
                    spec={s}
                    program={program}
                    onChange={(p) => patch(s.id, p)}
                    onRemove={() => {
                      setSlides(slides.filter((x) => x.id !== s.id))
                      setSel(null)
                    }}
                  />
                )}
              </li>
            ))}
          </ol>
          <button type="button" className="secondary small-btn" style={{ marginTop: 'var(--space-xs)' }} onClick={() => setSlides([])}>
            기본 구성으로 되돌리기
          </button>
        </>
      )}
      <div className="row-gap wrap" style={{ marginTop: 'var(--space-sm)' }}>
        <label>
          새 장
          <select value={addKind} onChange={(e) => setAddKind(e.target.value as SlideKind)}>
            {SLIDE_KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="secondary"
          onClick={async () => {
            const n = newSlide(addKind)
            if (usingDefault && v) {
              let qr: string | null = null
              try {
                qr = (await api.getPosterInputs(eventId)).qr_url
              } catch {
                qr = null
              }
              setDraft({ ...draft, slides: [...specsFromPages(v.pages, draft.auto_highlight, qr), n] })
            } else setSlides([...slides, n])
            setSel(n.id)
          }}
        >
          장 더하기
        </button>
      </div>
      <label className="check" style={{ marginTop: 'var(--space-sm)' }}>
        <input type="checkbox" checked={draft.auto_highlight} onChange={(e) => setDraft({ ...draft, auto_highlight: e.target.checked })} />
        식순 줄마다 &lsquo;식순 강조&rsquo; 장 자동으로 넣기
      </label>
      <label className="check">
        <input type="checkbox" checked={draft.theme_from_poster} onChange={(e) => setDraft({ ...draft, theme_from_poster: e.target.checked })} />
        포스터 대표 시안 색을 따름(없으면 학교 기본)
      </label>
      {selected == null && !usingDefault && slides.length > 0 && <p className="small muted">번호를 누르면 그 장의 칸이 열립니다.</p>}
    </section>
  )

  return (
    <PromoShell
      eventId={eventId}
      title="진행 슬라이드"
      badges={
        v && (
          <>
            <PromoFindingCounts findings={v.findings} />
            <Badge tone="plain">{v.pages.length}장</Badge>
            <Badge tone="plain">표지: {v.cover_source === 'poster' ? '포스터 대표 시안' : '학교 기본'}</Badge>
            {v.font_label && <Badge tone="plain">글꼴: {v.font_label}</Badge>}
          </>
        )
      }
    >
      {load.error ? (
        <PromoLoadError error={load.error} onRetry={() => void load.reload()} what="진행 슬라이드" />
      ) : !v ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          {/* 바뀜 띠 [다시 출력] = 출력(PDF·발표 보기 묶음). 저장하지 않은 고침이 있으면 먼저 저장하게 막는다 */}
          <ChangeBand
            changes={v.changes}
            actions={{ reprint: () => void render() }}
            busy={job.active || saving}
            blocked={{ reprint: dirty ? '고친 것을 먼저 저장하세요' : null }}
          />
          <PromoJobLine state={job} />
          <PromoColumns
            left={left}
            right={
              <>
                <PromoFindingsPanel findings={v.findings} />
                <section className="card" aria-labelledby="p4-slides-files-h">
                  <h2 id="p4-slides-files-h">출력 파일</h2>
                  <PromoFileList eventId={eventId} module="slides" files={v.files} />
                </section>
              </>
            }
          >
            <section className="card" aria-labelledby="p4b-slide-prev-h">
              <h2 id="p4b-slide-prev-h">16:9 미리보기</h2>
              {error && <ErrorBox message={error} />}
              <div className="p4b-sticky" style={{ marginTop: 0, marginBottom: 'var(--space-sm)', position: 'static' }}>
                <button type="button" disabled={!dirty || saving} onClick={() => void save()}>
                  {saving ? '저장 중…' : '저장'}
                </button>
                <button type="button" className="secondary" disabled={!dirty || saving} onClick={() => reset()}>
                  고친 것 버리기
                </button>
                <button type="button" className="secondary" disabled={job.active || saving} onClick={() => void render()}>
                  {dirty ? '저장하고 출력' : '출력(PDF·발표 보기 묶음)'}
                </button>
              </div>
              <div className="row-gap wrap" style={{ marginBottom: 'var(--space-sm)' }}>
                {pdf && <PdfOpenLink eventId={eventId} module="slides" file={pdf.file} label="PDF 보기" />}
                {zip && <DownloadButton url={promoFileUrl(eventId, 'slides', zip.file)} name={zip.file} label="발표 보기 묶음(zip)" />}
                <button type="button" className="secondary small-btn" disabled={shown.length === 0} onClick={() => setShow(0)}>
                  이 화면에서 미리 발표
                </button>
              </div>
              {zip && (
                <p className="small muted">
                  발표 보기 묶음은 압축을 풀고 index.html을 브라우저로 엽니다. ←/→·Space로 넘기고 F로 전체 화면입니다.
                </p>
              )}
              {v.pages.length === 0 ? (
                <p className="small muted">장이 없습니다. 왼쪽에서 장을 넣으세요.</p>
              ) : (
                <div className="p4b-previews">
                  {v.pages.map((p) => (
                    <figure key={`${p.n}-${p.id}`} className="p4-preview">
                      <button
                        type="button"
                        className="p4b-page-btn"
                        disabled={!p.png}
                        aria-label={`${p.n}장 ${p.label || p.kind} 미리 발표`}
                        onClick={() => setShow(Math.max(0, shown.findIndex((x) => x.n === p.n)))}
                      >
                        <PromoThumb src={pageSrc(p)} alt={`${p.n}장 ${p.label || p.kind}`} />
                      </button>
                      <figcaption className="small">
                        {p.n}. {p.label || p.kind}
                        {p.fs_scale != null && p.fs_scale < 0.999 && <Badge tone="warn">글자 {Math.round(p.fs_scale * 100)}%</Badge>}
                      </figcaption>
                    </figure>
                  ))}
                </div>
              )}
              {v.pages.some((p) => !p.png) && <p className="small muted">그림이 없는 장은 [출력]을 누르면 생깁니다.</p>}
              {dirty && <p className="small warn-text">저장하지 않은 고침은 미리보기에 아직 없습니다.</p>}
            </section>
          </PromoColumns>
          {show != null && shown.length > 0 && (
            <SlideShow pages={shown} start={show} src={(p) => pageSrc(p) ?? ''} onClose={() => setShow(null)} />
          )}
        </>
      )}
    </PromoShell>
  )
}

function SlideEditor({ spec, program, onChange, onRemove }: { spec: SlideSpec; program: ProgramItem[]; onChange: (p: Partial<SlideSpec>) => void; onRemove: () => void }) {
  const f = KIND_FIELDS[spec.kind]
  return (
    <div style={{ marginTop: 'var(--space-xs)' }}>
      <p className="small muted">{f.hint}</p>
      <label>
        종류
        <select value={spec.kind} onChange={(e) => onChange({ kind: e.target.value as SlideKind })}>
          {SLIDE_KINDS.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
      </label>
      {f.program && (
        <label>
          식순 줄{f.program === 'need' ? '' : '(선택)'}
          <select value={spec.program_index ?? ''} onChange={(e) => onChange({ program_index: e.target.value === '' ? null : Number(e.target.value) })}>
            <option value="">{f.program === 'need' ? '— 고르세요 —' : '없음'}</option>
            {program.map((_, i) => (
              <option key={i} value={i}>
                {programLabel(program, i)}
              </option>
            ))}
            {spec.program_index != null && spec.program_index >= program.length && (
              <option value={spec.program_index}>{programLabel(program, spec.program_index)}</option>
            )}
          </select>
        </label>
      )}
      {f.program === 'need' && program.length === 0 && <p className="small warn-text">행사 정보에 식순이 없습니다 — 행사 화면에서 식순을 먼저 넣으세요.</p>}
      {f.title && (
        <label>
          {f.title}
          <input value={spec.title} maxLength={200} onChange={(e) => onChange({ title: e.target.value })} />
        </label>
      )}
      {f.body && (
        <label>
          {f.body}
          <textarea rows={3} value={spec.body} maxLength={1000} onChange={(e) => onChange({ body: e.target.value })} />
        </label>
      )}
      {f.qr && (
        <label>
          QR 주소{f.qr === 'need' ? '' : '(선택)'}
          <input type="url" value={spec.qr_url ?? ''} placeholder="https://example.com/register" onChange={(e) => onChange({ qr_url: e.target.value.trim() ? e.target.value : null })} />
        </label>
      )}
      {f.qrLabel && (
        <label>
          QR 아래 글(비우면 기본)
          <input value={spec.qr_label} maxLength={100} onChange={(e) => onChange({ qr_label: e.target.value })} />
        </label>
      )}
      {f.owner && (
        <label className="check">
          <input type="checkbox" checked={spec.show_owner} onChange={(e) => onChange({ show_owner: e.target.checked })} />
          {f.owner}
        </label>
      )}
      <button type="button" className="danger small-btn" style={{ marginTop: 'var(--space-xs)' }} onClick={onRemove}>
        이 장 빼기
      </button>
    </div>
  )
}

/** 이 화면에서 미리 발표 — 장별 PNG를 넘긴다. ←/→·Space·PageUp/Down·Home/End, Esc로 닫기. */
function SlideShow({ pages, start, src, onClose }: { pages: SlidePage[]; start: number; src: (p: SlidePage) => string; onClose: () => void }) {
  const [i, setI] = useState(Math.min(Math.max(0, start), pages.length - 1))
  const go = useCallback((n: number) => setI(Math.min(Math.max(0, n), pages.length - 1)), [pages.length])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') go(i + 1)
      else if (e.key === 'ArrowLeft' || e.key === 'PageUp') go(i - 1)
      else if (e.key === 'Home') go(0)
      else if (e.key === 'End') go(pages.length - 1)
      else if (e.key === 'Escape') onClose()
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [i, go, onClose, pages.length])
  const p = pages[i]
  return (
    <div className="p4b-show" role="dialog" aria-modal="true" aria-label="미리 발표">
      <img src={src(p)} alt={`${p.n}장 ${p.label || p.kind}`} onClick={() => go(i + 1)} />
      <div className="p4b-show-bar">
        <button type="button" className="secondary small-btn" disabled={i === 0} onClick={() => go(i - 1)}>
          ← 이전
        </button>
        <span className="small" aria-live="polite">
          {i + 1} / {pages.length}
        </span>
        <button type="button" className="secondary small-btn" disabled={i === pages.length - 1} onClick={() => go(i + 1)}>
          다음 →
        </button>
        <button type="button" className="small-btn" onClick={onClose} autoFocus>
          닫기(Esc)
        </button>
      </div>
    </div>
  )
}
