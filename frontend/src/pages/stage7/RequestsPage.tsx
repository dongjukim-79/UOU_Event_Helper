// 기능 요청 탭 /requests (docs/stage7-design.md 3-3-3·5-3·6-3, 화면 갈래 A). 상단 메뉴 '기능 요청'(scope app — 단계 공개와 따로).
// 연결 상태 · 쓰기(종류·모듈·본문·상황 정보) · [미리보기](보내기 전 검사: 막음·확인 위치, 보낼 글 = 미리보기) ·
// [보내기](경고는 확인 뒤, 이름+경칭은 ○○○로 바뀐 글이 감) · [파일로 내보내기](.uoufr.json) · 보낸 요청과 상태·관리자 답.
// - 요청 받는 곳 코드·제출 토큰 원문은 이 화면에 오지 않는다(저장 여부만). 코드 입력 칸은 보내자마자 비운다.
// - 보낸 글·관리자 답·검사 조각은 글자로만 그린다(S18). 상황 정보는 경로 '틀'만(행사 id 없음, S17).
// - 상태·답은 탭을 열 때와 [상태 새로 받기] 때만 받는다(자동 주기 확인 없음).
// - 시간 초과 뒤 다시 보내기는 같은 sid로 보낸다(요청함이 중복을 막는다). 글을 고치면 새 sid.
// - 1.8: 한 칸에 편하게 쓰고(종류·관련 기능은 접힌 칸에서 선택) [AI로 정리]를 누르면 기본 AI가 요청서를 만든다(작업 —
//   진행·AI 작업 화면은 Stage7JobLine). 사람이 고친 요청서와 원문이 함께 간다(봉투 판 2). 보내기 전 검사는 서버가
//   합친 최종 글에 돌린다. AI가 정해지지 않았으면 [AI로 정리] 없이 원문만 보낸다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  api,
  ApiError,
  FR_KIND_LABELS,
  FR_KINDS,
  FR_TEXT_MAX,
  INBOX_SCREEN_PATH,
  newRequestSid,
  precheckOf,
  type FRCheckView,
  type FRDraftIn,
  type FRKind,
  type FROrganized,
  type FRSubmitResult,
  type RequestsView,
  type SentRequest,
} from '../../api'
import { Badge } from '../../components'
import { useLoad } from '../stage3/common'
import { formatAt, HitList, PlainText, Stage7Error, Stage7JobLine, useStage7Job } from './common'
import {
  canSend,
  draftFromState,
  isOrganizedEmpty,
  moduleFromRoute,
  ORGANIZED_FIELDS,
  organizedForSend,
  screenLabel,
  sentNewestFirst,
  statusTone,
} from './frScreenLogic'
import { previousRouteTemplate } from './requestDraft'
import './stage7fr.css'

/** 화면의 쓰기 칸. 미리보기는 이 값이 바뀌면 낡은 것이 된다. */
interface Draft {
  kind: FRKind | null // 고르지 않아도 된다
  moduleHint: string
  text: string
  includeContext: boolean
}

const EMPTY_DRAFT: Draft = { kind: null, moduleHint: '', text: '', includeContext: true }

function draftKey(d: Draft, organized: FROrganized | null): string {
  return JSON.stringify([d.kind, d.moduleHint, d.text, d.includeContext, organizedForSend(organized)])
}

