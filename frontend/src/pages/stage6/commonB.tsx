// 6단계 영수증 화면 공용 부품. 영수증 값은 화면 상태에만 두고
// 브라우저 저장소·주소·console에 남기지 않는다(7-3 6). 파일 받기는 downloadFile(같은 출처, no-store)만.
import { useState } from 'react'
import { FIELD_STATE_LABELS, downloadFile, errorMessage, type FieldState } from '../../api'
import { Badge } from '../../components'
import './stage6B.css'

/** 칸 표시 배지: 모델이 읽음 · 비움(사람 입력) · 사람. */
export function FieldMarkBadge({ mark }: { mark: FieldState | null }) {
  if (!mark) return null
  const tone = mark === 'ai_rejected' ? 'danger' : mark === 'user' ? 'ok' : 'info'
  return <Badge tone={tone}>{FIELD_STATE_LABELS[mark]}</Badge>
}

/** 파일 받기 단추(오류가 JSON 화면으로 뜨지 않게 내려받아 본 뒤 저장). */
export function DownloadButton({ url, name, label }: { url: string; name: string; label: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <span className="row-gap wrap">
      <button
        type="button"
        className="secondary small-btn"
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          setError(null)
          try {
            await downloadFile(url, name)
          } catch (e) {
            setError(errorMessage(e))
          } finally {
            setBusy(false)
          }
        }}
      >
        {busy ? '받는 중…' : label}
      </button>
      {error && <span className="small error-text">{error}</span>}
    </span>
  )
}
