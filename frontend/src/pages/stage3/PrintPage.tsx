// 인쇄 화면 /events/:id/print/:module (module: nameplate·signin_paper) (stage3-design 7-3 4, 3-1·3-2) — 화면 갈래 B.
// 왼쪽 설정(판형·빈 명패 수·열·순서 등), 가운데 PDF 미리보기(iframe)와 명패 대상·대조 표, 오른쪽 검사 판.
// 명패: 대상 고르기(명단의 명패 여부·문안 — 명단 저장), 1:1 대조(바뀜 판정의 사람별 표시 — 명패 화면 이름 누락·빠짐·바뀜 + 압축, id 기준),
//       [고른 사람 다시 뽑기](only_ids), 대조표 PDF. 서명부: 수집 고지 켬끔, PDF·HWPX, [지출 증빙으로 씀].
// 명단 값은 화면 상태에만 둔다(주소·저장소·console에 남기지 않는다).
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  ApiError,
  api,
  downloadFile,
  errorMessage,
  isRosterConflict,
  NAMEPLATE_LAYOUT_LABELS,
  NAMEPLATE_LAYOUTS,
  PLATE_TEXTS,
  PRINT_MODULES,
  printFileInlineUrl,
  printFileUrl,
  type Attendee,
  type JobView,
  type NameplateInputs,
  type NameplateLayout,
  type PlateText,
  type PrintModuleId,
  type PrintView,
  type SigninInputs,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { ChangeBand } from '../../components/ChangeBand'
import { useJob } from '../../hooks/useJob'
import {
  ConflictBox,
  eventHref,
  FindingCounts,
  FindingsPanel,
  formatStamp,
  JobLine,
  LoadError,
  Stage3Columns,
  Stage3Page,
  useLoad,
} from './common'
import { latestFile, MAIN_FILE_PATTERNS, nameplateTargets, plateMarksById, reprintPicks, type PlateMark } from './screenLogicB'
import './screensB.css'

const TITLES: Record<PrintModuleId, string> = { nameplate: '명패', signin_paper: '서명부(종이)' }
const CHECKLIST = '명패_대조표.pdf'

function isPrintModule(m: string): m is PrintModuleId {
  return (PRINT_MODULES as readonly string[]).includes(m)
}

export default function PrintPage() {
  const { id = '', module = '' } = useParams()
  if (!isPrintModule(module)) {
    return (
      <div className="page">
        <ErrorBox message={`'${module}'은(는) 인쇄 화면이 없습니다.`} />
        <Link to={eventHref(id)}>행사로 돌아가기</Link>
      </div>
    )
  }
  return <PrintScreen key={`${id}/${module}`} eventId={id} module={module} />
}

// ---- 공통 틀 ---------------------------------------------------------------------------

