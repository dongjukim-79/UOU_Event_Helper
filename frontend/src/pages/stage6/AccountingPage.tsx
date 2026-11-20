// 회계 화면 입구 — /events/:id/accounting/:module(stage6-design 7-3 3). 모듈 id로 화면을 고른다.
// 2026-11-20 대표 지시로 외부 회계 시스템 연동은 뺐다 — 회계 모듈은 영수증 인식 하나다.
import { useParams } from 'react-router-dom'
import { isAccountingModule } from '../../api'
import { InfoBox } from '../../components'
import ReceiptsPage from './ReceiptsPage'

export default function AccountingPage() {
  const { id = '', module = '' } = useParams()
  if (!isAccountingModule(module)) {
    return <InfoBox>모르는 회계 화면입니다. 행사 화면에서 다시 여세요.</InfoBox>
  }
  // key로 행사가 바뀌면 화면 상태를 새로 시작한다
  return <ReceiptsPage key={id} eventId={id} />
}
