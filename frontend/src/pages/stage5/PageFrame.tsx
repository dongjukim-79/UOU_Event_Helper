// 참석자 페이지 화면 틀(stage5-design 7-3 3): 왼쪽 입력 · 가운데 탭 · 오른쪽 검사 판.
// 모집·전자서명·만족도 화면이 함께 쓴다. 머리(행사로 돌아가기·제목·상태), 웹 앱 미설정 안내, 바뀜 띠(ChangeBand),
// 접수 상태 단추, 동기 호출 오류, 구글 쪽 남은 응답 줄([새로 보기])까지 여기서 그린다. 탭 내용은 부르는 쪽 몫이다.
// 좁은 화면(860px 이하)은 4단계처럼 보기 전용으로 쌓인다(전자서명 [서명] 탭·출석 반영은 예외 — 화면 쪽에서 정한다).
import type { ReactNode } from 'react'
import { ATTENDEE_PAGE_MODULE_LABELS, attendeeInputsOf, type AttendeePageModule, type PageCommon } from '../../api'
import { ChangeBand } from '../../components/ChangeBand'
import {
  AttendeeColumns,
  AttendeeShell,
  AttendeeTabs,
  FindingsPanel,
  LoadError,
  NeedWebappBox,
  PageActionError,
  PageControls,
  PageStatusBadge,
  RemoteCountLine,
  useAttendeeSettings,
  useWideScreen,
  type AttendeePageState,
} from './common'

export interface FrameTab<T extends string> {
  id: T
  label: string
}

export default function PageFrame<T extends string>({
  eventId,
  module,
  state,
  tabs,
  tab,
  onTab,
  left,
  children,
  narrowEditableTabs = [],
  dirty = false,
}: {
  eventId: string
  module: AttendeePageModule
  state: AttendeePageState
  tabs: ReadonlyArray<FrameTab<T>>
  tab: T
  onTab: (t: T) => void
  left?: ReactNode
  children: ReactNode
  /** 좁은 화면에서도 고칠 수 있는 탭(전자서명 [서명] — 행사 당일 태블릿, 7-3 6). 나머지는 보기 전용. */
  narrowEditableTabs?: ReadonlyArray<T>
  /** 입력에 저장 안 한 고침이 있다 — 띠 [다시 올리기]를 막는다(저장된 입력으로 올라가므로, 홍보물 띠와 같은 규칙). */
  dirty?: boolean
}) {
  const settings = useAttendeeSettings()
  const wide = useWideScreen()
  const title = `${ATTENDEE_PAGE_MODULE_LABELS[module]} 페이지`
  const view = state.data
  if (!view) {
    return (
      <AttendeeShell eventId={eventId} title={title}>
        {state.error ? <LoadError error={state.error} onRetry={() => void state.reload()} what={title} stage={5} /> : <p className="muted">불러오는 중…</p>}
      </AttendeeShell>
    )
  }
  const inputs = attendeeInputsOf(module, view) as PageCommon
  const idBase = `s5-${module}`
  return (
    <AttendeeShell eventId={eventId} title={title} badges={<PageStatusBadge status={view.status} />}>
      {settings && !settings.webapp_url && <NeedWebappBox />}
      <AttendeeColumns
        left={
          left && (
            <fieldset className="s5-narrow-lock" disabled={!wide}>
              {left}
            </fieldset>
          )
        }
        right={<FindingsPanel findings={view.findings} headingId={`${idBase}-findings-h`} />}
      >
        {!wide && <p className="small muted">좁은 화면에서는 보기만 합니다(전자서명 [서명] 탭은 예외). 고치거나 올리려면 넓은 화면에서 여세요.</p>}
        <fieldset className="s5-narrow-lock" disabled={!wide}>
          {/* 바뀜 띠 [다시 올리기] = 접수 상태 단추의 다시 올리기(상태 그대로 다시 보냄). draft·closed는 백엔드가 항목을 내지 않는다.
              저장 안 한 고침이 있거나 공개 관문 오류(409 page_gate)가 있으면 눌러도 항목이 꺼지지 않으므로 막는다(11-2) */}
          <ChangeBand
            changes={view.changes}
            actions={{ republish: () => void state.publish() }}
            busy={state.busy !== null}
            blocked={{ republish: dirty ? '입력을 먼저 저장하세요' : (view.publish_gate ?? null) }}
          />
          <PageControls
            state={state}
            module={module}
            testChecked={!!inputs.test_checked_at}
            privacyAcked={!!settings?.privacy_ack}
          />
        </fieldset>
        <PageActionError error={state.actionError} onClose={state.clearActionError} onReload={() => void state.reload()} />
        <RemoteCountLine view={view} onRefresh={() => void state.refreshCount()} busy={state.busy === 'count'} />
        <AttendeeTabs tabs={tabs} value={tab} onChange={onTab} label={`${title} 탭`} idBase={idBase} />
        <div role="tabpanel" id={`${idBase}-panel`} aria-labelledby={`${idBase}-tab-${tab}`}>
          <fieldset className="s5-narrow-lock" disabled={!wide && !narrowEditableTabs.includes(tab)}>
            {children}
          </fieldset>
        </div>
      </AttendeeColumns>
    </AttendeeShell>
  )
}