function PrintScreen({ eventId, module }: { eventId: string; module: PrintModuleId }) {
  const view = useLoad(() => api.getPrint(eventId, module), [eventId, module])
  const v = view.data
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobInitial, setJobInitial] = useState<JobView | null>(null)
  const [startError, setStartError] = useState<string | null>(null)
  const [shown, setShown] = useState<string | null>(null)

  // 화면을 다시 열었을 때 돌던 출력 작업을 이어서 본다
  useEffect(() => {
    if (v?.running_job && !jobId) {
      setJobInitial(v.running_job)
      setJobId(v.running_job.id)
    }
  }, [v, jobId])

  const { job, active, error: pollError } = useJob(jobId, jobInitial, {
    onFinish: (j) => {
      void view.reload().then((nv) => {
        if (j.state === 'done' && nv) {
          // 이번 출력으로 새로 생긴 파일(다시 뽑기 이름은 번호순이 시간순이 아니라서)을 먼저 띄운다
          const fresh = nv.files.filter((f) => !before.current.includes(f))
          const pick = prefer.current ? latestFile(fresh, prefer.current) : null
          setShown(pick || defaultFile(module, nv.files))
        }
      })
    },
  })

  // 끝난 뒤 미리보기에 띄울 파일(한 장 다시 뽑기면 재출력 파일)
  const prefer = useRef<RegExp | null>(null)
  const before = useRef<string[]>([])
  const startPrint = async (run: () => Promise<JobView>, preferFile: RegExp | null = null) => {
    prefer.current = preferFile
    before.current = view.data?.files ?? []
    setStartError(null)
    try {
      const j = await run()
      setJobInitial(j)
      setJobId(j.id)
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job') {
        setStartError('출력이 이미 진행 중입니다. 끝난 뒤 다시 누르세요.')
        const nv = await view.reload()
        if (nv?.running_job) {
          setJobInitial(nv.running_job)
          setJobId(nv.running_job.id)
        }
      } else setStartError(errorMessage(e))
    }
  }

  const files = v?.files ?? []
  const current = shown && files.includes(shown) ? shown : defaultFile(module, files)

  return (
    <Stage3Page
      eventId={eventId}
      title={TITLES[module]}
      badges={
        v && (
          <>
            <FindingCounts findings={v.findings} />
            {v.changes.items.length > 0 && <Badge tone="warn">바뀜</Badge>}
            {v.last_export ? <Badge tone="plain">마지막 출력 {formatStamp(v.last_export)}</Badge> : <Badge tone="plain">출력 전</Badge>}
          </>
        )
      }
    >
      {view.error != null && <LoadError error={view.error} onRetry={() => void view.reload()} what={TITLES[module]} />}
      {view.error == null &&
        (module === 'nameplate' ? (
          <NameplateBody
            eventId={eventId}
            view={v}
            busy={active}
            job={job}
            jobError={pollError ?? startError}
            onStart={startPrint}
            preview={<PdfPane eventId={eventId} module={module} files={files} current={current} onPick={setShown} />}
            onShowFile={setShown}
            onRosterSaved={() => void view.reload()}
          />
        ) : (
          <SigninBody
            eventId={eventId}
            view={v}
            busy={active}
            job={job}
            jobError={pollError ?? startError}
            onStart={startPrint}
            onView={(nv) => view.setData(nv)}
            preview={<PdfPane eventId={eventId} module={module} files={files} current={current} onPick={setShown} />}
          />
        ))}
    </Stage3Page>
  )
}

function defaultFile(module: PrintModuleId, files: string[]): string | null {
  if (module === 'nameplate') {
    return latestFile(files, MAIN_FILE_PATTERNS.nameplate) ?? latestFile(files, MAIN_FILE_PATTERNS.nameplate_reprint)
  }
  return latestFile(files, MAIN_FILE_PATTERNS.signin_paper)
}

