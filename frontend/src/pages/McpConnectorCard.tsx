// 설정 화면 'Claude 데스크톱 연결(MCP)' 카드(docs/mcp-design.md 5-5·9장·12장).
// - 범위(수준) 고르기 → PUT /api/mcp/access. 바꾸면 앱이 커넥터 토큰을 새로 발급하고 session.json을 다시 쓴다(옛 토큰은 바로 403).
// - [토큰 새로 발급] = 같은 수준으로 다시 PUT, [연결 끊기(토큰 폐기)] = off로 PUT.
// - 등록 문구(claude_desktop_config.json 조각·claude mcp add 명령)는 보여 주고 복사만 한다. 앱은 사용자 설정 파일을 고치지 않는다.
// - 토큰 값은 서버가 내주지 않는다 — 화면에도, 등록 문구에도, 브라우저 저장소에도 없다(다리가 session.json에서 읽는다).
// [설정 저장]과 따로 바로 적용된다.
import { useCallback, useEffect, useState } from 'react'
import { api, copyText, DOC_MODULE_LABELS, errorMessage, MCP_LEVELS, type DocModuleId, type McpAccessView, type McpLevel } from '../api'
import { Badge, ErrorBox } from '../components'

export const MCP_LEVEL_LABELS: Record<McpLevel, string> = {
  off: '끄기',
  read: '읽기만',
  brief: '읽기 + 작성 지침·검사',
  write: '읽기 + 작성 지침·검사 + 초안 저장',
}

export const MCP_LEVEL_HELP: Record<McpLevel, string> = {
  off: '커넥터 토큰을 두지 않습니다. 바깥 Claude는 아무것도 읽거나 쓰지 못합니다.',
  read: '행사 찾기, 행사 개요(일정·산출물·바뀜), 문서 읽기(표·이름은 표식으로 접어서)만 됩니다. 기본값입니다.',
  brief: '읽기에 더해 앱이 쓰는 작성 지침을 받고, 저장하지 않고 검사만 돌릴 수 있습니다.',
  write: '초안을 저장할 수 있습니다. 문서가 아직 없을 때만 첫 초안이 바로 현재본이 되고, 현재본이 있으면 새 초안으로만 남습니다. 저장 뒤 앱의 검토·재작성을 거칩니다.',
}

