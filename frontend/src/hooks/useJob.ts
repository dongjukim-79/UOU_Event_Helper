// 작업 상태 폴링 훅. 202로 받은 JobView.id를 1초마다 GET /api/jobs/{id}로 읽고,
// done·failed·cancelled가 되면 멈춘다. 쓰는 곳: 문서 생성·내보내기·예산 항목 제안·견본 시험·6종 모두 만들기.
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, errorMessage, isJobFinished, type JobView } from '../api'

export const JOB_POLL_MS = 1000
const MAX_NETWORK_RETRIES = 5 // 연결 실패가 이만큼 이어지면 멈추고 오류를 보인다

export interface UseJobOptions {
  /** 끝난 상태(done·failed·cancelled)가 되면 한 번 부른다. 문서 화면은 여기서 getDoc을 다시 읽는다. */
  onFinish?: (job: JobView) => void
  intervalMs?: number
}

export interface UseJobResult {
  job: JobView | null
  /** 폴링 오류(404 = 앱을 다시 시작해 작업이 사라짐 등). 이때 폴링은 멈춘다. */
  error: string | null
  /** 아직 끝나지 않은 작업을 보고 있는가. */
  active: boolean
  /** DELETE /api/jobs/{id}. 서버가 멈출 때까지 최대 10초 기다린다. */
  cancel: () => Promise<void>
  cancelling: boolean
}

/**
 * 작업 하나를 따라간다. jobId가 null이면 쉰다.
 * initial을 주면(202 응답의 JobView, DocView.running_job) 첫 요청 전에 그 상태를 보여 준다.
 * 같은 작업을 다른 곳에서 이미 끝까지 봤다면 onFinish는 끝난 상태를 처음 본 순간 한 번만 불린다.
 */
export function useJob(jobId: string | null | undefined, initial?: JobView | null, opts: UseJobOptions = {}): UseJobResult {
  const [job, setJob] = useState<JobView | null>(initial && initial.id === jobId ? initial : null)
  const [error, setError] = useState<string | null>(null)
  const [cancelling, setCancelling] = useState(false)
  const onFinishRef = useRef(opts.onFinish)
  onFinishRef.current = opts.onFinish
  const interval = opts.intervalMs ?? JOB_POLL_MS
  // 끝난 작업을 다시 알리지 않게 (지금 보는 jobId 기준)
  const finishedRef = useRef<string | null>(null)

  const finish = useCallback((v: JobView) => {
    if (finishedRef.current === v.id) return
    finishedRef.current = v.id
    onFinishRef.current?.(v)
  }, [])

  useEffect(() => {
    if (!jobId) {
      setJob(null)
      setError(null)
      return
    }
    let alive = true
    let timer: ReturnType<typeof setTimeout> | undefined
    let failures = 0
    setError(null)
    setJob((prev) => (prev && prev.id === jobId ? prev : initial && initial.id === jobId ? initial : null))
    finishedRef.current = null

    const tick = async () => {
      try {
        const v = await api.getJob(jobId)
        if (!alive) return
        failures = 0
        setJob(v)
        if (isJobFinished(v)) {
          finish(v)
          return
        }
      } catch (e) {
        if (!alive) return
        // 연결이 잠깐 끊긴 것은 다시 해 본다. 404·403 등은 멈춘다
        if (e instanceof ApiError && e.code === 'network' && ++failures < MAX_NETWORK_RETRIES) {
          timer = setTimeout(tick, interval * failures)
          return
        }
        setError(errorMessage(e))
        return
      }
      timer = setTimeout(tick, interval)
    }

    // 받은 첫 상태가 이미 끝났으면 묻지 않는다
    if (initial && initial.id === jobId && isJobFinished(initial)) {
      finish(initial)
    } else {
      void tick()
    }
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
    }
    // initial은 첫 표시용이라 바뀌어도 다시 시작하지 않는다(의존 목록에서 뺌)
  }, [jobId, interval, finish])

  const cancel = useCallback(async () => {
    if (!jobId) return
    setCancelling(true)
    try {
      const v = await api.cancelJob(jobId)
      setJob(v)
      if (isJobFinished(v)) finish(v)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setCancelling(false)
    }
  }, [jobId, finish])

  const active = !!jobId && !error && !isJobFinished(job)
  return { job, error, active, cancel, cancelling }
}

