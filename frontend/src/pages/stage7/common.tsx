// 7단계 화면 공용 부품(docs/stage7-design.md 6-3). 화면 갈래 A(기능 요청 탭·요청함)와 B(회고·결과보고·지난 회고 카드)가 함께 쓴다.
// - 글자로만 그리기(S18): AI 요약·요청 원문·사람 입력은 PlainText로 — HTML 해석·자동 링크 없음
// - 한 번만 보이는 비밀(요청함 관리 열쇠·동료 '요청 받는 곳 코드'): useOnceSecret·OnceSecretBox.
//   부품 상태에만 잠깐 두고 [복사했고 지우기]·화면 떠남·10분 경과에 지운다. 브라우저 저장소·주소·console에 두지 않는다
// - 검사에 걸린 곳(HitList), 7단계 오류 코드 풀이(Stage7Error), 작업 따라가기(useStage7Job), 자리(Stage7Placeholder)
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  ApiError,
  errorMessage,
  gateHitsOf,
  isModuleClosed,
  precheckOf,
  type FRHit,
  type JobView,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { useJob } from '../../hooks/useJob'
import { CopyButton, JobLine } from '../stage3/common'
import './stage7.css'

/** 한 번만 보이는 비밀을 화면에 두는 최대 시간(5단계 KEY_SHOW_MS와 같다). */
export const SECRET_SHOW_MS = 10 * 60 * 1000

// ---- 글자로만 그리기 ----------------------------------------------------------------------

/**
 * AI 글·요청 원문·사람 입력을 글자로만 그린다(S18). React가 이스케이프하고, 줄바꿈만 살린다.
 * dangerouslySetInnerHTML·마크다운 해석·자동 링크를 쓰지 않는다.
 */
export function PlainText({ text, className, empty = '—' }: { text: string | null | undefined; className?: string; empty?: string }) {
  const t = text ?? ''
  return <span className={`s7-plain${className ? ` ${className}` : ''}`}>{t === '' ? empty : t}</span>
}

// ---- 한 번만 보이는 비밀 --------------------------------------------------------------------

export interface OnceSecret {
  value: string | null
  message: string
  /** 만들기 응답에서 받은 값을 넣는다(이 부품 상태에만). */
  show: (value: string, message?: string) => void
  clear: () => void
}

/** 관리 열쇠·요청 받는 곳 코드 원문을 잠깐 둔다. 일정 시간이 지나거나 부품이 사라지면 지운다. */
export function useOnceSecret(ms: number = SECRET_SHOW_MS): OnceSecret {
  const [value, setValue] = useState<string | null>(null)
  const [message, setMessage] = useState('')
  const clear = useCallback(() => {
    setValue(null)
    setMessage('')
  }, [])
  const show = useCallback((v: string, m = '') => {
    setValue(v)
    setMessage(m)
  }, [])
  useEffect(() => {
    if (!value) return
    const t = setTimeout(clear, ms)
    return () => clearTimeout(t)
  }, [value, ms, clear])
  return { value, message, show, clear }
}

/** 원문을 한 번 보이는 띠 — [복사]·[복사했고 지우기]. 다시 보여 주는 API는 없다. */
export function OnceSecretBox({ secret, label }: { secret: OnceSecret; label: string }) {
  if (!secret.value) return null
  const v = secret.value
  return (
    <div className="s7-secret" role="group" aria-label={label}>
      <p className="small">
        <strong>이 화면에서 한 번만 보입니다.</strong> {secret.message}
      </p>
      <input readOnly value={v} aria-label={label} autoComplete="off" spellCheck={false} onFocus={(e) => e.currentTarget.select()} />
      <div className="row-gap wrap">
        <CopyButton label="복사" getText={() => v} />
        <button type="button" className="small-btn" onClick={secret.clear}>
          복사했고 지우기
        </button>
      </div>
    </div>
  )
}

// ---- 검사에 걸린 곳 ------------------------------------------------------------------------

const HIT_LEVEL_LABEL: Record<FRHit['level'], string> = { block: '막음', warn: '확인' }

/** 보내기 전 검사·요청함 게이트에 걸린 곳. excerpt(앞뒤 몇 글자)는 이 PC 화면에만, 글자로만 그린다. */
export function HitList({ hits, empty }: { hits: FRHit[]; empty?: string }) {
  if (hits.length === 0) return empty ? <p className="small muted">{empty}</p> : null
  return (
    <ul className="s7-hits">
      {hits.map((h, i) => (
        <li key={`${h.field}-${h.start}-${h.end}-${i}`}>
          <Badge tone={h.level === 'block' ? 'danger' : 'warn'}>{HIT_LEVEL_LABEL[h.level]}</Badge> <span>{h.kind}</span>
          {h.field !== 'text' && <span className="small muted"> · {h.field}</span>}
          {h.excerpt && (
            <>
              {' '}
              <PlainText className="small s7-excerpt" text={h.excerpt} />
            </>
          )}
          {h.replace_with && <span className="small muted"> → {h.replace_with}(으)로 바꿔 보냄</span>}
        </li>
      ))}
    </ul>
  )
}