export default function RequestsPage() {
  const location = useLocation()
  const view = useLoad<RequestsView>(() => api.getRequests(false), [])
  const v = view.data
  const nameOfModule = (id: string): string | null => v?.modules.find((m) => m.id === id)?.name ?? null
  const refreshedOnce = useRef(false)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState<unknown>(null)

  // 직전 화면의 경로 틀(이 탭을 열 때 한 번)
  const [route] = useState<string | null>(() => previousRouteTemplate())
  const initialDraft = draftFromState(location.state)
  const [draft, setDraft] = useState<Draft>(() => (initialDraft ? { ...EMPTY_DRAFT, text: initialDraft.slice(0, FR_TEXT_MAX * 2) } : EMPTY_DRAFT))
  const [fromRetro] = useState(!!initialDraft)
  const [check, setCheck] = useState<FRCheckView | null>(null)
  const [checkedKey, setCheckedKey] = useState<string | null>(null)
  const [confirmWarn, setConfirmWarn] = useState(false)
  const [busy, setBusy] = useState<'check' | 'send' | 'file' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [sent, setSent] = useState<FRSubmitResult | null>(null)
  const [fileDone, setFileDone] = useState<string | null>(null)
  // 다시 보내기 중복 막기 — 같은 글이면 같은 값
  const sid = useRef<{ key: string; sid: string } | null>(null)
  // [AI로 정리] — 사람이 고친 요청서(화면 상태에만)
  const [organized, setOrganized] = useState<FROrganized | null>(null)
  const [orgError, setOrgError] = useState<unknown>(null)
  const orgJob = useStage7Job((j) => {
    if (j.state === 'done') void takeOrganized(j.id)
  })

  const moduleIds = useMemo(() => new Set((v?.modules ?? []).map((m) => m.id)), [v])
  const contextModule = moduleFromRoute(route, moduleIds)
  const key = draftKey(draft, organized)
  const fresh = check !== null && checkedKey === key
  const connected = !!v?.connection.connected

  // 탭을 열 때 한 번 상태·답을 받는다(연결돼 있고 보낸 요청이 있을 때)
  useEffect(() => {
    if (!v || refreshedOnce.current) return
    refreshedOnce.current = true
    if (v.connection.connected && v.sent.length > 0) void refresh()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v])

  const refresh = async () => {
    setRefreshing(true)
    setRefreshError(null)
    try {
      view.setData(await api.getRequests(true))
    } catch (e) {
      setRefreshError(e)
    } finally {
      setRefreshing(false)
    }
  }

  const body = (confirm: boolean): FRDraftIn => ({
    kind_user: draft.kind,
    module_hint: draft.moduleHint || null,
    text: draft.text,
    organized: organizedForSend(organized),
    include_context: draft.includeContext,
    route: draft.includeContext ? route : null,
    module: draft.includeContext ? (draft.moduleHint || contextModule) : null,
    last_error_code: null,
    confirm_warnings: confirm,
  })

  const update = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }))
    setSent(null)
    setFileDone(null)
    setError(null)
  }

  const organize = async () => {
    setOrgError(null)
    try {
      orgJob.start(await api.organizeRequest({ text: draft.text, kind_user: draft.kind, module_hint: draft.moduleHint || null }))
    } catch (e) {
      setOrgError(e)
    }
  }

  const takeOrganized = async (jobId: string) => {
    try {
      const r = await api.getOrganizedRequest(jobId)
      setOrganized(r.organized)
      setSent(null)
      setFileDone(null)
    } catch (e) {
      setOrgError(e)
    }
  }

  const editOrganized = (o: FROrganized | null) => {
    setOrganized(o)
    setSent(null)
    setFileDone(null)
    setError(null)
  }

  const preview = async () => {
    setBusy('check')
    setError(null)
    setSent(null)
    setFileDone(null)
    try {
      const c = await api.checkRequest(body(false))
      setCheck(c)
      setCheckedKey(key)
      setConfirmWarn(false)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  /** 막힘·경고 미확인 응답이면 미리보기를 그 검사로 바꾼다. */
  const takeError = (e: unknown) => {
    const c = precheckOf(e)
    if (c) {
      setCheck(c)
      setCheckedKey(key)
      setConfirmWarn(false)
    }
    setError(e)
  }

  const send = async () => {
    if (!sid.current || sid.current.key !== key) sid.current = { key, sid: newRequestSid() }
    setBusy('send')
    setError(null)
    try {
      const r = await api.submitRequest({ ...body(confirmWarn), sid: sid.current.sid })
      setSent(r)
      sid.current = null
      setDraft((d) => ({ ...d, text: '' }))
      setOrganized(null)
      setCheck(null)
      setCheckedKey(null)
      setConfirmWarn(false)
      if (v) view.setData({ ...v, sent: r.sent })
    } catch (e) {
      takeError(e)
    } finally {
      setBusy(null)
    }
  }

  const exportFile = async () => {
    setBusy('file')
    setError(null)
    try {
      const f = await api.exportRequestFile(body(confirmWarn))
      saveTextFile(f.filename, f.content)
      setFileDone(f.filename)
    } catch (e) {
      takeError(e)
    } finally {
      setBusy(null)
    }
  }

  const canAct = canSend(check, fresh, confirmWarn)
  const retrying = !!sid.current && sid.current.key === key && error instanceof ApiError && (error.status === 0 || error.code === 'frsubmit' || error.code === 'frsubmit_busy')

  return (
    <div className="page s7-page">
      <div className="page-head">
        <div>
          <h1>기능 요청</h1>
          <p className="small muted">불편한 점·고장·질문을 관리자에게 보냅니다. 사람 이름·연락처·실제 행사명은 적지 마세요.</p>
        </div>
      </div>
      {view.error ? <Stage7Error error={view.error} onRetry={() => void view.reload()} what="기능 요청 탭" /> : null}
      {!v && !view.error && <p className="muted">불러오는 중…</p>}
      {v && (
        <>
          <section className="card" aria-labelledby="fr-conn-h">
            <h2 id="fr-conn-h">연결</h2>
            <div className="s7-status">
              {connected ? <Badge tone="ok">연결됨</Badge> : <Badge tone="warn">연결 안 됨</Badge>}
              {v.connection.label && <span className="small">요청자 번호 {v.connection.label}</span>}
              <Badge tone="plain">{v.consent_state}</Badge>
            </div>
            {v.connection.token_error && <p className="small error-text">{v.connection.token_error}</p>}
            {!connected && (
              <>
                <p className="small muted">
                  관리자에게 받은 '요청 받는 곳 코드'를 아래에 붙여 넣거나 <Link to="/settings">설정</Link>의 '기능 요청 받는 곳'에 넣으세요. 연결하지 않아도 [파일로 내보내기]로 만든 파일을 메일로 보낼 수 있습니다.
                </p>
                <ConnectInline onDone={() => void view.reload()} />
              </>
            )}
            <p className="small s7fr-notice">
              <PlainText text={v.notice} />
            </p>
          </section>

          <section className="card" aria-labelledby="fr-write-h">
            <h2 id="fr-write-h">요청 쓰기</h2>
            {fromRetro && <p className="small muted">회고에서 넘긴 글을 본문에 넣었습니다. 행사 이름·사람 이름이 없는지 보고 고친 뒤 보내세요.</p>}
            <label className="s7-field s7fr-text">
              <span className="small">
                무엇이 불편하거나 필요한가요? 편하게 적어 주세요{' '}
                <span className={draft.text.length > FR_TEXT_MAX ? 'error-text' : 'muted'}>({draft.text.length.toLocaleString()}/{FR_TEXT_MAX.toLocaleString()}자)</span>
              </span>
              <textarea
                rows={7}
                value={draft.text}
                onChange={(e) => update({ text: e.target.value })}
                placeholder="예: 명단 화면에서 소속 열이 맨 뒤에 있어 찾기 어려워요. '○○ 설명회'처럼 현상만 적어 주세요."
              />
            </label>
            <details className="s7fr-more">
              <summary className="small">
                종류·관련 기능 고르기 (선택 — 비워 두면 {v.ai_available ? 'AI가 짐작합니다' : '기능 추가로 보냅니다'})
              </summary>
              <fieldset className="s7fr-kinds">
                <legend className="small">종류</legend>
                <label className="check s7fr-radio">
                  <input type="radio" name="fr-kind" value="" checked={draft.kind === null} onChange={() => update({ kind: null })} /> 고르지 않음
                </label>
                {FR_KINDS.map((k) => (
                  <label key={k} className="check s7fr-radio">
                    <input type="radio" name="fr-kind" value={k} checked={draft.kind === k} onChange={() => update({ kind: k })} /> {FR_KIND_LABELS[k]}
                  </label>
                ))}
              </fieldset>
              <label className="s7-field">
                <span className="small">관련 기능</span>
                <select value={draft.moduleHint} onChange={(e) => update({ moduleHint: e.target.value })}>
                  <option value="">모름·여러 곳</option>
                  {v.modules.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                    </option>
                  ))}
                </select>
              </label>
            </details>
            <label className="check s7fr-check">
              <input type="checkbox" checked={draft.includeContext} onChange={(e) => update({ includeContext: e.target.checked })} /> 쓰던 화면 정보 함께 보내기(앱 버전·컴퓨터 종류·어느 화면이었는지 — 행사 이름 같은 행사 내용은 들어가지 않음)
            </label>
            <div className="row-gap wrap">
              {v.ai_available && (
                <button type="button" disabled={busy !== null || orgJob.active || !draft.text.trim()} onClick={() => void organize()}>
                  {orgJob.active ? 'AI가 정리하는 중…' : organized ? 'AI로 다시 정리' : 'AI로 정리'}
                </button>
              )}
              <button
                type="button"
                className={v.ai_available ? 'secondary' : undefined}
                disabled={busy !== null || orgJob.active || !draft.text.trim()}
                onClick={() => void preview()}
              >
                {busy === 'check' ? '검사하는 중…' : v.ai_available && !organized ? '정리 없이 미리보기' : '미리보기'}
              </button>
            </div>
            {v.ai_available ? (
              <p className="small muted">[AI로 정리]를 누르면 관리자가 읽기 쉬운 요청서로 바꿔 보여 줍니다. 고친 뒤 보내면 처음 쓴 글도 함께 갑니다.</p>
            ) : (
              <p className="small muted">
                AI가 정해지지 않아 쓴 글 그대로 보냅니다. <Link to="/settings">설정</Link>에서 AI를 고르면 [AI로 정리]가 생깁니다.
              </p>
            )}
            <Stage7JobLine state={orgJob} cancelLabel="그만두기" />
            {orgError ? <Stage7Error error={orgError} what="AI로 정리" /> : null}
            {organized && <OrganizedEditor value={organized} onChange={editOrganized} onRemove={() => editOrganized(null)} />}

            {check && (
              <div className={`s7fr-preview${fresh ? '' : ' s7fr-stale'}`} aria-live="polite">
                <h3>보낼 글 미리보기</h3>
                {!fresh && <p className="small warn-text">글을 고쳤습니다 — [미리보기]를 다시 누르세요.</p>}
                <div className="s7-status small">
                  {check.blocked ? (
                    <Badge tone="danger">막힘 — 보낼 수 없음</Badge>
                  ) : check.needs_confirm ? (
                    <Badge tone="warn">확인 필요</Badge>
                  ) : (
                    <Badge tone="ok">보낼 수 있음</Badge>
                  )}
                  <span>{check.length.toLocaleString()}자</span>
                </div>
                <HitList hits={check.hits} />
                {check.blocked && <p className="small error-text">표시한 곳을 지우거나 고친 뒤 [미리보기]를 다시 누르세요.</p>}
                {!isOrganizedEmpty(organized) && (
                  <p className="small muted">요청서(정리본)와 처음 쓴 글(원문)을 함께 보냅니다. 둘을 합쳐 {FR_TEXT_MAX.toLocaleString()}자까지 보낼 수 있습니다.</p>
                )}
                <div className="s7fr-sendtext">
                  <PlainText text={check.text} />
                </div>
                {check.context && (
                  <dl className="s7fr-context small">
                    <dt>앱 버전</dt>
                    <dd>{check.context.app_version || '—'}</dd>
                    <dt>컴퓨터 종류</dt>
                    <dd>{check.context.os || '—'}</dd>
                    <dt>쓰던 화면</dt>
                    <dd>{screenLabel(check.context.route, nameOfModule)}</dd>
                    <dt>관련 기능</dt>
                    <dd>{check.context.module ? nameOfModule(check.context.module) ?? '모름' : '—'}</dd>
                    <dt>최근 오류 번호</dt>
                    <dd>{check.context.last_error_code ?? '—'}</dd>
                  </dl>
                )}
                {!check.blocked && check.hits.some((h) => h.level === 'warn') && (
                  <label className="check s7fr-check">
                    <input type="checkbox" checked={confirmWarn} disabled={!fresh} onChange={(e) => setConfirmWarn(e.target.checked)} /> '확인' 표시를 보았고 이대로 보냅니다
                    {check.hits.some((h) => h.replace_with) && ' (이름 + 경칭 꼴은 ○○○로 바뀐 글이 갑니다)'}
                  </label>
                )}
                <div className="row-gap wrap">
                  {connected && (
                    <button type="button" disabled={!canAct || busy !== null} onClick={() => void send()}>
                      {busy === 'send' ? '보내는 중…' : retrying ? '다시 보내기' : '보내기'}
                    </button>
                  )}
                  <button type="button" className="secondary" disabled={!canAct || busy !== null} onClick={() => void exportFile()}>
                    {busy === 'file' ? '만드는 중…' : '파일로 내보내기'}
                  </button>
                </div>
                {!connected && <p className="small muted">연결이 없어 [보내기] 대신 파일로 내보냅니다. 만든 .uoufr.json 파일을 관리자에게 메일로 보내세요(답도 메일로 옵니다).</p>}
              </div>
            )}
            {sent && (
              <p className="small" role="status">
                <Badge tone="ok">보냄</Badge> {sent.dup ? '이미 받은 요청입니다(다시 보내기 — 한 건으로 셉니다). ' : ''}
                {formatAt(sent.at)}에 보냈습니다. 아래 '보낸 요청'에서 상태를 볼 수 있습니다.
              </p>
            )}
            {fileDone && (
              <p className="small" role="status">
                <Badge tone="ok">파일 만듦</Badge> {fileDone} — 다운로드 폴더를 확인하고 관리자에게 메일로 보내세요.
              </p>
            )}
            {error ? <Stage7Error error={error} what="기능 요청" /> : null}
            {retrying && <p className="small muted">응답을 받지 못했습니다. [다시 보내기]는 같은 요청 번호로 보내므로 두 건이 되지 않습니다.</p>}
          </section>

          <section className="card" aria-labelledby="fr-sent-h">
            <div className="page-head">
              <h2 id="fr-sent-h">보낸 요청 ({v.sent.length})</h2>
              {connected && v.sent.length > 0 && (
                <button type="button" className="secondary small-btn" disabled={refreshing} onClick={() => void refresh()}>
                  {refreshing ? '받는 중…' : '상태 새로 받기'}
                </button>
              )}
            </div>
            <p className="small muted">상태와 관리자 답은 이 탭을 열 때와 [상태 새로 받기]를 누를 때만 받아 옵니다.</p>
            {v.refresh_error && <p className="small error-text">상태를 받지 못했습니다: {v.refresh_error}</p>}
            {refreshError ? <Stage7Error error={refreshError} what="상태 받기" /> : null}
            {v.sent.length === 0 ? (
              <p className="small muted">아직 보낸 요청이 없습니다.</p>
            ) : (
              <ul className="s7-sent">
                {sentNewestFirst(v.sent).map((r) => (
                  <SentItem key={r.fr_id} r={r} />
                ))}
              </ul>
            )}
          </section>
          <p className="small muted">
            요청을 받아 보는 관리자라면 <Link to={INBOX_SCREEN_PATH}>요청함</Link>에서 요청함을 만들고 받은 요청을 봅니다.
          </p>
        </>
      )}
    </div>
  )
}