/**
 * 여러 작업을 한꺼번에 따라간다(6종 모두 만들기). 끝나지 않은 것만 1초마다 읽는다.
 * onFinish는 작업마다 한 번 불린다. 결과는 받은 순서 그대로의 목록.
 */
export function useJobs(
  initial: JobView[],
  opts: UseJobOptions = {},
): { jobs: JobView[]; errors: Record<string, string>; active: boolean; cancelAll: () => Promise<void> } {
  const [jobs, setJobs] = useState<JobView[]>(initial)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const onFinishRef = useRef(opts.onFinish)
  onFinishRef.current = opts.onFinish
  const interval = opts.intervalMs ?? JOB_POLL_MS
  const key = initial.map((j) => j.id).join(',')
  const jobsRef = useRef(jobs)
  jobsRef.current = jobs

  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const notified = new Set<string>()
    const errs: Record<string, string> = {}
    jobsRef.current = initial
    setJobs(initial)
    setErrors({})
    for (const j of initial) {
      if (isJobFinished(j)) {
        notified.add(j.id)
        onFinishRef.current?.(j)
      }
    }

    const tick = async () => {
      const pending = jobsRef.current.filter((j) => !isJobFinished(j) && !errs[j.id])
      if (pending.length === 0) return
      const results = await Promise.all(
        pending.map((j) =>
          api.getJob(j.id).then(
            (v) => ({ id: j.id, v, e: null as string | null }),
            (e: unknown) => ({
              id: j.id,
              v: null,
              e: e instanceof ApiError && e.code === 'network' ? null : errorMessage(e),
            }),
          ),
        ),
      )
      if (!alive) return
      const byId = new Map<string, JobView>()
      for (const r of results) {
        if (r.v) byId.set(r.id, r.v)
        else if (r.e) errs[r.id] = r.e
      }
      const next = jobsRef.current.map((j) => byId.get(j.id) ?? j)
      jobsRef.current = next
      setJobs(next)
      setErrors({ ...errs })
      for (const v of byId.values()) {
        if (isJobFinished(v) && !notified.has(v.id)) {
          notified.add(v.id)
          onFinishRef.current?.(v)
        }
      }
      if (next.some((j) => !isJobFinished(j) && !errs[j.id])) timer = setTimeout(tick, interval)
    }
    timer = setTimeout(tick, 0)
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
    }
    // 목록이 바뀐 것은 key(작업 id 묶음)로 본다
  }, [key, interval])

  const cancelAll = useCallback(async () => {
    const pending = jobsRef.current.filter((j) => !isJobFinished(j))
    // 뒤 문서(선행을 기다리는 것)부터 취소해 선행 실패가 줄줄이 나지 않게 한다
    for (const j of [...pending].reverse()) {
      try {
        await api.cancelJob(j.id)
      } catch {
        /* 다음 폴링이 상태를 보여 준다 */
      }
    }
  }, [])

  const active = jobs.some((j) => !isJobFinished(j) && !errors[j.id])
  return { jobs, errors, active, cancelAll }
}

/**
 * 훅 밖에서 끝날 때까지 기다린다(예: 예산 제안 → 결과 읽기를 한 함수로). signal로 멈출 수 있다.
 * 끝난 JobView를 돌려준다. 중간 상태는 onUpdate로 받는다.
 */
export async function waitForJob(
  jobId: string,
  opts: { signal?: AbortSignal; onUpdate?: (job: JobView) => void; intervalMs?: number } = {},
): Promise<JobView> {
  const interval = opts.intervalMs ?? JOB_POLL_MS
  let failures = 0
  for (;;) {
    if (opts.signal?.aborted) throw new DOMException('중단했습니다', 'AbortError')
    try {
      const v = await api.getJob(jobId)
      failures = 0
      opts.onUpdate?.(v)
      if (isJobFinished(v)) return v
    } catch (e) {
      if (!(e instanceof ApiError && e.code === 'network') || ++failures >= MAX_NETWORK_RETRIES) throw e
    }
    await new Promise<void>((resolve, reject) => {
      const t = setTimeout(resolve, interval * Math.max(1, failures))
      opts.signal?.addEventListener(
        'abort',
        () => {
          clearTimeout(t)
          reject(new DOMException('중단했습니다', 'AbortError'))
        },
        { once: true },
      )
    })
  }
}
