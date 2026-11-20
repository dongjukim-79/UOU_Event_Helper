// 개인정보 화면 /events/:id/privacy (stage3-design 7-3 8, 2-9) — 화면 갈래 A.
// 기한 둘(차량번호·연락처 = 행사 종료일 + 5일 / 명단 = 정산 완료 + 5일, 표시 없으면 default_deadline D+19),
// [정산 완료 표시], 항목표(값 없이 종류·파일 수·건수·크기, '이름이 든 글 문서' 포함), 고른 범위의 삭제 미리보기 →
// 확인 문구(confirm_phrase)를 그대로 입력 → 삭제(422 purge_confirm, 409 job), 보존 목록(결의 완결일 입력), 삭제 기록, 한계 문구.
// 이 화면은 값(이름·연락처·차량번호)을 보이지 않는다.
import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ApiError, api, errorMessage, type DeletionRecord, type PrivacyItem, type PrivacyView, type RetainedItem } from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { CautionBox, LoadError, SharedFolderWarning, Stage3Page, formatStamp, useLoad } from './common'
import { formatBytes, formatDate, todayIso } from './rosterUtil'
import './privacy.css'

/** 차량번호·연락처 범위(행사 종료일 + 5일 기한). 백엔드 purge.CONTACT_SCOPES와 같다. */
const CONTACT_SCOPES = ['roster:car_plate', 'roster:contact']
/** 이름 사전이 있어야 지울 수 있는 범위와 그 사전 범위. */
const DOCS_SCOPE = 'outputs:names'
const NAME_BOOK_SCOPES = ['private/roster', 'private/names']
/** 삭제 기록·완료 알림에 쓰는 짧은 이름(항목표에는 서버의 긴 이름). */
const SHORT_LABELS: Record<string, string> = {
  'roster:car_plate': '차량번호',
  'roster:contact': '연락처',
  'outputs:names': '글 문서 이름',
  'private/roster': '명단',
  'private/names': '이름 사전',
  'private/outputs': '이름 든 출력물',
  'private/seating': '자리배치',
  'private/esign': '전자서명 기록',
  'private/survey': '만족도 응답 원본',
  'private/retro': '회고 붙여 넣은 의견',
  'private/other': '그 밖의 개인정보 파일',
  'retained:expired': '보존 끝난 증빙 스캔본',
  'remote:webapp': '구글 쪽 응답 원본',
  'photos': '현장 사진(작성 사본)',
}

// 삭제 기록에만 나오는 범위(이 화면의 지우기 목록 밖). 영수증 원본은 영수증 화면 [목록]에서 지운다
const RECORD_ONLY_LABELS: Record<string, string> = {
  'receipts:originals': '영수증 원본',
}

