// 참석자 페이지 화면 입구 — /events/:id/pages/:module(stage5-design 7-3 3). 모듈 id로 화면을 고른다.
// 모집은 화면 갈래 A, 전자서명·만족도는 화면 갈래 B가 채운다. 행사 소개(event_page, docs/event-page-design.md 4-3)는 EventInfoPage.
import { useParams } from 'react-router-dom'
import { isAttendeePageModule } from '../../api'
import { InfoBox } from '../../components'
import EsignPage from './EsignPage'
import EventInfoPage from './EventInfoPage'
import RecruitPage from './RecruitPage'
import SurveyPage from './SurveyPage'

export default function AttendeePage() {
  const { id = '', module = '' } = useParams()
  if (!isAttendeePageModule(module)) {
    return <InfoBox>모르는 참석자 페이지 화면입니다. 행사 화면에서 다시 여세요.</InfoBox>
  }
  // key로 행사가 바뀌면 화면 상태를 새로 시작한다
  switch (module) {
    case 'recruit_page':
      return <RecruitPage key={id} eventId={id} />
    case 'esign':
      return <EsignPage key={id} eventId={id} />
    case 'survey':
      return <SurveyPage key={id} eventId={id} />
    case 'event_page':
      return <EventInfoPage key={id} eventId={id} />
  }
}
