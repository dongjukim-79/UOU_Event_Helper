// 4단계 홍보물 화면 공용 부품(stage4-design 7-3). 화면 갈래 A(포스터)와 B(현수막·표시판·슬라이드)가 함께 쓴다.
// - 머리·3열 배치는 3단계 부품(Stage3Page·Stage3Columns)을 그대로 쓴다(같은 학교 디자인·375px 규칙)
// - 작업 진행(usePromoJob·PromoJobLine): 202 JobView 또는 PromoView.running_job을 1초 폴링, 끝나면 다시 읽기
// - 썸네일(PromoThumb)·PNG 미리보기(PngPreview)·PDF 새 창 링크·내려받기 단추·파일 목록
// - 검사 결과 목록(PromoFindingsPanel — 오류·주의·정보 3수준)·바뀜 띠·탭
// AI가 쓴 HTML은 어떤 경우에도 화면에 띄우지 않는다(질문 33): 프레임이나 HTML 직접 주입을 쓰지 않고
// (test_stage4_frontend_contract가 막는다), 미리보기는 서버가 그린 PNG(<img>)와 PDF(새 창)만 쓴다. HTML 파일은 downloadFile()로 받기만 한다.
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import {
  downloadFile,
  errorMessage,
  isModuleClosed,
  promoFileUrl,
  promoFormatLabel,
  type Finding,
  type JobView,
  type PromoExport,
  type PromoModule,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { useJob } from '../../hooks/useJob'
import { JobLine, formatStamp } from '../stage3/common'
import '../stage3/stage3.css'
import './stage4.css'

// 3단계 공용 부품을 같은 이름으로 다시 내보낸다(화면 갈래는 이 파일 하나만 가져다 쓴다).
export { CopyButton, Stage3Columns as PromoColumns, Stage3Page as PromoShell, useLoad, useModule } from '../stage3/common'
export type { LoadState } from '../stage3/common'

// ---- 불러오기 오류 ---------------------------------------------------------------------

/** 불러오기 오류. 404 not_found면 '아직 열리지 않은 기능'으로 풀어 쓴다. */
export function PromoLoadError({ error, onRetry, what = '이 화면' }: { error: unknown; onRetry?: () => void; what?: string }) {
  if (isModuleClosed(error)) {
    return (
      <InfoBox>
        {what}은(는) 아직 열리지 않은 기능이거나 행사를 찾을 수 없습니다. 4단계 홍보물 모듈은 앱 관리자가 연 뒤에 쓸 수 있습니다.
      </InfoBox>
    )
  }
  return (
    <ErrorBox message={errorMessage(error)}>
      {onRetry && (
        <button type="button" className="secondary" onClick={onRetry}>
          다시 불러오기
        </button>
      )}
    </ErrorBox>
  )
}

// ---- 작업 ----------------------------------------------------------------------------

export interface PromoJobState {
  job: JobView | null
  error: string | null
  /** 아직 끝나지 않은 작업을 보고 있는가(시안 만들기·출력 단추를 막는다). */
  active: boolean
  cancel: () => Promise<void>
  cancelling: boolean
  /** 202로 받은 작업을 따라가기 시작한다. */
  start: (job: JobView) => void
}

/**
 * 홍보물 작업(kind promo — 시안·말로 고치기·판형 시안·출력) 따라가기. 화면을 열 때 PromoView.running_job이 있으면
 * 그것을 이어 본다. 끝나면(done·failed·cancelled) onFinish를 한 번 부른다 — 화면은 거기서 다시 읽는다.
 * 취소하면 서버는 렌더가 판형 경계에서 멈출 때까지 기다리고, 끝난 시안은 남긴다(7-4).
 */
export function usePromoJob(running: JobView | null | undefined, onFinish?: (job: JobView) => void): PromoJobState {
  const [current, setCurrent] = useState<JobView | null>(running ?? null)
  // 다시 읽은 화면에 새 작업이 보이면 그것을 따라간다(다른 창에서 시작한 작업 포함)
  useEffect(() => {
    if (running && running.id !== current?.id) setCurrent(running)
    // current는 비교용으로만 읽는다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running?.id])
  const { job, error, active, cancel, cancelling } = useJob(current?.id ?? null, current, { onFinish })
  const start = useCallback((j: JobView) => setCurrent(j), [])
  return { job, error, active, cancel, cancelling, start }
}

/** 작업 진행 한 줄 + [중지]. */
/** 끝난 시안 작업의 '일부 실패' 걸음 문구(promo/generate.PARTIAL_PREFIX). 아니면 null. */
export const PARTIAL_PREFIX = '일부 실패: '
export function partialFailure(job: JobView | null | undefined): string | null {
  if (!job || job.state !== 'done' || !job.step || !job.step.startsWith(PARTIAL_PREFIX)) return null
  return job.step.slice(PARTIAL_PREFIX.length)
}

export function PromoJobLine({ state }: { state: PromoJobState }) {
  const partial = partialFailure(state.job)
  return (
    <>
      <JobLine
        job={state.job}
        error={state.error}
        onCancel={() => void state.cancel()}
        cancelling={state.cancelling}
        cancelLabel="중지"
      />
      {partial && (
        <p className="small error-text" role="status">
          일부 시안을 만들지 못했습니다: {partial}
        </p>
      )}
    </>
  )
}

// ---- 검사 ---------------------------------------------------------------------------

export function countPromoFindings(findings: Finding[]): { errors: number; cautions: number; infos: number } {
  let errors = 0
  let cautions = 0
  let infos = 0
  for (const f of findings) {
    if (f.level === '오류') errors++
    else if (f.level === '정보') infos++
    else cautions++
  }
  return { errors, cautions, infos }
}

/** 오류·주의·정보 개수 배지. 오류·주의가 없으면 '검사 이상 없음'. */
export function PromoFindingCounts({ findings, okText = '검사 이상 없음' }: { findings: Finding[]; okText?: string }) {
  const { errors, cautions, infos } = countPromoFindings(findings)
  return (
    <>
      {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
      {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
      {infos > 0 && <Badge tone="plain">정보 {infos}</Badge>}
      {errors === 0 && cautions === 0 && <Badge tone="ok">{okText}</Badge>}
    </>
  )
}

/** 시안 하나의 검사 수(PromoVariant.summary: {'오류': n, '주의': n, '정보': n}). */
export function SummaryBadges({ summary }: { summary: Record<string, number> }) {
  const e = summary['오류'] ?? 0
  const c = summary['주의'] ?? 0
  return (
    <span className="row-gap wrap small">
      {e > 0 && <Badge tone="danger">오류 {e}</Badge>}
      {c > 0 && <Badge tone="warn">주의 {c}</Badge>}
      {e === 0 && c === 0 && <Badge tone="ok">이상 없음</Badge>}
    </span>
  )
}

const LEVEL_ORDER: Record<string, number> = { 오류: 0, 주의: 1, 정보: 2 }

/** 오른쪽 검사 판(6장). 오류 → 주의 → 정보 순, 같은 수준 안에서는 받은 순서. */
export function PromoFindingsPanel({
  findings,
  title = '검사',
  empty = '걸린 것이 없습니다.',
  headingId = 'p4-findings-h',
}: {
  findings: Finding[]
  title?: string
  empty?: string
  headingId?: string
}) {
  const sorted = findings
    .map((f, i) => [f, i] as const)
    .sort(([a, i], [b, j]) => (LEVEL_ORDER[a.level] ?? 1) - (LEVEL_ORDER[b.level] ?? 1) || i - j)
    .map(([f]) => f)
  return (
    <section className="card" aria-labelledby={headingId}>
      <h2 id={headingId}>{title}</h2>
      <div className="s3-badges">
        <PromoFindingCounts findings={findings} />
      </div>
      {sorted.length === 0 ? (
        <p className="small muted">{empty}</p>
      ) : (
        <ul className="s3-findings">
          {sorted.map((f, i) => (
            <li key={`${f.kind}-${i}`} className={f.level === '오류' ? 'err' : f.level === '정보' ? 'info' : undefined}>
              <span className="small">
                {f.level === '오류' ? (
                  <Badge tone="danger">오류</Badge>
                ) : f.level === '정보' ? (
                  <Badge tone="plain">정보</Badge>
                ) : (
                  <Badge tone="warn">주의</Badge>
                )}{' '}
                <strong>{f.kind}</strong>
              </span>
              <p className="small">{f.message}</p>
              {f.excerpt && <p className="small muted">{f.excerpt}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// ---- 탭 ------------------------------------------------------------------------------

/** 가운데 판 탭. 고른 탭의 내용은 부르는 쪽이 role="tabpanel"로 그린다(id = `${idBase}-panel`). */
export function PromoTabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
  idBase,
}: {
  tabs: ReadonlyArray<{ id: T; label: string }>
  value: T
  onChange: (id: T) => void
  label: string
  idBase: string
}) {
  return (
    <div className="p4-tabs" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          className="p4-tab"
          id={`${idBase}-tab-${t.id}`}
          aria-selected={value === t.id}
          aria-controls={`${idBase}-panel`}
          onClick={() => onChange(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  )
}

// ---- 그림 -----------------------------------------------------------------------------

/** 썸네일(서버 PNG). 없거나 못 읽으면 '썸네일 없음' 자리. chosen이면 테두리로(글자 배지도 부르는 쪽이 함께 단다). */
export function PromoThumb({ src, alt, chosen = false, width }: { src: string | null; alt: string; chosen?: boolean; width?: number }) {
  const [broken, setBroken] = useState(false)
  useEffect(() => setBroken(false), [src])
  if (!src || broken) {
    return <div className={`p4-thumb missing${chosen ? ' chosen' : ''}`}>썸네일 없음</div>
  }
  return (
    <div className={`p4-thumb${chosen ? ' chosen' : ''}`}>
      <img src={src} alt={alt} width={width} loading="lazy" onError={() => setBroken(true)} />
    </div>
  )
}

/**
 * PNG 미리보기(판형별·장별). src는 promoFileUrl(…, inline=true) 또는 slidesPageUrl·promoThumbUrl.
 * [크게 보기]는 같은 PNG를 새 창으로 연다.
 */
export function PngPreview({ src, alt, caption }: { src: string | null; alt: string; caption?: ReactNode }) {
  return (
    <figure className="p4-preview">
      <PromoThumb src={src} alt={alt} />
      {(caption || src) && (
        <figcaption className="small">
          {caption}
          {src && (
            <a href={src} target="_blank" rel="noopener noreferrer">
              크게 보기
            </a>
          )}
        </figcaption>
      )}
    </figure>
  )
}

/** PDF를 새 창(브라우저 PDF 보기)으로 여는 링크. 서버가 inline으로 주는 것은 PDF·PNG뿐이다. */
export function PdfOpenLink({ eventId, module, file, label = 'PDF 보기' }: { eventId: string; module: PromoModule; file: string; label?: string }) {
  return (
    <a className="button secondary small-btn" href={promoFileUrl(eventId, module, file, true)} target="_blank" rel="noopener noreferrer">
      {label}
    </a>
  )
}

/** 출력 파일 내려받기 단추(HTML·zip·txt 포함 — 받기만 하고 화면에 띄우지 않는다). */
export function DownloadButton({ url, name, label = '내려받기' }: { url: string; name: string; label?: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <>
      <button
        type="button"
        className="secondary small-btn"
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          setError(null)
          try {
            await downloadFile(url, name)
          } catch (e) {
            setError(errorMessage(e))
          } finally {
            setBusy(false)
          }
        }}
      >
        {busy ? '받는 중…' : label}
      </button>
      {error && <span className="small error-text">{error}</span>}
    </>
  )
}

const FORMAT_NAMES: Record<string, string> = { pdf: 'PDF', png: 'PNG', html: 'HTML', zip: '묶음(zip)', txt: '글(txt)' }

/** 출력 파일 목록(최근 것 먼저). PDF는 [PDF 보기]도 함께. */
export function PromoFileList({ eventId, module, files, empty = '아직 출력한 파일이 없습니다.' }: { eventId: string; module: PromoModule; files: PromoExport[]; empty?: string }) {
  if (files.length === 0) return <p className="small muted">{empty}</p>
  const sorted = [...files].sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0))
  return (
    <ul className="p4-files">
      {sorted.map((f) => (
        <li key={f.file}>
          <Badge tone="plain">{FORMAT_NAMES[f.format] ?? f.format}</Badge>
          <span className="small name">
            {f.format_id ? `${promoFormatLabel(f.format_id)} · ` : ''}
            {f.file}
          </span>
          <span className="small muted">{formatStamp(f.at)}</span>
          {f.format === 'pdf' && <PdfOpenLink eventId={eventId} module={module} file={f.file} />}
          <DownloadButton url={promoFileUrl(eventId, module, f.file)} name={f.file} />
          {f.warnings.length > 0 && <span className="small warn-text">{f.warnings.join(' · ')}</span>}
        </li>
      ))}
    </ul>
  )
}

// ---- 화면 폭 ---------------------------------------------------------------------------

/** 넓은 화면인가(861px 이상). 좁은 화면은 보기 전용(HTML 고치기·품목표 편집은 넓은 화면, 7-3 4). */
export function useWideScreen(): boolean {
  const query = '(min-width: 861px)'
  const [wide, setWide] = useState(() => (typeof window === 'undefined' || !window.matchMedia ? true : window.matchMedia(query).matches))
  useEffect(() => {
    if (!window.matchMedia) return
    const mq = window.matchMedia(query)
    const on = () => setWide(mq.matches)
    on()
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return wide
}

// ---- 빈 페이지 자리 ---------------------------------------------------------------------

/**
 * 화면 갈래가 채우기 전의 자리. 무엇이 들어올지와 쓸 API 함수를 적어 둔다(사용자에게도 '준비 중'으로 보인다).
 * 화면을 구현하면 이 부품을 지운다.
 */
export function PromoPlaceholder({ title, items, apis }: { title: string; items: string[]; apis?: string[] }) {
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
