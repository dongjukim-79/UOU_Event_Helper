// 홍보물 화면 입구 — /events/:id/promo/:module(stage4-design 7-3 2·5). 모듈 id로 화면을 고른다.
// 포스터는 화면 갈래 A, 현수막·배너·안내 표시판·진행 슬라이드는 화면 갈래 B가 채운다.
import { useParams } from 'react-router-dom'
import { isPromoModule } from '../../api'
import { InfoBox } from '../../components'
import BannerPage from './BannerPage'
import PosterPage from './PosterPage'
import SignagePage from './SignagePage'
import SlidesPage from './SlidesPage'

export default function PromoPage() {
  const { id = '', module = '' } = useParams()
  if (!isPromoModule(module)) {
    return <InfoBox>모르는 홍보물 화면입니다. 행사 화면에서 다시 여세요.</InfoBox>
  }
  // key로 행사가 바뀌면 화면 상태를 새로 시작한다
  switch (module) {
    case 'poster':
      return <PosterPage key={id} eventId={id} />
    case 'banner':
      return <BannerPage key={id} eventId={id} />
    case 'signage':
      return <SignagePage key={id} eventId={id} />
    case 'slides':
      return <SlidesPage key={id} eventId={id} />
  }
}
