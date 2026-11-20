// 요청함 — 가져오기·보관함 이전(docs/stage7-design.md 3-3-4 1항·2-6, 화면 갈래 A).
// - [웹 앱에서 가져오기]: op=export → 검사 → 이 PC → op=clear(시트의 글 비움). 거부한 행은 까닭·번호만
// - [파일 가져오기](.uoufr.json): 요청자 번호는 파일 값을 믿지 않고 관리자가 고른 동료로 덮어쓴다(파일 값은 참고로만)
// - 보관함 이전(.uoufrbox.zip, 열쇠 없음): 내보내기 · 가져오기(이미 있으면 409 box_exists → 바꾸기 확인)
import { useRef, useState } from 'react'
import {
  api,
  ApiError,
  downloadFile,
  inboxBoxExportUrl,
  type ColleagueView,
  type InboxBoxImportResult,
  type InboxImportResult,
  type InboxPullResult,
  type InboxRejected,
} from '../../api'
import { Badge } from '../../components'
import { Stage7Error } from './common'

/** .uoufr.json 크기 상한(백엔드 ib.FILE_MAX_BYTES와 같은 자릿수 — 넘으면 서버가 거절). */
const FILE_MAX = 2 * 1024 * 1024

function Rejected({ rows }: { rows: InboxRejected[] }) {
  if (rows.length === 0) return null
  return (
    <ul className="small s7-hits">
      {rows.map((r, i) => (
        <li key={`${r.fr_id ?? ''}-${i}`}>
          <Badge tone="warn">거부</Badge> {r.fr_id ?? '(번호 없음)'} — {r.reason ?? '형식이 맞지 않음'}
        </li>
      ))}
    </ul>
  )
}

