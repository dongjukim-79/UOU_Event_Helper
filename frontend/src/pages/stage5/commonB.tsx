// 5단계 화면 갈래 B(전자서명·만족도) 공용: 모듈 입력 편집 훅(CAS 저장), KST 일시 칸, 파일 받기 단추, 작은 표시 부품.
// 입력(outputs/<모듈>/inputs.json)에는 개인정보가 없다. 서버가 지키는 칸(page_id·tokens·status·전자서명 evidence)은
// 보내도 서버가 무시한다(attendee/pages.merge_user_inputs).
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  api,
  downloadFile,
  errorMessage,
  isPageInputsConflict,
  type AttendeeInputsMap,
  type AttendeeInputsView,
} from '../../api'
import { Badge } from '../../components'
import { fromLocalInput, toLocalInput } from './logicB'
import './stage5B.css'

type BModule = 'esign' | 'survey'

export interface InputsEditor<M extends BModule> {
  /** 편집 중인 값(불러오기 전이면 null). */
  draft: AttendeeInputsMap[M] | null
  /** 서버에 저장한 값(dirty 판정용). */
  saved: AttendeeInputsMap[M] | null
  /** 아직 한 번도 저장하지 않은 제안값(만족도 기본 문항 등)인가. */
  unsaved: boolean
  dirty: boolean
  set: (patch: Partial<AttendeeInputsMap[M]>) => void
  replace: (v: AttendeeInputsMap[M]) => void
  save: (prepare?: (v: AttendeeInputsMap[M]) => AttendeeInputsMap[M]) => Promise<AttendeeInputsMap[M] | null>
  reload: () => Promise<void>
  /** 서버 쪽 값만 다시 받아 넣는다(증빙 표시처럼 다른 경로가 입력을 바꾼 뒤). 고치던 칸은 지킨다. */
  syncServer: (v: AttendeeInputsMap[M]) => void
  saving: boolean
  loadError: unknown
  error: unknown
  conflict: boolean
  clearError: () => void
  savedAt: number | null
}

/**
 * 전자서명·만족도 입력 편집. GET …/inputs로 읽고 PUT …/inputs(base_sha256 CAS)로 저장한다.
 * 409 conflict면 conflict=true — 화면은 [다시 불러오기]를 보인다(고친 내용은 저장되지 않음).
 * onSaved는 저장 뒤 한 번(페이지 보기·검사 판을 다시 읽게).
 */
export function useInputsEditor<M extends BModule>(
  eventId: string,
  module: M,
  onSaved?: () => void,
  /** useAttendeePage().inputsSeq — 올리기·상태·교체 뒤 서버 칸과 CAS 기준을 다시 받는다(고치던 칸은 지킴). */
  serverSeq = 0,
): InputsEditor<M> {
  const [view, setView] = useState<AttendeeInputsView<AttendeeInputsMap[M]> | null>(null)
  const [draft, setDraft] = useState<AttendeeInputsMap[M] | null>(null)
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [error, setError] = useState<unknown>(null)
  const [savedAt, setSavedAt] = useState<number | null>(null)
  const onSavedRef = useRef(onSaved)
  onSavedRef.current = onSaved

  const reload = useCallback(async () => {
    setLoadError(null)
    setError(null)
    try {
      const v = await api.getAttendeeInputs(eventId, module)
      setView(v)
      setDraft(v.inputs)
    } catch (e) {
      setLoadError(e)
    }
  }, [eventId, module])

  useEffect(() => {
    setView(null)
    setDraft(null)
    void reload()
  }, [reload])

  const save = useCallback(
    async (prepare?: (v: AttendeeInputsMap[M]) => AttendeeInputsMap[M]) => {
      if (!draft || !view) return null
      setSaving(true)
      setError(null)
      try {
        const body = prepare ? prepare(draft) : draft
        const v = await api.saveAttendeeInputs(eventId, module, { inputs: body, base_sha256: view.saved ? view.sha256 : null })
        setView(v)
        setDraft(v.inputs)
        setSavedAt(Date.now())
        onSavedRef.current?.()
        return v.inputs
      } catch (e) {
        setError(e)
        return null
      } finally {
        setSaving(false)
      }
    },
    [draft, view, eventId, module],
  )

  const syncServer = useCallback((v: AttendeeInputsMap[M]) => {
    // 다른 경로(증빙 표시)로 바뀐 파일 — 해시가 달라졌으니 다시 읽어 CAS 기준을 맞춘다
    void api.getAttendeeInputs(eventId, module).then(
      (fresh) => {
        setView(fresh)
        setDraft((d) => (d ? { ...d, ...pickServer(fresh.inputs) } : fresh.inputs))
      },
      () => setDraft((d) => (d ? { ...d, ...pickServer(v) } : v)),
    )
  }, [eventId, module])

  useEffect(() => {
    if (!serverSeq) return
    // 서버가 inputs.json을 다시 썼다(status·page_id·tokens) — 해시가 바뀌었으니 다시 읽어 CAS 기준을 맞춘다
    void api.getAttendeeInputs(eventId, module).then(
      (fresh) => {
        setView(fresh)
        setDraft((d) => (d ? { ...d, ...pickServer(fresh.inputs) } : fresh.inputs))
      },
      () => undefined,
    )
  }, [serverSeq, eventId, module])

  const saved = view?.inputs ?? null
  return {
    draft,
    saved,
    unsaved: !!view && !view.saved,
    dirty: !!draft && !!saved && JSON.stringify(draft) !== JSON.stringify(saved),
    set: useCallback((patch) => setDraft((d) => (d ? { ...d, ...patch } : d)), []),
    replace: useCallback((v) => setDraft(v), []),
    save,
    reload,
    syncServer,
    saving,
    loadError,
    error,
    conflict: isPageInputsConflict(error),
    clearError: useCallback(() => setError(null), []),
    savedAt,
  }
}

