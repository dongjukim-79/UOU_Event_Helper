// 파일 받는 칸 공용 부품: 끌어다 놓기(파일·여러 파일·폴더 안까지) + 붙여넣기(⌘V/Ctrl+V로 파일·캡처 그림)
// + [파일 선택]·[폴더 선택] + 받는 형식·크기·개수 거르기(거른 것은 쉬운 말로 안내) + 놓는 중 강조.
// 쓰는 화면은 onFiles만 받으면 된다. 계산은 dropLogic.ts(tests/dropzone.test.mjs)에 있다.
import { useEffect, useId, useRef, useState, type ChangeEvent, type ClipboardEvent, type DragEvent, type ReactNode } from 'react'
import {
  FOLDER_NOT_ALLOWED,
  READING_TEXT,
  defaultHint,
  filesFromClipboard,
  grabEntries,
  hasFolder,
  isEditableTarget,
  itemsFromFiles,
  pasteKeyLabel,
  pastedItems,
  readAllEntries,
  rejectNotice,
  screenItems,
  type DropItem,
  type DropLimits,
  type Rejected,
} from './dropLogic'

export type { DropItem } from './dropLogic'

export interface DropZoneProps {
  /** 받은 것(거른 뒤). 폴더에서 온 것은 path에 '폴더/안/파일.pdf'처럼 상대 경로가 남는다. */
  onFiles: (items: DropItem[]) => void
  /** <input accept>와 같은 글('.pdf,.hwpx,image/*'). 비우면 무엇이든 받는다. */
  accept?: string
  /** 여러 개를 받을지(기본 true). false면 하나만. */
  multiple?: boolean
  /** 폴더를 받을지(기본 false). true면 [폴더 선택]도 보인다. */
  folders?: boolean
  /** 붙여넣기: true = 이 칸에 초점이 있을 때, 'global' = 화면 어디서나(글자 칸에 붙여 넣을 때는 빼고). 기본 false. */
  paste?: boolean | 'global'
  /** 칸 위 굵은 제목(선택). */
  label?: ReactNode
  /** 칸 안 안내. 비우면 '파일을 여기로 끌어다 놓으세요'처럼 알아서 쓴다. */
  hint?: ReactNode
  disabled?: boolean
  /** [파일 선택] 버튼(기본 true). */
  pickFiles?: boolean
  /** [폴더 선택] 버튼(기본 = folders). */
  pickFolder?: boolean
  fileButtonLabel?: string
  folderButtonLabel?: string
  /** 한 번에 받는 개수. */
  maxFiles?: number
  /** 파일 하나 크기(바이트). */
  maxFileSize?: number
  /** 이번에 받는 것 모두 더한 크기(바이트). */
  maxTotalSize?: number
  /** 숨김 파일(.DS_Store 등)을 뺄지(기본 true). 받는 화면이 직접 거르면 false. */
  skipHidden?: boolean
  /** 폴더를 훑을 때 최대 파일 수(기본 5000). */
  walkLimit?: number
  /** 거른 것이 있을 때(안내 문구는 부품이 직접 보인다). */
  onReject?: (rejected: Rejected[], notice: string) => void
  /** 폴더 안을 살피는 동안 true. */
  onReadingChange?: (reading: boolean) => void
  /** 바깥 상자에 더할 class(예: 'import-drop'). */
  className?: string
  /** 버튼 줄 옆에 더 그릴 것. */
  children?: ReactNode
}

function renamed(f: File, name: string): File {
  if (f.name === name) return f
  try {
    return new File([f], name, { type: f.type, lastModified: f.lastModified })
  } catch {
    return f
  }
}