export function InboxImport({ colleagues, urlReady, onImported }: { colleagues: ColleagueView[]; urlReady: boolean; onImported: () => void }) {
  const [busy, setBusy] = useState<'pull' | 'file' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [pulled, setPulled] = useState<InboxPullResult | null>(null)
  const [imported, setImported] = useState<InboxImportResult | null>(null)
  const [label, setLabel] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const active = colleagues.filter((c) => !c.revoked_at)

  const pull = async () => {
    setBusy('pull')
    setError(null)
    setImported(null)
    try {
      setPulled(await api.pullInbox())
      onImported()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  const importFile = async () => {
    const f = fileRef.current?.files?.[0]
    if (!f || !label) return
    setBusy('file')
    setError(null)
    setPulled(null)
    try {
      if (f.size > FILE_MAX) throw new ApiError('파일이 너무 큽니다(2MB까지).', 413, 'invalid')
      const content = await f.text()
      setImported(await api.importInboxFile({ content, label }))
      if (fileRef.current) fileRef.current.value = ''
      onImported()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="card" aria-labelledby="ib-imp-h">
      <h2 id="ib-imp-h">가져오기</h2>
      <div className="row-gap wrap">
        <button type="button" disabled={busy !== null || !urlReady} onClick={() => void pull()}>
          {busy === 'pull' ? '가져오는 중…' : '웹 앱에서 가져오기'}
        </button>
        {!urlReady && <span className="small muted">요청함 주소가 없어 파일 가져오기만 쓸 수 있습니다.</span>}
      </div>
      <p className="small muted">가져온 요청의 글은 요청함 시트에서 바로 지워지고(국외 보관 최소화) 상태 행만 남습니다.</p>
      {pulled && (
        <div className="s7ib-result small" role="status">
          <Badge tone="ok">가져옴</Badge> 새 요청 {pulled.imported}건 · 이미 있던 것 {pulled.skipped}건 · 거부 {pulled.rejected.length}건 · 시트에서 글 지움 {pulled.cleared}건
          {pulled.clear_pending > 0 && ` · 지우기 남음 ${pulled.clear_pending}건(다음 가져오기 때 다시)`}
          {pulled.clear_error && <p className="error-text">시트 글 지우기 실패: {pulled.clear_error}</p>}
          {pulled.warnings.map((w) => (
            <p key={w} className="warn-text">
              {w}
            </p>
          ))}
          <Rejected rows={pulled.rejected} />
        </div>
      )}

      <h3>파일 가져오기(.uoufr.json)</h3>
      <p className="small muted">요청함이 없거나 학교망에서 막혔을 때 동료가 메일로 보낸 파일입니다. 이 갈래의 답은 메일로 합니다. 누가 보냈는지는 파일 값 대신 아래에서 고른 동료로 적습니다.</p>
      <div className="s7ib-grid">
        <label className="s7-field">
          <span className="small">보낸 동료</span>
          <select value={label} onChange={(e) => setLabel(e.target.value)}>
            <option value="">고르세요</option>
            {active.map((c) => (
              <option key={c.label} value={c.label}>
                {c.label} · {c.name}
              </option>
            ))}
          </select>
        </label>
        <label className="s7-field">
          <span className="small">파일</span>
          <input ref={fileRef} type="file" accept=".json,application/json" />
        </label>
      </div>
      {active.length === 0 && <p className="small muted">먼저 위 '동료와 요청 받는 곳 코드'에서 동료를 더하세요(코드를 쓰지 않는 동료도 번호가 있어야 합니다).</p>}
      <button type="button" className="secondary" disabled={busy !== null || !label} onClick={() => void importFile()}>
        {busy === 'file' ? '가져오는 중…' : '파일 가져오기'}
      </button>
      {imported && (
        <div className="s7ib-result small" role="status">
          <Badge tone="ok">가져옴</Badge> 새 요청 {imported.imported}건 · 이미 있던 것 {imported.skipped}건 · 거부 {imported.rejected.length}건 · 요청자 번호 {imported.label}
          {imported.file_label && imported.file_label !== imported.label && (
            <p className="warn-text">파일에는 '{imported.file_label}'로 적혀 있었습니다(참고로만 — 고른 동료로 적었습니다).</p>
          )}
          <Rejected rows={imported.rejected} />
        </div>
      )}
      {error ? <Stage7Error error={error} what="가져오기" /> : null}
    </section>
  )
}

export function InboxBox({ onImported }: { onImported: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [done, setDone] = useState<InboxBoxImportResult | null>(null)
  const exists = error instanceof ApiError && error.code === 'box_exists'

  const exportBox = async () => {
    setBusy(true)
    setError(null)
    try {
      await downloadFile(inboxBoxExportUrl(), 'requests-box.uoufrbox.zip')
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  const importBox = async (replace: boolean) => {
    const f = fileRef.current?.files?.[0]
    if (!f) return
    setBusy(true)
    setError(null)
    setDone(null)
    try {
      setDone(await api.importInboxBox(f, replace))
      if (fileRef.current) fileRef.current.value = ''
      onImported()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="card" aria-labelledby="ib-box-h">
      <h2 id="ib-box-h">보관함 이전</h2>
      <p className="small muted">
        관리자 PC를 바꿀 때 씁니다. 파일(.uoufrbox.zip)에는 요청·분석·동료 이름표가 들고 관리 열쇠는 들지 않습니다 — 새 PC에서는 [기존 열쇠 넣기]를 따로 하세요. 이 파일에는 동료 이름이 들어 있으니 메일로 보내지 말고 직접 옮기세요.
      </p>
      <div className="row-gap wrap">
        <button type="button" className="secondary" disabled={busy} onClick={() => void exportBox()}>
          보관함 내보내기
        </button>
      </div>
      <div className="s7ib-grid">
        <label className="s7-field">
          <span className="small">가져올 보관함 파일</span>
          <input ref={fileRef} type="file" accept=".zip,application/zip" />
        </label>
      </div>
      <div className="row-gap wrap">
        <button type="button" className="secondary" disabled={busy} onClick={() => void importBox(false)}>
          보관함 가져오기
        </button>
        {exists && (
          <button type="button" className="danger" disabled={busy} onClick={() => void importBox(true)}>
            지금 보관함을 지우고 바꾸기
          </button>
        )}
      </div>
      {done && (
        <p className="small" role="status">
          <Badge tone="ok">가져옴</Badge> 요청 {done.requests}건 · 동료 {done.colleagues}명
        </p>
      )}
      {error ? <Stage7Error error={error} what="보관함" /> : null}
    </section>
  )
}