/** 서버가 지키는 칸만(증빙 표시·판 올리기 뒤 맞출 때). attendee/pages.py SERVER_FIELDS·EXTRA_SERVER_FIELDS와 같은 목록. */
function pickServer<T>(v: T): Partial<T> {
  const o = v as Record<string, unknown>
  const keys = ['page_id', 'tokens', 'prev_tokens', 'last_seq', 'test_checked_at', 'consent_version', 'status', 'evidence', 'link_version']
  return Object.fromEntries(keys.filter((k) => k in o).map((k) => [k, o[k]])) as Partial<T>
}

/** [저장] 줄: 저장 단추 + 상태(고침 있음·저장함) + 오류. conflict면 [다시 불러오기]. */
export function SaveBar<M extends BModule>({
  editor,
  label = '저장',
  note,
  prepare,
}: {
  editor: InputsEditor<M>
  label?: string
  note?: ReactNode
  /** 저장 직전 정리(만족도 문항 번호 다시 매기기 등). */
  prepare?: (v: AttendeeInputsMap[M]) => AttendeeInputsMap[M]
}) {
  const [justSaved, setJustSaved] = useState(false)
  useEffect(() => {
    if (!editor.savedAt) return
    setJustSaved(true)
    const t = setTimeout(() => setJustSaved(false), 2500)
    return () => clearTimeout(t)
  }, [editor.savedAt])
  return (
    <div className="s5b-savebar">
      <div className="row-gap wrap">
        <button type="button" disabled={editor.saving || !editor.draft || (!editor.dirty && !editor.unsaved)} onClick={() => void editor.save(prepare)}>
          {editor.saving ? '저장하는 중…' : label}
        </button>
        {editor.unsaved && <Badge tone="info">아직 저장 전(제안값)</Badge>}
        {editor.dirty && <Badge tone="warn">고친 것 있음</Badge>}
        {justSaved && !editor.dirty && <Badge tone="ok">저장함</Badge>}
        {note}
      </div>
      {editor.error != null && (
        <p className="small error-text" role="alert">
          {editor.conflict ? '다른 곳에서 먼저 저장했습니다. 다시 불러온 뒤 고치세요. 지금 고친 내용은 저장되지 않았습니다.' : errorMessage(editor.error)}{' '}
          {editor.conflict && (
            <button type="button" className="secondary small-btn" onClick={() => void editor.reload()}>
              다시 불러오기
            </button>
          )}
        </p>
      )}
    </div>
  )
}

/** KST 일시 칸(datetime-local). 비우면 null = 모듈 기본값. */
export function KstDateTime({
  label,
  value,
  onChange,
  hint,
  disabled = false,
}: {
  label: string
  value: string | null
  onChange: (v: string | null) => void
  hint?: ReactNode
  disabled?: boolean
}) {
  return (
    <label>
      {label}
      <input type="datetime-local" value={toLocalInput(value)} disabled={disabled} onChange={(e) => onChange(fromLocalInput(e.target.value))} />
      {hint && <span className="small muted s5b-hint">{hint}</span>}
    </label>
  )
}

/** 숫자 칸(비우면 null). min·max 밖이면 그 끝으로. */
export function NumberField({
  label,
  value,
  onChange,
  min,
  max,
  step = 1,
  hint,
  nullable = true,
}: {
  label: string
  value: number | null
  onChange: (v: number | null) => void
  min?: number
  max?: number
  step?: number
  hint?: ReactNode
  nullable?: boolean
}) {
  return (
    <label>
      {label}
      <input
        type="number"
        inputMode="decimal"
        value={value === null ? '' : String(value)}
        min={min}
        max={max}
        step={step}
        onChange={(e) => {
          const raw = e.target.value.trim()
          if (!raw) {
            onChange(nullable ? null : (min ?? 0))
            return
          }
          let n = Number(raw)
          if (Number.isNaN(n)) return
          if (min !== undefined) n = Math.max(min, n)
          if (max !== undefined) n = Math.min(max, n)
          onChange(n)
        }}
      />
      {hint && <span className="small muted s5b-hint">{hint}</span>}
    </label>
  )
}

/** 파일 받기 단추(오류는 옆에 글로). */
export function FetchButton({ url, name, label }: { url: string; name: string; label: string }) {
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

/** 불러오기 실패·중 표시(입력 편집기). */
export function EditorLoading<M extends BModule>({ editor, what }: { editor: InputsEditor<M>; what: string }) {
  if (editor.loadError != null) {
    return (
      <p className="small error-text" role="alert">
        {what}을(를) 불러오지 못했습니다: {errorMessage(editor.loadError)}{' '}
        <button type="button" className="secondary small-btn" onClick={() => void editor.reload()}>
          다시 불러오기
        </button>
      </p>
    )
  }
  return <p className="small muted">불러오는 중…</p>
}
