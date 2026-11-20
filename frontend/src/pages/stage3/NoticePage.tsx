// 안내 문안 화면 /events/:id/notice (stage3-design 7-3 7, 3-5) — 화면 갈래 B.
// ① 대상군·안내 사실 입력(2단계 문서 입력 PUT …/docs/notice/inputs) ② 문안 만들기·고치기(2단계 문서 API, module 'notice' —
//    학외 공급자면 mask-check 확인 판 MaskConfirm 재사용) ③ 대상군별 [문안 복사]·[번호 복사]·[주소 복사]·[받는 사람별 CSV]
// ④ 골라 보내기(명단 화면이 router state로 넘긴 id, 또는 여기서 고름 + 거르개) ⑤ 내보내기 기록. 야간 표시.
// 연락처는 복사할 때만 서버에서 받아 바로 클립보드로 넣는다 — 화면에 늘어놓지 않고, 주소(URL)·저장소에 남기지 않는다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  ATTENDEE_CATEGORIES,
  downloadFile,
  errorMessage,
  isMaskCheckError,
  maskViewFromError,
  noticeFileUrl,
  type AttendeeCategory,
  type AudienceStatus,
  type DocView,
  type Finding,
  type JobView,
  type MaskCheckView,
  type NoticeAudience,
  type NoticeChannel,
  type NoticeExportRequest,
  type NoticeExportResult,
  type NoticeInputs,
  type NoticeText,
  type RecipientsFilter,
  type RecipientsQuery,
  type RecipientsView,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import MarkdownView from '../../components/MarkdownView'
import { useJob } from '../../hooks/useJob'
import MaskConfirm from '../doc/MaskConfirm'
import {
  CautionBox,
  CopyButton,
  FindingCounts,
  FindingsPanel,
  formatCounts,
  formatStamp,
  JobLine,
  LoadError,
  Stage3Columns,
  Stage3Page,
  useLoad,
} from './common'
import { formatLinks, joinEmails, joinPhones, parseLinks, parseTags, type PhoneSeparator } from './screenLogicB'
import './screensB.css'

const MODULE = 'notice'
const CHANNELS: NoticeChannel[] = ['문자', '메일']
const FILTER_LABELS: Record<RecipientsFilter, string> = {
  seat_changed_since: '좌석 확정 뒤 좌석이 바뀐 사람',
  onsite_added: '현장 추가자',
  not_sent: '안내를 아직 안 보낸 사람(내보낸 기록 기준)',
}

/** 백엔드 contracts._default_audiences와 같은 기본 대상군(입력이 아직 없을 때). */
function defaultAudiences(): NoticeAudience[] {
  const a = (key: string, label: string, categories: AttendeeCategory[]): NoticeAudience => ({
    key, label, categories, tags: [], channels: ['문자', '메일'], include_seat: false, include_parking: false,
  })
  return [a('general', '일반 참석자', ['참석자']), a('vip', '내빈·발표자', ['내빈', '발표자']), a('staff', '스태프', ['스태프']), a('tagged', '표지 대상군(예: 오찬)', [])]
}

function normalizeInputs(raw: Record<string, unknown> | null | undefined): NoticeInputs {
  const r = (raw ?? {}) as Partial<NoticeInputs>
  return {
    audiences: Array.isArray(r.audiences) && r.audiences.length ? r.audiences : defaultAudiences(),
    arrive_by: r.arrive_by ?? null,
    address: r.address ?? '',
    links: Array.isArray(r.links) ? r.links : [],
    parking_note: r.parking_note ?? '',
    requests: Array.isArray(r.requests) ? r.requests : [],
  }
}

export default function NoticePage() {
  const { id = '' } = useParams()
  return <NoticeScreen key={id} eventId={id} />
}

