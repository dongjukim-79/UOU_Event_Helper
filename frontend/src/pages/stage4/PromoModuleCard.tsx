// 행사 화면의 4단계 홍보물 모듈 카드(stage4-design 7-3 1). ModuleView.screen === 'promo'면 EventPage가 이 카드를 쓴다.
// 쓰는 행사에서 열린 모듈이면 화면 응답을 한 번 읽어 대표 썸네일(서버 PNG)·오류·주의 수를 띄운다. '바뀜'은 산출물 목록의
// 바뀜 항목(cardText) 그대로다.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  isPromoModule,
  latestPromoExport,
  moduleScreenPath,
  promoFileUrl,
  promoThumbUrl,
  slidesPageUrl,
  type ArtifactView,
  type Finding,
  type ModuleView,
  type PromoView,
} from '../../api'
import { Badge } from '../../components'
import { cardText } from '../../components/changeLogic'
import { formatDateKo } from '../../format'
import { PromoThumb, countPromoFindings } from './common'

interface Summary {
  findings: Finding[]
  thumb: string | null // 대표 그림(서버 PNG)
  lines: string[]
  status: string | null
}

function statusCounts(statuses: string[]): string {
  const by = new Map<string, number>()
  for (const s of statuses) by.set(s, (by.get(s) ?? 0) + 1)
  return Array.from(by, ([s, n]) => `${s} ${n}`).join(' · ')
}

async function loadSummary(eventId: string, module: string): Promise<Summary | null> {
  if (!isPromoModule(module)) return null
  const base = (v: PromoView<unknown>) => ({
    findings: v.findings,
    running: !!v.running_job,
  })
  switch (module) {
    case 'poster': {
      const v = await api.getPoster(eventId)
      const b = base(v)
      return {
        findings: b.findings,
        thumb: v.chosen_variant ? promoThumbUrl(eventId, 'poster', v.chosen_variant) : null,
        lines: v.variants.length ? [`시안 ${v.variants.length}개${v.chosen_variant ? ' · 대표 고름' : ''}`] : [],
        status: b.running ? '작업 중' : v.chosen_variant ? '대표 시안' : null,
      }
    }
    case 'banner': {
      const v = await api.getBanner(eventId)
      const b = base(v)
      const items = v.inputs.items
      const pinned = items.find((it) => it.variant_id)
      return {
        findings: b.findings,
        thumb: pinned?.variant_id ? promoThumbUrl(eventId, 'banner', pinned.variant_id) : null,
        lines: items.length ? [`품목 ${items.length}개`, statusCounts(items.map((it) => it.status))] : [],
        status: b.running ? '작업 중' : items.length ? `${items.length}개` : null,
      }
    }
    case 'signage': {
      const v = await api.getSignage(eventId)
      const b = base(v)
      const png = latestPromoExport(v.files, 'png')
      return {
        findings: b.findings,
        thumb: png ? promoFileUrl(eventId, 'signage', png.file, true) : null,
        lines: v.inputs.items.length ? [`${v.inputs.items.length}장`] : [],
        status: b.running ? '작업 중' : latestPromoExport(v.files, 'pdf') ? '출력함' : null,
      }
    }
    case 'slides': {
      const v = await api.getSlides(eventId)
      const b = base(v)
      const first = v.pages.find((p) => p.png)
      return {
        findings: b.findings,
        thumb: first ? slidesPageUrl(eventId, first.n) : null,
        lines: v.pages.length ? [`${v.pages.length}장`] : [],
        status: b.running ? '작업 중' : latestPromoExport(v.files, 'pdf') ? '출력함' : null,
      }
    }
  }
}

export default function PromoModuleCard({
  eventId,
  m,
  artifacts,
  inUse,
}: {
  eventId: string
  m: ModuleView
  artifacts: ArtifactView[]
  inUse: boolean
}) {
  const [sum, setSum] = useState<Summary | null>(null)
  const href = m.implemented ? moduleScreenPath(eventId, m) : null

  useEffect(() => {
    if (!m.implemented || !inUse) {
      setSum(null)
      return
    }
    let alive = true
    loadSummary(eventId, m.id)
      .then((s) => {
        if (alive) setSum(s)
      })
      .catch(() => {
        if (alive) setSum(null) // 요약을 못 읽어도(모듈 닫힘 404 등) 카드와 [열기]는 보인다
      })
    return () => {
      alive = false
    }
  }, [eventId, m, inUse])

  const { errors, cautions } = countPromoFindings(sum?.findings ?? [])
  const headId = `p4-card-${m.id}`
  // 바뀜은 산출물 목록의 바뀜 항목 문구 그대로 — 모듈 화면 띠와 같은 판정(app.changes)이라 화면 응답을 따로 보지 않는다
  const changed = cardText(artifacts.map((a) => a.changes))

  return (
    <div className={`module-card${m.implemented ? '' : ' pending'}`} role="group" aria-labelledby={headId}>
      <div className="module-head">
        <strong id={headId}>{m.name}</strong>
        {!m.implemented ? (
          <Badge tone="plain">{m.stage}단계 예정</Badge>
        ) : sum?.status ? (
          <Badge tone="info">{sum.status}</Badge>
        ) : (
          <Badge tone="ok">사용 가능</Badge>
        )}
      </div>
      {(!sum || !m.implemented) && m.description && <p className="small muted">{m.description}</p>}
      {sum && (
        <>
          {sum.thumb && (
            <div className="p4-card-thumb">
              <PromoThumb src={sum.thumb} alt={`${m.name} 대표 그림`} />
            </div>
          )}
          {sum.lines.length > 0 && (
            <div className="s3-counts small">
              {sum.lines.filter(Boolean).map((l) => (
                <span key={l}>{l}</span>
              ))}
            </div>
          )}
          <div className="row-gap wrap small">
            {errors > 0 && <Badge tone="danger">오류 {errors}</Badge>}
            {cautions > 0 && <Badge tone="warn">주의 {cautions}</Badge>}
          </div>
        </>
      )}
      {changed && (
        <p className="small warn-text">
          <Badge tone="warn">바뀜</Badge> {changed}
        </p>
      )}
      {!sum &&
        artifacts.map((a) => (
          <p key={a.created_at + a.module_id} className="small muted">
            산출물 {a.files.length}개 · {formatDateKo(a.created_at)}
          </p>
        ))}
      {href && (
        <div className="row-gap wrap">
          <Link className="button secondary small-btn" to={href} aria-label={`${m.name} 열기`}>
            열기
          </Link>
        </div>
      )}
    </div>
  )
}
