// 저장하지 않은 고침이 있을 때 창 닫기(beforeunload)와 앱 안 링크(#/…) 이동을 붙잡는 공용 훅.
// 쓰는 법: const guard = useLeaveGuard(dirty); ... <LeaveGuardDialog guard={guard} saveLabel="입력 저장" />
// 링크가 아닌 이동(navigate 직접 호출)은 guard.request(to)로 넘기면 같은 확인을 거친다.
import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ConfirmDialog } from '../pages/stage5/common'
import { leaveTarget } from '../pages/stage5/eventPageLogic'
import { josa } from '../josa'

export type LeaveGuard = {
  pending: string | null
  stay: () => void
  leave: () => void
  request: (to: string) => void
}

export function useLeaveGuard(dirty: boolean): LeaveGuard {
  const navigate = useNavigate()
  const [pending, setPending] = useState<string | null>(null)
  useEffect(() => {
    if (!dirty) return
    const h = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [dirty])
  useEffect(() => {
    if (!dirty) return
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
      const a = e.target instanceof Element ? e.target.closest('a') : null
      if (!a) return
      const to = leaveTarget(a.getAttribute('href'), a.getAttribute('target'), a.hasAttribute('download'), window.location.hash)
      if (!to) return
      e.preventDefault()
      e.stopPropagation()
      setPending(to)
    }
    document.addEventListener('click', onClick, true)
    return () => document.removeEventListener('click', onClick, true)
  }, [dirty])
  const request = useCallback(
    (to: string) => {
      if (dirty) setPending(to)
      else navigate(to)
    },
    [dirty, navigate],
  )
  return {
    pending,
    stay: useCallback(() => setPending(null), []),
    leave: () => {
      const to = pending
      setPending(null)
      if (to) navigate(to)
    },
    request,
  }
}

/** 남아서 누를 단추를 '[가]', '[가]와 [나]', '[가], [나]와 [다]'처럼 잇는다(조사는 마지막 단추 이름 받침으로). */
export function joinButtons(labels: string[]): string {
  const b = labels.map((l) => `[${l}]`)
  if (b.length <= 1) return b.join('')
  const prev = labels[labels.length - 2]
  return `${b.slice(0, -2).map((x) => `${x}, `).join('')}${b[b.length - 2]}${josa(prev, '과', '와')} ${b[b.length - 1]}`
}

// 떠나기 확인 창 단추 이름 — 모든 화면이 같은 말을 쓴다
export const LEAVE_LABEL = '저장하지 않고 떠나기'
export const STAY_LABEL = '이 화면에 머물기'

/** saveLabel: 남아서 누를 단추 이름. 둘 이상이면 배열로 주면 '[가]와 [나]를 누르면'으로 모두 안내한다. */
export function LeaveGuardDialog({ guard, saveLabel, what = '고친 내용' }: { guard: LeaveGuard; saveLabel: string | string[]; what?: string }) {
  const labels = (Array.isArray(saveLabel) ? saveLabel : [saveLabel]).filter(Boolean)
  const last = labels[labels.length - 1] ?? ''
  return (
    <ConfirmDialog
      open={guard.pending !== null}
      title="저장하지 않은 고침이 있습니다"
      confirmLabel={LEAVE_LABEL}
      cancelLabel={STAY_LABEL}
      danger
      onConfirm={guard.leave}
      onCancel={guard.stay}
    >
      <p className="small">
        이 화면을 떠나면 {what}
        {josa(what, '이', '가')} 사라집니다. 이 화면에 머물러 {joinButtons(labels)}
        {josa(last, '을', '를')} 누르면 지킬 수 있습니다.
      </p>
    </ConfirmDialog>
  )
}