function NoticeScreen({ eventId }: { eventId: string }) {
  const notice = useLoad(() => api.getNotice(eventId), [eventId])
  const doc = useLoad(() => api.getDoc(eventId, MODULE), [eventId])
  const v = notice.data
  const location = useLocation()
  const routed = (location.state as { attendeeIds?: unknown } | null)?.attendeeIds
  const routedIds = Array.isArray(routed) ? routed.filter((x): x is string => typeof x === 'string') : []

  const refreshAll = async () => {
    await Promise.all([notice.reload(), doc.reload()])
  }

  const allFindings: Finding[] = [...(v?.findings ?? []), ...(doc.data?.findings ?? [])]

  return (
    <Stage3Page
      eventId={eventId}
      title="참석자 안내 메일·문자"
      badges={
        v && (
          <>
            {!v.has_document && <Badge tone="plain">문안 없음</Badge>}
            {doc.data?.user_edited && <Badge tone="info">직접 고침</Badge>}
            {(doc.data?.changes.items.length ?? 0) > 0 && <Badge tone="warn">바뀜</Badge>}
            <FindingCounts findings={allFindings} />
          </>
        )
      }
    >
      {notice.error != null && <LoadError error={notice.error} onRetry={() => void notice.reload()} what="참석자 안내" />}
      {v?.night && (
        <CautionBox>
          <strong>야간 발송 주의:</strong> 지금은 21시~08시입니다. 문자·메일은 낮 시간에 보내는 것이 좋습니다.
        </CautionBox>
      )}
      {notice.error == null && (
        <Stage3Columns right={<FindingsPanel findings={allFindings} headingId="nt-f-h" />}>
          {doc.error != null && <LoadError error={doc.error} onRetry={() => void doc.reload()} what="안내 문안" />}
          {doc.data && (
            <>
              <InputsCard eventId={eventId} doc={doc.data} onSaved={(d) => {
                doc.setData(d)
                void notice.reload()
              }} />
              <DraftCard eventId={eventId} doc={doc.data} onDoc={(d) => doc.setData(d)} onRefresh={refreshAll} />
            </>
          )}
          {v && (
            <>
              <SendCard eventId={eventId} audiences={v.audiences} hasDocument={v.has_document} onExported={() => void notice.reload()} />
              <PickCard eventId={eventId} audiences={v.audiences} routedIds={routedIds} onExported={() => void notice.reload()} />
              <section className="card" aria-labelledby="nt-log-h">
                <h2 id="nt-log-h">내보낸 기록</h2>
                {v.exports.length === 0 ? (
                  <p className="small muted">아직 받는 사람별 CSV를 내보낸 적이 없습니다.</p>
                ) : (
                  <ul className="plain-list small">
                    {[...v.exports].reverse().map((e) => (
                      <li key={`${e.at}-${e.file}`} className="b-strip">
                        <span>
                          {formatStamp(e.at)} · {e.channel} · {e.selected ? '골라 보냄' : (v.audiences.find((a) => a.key === e.audience)?.label ?? e.audience ?? '전체')}
                          {e.filter && ` · ${FILTER_LABELS[e.filter as RecipientsFilter] ?? e.filter}`} · {e.count}명
                        </span>
                        {e.change && <span className="small warn-text">{e.change.text}</span>}
                        {e.file && (
                          <button type="button" className="secondary small-btn" onClick={() => void downloadFile(noticeFileUrl(eventId, e.file), e.file).catch(() => undefined)}>
                            CSV 받기
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </>
          )}
        </Stage3Columns>
      )}
    </Stage3Page>
  )
}

// ---- ① 대상군·안내 사실 ----------------------------------------------------------------------

function InputsCard({ eventId, doc, onSaved }: { eventId: string; doc: DocView; onSaved: (d: DocView) => void }) {
  const base = useMemo(() => normalizeInputs(doc.inputs), [doc.inputs])
  const [draft, setDraft] = useState<NoticeInputs>(base)
  const [tagText, setTagText] = useState<Record<string, string>>({})
  const [linksText, setLinksText] = useState('')
  const [requestsText, setRequestsText] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    setDraft(base)
    setTagText(Object.fromEntries(base.audiences.map((a) => [a.key, a.tags.join(', ')])))
    setLinksText(formatLinks(base.links))
    setRequestsText(base.requests.join('\n'))
  }, [base])

  const built: NoticeInputs = {
    ...draft,
    audiences: draft.audiences.map((a) => ({ ...a, tags: parseTags(tagText[a.key] ?? a.tags.join(', ')) })),
    links: parseLinks(linksText),
    requests: requestsText.split('\n').map((s) => s.trim()).filter(Boolean),
  }
  const dirty = JSON.stringify(built) !== JSON.stringify(base)

  const setAud = (key: string, patch: Partial<NoticeAudience>) =>
    setDraft((d) => ({ ...d, audiences: d.audiences.map((a) => (a.key === key ? { ...a, ...patch } : a)) }))
  const toggle = <T,>(list: T[], v: T, on: boolean): T[] => (on ? (list.includes(v) ? list : [...list, v]) : list.filter((x) => x !== v))

  const save = async () => {
    setBusy(true)
    setMsg(null)
    setErr(null)
    try {
      if (built.audiences.some((a) => !a.label.trim())) throw new Error('대상군 이름을 적으세요.')
      if (built.audiences.some((a) => a.channels.length === 0)) throw new Error('대상군마다 문자·메일 중 하나는 고르세요.')
      const d = await api.saveNoticeInputs(eventId, built)
      onSaved(d)
      setMsg('저장했습니다. 대상군이나 사실을 바꿨으면 문안을 다시 만드세요.')
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <details className="card" open={!doc.markdown.trim()}>
      <summary>
        <strong>대상군과 안내 사실</strong> <span className="small muted">({draft.audiences.length}개 대상군)</span>
      </summary>
      <p className="small muted">
        대상군은 명단의 구분·표지로 고릅니다. AI에는 행사 사실과 대상군 이름만 갑니다(명단 값은 가지 않음). 받는 분 이름·좌석은 내보낼 때 코드가 채웁니다.
      </p>
      {draft.audiences.map((a, i) => (
        <fieldset key={a.key}>
          <legend>대상군 {i + 1}</legend>
          <div className="grid-2">
            <label>
              이름
              <input value={a.label} maxLength={40} onChange={(e) => setAud(a.key, { label: e.target.value })} />
            </label>
            <label>
              표지(쉼표로, 하나라도 맞으면 포함)
              <input value={tagText[a.key] ?? ''} onChange={(e) => setTagText((t) => ({ ...t, [a.key]: e.target.value }))} placeholder="예: 오찬" />
            </label>
          </div>
          <div className="b-check-grid">
            {ATTENDEE_CATEGORIES.map((c) => (
              <label key={c} className="check">
                <input type="checkbox" checked={a.categories.includes(c)} onChange={(e) => setAud(a.key, { categories: toggle(a.categories, c, e.target.checked) })} />
                {c}
              </label>
            ))}
          </div>
          <div className="b-check-grid">
            {CHANNELS.map((c) => (
              <label key={c} className="check">
                <input type="checkbox" checked={a.channels.includes(c)} onChange={(e) => setAud(a.key, { channels: toggle(a.channels, c, e.target.checked) })} />
                {c}
              </label>
            ))}
            <label className="check">
              <input type="checkbox" checked={a.include_seat} onChange={(e) => setAud(a.key, { include_seat: e.target.checked })} />
              좌석 넣기
            </label>
            <label className="check">
              <input type="checkbox" checked={a.include_parking} onChange={(e) => setAud(a.key, { include_parking: e.target.checked })} />
              주차 안내 넣기
            </label>
            <button
              type="button"
              className="secondary small-btn"
              disabled={draft.audiences.length <= 1}
              onClick={() => setDraft((d) => ({ ...d, audiences: d.audiences.filter((x) => x.key !== a.key) }))}
            >
              대상군 빼기
            </button>
          </div>
        </fieldset>
      ))}
      <button
        type="button"
        className="secondary small-btn"
        disabled={draft.audiences.length >= 10}
        onClick={() =>
          setDraft((d) => ({
            ...d,
            audiences: [
              ...d.audiences,
              { key: `a${Date.now().toString(36)}`, label: '새 대상군', categories: [], tags: [], channels: ['문자'], include_seat: false, include_parking: false },
            ],
          }))
        }
      >
        대상군 더하기
      </button>
      <hr className="b-rule" />
      <div className="grid-2">
        <label>
          도착 시각(선택)
          <input type="time" value={draft.arrive_by ?? ''} onChange={(e) => setDraft({ ...draft, arrive_by: e.target.value || null })} />
        </label>
        <label>
          주소(선택)
          <input value={draft.address} maxLength={200} onChange={(e) => setDraft({ ...draft, address: e.target.value })} />
        </label>
      </div>
      <label>
        주차 안내 문구(선택)
        <input value={draft.parking_note} maxLength={300} onChange={(e) => setDraft({ ...draft, parking_note: e.target.value })} placeholder="예: 주차 공간이 협소하니 대중교통을 이용해 주십시오" />
      </label>
      <label>
        링크(한 줄에 '이름 | 주소')
        <textarea rows={3} value={linksText} onChange={(e) => setLinksText(e.target.value)} placeholder="배치도 | https://example.com/seat" />
      </label>
      <label>
        부탁 사항 요점(한 줄에 하나, AI가 문장으로 다듬음)
        <textarea rows={3} value={requestsText} onChange={(e) => setRequestsText(e.target.value)} placeholder="예: 10분 전 도착" />
      </label>
      <div className="b-save-line">
        <button type="button" disabled={busy || !dirty} onClick={() => void save()}>
          {busy ? '저장 중…' : '입력 저장'}
        </button>
        {dirty && <span className="small warn-text">저장하지 않은 입력</span>}
        {msg && !dirty && <span className="small muted">{msg}</span>}
        {err && <span className="small error-text">{err}</span>}
      </div>
    </details>
  )
}

// ---- ② 문안 만들기·고치기 ----------------------------------------------------------------------

function DraftCard({ eventId, doc, onDoc, onRefresh }: { eventId: string; doc: DocView; onDoc: (d: DocView) => void; onRefresh: () => Promise<void> }) {
  const [tab, setTab] = useState<'preview' | 'edit'>('preview')
  const [draft, setDraft] = useState(doc.markdown)
  const [draftSha, setDraftSha] = useState(doc.sha256)
  const [replaceCurrent, setReplaceCurrent] = useState(false)
  const [mask, setMask] = useState<MaskCheckView | null>(null)
  const [lastMask, setLastMask] = useState<MaskCheckView | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)
  const dirty = draft !== doc.markdown
  // 고치기 시작한 원고(base). 고치지 않았으면 새로 받은 원고로 바꾸고, 고치는 중이면 그대로 둔다(저장 때 409로 알 수 있다)
  const baseRef = useRef(doc.markdown)
  useEffect(() => {
    const oldBase = baseRef.current
    baseRef.current = doc.markdown
    if (draft === oldBase) {
      setDraft(doc.markdown)
      setDraftSha(doc.sha256)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.sha256])

  useEffect(() => {
    if (doc.running_job && !jobId) {
      setJobInitial(doc.running_job)
      setJobId(doc.running_job.id)
    }
  }, [doc.running_job, jobId])

  const { job, active, cancel, cancelling, error: pollError } = useJob(jobId, jobInitial, {
    onFinish: () => {
      void api.getDoc(eventId, MODULE).then((d) => {
        onDoc(d)
        setDraft(d.markdown)
        setDraftSha(d.sha256)
      })
      void onRefresh()
    },
  })

  const generate = async (confirmed: boolean) => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      if (!confirmed) {
        const mc = await api.maskCheck(eventId, MODULE, {})
        setLastMask(mc)
        if (mc.external) {
          setMask(mc)
          return
        }
      }
      try {
        const j = await api.generateDoc(eventId, MODULE, { replace_current: replaceCurrent, names_confirmed: confirmed })
        setJobInitial(j)
        setJobId(j.id)
      } catch (e) {
        if (isMaskCheckError(e)) {
          const mc = await maskViewFromError(e, lastMask, () => api.maskCheck(eventId, MODULE, {}))
          setLastMask(mc)
          setMask(mc)
          return
        }
        throw e
      }
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job') setErr('문안 작업이 이미 진행 중입니다. 끝난 뒤 다시 누르세요.')
      else setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const save = async () => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      const d = await api.saveDoc(eventId, MODULE, { markdown: draft, base_sha256: draftSha })
      onDoc(d)
      setDraft(d.markdown)
      setDraftSha(d.sha256)
      setMsg('문안을 저장했습니다.')
      void onRefresh()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(true)
      else setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const hasDoc = doc.markdown.trim() !== ''
  return (
    <section className="card" aria-labelledby="nt-d-h">
      <div className="b-head-row">
        <h2 id="nt-d-h">안내 문안</h2>
        {hasDoc && (
          <div className="b-tabs" role="tablist" aria-label="문안 보기">
            <button type="button" role="tab" aria-selected={tab === 'preview'} className={tab === 'preview' ? 'b-tab on' : 'b-tab'} onClick={() => setTab('preview')}>
              미리보기
            </button>
            <button type="button" role="tab" aria-selected={tab === 'edit'} className={tab === 'edit' ? 'b-tab on' : 'b-tab'} onClick={() => setTab('edit')}>
              고치기
            </button>
          </div>
        )}
      </div>
      {doc.missing_requires.length > 0 && <InfoBox>먼저 기본정보에 넣어야 할 것: {doc.missing_requires.join(', ')}</InfoBox>}
      {hasDoc && <ChangeBand changes={doc.changes} busy={busy || active} actions={{ regenerate: () => void generate(false) }} />}
      {mask ? (
        <MaskConfirm
          eventId={eventId}
          view={mask}
          what="안내 문안 생성"
          onCancel={() => setMask(null)}
          onProceed={() => {
            setMask(null)
            void generate(true)
          }}
        />
      ) : (
        <div className="row-gap wrap">
          <button type="button" disabled={busy || active} onClick={() => void generate(false)}>
            {hasDoc ? '문안 다시 만들기' : '문안 만들기'}
          </button>
          {hasDoc && doc.user_edited && (
            <label className="check">
              <input type="checkbox" checked={replaceCurrent} onChange={(e) => setReplaceCurrent(e.target.checked)} />
              직접 고친 문안도 새 문안으로 바꾸기
            </label>
          )}
        </div>
      )}
      <JobLine job={job} error={pollError ?? err} onCancel={() => void cancel()} cancelling={cancelling} />
      {doc.has_newer_generation && <p className="small warn-text">직접 고친 문안이 있어 새로 만든 문안은 이력에 따로 남았습니다(문서 화면 이력).</p>}
      {conflict && (
        <p className="small error-text">
          다른 곳에서 문안이 먼저 바뀌었습니다.{' '}
          <button
            type="button"
            className="secondary small-btn"
            onClick={() => {
              setConflict(false)
              void api.getDoc(eventId, MODULE).then((d) => {
                onDoc(d)
                setDraft(d.markdown)
                setDraftSha(d.sha256)
              })
            }}
          >
            지금 문안 다시 불러오기(고친 내용 버림)
          </button>
        </p>
      )}
      {hasDoc &&
        (tab === 'preview' ? (
          <MarkdownView markdown={doc.markdown} findings={doc.findings} />
        ) : (
          <>
            <label>
              <span className="sr-only">문안</span>
              <textarea className="b-editor" value={draft} onChange={(e) => setDraft(e.target.value)} spellCheck={false} />
            </label>
            <div className="b-save-line">
              <button type="button" disabled={busy || !dirty} onClick={() => void save()}>
                문안 저장
              </button>
              {dirty && (
                <button type="button" className="secondary" disabled={busy} onClick={() => setDraft(doc.markdown)}>
                  되돌리기
                </button>
              )}
              <span className="small muted">〔받는분〕·〔좌석〕 같은 칸은 지우지 마세요 — 내보낼 때 사람마다 채웁니다.</span>
            </div>
          </>
        ))}
      {!hasDoc && <p className="small muted">대상군을 확인하고 [문안 만들기]를 누르세요. 대상군마다 문자·메일 문안이 생깁니다.</p>}
      {msg && <p className="small muted">{msg}</p>}
    </section>
  )
}

// ---- ③ 대상군별 보내기 ----------------------------------------------------------------------

function textForCopy(t: NoticeText): string {
  // 서버 공통 문안에 '제목:' 줄이 이미 있으면 그대로(두 번 붙이지 않는다)
  if (t.channel !== '메일' || !t.subject || /^\s*제목\s*[:：]/.test(t.text)) return t.text
  return `제목: ${t.subject}\n\n${t.text}`
}

function smsKind(bytes: number | null): string {
  if (bytes == null) return ''
  return bytes <= 90 ? `${bytes}바이트 · 단문` : `${bytes}바이트 · 장문`
}

function useExport(eventId: string, onExported: () => void) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<NoticeExportResult | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const run = async (req: NoticeExportRequest) => {
    setBusy(true)
    setErr(null)
    setResult(null)
    try {
      const r = await api.exportNotice(eventId, req)
      setResult(r)
      await downloadFile(noticeFileUrl(eventId, r.file), r.file)
      onExported()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return { busy, result, err, run }
}

function ExportResult({ result, err }: { result: NoticeExportResult | null; err: string | null }) {
  if (err) return <p className="small error-text">{err}</p>
  if (!result) return null
  const ex = formatCounts(result.excluded)
  return (
    <div className="small" role="status">
      <p>
        <Badge tone="ok">CSV</Badge> {result.file} — {result.count}명{ex && ` (뺀 사람: ${ex})`}
      </p>
      {result.findings.length > 0 && (
        <ul className="s3-findings">
          {result.findings.map((f, i) => (
            <li key={i} className={f.level === '오류' ? 'err' : undefined}>
              <p className="small">
                <strong>{f.kind}</strong> {f.message}
              </p>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function SendCard({ eventId, audiences, hasDocument, onExported }: { eventId: string; audiences: AudienceStatus[]; hasDocument: boolean; onExported: () => void }) {
  const [sep, setSep] = useState<PhoneSeparator>('newline')
  const exp = useExport(eventId, onExported)
  const recipients = (key: string) => api.noticeRecipients(eventId, { audience: key })

  return (
    <section className="card" aria-labelledby="nt-s-h">
      <div className="b-head-row">
        <h2 id="nt-s-h">대상군별 보내기</h2>
        <label className="b-inline-field">
          <span className="small">번호 구분</span>
          <select value={sep} onChange={(e) => setSep(e.target.value as PhoneSeparator)}>
            <option value="newline">줄바꿈</option>
            <option value="comma">쉼표</option>
          </select>
        </label>
      </div>
      <p className="small muted">
        발송은 직접 합니다. 받는 분 이름·좌석 칸이 없는 문안은 [문안 복사]로 단체 발송하고, 칸이 있으면 [받는 사람별 CSV]로 메일 병합·문자 대량 발송을
        하세요. 메일 주소는 받는 사람끼리 보이지 않게 숨은 참조(BCC)에 붙이세요.
      </p>
      {!hasDocument && <InfoBox>문안이 아직 없습니다. 위에서 문안을 만들면 복사할 수 있습니다. 번호·주소 복사는 지금도 됩니다.</InfoBox>}
      {audiences.map((a) => (
        <div key={a.key} className="b-aud">
          <h3>{a.label}</h3>
          <div className="b-strip small">
            <Badge tone={a.recipients ? 'info' : 'plain'}>받는 사람 {a.recipients}명</Badge>
            {formatCounts(a.excluded) && <span className="muted">뺀 사람: {formatCounts(a.excluded)}</span>}
            {a.consent_unknown > 0 && <Badge tone="warn">연락 동의 확인 안 됨 {a.consent_unknown}명</Badge>}
            {a.seat_missing > 0 && <Badge tone="danger">좌석 없음 {a.seat_missing}명</Badge>}
          </div>
          {a.texts.map((t) => (
            <div key={t.channel}>
              <p className="small b-gap-top">
                <strong>{t.channel}</strong> {t.channel === '문자' && smsKind(t.bytes)} {t.personalized && <Badge tone="info">받는 사람별 칸</Badge>}
              </p>
              <pre className="b-text">{textForCopy(t)}</pre>
            </div>
          ))}
          <div className="row-gap wrap">
            {a.texts.map((t) => (
              <CopyButton key={t.channel} label={`${t.channel} 문안 복사`} getText={() => textForCopy(t)} />
            ))}
            {a.channels.includes('문자') && (
              <CopyButton
                label="번호 복사"
                disabled={a.recipients === 0}
                getText={async () => joinPhones((await recipients(a.key)).phones, sep)}
              />
            )}
            {a.channels.includes('메일') && (
              <CopyButton label="주소 복사" disabled={a.recipients === 0} getText={async () => joinEmails((await recipients(a.key)).emails)} />
            )}
            {a.texts.map((t) => (
              <button
                key={`csv-${t.channel}`}
                type="button"
                className="secondary small-btn"
                disabled={exp.busy || a.recipients === 0}
                onClick={() => void exp.run({ query: { audience: a.key }, channel: t.channel })}
              >
                {t.channel} 받는 사람별 CSV
              </button>
            ))}
          </div>
        </div>
      ))}
      <ExportResult result={exp.result} err={exp.err} />
    </section>
  )
}

// ---- ④ 골라 보내기 ------------------------------------------------------------------------

function PickCard({ eventId, audiences, routedIds, onExported }: { eventId: string; audiences: AudienceStatus[]; routedIds: string[]; onExported: () => void }) {
  const [open, setOpen] = useState(routedIds.length > 0)
  const [picked, setPicked] = useState<Set<string>>(new Set(routedIds))
  const [filter, setFilter] = useState<RecipientsFilter | ''>('')
  const [audience, setAudience] = useState('')
  const [textAudience, setTextAudience] = useState(audiences[0]?.key ?? '')
  const [customLine, setCustomLine] = useState('')
  const [useCustom, setUseCustom] = useState(false)
  const [channel, setChannel] = useState<NoticeChannel>('문자')
  const [preview, setPreview] = useState<RecipientsView | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const roster = useLoad(() => (open ? api.getRoster(eventId) : Promise.resolve(null)), [eventId, open])
  const [search, setSearch] = useState('')
  const exp = useExport(eventId, onExported)

  const query: RecipientsQuery = {
    attendee_ids: [...picked],
    filter: filter || null,
    audience: picked.size === 0 && audience ? audience : null,
  }
  const usable = picked.size > 0 || !!filter || !!audience

  useEffect(() => setPreview(null), [picked, filter, audience])

  const count = async () => {
    setErr(null)
    try {
      setPreview(await api.noticeRecipients(eventId, query))
    } catch (e) {
      setErr(errorMessage(e))
    }
  }

  const list = (roster.data?.attendees ?? []).filter((a) => !search.trim() || `${a.name} ${a.affiliation} ${a.category}`.includes(search.trim()))

  return (
    <details className="card" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>
        <strong>골라 보내기</strong> <span className="small muted">(사람을 고르거나 거르개로 — 좌석이 바뀐 사람, 현장 추가자 등)</span>
      </summary>
      {routedIds.length > 0 && <p className="small">명단 화면에서 고른 {routedIds.length}명을 가져왔습니다.</p>}
      <div className="grid-2">
        <label>
          거르개
          <select value={filter} onChange={(e) => setFilter(e.target.value as RecipientsFilter | '')}>
            <option value="">없음</option>
            {(Object.keys(FILTER_LABELS) as RecipientsFilter[]).map((f) => (
              <option key={f} value={f}>
                {FILTER_LABELS[f]}
              </option>
            ))}
          </select>
        </label>
        <label>
          대상군 안에서만(사람을 고르지 않았을 때)
          <select value={audience} onChange={(e) => setAudience(e.target.value)} disabled={picked.size > 0}>
            <option value="">명단 전체</option>
            {audiences.map((a) => (
              <option key={a.key} value={a.key}>
                {a.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <fieldset>
        <legend>사람 고르기 ({picked.size}명)</legend>
        {roster.error != null && <LoadError error={roster.error} what="명단" />}
        <div className="row-gap wrap">
          <label>
            <span className="sr-only">찾기</span>
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="이름·소속으로 찾기" />
          </label>
          {picked.size > 0 && (
            <button type="button" className="secondary small-btn" onClick={() => setPicked(new Set())}>
              고른 것 비우기
            </button>
          )}
        </div>
        <div className="b-unassigned">
          {list.slice(0, 200).map((a) => (
            <label key={a.id} className="check">
              <input
                type="checkbox"
                checked={picked.has(a.id)}
                onChange={(e) => {
                  const n = new Set(picked)
                  if (e.target.checked) n.add(a.id)
                  else n.delete(a.id)
                  setPicked(n)
                }}
              />
              <span className="small">
                {a.category} · {a.name}
                {a.affiliation && <span className="muted"> · {a.affiliation}</span>}
                {a.attendance === '불참' && <span className="muted"> · 불참</span>}
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend>문안</legend>
        <label className="check">
          <input type="radio" name="pick-text" checked={!useCustom} onChange={() => setUseCustom(false)} />
          대상군 문안 쓰기
        </label>
        {!useCustom && (
          <select aria-label="문안 대상군" value={textAudience} onChange={(e) => setTextAudience(e.target.value)}>
            {audiences.map((a) => (
              <option key={a.key} value={a.key}>
                {a.label}
              </option>
            ))}
          </select>
        )}
        <label className="check">
          <input type="radio" name="pick-text" checked={useCustom} onChange={() => setUseCustom(true)} />
          짧은 문안 직접(AI 없음 — 제목·문의처는 코드가 붙임)
        </label>
        {useCustom && (
          <label>
            <span className="sr-only">짧은 문안</span>
            <input value={customLine} maxLength={500} onChange={(e) => setCustomLine(e.target.value)} placeholder="예: 좌석이 바뀌었습니다. 새 좌석은 〔좌석〕입니다." />
          </label>
        )}
        <div className="b-check-grid">
          {CHANNELS.map((c) => (
            <label key={c} className="check">
              <input type="radio" name="pick-ch" checked={channel === c} onChange={() => setChannel(c)} />
              {c}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="row-gap wrap">
        <button type="button" className="secondary small-btn" disabled={!usable} onClick={() => void count()}>
          받는 사람 세기
        </button>
        <CopyButton label="번호 복사" disabled={!usable} getText={async () => joinPhones((await api.noticeRecipients(eventId, query)).phones, 'newline')} />
        <CopyButton label="주소 복사" disabled={!usable} getText={async () => joinEmails((await api.noticeRecipients(eventId, query)).emails)} />
        <button
          type="button"
          className="secondary small-btn"
          disabled={!usable || exp.busy || (useCustom ? !customLine.trim() : !textAudience)}
          onClick={() =>
            void exp.run({
              query,
              channel,
              text_audience: useCustom ? null : textAudience,
              custom_line: useCustom ? customLine.trim() : '',
            })
          }
        >
          {channel} 받는 사람별 CSV
        </button>
      </div>
      {preview && (
        <p className="small" role="status">
          문자 {preview.phones.length}명 · 메일 {preview.emails.length}명
          {formatCounts(preview.excluded) && ` · 뺀 사람: ${formatCounts(preview.excluded)}`}
          {preview.consent_unknown > 0 && ` · 연락 동의 확인 안 됨 ${preview.consent_unknown}명`}
        </p>
      )}
      {err && <p className="small error-text">{err}</p>}
      <ExportResult result={exp.result} err={exp.err} />
    </details>
  )
}
