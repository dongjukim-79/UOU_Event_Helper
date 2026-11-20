// 전자서명부 화면 /events/:id/pages/esign(stage5-design 3-2·7-3 3 전자서명) — 화면 갈래 B.
// 왼쪽: 입력(접근 방식: 공용 QR·개인 링크·현장 모드, 시간 창, 명단 외 허용, 서명부 출력 설정)
// 탭: [설정](용도: 출석 확인용/증빙용·재원 구분 확인·종이 병행) · [QR·링크](접수대 A4·현장 모드 열기·개인 링크) ·
//     [서명](가져오기·대조 표·고치기·출석 반영) · [서명부](업무용·증빙용 PDF·증빙 묶음)
// 서명 그림은 esignSigUrl(rid)로 <img>에만 — 화면 상태 밖에 두지 않는다. 개인 링크 목록도 복사할 때만 받아 화면 상태에 두지 않는다.
// 증빙은 그 행사 재원 구분의 '전자서명부 증빙 인정 확인' 기록이 있을 때만(질문 17·18). 없으면 종이 서명부가 전원의 증빙이다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  api,
  attendeeInputsOf,
  errorMessage,
  ESIGN_ORDERS,
  esignFileUrl,
  FUNDING_KINDS,
  type EsignEvidence,
  type EsignEvidenceView,
  type EsignInputs,
  type EsignLinksView,
  type EsignRecordsView,
  type FundingKind,
  type JobView,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import {
  ATTENDEE_SETTINGS_PATH,
  CautionBox,
  ConfirmDialog,
  CopyButton,
  FindingList,
  formatStamp,
  QrView,
  useAttendeeJob,
  useAttendeePage,
  useAttendeeSettings,
  useLoad,
  AttendeeJobLine,
  type AttendeeJobState,
} from './common'
import { EditorLoading, FetchButton, KstDateTime, NumberField, SaveBar, useInputsEditor, type InputsEditor } from './commonB'
import EsignRecords from './EsignRecords'
import { personalLinksTsv, stampKst } from './logicB'
import PageFrame, { type FrameTab } from './PageFrame'

type Tab = 'setup' | 'links' | 'records' | 'print'
const TABS: ReadonlyArray<FrameTab<Tab>> = [
  { id: 'setup', label: '설정' },
  { id: 'links', label: 'QR·링크' },
  { id: 'records', label: '서명' },
  { id: 'print', label: '서명부' },
]

const PURPOSE_LABELS: Record<EsignEvidence['purpose'], string> = {
  attendance_only: '출석 확인용(증빙은 종이 서명부)',
  evidence: '증빙용(지출 증빙으로 씀)',
}