/** 가운데 PDF 미리보기. 파일을 고르고, 내려받기·새 창 열기. HWPX는 내려받기만. */
function PdfPane({
  eventId,
  module,
  files,
  current,
  onPick,
}: {
  eventId: string
  module: PrintModuleId
  files: string[]
  current: string | null
  onPick: (name: string) => void
}) {
  const [err, setErr] = useState<string | null>(null)
  const pdfs = files.filter((f) => f.toLowerCase().endsWith('.pdf'))
  const others = files.filter((f) => !f.toLowerCase().endsWith('.pdf'))
  const down = async (name: string) => {
    setErr(null)
    try {
      await downloadFile(printFileUrl(eventId, module, name), name)
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  if (files.length === 0) {
    return (
      <section className="card" aria-label="미리보기">
        <h2>미리보기</h2>
        <p className="muted small">아직 출력한 파일이 없습니다. 왼쪽 설정을 확인하고 [출력]을 누르세요.</p>
      </section>
    )
  }
  return (
    <section className="card" aria-labelledby="pv-h">
      <div className="b-head-row">
        <h2 id="pv-h">미리보기</h2>
        <label className="b-inline-field">
          <span className="sr-only">파일</span>
          <select value={current ?? ''} onChange={(e) => onPick(e.target.value)}>
            {pdfs.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </label>
      </div>
      {current ? (
        <>
          <iframe className="b-pdf" title={`${current} 미리보기`} src={printFileInlineUrl(eventId, module, current)} />
          <div className="row-gap wrap b-gap-top">
            <button type="button" className="secondary small-btn" onClick={() => void down(current)}>
              PDF 내려받기
            </button>
            <a className="button secondary small-btn" href={printFileInlineUrl(eventId, module, current)} target="_blank" rel="noopener">
              새 창에서 열기(인쇄)
            </a>
            {others.map((f) => (
              <button key={f} type="button" className="secondary small-btn" onClick={() => void down(f)}>
                {f.toLowerCase().endsWith('.hwpx') ? 'HWPX 내려받기' : '내려받기'}: {f}
              </button>
            ))}
          </div>
        </>
      ) : (
        <p className="muted small">PDF가 없습니다.</p>
      )}
      {err && <p className="small error-text">{err}</p>}
    </section>
  )
}

// ---- 입력 불러오기·저장(두 모듈 공용) -----------------------------------------------------

function useInputs<M extends PrintModuleId>(eventId: string, module: M) {
  type I = M extends 'nameplate' ? NameplateInputs : SigninInputs
  const loaded = useLoad(() => api.getPrintInputs(eventId, module) as Promise<I>, [eventId, module])
  const [draft, setDraft] = useState<I | null>(null)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    if (loaded.data) setDraft(loaded.data)
  }, [loaded.data])
  const dirty = !!draft && !!loaded.data && JSON.stringify(draft) !== JSON.stringify(loaded.data)
  const save = async (resetFont = false): Promise<boolean> => {
    if (!draft) return false
    setSaving(true)
    setErr(null)
    setMsg(null)
    try {
      const saved = (await api.savePrintInputs(eventId, module, draft as never, resetFont)) as I
      loaded.setData(saved)
      setDraft(saved)
      setMsg(resetFont ? '글꼴 고정을 풀었습니다. 다음 출력 글꼴이 새로 고정됩니다.' : '설정을 저장했습니다.')
      return true
    } catch (e) {
      setErr(errorMessage(e))
      return false
    } finally {
      setSaving(false)
    }
  }
  return { loaded, draft, setDraft, dirty, save, saving, msg, err }
}

function SaveLine({ dirty, saving, onSave, msg, err }: { dirty: boolean; saving: boolean; onSave: () => void; msg: string | null; err: string | null }) {
  return (
    <div className="b-save-line">
      <button type="button" className="secondary" disabled={!dirty || saving} onClick={onSave}>
        {saving ? '저장 중…' : '설정 저장'}
      </button>
      {dirty && <span className="small warn-text">저장하지 않은 설정</span>}
      {msg && !dirty && <span className="small muted">{msg}</span>}
      {err && <span className="small error-text">{err}</span>}
    </div>
  )
}

function numberOr(value: string, fallback: number, min: number, max: number): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(max, Math.max(min, Math.round(n)))
}

// ---- 명패 ------------------------------------------------------------------------------

type NpTab = 'preview' | 'targets'