/** [AI로 정리]가 만든 요청서 — 칸마다 바로 고친다. 종류 추정은 고르기. */
function OrganizedEditor({
  value,
  onChange,
  onRemove,
}: {
  value: FROrganized
  onChange: (o: FROrganized) => void
  onRemove: () => void
}) {
  return (
    <div className="s7fr-organized" role="region" aria-label="AI가 정리한 요청서">
      <div className="page-head">
        <h3>AI가 정리한 요청서</h3>
        <button type="button" className="secondary small-btn" onClick={onRemove}>
          정리본 빼기
        </button>
      </div>
      <p className="small muted">AI가 쓴 글이라 틀릴 수 있습니다. 고칠 곳은 바로 고치세요. 비운 칸은 보내지 않습니다.</p>
      {ORGANIZED_FIELDS.map((f) => (
        <label key={f.key} className="s7-field">
          <span className="small">{f.label}</span>
          {f.multiline ? (
            <textarea rows={f.key === 'steps' ? 3 : 2} value={value[f.key]} onChange={(e) => onChange({ ...value, [f.key]: e.target.value })} />
          ) : (
            <input type="text" value={value[f.key]} onChange={(e) => onChange({ ...value, [f.key]: e.target.value })} />
          )}
        </label>
      ))}
      <label className="s7-field">
        <span className="small">종류 추정</span>
        <select value={value.kind_guess ?? ''} onChange={(e) => onChange({ ...value, kind_guess: (e.target.value || null) as FRKind | null })}>
          <option value="">모름</option>
          {FR_KINDS.map((k) => (
            <option key={k} value={k}>
              {FR_KIND_LABELS[k]}
            </option>
          ))}
        </select>
      </label>
    </div>
  )
}

