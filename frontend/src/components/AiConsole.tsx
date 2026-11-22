// AI 작업 화면 — AI가 정리하는 동안 CLI가 내는 진행(시작·생각하는 중·쓰는 글·마무리)을 보여 주는 상자.
// 서버 JobView.console(app/llm/progress.py)을 그대로 보인다. 글은 이 컴퓨터 화면에만 있고 저장하지 않는다.
// - 진행 중: 펼침(기본). 새 글이 오면 맨 아래로 저절로 내린다 — 위로 올려 읽는 중이면 내리지 않는다.
// - 끝나면 접힌 채 남아 [작업 화면 보기]로 다시 본다.
// AiElapsed는 진행 한 줄 끝에 붙이는 'n초' 표시(매초 갱신).
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { JobView } from '../api'
import {
  CONSOLE_PLACEHOLDER,
  consoleFinished,
  consoleText,
  elapsedSeconds,
  formatElapsed,
  isNearBottom,
} from './aiConsoleLogic'

/** 진행 중이면 매초 다시 그린다 */
function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!running) return
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [running])
  return now
}

/** 진행 한 줄 끝의 경과 시간(' · 12초'). 시작 전·끝난 작업이면 아무것도 보이지 않는다. */
export function AiElapsed({ job }: { job: Pick<JobView, 'state' | 'started_at'> | null | undefined }) {
  const running = !!job && !consoleFinished(job.state)
  const now = useNow(running)
  const secs = running ? elapsedSeconds(job?.started_at, now) : null
  if (secs === null) return null
  return <span className="ai-elapsed small muted"> · {formatElapsed(secs)}</span>
}

export function AiConsole({ job, title }: { job: JobView | null | undefined; title?: string }) {
  const c = job?.console ?? null
  const finished = !!job && consoleFinished(job.state)
  const [open, setOpen] = useState(!finished)
  const preRef = useRef<HTMLPreElement | null>(null)
  const stickRef = useRef(true)
  const jobId = job?.id
  const seq = c?.seq ?? 0
  const text = consoleText(c)

  // 작업이 바뀌면 다시 펼침. 끝나면 접는다(사용자가 다시 펼 수 있다)
  useEffect(() => {
    setOpen(!finished)
    stickRef.current = true
  }, [jobId, finished])

  useLayoutEffect(() => {
    const el = preRef.current
    if (el && open && stickRef.current) el.scrollTop = el.scrollHeight
  }, [seq, open, text])

  if (!job || !c) return null
  if (finished && !text) return null // 끝났는데 남은 글이 없으면 보일 것이 없다

  const waiting = job.state === 'queued' || job.state === 'blocked'
  const label = title ? `AI 작업 화면 — ${title}` : 'AI 작업 화면'
  return (
    <div className={`ai-console${open ? '' : ' closed'}`}>
      <div className="ai-console-head">
        <span className="small">{label}</span>
        <button type="button" className="secondary small-btn" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? '작업 화면 접기' : '작업 화면 보기'}
        </button>
      </div>
      {open && (
        <pre
          ref={preRef}
          className="ai-console-body"
          tabIndex={0}
          aria-label="AI가 지금 하는 일"
          onScroll={(e) => {
            const el = e.currentTarget
            stickRef.current = isNearBottom(el.scrollTop, el.scrollHeight, el.clientHeight)
          }}
        >
          {text ?? (waiting ? '차례를 기다리는 중…' : CONSOLE_PLACEHOLDER)}
        </pre>
      )}
    </div>
  )
}
