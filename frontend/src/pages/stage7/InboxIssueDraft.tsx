// 요청함 — 채택한 요청·묶음의 이슈 초안(docs/stage7-design.md 3-3-6·5-3, S13, 화면 갈래 A).
// - 앱은 본문 초안만 짓고 사람이 올린다. 앱은 gh를 실행하지 않고 GitHub에 접속하지 않는다
// - 게이트를 초안을 지을 때와 [본문 복사]·[초안 파일 저장] 직전 두 번 돌린다(고친 제목·본문으로). 걸리면 막고 위치를 보인다
// - [gh 명령 복사]는 고정 문자열 + 저장한 파일 경로만 담는다(AI·동료 글을 명령줄에 넣지 않음)
// - 명단·동료 사전 밖의 일반 인명은 형태로 찾지 못한다 — '사람 이름이 없는지 확인' 체크를 거쳐야 복사·저장한다
import { useEffect, useState } from 'react'
import { api, copyText, type IssueDraft, type IssueSavedFiles, type IssueTarget } from '../../api'
import { Badge } from '../../components'
import { CopyButton } from '../stage3/common'
import { HitList, Stage7Error } from './common'

const COMMAND_LABELS: Record<string, string> = {
  posix: 'gh 명령(맥·리눅스 터미널)',
  powershell: 'gh 명령(윈도우 PowerShell)',
  web: '브라우저 작성 화면으로 열기(--web)',
}

export function IssueDraftPanel({ target, id, onClose }: { target: IssueTarget; id: string; onClose: () => void }) {
  const [draft, setDraft] = useState<IssueDraft | null>(null)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [namesChecked, setNamesChecked] = useState(false)
  const [busy, setBusy] = useState<'load' | 'check' | 'copy' | 'save' | null>('load')
  const [error, setError] = useState<unknown>(null)
  const [copied, setCopied] = useState<boolean | null>(null)
  const [saved, setSaved] = useState<IssueSavedFiles | null>(null)

  useEffect(() => {
    let live = true
    setBusy('load')
    setError(null)
    setSaved(null)
    setNamesChecked(false)
    ;(target === 'item' ? api.getItemIssueDraft(id) : api.getGroupIssueDraft(id))
      .then((d) => {
        if (!live) return
        setDraft(d)
        setTitle(d.title)
        setBody(d.body)
      })
      .catch((e) => live && setError(e))
      .finally(() => live && setBusy(null))
    return () => {
      live = false
    }
  }, [target, id])

  const edited = !!draft && (title !== draft.title || body !== draft.body)

  /** 두 번째 게이트 — 고친 제목·본문으로. 통과한 초안을 돌려준다(막히면 null). */
  const recheck = async (): Promise<IssueDraft | null> => {
    if (!draft) return null
    const d = await api.checkIssueDraft(draft.id, { target, title, body })
    setDraft(d)
    setTitle(d.title)
    setBody(d.body)
    return d.blocked ? null : d
  }

  const run = async (kind: 'check' | 'copy' | 'save') => {
    setBusy(kind)
    setError(null)
    setCopied(null)
    try {
      if (kind === 'save') {
        const d = await recheck()
        if (!d) return
        setSaved(await api.saveIssueDraftFiles(d.id, { target, title: d.title, body: d.body }))
      } else {
        const d = await recheck()
        if (kind === 'copy' && d) setCopied(await copyText(d.body))
      }
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="s7ib-draft" role="region" aria-label="이슈 초안">
      <div className="page-head">
        <h3>이슈 초안 — {target === 'item' ? '요청' : '묶음'} {id}</h3>
        <button type="button" className="secondary small-btn" onClick={onClose}>
          닫기
        </button>
      </div>
      {busy === 'load' && <p className="small muted">초안을 짓는 중…</p>}
      {draft && (
        <>
          <div className="s7-status small">
            {draft.blocked ? <Badge tone="danger">게이트에 걸림 — 복사·저장 안 됨</Badge> : <Badge tone="ok">게이트 통과</Badge>}
            <span>라벨 {draft.label}</span>
            <span>저장소 {draft.repo ?? '설정에 없음'}</span>
            {draft.issue_no != null && <Badge tone="warn">이미 이슈 #{draft.issue_no} 있음</Badge>}
            {draft.member_ids.length > 1 && <span>요청 {draft.member_ids.length}건</span>}
          </div>
          <HitList hits={draft.hits} />
          <label className="s7-field">
            <span className="small">제목</span>
            <input type="text" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label className="s7-field" style={{ maxWidth: 'none' }}>
            <span className="small">본문(요약만 — 원문 아님)</span>
            <textarea rows={12} value={body} onChange={(e) => setBody(e.target.value)} />
          </label>
          {edited && <p className="small warn-text">고친 내용은 [다시 검사]·[본문 복사]·[초안 파일 저장] 때 게이트를 다시 지납니다.</p>}
          <label className="check s7fr-check small">
            <input type="checkbox" checked={namesChecked} onChange={(e) => setNamesChecked(e.target.checked)} /> 제목·본문에 사람 이름·연락처·실제 행사명이 없는지 직접 확인했습니다(일반 인명은 앱이 찾지 못합니다)
          </label>
          <div className="row-gap wrap">
            <button type="button" className="secondary" disabled={busy !== null} onClick={() => void run('check')}>
              {busy === 'check' ? '검사하는 중…' : '다시 검사'}
            </button>
            <button type="button" className="secondary" disabled={busy !== null || !namesChecked} onClick={() => void run('copy')}>
              {busy === 'copy' ? '검사하는 중…' : copied === true ? '본문 복사됨' : copied === false ? '복사 못 함' : '본문 복사'}
            </button>
            <button type="button" disabled={busy !== null || !namesChecked || !draft.repo} onClick={() => void run('save')}>
              {busy === 'save' ? '저장하는 중…' : '초안 파일 저장'}
            </button>
          </div>
          {!draft.repo && <p className="small muted">이슈 저장소(owner/repo)를 설정의 '요청함(관리자)' 칸에 넣으면 파일 저장과 gh 명령을 쓸 수 있습니다.</p>}
          {saved && (
            <div className="s7ib-result small">
              <p>
                <Badge tone="ok">저장함</Badge> 제목 <code>{saved.title_path}</code> · 본문 <code>{saved.body_path}</code>
              </p>
              <p className="muted">앱은 이슈를 올리지 않습니다. 아래 명령을 복사해 터미널에서 직접 실행하세요(명령에는 저장한 파일 경로만 들어 있습니다). 올린 뒤 이슈 번호를 적고 상태를 '채택'으로 두세요.</p>
              {Object.entries(saved.commands).map(([k, cmd]) => (
                <div key={k}>
                  <span>{COMMAND_LABELS[k] ?? k}</span> <CopyButton label="명령 복사" getText={() => cmd} />
                  <code className="s7ib-cmd">{cmd}</code>
                </div>
              ))}
            </div>
          )}
        </>
      )}
      {error ? <Stage7Error error={error} what="이슈 초안" /> : null}
    </div>
  )
}
