// 설정 화면의 '참석자 페이지(웹 앱)' 칸(stage5-design 2-4·7-3 1). 설정 화면(SettingsPage)과
// 설치 안내 화면(/settings/attendee-pages)이 함께 쓴다. 저장은 PUT /api/attendee-pages/settings 하나로 따로 한다.
// - 웹 앱 주소(/exec만)·계정 종류·고지 연락처·분당 제출 상한·삭제 트리거
// - 관리 열쇠: 저장 여부, [관리 열쇠 만들기]·[회전]·[기존 열쇠 넣기]
//   원문은 만들기 응답에 한 번만 온다. 이 부품 상태에만 잠깐 두고 [복사했고 지우기]·화면 떠남·10분 경과에 지운다.
//   localStorage·주소·console에 남기지 않고, 다시 보여 주는 API도 없다.
// - [스크립트 복사](Code.gs·Page.html·appsscript.json)와 판 표시, [연결 시험] 결과 표(WebappCheck)
// - 담당 부서 확인 기록: 개인정보 처리 확인 1건(질문 3), 전자서명부 증빙 인정은 재원 구분별 목록(질문 17)
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  errorMessage,
  DEFAULT_ATTENDEE_PAGE_SETTINGS,
  FUNDING_KINDS,
  isWebappKeyError,
  WEBAPP_ACCOUNT_KIND_LABELS,
  WEBAPP_ACCOUNT_KINDS,
  type AckRecord,
  type AttendeePageSettings,
  type EvidenceAck,
  type FundingKind,
  type ScriptView,
  type WebappAccountKind,
  type WebappCheck,
  type WebappKeyStatus,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { ATTENDEE_SETTINGS_PATH, ConfirmDialog, CopyButton, FindingList } from './common'

/** 열쇠 원문을 화면에 두는 최대 시간(복사하지 않고 자리를 떠나도 지워지게). */
export const KEY_SHOW_MS = 10 * 60 * 1000

