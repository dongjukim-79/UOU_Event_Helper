// 요청함 — 분석과 분석 보고서(docs/stage7-design.md 3-3-4~3-3-7·5-3, 화면 갈래 A).
// 보고서는 코드가 짓는 표다(AI 서술 없음). v1 기본 흐름: 요청 표 → 요청마다 상태·답(저장 = 보냄) → 채택한 요청의 이슈 초안.
// - [분석]: 설정에서 고른 AI로 1건씩. 진행 'n/N 분석'·[중지](끝난 요청 결과만 남음). (선택) 묶기
// - 주입 표시·요약 실패·종류 불일치는 '주의' 표와 줄 표시로. 요청 원문·AI 요약은 글자로만(S18)
// - 상태·답 저장은 그 자리에서 요청함에 보낸다. 보내지 못한 것만 [보내지 못한 상태 다시 보내기]
// - 답·요약 고침은 게이트(다른 요청 글·요청자 번호·개인정보 형태)에 걸리면 422 gate — 위치를 보인다
// - 이슈 번호는 동료에게 보이지 않는다
// - 1.8 판별 추천(고칠 만함·검토 필요·보류·범위 밖·중복 추정)은 배지와 이유 한 줄로만. 상태는 관리자가 고르고 저장한다
//   ([추천대로 고르기]는 상태 칸에 넣기만 함). 보낸 사람이 AI로 정리한 요청서가 함께 오면 '정리본 함께' 표시
import { useEffect, useMemo, useState } from 'react'
import {
  api,
  ApiError,
  FR_KIND_LABELS,
  FR_STATUSES,
  INBOX_GROUP_DECISIONS,
  type FRStatus,
  type InboxGroupPatch,
  type InboxGroupRow,
  type InboxItemRow,
  type InboxItemSaved,
  type InboxPushResult,
  type InboxReportView,
  type IssueTarget,
  type ModuleView,
} from '../../api'
import { Badge } from '../../components'
import { useLoad } from '../stage3/common'
import { formatAt, PlainText, Stage7Error, Stage7JobLine, useStage7Job } from './common'
import {
  adoptable,
  filterItems,
  isFlagged,
  itemEditOf,
  itemPatchOf,
  parseIssueNo,
  screenLabel,
  statusForVerdict,
  unpushedCount,
  VERDICT_LABELS,
  verdictTone,
  type ItemFilter,
} from './frScreenLogic'
import { IssueDraftPanel } from './InboxIssueDraft'

const AI_KIND_LABELS: Record<string, string> = {
  ...FR_KIND_LABELS,
  out_of_scope: '범위 밖',
  unclear: '불분명',
}
const SUMMARY_STATE_LABELS: Record<string, string> = {
  none: '분석 전',
  ok: '',
  summary_failed: '요약 실패 — 원문 확인',
  failed: '분석 실패',
  edited: '고친 요약',
}
const SOURCE_LABELS: Record<string, string> = { webapp: '웹 앱', file: '파일' }
const RELATION_LABELS: Record<string, string> = { duplicate: '같은 변경', related: '같은 주제' }

function kindLabel(k: string | null | undefined): string {
  return k ? AI_KIND_LABELS[k] ?? k : '—'
}

/** 모듈 id → 화면 이름(등록부). 모르면 id 그대로, 'unknown'은 '모름'. */
type ModName = (id: string | null | undefined) => string
function moduleNamer(mods: ModuleView[] | null | undefined): ModName {
  return (id) => (!id ? '—' : id === 'unknown' ? '모름' : mods?.find((m) => m.id === id)?.name ?? id)
}