function NameplateBody({
  eventId,
  view,
  busy,
  job,
  jobError,
  onStart,
  preview,
  onShowFile,
  onRosterSaved,
}: {
  eventId: string
  view: PrintView | null
  busy: boolean
  job: JobView | null
  jobError: string | null
  onStart: (run: () => Promise<JobView>, preferFile?: RegExp | null) => Promise<void>
  preview: ReactNode
  onShowFile: (name: string) => void
  onRosterSaved: () => void
}) {
  const inp = useInputs(eventId, 'nameplate')
  const d = inp.draft
  const roster = useLoad(() => api.getRoster(eventId), [eventId])
  const [edits, setEdits] = useState<Record<string, Pick<Attendee, 'nameplate' | 'plate_text'>>>({})
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [tab, setTab] = useState<NpTab>('preview')
  const [rosterSaving, setRosterSaving] = useState(false)
  const [rosterErr, setRosterErr] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)

  // 끝난 출력 뒤 고정 글꼴(font_sha256)이 바뀌므로 입력을 다시 읽는다
  useEffect(() => {
    if (job && job.state === 'done' && !inp.dirty) void inp.loaded.reload()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.state])

  const people: Attendee[] = useMemo(
    () => (roster.data?.attendees ?? []).map((a) => (edits[a.id] ? { ...a, ...edits[a.id] } : a)),
    [roster.data, edits],
  )
  const targets = useMemo(() => nameplateTargets(people, d?.include_attendees ?? false), [people, d?.include_attendees])
  const ordinal = useMemo(() => new Map(targets.map((a, i) => [a.id, i + 1])), [targets])
  const marks = useMemo(() => plateMarksById(view?.changes.people, view?.squeezed_ids), [view?.changes.people, view?.squeezed_ids])
  const rosterDirty = Object.keys(edits).length > 0

  const setEdit = (a: Attendee, patch: Partial<Pick<Attendee, 'nameplate' | 'plate_text'>>) => {
    const base = roster.data?.attendees.find((x) => x.id === a.id)
    if (!base) return
    const next = { nameplate: a.nameplate, plate_text: a.plate_text, ...patch }
    setEdits((m) => {
      const n = { ...m }
      if (next.nameplate === base.nameplate && next.plate_text === base.plate_text) delete n[a.id]
      else n[a.id] = next
      return n
    })
  }

  const saveRoster = async () => {
    const r = roster.data
    if (!r) return
    setRosterSaving(true)
    setRosterErr(null)
    try {
      const saved = await api.saveRoster(eventId, { base_revision: r.revision, attendees: people })
      roster.setData(saved)
      setEdits({})
      onRosterSaved()
    } catch (e) {
      if (isRosterConflict(e)) setConflict(true)
      else setRosterErr(errorMessage(e))
    } finally {
      setRosterSaving(false)
    }
  }

  const print = async (onlyIds?: string[]) => {
    if (inp.dirty && !(await inp.save())) return
    await onStart(
      () => api.startPrint(eventId, 'nameplate', onlyIds ? { only_ids: onlyIds } : {}),
      onlyIds ? MAIN_FILE_PATTERNS.nameplate_reprint : null,
    )
    setTab('preview')
  }

  const pickedIds = targets.filter((a) => picked.has(a.id)).map((a) => a.id)
  const blocked = busy || rosterDirty

  const left = (
    <section className="card" aria-labelledby="np-set-h">
      <h2 id="np-set-h">설정</h2>
      {inp.loaded.error != null && <LoadError error={inp.loaded.error} what="명패 설정" />}
      {d && (
        <>
          <label>
            판형
            <select value={d.layout} onChange={(e) => inp.setDraft({ ...d, layout: e.target.value as NameplateLayout })}>
              {NAMEPLATE_LAYOUTS.map((l) => (
                <option key={l} value={l}>
                  {NAMEPLATE_LAYOUT_LABELS[l]}
                </option>
              ))}
            </select>
          </label>
          {d.layout === 'custom' && (
            <div className="grid-2">
              <label>
                한 면 가로(mm)
                <input type="number" min={20} max={287} value={d.custom_w_mm ?? ''} onChange={(e) => inp.setDraft({ ...d, custom_w_mm: e.target.value ? Number(e.target.value) : null })} />
              </label>
              <label>
                한 면 세로(mm)
                <input type="number" min={20} max={287} value={d.custom_h_mm ?? ''} onChange={(e) => inp.setDraft({ ...d, custom_h_mm: e.target.value ? Number(e.target.value) : null })} />
              </label>
            </div>
          )}
          <label>
            기본 문안
            <select value={d.default_plate_text} onChange={(e) => inp.setDraft({ ...d, default_plate_text: e.target.value as PlateText })}>
              {PLATE_TEXTS.map((t) => (
                <option key={t} value={t}>
                  {plateTextLabel(t)}
                </option>
              ))}
            </select>
          </label>
          <label className="check">
            <input type="checkbox" checked={d.show_event_title} onChange={(e) => inp.setDraft({ ...d, show_event_title: e.target.checked })} />
            위에 행사명 넣기
          </label>
          <label className="check">
            <input type="checkbox" checked={d.bilingual} onChange={(e) => inp.setDraft({ ...d, bilingual: e.target.checked })} />
            영문 성명 함께(국제 행사)
          </label>
          <label className="check">
            <input type="checkbox" checked={d.include_attendees} onChange={(e) => inp.setDraft({ ...d, include_attendees: e.target.checked })} />
            일반 참석자도 기본 대상
          </label>
          <label>
            빈 명패(손글씨용)
            <input type="number" min={0} max={20} value={d.blanks} onChange={(e) => inp.setDraft({ ...d, blanks: numberOr(e.target.value, d.blanks, 0, 20) })} />
          </label>
          <p className="small muted">
            글꼴:{' '}
            {d.font_sha256 ? (
              <>
                처음 출력한 글꼴로 고정됨{' '}
                <button type="button" className="secondary small-btn" disabled={inp.saving || busy} onClick={() => void inp.save(true)}>
                  고정 풀기
                </button>
              </>
            ) : (
              '처음 출력할 때 고정합니다(추가로 뽑은 명패 글꼴이 달라지지 않게).'
            )}
          </p>
          <SaveLine dirty={inp.dirty} saving={inp.saving} onSave={() => void inp.save()} msg={inp.msg} err={inp.err} />
          <hr className="b-rule" />
          <button type="button" disabled={blocked || !d} onClick={() => void print()}>
            명패 출력(대상 {targets.length}명 + 빈 {d.blanks}장)
          </button>
          {rosterDirty && <p className="small warn-text">대상 변경을 먼저 저장하세요(가운데 '대상·대조').</p>}
          <JobLine job={job} error={jobError} />
        </>
      )}
    </section>
  )

  return (
    <Stage3Columns left={left} right={view && <FindingsPanel findings={view.findings} />}>
      <ChangeBand
        changes={view?.changes}
        busy={busy}
        blocked={{ reprint: rosterDirty ? '대상 변경을 먼저 저장하세요' : null }}
        actions={{ reprint: () => void print() }}
      />
      <div className="b-tabs" role="tablist" aria-label="명패 화면">
        <button type="button" role="tab" aria-selected={tab === 'preview'} className={tab === 'preview' ? 'b-tab on' : 'b-tab'} onClick={() => setTab('preview')}>
          미리보기
        </button>
        <button type="button" role="tab" aria-selected={tab === 'targets'} className={tab === 'targets' ? 'b-tab on' : 'b-tab'} onClick={() => setTab('targets')}>
          대상·대조 ({targets.length})
        </button>
      </div>
      {tab === 'preview' ? (
        preview
      ) : (
        <section className="card" aria-labelledby="np-t-h">
          <div className="b-head-row">
            <h2 id="np-t-h">명패 대상과 1:1 대조</h2>
            {view?.files.includes(CHECKLIST) && (
              <button
                type="button"
                className="secondary small-btn"
                onClick={() => {
                  onShowFile(CHECKLIST)
                  setTab('preview')
                }}
              >
                대조표 PDF 보기
              </button>
            )}
          </div>
          <p className="small muted">
            명패 여부·문안을 바꾸면 명단에 저장됩니다(명단이 원천). 표시는 출력 기록과 저장된 명단을 비교한 결과입니다 —
            누락·바뀜은 [고른 사람 다시 뽑기]로 출력하세요. 대조표 PDF에는 제작자·검수자 확인 칸이 있습니다.
          </p>
          {conflict && (
            <ConflictBox
              onReload={() => {
                setConflict(false)
                setEdits({})
                void roster.reload()
              }}
            />
          )}
          {roster.error != null && <LoadError error={roster.error} what="명단" onRetry={() => void roster.reload()} />}
          {roster.data && (
            <TargetTable
              people={people}
              ordinal={ordinal}
              marks={marks}
              picked={picked}
              setPicked={setPicked}
              defaultText={d?.default_plate_text ?? '성명+직위'}
              includeAttendees={d?.include_attendees ?? false}
              onEdit={setEdit}
            />
          )}
          <div className="row-gap wrap b-gap-top">
            <button type="button" className="secondary" disabled={!rosterDirty || rosterSaving} onClick={() => void saveRoster()}>
              {rosterSaving ? '저장 중…' : `대상 변경 저장${rosterDirty ? ` (${Object.keys(edits).length}명)` : ''}`}
            </button>
            {rosterDirty && (
              <button type="button" className="secondary" onClick={() => setEdits({})}>
                되돌리기
              </button>
            )}
            <button type="button" disabled={blocked || pickedIds.length === 0} onClick={() => void print(pickedIds)}>
              고른 {pickedIds.length}명 다시 뽑기
            </button>
            <button
              type="button"
              className="secondary"
              disabled={blocked}
              onClick={() => setPicked(new Set(reprintPicks(targets.map((a) => a.id), marks)))}
            >
              누락·바뀜 고르기
            </button>
          </div>
          {rosterErr && <p className="small error-text">{rosterErr}</p>}
        </section>
      )}
    </Stage3Columns>
  )
}

