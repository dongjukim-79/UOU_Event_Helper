// 폴더 칸 공용 부품: 고른 경로 보기 + [폴더 선택](이 PC의 폴더 선택 창) + 끌어다 놓기 + 접힌 '직접 입력'.
// 쓰는 화면(설정·처음 실행·새 행사·글꼴 등)은 value/onChange만 연결한다.
// allowManual={false}(행사 폴더)면 '직접 입력'을 그리지 않고, 선택 창이 오류를 돌려줄 때만 대신 쓸 칸을 펼친다.
import { useId, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { api, errorMessage, type PickFolderPurpose } from '../api'
import { EMPTY_TEXT, MANUAL_FALLBACK_TEXT, PICKING_TEXT, dropNotice, droppedThing, showManualInput } from './folderLogic'

export interface FolderFieldProps {
  value: string
  onChange: (path: string) => void
  purpose: PickFolderPurpose
  label?: ReactNode
  hint?: ReactNode
  error?: string | null
  disabled?: boolean
  /** 손으로 폴더 위치를 넣는 '직접 입력'을 둘지(기본 true). */
  allowManual?: boolean
}

export function FolderField({ value, onChange, purpose, label, hint, error, disabled, allowManual = true }: FolderFieldProps) {
  const id = useId()
  const [picking, setPicking] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [pickError, setPickError] = useState<string | null>(null)
  const [over, setOver] = useState(false)
  const busy = useRef(false)

  async function pick(message?: string) {
    if (disabled || busy.current) return
    busy.current = true
    setPicking(true)
    setPickError(null)
    setNotice(message ?? null)
    try {
      const r = await api.pickFolder(purpose, value.trim() || undefined)
      if (r.path) onChange(r.path)
      else if (r.error) setPickError(r.error)
    } catch (e) {
      setPickError(errorMessage(e))
    } finally {
      busy.current = false
      setPicking(false)
      setNotice(null)
    }
  }

  function onDragOver(e: DragEvent) {
    if (disabled) return
    e.preventDefault() // 놓았을 때 브라우저가 그 폴더·파일로 넘어가지 않게
    e.dataTransfer.dropEffect = 'copy'
    setOver(true)
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setOver(false)
    if (disabled) return
    void pick(dropNotice(droppedThing(e.dataTransfer)))
  }

  const shownError = error || pickError
  const manualMode = showManualInput(allowManual, pickError)
  const manualInput = (ariaLabel: string) => (
    <input
      type="text"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      aria-label={ariaLabel}
      aria-invalid={shownError ? true : undefined}
      spellCheck={false}
      autoComplete="off"
    />
  )
  return (
    <div className="folder-field">
      {label && (
        <div className="folder-field-label" id={`${id}-label`}>
          {label}
        </div>
      )}
      <div
        className={`folder-field-drop${over ? ' is-over' : ''}${disabled ? ' is-disabled' : ''}`}
        onDragOver={onDragOver}
        onDragEnter={onDragOver}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
        aria-labelledby={label ? `${id}-label` : undefined}
      >
        <div className={`folder-field-path path-text${value ? '' : ' muted'}`} aria-live="polite">
          {value || EMPTY_TEXT}
        </div>
        <div className="folder-field-actions">
          <button type="button" className="secondary" onClick={() => void pick()} disabled={disabled || picking}>
            {picking ? '고르는 중…' : '폴더 선택'}
          </button>
          <span className="hint">또는 폴더를 여기로 끌어다 놓으세요</span>
        </div>
        {picking && (
          <p className="hint folder-field-status" role="status">
            {notice ? `${notice} ` : ''}
            {PICKING_TEXT}
          </p>
        )}
      </div>
      {hint && <p className="hint">{hint}</p>}
      {shownError && (
        <p className="error-text field-err" role="alert">
          {shownError}
        </p>
      )}
      {manualMode === 'folded' && (
        <details className="folder-field-manual" open={pickError ? true : undefined}>
          <summary className="hint">직접 입력</summary>
          {manualInput('폴더 위치 직접 입력')}
        </details>
      )}
      {manualMode === 'open' && (
        <label className="folder-field-manual folder-field-fallback">
          <span className="hint">{MANUAL_FALLBACK_TEXT}</span>
          {manualInput(MANUAL_FALLBACK_TEXT)}
        </label>
      )}
    </div>
  )
}