export default function EsignPage({ eventId }: { eventId: string }) {
  const state = useAttendeePage(eventId, 'esign')
  const editor = useInputsEditor(eventId, 'esign', () => void state.reload(), state.inputsSeq)
  const records = useLoad(() => api.getEsignRecords(eventId), [eventId])
  const [tab, setTab] = useState<Tab>('setup')
  const [exported, setExported] = useState<string | null>(null)
  const kinds = useRef<Record<string, 'pull' | 'export'>>({})

  // 가져오기·서명부 출력은 같은 모듈 작업(하나씩). 끝나면 대조 결과·페이지 보기를 다시 읽는다
  const onFinish = useCallback(
    (job: JobView) => {
      void state.reload()
      void records.reload()
      if (kinds.current[job.id] === 'pull') void editor.reload()
      if (kinds.current[job.id] === 'export' && job.state === 'done') setExported(job.id)
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )
  const job = useAttendeeJob(state.data?.running_job ?? records.data?.running_job?.id, onFinish)
  const startJob = (j: JobView, kind: 'pull' | 'export') => {
    kinds.current[j.id] = kind
    job.start(j)
  }

  const view = state.data
  const inputs = view ? attendeeInputsOf('esign', view) : null
  return (
    <PageFrame
      eventId={eventId}
      module="esign"
      state={state}
      tabs={TABS}
      tab={tab}
      onTab={setTab}
      left={<EsignInputsForm editor={editor} />}
      narrowEditableTabs={['records']}
      dirty={editor.dirty}
    >
      {editor.dirty && view && view.status !== 'draft' && (
        <CautionBox>저장하지 않은 고침이 있습니다. [저장]한 뒤 [다시 올리기]를 해야 참석자 화면에 반영됩니다.</CautionBox>
      )}
      {tab === 'setup' && <PurposeTab eventId={eventId} editor={editor} onChanged={() => void records.reload()} />}
      {tab === 'links' && view && (
        <LinksTab eventId={eventId} links={view.links} inputs={inputs} busy={state.busy} onRotate={state.rotate} />
      )}
      {tab === 'records' && view && (
        <EsignRecords
          eventId={eventId}
          records={records.data}
          recordsError={records.error}
          onReload={() => {
            void records.reload()
            void state.reload()
          }}
          job={job}
          onStartJob={(j) => startJob(j, 'pull')}
          status={view.status}
          pageId={inputs?.page_id ?? ''}
        />
      )}
      {tab === 'print' && (
        <PrintTab
          eventId={eventId}
          records={records.data}
          job={job}
          exported={exported}
          onStartJob={(j) => startJob(j, 'export')}
          editor={editor}
          onChanged={() => void records.reload()}
        />
      )}
    </PageFrame>
  )
}

// ---- 왼쪽: 입력 -------------------------------------------------------------------------------

function EsignInputsForm({ editor }: { editor: InputsEditor<'esign'> }) {
  const d = editor.draft
  if (!d) {
    return (
      <section className="card" aria-labelledby="s5b-es-in-h">
        <h2 id="s5b-es-in-h">전자서명 입력</h2>
        <EditorLoading editor={editor} what="전자서명 입력" />
      </section>
    )
  }
  const noAccess = !d.shared_qr && !d.personal_links && !d.kiosk
  return (
    <section className="card" aria-labelledby="s5b-es-in-h">
      <h2 id="s5b-es-in-h">전자서명 입력</h2>
      <fieldset>
        <legend>접근 방식</legend>
        <label className="check">
          <input type="checkbox" checked={d.shared_qr} onChange={(e) => editor.set({ shared_qr: e.target.checked })} />
          공용 서명 QR(접수대에 붙임, 권장)
        </label>
        <label className="check">
          <input type="checkbox" checked={d.personal_links} onChange={(e) => editor.set({ personal_links: e.target.checked })} />
          개인 서명 링크(안내 문안 받는 사람별)
        </label>
        {d.personal_links && (
          <KstDateTime
            label="개인 링크 만료"
            value={d.link_expires_at}
            onChange={(v) => editor.set({ link_expires_at: v })}
            hint="비우면 행사 종료 30분 뒤. 행사 종료보다 앞이면 오류입니다."
          />
        )}
        {d.personal_links && !d.shared_qr && <p className="small warn-text">명단 외 참석자를 위해 공용 QR도 함께 여는 것을 권합니다.</p>}
        <label className="check">
          <input type="checkbox" checked={d.kiosk} onChange={(e) => editor.set({ kiosk: e.target.checked })} />
          현장(태블릿) 모드
        </label>
        {d.kiosk && (
          <NumberField
            label="현장 모드 무입력 초기화(초)"
            value={d.kiosk_idle_sec}
            onChange={(v) => editor.set({ kiosk_idle_sec: v ?? 120 })}
            min={60}
            max={600}
            nullable={false}
            hint="입력이 있는 채로 이 시간 동안 손대지 않으면 '계속 쓰시겠습니까?'를 15초 띄운 뒤 비웁니다(기본 120초)."
          />
        )}
        {noAccess && <p className="small error-text">접근 방식을 하나 이상 켜세요.</p>}
      </fieldset>
      <label className="check">
        <input type="checkbox" checked={d.allow_offlist} onChange={(e) => editor.set({ allow_offlist: e.target.checked })} />
        명단에 없는 사람도 서명 받기
      </label>
      <label className="check">
        <input type="checkbox" checked={d.under14} onChange={(e) => editor.set({ under14: e.target.checked })} />
        만 14세 미만이 참석하는 행사
      </label>
      {d.under14 && <p className="small error-text">만 14세 미만 행사는 전자서명을 열 수 없습니다. 종이 서명부를 쓰세요.</p>}
      <KstDateTime
        label="서명 받기 시작"
        value={d.window.opens_at}
        onChange={(v) => editor.set({ window: { ...d.window, opens_at: v } })}
        hint="비우면 행사 시작 30분 전"
      />
      <KstDateTime
        label="서명 받기 끝"
        value={d.window.closes_at}
        onChange={(v) => editor.set({ window: { ...d.window, closes_at: v } })}
        hint="비우면 행사 종료 30분 뒤. 행사 시간을 덮어야 합니다."
      />
      <NumberField
        label="서명 수 상한(봇 대응)"
        value={d.max_responses}
        onChange={(v) => editor.set({ max_responses: v === null ? null : Math.round(v) })}
        min={1}
        max={5000}
        hint="비우면 명단 인원 × 1.5 + 50"
      />
      <fieldset>
        <legend>서명부 출력</legend>
        <label>
          행 순서
          <select value={d.order} onChange={(e) => editor.set({ order: e.target.value as EsignInputs['order'] })}>
            {ESIGN_ORDERS.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={d.include_absent} onChange={(e) => editor.set({ include_absent: e.target.checked })} />
          사전 불참도 행 넣기(서명한 사람은 늘 들어감)
        </label>
        <label className="check">
          <input type="checkbox" checked={d.time_column} onChange={(e) => editor.set({ time_column: e.target.checked })} />
          서명 시각 열
        </label>
        <label className="check">
          <input type="checkbox" checked={d.staff_confirm} onChange={(e) => editor.set({ staff_confirm: e.target.checked })} />
          담당자 확인 칸(기록표 끝)
        </label>
        <NumberField
          label="행 높이(mm)"
          value={d.row_height_mm}
          onChange={(v) => editor.set({ row_height_mm: v ?? 11 })}
          min={8}
          max={20}
          step={0.5}
          nullable={false}
          hint="서명 그림 높이는 행 높이 − 2mm 이하로 들어갑니다."
        />
      </fieldset>
      <SaveBar editor={editor} />
    </section>
  )
}

// ---- [설정] 탭: 용도·증빙 ------------------------------------------------------------------------

function emptyEvidence(): EsignEvidence {
  return { funding: '', funding_kind: '교비', purpose: 'attendance_only', marked_at: null, completed_on: null, mixed_with_paper: false }
}

function PurposeTab({ eventId, editor, onChanged }: { eventId: string; editor: InputsEditor<'esign'>; onChanged: () => void }) {
  const settings = useAttendeeSettings()
  const saved = editor.saved?.evidence ?? null
  const [ev, setEv] = useState<EsignEvidence>(saved ?? emptyEvidence())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<EsignEvidenceView | null>(null)
  useEffect(() => {
    if (saved) setEv(saved)
    // 저장된 값이 바뀔 때만
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(saved)])
  const acks = settings?.esign_evidence_acks ?? []
  const ack = acks.find((a) => a.funding_kind === ev.funding_kind) ?? null
  const blocked = ev.purpose === 'evidence' && !ack

  const submit = async () => {
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      const r = await api.postEsignEvidence(eventId, { ...ev, funding: ev.funding.trim() })
      setResult(r)
      editor.syncServer(r.inputs)
      onChanged()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <section className="card" aria-labelledby="s5b-es-purpose-h">
        <h3 id="s5b-es-purpose-h" className="s5b-h3">
          용도
        </h3>
        <p className="small muted">
          기본은 <strong>출석 확인용</strong>입니다. 증빙은 종이 서명부(전원 서명) 스캔본이고, 접수대에 &lsquo;QR 서명 뒤 종이 서명부에도 서명해 주세요&rsquo;를 붙입니다.
          전자서명본을 지출 증빙으로 쓰려면 그 행사 <strong>재원 구분</strong>의 &lsquo;전자서명부 증빙 인정 확인&rsquo; 기록이{' '}
          <Link to={ATTENDEE_SETTINGS_PATH}>설정 &gt; 참석자 페이지</Link>에 있어야 합니다.
        </p>
        {saved ? (
          <p className="small">
            지금: <Badge tone={saved.purpose === 'evidence' ? 'ok' : 'plain'}>{PURPOSE_LABELS[saved.purpose]}</Badge> {saved.funding_kind} · {saved.funding}
            {saved.marked_at && <span className="muted"> ({formatStamp(saved.marked_at)} 표시)</span>}
          </p>
        ) : (
          <p className="small">
            지금: <Badge tone="plain">출석 확인용(표시 안 함)</Badge>
          </p>
        )}
        <div className="s5b-form-grid">
          <label>
            재원(사업명)
            <input value={ev.funding} maxLength={80} onChange={(e) => setEv({ ...ev, funding: e.target.value })} placeholder="예: 가상사업단 운영비" />
          </label>
          <label>
            재원 구분
            <select value={ev.funding_kind} onChange={(e) => setEv({ ...ev, funding_kind: e.target.value as FundingKind })}>
              {FUNDING_KINDS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
        </div>
        <p className="small">
          {ack ? (
            <>
              <Badge tone="ok">확인 기록 있음</Badge> {ack.ack.dept} · {ack.ack.on}
              {ack.ack.note && <span className="muted"> · {ack.ack.note}</span>}
            </>
          ) : (
            <>
              <Badge tone="warn">확인 기록 없음</Badge> &lsquo;{ev.funding_kind}&rsquo; 재원은 전자서명본을 증빙으로 쓸 수 없습니다.
            </>
          )}
        </p>
        <fieldset>
          <legend>용도</legend>
          {(['attendance_only', 'evidence'] as const).map((p) => (
            <label key={p} className="check">
              <input type="radio" name="s5b-purpose" checked={ev.purpose === p} disabled={p === 'evidence' && !ack} onChange={() => setEv({ ...ev, purpose: p })} />
              {PURPOSE_LABELS[p]}
            </label>
          ))}
        </fieldset>
        {ev.purpose === 'evidence' && (
          <>
            <label>
              결의 완결일(보존 만료 계산 기준)
              <input type="date" value={ev.completed_on ?? ''} onChange={(e) => setEv({ ...ev, completed_on: e.target.value || null })} />
            </label>
            <label className="check">
              <input type="checkbox" checked={ev.mixed_with_paper} onChange={(e) => setEv({ ...ev, mixed_with_paper: e.target.checked })} />
              종이 서명부 스캔본과 함께 증빙(재무 담당이 혼합 제출을 인정한 경우만)
            </label>
            <p className="small muted">
              증빙용은 <strong>서명을 가져온 뒤</strong> 표시합니다 — 서명한 사람만 넣은 증빙용 PDF·전자서명 기록표·서명 그림 묶음을 만들어 보존 폴더로 옮기기
              때문입니다. 서명이 더 들어오면 [서명부] 탭에서 다시 만드세요.
            </p>
          </>
        )}
        <div className="row-gap wrap">
          <button type="button" disabled={busy || blocked || !ev.funding.trim()} onClick={() => void submit()}>
            {busy ? '저장하는 중…' : ev.purpose === 'evidence' ? '증빙으로 씀' : '출석 확인용으로 저장'}
          </button>
          {!ev.funding.trim() && <span className="small muted">재원(사업명)을 적으세요.</span>}
        </div>
        {error && (
          <p className="small error-text" role="alert">
            {error}
          </p>
        )}
        {result && <EvidenceResult result={result} />}
      </section>

      <section className="card" aria-labelledby="s5b-es-paper-h">
        <h3 id="s5b-es-paper-h" className="s5b-h3">
          종이 서명부와 함께
        </h3>
        <ul className="small s5b-bullets">
          <li>전자서명 행사에서도 접수대에 종이 서명부를 둡니다(통신 장애·서명 거부·고령 참석자). 종이 서명부는 [서명부(종이)] 화면에서 따로 냅니다.</li>
          <li>당일 출석 반영 화면에서 두 갈래를 함께 보고, 종이와 전자 양쪽에 서명한 사람을 주의로 띄웁니다.</li>
          <li>서명 완료 화면의 접수 번호 6자를 직원에게 보여 주게 하면 대리 서명을 거르기 쉽습니다.</li>
          <li>본인 인증(문자·인증서)은 하지 않습니다. 대리·사칭은 접수대에서 사람이 거릅니다.</li>
        </ul>
      </section>
    </div>
  )
}

function EvidenceResult({ result }: { result: EsignEvidenceView }) {
  return (
    <div className="s5b-gap-top">
      <p className="small">
        <Badge tone="ok">저장함</Badge> {PURPOSE_LABELS[result.inputs.evidence?.purpose ?? 'attendance_only']}
      </p>
      {result.files.length > 0 && (
        <p className="small">
          보존 폴더(private/retained/)에 둠: {result.files.map((f) => f.split('/').pop()).join(', ')}
        </p>
      )}
      {result.warnings.length > 0 && <p className="small warn-text">{result.warnings.join(' · ')}</p>}
      {result.findings.length > 0 && <FindingList findings={result.findings} />}
    </div>
  )
}

// ---- [QR·링크] 탭 ----------------------------------------------------------------------------

function LinksTab({
  eventId,
  links,
  inputs,
  busy,
  onRotate,
}: {
  eventId: string
  links: Partial<Record<string, string>>
  inputs: EsignInputs | null
  busy: string | null
  onRotate: ReturnType<typeof useAttendeePage>['rotate']
}) {
  const info = useLoad<EsignLinksView>(() => api.getEsignLinks(eventId), [eventId, links.sign, links.kiosk])
  const [dialog, setDialog] = useState<'sign' | 'kiosk' | 'link_version' | null>(null)
  const l = info.data
  const sign = l?.links.sign ?? links.sign
  const kiosk = l?.links.kiosk ?? links.kiosk

  const copyPersonal = async (): Promise<string> => {
    // 받을 때마다 새로 받고 화면 상태에 두지 않는다(no-store)
    const [p, r] = await Promise.all([api.getEsignPersonalLinks(eventId), api.getRoster(eventId)])
    return personalLinksTsv(p.links, r.attendees)
  }

  return (
    <div>
      {l && (
        <p className="small muted">
          서명 받는 시간: {l.window_text} · 용도: {PURPOSE_LABELS[l.purpose]}
        </p>
      )}
      {info.error != null && <p className="small error-text">{errorMessage(info.error)}</p>}

      {inputs?.shared_qr !== false && (
        <section className="card" aria-labelledby="s5b-es-shared-h">
          <h3 id="s5b-es-shared-h" className="s5b-h3">
            공용 서명 QR(접수대)
          </h3>
          <QrView eventId={eventId} module="esign" access="sign" link={sign} caption={l ? `접수대 A4 문구: "${l.desk_text}"` : undefined} />
          <p className="small muted">
            [접수대 A4 PDF]는 행사명·&lsquo;전자서명은 여기로&rsquo;·QR·용도별 문구·종이 서명부 병행 안내가 든 한 장입니다. 용도를 바꾸면 문구가 바뀌니 다시 받으세요.
          </p>
          {sign && (
            <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => setDialog('sign')}>
              공용 QR 주소 바꾸기
            </button>
          )}
        </section>
      )}

      {inputs?.kiosk && (
        <section className="card" aria-labelledby="s5b-es-kiosk-h">
          <h3 id="s5b-es-kiosk-h" className="s5b-h3">
            현장(태블릿) 모드
          </h3>
          <QrView eventId={eventId} module="esign" access="kiosk" link={kiosk} caption="주최자 태블릿에서만 여세요" />
          {kiosk && (
            <div className="row-gap wrap">
              <a className="button" href={kiosk} target="_blank" rel="noopener noreferrer">
                현장 모드 열기
              </a>
              <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => setDialog('kiosk')}>
                현장 모드 주소 바꾸기
              </button>
            </div>
          )}
          <p className="small muted">
            제출이 성공하면 화면을 바로 비우고 다음 사람을 받습니다. 입력이 있는 채로 {inputs.kiosk_idle_sec}초 손대지 않으면 확인을 띄운 뒤 비웁니다. 이 주소는 포스터·안내
            문안에 넣지 마세요.
          </p>
        </section>
      )}

      {inputs?.personal_links && (
        <section className="card" aria-labelledby="s5b-es-personal-h">
          <h3 id="s5b-es-personal-h" className="s5b-h3">
            개인 서명 링크
          </h3>
          <p className="small">
            받는 사람 {l?.personal_count ?? '…'}명(사전 불참 제외) · 링크 판 {inputs.link_version}
            {inputs.link_expires_at && ` · 만료 ${stampKst(inputs.link_expires_at)}`}
          </p>
          <p className="small muted">
            링크에는 이름이 들어가지 않습니다(&ldquo;받으신 분 본인만 쓰세요&rdquo; 화면에서 성명을 입력). 안내 문안의 받는 사람별 〔서명 링크〕 칸에 넣어 보내세요. 아래
            [목록 복사]는 성명·소속·링크를 표 계산기에 붙일 수 있는 글로 복사합니다(화면에 남기지 않음).
          </p>
          <div className="row-gap wrap">
            <CopyButton label="개인 링크 목록 복사" getText={copyPersonal} className="secondary" />
            <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => setDialog('link_version')}>
              개인 링크 판 올리기(옛 링크 무효)
            </button>
          </div>
        </section>
      )}

      {inputs && !inputs.shared_qr && !inputs.kiosk && !inputs.personal_links && <InfoBox>왼쪽 입력에서 접근 방식을 하나 이상 켜고 저장하세요.</InfoBox>}

      <ConfirmDialog
        open={dialog === 'sign' || dialog === 'kiosk'}
        title={dialog === 'kiosk' ? '현장 모드 주소를 바꿀까요?' : '공용 서명 QR 주소를 바꿀까요?'}
        confirmLabel="주소 바꾸기"
        busy={busy === 'rotate'}
        onConfirm={() => {
          const access = dialog === 'kiosk' ? 'kiosk' : 'sign'
          void onRotate({ access }).then(() => setDialog(null))
        }}
        onCancel={() => setDialog(null)}
      >
        <p className="small">
          주소가 엉뚱한 곳에 퍼졌을 때 씁니다. 옛 주소는 24시간 더 열린 뒤 닫힙니다. 접수대 A4·QR을 새로 받아 붙이세요.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog === 'link_version'}
        title="개인 서명 링크 판을 올릴까요?"
        confirmLabel="판 올리기"
        danger
        busy={busy === 'rotate'}
        onConfirm={() => void onRotate({ link_version: true }).then(() => setDialog(null))}
        onCancel={() => setDialog(null)}
      >
        <p className="small">이미 보낸 개인 링크는 모두 쓸 수 없게 됩니다. 새 링크로 안내 문안을 다시 보내야 합니다.</p>
      </ConfirmDialog>
    </div>
  )
}

