// 요청함 설치 안내·관리 열쇠(docs/stage7-design.md 3-3-2·3-3-9·2-6·6-5, 화면 갈래 A).
// - [스크립트 복사]: 요청함 Code.gs·appsscript.json 원문(비밀 없음)
// - [관리 열쇠 만들기]: 응답에 한 번만 오는 열쇠를 OnceSecretBox로 잠깐 보인다(10분·[복사했고 지우기]에 지움)
// - [기존 열쇠 넣기]: password 칸, 보내자마자 비운다. 이미 있으면 409 inbox_key_exists → 바꾸기 확인
// - [열쇠 바꾸기(회전)]: 요청함 ADMIN_KEY도 op=rotate로 함께 바뀐다 — 확인 뒤
// 열쇠 원문을 브라우저 저장소·주소·console에 두지 않는다.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError, type InboxAdminCheck } from '../../api'
import { Badge } from '../../components'
import { CopyButton } from '../stage3/common'
import { OnceSecretBox, Stage7Error, useOnceSecret } from './common'

/** 스크립트 원문 복사 단추 두 개(Code.gs·appsscript.json). */
export function ScriptCopyButtons() {
  const get = (name: string) => async () => {
    const s = await api.getInboxScript()
    return s.files[name] ?? ''
  }
  return (
    <span className="row-gap wrap">
      <CopyButton label="Code.gs 복사" getText={get('Code.gs')} />
      <CopyButton label="appsscript.json 복사" getText={get('appsscript.json')} />
    </span>
  )
}

/** 관리 열쇠가 없을 때 — 설치 안내 + 열쇠 만들기·넣기. */
export function InboxSetupGuide({ check, onChanged }: { check: InboxAdminCheck; onChanged: () => void }) {
  const [made, setMade] = useState(false)
  return (
    <section className="card" aria-labelledby="ib-setup-h">
      <h2 id="ib-setup-h">요청함 설치 안내</h2>
      <p className="small">
        <Badge tone="plain">{check.consent_state}</Badge> 요청함은 관리자의 부서 구글 계정에 한 번만 만듭니다. 동료 PC에는 이 화면이 필요 없습니다.
      </p>
      <ol className="s7ib-steps small">
        <li>
          구글 드라이브에서 새 스프레드시트를 만들고 <strong>확장 프로그램 → Apps Script</strong>를 엽니다. 아래 두 파일을 그대로 붙여 넣습니다(appsscript.json은 프로젝트 설정에서 '매니페스트 표시'를 켜면 보입니다).
          <div>
            <ScriptCopyButtons />
          </div>
        </li>
        <li>
          관리 열쇠를 만들어 Apps Script <strong>프로젝트 설정 → 스크립트 속성</strong>에 이름 <code>ADMIN_KEY</code>로 붙여 넣습니다. 열쇠는 이 PC 보안 저장소에 남고 화면에는 한 번만 보입니다. 다른 PC에서 쓰던 열쇠가 있으면 [기존 열쇠 넣기]를 씁니다.
          {/* 만든 열쇠는 이 부품에만 잠깐 보인다 — 바로 다시 읽으면 안내가 사라져 복사하지 못하므로 [계속]을 따로 둔다 */}
          <KeyCreate rotate={false} onDone={() => setMade(true)} />
          {made && (
            <button type="button" className="small-btn" onClick={onChanged}>
              ADMIN_KEY에 붙여 넣었습니다 — 계속
            </button>
          )}
          <KeyImport onDone={onChanged} />
        </li>
        <li>
          <strong>배포 → 새 배포 → 웹 앱</strong>(실행: 나, 액세스: 모든 사용자)으로 배포하고 끝이 <code>/exec</code>인 주소를 <Link to="/settings">설정</Link>의 '요청함(관리자)' 칸에 넣은 뒤 [연결 시험]을 누릅니다.
        </li>
        <li>요청함의 시트 글은 가져오면 지워지고, 상태 행은 최종 처리 90일 뒤 지워집니다. 동의가 필요한지는 아직 확인 전이라 고지로 운영합니다.</li>
      </ol>
    </section>
  )
}

/** 관리 열쇠 만들기·바꾸기. rotate면 확인을 한 번 더 받는다. */
export function KeyCreate({ rotate, onDone }: { rotate: boolean; onDone: () => void }) {
  const secret = useOnceSecret()
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const run = async () => {
    setAsking(false)
    setBusy(true)
    setError(null)
    try {
      const r = await api.createInboxKey({ rotate })
      secret.show(r.key, r.message)
      onDone()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="s7ib-result">
      {rotate && asking ? (
        <span className="s7ib-inline-confirm small">
          요청함의 ADMIN_KEY도 함께 바뀝니다. 다른 PC에 넣어 둔 옛 열쇠는 쓸 수 없게 됩니다.
          <button type="button" className="danger small-btn" disabled={busy} onClick={() => void run()}>
            바꾸기 확인
          </button>
          <button type="button" className="secondary small-btn" onClick={() => setAsking(false)}>
            취소
          </button>
        </span>
      ) : (
        <button type="button" className={rotate ? 'secondary small-btn' : 'small-btn'} disabled={busy} onClick={() => (rotate ? setAsking(true) : void run())}>
          {busy ? '만드는 중…' : rotate ? '관리 열쇠 바꾸기(회전)' : '관리 열쇠 만들기'}
        </button>
      )}
      <OnceSecretBox secret={secret} label="요청함 관리 열쇠" />
      {error ? <Stage7Error error={error} what="관리 열쇠" /> : null}
    </div>
  )
}

/** 기존 열쇠 넣기 — 칸은 보내자마자 비운다. 이미 있으면 바꾸기를 확인받아 같은 값을 다시 넣게 한다(값은 남기지 않음). */
function KeyImport({ onDone }: { onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState('')
  const [replace, setReplace] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const exists = error instanceof ApiError && error.code === 'inbox_key_exists'
  const run = async () => {
    const k = key.trim()
    setKey('') // 입력 칸에서 바로 지운다
    if (!k) return
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      const r = await api.importInboxKey(k, replace)
      setMsg(r.message || (r.checked ? '열쇠를 넣고 요청함에서 확인했습니다.' : '열쇠를 넣었습니다(요청함 주소가 없어 형식만 보았습니다).'))
      setReplace(false)
      onDone()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  if (!open) {
    return (
      <div className="s7ib-result">
        <button type="button" className="secondary small-btn" onClick={() => setOpen(true)}>
          기존 열쇠 넣기
        </button>
      </div>
    )
  }
  return (
    <div className="s7ib-result">
      <label className="s7-field">
        <span className="small">관리 열쇠(스크립트 속성 ADMIN_KEY 값)</span>
        <input type="password" value={key} autoComplete="off" spellCheck={false} onChange={(e) => setKey(e.target.value)} />
      </label>
      {exists && (
        <label className="check s7fr-check small">
          <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> 이미 저장된 열쇠를 이 값으로 바꿉니다(값을 다시 넣으세요)
        </label>
      )}
      <div className="row-gap wrap">
        <button type="button" className="small-btn" disabled={busy || !key.trim() || (exists && !replace)} onClick={() => void run()}>
          {busy ? '넣는 중…' : '넣기'}
        </button>
        <button type="button" className="secondary small-btn" onClick={() => setOpen(false)}>
          닫기
        </button>
      </div>
      {msg && <p className="small">{msg}</p>}
      {error ? <Stage7Error error={error} what="관리 열쇠 넣기" /> : null}
    </div>
  )
}
