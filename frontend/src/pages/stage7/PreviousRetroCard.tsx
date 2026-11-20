// '지난 회고' 카드(stage7-design 3-2-6·3-2-7·6-3, 화면 갈래 B) — 행사 화면 위쪽(새 행사를 만든 뒤 이어받기도 여기서)과 회고 화면.
// 후보 고르기(같은 PC 확정 회고 + retro_library/ + 공유 폴더, 사람이 고름 — 자동으로 고르지 않음) · [회고 파일 가져오기](.uouretro.json) →
// 체크리스트(반영함·해당 없음·일정 업무로 만들기) · 같은 장소 지난 메모(읽기만) · 오프셋 제안 [적용]·되돌리기(PATCH /schedule/{key}).
// 이어받기 상태는 carry.json에 상태만 남는다 — 글을 복사하지 않는다(출처를 고치면 따라가고, 출처가 없으면 '원본 없음').
// 지난 회고의 글은 글자로만 그린다(S18).
import { useRef, useState } from 'react'
import {
  api,
  copyText,
  errorMessage,
  type CarryChoice,
  type CarryFile,
  type CarryItemView,
  type CarryView,
  type OffsetSuggestion,
  type OffsetView,
  type RetroCandidate,
  type ScheduleView,
} from '../../api'
import { Badge, InfoBox } from '../../components'
import { formatOffset } from '../../format'
import { AccountingConfirm } from '../stage6/common'
import { useLoad } from '../stage3/common'
import { PlainText, Stage7Error } from './common'
import './stage7retro.css'

/** [일정 업무로 만들기] 기본 오프셋(행사일 기준 일 수). 사람이 고친다. */
export const CARRY_TASK_DEFAULT_OFFSET = -7
/** .uouretro.json 올리기 상한(retro/transfer.MAX_BYTES와 같은 자릿수 — 서버가 정본). */
const IMPORT_ACCEPT = '.json,.uouretro.json,application/json'

/** 체크리스트 저장 본문 — 화면의 상태만(글 없음). */
export function carryFileOf(view: CarryView, patch?: { itemId: string; state: CarryChoice | null }): CarryFile {
  const from = view.from_event_id
  if (!from) return { from_event_id: null, items: [] }
  const items = view.items
    .filter((i) => !i.missing || i.state)
    .map((i) => ({
      from_event_id: from,
      item_id: i.item_id,
      state: (patch && patch.itemId === i.item_id ? patch.state : i.state) as CarryChoice | null,
      task_key: i.task_key,
    }))
    .filter((i) => i.state !== null || i.task_key !== null)
  return { from_event_id: from, items }
}

