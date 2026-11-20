// 기능 요청 탭 /requests (docs/stage7-design.md 3-3-3·5-3·6-3, 화면 갈래 A). 상단 메뉴 '기능 요청'(scope app — 단계 공개와 따로).
// 연결 상태 · 쓰기(종류·모듈·본문·상황 정보) · [미리보기](보내기 전 검사: 막음·확인 위치, 보낼 글 = 미리보기) ·
// [보내기](경고는 확인 뒤, 이름+경칭은 ○○○로 바뀐 글이 감) · [파일로 내보내기](.uoufr.json) · 보낸 요청과 상태·관리자 답.
// - 요청 받는 곳 코드·제출 토큰 원문은 이 화면에 오지 않는다(저장 여부만). 코드 입력 칸은 보내자마자 비운다.
// - 보낸 글·관리자 답·검사 조각은 글자로만 그린다(S18). 상황 정보는 경로 '틀'만(행사 id 없음, S17).
// - 상태·답은 탭을 열 때와 [상태 새로 받기] 때만 받는다(자동 주기 확인 없음).
// - 시간 초과 뒤 다시 보내기는 같은 sid로 보낸다(요청함이 중복을 막는다). 글을 고치면 새 sid.
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  api,
  ApiError,
  FR_KIND_LABELS,
  FR_KINDS,
  FR_TEXT_MAX,
  newRequestSid,
  precheckOf,
  type FRCheckView,
  type FRDraftIn,
  type FRKind,
  type FRSubmitResult,
  type RequestsView,
  type SentRequest,
} from '../../api'
import { Badge } from '../../components'
import { useLoad } from '../stage3/common'
import { formatAt, HitList, PlainText, Stage7Error } from './common'
import { canSend, draftFromState, moduleFromRoute, sentNewestFirst, statusTone } from './frScreenLogic'
import { previousRouteTemplate } from './requestDraft'
import './stage7fr.css'

/** 화면의 쓰기 칸. 미리보기는 이 값이 바뀌면 낡은 것이 된다. */
interface Draft {
  kind: FRKind
  moduleHint: string
  text: string
  includeContext: boolean
}

const EMPTY_DRAFT: Draft = { kind: 'feature', moduleHint: '', text: '', includeContext: true }

function draftKey(d: Draft): string {
  return JSON.stringify([d.kind, d.moduleHint, d.text, d.includeContext])
}

export default function RequestsPage() {
  const location = useLocation()
  const view = useLoad<RequestsView>(() => api.getRequests(false), [])
  const v = view.data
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

  const moduleIds = useMemo(() => new Set((v?.modules ?? []).map((m) => m.id)), [v])
  const contextModule = moduleFromRoute(route, moduleIds)
  const key = draftKey(draft)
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
            <fieldset className="s7fr-kinds">
              <legend className="small">종류</legend>
              {FR_KINDS.map((k) => (
                <label key={k} className="check s7fr-radio">
                  <input type="radio" name="fr-kind" value={k} checked={draft.kind === k} onChange={() => update({ kind: k })} /> {FR_KIND_LABELS[k]}
                </label>
              ))}
            </fieldset>
            <label className="s7-field">
              <span className="small">관련 기능(선택)</span>
              <select value={draft.moduleHint} onChange={(e) => update({ moduleHint: e.target.value })}>
                <option value="">모름·여러 곳</option>
                {v.modules.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="s7-field s7fr-text">
              <span className="small">
                본문 <span className={draft.text.length > FR_TEXT_MAX ? 'error-text' : 'muted'}>({draft.text.length.toLocaleString()}/{FR_TEXT_MAX.toLocaleString()}자)</span>
              </span>
              <textarea
                rows={7}
                value={draft.text}
                onChange={(e) => update({ text: e.target.value })}
                placeholder="예: 명단 화면에서 소속 열을 맨 앞으로 옮기고 싶습니다. '○○ 설명회'처럼 현상만 적어 주세요."
              />
            </label>
            <label className="check s7fr-check">
              <input type="checkbox" checked={draft.includeContext} onChange={(e) => update({ includeContext: e.target.checked })} /> 상황 정보 함께 보내기(앱 판·OS·화면 경로 틀 — 행사 이름·id는 들어가지 않음)
            </label>
            <div className="row-gap wrap">
              <button type="button" disabled={busy !== null || !draft.text.trim()} onClick={() => void preview()}>
                {busy === 'check' ? '검사하는 중…' : '미리보기'}
              </button>
            </div>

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
                <div className="s7fr-sendtext">
                  <PlainText text={check.text} />
                </div>
                {check.context && (
                  <dl className="s7fr-context small">
                    <dt>앱 판</dt>
                    <dd>{check.context.app_version || '—'}</dd>
                    <dt>OS</dt>
                    <dd>{check.context.os || '—'}</dd>
                    <dt>화면</dt>
                    <dd>{check.context.route || '—'}</dd>
                    <dt>모듈</dt>
                    <dd>{check.context.module ?? '—'}</dd>
                    <dt>최근 오류 코드</dt>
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
        </>
      )}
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
