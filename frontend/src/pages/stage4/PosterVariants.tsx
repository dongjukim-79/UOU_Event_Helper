// 포스터 [시안] 탭(stage4-design 2-7·7-3 2). 시안은 한 작업 안에서 하나씩 차례로 만들어지고, 하나가 끝날 때마다
// 서버가 썸네일(A4 세로 PNG)과 검사 수를 저장한다 — 화면은 작업이 도는 동안 몇 초마다 다시 읽어 바로 띄운다.
// [대표로]는 그 시안을 대표(current.html)로 복사한다. 직접 고친 대표가 있으면 보존하고 바꿀지 묻는다.
import {
  PROMO_VARIANT_ORIGIN_LABELS,
  promoFormatLabel,
  promoThumbUrl,
  type PromoInputs,
  type PromoVariant,
  type PromoView,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { formatStamp } from '../stage3/common'
import { PromoThumb, SummaryBadges } from './common'
import { sortVariants } from './posterLogic'

export interface PosterVariantsProps {
  eventId: string
  view: PromoView<PromoInputs>
  /** 작업이 도는 중(시안 만들기·출력) */
  running: boolean
  busy: boolean
  /** 만들 시안 수(입력 초안) */
  count: number
  canGenerate: boolean
  blockReason: string | null
  onGenerate: () => void
  onChoose: (v: PromoVariant) => void
}

export default function PosterVariants(p: PosterVariantsProps) {
  const { view: v, eventId } = p
  const list = sortVariants(v.variants)
  return (
    <div className="p4p-variants">
      <div className="p4p-toolbar">
        <button type="button" id="p4p-generate" disabled={!p.canGenerate || p.running || p.busy} onClick={p.onGenerate}>
          {list.length > 0 ? `시안 ${p.count}개 더 만들기` : `시안 ${p.count}개 만들기`}
        </button>
        {p.blockReason && <span className="small warn-text">{p.blockReason}</span>}
        {p.running && <span className="small muted">끝난 시안부터 아래에 차례로 나타납니다.</span>}
      </div>
      {v.has_newer_generation && v.chosen_variant && (
        <p className="small muted">대표로 고른 뒤에 만든 시안이 있습니다.</p>
      )}
      {list.length === 0 ? (
        <InfoBox>아직 시안이 없습니다. 왼쪽 입력을 확인하고 [시안 만들기]를 누르세요.</InfoBox>
      ) : (
        <ul className="p4-grid p4p-grid" aria-label="시안 목록">
          {list.map((x) => {
            const chosen = x.id === v.chosen_variant
            return (
              <li key={x.id} className={`p4p-vcard${chosen ? ' chosen' : ''}`}>
                <PromoThumb src={promoThumbUrl(eventId, 'poster', x.id)} alt={`시안 ${x.concept} 썸네일`} chosen={chosen} />
                <div className="p4p-vmeta">
                  <span className="small">
                    <strong>{x.concept || PROMO_VARIANT_ORIGIN_LABELS[x.origin]}</strong>
                  </span>
                  <span className="row-gap wrap small">
                    {chosen && <Badge tone="info">대표</Badge>}
                    {x.origin !== 'draft' && <Badge tone="plain">{PROMO_VARIANT_ORIGIN_LABELS[x.origin]}</Badge>}
                    {x.for_format && <Badge tone="plain">{promoFormatLabel(x.for_format)}</Badge>}
                    {x.rewrites > 0 && <Badge tone="plain" title={x.rewrite_reasons.join(', ')}>다시 씀 {x.rewrites}</Badge>}
                    {x.finish_reason === 'length' && <Badge tone="warn">잘림</Badge>}
                  </span>
                  <SummaryBadges summary={x.summary} />
                  <span className="small muted">{formatStamp(x.created_at)}</span>
                  {x.origin === 'format_ai' ? (
                    <span className="small muted">판형 전용 시안 — [판형] 탭에서 고정합니다.</span>
                  ) : (
                    <button
                      type="button"
                      className={chosen ? 'secondary small-btn' : 'small-btn'}
                      disabled={chosen || p.busy || p.running}
                      onClick={() => p.onChoose(x)}
                    >
                      {chosen ? '대표 시안' : '대표로'}
                    </button>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
