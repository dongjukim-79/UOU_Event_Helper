// 요청함 — 동료와 '요청 받는 곳 코드'(docs/stage7-design.md 3-3-2·2-6·6-5, 화면 갈래 A).
// - 동료 목록: 요청자 번호(cNN)·이름(이 PC 화면 전용)·만든 날·끊은 날·요청 수
// - [동료 코드 만들기]: 코드는 응답에 한 번만(OnceSecretBox). 전달은 관리자가 메신저·메일로 한다
// - '이 PC 요청 탭에 바로 연결'(관리자 자신, 번호 admin): 코드를 화면에 싣지 않고 서버가 바로 연결
// - [끊기]: 그 동료 토큰만 요청함에서 폐기 — 확인 뒤
import { useState } from 'react'
import { api, ApiError, FR_LABEL_PATTERN, type ColleagueView } from '../../api'
import { Badge } from '../../components'
import { useLoad } from '../stage3/common'
import { formatAt, OnceSecretBox, Stage7Error, useOnceSecret } from './common'

export function InboxColleagues({ onChanged, reloadKey = 0 }: { onChanged?: (list: ColleagueView[]) => void; reloadKey?: number }) {
  const list = useLoad<ColleagueView[]>(async () => {
    const l = await api.listColleagues()
    onChanged?.(l)
    return l
  }, [reloadKey]) // 가져오기 뒤 요청 수를 다시 센다
  const secret = useOnceSecret()
  const [name, setName] = useState('')
  const [label, setLabel] = useState('')
  const [self, setSelf] = useState(false)
  const [replace, setReplace] = useState(false)
  const [fileOnly, setFileOnly] = useState(false) // 코드 없이 등록 — 요청함이 없거나 막혀 파일로만 받는 동료(3-3-2)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [revoking, setRevoking] = useState<string | null>(null)
  const exists = error instanceof ApiError && error.code === 'colleague_exists'
  const labelOk = self || !label.trim() || FR_LABEL_PATTERN.test(label.trim())

  const add = async () => {
    setBusy(true)
    setError(null)
    setMsg(null)
    secret.clear()
    try {
      const r = await api.addColleague({
        name: name.trim() || (self ? '관리자' : ''),
        label: self ? 'admin' : label.trim() || null,
        replace,
        connect_self: self,
        file_only: fileOnly && !self,
      })
      if (r.code) secret.show(r.code, r.message || '이 코드를 그 동료에게만 메신저·메일로 전하세요.')
      setMsg(
        r.connected_self
          ? `${r.colleague.label} — 이 PC 기능 요청 탭에 바로 연결했습니다.`
          : r.colleague.file_only
            ? `${r.colleague.label} — 코드 없이 등록했습니다. 파일 가져오기에서 이 번호를 고르세요.`
            : `${r.colleague.label} 코드를 만들었습니다.`,
      )
      setName('')
      setLabel('')
      setReplace(false)
      setSelf(false)
      setFileOnly(false)
      await list.reload()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  const revoke = async (l: string) => {
    setRevoking(null)
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      await api.revokeColleague(l)
      setMsg(`${l}의 코드를 끊었습니다. 그 동료는 더 보낼 수 없습니다.`)
      await list.reload()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  const rows = list.data ?? []
  return (
    <section className="card" aria-labelledby="ib-col-h">
      <h2 id="ib-col-h">동료와 요청 받는 곳 코드</h2>
      <p className="small muted">
        동료마다 코드를 따로 만듭니다(한 사람만 끊을 수 있게). 요청함 시트에는 이름 대신 요청자 번호만 남고, 이름은 이 PC 화면에만 보입니다.
      </p>
      {list.error ? <Stage7Error error={list.error} onRetry={() => void list.reload()} what="동료 목록" /> : null}
      {rows.length > 0 ? (
        <div className="table-wrap">
          <table className="s7ib-table">
            <thead>
              <tr>
                <th>번호</th>
                <th>이름(이 PC만)</th>
                <th>만든 날</th>
                <th>요청</th>
                <th>상태</th>
                <th aria-label="동작" />
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.label}>
                  <td>{c.label}</td>
                  <td>{c.name}</td>
                  <td className="small">{formatAt(c.created_at)}</td>
                  <td className="num">{c.requests}</td>
                  <td>
                    {c.revoked_at ? (
                      <Badge tone="plain">끊음 {formatAt(c.revoked_at)}</Badge>
                    ) : c.file_only ? (
                      <Badge tone="plain">파일로만</Badge>
                    ) : (
                      <Badge tone="ok">쓰는 중</Badge>
                    )}
                  </td>
                  <td>
                    {!c.revoked_at &&
                      (revoking === c.label ? (
                        <span className="s7ib-inline-confirm small">
                          {c.label}을(를) 끊을까요?
                          <button type="button" className="danger small-btn" disabled={busy} onClick={() => void revoke(c.label)}>
                            끊기 확인
                          </button>
                          <button type="button" className="secondary small-btn" onClick={() => setRevoking(null)}>
                            취소
                          </button>
                        </span>
                      ) : (
                        <button type="button" className="secondary small-btn" disabled={busy} onClick={() => setRevoking(c.label)}>
                          끊기
                        </button>
                      ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        !list.loading && !list.error && <p className="small muted">아직 만든 코드가 없습니다.</p>
      )}

      <h3>코드 만들기</h3>
      <div className="s7ib-grid">
        <label className="s7-field">
          <span className="small">이름(이 PC에만 남음)</span>
          <input type="text" value={name} maxLength={40} disabled={self} onChange={(e) => setName(e.target.value)} placeholder="예: 가상01" />
        </label>
        <label className="s7-field">
          <span className="small">요청자 번호(비우면 다음 번호)</span>
          <input type="text" value={self ? 'admin' : label} disabled={self} onChange={(e) => setLabel(e.target.value)} placeholder="c01" />
          {!labelOk && <span className="small error-text">'c01' 꼴로 넣으세요.</span>}
        </label>
      </div>
      <label className="check s7fr-check small">
        <input type="checkbox" checked={self} onChange={(e) => setSelf(e.target.checked)} /> 관리자 자신(번호 admin) — 이 PC 기능 요청 탭에 바로 연결(코드를 화면에 보이지 않음)
      </label>
      {!self && (
        <label className="check s7fr-check small">
          <input type="checkbox" checked={fileOnly} onChange={(e) => setFileOnly(e.target.checked)} /> 코드 없이 등록 — 요청함이 없거나
          학교망이 막혀 [파일로 내보내기] 파일로만 받는 동료(요청함에 연결하지 않음)
        </label>
      )}
      {exists && !fileOnly && (
        <label className="check s7fr-check small">
          <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> 그 번호의 코드를 새로 만듭니다(옛 코드는 쓸 수 없게 됨)
        </label>
      )}
      <div className="row-gap wrap">
        <button type="button" disabled={busy || !labelOk || (!self && !name.trim()) || (exists && !replace)} onClick={() => void add()}>
          {busy ? '만드는 중…' : self ? '이 PC에 연결' : fileOnly ? '코드 없이 등록' : '동료 코드 만들기'}
        </button>
      </div>
      <OnceSecretBox secret={secret} label="요청 받는 곳 코드" />
      {msg && (
        <p className="small" role="status">
          {msg}
        </p>
      )}
      {error ? <Stage7Error error={error} what="동료 코드" /> : null}
    </section>
  )
}