export function InboxReport({ aiAvailable, reloadKey }: { aiAvailable: boolean; reloadKey: number }) {
  const report = useLoad<InboxReportView>(() => api.getInboxReport(), [reloadKey])
  const mods = useLoad<ModuleView[]>(() => api.getModules(), [])
  const modName = moduleNamer(mods.data)
  const r = report.data
  const [cluster, setCluster] = useState(false)
  const [redo, setRedo] = useState(false)
  const [analyzeError, setAnalyzeError] = useState<unknown>(null)
  const job = useStage7Job(() => void report.reload())
  // 화면을 떠났다 돌아와도 진행 중인 분석 작업에 다시 붙는다
  const runningId = r?.running_job?.id ?? null
  useEffect(() => {
    if (r?.running_job && !job.active) job.start(r.running_job)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runningId])
  const [open, setOpen] = useState<string | null>(null)
  const [draft, setDraft] = useState<{ target: IssueTarget; id: string } | null>(null)
  const [push, setPush] = useState<InboxPushResult | null>(null)
  const [pushError, setPushError] = useState<unknown>(null)
  const [pushing, setPushing] = useState(false)
  const [kindFilter, setKindFilter] = useState<ItemFilter>('all')

  const analyze = async () => {
    setAnalyzeError(null)
    try {
      job.start(await api.analyzeInbox({ cluster, redo }))
    } catch (e) {
      if (e instanceof ApiError && e.code === 'job') {
        const nv = await report.reload()   // 이미 도는 분석이 있다 — 오류 대신 그 작업에 붙는다
        if (nv?.running_job) {
          job.start(nv.running_job)
          return
        }
      }
      setAnalyzeError(e)
    }
  }

  const pushStatus = async () => {
    setPushing(true)
    setPushError(null)
    try {
      setPush(await api.pushInboxStatus())
      await report.reload()
    } catch (e) {
      setPushError(e)
    } finally {
      setPushing(false)
    }
  }

  const byId = useMemo(() => new Map((r?.items ?? []).map((i) => [i.fr_id, i])), [r])
  const unpushed = unpushedCount(r?.items ?? [])
  const items = useMemo(() => filterItems(r?.items ?? [], kindFilter), [r, kindFilter])

  const onSaved = (s: InboxItemSaved) => {
    void report.reload()
    return s
  }
  const onGroups = (groups: InboxGroupRow[]) => {
    if (r) report.setData({ ...r, groups })
  }
  const openItem = (id: string) => {
    setOpen(id)
    setDraft(null)
  }

  return (
    <>
      <section className="card" aria-labelledby="ib-an-h">
        <h2 id="ib-an-h">분석</h2>
        {!aiAvailable && <p className="small muted">설정에서 AI를 고르지 않아 분석 없이 요청 표(원문·보낸 사람이 고른 종류·관련 기능)만 보입니다.</p>}
        <div className="row-gap wrap">
          <button type="button" disabled={!aiAvailable || job.active} onClick={() => void analyze()}>
            {job.active ? '분석하는 중…' : '분석'}
          </button>
          <label className="check s7fr-check small">
            <input type="checkbox" checked={cluster} onChange={(e) => setCluster(e.target.checked)} /> 묶기(같은 변경·같은 주제끼리, 선택)
          </label>
          <label className="check s7fr-check small">
            <input type="checkbox" checked={redo} onChange={(e) => setRedo(e.target.checked)} /> 이미 분석한 요청도 다시
          </label>
        </div>
        <p className="small muted">요청 원문은 설정에서 고른 AI로 갑니다. AI는 종류 나누기·치우치지 않은 요약만 하고, 무엇을 먼저 할지·답·작업 등록은 정하지 않습니다.</p>
        {r?.head.cluster_hint && <p className="small">{r.head.cluster_hint}</p>}
        <Stage7JobLine state={job} />
        {analyzeError ? <Stage7Error error={analyzeError} what="분석" /> : null}
      </section>

      {report.error ? <Stage7Error error={report.error} onRetry={() => void report.reload()} what="분석 보고서" /> : null}
      {!r && !report.error && <p className="muted">보고서를 읽는 중…</p>}
      {r && (
        <>
          <section className="card" aria-labelledby="ib-head-h">
            <h2 id="ib-head-h">분석 보고서</h2>
            <dl className="s7ib-kv small">
              <dt>기간</dt>
              <dd>
                {formatAt(r.head.first_at)} ~ {formatAt(r.head.last_at)}
              </dd>
              <dt>요청</dt>
              <dd>
                {r.head.total}건 · 요청자 {r.head.requesters}명 · 열린 것 {r.head.open}건
              </dd>
              <dt>출처</dt>
              <dd>
                {Object.entries(r.head.sources)
                  .map(([k, n]) => `${SOURCE_LABELS[k] ?? k} ${n}`)
                  .join(' · ') || '—'}
              </dd>
              <dt>분석</dt>
              <dd>
                {r.head.analyzed}/{r.head.total}건 · {formatAt(r.head.analyzed_at)}
                {r.head.provider_id && ` · AI ${r.head.provider_id}`}
              </dd>
            </dl>
          </section>

          {r.warnings.length > 0 && (
            <section className="card" aria-labelledby="ib-warn-h">
              <h2 id="ib-warn-h">주의 ({r.warnings.length})</h2>
              <div className="table-wrap">
                <table className="s7ib-table">
                  <thead>
                    <tr>
                      <th>요청</th>
                      <th>무엇</th>
                      <th>내용</th>
                    </tr>
                  </thead>
                  <tbody>
                    {r.warnings.map((w, i) => (
                      <tr key={`${w.fr_id}-${w.kind}-${i}`}>
                        <td>
                          <button type="button" className="secondary small-btn" onClick={() => openItem(w.fr_id)}>
                            {w.fr_id.slice(0, 8)}
                          </button>
                        </td>
                        <td>{w.kind === '주입 표시' ? <Badge tone="danger">수상한 지시 글</Badge> : <Badge tone="warn">{w.kind}</Badge>}</td>
                        <td className="small">
                          <PlainText text={w.detail} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <section className="card" aria-labelledby="ib-items-h">
            <div className="page-head">
              <h2 id="ib-items-h">요청 표 ({items.length})</h2>
              <div className="row-gap wrap">
                <select aria-label="요청 거르기" value={kindFilter} onChange={(e) => setKindFilter(e.target.value as ItemFilter)}>
                  <option value="all">모두</option>
                  <option value="open">할 일이 남은 것</option>
                  <option value="flag">주의 표시된 것</option>
                </select>
                <button type="button" className="secondary small-btn" disabled={pushing} onClick={() => void pushStatus()}>
                  {pushing ? '보내는 중…' : `보내지 못한 상태 다시 보내기${unpushed ? ` (${unpushed})` : ''}`}
                </button>
              </div>
            </div>
            {push && (
              <p className="small" role="status">
                보냄 {push.pushed}건 · 남음 {push.left}건{push.error && <span className="error-text"> — {push.error}</span>}
              </p>
            )}
            {pushError ? <Stage7Error error={pushError} what="상태 보내기" /> : null}
            {items.length === 0 ? (
              <p className="small muted">{r.items.length === 0 ? '아직 가져온 요청이 없습니다. 위에서 가져오세요.' : '거른 결과가 없습니다.'}</p>
            ) : (
              <div className="table-wrap">
                <table className="s7ib-table">
                  <thead>
                    <tr>
                      <th>받은 날</th>
                      <th>번호</th>
                      <th>고른 종류</th>
                      <th>AI 종류</th>
                      <th>관련 기능</th>
                      <th>요약(AI)</th>
                      <th>난이도(참고)</th>
                      <th>표시</th>
                      <th>상태</th>
                      <th>답</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((i) => (
                      <ItemRowView key={i.fr_id} i={i} modName={modName} open={open === i.fr_id} onToggle={() => (open === i.fr_id ? setOpen(null) : openItem(i.fr_id))} />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {open && byId.get(open) && (
              <ItemEditor
                key={open}
                item={byId.get(open)!}
                modName={modName}
                onSaved={onSaved}
                onDraft={() => setDraft({ target: 'item', id: open })}
                onClose={() => setOpen(null)}
              />
            )}
            {draft && <IssueDraftPanel key={`${draft.target}-${draft.id}`} target={draft.target} id={draft.id} onClose={() => setDraft(null)} />}
          </section>

          {(r.groups.length > 0 || r.groups_error) && (
            <GroupsTable
              groups={r.groups}
              error={r.groups_error}
              items={byId}
              onGroups={onGroups}
              onDraft={(gid) => {
                setOpen(null)
                setDraft({ target: 'group', id: gid })
              }}
            />
          )}

          {r.questions.length > 0 && (
            <IdList title="질문" note="질문 종류 요청입니다. 답은 관리자가 씁니다(AI가 답을 짓지 않음)." ids={r.questions} items={byId} onOpen={openItem} />
          )}
          {r.out_of_scope.length > 0 && (
            <IdList title="범위 밖" note="AI가 범위 밖으로 본 요청입니다. 이유를 고쳐 상태 '범위 밖'의 답으로 쓰세요." ids={r.out_of_scope} items={byId} onOpen={openItem} showScope />
          )}

          {r.stages.length > 0 && (
            <section className="card" aria-labelledby="ib-stage-h">
              <h2 id="ib-stage-h">단계 공개 참고</h2>
              <p className="small muted">기능별 아직 처리하지 않은 고장·오류 요청 수와 '공개를 막는 버그'로 표시한 수입니다.</p>
              <div className="table-wrap">
                <table className="s7ib-table">
                  <thead>
                    <tr>
                      <th>단계</th>
                      <th>열린 고장·오류</th>
                      <th>공개를 막는 것</th>
                    </tr>
                  </thead>
                  <tbody>
                    {r.stages.map((s) => (
                      <tr key={s.stage}>
                        <td>{s.stage}단계</td>
                        <td className="num">{s.open_bugs}</td>
                        <td className="num">{s.blocking > 0 ? <Badge tone="danger">{s.blocking}</Badge> : 0}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </>
  )
}

function ItemRowView({ i, modName, open, onToggle }: { i: InboxItemRow; modName: ModName; open: boolean; onToggle: () => void }) {
  const flagged = isFlagged(i)
  const stateLabel = SUMMARY_STATE_LABELS[i.summary_state] ?? i.summary_state
  return (
    <tr className={`${open ? 's7ib-open' : ''}${flagged ? ' s7ib-flag' : ''}`}>
      <td className="small nowrap">
        <button type="button" className="secondary small-btn" aria-expanded={open} onClick={onToggle}>
          {open ? '닫기' : '열기'}
        </button>{' '}
        {formatAt(i.at)}
      </td>
      <td>
        {i.label}
        {i.source === 'file' && <span className="small muted"> · 파일</span>}
      </td>
      <td>{kindLabel(i.kind_user)}</td>
      <td>
        {kindLabel(i.ai_kind)}
        {i.kind_mismatch && (
          <>
            {' '}
            <Badge tone="warn">다름</Badge>
          </>
        )}
      </td>
      <td className="small">{modName(i.ai_module ?? i.module_hint)}</td>
      <td className="s7ib-sum small">
        {i.verdict && (
          <>
            <Badge tone={verdictTone(i.verdict)}>추천 · {VERDICT_LABELS[i.verdict] ?? i.verdict}</Badge>{' '}
          </>
        )}
        {stateLabel && (
          <>
            <Badge tone={i.summary_state === 'edited' ? 'info' : i.summary_state === 'none' ? 'plain' : 'warn'}>{stateLabel}</Badge>{' '}
          </>
        )}
        <PlainText text={i.summary} empty="" />
      </td>
      <td className="small">{i.difficulty ?? '—'}</td>
      <td className="small">
        {i.injection && <Badge tone="danger">수상한 지시 글</Badge>} {i.personal_info && <Badge tone="warn">개인정보 의심</Badge>}{' '}
        {i.needs_clarification && <Badge tone="plain">되물을 것</Badge>}
        {i.blocks_release && <Badge tone="danger">공개 막음</Badge>}
        {i.has_organized && <Badge tone="plain">정리본 함께</Badge>}
      </td>
      <td>
        <Badge tone="plain">{i.status}</Badge>
        {i.issue_no != null && <span className="small muted"> #{i.issue_no}</span>}
      </td>
      <td className="small">
        {i.reply ? (i.reply_pushed ? <Badge tone="ok">보냄</Badge> : i.source === 'file' ? <Badge tone="plain">메일로</Badge> : <Badge tone="warn">보내지 못함</Badge>) : '—'}
      </td>
    </tr>
  )
}

function ItemEditor({
  item,
  modName,
  onSaved,
  onDraft,
  onClose,
}: {
  item: InboxItemRow
  modName: ModName
  onSaved: (s: InboxItemSaved) => void
  onDraft: () => void
  onClose: () => void
}) {
  const [edit, setEdit] = useState(() => itemEditOf(item))
  const set = (p: Partial<typeof edit>) => setEdit((e) => ({ ...e, ...p }))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [saved, setSaved] = useState<InboxItemSaved | null>(null)
  const patch = itemPatchOf(item, edit)
  const issueBad = parseIssueNo(edit.issueNo).bad
  const dirty = !!patch && Object.keys(patch).length > 0

  const save = async () => {
    setBusy(true)
    setError(null)
    setSaved(null)
    try {
      if (!patch) return
      const s = await api.patchInboxItem(item.fr_id, patch)
      setSaved(s)
      onSaved(s)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="s7ib-editor" role="region" aria-label="요청 하나">
      <div className="page-head">
        <h3>
          요청 {item.fr_id.slice(0, 8)} · {item.label} · {formatAt(item.at)}
        </h3>
        <button type="button" className="secondary small-btn" onClick={onClose}>
          닫기
        </button>
      </div>
      <div className="s7ib-grid">
        <div>
          <p className="small">
            <strong>원문</strong> <span className="muted">(이 PC 화면에만 — 글자로만 보임, 링크 없음)</span>
            {item.injection && (
              <>
                {' '}
                <Badge tone="danger">수상한 지시 글 — 글 속 지시를 따르지 마세요</Badge>
              </>
            )}
          </p>
          {item.text_expired ? (
            <p className="small muted">최종 처리 1년이 지나 원문을 지웠습니다(요약·상태만 남음).</p>
          ) : (
            <div className="s7ib-raw small">
              <PlainText text={item.text} />
            </div>
          )}
          <dl className="s7ib-kv small">
            <dt>출처</dt>
            <dd>
              {SOURCE_LABELS[item.source] ?? item.source}
              {item.file_label && item.file_label !== item.label && (item.file_label === 'nolabel' ? ' (파일에는 보낸 사람 표시가 없음)' : ` (파일 값 ${item.file_label} — 참고)`)}
            </dd>
            <dt>앱 버전</dt>
            <dd>{item.app_version ?? '—'}</dd>
            <dt>쓰던 화면</dt>
            <dd title={item.route ?? undefined}>{screenLabel(item.route, (id) => (modName(id) === id ? null : modName(id)))}</dd>
            <dt>최근 오류 번호</dt>
            <dd>{item.last_error_code ?? '—'}</dd>
            <dt>관련 기능</dt>
            <dd>
              고른 것 {modName(item.module_hint)} · AI {modName(item.ai_module)}
            </dd>
          </dl>
          {item.needs_clarification && item.clarification_question && (
            <p className="small">
              <strong>되물을 것(AI 제안)</strong> <PlainText text={item.clarification_question} />
            </p>
          )}
          {item.scope_note && (
            <p className="small">
              <strong>범위 메모(AI)</strong> <PlainText text={item.scope_note} />
            </p>
          )}
        </div>
        <div>
          {item.verdict && (
            <div className="s7ib-verdict small" role="note">
              <Badge tone={verdictTone(item.verdict)}>추천 · {VERDICT_LABELS[item.verdict] ?? item.verdict}</Badge>{' '}
              <span className="muted">{item.verdict_by === 'code' ? '(앱이 원문을 견주어 짐작)' : '(AI 추천 — 확정은 직접)'}</span>
              {item.verdict_reason && (
                <>
                  {' '}
                  <PlainText text={item.verdict_reason} />
                </>
              )}{' '}
              {statusForVerdict(item.verdict) && statusForVerdict(item.verdict) !== edit.status && (
                <button type="button" className="secondary small-btn" onClick={() => set({ status: statusForVerdict(item.verdict) as FRStatus })}>
                  추천대로 고르기({statusForVerdict(item.verdict)})
                </button>
              )}
            </div>
          )}
          <label className="s7-field">
            <span className="small">상태</span>
            <select value={edit.status} onChange={(e) => set({ status: e.target.value as FRStatus })}>
              {FR_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label className="s7-field" style={{ maxWidth: 'none' }}>
            <span className="small">
              요청자에게 보낼 답 <span className="muted">({edit.reply.length}/1000자 — 다른 요청 글·요청자 번호·개인정보는 막힘)</span>
            </span>
            <textarea rows={4} maxLength={1000} value={edit.reply} onChange={(e) => set({ reply: e.target.value })} />
          </label>
          <label className="s7-field" style={{ maxWidth: 'none' }}>
            <span className="small">요약 고치기(이슈 본문에 들어감, 비우면 AI 요약) — 원문을 붙여 넣으면 막힘</span>
            <textarea rows={2} maxLength={200} value={edit.summary} onChange={(e) => set({ summary: e.target.value })} placeholder={item.summary_state === 'edited' ? '' : item.summary} />
          </label>
          <div className="s7ib-grid">
            <label className="s7-field">
              <span className="small">이슈 번호(이 PC만 — 동료에게 안 보임)</span>
              <input type="text" inputMode="numeric" value={edit.issueNo} onChange={(e) => set({ issueNo: e.target.value })} placeholder="올린 뒤 적기" />
              {issueBad && <span className="small error-text">1 이상의 숫자</span>}
            </label>
            <label className="check s7fr-check small">
              <input type="checkbox" checked={edit.blocksRelease} onChange={(e) => set({ blocksRelease: e.target.checked })} /> 단계 공개를 막는 버그
            </label>
          </div>
          <div className="row-gap wrap">
            <button type="button" disabled={busy || !dirty || issueBad} onClick={() => void save()}>
              {busy ? '저장하는 중…' : item.source === 'file' ? '저장' : '저장하고 보내기'}
            </button>
            <button type="button" className="secondary" disabled={!adoptable(item.status)} onClick={onDraft} title={adoptable(item.status) ? '' : "상태를 '채택'으로 저장한 뒤 만들 수 있습니다"}>
              이슈 초안
            </button>
          </div>
          {!adoptable(item.status) && <p className="small muted">이슈 초안은 상태를 '채택'(또는 '반영됨')으로 저장한 요청만 만듭니다.</p>}
          {saved && (
            <p className="small" role="status">
              <Badge tone="ok">저장함</Badge>{' '}
              {saved.pushed ? '요청함에 보냈습니다.' : saved.push_error ? <span className="warn-text">{saved.push_error}</span> : '보낼 것이 없습니다.'}
            </p>
          )}
          {error ? <Stage7Error error={error} what="저장" /> : null}
        </div>
      </div>
    </div>
  )
}

function IdList({
  title,
  note,
  ids,
  items,
  onOpen,
  showScope = false,
}: {
  title: string
  note: string
  ids: string[]
  items: Map<string, InboxItemRow>
  onOpen: (id: string) => void
  showScope?: boolean
}) {
  return (
    <section className="card" aria-label={title}>
      <h2>
        {title} ({ids.length})
      </h2>
      <p className="small muted">{note}</p>
      <ul className="s7-sent">
        {ids.map((id) => {
          const i = items.get(id)
          return (
            <li key={id} className="small">
              <button type="button" className="secondary small-btn" onClick={() => onOpen(id)}>
                열기
              </button>{' '}
              {i ? (
                <>
                  <Badge tone="plain">{i.status}</Badge> <PlainText text={showScope && i.scope_note ? i.scope_note : i.summary} />
                  {i.reply && <span className="muted"> · 답 있음</span>}
                </>
              ) : (
                id
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function GroupsTable({
  groups,
  error,
  items,
  onGroups,
  onDraft,
}: {
  groups: InboxGroupRow[]
  error: string
  items: Map<string, InboxItemRow>
  onGroups: (g: InboxGroupRow[]) => void
  onDraft: (gid: string) => void
}) {
  const [open, setOpen] = useState<string | null>(null)
  const g = groups.find((x) => x.id === open) ?? null
  return (
    <section className="card" aria-labelledby="ib-grp-h">
      <h2 id="ib-grp-h">묶음 ({groups.length})</h2>
      <p className="small muted">AI가 제안한 묶음입니다. 합치기·나누기·결정은 관리자가 정합니다. 코드 점수는 버그 3·기능 2 + 요청자 수(최대 3) + 난이도(S +1, L −1)로 참고만 하세요.</p>
      {error && <p className="small warn-text">{error}</p>}
      {groups.length > 0 && (
        <div className="table-wrap">
          <table className="s7ib-table">
            <thead>
              <tr>
                <th aria-label="열기" />
                <th>제목</th>
                <th>관계</th>
                <th>요청</th>
                <th>요청자</th>
                <th>관련 기능</th>
                <th>코드 점수</th>
                <th>AI 제안(참고)</th>
                <th>확인</th>
                <th>결정</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((x) => (
                <tr key={x.id} className={open === x.id ? 's7ib-open' : ''}>
                  <td>
                    <button type="button" className="secondary small-btn" aria-expanded={open === x.id} onClick={() => setOpen(open === x.id ? null : x.id)}>
                      {open === x.id ? '닫기' : '열기'}
                    </button>
                  </td>
                  <td className="s7ib-sum small">
                    <PlainText text={x.title} />
                  </td>
                  <td className="small">{RELATION_LABELS[x.relation] ?? x.relation}</td>
                  <td className="num">{x.count}</td>
                  <td className="num">{x.requesters}</td>
                  <td className="small">{x.modules.join(', ') || '—'}</td>
                  <td className="small">
                    {x.code_score} · {x.code_priority}
                  </td>
                  <td className="small">
                    {x.ai_priority || '—'} {x.ai_reason && <PlainText className="muted" text={`— ${x.ai_reason}`} />}
                  </td>
                  <td>{x.confirmed ? <Badge tone="ok">확인</Badge> : <Badge tone="plain">미확인</Badge>}</td>
                  <td>
                    {x.decision ? <Badge tone={x.decision === '채택' ? 'ok' : 'warn'}>{x.decision}</Badge> : '—'}
                    {x.issue_no != null && <span className="small muted"> #{x.issue_no}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {g && <GroupEditor key={g.id} g={g} groups={groups} items={items} onGroups={onGroups} onDraft={() => onDraft(g.id)} />}
    </section>
  )
}

function GroupEditor({
  g,
  groups,
  items,
  onGroups,
  onDraft,
}: {
  g: InboxGroupRow
  groups: InboxGroupRow[]
  items: Map<string, InboxItemRow>
  onGroups: (g: InboxGroupRow[]) => void
  onDraft: () => void
}) {
  const [title, setTitle] = useState(g.title)
  const [issueNo, setIssueNo] = useState(g.issue_no != null ? String(g.issue_no) : '')
  const [mergeWith, setMergeWith] = useState('')
  const [split, setSplit] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)

  const run = async (body: InboxGroupPatch) => {
    setBusy(true)
    setError(null)
    try {
      onGroups(await api.patchInboxGroup(g.id, body))
      setSplit([])
      setMergeWith('')
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  const { num: issueNum, bad: issueBad } = parseIssueNo(issueNo)

  return (
    <div className="s7ib-editor" role="region" aria-label="묶음 하나">
      <h3>묶음 {g.id}</h3>
      <ul className="small s7-sent">
        {g.member_ids.map((id) => {
          const i = items.get(id)
          return (
            <li key={id}>
              {g.member_ids.length > 1 && (
                <label className="check s7fr-check">
                  <input
                    type="checkbox"
                    checked={split.includes(id)}
                    onChange={(e) => setSplit((s) => (e.target.checked ? [...s, id] : s.filter((x) => x !== id)))}
                  />{' '}
                  떼어 내기
                </label>
              )}{' '}
              {i ? (
                <>
                  {i.label} · {kindLabel(i.ai_kind ?? i.kind_user)} · <PlainText text={i.summary} />
                </>
              ) : (
                id
              )}
            </li>
          )
        })}
      </ul>
      <label className="s7-field">
        <span className="small">묶음 제목(이슈 제목이 됨 — 줄바꿈·셸 기호 불가)</span>
        <input type="text" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <div className="row-gap wrap">
        <button type="button" className="secondary small-btn" disabled={busy || title.trim() === g.title || !title.trim()} onClick={() => void run({ title: title.trim() })}>
          제목 저장
        </button>
        <button type="button" className="secondary small-btn" disabled={busy} onClick={() => void run({ confirmed: !g.confirmed })}>
          {g.confirmed ? '확인 풀기' : '묶음 확인'}
        </button>
        {INBOX_GROUP_DECISIONS.map((d) => (
          <button key={d} type="button" className={g.decision === d ? 'small-btn' : 'secondary small-btn'} disabled={busy} onClick={() => void run({ decision: g.decision === d ? '' : d })}>
            {d}
          </button>
        ))}
        <button type="button" className="secondary small-btn" disabled={g.decision !== '채택'} onClick={onDraft}>
          이슈 초안
        </button>
      </div>
      <div className="s7ib-grid">
        <label className="s7-field">
          <span className="small">다른 묶음과 합치기</span>
          <select value={mergeWith} onChange={(e) => setMergeWith(e.target.value)}>
            <option value="">고르세요</option>
            {groups
              .filter((x) => x.id !== g.id)
              .map((x) => (
                <option key={x.id} value={x.id}>
                  {x.title.slice(0, 40)} ({x.count})
                </option>
              ))}
          </select>
        </label>
        <label className="s7-field">
          <span className="small">이슈 번호</span>
          <input type="text" inputMode="numeric" value={issueNo} onChange={(e) => setIssueNo(e.target.value)} />
          {issueBad && <span className="small error-text">1 이상의 숫자</span>}
        </label>
      </div>
      <div className="row-gap wrap">
        <button type="button" className="secondary small-btn" disabled={busy || !mergeWith} onClick={() => void run({ merge_with: mergeWith })}>
          합치기
        </button>
        <button type="button" className="secondary small-btn" disabled={busy || split.length === 0 || split.length >= g.member_ids.length} onClick={() => void run({ split_out: split })}>
          고른 요청 나누기
        </button>
        <button
          type="button"
          className="secondary small-btn"
          disabled={busy || issueBad || (issueNum ?? null) === (g.issue_no ?? null)}
          onClick={() => void run(issueNum == null ? { clear_issue_no: true } : { issue_no: issueNum })}
        >
          이슈 번호 저장
        </button>
      </div>
      {error ? <Stage7Error error={error} what="묶음" /> : null}
    </div>
  )
}