export default function PrivacyPage() {
  const { id = '' } = useParams()
  const privacy = useLoad(() => api.getPrivacy(id), [id])
  const v = privacy.data
  const [scopes, setScopes] = useState<string[]>([])
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<DeletionRecord | null>(null)
  const [settleOn, setSettleOn] = useState(todayIso())

  const labels = useMemo(
    () => new Map([...Object.entries(RECORD_ONLY_LABELS), ...(v?.items ?? []).map((i) => [i.scope, SHORT_LABELS[i.scope] ?? i.label] as const)]),
    [v],
  )

  const set = (nv: PrivacyView) => {
    privacy.setData(nv)
  }

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const settle = (clear: boolean) =>
    run(async () => {
      set(await api.markSettled(id, clear ? { clear: true } : { on: settleOn || null }))
    })

  const purge = () =>
    run(async () => {
      try {
        const rec = await api.purgePrivacy(id, { scopes, confirm })
        setDone(rec)
        setScopes([])
        setConfirm('')
        await privacy.reload()
      } catch (e) {
        if (e instanceof ApiError && e.code === 'purge_confirm') throw new Error('확인 문구가 다릅니다. 보이는 문구를 그대로 적으세요.')
        if (e instanceof ApiError && e.status === 409 && e.code === 'job')
          throw new Error('이 행사에서 도는 작업(생성·출력·주차 등록)이 끝난 뒤에 지우세요.')
        throw e
      }
    })

  return (
    <Stage3Page eventId={id} title="개인정보 보관·삭제">
      {privacy.error != null && !v && <LoadError error={privacy.error} onRetry={() => void privacy.reload()} what="개인정보 화면" />}
      {v && <SharedFolderWarning show={v.shared_folder_warning} />}
      {v && v.alerts.length > 0 && (
        <CautionBox>
          <strong>기한 알림</strong>
          <ul>
            {v.alerts.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        </CautionBox>
      )}
      {error && <ErrorBox message={error} />}
      {done && <DoneBox rec={done} labels={labels} onClose={() => setDone(null)} />}

      {v && (
        <div className="pv-layout">
          <div className="pv-main">
            <Deadlines view={v} settleOn={settleOn} onSettleOn={setSettleOn} busy={busy} onSettle={(c) => void settle(c)} />
            <Items
              items={v.items}
              scopes={scopes}
              onScopes={(s) => {
                setScopes(s)
                setDone(null)
              }}
            />
            {scopes.length > 0 && (
              <PurgePreview
                view={v}
                scopes={scopes}
                confirm={confirm}
                onConfirm={setConfirm}
                busy={busy}
                onPurge={() => void purge()}
                onCancel={() => {
                  setScopes([])
                  setConfirm('')
                }}
              />
            )}
            <Retained items={v.retained} busy={busy} onSave={(path, d) => void run(async () => set(await api.setRetainedDate(id, { path, completed_on: d })))} />
            <Deletions records={v.deletions} labels={labels} />
          </div>
          <aside className="pv-side" aria-label="알아 둘 것">
            <section className="card">
              <h2>알아 둘 것</h2>
              <ul className="small pv-notes">
                {v.notes.map((n) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
              <p className="small muted">
                근거: 교내 개인정보보호 관리 규정 제12조(불필요하게 된 날부터 5일 이내 파기, 파기 기록), 개인정보 보호법 제21조.
              </p>
            </section>
          </aside>
        </div>
      )}
    </Stage3Page>
  )
}

// ---- 기한 ----------------------------------------------------------------------------------

function Deadlines({
  view,
  settleOn,
  onSettleOn,
  busy,
  onSettle,
}: {
  view: PrivacyView
  settleOn: string
  onSettleOn: (d: string) => void
  busy: boolean
  onSettle: (clear: boolean) => void
}) {
  const s = view.state
  const today = todayIso()
  const over = (d: string | null) => !!d && d < today
  return (
    <section className="card" aria-labelledby="pv-dl-h">
      <h2 id="pv-dl-h">파기 기한</h2>
      <div className="pv-deadlines">
        <div className="pv-deadline">
          <h3>차량번호·연락처</h3>
          <p className="pv-date">
            {s.contact_deadline ? formatDate(s.contact_deadline) : <span className="muted">행사 날짜 없음</span>}
            {over(s.contact_deadline) && !s.contact_purged_at && (
              <>
                {' '}
                <Badge tone="danger">기한 지남</Badge>
              </>
            )}
            {s.contact_purged_at && (
              <>
                {' '}
                <Badge tone="ok">지움</Badge>
              </>
            )}
          </p>
          <p className="small muted">
            행사 종료일 + 5일. 주차·안내 목적은 행사 당일로 끝나므로 행사 다음 날부터 지울 수 있습니다.
            {s.contact_purged_at && ` 지운 때: ${formatStamp(s.contact_purged_at)}`}
          </p>
        </div>
        <div className="pv-deadline">
          <h3>명단 전체</h3>
          <p className="pv-date">
            {s.deadline ? (
              formatDate(s.deadline)
            ) : view.default_deadline ? (
              <>
                {formatDate(view.default_deadline)} <Badge tone="plain">정산 표시 없음 — D+19</Badge>
              </>
            ) : (
              <span className="muted">정해지지 않음</span>
            )}
            {over(s.deadline ?? view.default_deadline) && (
              <>
                {' '}
                <Badge tone="danger">기한 지남</Badge>
              </>
            )}
          </p>
          <p className="small muted">
            결과보고·지출 증빙에 명단(참석 인원·증빙 서명부)이 쓰이므로, 정산이 끝나 명단이 더 필요 없는 날 + 5일이 기한입니다.
          </p>
          {s.settled_at ? (
            <div className="row-gap wrap">
              <span className="small">정산 완료 표시: {formatDate(s.settled_at)}</span>
              <button type="button" className="secondary small-btn" disabled={busy} onClick={() => onSettle(true)}>
                표시 지우기
              </button>
            </div>
          ) : (
            <div className="row-gap wrap pv-settle">
              <label>
                정산 완료일
                <input type="date" value={settleOn} onChange={(e) => onSettleOn(e.target.value)} />
              </label>
              <button type="button" className="secondary" disabled={busy || !settleOn} onClick={() => onSettle(false)}>
                정산 완료 — 명단이 더 필요 없음
              </button>
            </div>
          )}
        </div>
      </div>
      {s.last_purge_at && <p className="small muted">마지막 삭제: {formatStamp(s.last_purge_at)}</p>}
    </section>
  )
}

// ---- 항목표 -------------------------------------------------------------------------------

function Items({ items, scopes, onScopes }: { items: PrivacyItem[]; scopes: string[]; onScopes: (s: string[]) => void }) {
  const has = new Set(scopes)
  const all = items.map((i) => i.scope)
  // 7단계: 남김 권장 줄(결재 완료 확인 전의 현장 사진)은 [전체 고르기]에 넣지 않는다(stage7-design 2-7)
  const allPick = items.filter((i) => i.suggest_delete !== false).map((i) => i.scope)
  const nonEmpty = (i: PrivacyItem) => i.files + i.records > 0
  return (
    <section className="card" aria-labelledby="pv-items-h">
      <h2 id="pv-items-h">보관 중인 개인정보</h2>
      <p className="small muted">값은 보이지 않고 종류·파일 수·건수만 보입니다. 지울 범위를 고르면 아래에 삭제 미리보기가 열립니다.</p>
      <div className="table-wrap">
        <table className="pv-items">
          <thead>
            <tr>
              <th scope="col" className="pv-c-sel">
                <span className="sr-only">고르기</span>
              </th>
              <th scope="col">종류</th>
              <th scope="col" className="num">
                파일
              </th>
              <th scope="col" className="num">
                건수
              </th>
              <th scope="col" className="num">
                크기
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.scope} className={nonEmpty(i) ? undefined : 'past'}>
                <td className="pv-c-sel">
                  <input
                    type="checkbox"
                    aria-label={`${i.label} 지우기 고르기`}
                    checked={has.has(i.scope)}
                    onChange={(e) => onScopes(e.target.checked ? [...scopes, i.scope] : scopes.filter((x) => x !== i.scope))}
                  />
                </td>
                <td>
                  {i.label}
                  {CONTACT_SCOPES.includes(i.scope) && (
                    <>
                      {' '}
                      <Badge tone="plain">행사 종료일 + 5일</Badge>
                    </>
                  )}
                  {i.suggest_delete === true && (
                    <>
                      {' '}
                      <Badge tone="plain">결재 완료 — 지움 권장</Badge>
                    </>
                  )}
                  {i.suggest_delete === false && (
                    <>
                      {' '}
                      <Badge tone="warn">결재 완료 확인 전 — 남김 권장</Badge>
                    </>
                  )}
                </td>
                <td className="num">{i.files}</td>
                <td className="num">{i.records}</td>
                <td className="num nowrap">{formatBytes(i.bytes)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row-gap wrap">
        <button type="button" className="secondary small-btn" onClick={() => onScopes(all.filter((s) => CONTACT_SCOPES.includes(s)))}>
          차량번호·연락처만 고르기
        </button>
        <button type="button" className="secondary small-btn" onClick={() => onScopes(allPick)}>
          전체 고르기
        </button>
        {scopes.length > 0 && (
          <button type="button" className="secondary small-btn" onClick={() => onScopes([])}>
            고름 풀기
          </button>
        )}
      </div>
    </section>
  )
}

// ---- 삭제 미리보기·실행 ---------------------------------------------------------------------

function PurgePreview({
  view,
  scopes,
  confirm,
  onConfirm,
  busy,
  onPurge,
  onCancel,
}: {
  view: PrivacyView
  scopes: string[]
  confirm: string
  onConfirm: (s: string) => void
  busy: boolean
  onPurge: () => void
  onCancel: () => void
}) {
  const chosen = view.items.filter((i) => scopes.includes(i.scope))
  const files = chosen.reduce((n, i) => n + i.files, 0)
  const records = chosen.reduce((n, i) => n + i.records, 0)
  const docs = view.items.find((i) => i.scope === DOCS_SCOPE)
  const losesBook = NAME_BOOK_SCOPES.some((s) => scopes.includes(s)) && !scopes.includes(DOCS_SCOPE) && !!docs && docs.files > 0
  const ok = confirm === view.confirm_phrase
  return (
    <section className="card pv-purge" aria-labelledby="pv-purge-h">
      <h2 id="pv-purge-h">삭제 미리보기</h2>
      <ul className="pv-purge-list">
        {chosen.map((i) => (
          <li key={i.scope}>
            <strong>{i.label}</strong>
            <span className="small muted">
              {' '}
              파일 {i.files}개 · {i.records}건 · {formatBytes(i.bytes)}
            </span>
          </li>
        ))}
      </ul>
      <p className="small">
        모두 파일 {files}개, {records}건을 휴지통 없이 바로 지웁니다. 되돌릴 수 없습니다.
      </p>
      {scopes.includes(DOCS_SCOPE) && (
        <p className="small warn-text">
          글 문서의 이름은 표식(〔내빈:n〕·〔이름〕)으로 바꾸고, 이름이 든 내보낸 파일(HWPX·PDF)은 지웁니다. 다시 내보내면 이름이 들어가지 않습니다.
        </p>
      )}
      {losesBook && (
        <CautionBox>
          명단·이름 사전을 지우면 나중에는 글 문서에서 이름을 찾을 수 없어, 글 문서({docs?.files}개)의 이름도 함께 표식으로 바꾸고 이름이 든
          내보낸 파일을 지웁니다.
        </CautionBox>
      )}
      <label>
        확인 문구 — 아래 문구를 그대로 적으세요: <span className="pv-phrase">{view.confirm_phrase}</span>
        <input value={confirm} onChange={(e) => onConfirm(e.target.value)} autoComplete="off" spellCheck={false} />
      </label>
      <div className="actions">
        <button type="button" className="secondary" disabled={busy} onClick={onCancel}>
          그만두기
        </button>
        <button type="button" className="danger" disabled={busy || !ok} onClick={onPurge}>
          {busy ? '지우는 중…' : `고른 ${chosen.length}개 범위 지우기`}
        </button>
      </div>
    </section>
  )
}

function DoneBox({ rec, labels, onClose }: { rec: DeletionRecord; labels: Map<string, string>; onClose: () => void }) {
  const total = Object.values(rec.counts).reduce((a, b) => a + b, 0)
  return (
    <InfoBox>
      <strong>지웠습니다.</strong> {rec.scopes.map((s) => labels.get(s) ?? s).join(', ')} — 모두 {total}건. 삭제 기록에 남겼습니다(값 없음).
      {rec.kept.length > 0 && <div className="small">남긴 것: {rec.kept.join(' / ')}</div>}
      <div className="notice-actions">
        <button type="button" className="secondary small-btn" onClick={onClose}>
          닫기
        </button>
      </div>
    </InfoBox>
  )
}

// ---- 보존 -----------------------------------------------------------------------------------

function Retained({ items, busy, onSave }: { items: RetainedItem[]; busy: boolean; onSave: (path: string, d: string | null) => void }) {
  return (
    <section className="card" aria-labelledby="pv-ret-h">
      <h2 id="pv-ret-h">보존 중인 증빙(회계)</h2>
      <p className="small muted">
        지출 증빙으로 올린 서명 받은 스캔본만 따로 보존합니다. 보존 기간은 결의(기록물 처리) 완결일의 다음 학년도 3월 1일부터 5년입니다.
        영수증 원본은 전체 삭제·만료 삭제에 들지 않고, 영수증 화면 [목록]에서 사람이 지울 때까지 보존합니다.
      </p>
      {items.length === 0 ? (
        <p className="small muted">보존 중인 파일이 없습니다.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">파일</th>
                <th scope="col">근거</th>
                <th scope="col">결의 완결일</th>
                <th scope="col">보존 기한</th>
              </tr>
            </thead>
            <tbody>
              {items.map((r) => (
                <RetainedRow key={r.path} r={r} busy={busy} onSave={onSave} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function RetainedRow({ r, busy, onSave }: { r: RetainedItem; busy: boolean; onSave: (path: string, d: string | null) => void }) {
  const [d, setD] = useState(r.completed_on ?? '')
  useEffect(() => setD(r.completed_on ?? ''), [r.completed_on])
  const changed = (d || null) !== r.completed_on
  if (r.root === 'receipts') {
    // 영수증 원본: 완결일·만료일이 없다 — 영수증 화면에서 사람이 지울 때까지 보존
    return (
      <tr>
        <td className="small">
          {r.kind} <span className="muted">{r.path}</span>
        </td>
        <td className="small">{r.basis}</td>
        <td className="small muted">—</td>
        <td className="small">영수증 화면에서 지울 때까지</td>
      </tr>
    )
  }
  return (
    <tr>
      <td className="small">
        {r.kind} <span className="muted">{r.path}</span>
      </td>
      <td className="small">{r.basis}</td>
      <td>
        <div className="row-gap">
          <input type="date" aria-label={`${r.path} 결의 완결일`} value={d} onChange={(e) => setD(e.target.value)} />
          <button type="button" className="secondary small-btn" disabled={busy || !changed} onClick={() => onSave(r.path, d || null)}>
            저장
          </button>
        </div>
      </td>
      <td className="nowrap">{r.retain_until ? formatDate(r.retain_until) : <Badge tone="warn">완결일 입력 필요</Badge>}</td>
    </tr>
  )
}

// ---- 삭제 기록 -----------------------------------------------------------------------------

function Deletions({ records, labels }: { records: DeletionRecord[]; labels: Map<string, string> }) {
  return (
    <section className="card" aria-labelledby="pv-log-h">
      <h2 id="pv-log-h">삭제 기록</h2>
      {records.length === 0 ? (
        <p className="small muted">아직 지운 기록이 없습니다.</p>
      ) : (
        <div className="table-wrap">
          <table className="pv-log">
            <thead>
              <tr>
                <th scope="col">때</th>
                <th scope="col">범위</th>
                <th scope="col">건수</th>
                <th scope="col">남긴 것</th>
                <th scope="col">부서</th>
              </tr>
            </thead>
            <tbody>
              {records.map((r, i) => (
                <tr key={`${r.at}-${i}`}>
                  <td className="nowrap small">{formatStamp(r.at)}</td>
                  <td className="small">{r.scopes.map((s) => labels.get(s) ?? s).join(', ')}</td>
                  <td className="small">
                    {Object.entries(r.counts)
                      .filter(([, n]) => n > 0)
                      .map(([k, n]) => `${labels.get(k) ?? k} ${n}`)
                      .join(' · ') || '0'}
                  </td>
                  <td className="small">{r.kept.join(' / ')}</td>
                  <td className="small">{r.by_department}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
