// 학외 AI로 보내기 전 확인 판: 공급자 이름, 가려질 이름, 이름으로 보이는 후보.
// 후보를 골라 '가림 사전'(private/names.json mask)에 넣거나, 그대로 보낸다.
import { useId, useState } from 'react'
import { api, errorMessage, type MaskCheckView } from '../../api'
import { ErrorBox } from '../../components'

export interface MaskConfirmProps {
  eventId: string
  view: MaskCheckView
  /** 무엇을 보내는지(예: '계획서 생성', '예산 항목 제안') */
  what: string
  /** 확인이 끝났다. names_confirmed: true로 보내면 된다. */
  onProceed: () => void
  onCancel: () => void
}

export default function MaskConfirm({ eventId, view, what, onProceed, onCancel }: MaskConfirmProps) {
  // 기본은 모두 가린다(개인정보 쪽으로 안전하게)
  const [picked, setPicked] = useState<Set<string>>(() => new Set(view.candidates.map((c) => c.name)))
  const [busy, setBusy] = useState(false)
  const hid = useId()
  const [err, setErr] = useState<string | null>(null)

  const toggle = (name: string) =>
    setPicked((s) => {
      const n = new Set(s)
      if (n.has(name)) n.delete(name)
      else n.add(name)
      return n
    })

  const proceed = async () => {
    setBusy(true)
    setErr(null)
    try {
      if (picked.size > 0) {
        const names = await api.getPrivateNames(eventId)
        const mask = [...names.mask]
        for (const n of picked) if (!mask.includes(n)) mask.push(n)
        await api.putPrivateNames(eventId, { ...names, mask })
      }
      onProceed()
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const names = [...new Set(view.candidates.map((c) => c.name))]

  return (
    <section className="doc-mask" aria-labelledby={hid}>
      <h3 id={hid}>학외 AI로 보내기 전 확인</h3>
      <p>
        {what} 요청이 학외 공급자 <strong>{view.provider_name || view.provider_id || '(이름 없음)'}</strong>로 나갑니다.
      </p>
      {view.masked.length > 0 && (
        <p className="small muted">
          가림 사전에 있어 표식으로 바꿔 보내는 이름: {view.masked.join(', ')} (이 PC 안에서만 보입니다)
        </p>
      )}
      {(view.affiliation_markers ?? 0) > 0 && (
        <p className="small muted">내빈 {view.affiliation_markers}명의 소속은 보내지 않고 표식으로 바꿔 보냅니다(직위만 보냄).</p>
      )}
      {names.length > 0 ? (
        <>
          <p className="small">
            아래 글이 사람 이름으로 보입니다. 고른 이름은 가림 사전에 넣어 표식으로 바꿔 보내고, 고르지 않은 이름은 그대로 보냅니다.
          </p>
          <ul className="plain-list doc-mask-list">
            {view.candidates.map((c, i) => (
              <li key={`${c.name}-${i}`}>
                <label className="check">
                  <input type="checkbox" checked={picked.has(c.name)} onChange={() => toggle(c.name)} />
                  <span>
                    <strong>{c.name}</strong>
                    {c.title && ` ${c.title}`} <span className="small muted">— {c.source}</span>
                    {c.excerpt && <span className="small muted doc-excerpt"> “{c.excerpt}”</span>}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="small muted">이름으로 보이는 글은 찾지 못했습니다.</p>
      )}
      {err && <ErrorBox message={err} />}
      <div className="row-gap wrap">
        <button type="button" disabled={busy} onClick={() => void proceed()}>
          {picked.size > 0 ? `고른 ${picked.size}개 가리고 보내기` : '그대로 보내기'}
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={onCancel}>
          보내지 않기
        </button>
      </div>
    </section>
  )
}
