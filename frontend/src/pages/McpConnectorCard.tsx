// 설정 화면 'Claude 데스크톱 연결(MCP)' 카드(docs/mcp-design.md 5-5·9장·12장).
// - 범위(수준) 고르기 → PUT /api/mcp/access. 바꾸면 앱이 커넥터 토큰을 새로 발급하고 session.json을 다시 쓴다(옛 토큰은 바로 403).
// - [연결 열쇠 새로 발급] = 같은 수준으로 다시 PUT(토큰 재발급), [연결 끊기] = off로 PUT(토큰 폐기).
// - 등록 문구(claude_desktop_config.json 조각·claude mcp add 명령)는 보여 주고 복사만 한다. 앱은 사용자 설정 파일을 고치지 않는다
//   (사용자 설정 내용을 받아 합쳐 주는 기능도 두지 않는다 — 안내만 한다).
// - 토큰 값은 서버가 내주지 않는다 — 화면에도, 등록 문구에도, 브라우저 저장소에도 없다(다리가 session.json에서 읽는다).
// [설정 저장]과 따로 [이 범위로 적용]으로 적용된다. 고르기만 하고 적용하지 않았으면 카드가 알리고, 떠날 때 묻는다(useLeaveGuard).
import { useCallback, useEffect, useState } from 'react'
import { api, copyText, DOC_MODULE_LABELS, errorMessage, MCP_LEVELS, type DocModuleId, type McpAccessView, type McpLevel } from '../api'
import { Badge, ErrorBox } from '../components'
import { LeaveGuardDialog, useLeaveGuard } from '../hooks/useLeaveGuard'
import { josa, josaRo } from '../josa'
import { needsReRegister, serversBlock } from './mcpCardLogic'

// 바깥 Claude에게 가는 오류 문구도 이 이름을 그대로 쓴다(backend/mcp_bridge/texts.py LEVEL_LABELS — 시험이 같은지 확인)
export const MCP_LEVEL_LABELS: Record<McpLevel, string> = {
  off: '끄기',
  read: '읽기만',
  brief: '읽기 + 작성 지침·검사',
  write: '읽기 + 작성 지침·검사 + 초안 저장',
}

export const MCP_LEVEL_HELP: Record<McpLevel, string> = {
  off: '연결 열쇠를 두지 않습니다. 바깥 Claude는 아무것도 읽거나 쓰지 못합니다.',
  read: '행사 찾기, 행사 개요(일정·산출물·바뀜), 문서 읽기(표·이름은 표식으로 접어서)만 됩니다. 기본값입니다.',
  brief: '읽기에 더해 앱이 쓰는 작성 지침을 받고, 저장하지 않고 검사만 돌릴 수 있습니다.',
  write: '초안을 저장할 수 있습니다. 문서가 아직 없을 때만 첫 초안이 바로 현재본이 되고, 현재본이 있으면 새 초안으로만 남습니다. 저장 뒤 앱의 검토·재작성을 거칩니다.',
}