// ---- 오류 ---------------------------------------------------------------------------------

/** 7단계 오류 코드별 덧붙임 안내(서버 문구 뒤). 값은 넣지 않는다. */
const CODE_HELP: Partial<Record<string, ReactNode>> = {
  inbox_key: (
    <>
      이 PC에 요청함 관리 열쇠가 없습니다. 관리자 PC라면 <Link to="/requests/admin">요청함</Link>의 설치 안내에서 열쇠를 만들거나 넣으세요.
    </>
  ),
  inbox_url: (
    <>
      요청함 주소(…/exec)를 <Link to="/settings">설정</Link>의 요청함 칸에 먼저 넣으세요.
    </>
  ),
  frsubmit_key: <>관리자에게 새 '요청 받는 곳 코드'를 받아 다시 연결하세요.</>,
  frinbox_version: <>요청함 스크립트를 새 원본으로 다시 붙여 넣고 배포하세요.</>,
  provider: (
    <>
      AI 공급자가 정해져 있어야 합니다. <Link to="/settings">설정</Link> &gt; 모델 공급자에서 전역 기본을 고르세요.
    </>
  ),
  conflict: <>다른 창에서 먼저 저장했습니다. 다시 불러온 뒤 고치세요.</>,
}

/** 7단계 동작 오류. 닫힌 모듈(404)은 안내로, 검사·게이트(hits)는 위치 목록과 함께. */
export function Stage7Error({ error, onRetry, what = '이 화면' }: { error: unknown; onRetry?: () => void; what?: string }) {
  if (!error) return null
  if (isModuleClosed(error)) {
    return (
      <InfoBox>
        {what}은(는) 아직 열리지 않은 기능이거나 찾을 수 없습니다. 7단계 모듈은 설정의 '미리 써 보기 모듈'에서 이 PC에만 열 수 있습니다.
      </InfoBox>
    )
  }
  const code = error instanceof ApiError ? error.code : null
  const hits = gateHitsOf(error) ?? precheckOf(error)?.hits ?? null
  return (
    <ErrorBox message={errorMessage(error)}>
      {code && CODE_HELP[code] && <p className="small">{CODE_HELP[code]}</p>}
      {hits && hits.length > 0 && <HitList hits={hits} />}
      {onRetry && (
        <button type="button" className="secondary" onClick={onRetry}>
          다시 시도
        </button>
      )}
    </ErrorBox>
  )
}

// ---- 작업 ---------------------------------------------------------------------------------

export interface Stage7JobState {
  job: JobView | null
  error: string | null
  active: boolean
  cancel: () => Promise<void>
  cancelling: boolean
  /** 202로 받은 JobView를 따라가기 시작한다. */
  start: (j: JobView) => void
}

/**
 * 회고 제안(kind retro)·요청 분석(kind feedback, @global) 작업 따라가기. 진행은 GET /api/jobs/{id}(1초).
 * 끝나면 onFinish를 한 번 — 화면은 거기서 결과(getRetro·getInboxReport)를 다시 읽는다.
 */
export function useStage7Job(onFinish?: (job: JobView) => void): Stage7JobState {
  const [current, setCurrent] = useState<JobView | null>(null)
  const { job, error, active, cancel, cancelling } = useJob(current?.id ?? null, current, { onFinish })
  const start = useCallback((j: JobView) => setCurrent(j), [])
  return { job, error, active, cancel, cancelling, start }
}

/** 작업 진행 한 줄 + [중지]. 요청 분석은 'n/N 분석'이 step에 온다. */
export function Stage7JobLine({ state, cancelLabel = '중지' }: { state: Stage7JobState; cancelLabel?: string }) {
  return (
    <JobLine job={state.job} error={state.error} onCancel={() => void state.cancel()} cancelling={state.cancelling} cancelLabel={cancelLabel} />
  )
}

// ---- 빈 페이지 자리 ---------------------------------------------------------------------------

/**
 * 화면 갈래가 채우기 전의 자리. 무엇이 들어올지와 쓸 api 함수를 적어 둔다(사용자에게도 '준비 중'으로 보인다).
 * 화면을 구현하면 이 부품을 지운다.
 */
export function Stage7Placeholder({ title, items, apis }: { title: string; items: string[]; apis?: string[] }) {
  return (
    <section className="card s3-placeholder" aria-label={`${title} 준비 중`}>
      <p>
        <Badge tone="plain">준비 중</Badge> {title} — 이 부분은 아직 만드는 중입니다.
      </p>
      <ul className="small muted">
        {items.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
      {apis && apis.length > 0 && <p className="small muted">쓸 API: {apis.join(', ')}</p>}
    </section>
  )
}

/** 날짜·시각 한 줄(서울 시각, 초 없음). 없으면 '—'. */
export function formatAt(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleString('ko-KR', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}
