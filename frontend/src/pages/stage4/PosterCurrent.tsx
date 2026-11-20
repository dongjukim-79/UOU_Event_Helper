// 포스터 [대표 시안] 탭(stage4-design 2-1·7-3 2·3).
// - 미리보기: 서버가 그린 대표 판형(A4 세로) PNG만. 고친 뒤에는 [미리보기 다시 렌더]로 새로 그린다.
// - 문구 표: data-role 블록의 글자 조각. 사실 조각(표식)은 잠겨 있어 행사 기본정보에서만 바뀐다.
// - 말로 고치기(질문 14): 새 시안(origin=revise)으로 들어오고 대표는 바뀌지 않는다.
// - HTML 고치기: 원문을 글자 칸(textarea)에만 넣는다. AI HTML을 화면에 문서로 띄우지 않는다(질문 33).
//   넓은 화면에서만 고친다(7-3 4).
import { useEffect, useMemo, useState } from 'react'
import {
  api,
  errorMessage,
  isPromoConflict,
  isPromoHtmlError,
  promoFileUrl,
  promoThumbUrl,
  type PromoInputs,
  type PromoView,
} from '../../api'
import { Badge, ErrorBox, InfoBox } from '../../components'
import { PngPreview } from './common'
import {
  blankEdits,
  groupRoles,
  partKey,
  pickPreview,
  roleEdits,
  ROLE_LABELS,
  type LeakField,
} from './posterLogic'

export interface PosterCurrentProps {
  eventId: string
  view: PromoView<PromoInputs>
  wide: boolean
  running: boolean
  busy: boolean
  leak: Partial<Record<LeakField, string[]>>
  /** 화면 응답을 바로 바꾼다(저장 응답) */
  setView: (v: PromoView<PromoInputs>) => void
  reload: () => Promise<unknown>
  /** 대표 판형 PNG만 다시 렌더(미리보기) */
  onPreviewRender: () => void
  onRevise: (request: string) => Promise<boolean>
}

export default function PosterCurrent(p: PosterCurrentProps) {
  const { view: v, eventId } = p
  if (!v.chosen_variant || !v.current_sha256) {
    return <InfoBox>대표 시안이 아직 없습니다. [시안] 탭에서 시안을 만들고 [대표로]를 누르세요.</InfoBox>
  }
  const pick = pickPreview(v.files, v.chosen_variant, v.current_sha256, v.user_edited)
  const src =
    pick.source === 'export' && pick.file
      ? promoFileUrl(eventId, 'poster', pick.file, true)
      : pick.source === 'thumb' && pick.vid
        ? promoThumbUrl(eventId, 'poster', pick.vid)
        : null
  return (
    <div className="p4p-current">
      <section className="p4p-preview-wrap" aria-label="대표 시안 미리보기">
        <PngPreview
          src={src}
          alt="대표 시안 A4 세로 미리보기"
          caption={
            <>
              {pick.fresh ? <Badge tone="ok">지금 판</Badge> : <Badge tone="warn">고치기 전 그림</Badge>}
              {v.user_edited && <Badge tone="plain">직접 고침</Badge>}
            </>
          }
        />
        <div className="row-gap wrap">
          <button type="button" id="p4p-preview-render" className="secondary small-btn" disabled={p.running || p.busy} onClick={p.onPreviewRender}>
            미리보기 다시 렌더
          </button>
          {!pick.fresh && <span className="small warn-text">고친 내용은 다시 렌더해야 그림에 보입니다.</span>}
        </div>
      </section>

      <RolesTable {...p} />
      <ReviseBox {...p} />
      <HtmlEditor {...p} />
    </div>
  )
}

// ---- 문구 표 --------------------------------------------------------------------------------