// ---- [서명부] 탭 ------------------------------------------------------------------------------

function PrintTab({
  eventId,
  records,
  job,
  exported,
  onStartJob,
  editor,
  onChanged,
}: {
  eventId: string
  records: EsignRecordsView | null
  job: AttendeeJobState
  exported: string | null
  onStartJob: (j: JobView) => void
  editor: InputsEditor<'esign'>
  onChanged: () => void
}) {
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [rebuild, setRebuild] = useState<EsignEvidenceView | null>(null)
  const [rebuilding, setRebuilding] = useState(false)
  const running = !!job.job && job.active
  const purpose = records?.purpose ?? 'attendance_only'
  const ev = editor.saved?.evidence ?? null
  const signed = records ? records.counts.matched + records.counts.offlist + records.counts.check : 0

  const start = async (edition: 'work' | 'evidence') => {
    setStarting(true)
    setError(null)
    try {
      onStartJob(await api.startEsignExport(eventId, { edition }))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setStarting(false)
    }
  }
  const remake = async () => {
    if (!ev) return
    setRebuilding(true)
    setError(null)
    try {
      const r = await api.postEsignEvidence(eventId, ev)
      setRebuild(r)
      editor.syncServer(r.inputs)
      onChanged()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setRebuilding(false)
    }
  }

  const files = [...(records?.files ?? [])].sort().reverse()
  return (
    <div>
      <section className="card" aria-labelledby="s5b-es-print-h">
        <h3 id="s5b-es-print-h" className="s5b-h3">
          서명 넣은 서명부 PDF
        </h3>
        <p className="small muted">
          3단계 서명부 양식에 서명 그림과 서명 시각을 끼우고, 끝에 전자서명 기록표와 담당자 확인 칸을 붙입니다. 서명한 사람은 사전 불참이어도 행에 들어갑니다.
        </p>
        <div className="row-gap wrap">
          <button type="button" disabled={starting || running} onClick={() => void start('work')}>
            업무용(명단 전원)
          </button>
          <button
            type="button"
            className="secondary"
            disabled={starting || running || purpose !== 'evidence'}
            title={purpose !== 'evidence' ? "용도가 '증빙용'이고 재원 확인 기록이 있을 때만" : undefined}
            onClick={() => void start('evidence')}
          >
            증빙용(서명한 행만)
          </button>
          <Badge tone="plain">가져온 서명 {signed}건</Badge>
        </div>
        {purpose !== 'evidence' && (
          <p className="small muted">증빙용은 [설정] 탭에서 용도를 &lsquo;증빙용&rsquo;으로 표시한 뒤에 만듭니다. 그 전에는 종이 서명부가 전원의 증빙입니다.</p>
        )}
        <AttendeeJobLine state={job} />
        {exported && job.job?.id === exported && job.job.state === 'done' && <p className="small">출력이 끝났습니다. 아래 목록에서 여세요.</p>}
        {error && (
          <p className="small error-text" role="alert">
            {error}
          </p>
        )}
        <h4 className="s5b-h4">출력한 파일</h4>
        {files.length === 0 ? (
          <p className="small muted">아직 출력한 서명부가 없습니다.</p>
        ) : (
          <ul className="plain-list">
            {files.map((f) => (
              <li key={f} className="row-gap wrap">
                <span className="small">{f}</span>
                <a className="button secondary small-btn" href={esignFileUrl(eventId, f)} target="_blank" rel="noopener noreferrer">
                  PDF 보기
                </a>
                <FetchButton url={esignFileUrl(eventId, f)} name={f} label="내려받기" />
              </li>
            ))}
          </ul>
        )}
        <p className="small muted">서명부 PDF는 개인정보(성명·서명)가 든 파일입니다. 행사 폴더 private/ 아래에 두고, 보존 기한이 지나면 개인정보 화면에서 지웁니다.</p>
      </section>

      <section className="card" aria-labelledby="s5b-es-evidence-h">
        <h3 id="s5b-es-evidence-h" className="s5b-h3">
          지출 증빙 묶음
        </h3>
        {ev?.purpose === 'evidence' ? (
          <>
            <p className="small">
              <Badge tone="ok">증빙용</Badge> {ev.funding_kind} · {ev.funding}
              {ev.marked_at && <span className="muted"> · {formatStamp(ev.marked_at)} 표시</span>}
              {ev.completed_on && <span className="muted"> · 결의 완결일 {ev.completed_on}</span>}
            </p>
            <p className="small muted">
              증빙용 PDF(서명한 행만)·전자서명 기록표(CSV)·서명 그림 묶음(zip)을 private/retained/esign/ 아래에 두었습니다. 서명이 더 들어왔거나 대조를 고쳤으면 다시
              만드세요.
              {ev.mixed_with_paper && ' 종이 서명부에 서명한 분은 별도 붙임(종이 스캔본)으로 함께 보존합니다.'}
            </p>
            <button type="button" className="secondary" disabled={rebuilding} onClick={() => void remake()}>
              {rebuilding ? '만드는 중…' : '증빙 묶음 다시 만들기'}
            </button>
            {rebuild && <EvidenceResult result={rebuild} />}
          </>
        ) : (
          <p className="small muted">
            출석 확인용입니다. 증빙은 종이 서명부(전원 서명) 스캔본으로 냅니다. 전자서명본을 증빙으로 쓰려면 [설정] 탭에서 표시하세요.
          </p>
        )}
      </section>
    </div>
  )
}
