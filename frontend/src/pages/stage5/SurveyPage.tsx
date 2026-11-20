// 만족도조사 화면 /events/:id/pages/survey(stage5-design 3-3·7-3 3 만족도) — 화면 갈래 B.
// 왼쪽: 문항 틀 칸(틀·라벨·세션별 문항·문항 은행·소속 구분·목표 점수·접수 시간)
// 탭: [문항](편집·검사·미리보기) · [접수](QR·응답 가져오기·파일 가져오기·토큰 교체·구글 쪽 지우기) · [결과](집계·그래프·100점 환산·주관식·출력)
// 익명 조사: 응답 원문(주관식)은 화면 상태에만 두고(no-store), 요약은 온프레미스 공급자만(외부면 서버가 막음).
// 자동 주기 확인은 없다(질문 11) — [새로 보기]·[응답 가져오기]를 사람이 누른다.
import { useCallback, useRef, useState } from 'react'
import {
  api,
  attendeeInputsOf,
  errorMessage,
  purgeConfirmText,
  type JobView,
  type PurgeRemoteView,
  type SurveyPullResult,
} from '../../api'
import { Badge } from '../../components'
import { AttendeeJobLine, CautionBox, ConfirmDialog, PullSummary, QrView, useAttendeeJob, useAttendeePage } from './common'
import { useInputsEditor } from './commonB'
import PageFrame, { type FrameTab } from './PageFrame'
import SurveyImport from './SurveyImport'
import { SurveyQuestionsTab, SurveySetupPanel } from './SurveyQuestions'
import SurveyResults from './SurveyResults'
import { stampKst } from './logicB'

type Tab = 'questions' | 'intake' | 'results'
const TABS: ReadonlyArray<FrameTab<Tab>> = [
  { id: 'questions', label: '문항' },
  { id: 'intake', label: '접수' },
  { id: 'results', label: '결과' },
]