export function DropZone({
  onFiles,
  accept,
  multiple = true,
  folders = false,
  paste = false,
  label,
  hint,
  disabled = false,
  pickFiles = true,
  pickFolder,
  fileButtonLabel = '파일 선택',
  folderButtonLabel = '폴더 선택',
  maxFiles,
  maxFileSize,
  maxTotalSize,
  skipHidden = true,
  walkLimit = 5000,
  onReject,
  onReadingChange,
  className,
  children,
}: DropZoneProps) {
  const id = useId()
  const [over, setOver] = useState(false)
  const [reading, setReading] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const dirInput = useRef<HTMLInputElement>(null)
  const limits: DropLimits = { accept, multiple, maxFiles, maxFileSize, maxTotalSize, skipHidden }
  const showFolderButton = pickFolder ?? folders
  const pasteKey = pasteKeyLabel(typeof navigator === 'undefined' ? '' : navigator.platform || navigator.userAgent)


  function setBusy(b: boolean) {
    setReading(b)
    onReadingChange?.(b)
  }

  function deliver(items: DropItem[], extra?: string) {
    const s = screenItems(items, limits)
    const msg = [extra, rejectNotice(s.rejected, limits)].filter(Boolean).join(' ')
    setNotice(msg || null)
    if (s.rejected.length > 0) onReject?.(s.rejected, msg)
    if (s.keep.length > 0) onFiles(s.keep)
  }

  function takePasted(files: File[]) {
    deliver(pastedItems(files, new Date()).map((p) => ({ file: renamed(p.file, p.path), path: p.path })))
  }

  // 최신 처리기를 전역 붙여넣기에서 쓰려고
  const latest = useRef({ takePasted, disabled })
  latest.current = { takePasted, disabled }

  // 화면 전역 붙여넣기
  useEffect(() => {
    if (paste !== 'global') return
    const onPaste = (e: globalThis.ClipboardEvent) => {
      if (latest.current.disabled || isEditableTarget(e.target as HTMLElement | null)) return
      const files = filesFromClipboard<File>(e.clipboardData)
      if (files.length === 0) return
      e.preventDefault()
      latest.current.takePasted(files)
    }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [paste])

  function onPasteHere(e: ClipboardEvent) {
    if (paste === false || paste === 'global' || disabled) return // 'global'은 위 처리기가 받는다
    const files = filesFromClipboard<File>(e.clipboardData)
    if (files.length === 0) return
    e.preventDefault()
    takePasted(files)
  }

  function onDragOver(e: DragEvent) {
    e.preventDefault()
    if (disabled) {
      e.dataTransfer.dropEffect = 'none'
      return
    }
    e.dataTransfer.dropEffect = 'copy'
    setOver(true)
  }

  function onDragLeave(e: DragEvent) {
    // 칸 안 버튼 위로 옮겨 갈 때는 강조를 끄지 않는다
    const to = e.relatedTarget as Node | null
    if (to && e.currentTarget.contains(to)) return
    setOver(false)
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setOver(false)
    if (disabled || reading) return
    // 항목은 놓은 그 순간에만 읽을 수 있다 — 기다리기 전에 모두 꺼낸다
    const got = grabEntries<File>(e.dataTransfer)
    if (got.entries.length === 0) {
      deliver(got.files)
      return
    }
    let entries = got.entries
    let extra: string | undefined
    if (!folders && hasFolder(entries)) {
      entries = entries.filter((x) => !x.isDirectory)
      extra = FOLDER_NOT_ALLOWED
      if (entries.length === 0) {
        setNotice(extra)
        return
      }
    }
    setBusy(true)
    readAllEntries<File>(entries, walkLimit)
      .then((items) => deliver(items, extra))
      .catch(() => setNotice('놓은 것을 읽지 못했습니다 — [파일 선택]으로 골라 주세요.'))
      .finally(() => setBusy(false))
  }

  function onPick(e: ChangeEvent<HTMLInputElement>) {
    if (e.target.files) deliver(itemsFromFiles(e.target.files))
    e.target.value = '' // 같은 것을 다시 고를 수 있게
  }

  const cls = ['drop-zone', className, over ? 'is-over' : '', disabled ? 'is-disabled' : ''].filter(Boolean).join(' ')
  const hintText = hint ?? defaultHint({ folders, paste: paste !== false, pasteKey })

  return (
    <div
      className={cls}
      onDragOver={onDragOver}
      onDragEnter={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      onPaste={onPasteHere}
      tabIndex={paste === true && !disabled ? 0 : undefined}
      aria-labelledby={label ? `${id}-label` : undefined}
      aria-describedby={`${id}-hint`}
      aria-disabled={disabled || undefined}
    >
      {label && (
        <p id={`${id}-label`} className="drop-zone-label">
          <strong>{label}</strong>
        </p>
      )}
      <p id={`${id}-hint`} className="hint">
        {hintText}
      </p>
      <div className="row-gap wrap">
        {pickFiles && (
          <button type="button" className="secondary" disabled={disabled} onClick={() => fileInput.current?.click()}>
            {fileButtonLabel}
          </button>
        )}
        {showFolderButton && (
          <button type="button" className="secondary" disabled={disabled} onClick={() => dirInput.current?.click()}>
            {folderButtonLabel}
          </button>
        )}
        {reading && (
          <span className="small muted" role="status">
            {READING_TEXT}
          </span>
        )}
        {children}
      </div>
      {pickFiles && <input ref={fileInput} type="file" multiple={multiple} accept={accept || undefined} hidden onChange={onPick} />}
      {showFolderButton && (
        <input ref={dirInput} type="file" multiple hidden onChange={onPick} {...{ webkitdirectory: '', directory: '' }} />
      )}
      {notice && (
        <p className="small drop-zone-notice" role="status">
          {notice}
        </p>
      )}
    </div>
  )
}