const RESTART: Record<McpAccessView['registration']['platform'], string> = {
  mac: '창만 닫으면 안 됩니다. 화면 위 메뉴 막대의 [Claude] → [Claude 종료](또는 Cmd+Q)로 완전히 끈 뒤 다시 켭니다.',
  windows: '창만 닫으면 안 됩니다. 화면 오른쪽 아래 알림 영역의 Claude 아이콘을 오른쪽 클릭해 [종료]로 완전히 끈 뒤 다시 켭니다.',
  linux: '창만 닫지 말고 Claude 데스크톱을 완전히 끈 뒤 다시 켭니다.',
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

export default function McpConnectorCard({ onPendingChange }: { onPendingChange?: (pending: boolean) => void } = {}) {
  const [view, setView] = useState<McpAccessView | null>(null)
  const [pick, setPick] = useState<McpLevel>('read')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  // 'switch' = 읽기만 ↔ 그 위로 바꿈, 'enable' = 꺼져 있던 연결을 다시 켬(예전 등록이 지금 범위와 다를 수 있음)
  const [reRegister, setReRegister] = useState<false | 'switch' | 'enable'>(false)
  const [open, setOpen] = useState(false)

  const pending = view !== null && pick !== view.level
  // 부모(설정 화면)가 onPendingChange로 받으면 부모의 확인 창 하나로 묻는다(창이 두 개 겹치지 않게).
  const guard = useLeaveGuard(pending && !onPendingChange)
  useEffect(() => {
    onPendingChange?.(pending)
  }, [pending, onPendingChange])

  const take = (v: McpAccessView) => {
    setView(v)
    setPick(v.level)
  }

  useEffect(() => {
    api
      .getMcpAccess()
      .then((v) => {
        take(v)
        if (!v.registration.bridge_installed) setOpen(true)
      })
      .catch((e) => setError(errorMessage(e)))
  }, [])

  const apply = useCallback(async (level: McpLevel, done: string, before?: McpLevel) => {
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      take(await api.putMcpAccess(level))
      setMsg(done)
      if (before !== undefined && needsReRegister(before, level)) {
        setReRegister(before === 'off' ? 'enable' : 'switch')
        setOpen(true)
      } else if (level === 'off') {
        setReRegister(false)
      }
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }, [])

  const copy = async (text: string, what: string) => {
    setMsg((await copyText(text)) ? `${what}${josa(what, '을', '를')} 복사했습니다.` : '복사하지 못했습니다. 글을 직접 골라 복사하세요.')
  }

  const revoke = () => {
    if (!window.confirm('연결을 끊을까요? 연결 열쇠를 버려서 데스크톱·Claude Code의 행사도우미 도구가 바로 막힙니다.')) return
    void apply('off', '연결을 끊었습니다. 바깥 Claude는 이제 행사도우미를 읽거나 쓰지 못합니다.')
  }

  const reg = view?.registration

  return (
    <section className="card" aria-labelledby="s-mcp-h">
      <div className="page-head">
        <h2 id="s-mcp-h">Claude 데스크톱 연결 (MCP)</h2>
        {view && (view.enabled ? <Badge tone="ok">켜짐 · {MCP_LEVEL_LABELS[view.level]}</Badge> : <Badge tone="plain">꺼짐</Badge>)}
        {reg && (reg.bridge_installed ? <Badge tone="ok">연결 다리 설치됨</Badge> : <Badge tone="warn">연결 다리 설치 안 됨</Badge>)}
      </div>
      <p className="small muted">
        Claude 데스크톱이나 Claude Code 대화창에서 "계획서 초안 써서 저장해 줘"처럼 시킬 수 있게 합니다. 바깥 Claude가 쓴 글은 늘 초안이고,
        채택·내보내기·결재는 이 앱에서 사람이 합니다. 이 칸은 아래 [설정 저장]으로 저장되지 않습니다 — 범위를 고른 뒤 이 칸의 [이 범위로 적용]을
        눌러야 바뀝니다. 행사도우미 앱이 켜져 있어야 연결됩니다.
      </p>
      {error && <ErrorBox message={error} />}
      {!view && !error && <p className="small muted">불러오는 중…</p>}
      {view && reg && (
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
          {pending && (
            <div className="notice mcp-warn" role="status">
              <strong>아직 적용하지 않았습니다.</strong> 고른 범위: '{MCP_LEVEL_LABELS[pick]}'. [이 범위로 적용]을 눌러야 바뀝니다(지금 적용된
              범위: '{MCP_LEVEL_LABELS[view.level]}').
              {needsReRegister(view.level, pick) && ' 적용한 뒤에는 Claude 데스크톱 등록도 다시 해야 합니다.'}
            </div>
          )}
          <div className="row-gap wrap">
            <button
              type="button"
              disabled={busy || !pending}
              onClick={() =>
                void apply(
                  pick,
                  pick === 'off' ? '연결을 껐습니다.' : `범위를 '${MCP_LEVEL_LABELS[pick]}'${josaRo(MCP_LEVEL_LABELS[pick])} 바꾸고 연결 열쇠를 새로 발급했습니다.`,
                  view.level,
                )
              }
            >
              {busy ? '적용 중…' : '이 범위로 적용'}
            </button>
            {view.enabled && (
              <button type="button" className="secondary" disabled={busy} onClick={revoke}>
                연결 끊기
              </button>
            )}
          </div>
          {view.enabled ? (
            <details className="mcp-advanced">
              <summary className="small">고급 — 연결 열쇠</summary>
              <p className="small muted">
                연결 열쇠 발급: {stamp(view.issued_at) || '앱을 켤 때'}. 열쇠는 앱을 켤 때마다, 범위를 바꿀 때마다 새로 바뀌며 화면에는 보이지
                않습니다. 데스크톱 쪽은 자동으로 새 열쇠를 씁니다. 평소에는 손댈 일이 없습니다.
              </p>
              <button
                type="button"
                className="secondary small-btn"
                disabled={busy}
                onClick={() => void apply(view.level, '연결 열쇠를 새로 발급했습니다. 옛 열쇠는 더 쓸 수 없습니다. 데스크톱 등록은 그대로 두면 됩니다.')}
              >
                연결 열쇠 새로 발급
              </button>
            </details>
          ) : (
            <p className="small muted">지금은 연결이 꺼져 있습니다. 범위를 고르고 [이 범위로 적용]을 누르면 켜집니다.</p>
          )}
          {msg && (
            <p className="small" role="status">
              {msg}
            </p>
          )}
          {reRegister && (
            <div className="notice mcp-warn" role="alert">
              {reRegister === 'switch' ? (
                <>
                  <strong>Claude 데스크톱 등록을 다시 해야 합니다.</strong> 범위를 '읽기만'과 그 위 사이로 바꿔서, 데스크톱에 등록해 둔 항목도 바꿔야
                  새 범위의 도구가 보입니다.
                </>
              ) : (
                <>
                  <strong>Claude 데스크톱 등록을 확인하세요.</strong> 연결을 다시 켰습니다. 아직 등록하지 않았거나, 예전에 등록한 범위가 지금과 다르면
                  ('읽기만' ↔ 그 위) 새 범위의 도구가 보이지 않습니다.
                </>
              )}{' '}
              아래 '등록 문구'의 3단계에서 항목을 다시 복사해 설정 파일의 uou-event-helper 항목과 바꿔 넣고, 저장한 뒤 Claude
              데스크톱을 다시 켭니다. {RESTART[reg.platform]}
              <div className="notice-actions">
                <button type="button" className="secondary small-btn" onClick={() => setReRegister(false)}>
                  다시 등록했습니다
                </button>
              </div>
            </div>
          )}

          <details open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
            <summary>등록 문구 (처음 한 번, 그리고 범위를 '읽기만'과 그 위 사이로 바꿀 때 다시)</summary>
            <p className="small muted">
              앱은 Claude 쪽 설정 파일을 고치지 않습니다. 아래 순서대로 직접 넣으세요. 문구에는 비밀값이 없습니다(열쇠는 연결 다리가 앱에서 받아 씁니다).
            </p>
            <ol className="small mcp-steps">
              <li>
                <strong>연결 다리 설치</strong>{' '}
                {reg.bridge_installed ? (
                  <Badge tone="ok">설치됨 — 건너뛰세요</Badge>
                ) : (
                  <Badge tone="warn">설치 안 됨 — 먼저 하세요</Badge>
                )}
                <p className="muted">
                  {reg.platform === 'windows' ? 'PowerShell' : '터미널'} 창을 열고 아래 한 줄을 그대로 붙여 넣어 실행합니다. 어느 폴더에서 실행해도
                  됩니다(이 PC의 행사도우미 폴더 위치가 들어 있습니다). 끝나면 이 화면을 새로 고쳐 '설치됨'이 보이는지 확인하세요.
                </p>
                <pre className="code-block">{reg.install_command}</pre>
                <button type="button" className="secondary small-btn" onClick={() => void copy(reg.install_command, '설치 명령')}>
                  설치 명령 복사
                </button>
              </li>
              <li>
                <strong>Claude 데스크톱 설정 파일 열기</strong>
                <p className="muted">
                  Claude 데스크톱에서 [설정] → [개발자] → [설정 편집]을 누르면 파일이 있는 폴더가 열립니다(영어 화면이면 Settings → Developer → Edit
                  Config). 그 안의 claude_desktop_config.json을 메모장·텍스트 편집기로 엽니다. 파일 위치: <code>{reg.desktop_config_path}</code>
                </p>
              </li>
              <li>
                <strong>파일 내용에 따라 하나만 고릅니다</strong>
                <p className="muted">
                  (가) 파일이 없거나 비어 있으면 — 아래 내용 전체를 그대로 붙여 넣습니다.
                </p>
                <pre className="code-block">{reg.desktop_json}</pre>
                <button type="button" className="secondary small-btn" onClick={() => void copy(reg.desktop_json, '데스크톱 설정 파일 전체')}>
                  데스크톱 설정 조각 복사
                </button>
                <p className="muted">
                  (나) 파일에 이미 "mcpServers"가 있으면(다른 커넥터가 등록돼 있으면) — 파일 전체를 바꾸지 말고, "mcpServers": {'{'} … {'}'} 괄호 안의 마지막
                  항목 바로 뒤에 아래 한 항목만 더합니다. 바로 앞 항목의 닫는 괄호 {'}'} 뒤에 쉼표(,)를 꼭 붙이세요. 이미 "uou-event-helper" 항목이 있으면
                  그 항목을 지우고 이것으로 바꿔 넣습니다.
                </p>
                <pre className="code-block">{reg.desktop_entry}</pre>
                <button type="button" className="secondary small-btn" onClick={() => void copy(reg.desktop_entry, '더할 항목')}>
                  더할 항목만 복사
                </button>
                <p className="muted">
                  (다) 파일에 다른 설정만 있고 "mcpServers"가 없으면 — 맨 처음 여는 괄호 {'{'} 바로 다음 줄에 아래 묶음을 넣습니다(끝의 쉼표까지).
                </p>
                <pre className="code-block">{serversBlock(reg.desktop_entry)}</pre>
                <button type="button" className="secondary small-btn" onClick={() => void copy(serversBlock(reg.desktop_entry), '더할 묶음')}>
                  더할 묶음 복사
                </button>
              </li>
              <li>
                <strong>저장하고 Claude 데스크톱을 완전히 껐다 켜기</strong>
                <p className="muted">{RESTART[reg.platform]}</p>
              </li>
              <li>
                <strong>확인</strong>
                <p className="muted">
                  새 대화창 입력칸 아래의 도구(커넥터) 목록에 uou-event-helper가 보이면 성공입니다. 데스크톱이 설정 파일 오류를 알리면 붙여 넣은 자리의
                  쉼표·괄호를 확인하세요. 다른 커넥터까지 안 보이면 같은 원인입니다.
                </p>
              </li>
            </ol>
            <h3 className="small">Claude Code를 쓴다면</h3>
            <p className="small muted">터미널에서 아래 한 줄을 실행합니다(1단계 설치는 똑같이 먼저 필요합니다).</p>
            <pre className="code-block">{reg.claude_code}</pre>
            <button type="button" className="secondary small-btn" onClick={() => void copy(reg.claude_code, 'claude mcp add 명령')}>
              claude mcp add 명령 복사
            </button>
            <p className="small muted">
              등록 문구는 지금 범위에 맞춰 바뀝니다({reg.bridge_level === 'read' ? '읽기 전용 도구만' : '작성 지침·검사·초안 저장 도구까지'} 보이게).
              실제로 무엇을 허용할지는 늘 위 허용 범위가 정합니다.
            </p>
          </details>
        </>
      )}
      {!onPendingChange && <LeaveGuardDialog guard={guard} saveLabel="이 범위로 적용" what="아직 적용하지 않은 연결 범위 선택" />}
    </section>
  )
}