export default function SurveyPage({ eventId }: { eventId: string }) {
  const state = useAttendeePage(eventId, 'survey')
  const editor = useInputsEditor(eventId, 'survey', () => void state.reload(), state.inputsSeq)
  const [tab, setTab] = useState<Tab>('questions')
  const [pull, setPull] = useState<SurveyPullResult | null>(null)
  const [refreshKey, setRefreshKey] = useState(0)
  const started = useRef<Record<string, 'pull' | 'summarize'>>({})

  // 같은 행사·모듈 작업은 하나(가져오기 또는 주관식 요약). 끝나면 결과를 읽고 집계·원문을 다시 읽게 한다
  const onFinish = useCallback(
    (job: JobView) => {
      const kind = started.current[job.id]
      void state.reload()
      setRefreshKey((k) => k + 1)
      if (job.state !== 'done' || kind === 'summarize') return
      api.getSurveyPull(eventId, job.id).then(
        (r) => {
          setPull(r)
          void editor.reload()
        },
        () => undefined, // 요약 작업이었거나 결과가 없음
      )
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [eventId],
  )
  const job = useAttendeeJob(state.data?.running_job, onFinish)
  const startJob = (j: JobView, kind: 'pull' | 'summarize') => {
    started.current[j.id] = kind
    job.start(j)
  }
  // 이어 본 작업(화면을 다시 연 경우)은 step 글로 가른다(요약은 '주관식 요약 …')
  const jobIsSummary = !!job.job && (started.current[job.job.id] === 'summarize' || (!started.current[job.job.id] && job.job.step.includes('요약')))

  const view = state.data
  const inputs = view ? attendeeInputsOf('survey', view) : null
  return (
    <PageFrame eventId={eventId} module="survey" state={state} tabs={TABS} tab={tab} onTab={setTab} left={<SurveySetupPanel eventId={eventId} editor={editor} />} dirty={editor.dirty}>
      {editor.dirty && view && view.status !== 'draft' && (
        <CautionBox>저장하지 않은 고침이 있습니다. [저장]한 뒤 [다시 올리기]를 해야 참석자 화면에 반영됩니다.</CautionBox>
      )}
      {tab === 'questions' && <SurveyQuestionsTab eventId={eventId} editor={editor} imported={view?.imported ?? 0} />}
      {tab === 'intake' && view && (
        <SurveyIntake
          eventId={eventId}
          pageId={inputs?.page_id ?? ''}
          status={view.status}
          link={view.links.survey}
          windowText={windowLine(inputs?.window.opens_at ?? null, inputs?.window.closes_at ?? null)}
          job={job}
          showJob={!jobIsSummary}
          onStartJob={(j) => startJob(j, 'pull')}
          pull={pull}
          busy={state.busy}
          onRotate={() => state.rotate({ access: 'survey' })}
          onChanged={() => {
            void state.reload()
            setRefreshKey((k) => k + 1)
          }}
          questions={editor.saved?.questions ?? []}
        />
      )}
      {tab === 'results' && (
        <SurveyResults eventId={eventId} inputs={editor.saved} refreshKey={refreshKey} job={job} jobIsSummary={jobIsSummary} onStartJob={(j) => startJob(j, 'summarize')} />
      )}
    </PageFrame>
  )
}

function windowLine(opens: string | null, closes: string | null): string {
  return `${opens ? stampKst(opens) : '행사 종료 30분 전'} ~ ${closes ? stampKst(closes) : '행사 종료 7일 뒤'}`
}

// ---- [접수] 탭 -------------------------------------------------------------------------------

function SurveyIntake({
  eventId,
  pageId,
  status,
  link,
  windowText,
  job,
  showJob,
  onStartJob,
  pull,
  busy,
  onRotate,
  onChanged,
  questions,
}: {
  eventId: string
  pageId: string
  status: string
  link: string | undefined
  windowText: string
  job: ReturnType<typeof useAttendeeJob>
  showJob: boolean
  onStartJob: (j: JobView) => void
  pull: SurveyPullResult | null
  busy: string | null
  onRotate: () => Promise<unknown>
  onChanged: () => void
  questions: Parameters<typeof SurveyImport>[0]['questions']
}) {
  const [purge, setPurge] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [dialog, setDialog] = useState<'rotate' | 'purge' | null>(null)
  const [purged, setPurged] = useState<PurgeRemoteView | null>(null)
  const [purging, setPurging] = useState(false)
  const [imported, setImported] = useState(false)
  const running = !!job.job && job.active

  const startPull = async () => {
    setStarting(true)
    setError(null)
    try {
      onStartJob(await api.startSurveyPull(eventId, { purge }))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setStarting(false)
    }
  }
  const purgeAll = async () => {
    setPurging(true)
    setError(null)
    try {
      setPurged(await api.purgeAttendeeRemote(eventId, 'survey', { all: true, confirm: purgeConfirmText(pageId) }))
      setDialog(null)
      onChanged()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setPurging(false)
    }
  }

  return (
    <div>
      <section className="card" aria-labelledby="s5b-sv-qr-h">
        <h3 id="s5b-sv-qr-h" className="s5b-h3">
          만족도 페이지 QR
        </h3>
        <QrView eventId={eventId} module="survey" access="survey" link={link} caption="폐회 순서에 QR, 다음 날 안내 문안에 링크" />
        <p className="small muted">접수 시간: {windowText}. 익명 조사입니다 — 이름·연락처를 받지 않고 명단과 잇지 않습니다.</p>
        {link && (
          <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => setDialog('rotate')}>
            공개 주소 바꾸기
          </button>
        )}
      </section>

      <section className="card" aria-labelledby="s5b-sv-pull-h">
        <h3 id="s5b-sv-pull-h" className="s5b-h3">
          응답 가져오기
        </h3>
        <p className="small muted">웹 앱에 모인 응답을 이 PC로 받아 집계합니다. 시험 제출은 집계에서 빠지고 [접수 열기] 관문을 엽니다.</p>
        <label className="check">
          <input type="checkbox" checked={purge} onChange={(e) => setPurge(e.target.checked)} />
          가져온 응답은 구글 쪽에서 바로 지움(권장)
        </label>
        {!purge && <p className="small warn-text">끄더라도 고지한 삭제 기한이 되면 웹 앱이 지웁니다.</p>}
        <div className="row-gap wrap">
          <button type="button" disabled={starting || running || status === 'draft'} onClick={() => void startPull()}>
            {starting ? '시작하는 중…' : '응답 가져오기'}
          </button>
          {status === 'draft' && <span className="small muted">페이지를 올린 뒤에 가져올 수 있습니다.</span>}
        </div>
        {showJob && <AttendeeJobLine state={job} />}
        {error && (
          <p className="small error-text" role="alert">
            {error}
          </p>
        )}
        {pull && <PullSummary result={pull}>{pull.summary && <p className="small">집계를 새로 저장했습니다 — [결과] 탭에서 보세요.</p>}</PullSummary>}
      </section>

      <SurveyImport
        eventId={eventId}
        questions={questions}
        onCommitted={() => {
          setImported(true)
          onChanged()
        }}
      />
      {imported && (
        <p className="small">
          <Badge tone="ok">집계 갱신</Badge> [결과] 탭에서 확인하세요.
        </p>
      )}

      <section className="card" aria-labelledby="s5b-sv-purge-h">
        <h3 id="s5b-sv-purge-h" className="s5b-h3">
          구글 쪽 원본 지우기
        </h3>
        <p className="small muted">가져오기를 마쳤는데 구글 쪽에 응답이 남아 있으면(가져오기 때 지우지 못했거나 끈 경우) 여기서 모두 지웁니다. 되돌릴 수 없습니다.</p>
        <button type="button" className="danger" disabled={!pageId || purging} onClick={() => setDialog('purge')}>
          구글 쪽 응답 모두 지우기
        </button>
        {purged && (
          <p className="small">
            {purged.applicable ? (
              <>
                <Badge tone="ok">지움</Badge> {purged.deleted}건 지움{purged.remaining !== null && ` · 남은 응답 ${purged.remaining}건`}
              </>
            ) : (
              '웹 앱을 쓰지 않은 행사라 지울 것이 없습니다.'
            )}
          </p>
        )}
      </section>

      <ConfirmDialog
        open={dialog === 'rotate'}
        title="만족도 페이지 공개 주소를 바꿀까요?"
        confirmLabel="주소 바꾸기"
        busy={busy === 'rotate'}
        onConfirm={() => void onRotate().then(() => setDialog(null))}
        onCancel={() => setDialog(null)}
      >
        <p className="small">QR이 퍼져 엉뚱한 응답이 들어올 때 씁니다. 옛 주소는 24시간 더 열린 뒤 닫힙니다. 이미 붙인 QR·보낸 안내 문안은 새 주소로 다시 내야 합니다.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === 'purge'}
        title="구글 쪽 응답을 모두 지울까요?"
        confirmLabel="모두 지우기"
        danger
        busy={purging}
        confirmPhrase={purgeConfirmText(pageId)}
        onConfirm={() => void purgeAll()}
        onCancel={() => setDialog(null)}
      >
        <p className="small">아직 가져오지 않은 응답도 함께 지워집니다. 먼저 [응답 가져오기]를 하세요. 지운 기록은 개인정보 화면 삭제 기록에 남습니다.</p>
      </ConfirmDialog>
    </div>
  )
}