function RolesTable({ eventId, view: v, running, busy, setView, reload }: PosterCurrentProps) {
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const groups = useMemo(() => groupRoles(v.roles), [v.roles])
  // 대표가 바뀌면 고치던 칸을 비운다
  useEffect(() => setEdits({}), [v.current_sha256])
  const changes = roleEdits(v.roles, edits)
  const blanks = blankEdits(v.roles, edits)

  const save = async () => {
    if (!v.current_sha256) return
    setSaving(true)
    setErr(null)
    setMsg(null)
    try {
      const nv = await api.savePosterRoles(eventId, { base_sha256: v.current_sha256, roles: changes })
      setView(nv)
      setEdits({})
      setMsg('문구를 저장했습니다. 그림은 다시 렌더하면 바뀝니다.')
    } catch (e) {
      if (isPromoConflict(e)) {
        setErr('다른 곳에서 대표 시안이 바뀌었습니다. 화면을 새로 읽었으니 다시 고치세요.')
        setEdits({})
        await reload()
      } else setErr(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="card" aria-labelledby="p4p-roles-h">
      <h2 id="p4p-roles-h">문구 표</h2>
      <p className="small muted">글자 조각만 고칩니다. 잠긴 칸(행사 사실)은 행사 기본정보에서 바꾸세요.</p>
      {groups.length === 0 ? (
        <p className="small muted">고칠 수 있는 문구 블록이 없습니다.</p>
      ) : (
        <div className="table-wrap">
          <table className="p4p-roles">
            <thead>
              <tr>
                <th scope="col">블록</th>
                <th scope="col">문구</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={g.key}>
                  <th scope="row" className="small">
                    {ROLE_LABELS[g.role] ?? g.role}
                    {g.index > 0 ? ` ${g.index + 1}` : ''}
                  </th>
                  <td>
                    <div className="p4p-parts">
                      {g.parts.map((r) =>
                        r.locked ? (
                          <span key={partKey(r)} className="p4p-locked small" title="행사 사실 — 잠김">
                            <Badge tone="plain">잠김</Badge> {r.text}
                          </span>
                        ) : (
                          <input
                            key={partKey(r)}
                            aria-label={`${ROLE_LABELS[r.role] ?? r.role} 조각 ${r.part + 1}`}
                            value={edits[partKey(r)] ?? r.text}
                            disabled={running || saving}
                            size={Math.min(40, Math.max(4, (edits[partKey(r)] ?? r.text).length + 1))}
                            onChange={(e) => setEdits({ ...edits, [partKey(r)]: e.target.value })}
                          />
                        ),
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="row-gap wrap">
        <button type="button" id="p4p-roles-save" disabled={changes.length === 0 || blanks.length > 0 || saving || running || busy} onClick={() => void save()}>
          {saving ? '저장하는 중…' : `문구 저장${changes.length ? `(${changes.length}칸)` : ''}`}
        </button>
        {changes.length > 0 && (
          <button type="button" className="secondary" disabled={saving} onClick={() => setEdits({})}>
            되돌리기
          </button>
        )}
      </div>
      {blanks.length > 0 && <p className="small error-text">빈 칸으로 둘 수 없습니다({blanks.join(', ')}). 지우려면 HTML 고치기를 쓰세요.</p>}
      {msg && <p className="small muted">{msg}</p>}
      {err && <p className="small error-text">{err}</p>}
    </section>
  )
}

// ---- 말로 고치기 ------------------------------------------------------------------------------

function ReviseBox({ running, busy, leak, onRevise }: PosterCurrentProps) {
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const send = async () => {
    setSending(true)
    try {
      if (await onRevise(text.trim())) setText('')
    } finally {
      setSending(false)
    }
  }
  return (
    <section className="card" aria-labelledby="p4p-revise-h">
      <h2 id="p4p-revise-h">말로 고치기</h2>
      <p className="small muted">고칠 점을 말로 적으면 AI가 새 시안을 하나 만듭니다. 대표는 바뀌지 않으니 마음에 들면 [시안] 탭에서 [대표로]를 누르세요.</p>
      <textarea
        id="p4p-revise"
        rows={3}
        maxLength={500}
        placeholder="예: 제목을 더 크게, 바탕을 학교 초록으로"
        value={text}
        disabled={running || sending}
        aria-invalid={!!leak.request}
        className={leak.request ? 'p4p-bad' : undefined}
        onChange={(e) => setText(e.target.value)}
      />
      {leak.request && <p className="small error-text">요청에 행사 사실({leak.request.join('·')})이 들어 있습니다. 날짜·장소·행사명은 빼고 적으세요.</p>}
      <div className="row-gap wrap">
        <button type="button" id="p4p-revise-send" disabled={!text.trim() || running || busy || sending} onClick={() => void send()}>
          새 시안으로 고치기
        </button>
        <span className="small muted">{text.length}/500</span>
      </div>
    </section>
  )
}

// ---- HTML 고치기 ------------------------------------------------------------------------------

function HtmlEditor({ eventId, view: v, wide, running, busy, setView, reload, onPreviewRender }: PosterCurrentProps) {
  const [open, setOpen] = useState(false)
  const [src, setSrc] = useState<{ sha256: string; html: string } | null>(null)
  const [text, setText] = useState('')
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const load = async () => {
    setLoading(true)
    setErr(null)
    try {
      const r = await api.getPosterCurrent(eventId)
      setSrc(r)
      setText(r.html)
      setOpen(true)
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setLoading(false)
    }
  }
  // 다른 곳(문구 표·대표 고르기)에서 바뀌었는데 고친 것이 없으면 새 원문으로 다시 채운다
  useEffect(() => {
    if (open && src && v.current_sha256 && v.current_sha256 !== src.sha256 && text === src.html) void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v.current_sha256])

  const save = async (render: boolean) => {
    if (!src) return
    setSaving(true)
    setErr(null)
    setMsg(null)
    try {
      const nv = await api.savePosterCurrent(eventId, { base_sha256: src.sha256, html: text })
      setView(nv)
      // 정제한 원문으로 칸을 다시 채운다(서버가 지운 것이 보이게)
      const r = await api.getPosterCurrent(eventId)
      setSrc(r)
      setText(r.html)
      setMsg(r.html === text ? '저장했습니다.' : '저장했습니다. 허용하지 않는 요소는 앱이 지웠습니다(칸에 반영됨).')
      if (render) onPreviewRender()
    } catch (e) {
      if (isPromoConflict(e)) {
        setErr('다른 곳에서 대표 시안이 바뀌었습니다. 고친 글은 칸에 남겨 두었습니다 — [원문 다시 읽기] 뒤 다시 고치세요.')
        await reload()
      } else if (isPromoHtmlError(e)) {
        setErr(`정제하고 나니 쓸 것이 없습니다: ${errorMessage(e)}`)
      } else setErr(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  if (!wide) {
    return (
      <section className="card" aria-labelledby="p4p-html-h">
        <h2 id="p4p-html-h">HTML 고치기</h2>
        <p className="small muted">HTML은 넓은 화면(PC)에서 고칠 수 있습니다.</p>
      </section>
    )
  }
  const dirty = !!src && text !== src.html
  return (
    <section className="card" aria-labelledby="p4p-html-h">
      <h2 id="p4p-html-h">HTML 고치기</h2>
      <p className="small muted">
        대표 시안 원문을 글자로 고칩니다. 저장하면 앱이 정제·검사하고, 미리보기는 서버가 다시 그린 PNG로만 봅니다. 사실 조각(class="fact")은 행사 값으로 다시 채워집니다.
      </p>
      {!open ? (
        <button type="button" id="p4p-html-open" className="secondary" disabled={loading || running} onClick={() => void load()}>
          {loading ? '읽는 중…' : 'HTML 고치기 열기'}
        </button>
      ) : (
        <>
          <textarea
            id="p4p-html"
            className="p4p-code"
            rows={18}
            spellCheck={false}
            value={text}
            disabled={saving}
            aria-label="대표 시안 HTML 원문"
            onChange={(e) => setText(e.target.value)}
          />
          <div className="row-gap wrap">
            <button type="button" id="p4p-html-save-render" disabled={!dirty || saving || running || busy} onClick={() => void save(true)}>
              저장하고 다시 렌더
            </button>
            <button type="button" className="secondary" disabled={!dirty || saving || running || busy} onClick={() => void save(false)}>
              저장만
            </button>
            <button type="button" className="secondary" disabled={saving || loading} onClick={() => void load()}>
              원문 다시 읽기
            </button>
            <button type="button" className="secondary" disabled={saving} onClick={() => setOpen(false)}>
              닫기
            </button>
            <span className="small muted">{text.length.toLocaleString()}자</span>
          </div>
        </>
      )}
      {msg && <p className="small muted">{msg}</p>}
      {err && <ErrorBox message={err} />}
    </section>
  )
}