export default function PreviousRetroCard({
  eventId,
  always = false,
  onScheduleChange,
}: {
  eventId: string
  /** 참이면 읽기 오류도 띄운다(회고 화면). 행사 화면은 오류면 카드를 감춘다 — 행사 화면을 막지 않게. */
  always?: boolean
  /** 일정(사용자 업무·오프셋)이 바뀌었을 때 — 행사 화면이 일정을 다시 읽게. */
  onScheduleChange?: () => void
}) {
  const carry = useLoad<CarryView>(() => api.getRetroCarry(eventId), [eventId])
  const prev = useLoad<RetroCandidate[]>(() => api.getRetroPrevious(eventId), [eventId])
  const fromId = carry.data?.from_event_id ?? null
  const offsets = useLoad<OffsetView | null>(() => (fromId ? api.getRetroOffsetSuggestions(eventId) : Promise.resolve(null)), [eventId, fromId])
  const schedule = useLoad<ScheduleView>(() => api.getSchedule(eventId), [eventId])
  const [err, setErr] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [changeOpen, setChangeOpen] = useState(false)

  // 닫힘(404)·읽기 실패면 카드를 그리지 않는다 — 행사 화면을 막지 않게
  if (carry.error || prev.error) {
    return always ? <Stage7Error error={carry.error ?? prev.error} what="지난 회고" /> : null
  }
  const c = carry.data
  if (!c || !prev.data) return null
  const candidates = prev.data

  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    setErr(null)
    setMsg(null)
    try {
      await fn()
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  const pick = (cand: RetroCandidate | null) =>
    act(async () => {
      carry.setData(await api.saveRetroCarry(eventId, { from_event_id: cand ? cand.id : null, items: [] }))
      setChangeOpen(false)
      void offsets.reload()
    })
  const setState = (it: CarryItemView, state: CarryChoice | null) =>
    act(async () => {
      carry.setData(await api.saveRetroCarry(eventId, carryFileOf(c, { itemId: it.item_id, state })))
    })
  const makeTask = (it: CarryItemView, offset: number, title: string) =>
    act(async () => {
      carry.setData(await api.makeRetroCarryTask(eventId, it.item_id, { offset_days: offset, title: title.trim() || null }))
      setMsg('일정에 사용자 업무를 더했습니다.')
      void schedule.reload()
      onScheduleChange?.()
    })
  const importFile = (file: File) =>
    act(async () => {
      const cand = await api.importRetroLibrary(file)
      await prev.reload()
      setMsg(`'${cand.title}' 회고를 가져왔습니다. 아래 후보에서 고르세요.`)
    })

  const hasAnything = !!c.from_event_id || candidates.length > 0 || c.venue_notes.length > 0
  return (
    <section className="card s7-prev" aria-labelledby="s7-prev-h">
      <h2 id="s7-prev-h">지난 회고</h2>
      {!hasAnything && (
        <p className="small muted">
          이 PC에 이어받을 확정 회고가 없습니다. 지난 담당자에게 받은 회고 파일(.uouretro.json)이 있으면 가져오세요.
        </p>
      )}
      {c.from_event_id ? (
        <ChosenSource view={c} busy={busy} onChange={() => setChangeOpen(true)} />
      ) : (
        candidates.length > 0 && <CandidateList candidates={candidates} busy={busy} onPick={(x) => void pick(x)} />
      )}
      {c.from_event_id && !c.missing && (
        <Checklist items={c.items} busy={busy} onState={(it, s) => void setState(it, s)} onTask={(it, o, t) => void makeTask(it, o, t)} />
      )}
      {c.venue_notes.length > 0 && (
        <div className="s7-prev-venue">
          <h3 className="small">같은 장소 지난 메모</h3>
          <ul className="s7-fact-list">
            {c.venue_notes.map((n, i) => (
              <li key={i}>
                <Badge tone="plain">{n.venue}</Badge> <PlainText text={n.text} /> <span className="small muted">— {n.from_title}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {c.from_event_id && offsets.data && (
        <OffsetPanel
          eventId={eventId}
          view={offsets.data}
          schedule={schedule.data}
          onChanged={() => {
            void offsets.reload()
            void schedule.reload()
            onScheduleChange?.()
          }}
        />
      )}
      <ImportRow busy={busy} onFile={(f) => void importFile(f)} />
      {err ? <Stage7Error error={err} what="지난 회고" /> : null}
      {msg && (
        <p className="small" role="status">
          {msg}
        </p>
      )}
      <AccountingConfirm
        open={changeOpen}
        title="다른 회고를 고를까요?"
        confirmLabel="고른 회고 풀기"
        busy={busy}
        onConfirm={() => void pick(null)}
        onCancel={() => setChangeOpen(false)}
      >
        <p className="small">지금 체크리스트의 반영함·해당 없음 표시가 지워집니다. 이미 만든 일정 업무는 일정에 그대로 남습니다.</p>
      </AccountingConfirm>
    </section>
  )
}

function candidateTags(c: RetroCandidate): string[] {
  const t: string[] = []
  if (c.same_kind) t.push('같은 종류')
  if (c.title_overlap > 0) t.push('제목 비슷')
  if (c.same_venue) t.push('같은 장소')
  if (c.source === 'library') t.push('가져온 파일')
  return t
}

function CandidateList({ candidates, busy, onPick }: { candidates: RetroCandidate[]; busy: boolean; onPick: (c: RetroCandidate) => void }) {
  const [showAll, setShowAll] = useState(false)
  const list = showAll ? candidates : candidates.slice(0, 5)
  return (
    <div>
      <p className="small muted">
        이어받을 회고를 고르세요(같은 종류·제목·장소가 가까운 것부터). 고른 회고의 '다음에 바꿀 점'이 이 행사의 체크리스트가 됩니다.
      </p>
      <ul className="s7-cand-list">
        {list.map((c) => (
          <li key={c.id}>
            <div>
              <strong>
                <PlainText text={c.title} />
              </strong>{' '}
              <span className="small muted">
                {c.date} · {c.kind}
                {c.venue && ` · ${c.venue}`} · 바꿀 점 {c.next_count}개
              </span>
              <div className="s3-badges">
                {candidateTags(c).map((t) => (
                  <Badge key={t} tone={t === '가져온 파일' ? 'info' : 'plain'}>
                    {t}
                  </Badge>
                ))}
              </div>
            </div>
            <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onPick(c)} aria-label={`${c.title} 회고 이어받기`}>
              이어받기
            </button>
          </li>
        ))}
      </ul>
      {candidates.length > 5 && (
        <button type="button" className="s7-linkbtn small" onClick={() => setShowAll((x) => !x)}>
          {showAll ? '앞 5건만' : `${candidates.length}건 모두 보기`}
        </button>
      )}
    </div>
  )
}

function ChosenSource({ view, busy, onChange }: { view: CarryView; busy: boolean; onChange: () => void }) {
  const done = view.items.filter((i) => i.state).length
  return (
    <div className="s7-status small">
      {view.missing ? <Badge tone="warn">원본 없음</Badge> : <Badge tone="ok">이어받는 중</Badge>}
      <strong>
        <PlainText text={view.source?.title ?? '지난 행사'} />
      </strong>
      {view.source && (
        <span className="muted">
          {view.source.date} · {view.source.kind}
        </span>
      )}
      {!view.missing && (
        <span>
          체크 {done}/{view.items.length}
        </span>
      )}
      <button type="button" className="s7-linkbtn" disabled={busy} onClick={onChange}>
        다른 회고 고르기
      </button>
      {view.missing && (
        <p className="small muted">
          고른 회고의 원래 폴더를 찾지 못했습니다(옮겼거나 지웠음). 체크 표시만 남아 있습니다 — 다른 회고를 고르거나 파일로 가져오세요.
        </p>
      )}
    </div>
  )
}

const STATE_TONE: Record<string, 'ok' | 'plain' | 'info'> = { 반영함: 'ok', '해당 없음': 'plain', '일정 업무로': 'info' }

function Checklist({
  items,
  busy,
  onState,
  onTask,
}: {
  items: CarryItemView[]
  busy: boolean
  onState: (it: CarryItemView, s: CarryChoice | null) => void
  onTask: (it: CarryItemView, offset: number, title: string) => void
}) {
  if (items.length === 0) return <p className="small muted">고른 회고에 '다음에 바꿀 점'이 없습니다.</p>
  return (
    <ul className="s7-carry-list" aria-label="이어받은 다음에 바꿀 점">
      {items.map((it) => (
        <CarryRow key={it.item_id} item={it} busy={busy} onState={onState} onTask={onTask} />
      ))}
    </ul>
  )
}

function CarryRow({
  item,
  busy,
  onState,
  onTask,
}: {
  item: CarryItemView
  busy: boolean
  onState: (it: CarryItemView, s: CarryChoice | null) => void
  onTask: (it: CarryItemView, offset: number, title: string) => void
}) {
  const [taskOpen, setTaskOpen] = useState(false)
  const [offset, setOffset] = useState(CARRY_TASK_DEFAULT_OFFSET)
  const [title, setTitle] = useState(item.text.slice(0, 120))
  if (item.missing) {
    return (
      <li className="s7-carry-item missing">
        <Badge tone="warn">원본에서 지워짐</Badge> {item.state && <Badge tone="plain">{item.state}</Badge>}
      </li>
    )
  }
  return (
    <li className="s7-carry-item">
      <div>
        <Badge tone="plain">{item.area}</Badge> <PlainText text={item.text} /> {item.state && <Badge tone={STATE_TONE[item.state] ?? 'plain'}>{item.state}</Badge>}
      </div>
      <div className="row-gap wrap small">
        <button
          type="button"
          className={item.state === '반영함' ? 'small-btn' : 'secondary small-btn'}
          aria-pressed={item.state === '반영함'}
          disabled={busy}
          onClick={() => onState(item, item.state === '반영함' ? null : '반영함')}
        >
          반영함
        </button>
        <button
          type="button"
          className={item.state === '해당 없음' ? 'small-btn' : 'secondary small-btn'}
          aria-pressed={item.state === '해당 없음'}
          disabled={busy}
          onClick={() => onState(item, item.state === '해당 없음' ? null : '해당 없음')}
        >
          해당 없음
        </button>
        {item.task_key ? (
          <span className="muted">일정 업무 있음</span>
        ) : (
          <button type="button" className="secondary small-btn" disabled={busy} aria-expanded={taskOpen} onClick={() => setTaskOpen((x) => !x)}>
            일정 업무로 만들기
          </button>
        )}
      </div>
      {taskOpen && !item.task_key && (
        <div className="row-gap wrap s7-inline-edit">
          <label className="small s7-grow">
            업무 이름
            <input value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label className="small">
            행사일 기준(일)
            <input
              type="number"
              min={-365}
              max={365}
              value={offset}
              onChange={(e) => setOffset(Math.max(-365, Math.min(365, Math.round(Number(e.target.value) || 0))))}
            />
          </label>
          <span className="small muted">{formatOffset(offset)}</span>
          <button
            type="button"
            className="small-btn"
            disabled={busy}
            onClick={() => {
              onTask(item, offset, title)
              setTaskOpen(false)
            }}
          >
            업무 만들기
          </button>
        </div>
      )}
    </li>
  )
}

function OffsetPanel({
  eventId,
  view,
  schedule,
  onChanged,
}: {
  eventId: string
  view: OffsetView
  schedule: ScheduleView | null
  onChanged: () => void
}) {
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<OffsetSuggestion | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const overridden = (schedule?.tasks ?? []).filter((t) => t.offset_override != null)
  if (view.suggestions.length === 0 && overridden.length === 0 && view.feature_request_drafts.length === 0) return null
  const patch = async (key: string, body: { offset_override?: number; clear_offset_override?: boolean }) => {
    setBusy(key)
    setErr(null)
    try {
      await api.patchTask(eventId, key, body)
      onChanged()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="s7-offsets">
      <h3 className="small">일정 시작 시점 제안</h3>
      {view.suggestions.length > 0 && (
        <p className="small muted">지난 회고에서 3일 이상 늦었고 아쉬운 점의 근거가 된 업무입니다. 자동으로 바꾸지 않습니다 — [적용]을 눌러야 이 행사 일정만 바뀝니다.</p>
      )}
      <ul className="s7-fact-list">
        {view.suggestions.map((s) => (
          <li key={s.task_key}>
            <PlainText text={s.message} />{' '}
            <button
              type="button"
              className="small-btn"
              disabled={busy !== null}
              onClick={() => (s.has_override ? setConfirm(s) : void patch(s.task_key, { offset_override: s.suggested_offset }))}
            >
              적용
            </button>
          </li>
        ))}
      </ul>
      {overridden.length > 0 && (
        <>
          <p className="small muted">이 행사에서 시작 시점을 바꾼 업무</p>
          <ul className="s7-fact-list">
            {overridden.map((t) => (
              <li key={t.key}>
                {t.title} · {formatOffset(t.offset_override ?? 0)}
                {t.default_offset_days != null && <span className="small muted"> (기본 {formatOffset(t.default_offset_days)})</span>}{' '}
                <button type="button" className="secondary small-btn" disabled={busy !== null} onClick={() => void patch(t.key, { clear_offset_override: true })}>
                  되돌리기
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {view.feature_request_drafts.length > 0 && (
        <InfoBox>
          같은 업무가 지난 행사 여러 건에서 늦었습니다. 기본 시작 시점을 바꾸려면 기능 요청으로 알려 주세요(자동으로 보내지 않음).
          {view.feature_request_drafts.map((d, i) => (
            <div key={i} className="s7-draft">
              <PlainText className="small" text={d} />{' '}
              <button
                type="button"
                className="secondary small-btn"
                onClick={() => void copyText(d).then((ok) => setCopied(ok ? '초안을 복사했습니다. 기능 요청 탭에 붙여 넣으세요.' : '복사하지 못했습니다.'))}
              >
                초안 복사
              </button>
            </div>
          ))}
          {copied && (
            <p className="small" role="status">
              {copied}
            </p>
          )}
        </InfoBox>
      )}
      {err && <p className="small error-text">{err}</p>}
      <AccountingConfirm
        open={confirm !== null}
        title="이미 바꾼 시작 시점을 덮어쓸까요?"
        confirmLabel="덮어쓰기"
        busy={busy !== null}
        onConfirm={() => {
          const s = confirm
          setConfirm(null)
          if (s) void patch(s.task_key, { offset_override: s.suggested_offset })
        }}
        onCancel={() => setConfirm(null)}
      >
        {confirm && (
          <p className="small">
            {confirm.title}: 지금 {formatOffset(confirm.current_offset)} → {formatOffset(confirm.suggested_offset)}
          </p>
        )}
      </AccountingConfirm>
    </div>
  )
}

function ImportRow({ busy, onFile }: { busy: boolean; onFile: (f: File) => void }) {
  const ref = useRef<HTMLInputElement | null>(null)
  return (
    <div className="row-gap wrap s7-import">
      <input
        ref={ref}
        type="file"
        accept={IMPORT_ACCEPT}
        className="sr-only"
        aria-label="회고 파일 고르기"
        tabIndex={-1}
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) onFile(f)
        }}
      />
      <button type="button" className="secondary small-btn" disabled={busy} onClick={() => ref.current?.click()}>
        회고 파일 가져오기
      </button>
      <span className="small muted">다른 PC에서 [회고 내보내기]로 만든 .uouretro.json</span>
    </div>
  )
}