function SentItem({ r }: { r: SentRequest }) {
  return (
    <li>
      <div className="s7-status small">
        <Badge tone={statusTone(r.status)}>{r.status}</Badge>
        <span className="muted">
          {formatAt(r.at)} · {FR_KIND_LABELS[r.kind_user] ?? r.kind_user}
          {r.updated_at && ` · 바뀐 때 ${formatAt(r.updated_at)}`}
        </span>
      </div>
      <div className="s7fr-senttext">
        <PlainText text={r.text} />
      </div>
      {r.reply && (
        <div className="s7fr-reply small">
          <strong>관리자 답</strong> <PlainText text={r.reply} />
        </div>
      )}
    </li>
  )
}

/** 연결 안 된 PC — 요청 받는 곳 코드 붙여 넣기. 칸은 보내자마자 비운다(원문은 보안 저장소에만). */
function ConnectInline({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const connect = async () => {
    const c = code.trim()
    setCode('') // 입력 칸에서 바로 지운다
    if (!c) return
    setBusy(true)
    setError(null)
    try {
      await api.connectRequests(c)
      onDone()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="s7fr-connect">
      <label className="s7-field">
        <span className="small">요청 받는 곳 코드</span>
        <input type="password" value={code} autoComplete="off" spellCheck={false} onChange={(e) => setCode(e.target.value)} placeholder="관리자에게 받은 코드" />
      </label>
      <button type="button" disabled={busy || !code.trim()} onClick={() => void connect()}>
        {busy ? '연결하는 중…' : '연결'}
      </button>
      {error ? <Stage7Error error={error} what="연결" /> : null}
    </div>
  )
}

/** 받은 글을 파일로 저장한다(브라우저 다운로드). 내용은 같은 검사를 지난 글이다. */
function saveTextFile(filename: string, content: string): void {
  const blob = new Blob([content], { type: 'application/json;charset=utf-8' })
  const href = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = href
    a.download = filename.replace(/[\\/]/g, '_')
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    setTimeout(() => URL.revokeObjectURL(href), 1000)
  }
}