function todayIso(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** 주소 형식 미리 보기(서버가 다시 본다: /exec만, /dev 거절). */
export function webappUrlHint(url: string): string | null {
  const u = url.trim()
  if (!u) return null
  if (!/^https:\/\/script\.google\.com\//.test(u)) return 'https://script.google.com/… 로 시작하는 웹 앱 주소를 넣으세요.'
  if (/\/dev\/?$/.test(u)) return '/dev 주소는 편집자만 열립니다. 배포 화면의 /exec 주소를 넣으세요.'
  if (!/\/exec\/?$/.test(u)) return '주소는 /exec로 끝나야 합니다.'
  return null
}

// ---- 관리 열쇠 ------------------------------------------------------------------------------

/**
 * 관리 열쇠 칸. 만든 직후 한 번만 원문을 보이고 지운다. 회전은 영향(개인 링크가 살아 있는 행사·접수 중 페이지)을 보인 뒤.
 * onChanged는 저장 여부가 바뀌면 부른다(연결 시험을 다시 하게).
 */
export function WebappKeyPanel({ onChanged }: { onChanged?: () => void }) {
  const [status, setStatus] = useState<WebappKeyStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // 한 번만 보이는 원문. 이 상태 밖으로 내보내지 않는다
  const [shownKey, setShownKey] = useState<string | null>(null)
  const [shownMessage, setShownMessage] = useState('')
  const [rotateOpen, setRotateOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [importValue, setImportValue] = useState('')
  const [importResult, setImportResult] = useState<WebappCheck | null>(null)
  const [importSaved, setImportSaved] = useState(true)
  // 이미 열쇠가 있는데 다른 값을 넣으려 할 때 확인(원래 열쇠는 다시 볼 수 없다)
  const [replaceOpen, setReplaceOpen] = useState(false)

  const load = useCallback(async () => {
    try {
      setStatus(await api.webappKeyStatus())
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [])
  useEffect(() => {
    void load()
  }, [load])

  // 열쇠는 일정 시간이 지나면 화면에서 지운다(다시 볼 방법은 새로 만들기뿐)
  useEffect(() => {
    if (!shownKey) return
    const t = setTimeout(() => {
      setShownKey(null)
      setShownMessage('')
    }, KEY_SHOW_MS)
    return () => clearTimeout(t)
  }, [shownKey])

  const create = async (rotate: boolean) => {
    setBusy(true)
    setError(null)
    setImportResult(null)
    try {
      const r = await api.createWebappKey({ rotate })
      setShownKey(r.key)
      setShownMessage(r.message)
      setStatus(r.status)
      setRotateOpen(false)
      onChanged?.()
    } catch (e) {
      if (isWebappKeyError(e)) {
        // 그사이 다른 창에서 만들었다 — 회전 확인으로 넘긴다
        await load()
        setRotateOpen(true)
      }
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const doImport = async (replace = false) => {
    if (status?.saved && !replace) {
      setReplaceOpen(true) // 덮어쓰기 전에 확인
      return
    }
    const value = importValue
    setImportValue('') // 입력 칸에서 바로 지운다
    setReplaceOpen(false)
    setBusy(true)
    setError(null)
    try {
      const r = await api.importWebappKey(value, replace)
      setImportResult(r.check)
      setImportSaved(r.saved)
      setImportOpen(false)
      await load()
      onChanged?.()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const clearShown = () => {
    setShownKey(null)
    setShownMessage('')
  }

  return (
    <div className="s5-key" aria-label="관리 열쇠">
      <p className="small">
        관리 열쇠{' '}
        {status === null ? (
          <span className="muted">확인 중…</span>
        ) : status.saved ? (
          <Badge tone="ok">보안 저장소에 있음</Badge>
        ) : (
          <Badge tone="warn">없음</Badge>
        )}
      </p>
      <p className="small muted">
        관리 열쇠는 이 PC의 보안 저장소에만 있고, 앱 화면·설정 파일에는 남지 않습니다. 열쇠를 스크립트 속성 <code>ADMIN_KEY</code>에 넣기 전에는 웹 앱이
        모든 관리 요청(가져오기·삭제·설정 올리기)을 거부합니다.
      </p>

      {shownKey && (
        <div className="s5-key-once" role="alert">
          <p className="small">
            <strong>이 화면에서 한 번만 보입니다.</strong> {shownMessage}
          </p>
          <input readOnly value={shownKey} aria-label="새 관리 열쇠" autoComplete="off" spellCheck={false} onFocus={(e) => e.currentTarget.select()} />
          <div className="row-gap wrap">
            <CopyButton label="열쇠 복사" getText={() => shownKey} className="small-btn" />
            <button type="button" className="secondary small-btn" onClick={clearShown}>
              붙여 넣었습니다 — 화면에서 지우기
            </button>
          </div>
          <p className="small muted">복사하지 않고 이 화면을 떠나거나 10분이 지나면 지워집니다. 다시 보려면 열쇠를 새로 만들어야 합니다.</p>
        </div>
      )}

      <div className="row-gap wrap">
        {status && !status.saved && (
          <button type="button" disabled={busy} onClick={() => void create(false)}>
            관리 열쇠 만들기
          </button>
        )}
        {status?.saved && (
          <button type="button" className="secondary" disabled={busy} onClick={() => setRotateOpen(true)}>
            열쇠 회전(새로 만들기)
          </button>
        )}
        <button type="button" className="secondary" disabled={busy} onClick={() => setImportOpen((v) => !v)} aria-expanded={importOpen}>
          기존 열쇠 넣기
        </button>
      </div>

      {importOpen && (
        <form
          className="s5-key-import"
          onSubmit={(e) => {
            e.preventDefault()
            void doImport()
          }}
        >
          <label className="small">
            스크립트 속성 ADMIN_KEY 값(PC 교체·인수인계 때)
            <input
              type="password"
              value={importValue}
              onChange={(e) => setImportValue(e.target.value)}
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <div className="row-gap wrap">
            <button type="submit" disabled={busy || !importValue.trim()}>
              {busy ? '넣는 중…' : '넣고 연결 시험'}
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setImportValue('')
                setImportOpen(false)
              }}
            >
              취소
            </button>
          </div>
        </form>
      )}

      {importResult && (
        <div>
          <p className="small">
            {importSaved
              ? '열쇠를 넣었습니다. 연결 시험 결과:'
              : '웹 앱이 넣은 열쇠를 받지 않아 저장하지 않았습니다(원래 열쇠를 그대로 둠). 스크립트 속성 ADMIN_KEY 값을 다시 확인하세요. 연결 시험 결과:'}
          </p>
          <WebappCheckTable check={importResult} />
        </div>
      )}

      {error && <ErrorBox message={error} />}

      <ConfirmDialog
        open={replaceOpen}
        title="저장된 관리 열쇠를 바꿀까요?"
        confirmLabel="연결 시험 뒤 바꾸기"
        danger
        busy={busy}
        onConfirm={() => void doImport(true)}
        onCancel={() => setReplaceOpen(false)}
      >
        <p>
          이미 보안 저장소에 관리 열쇠가 있습니다. 원래 열쇠는 다시 볼 수 없어서, 틀린 값으로 바꾸면 되돌릴 수 없습니다. 개인 서명 링크가 살아 있는 행사{' '}
          <strong>{status?.live_personal_events ?? 0}건</strong>, 접수 중인 페이지 <strong>{status?.open_pages ?? 0}건</strong>에 영향이 있습니다.
        </p>
        <p className="small">넣은 값으로 먼저 웹 앱 연결 시험을 하고, 웹 앱이 그 열쇠를 받을 때만 바꿉니다.</p>
      </ConfirmDialog>

      <ConfirmDialog
        open={rotateOpen}
        title="관리 열쇠를 바꿀까요?"
        confirmLabel="새 열쇠 만들기"
        danger
        busy={busy}
        onConfirm={() => void create(true)}
        onCancel={() => setRotateOpen(false)}
      >
        <p>
          개인 서명 링크가 살아 있는 행사 <strong>{status?.live_personal_events ?? 0}건</strong>, 접수 중인 페이지{' '}
          <strong>{status?.open_pages ?? 0}건</strong>에 영향이 있습니다.
        </p>
        <ul className="small">
          <li>이미 보낸 모든 개인 서명 링크가 한꺼번에 무효가 됩니다 — 공용 QR·종이 서명부로 대체하거나 링크를 다시 보내세요.</li>
          <li>바꾸기 전 신청과 뒤 재제출이 같은 사람으로 잡히지 않습니다.</li>
          <li>새 열쇠를 스크립트 속성 ADMIN_KEY에 붙여 넣기 전까지 가져오기·삭제가 거부됩니다.</li>
          <li>담당자가 바뀌는 인수인계라면 계정 비밀번호·2단계 인증 기기도 함께 바꾸세요.</li>
        </ul>
      </ConfirmDialog>
    </div>
  )
}

// ---- 스크립트 복사 ---------------------------------------------------------------------------

/** [스크립트 복사] — 파일 3개를 하나씩 복사. 원문에 비밀이 없다. 판(script_version·page_version)을 보인다. */
export function ScriptCopyPanel() {
  const [script, setScript] = useState<ScriptView | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    api
      .attendeePagesScript()
      .then((s) => alive && setScript(s))
      .catch((e) => alive && setError(errorMessage(e)))
    return () => {
      alive = false
    }
  }, [])
  if (error) return <ErrorBox message={error} />
  if (!script) return <p className="small muted">스크립트를 읽는 중…</p>
  return (
    <div>
      <p className="small">
        스크립트 판 <Badge tone="info">{script.script_version}</Badge> · 페이지 판 <Badge tone="info">{script.page_version}</Badge>
      </p>
      <div className="row-gap wrap">
        {Object.keys(script.files).map((name) => (
          <CopyButton key={name} label={`${name} 복사`} getText={() => script.files[name]} />
        ))}
      </div>
      <p className="small muted">
        Apps Script 편집기 <strong>프로젝트 설정(톱니) → &lsquo;편집기에 appsscript.json 매니페스트 파일 표시&rsquo;</strong>를 먼저 켜야 appsscript.json이
        보입니다. 세 파일을 붙여 넣고 저장한 뒤 새 버전으로 배포하세요.
      </p>
    </div>
  )
}

// ---- 연결 시험 ------------------------------------------------------------------------------

function ok(v: boolean | null | undefined, yes = '맞음', no = '다름'): ReactNode {
  if (v === null || v === undefined) return <span className="muted">확인 못 함</span>
  return v ? <Badge tone="ok">{yes}</Badge> : <Badge tone="danger">{no}</Badge>
}

const URL_KIND_TEXT: Record<WebappCheck['url_kind'], string> = {
  exec: '웹 앱 /exec 주소',
  workspace: 'Workspace 도메인 주소',
  dev: '/dev 주소(편집자만 열림)',
  other: '웹 앱 주소가 아님',
  none: '주소 없음',
}

const ACCESS_TEXT: Record<NonNullable<WebappCheck['access']>, string> = {
  ok: 'JSON 응답',
  login_required: '로그인 화면 — 액세스를 "모든 사용자"로 배포하세요',
  not_json: 'JSON이 아님',
  error: '오류',
}

/** WebappCheck 결과 표(2-4 걸음 6: 형식·도달·접근·열쇠·판·시간대·트리거). */
export function WebappCheckTable({ check }: { check: WebappCheck }) {
  return (
    <div className="table-wrap">
      <table className="s5-check-table">
        <tbody>
          <tr>
            <td>주소 형식</td>
            <td>{check.url_kind === 'exec' ? <Badge tone="ok">{URL_KIND_TEXT.exec}</Badge> : <Badge tone="warn">{URL_KIND_TEXT[check.url_kind]}</Badge>}</td>
          </tr>
          <tr>
            <td>관리 열쇠</td>
            <td>{check.key_saved ? <Badge tone="ok">저장됨</Badge> : <Badge tone="warn">없음</Badge>}</td>
          </tr>
          <tr>
            <td>도달</td>
            <td>{ok(check.reachable, '닿음', '닿지 않음')}</td>
          </tr>
          <tr>
            <td>접근</td>
            <td>{check.access ? (check.access === 'ok' ? <Badge tone="ok">{ACCESS_TEXT.ok}</Badge> : <Badge tone="danger">{ACCESS_TEXT[check.access]}</Badge>) : <span className="muted">확인 못 함</span>}</td>
          </tr>
          <tr>
            <td>스크립트 판</td>
            <td>
              {check.script_version ?? '—'} / 필요 {check.expected_version}{' '}
              {check.script_version !== null && (check.script_version === check.expected_version ? <Badge tone="ok">맞음</Badge> : <Badge tone="danger">갱신 필요</Badge>)}
            </td>
          </tr>
          <tr>
            <td>페이지 판</td>
            <td>
              {check.page_version ?? '—'} / 필요 {check.expected_page_version}{' '}
              {check.page_version !== null &&
                (check.page_version === check.expected_page_version ? <Badge tone="ok">맞음</Badge> : <Badge tone="danger">갱신 필요</Badge>)}
            </td>
          </tr>
          <tr>
            <td>Code.gs 내용</td>
            <td>{ok(check.code_sha_ok)}</td>
          </tr>
          <tr>
            <td>Page.html 내용</td>
            <td>{ok(check.page_sha_ok)} <span className="small muted">(정보)</span></td>
          </tr>
          <tr>
            <td>시간대 Asia/Seoul</td>
            <td>{ok(check.timezone_ok)}</td>
          </tr>
          <tr>
            <td>삭제 트리거</td>
            <td>{ok(check.trigger_installed, '켜짐', '꺼짐')}</td>
          </tr>
        </tbody>
      </table>
      {check.findings.length > 0 && <FindingList findings={check.findings} />}
    </div>
  )
}

/** [연결 시험] 단추와 결과 표. */
export function WebappCheckPanel({
  refreshKey = 0,
  disabled = false,
  disabledNote = '주소를 저장한 뒤 시험하세요.',
}: {
  refreshKey?: number
  disabled?: boolean
  disabledNote?: string
}) {
  const [check, setCheck] = useState<WebappCheck | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // 열쇠·주소가 바뀌면 옛 결과를 지운다(다시 눌러 보게)
  useEffect(() => {
    setCheck(null)
  }, [refreshKey])
  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      setCheck(await api.attendeePagesCheck())
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div>
      <button type="button" className="secondary" disabled={busy || disabled} onClick={() => void run()}>
        {busy ? '시험 중…' : '연결 시험'}
      </button>
      {disabled && <span className="small muted"> {disabledNote}</span>}
      {error && <ErrorBox message={error} />}
      {check && <WebappCheckTable check={check} />}
    </div>
  )
}

// ---- 확인 기록 -------------------------------------------------------------------------------

function AckFields({
  ack,
  onChange,
  idBase,
}: {
  ack: AckRecord
  onChange: (a: AckRecord) => void
  idBase: string
}) {
  return (
    <>
      <label htmlFor={`${idBase}-dept`} className="small">
        확인 부서
        <input id={`${idBase}-dept`} value={ack.dept} placeholder="예: 개인정보 담당 부서" onChange={(e) => onChange({ ...ack, dept: e.target.value })} />
      </label>
      <label htmlFor={`${idBase}-on`} className="small">
        확인 날짜
        <input id={`${idBase}-on`} type="date" value={ack.on} onChange={(e) => onChange({ ...ack, on: e.target.value })} />
      </label>
      <label htmlFor={`${idBase}-note`} className="small">
        회신 요지·조건
        <input id={`${idBase}-note`} value={ack.note} onChange={(e) => onChange({ ...ack, note: e.target.value })} />
      </label>
    </>
  )
}

/** 개인정보 처리 확인 기록 1건(질문 3). 없으면 모집·전자서명 [접수 열기] 때마다 경고 대화가 뜬다. 사람 이름은 적지 않는다. */
export function PrivacyAckEditor({ value, onChange }: { value: AckRecord | null; onChange: (v: AckRecord | null) => void }) {
  if (!value) {
    return (
      <div>
        <p className="small">
          <Badge tone="warn">확인 기록 없음</Badge> 확인 전에도 페이지를 열 수 있지만, [접수 열기] 때마다 경고가 뜨고 그 페이지 기록에 &lsquo;확인 전 운영&rsquo;이
          남습니다. 만족도(익명)는 경고가 없습니다.
        </p>
        <button type="button" className="secondary small-btn" onClick={() => onChange({ dept: '', on: todayIso(), note: '' })}>
          확인 기록 적기
        </button>
      </div>
    )
  }
  return (
    <div className="s5-ack-row no-kind">
      <AckFields ack={value} onChange={onChange} idBase="s5-privacy-ack" />
      <button type="button" className="secondary small-btn" onClick={() => onChange(null)}>
        기록 지우기
      </button>
    </div>
  )
}

/** 전자서명부 증빙 인정 확인 — 재원 구분별 목록(질문 17). 확인이 있는 재원 구분의 행사에만 [지출 증빙으로 씀]이 열린다. */
export function EvidenceAcksEditor({ value, onChange }: { value: EvidenceAck[]; onChange: (v: EvidenceAck[]) => void }) {
  const used = new Set(value.map((a) => a.funding_kind))
  const free = FUNDING_KINDS.filter((k) => !used.has(k))
  const set = (i: number, a: EvidenceAck) => onChange(value.map((x, j) => (j === i ? a : x)))
  return (
    <div>
      {value.length === 0 && (
        <p className="small muted">
          아직 확인 기록이 없습니다. 그동안 전자서명은 &lsquo;출석 확인용&rsquo;으로만 열리고, 지출 증빙은 종이 서명부가 맡습니다(질문 18).
        </p>
      )}
      {value.map((a, i) => (
        <div key={a.funding_kind} className="s5-ack-row">
          <label className="small" htmlFor={`s5-ev-kind-${i}`}>
            재원 구분
            <select
              id={`s5-ev-kind-${i}`}
              value={a.funding_kind}
              onChange={(e) => set(i, { ...a, funding_kind: e.target.value as FundingKind })}
            >
              {FUNDING_KINDS.filter((k) => k === a.funding_kind || !used.has(k)).map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
          </label>
          <AckFields ack={a.ack} onChange={(ack) => set(i, { ...a, ack })} idBase={`s5-ev-${i}`} />
          <button type="button" className="secondary small-btn" onClick={() => onChange(value.filter((_, j) => j !== i))}>
            빼기
          </button>
        </div>
      ))}
      {free.length > 0 && (
        <button
          type="button"
          className="secondary small-btn"
          onClick={() => onChange([...value, { funding_kind: free[0], ack: { dept: '', on: todayIso(), note: '' } }])}
        >
          재원 구분 확인 더하기
        </button>
      )}
    </div>
  )
}

// ---- 카드 전체 -----------------------------------------------------------------------------

function ackFilled(a: AckRecord | null): boolean {
  return !a || (a.dept.trim() !== '' && /^\d{4}-\d{2}-\d{2}$/.test(a.on))
}

/**
 * 설정 화면 '참석자 페이지(웹 앱)' 칸. value는 서버에 저장된 attendee_pages(옛 서버면 undefined),
 * onSaved는 저장 응답으로 부른다 — 설정 화면은 자기 draft·view에도 넣어 [설정 저장]이 옛 값으로 덮지 않게 한다.
 */
export default function WebappSettingsCard({
  value,
  onSaved,
  showGuideLink = true,
}: {
  value: AttendeePageSettings | undefined
  onSaved: (s: AttendeePageSettings) => void
  showGuideLink?: boolean
}) {
  const base = value ?? DEFAULT_ATTENDEE_PAGE_SETTINGS
  const [draft, setDraft] = useState<AttendeePageSettings>(base)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [savedNote, setSavedNote] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const baseJson = JSON.stringify(base)
  useEffect(() => {
    setDraft(JSON.parse(baseJson) as AttendeePageSettings)
  }, [baseJson])

  const dirty = JSON.stringify(draft) !== baseJson
  const set = (patch: Partial<AttendeePageSettings>) => {
    setSavedNote(false)
    setDraft({ ...draft, ...patch })
  }
  const urlHint = webappUrlHint(draft.webapp_url ?? '')
  const acksOk = ackFilled(draft.privacy_ack) && draft.esign_evidence_acks.every((a) => ackFilled(a.ack))

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      const s = await api.saveAttendeePageSettings({
        ...draft,
        webapp_url: draft.webapp_url?.trim() ? draft.webapp_url.trim() : null,
      })
      onSaved(s)
      setDraft(s)
      setSavedNote(true)
      setRefreshKey((k) => k + 1)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="s5-webapp-h">
      <div className="page-head">
        <h2 id="s5-webapp-h">참석자 페이지(웹 앱)</h2>
        {showGuideLink && (
          <Link className="button secondary small-btn" to={ATTENDEE_SETTINGS_PATH}>
            설치 안내 열기
          </Link>
        )}
      </div>
      <p className="small muted">
        모집 신청·전자서명·만족도 페이지는 부서 업무 전용 gmail 계정에 한 번 배포한 Google Apps Script 웹 앱이 받습니다. 응답은 사람이 [가져오기]를 누를 때만
        이 PC로 옵니다.
      </p>
      <InfoBox>
        이 스프레드시트와 스크립트는 <strong>누구와도 공유하지 않습니다(편집자·뷰어 0명)</strong>. 공유받은 사람은 관리 열쇠와 모든 응답·서명을 볼 수 있습니다.
      </InfoBox>

      <h3>스크립트</h3>
      <ScriptCopyPanel />

      <h3>관리 열쇠</h3>
      <WebappKeyPanel onChanged={() => setRefreshKey((k) => k + 1)} />

      <h3>웹 앱</h3>
      <label htmlFor="s5-webapp-url">
        웹 앱 주소(배포 화면의 …/exec)
        <input
          id="s5-webapp-url"
          value={draft.webapp_url ?? ''}
          placeholder="https://script.google.com/macros/s/…/exec"
          onChange={(e) => set({ webapp_url: e.target.value || null })}
          spellCheck={false}
          autoComplete="off"
        />
      </label>
      {urlHint && <p className="small warn-text">{urlHint}</p>}
      <p className="small muted">배포 액세스는 &lsquo;모든 사용자&rsquo;여야 합니다. &lsquo;Google 계정이 있는 모든 사용자&rsquo;를 고르면 참석자에게 로그인 화면이 뜹니다.</p>
      <label htmlFor="s5-account-kind">
        배포 계정 종류
        <select
          id="s5-account-kind"
          value={draft.account_kind ?? ''}
          onChange={(e) => set({ account_kind: (e.target.value || null) as WebappAccountKind | null })}
        >
          <option value="">고르지 않음</option>
          {WEBAPP_ACCOUNT_KINDS.map((k) => (
            <option key={k} value={k}>
              {WEBAPP_ACCOUNT_KIND_LABELS[k]}
            </option>
          ))}
        </select>
      </label>
      <label htmlFor="s5-google-contact">
        국외 보관 고지 — 이전받는 자 연락처
        <input
          id="s5-google-contact"
          value={draft.google_contact}
          placeholder="구글 개인정보 문의처(확인해 넣으세요)"
          onChange={(e) => set({ google_contact: e.target.value })}
        />
      </label>
      {!draft.google_contact.trim() && <p className="small warn-text">비어 있으면 모집·전자서명 페이지를 올릴 수 없습니다(고지 항목 누락).</p>}
      <div className="row-gap wrap">
        <label htmlFor="s5-rate" className="small">
          분당 제출 상한
          <input
            id="s5-rate"
            type="number"
            min={1}
            max={600}
            value={draft.rate_per_min}
            onChange={(e) => set({ rate_per_min: Math.min(600, Math.max(1, Number(e.target.value) || 1)) })}
          />
        </label>
        <label className="small s5-check">
          <input type="checkbox" checked={draft.purge_trigger} onChange={(e) => set({ purge_trigger: e.target.checked })} /> 매일 트리거로 삭제 기한 지키기
        </label>
      </div>

      <h3>연결 시험</h3>
      {/* 연결 시험은 저장된 주소로 한다 — 주소 칸을 고친 채 누르면 옛 주소 결과가 보이므로 저장 전에는 막는다 */}
      <WebappCheckPanel
        refreshKey={refreshKey}
        disabled={!base.webapp_url || (draft.webapp_url ?? '').trim() !== (base.webapp_url ?? '').trim()}
        disabledNote={base.webapp_url ? '주소를 바꿨습니다 — 저장한 뒤 새 주소로 시험하세요.' : '주소를 저장한 뒤 시험하세요.'}
      />

      <h3>담당 부서 확인 기록</h3>
      <p className="small">개인정보 처리 확인</p>
      <PrivacyAckEditor value={draft.privacy_ack} onChange={(v) => set({ privacy_ack: v })} />
      <p className="small">전자서명부 지출 증빙 인정(재원 구분별)</p>
      <EvidenceAcksEditor value={draft.esign_evidence_acks} onChange={(v) => set({ esign_evidence_acks: v })} />
      {!acksOk && <p className="small warn-text">확인 기록에는 부서와 날짜가 있어야 합니다.</p>}

      {error && <ErrorBox message={error} />}
      <div className="row-gap wrap">
        <button type="button" disabled={busy || !dirty || !acksOk} onClick={() => void save()}>
          {busy ? '저장 중…' : '참석자 페이지 설정 저장'}
        </button>
        {dirty && (
          <button type="button" className="secondary" disabled={busy} onClick={() => setDraft(base)}>
            되돌리기
          </button>
        )}
        {savedNote && !dirty && (
          <span className="small" role="status">
            저장했습니다.
          </span>
        )}
      </div>
    </section>
  )
}