function plateTextLabel(t: PlateText): string {
  return t === '성명+직위' ? '성명 + 직위' : t === '직위' ? '직위만(공직자 직위명)' : '성명만'
}

const MARK_TONE: Record<PlateMark, 'danger' | 'warn' | 'plain'> = { 누락: 'danger', 바뀜: 'warn', 빠짐: 'plain', 압축: 'warn' }

function TargetTable({
  people,
  ordinal,
  marks,
  picked,
  setPicked,
  defaultText,
  includeAttendees,
  onEdit,
}: {
  people: Attendee[]
  ordinal: Map<string, number>
  marks: Map<string, PlateMark[]> // 사람 id → 대조 표시
  picked: Set<string>
  setPicked: (s: Set<string>) => void
  defaultText: PlateText
  includeAttendees: boolean
  onEdit: (a: Attendee, patch: Partial<Pick<Attendee, 'nameplate' | 'plate_text'>>) => void
}) {
  const [showAll, setShowAll] = useState(false)
  const rows = people
    .filter((a) => showAll || ordinal.has(a.id))
    .sort((x, y) => (ordinal.get(x.id) ?? 1e9) - (ordinal.get(y.id) ?? 1e9))
  const toggle = (id: string) => {
    const n = new Set(picked)
    if (n.has(id)) n.delete(id)
    else n.add(id)
    setPicked(n)
  }
  if (people.length === 0) {
    return <InfoBox>명단이 비어 있습니다. 명단 화면에서 먼저 가져오세요.</InfoBox>
  }
  return (
    <>
      <label className="check">
        <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} />
        대상이 아닌 사람도 보기(명패를 켜려면)
      </label>
      <div className="table-wrap">
        <table className="b-table">
          <thead>
            <tr>
              <th scope="col">
                <span className="sr-only">다시 뽑기 고르기</span>
              </th>
              <th scope="col">순번</th>
              <th scope="col">구분</th>
              <th scope="col">성명</th>
              <th scope="col">대조</th>
              <th scope="col">소속·직위</th>
              <th scope="col">명패</th>
              <th scope="col">문안</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((a) => {
              const n = ordinal.get(a.id)
              const def = a.attendance !== '불참' && (a.category === '내빈' || a.category === '발표자' || (includeAttendees && a.category === '참석자'))
              return (
                <tr key={a.id} className={n ? undefined : 'b-dim'}>
                  <td>
                    {n && (
                      <input type="checkbox" aria-label={`${n}번째 다시 뽑기`} checked={picked.has(a.id)} onChange={() => toggle(a.id)} />
                    )}
                  </td>
                  <td className="num">{n ?? '—'}</td>
                  <td className="nowrap">
                    {a.category}
                    {a.attendance === '불참' && (
                      <>
                        {' '}
                        <Badge tone="plain">불참</Badge>
                      </>
                    )}
                  </td>
                  <td className="nowrap">
                    <strong>{a.name}</strong>
                    {a.name_en && <div className="small muted">{a.name_en}</div>}
                  </td>
                  <td className="nowrap">
                    {/* 성명 바로 뒤 — 좁은 화면에서도 누가 누락·바뀜인지 가로 스크롤 없이 보이게 */}
                    {(marks.get(a.id) ?? []).map((m) => (
                      <Badge key={m} tone={MARK_TONE[m]}>
                        {m}
                      </Badge>
                    ))}
                  </td>
                  <td className="small b-wide">
                    {a.affiliation}
                    {a.position && <div>{a.position}</div>}
                  </td>
                  <td>
                    <select
                      aria-label="명패 여부"
                      value={a.nameplate === null ? 'auto' : a.nameplate ? 'on' : 'off'}
                      onChange={(e) => onEdit(a, { nameplate: e.target.value === 'auto' ? null : e.target.value === 'on' })}
                    >
                      <option value="auto">기본({def ? '켬' : '끔'})</option>
                      <option value="on">켬</option>
                      <option value="off">끔</option>
                    </select>
                  </td>
                  <td>
                    <select
                      aria-label="명패 문안"
                      value={a.plate_text ?? ''}
                      onChange={(e) => onEdit(a, { plate_text: (e.target.value || null) as PlateText | null })}
                    >
                      <option value="" title={plateTextLabel(defaultText)}>
                        기본
                      </option>
                      {PLATE_TEXTS.map((t) => (
                        <option key={t} value={t}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}

// ---- 서명부 -----------------------------------------------------------------------------

const SIGNIN_ORDERS: SigninInputs['order'][] = ['명단 순', '소속별', '가나다']

function SigninBody({
  eventId,
  view,
  busy,
  job,
  jobError,
  onStart,
  onView,
  preview,
}: {
  eventId: string
  view: PrintView | null
  busy: boolean
  job: JobView | null
  jobError: string | null
  onStart: (run: () => Promise<JobView>, preferFile?: RegExp | null) => Promise<void>
  onView: (v: PrintView) => void
  preview: ReactNode
}) {
  const inp = useInputs(eventId, 'signin_paper')
  const d = inp.draft

  const toggleIn = <T,>(list: T[], v: T, on: boolean): T[] => (on ? (list.includes(v) ? list : [...list, v]) : list.filter((x) => x !== v))

  const print = async () => {
    if (inp.dirty && !(await inp.save())) return
    await onStart(() => api.startPrint(eventId, 'signin_paper', {}))
  }

  const left = (
    <section className="card" aria-labelledby="si-set-h">
      <h2 id="si-set-h">설정</h2>
      {inp.loaded.error != null && <LoadError error={inp.loaded.error} what="서명부 설정" />}
      {d && (
        <>
          <p className="small muted">열은 연번·소속·직위·성명·서명으로 고정입니다. 전화·이메일·차량번호는 넣지 않습니다.</p>
          <label>
            내용 한 줄(선택 — 회의비 증빙용 '회의 내용')
            <input value={d.content_line} maxLength={200} onChange={(e) => inp.setDraft({ ...d, content_line: e.target.value })} placeholder="예: 2027년 사업 계획 협의" />
          </label>
          <fieldset>
            <legend>더 넣을 열</legend>
            {(['비고', '영문'] as const).map((c) => (
              <label key={c} className="check">
                <input type="checkbox" checked={d.extra_columns.includes(c)} onChange={(e) => inp.setDraft({ ...d, extra_columns: toggleIn(d.extra_columns, c, e.target.checked) })} />
                {c === '영문' ? '영문 성명' : c}
              </label>
            ))}
          </fieldset>
          <label>
            순서
            <select value={d.order} onChange={(e) => inp.setDraft({ ...d, order: e.target.value as SigninInputs['order'] })}>
              {SIGNIN_ORDERS.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          </label>
          <div className="grid-2">
            <label>
              빈 줄(현장 추가)
              <input type="number" min={0} max={50} value={d.blank_rows} onChange={(e) => inp.setDraft({ ...d, blank_rows: numberOr(e.target.value, d.blank_rows, 0, 50) })} />
            </label>
            <label>
              행 높이(mm)
              <input type="number" min={7} max={20} value={d.row_height_mm} onChange={(e) => inp.setDraft({ ...d, row_height_mm: numberOr(e.target.value, d.row_height_mm, 7, 20) })} />
            </label>
          </div>
          <label className="check">
            <input type="checkbox" checked={d.include_absent} onChange={(e) => inp.setDraft({ ...d, include_absent: e.target.checked })} />
            불참자도 넣기
          </label>
          <label className="check">
            <input type="checkbox" checked={d.notice_line} onChange={(e) => inp.setDraft({ ...d, notice_line: e.target.checked })} />
            쪽 아래 수집 고지(항목·목적·보유·거부권)
          </label>
          {!d.notice_line && <p className="small warn-text">서명은 개인정보입니다. 고지를 끄면 따로 알리세요.</p>}
          <fieldset>
            <legend>파일</legend>
            <label className="check">
              <input type="checkbox" checked={d.formats.includes('pdf')} onChange={(e) => inp.setDraft({ ...d, formats: toggleIn(d.formats, 'pdf', e.target.checked) })} />
              PDF(기본)
            </label>
            <label className="check">
              <input type="checkbox" checked={d.formats.includes('hwpx')} onChange={(e) => inp.setDraft({ ...d, formats: toggleIn(d.formats, 'hwpx', e.target.checked) })} />
              HWPX(한글에서 고칠 때)
            </label>
          </fieldset>
          <SaveLine dirty={inp.dirty} saving={inp.saving} onSave={() => void inp.save()} msg={inp.msg} err={inp.err} />
          <hr className="b-rule" />
          <button type="button" disabled={busy || d.formats.length === 0} onClick={() => void print()}>
            서명부 출력
          </button>
          <JobLine job={job} error={jobError} />
        </>
      )}
    </section>
  )

  return (
    <Stage3Columns left={left} right={view && <FindingsPanel findings={view.findings} />}>
      <ChangeBand
        changes={view?.changes}
        busy={busy || !d}
        blocked={{ reprint: d && d.formats.length === 0 ? '파일 형식을 먼저 고르세요' : null }}
        actions={{ reprint: () => void print() }}
      />
      {preview}
      <EvidenceCard
        eventId={eventId}
        evidence={inp.loaded.data?.evidence ?? null}
        onDone={(v) => {
          onView(v)
          void inp.loaded.reload()
        }}
      />
    </Stage3Columns>
  )
}

/** [지출 증빙으로 씀] — 재원·결의 완결일·서명 받은 스캔본(20MB). 스캔본만 보존 폴더로 간다. */
function EvidenceCard({
  eventId,
  evidence,
  onDone,
}: {
  eventId: string
  evidence: SigninInputs['evidence']
  onDone: (v: PrintView) => void
}) {
  const [open, setOpen] = useState(false)
  const [funding, setFunding] = useState('')
  const [completed, setCompleted] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [inputKey, setInputKey] = useState(0)

  useEffect(() => {
    if (evidence) {
      setFunding(evidence.funding)
      setCompleted(evidence.completed_on ?? '')
    }
  }, [evidence])

  const submit = async () => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      if (file && file.size > 20 * 1024 * 1024) throw new Error('스캔본이 20MB를 넘습니다.')
      const v = await api.postSigninEvidence(eventId, { funding: funding.trim(), completed_on: completed || null, file })
      setFile(null)
      setInputKey((k) => k + 1)
      setMsg(file ? '증빙으로 표시하고 스캔본을 보존 폴더에 넣었습니다.' : '증빙 표시를 저장했습니다.')
      onDone(v)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="ev-h">
      <div className="b-head-row">
        <h2 id="ev-h">지출 증빙</h2>
        {evidence ? <Badge tone="info">증빙으로 씀</Badge> : <Badge tone="plain">표시 안 함</Badge>}
      </div>
      {evidence ? (
        <dl className="b-dl small">
          <dt>재원</dt>
          <dd>{evidence.funding}</dd>
          <dt>표시한 때</dt>
          <dd>{formatStamp(evidence.marked_at)}</dd>
          <dt>결의 완결일</dt>
          <dd>{evidence.completed_on ?? '모름(나중에 입력)'}</dd>
          <dt>보존 만료</dt>
          <dd>{evidence.retain_until ?? '완결일을 넣으면 계산'}</dd>
          <dt>서명 스캔본</dt>
          <dd>{evidence.scan_files.length}개 보존 중</dd>
        </dl>
      ) : (
        <p className="small muted">
          회의비 등 지출 증빙으로 서명부를 쓰면 표시하세요. 서명 받은 스캔본만 개인정보 삭제에서 분리 보존되고(회계 보존 기간),
          앱이 출력한 미서명 PDF는 명단과 함께 지워집니다.
        </p>
      )}
      {!open ? (
        <button type="button" className="secondary" onClick={() => setOpen(true)}>
          {evidence ? '증빙 고치기·스캔본 더하기' : '지출 증빙으로 씀'}
        </button>
      ) : (
        <div className="b-form">
          <label>
            재원(사업명)
            <input value={funding} maxLength={200} onChange={(e) => setFunding(e.target.value)} placeholder="예: 가상 사업단 운영비" />
          </label>
          <label>
            결의 완결일(모르면 비움)
            <input type="date" value={completed} onChange={(e) => setCompleted(e.target.value)} />
          </label>
          <label>
            서명 받은 스캔본(PDF·그림, 20MB)
            <input key={inputKey} type="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.heic,.webp" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          <div className="row-gap wrap">
            <button type="button" disabled={busy || !funding.trim()} onClick={() => void submit()}>
              {busy ? '저장 중…' : '저장'}
            </button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setOpen(false)}>
              닫기
            </button>
          </div>
        </div>
      )}
      {msg && <p className="small muted">{msg}</p>}
      {err && <p className="small error-text">{err}</p>}
    </section>
  )
}