function stamp(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}. ${d.getMonth() + 1}. ${d.getDate()}. ${p(d.getHours())}:${p(d.getMinutes())}`
}

function moduleName(id: string): string {
  return DOC_MODULE_LABELS[id as DocModuleId] ?? id
}

export default function McpConnectorCard() {
  const [view, setView] = useState<McpAccessView | null>(null)
  const [pick, setPick] = useState<McpLevel>('read')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const take = (v: McpAccessView) => {
    setView(v)
    setPick(v.level)
  }

  useEffect(() => {
    api
      .getMcpAccess()
      .then(take)
      .catch((e) => setError(errorMessage(e)))
  }, [])

  const apply = useCallback(async (level: McpLevel, done: string) => {
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      take(await api.putMcpAccess(level))
      setMsg(done)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }, [])

  const copy = async (text: string, what: string) => {
    setMsg((await copyText(text)) ? `${what}을(를) 복사했습니다.` : '복사하지 못했습니다. 글을 직접 골라 복사하세요.')
  }

  const revoke = () => {
    if (!window.confirm('커넥터 토큰을 폐기하고 연결을 끊을까요? 데스크톱·Claude Code의 행사도우미 도구가 바로 막힙니다.')) return
    void apply('off', '토큰을 폐기했습니다. 바깥 Claude 연결이 끊겼습니다.')
  }

  return (
    <section className="card" aria-labelledby="s-mcp-h">
      <div className="page-head">
        <h2 id="s-mcp-h">Claude 데스크톱 연결 (MCP)</h2>
        {view && (view.enabled ? <Badge tone="ok">켜짐 · {MCP_LEVEL_LABELS[view.level]}</Badge> : <Badge tone="plain">꺼짐</Badge>)}
      </div>
      <p className="small muted">
        Claude 데스크톱이나 Claude Code 대화창에서 "계획서 초안 써서 저장해 줘"처럼 시킬 수 있게 합니다. 바깥 Claude가 쓴 글은 늘 초안이고,
        채택·내보내기·결재는 이 앱에서 사람이 합니다. 이 칸은 [설정 저장]과 따로 바로 적용됩니다. 행사도우미 앱이 켜져 있어야 연결됩니다.
      </p>
      {error && <ErrorBox message={error} />}
      {!view && !error && <p className="small muted">불러오는 중…</p>}
      {view && (
        <>
          <fieldset className="mcp-levels" disabled={busy}>
            <legend className="small">허용 범위</legend>
            {MCP_LEVELS.map((lv) => (
              <div key={lv}>
                <label className="check">
                  <input type="radio" name="s-mcp-level" value={lv} checked={pick === lv} onChange={() => setPick(lv)} /> {MCP_LEVEL_LABELS[lv]}
                  {lv === view.level && <span className="small muted"> (지금)</span>}
                </label>
                <p className="small muted mcp-level-help">{MCP_LEVEL_HELP[lv]}</p>
              </div>
            ))}
          </fieldset>
          {view.external_modules.length > 0 && (
            <p className="small muted">초안을 받는 문서: {view.external_modules.map(moduleName).join(', ')}</p>
          )}
          <div className="row-gap wrap">
            <button
              type="button"
              disabled={busy || pick === view.level}
              onClick={() =>
                void apply(pick, pick === 'off' ? '연결을 껐습니다.' : `범위를 '${MCP_LEVEL_LABELS[pick]}'(으)로 바꾸고 토큰을 새로 발급했습니다.`)
              }
            >
              {busy ? '적용 중…' : '이 범위로 적용'}
            </button>
            {view.enabled && (
              <>
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={() => void apply(view.level, '토큰을 새로 발급했습니다. 옛 토큰은 더 쓸 수 없습니다.')}
                >
                  토큰 새로 발급
                </button>
                <button type="button" className="secondary" disabled={busy} onClick={revoke}>
                  연결 끊기(토큰 폐기)
                </button>
              </>
            )}
          </div>
          <p className="small muted">
            {view.enabled
              ? `토큰 발급: ${stamp(view.issued_at) || '앱을 켤 때'}. 토큰은 앱을 켤 때마다, 범위를 바꿀 때마다 새로 바뀌며 화면에는 보이지 않습니다.`
              : '지금은 토큰이 없습니다. 범위를 고르고 [이 범위로 적용]을 누르면 발급합니다.'}
            {view.session_file && <> 연결 다리는 이 파일에서 토큰을 읽습니다: <code>{view.session_file}</code></>}
          </p>
          {msg && (
            <p className="small" role="status">
              {msg}
            </p>
          )}

          <details>
            <summary>등록 문구 (한 번만 하면 됩니다)</summary>
            <p className="small muted">
              앱은 Claude 쪽 설정 파일을 고치지 않습니다. 아래 문구를 복사해 직접 넣으세요. 문구에는 비밀값이 없습니다(토큰은 다리가 앱에서 받아 씁니다).
              먼저 백엔드 가상환경에 연결 다리를 설치해야 합니다: <code>pip install -e 'backend[mcp]'</code>
            </p>
            <h3 className="small">Claude 데스크톱</h3>
            <p className="small muted">
              <code>~/Library/Application Support/Claude/claude_desktop_config.json</code>의 <code>mcpServers</code>에 아래 항목을 합친 뒤 데스크톱을 다시 켭니다.
            </p>
            <pre className="code-block">{view.registration.desktop_json}</pre>
            <button type="button" className="secondary small-btn" onClick={() => void copy(view.registration.desktop_json, '데스크톱 설정 조각')}>
              데스크톱 설정 조각 복사
            </button>
            <h3 className="small">Claude Code</h3>
            <pre className="code-block">{view.registration.claude_code}</pre>
            <button type="button" className="secondary small-btn" onClick={() => void copy(view.registration.claude_code, 'claude mcp add 명령')}>
              claude mcp add 명령 복사
            </button>
            <p className="small muted">
              문구의 <code>UOU_EVENT_HELPER_MCP_LEVEL</code>은 다리가 도구 목록에 무엇을 보일지 정합니다(읽기만이면 <code>read</code>, 작성 지침·초안 저장을 허용하면 <code>draft</code>).
              범위를 '읽기만'과 그 위 사이로 바꿨다면 문구를 다시 복사해 등록을 고치세요. 실제로 무엇을 허용할지는 늘 위 범위가 정합니다.
            </p>
          </details>
        </>
      )}
    </section>
  )
}
