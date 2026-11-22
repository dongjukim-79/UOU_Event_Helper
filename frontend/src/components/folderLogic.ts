// 폴더 칸(FolderField)의 순수 계산 — 끌어다 놓은 것의 이름 읽기와 안내 문구. node:test로 시험한다.
// 브라우저는 끌어다 놓은 폴더의 전체 경로를 알려 주지 않으므로, 이름만 읽어 안내하고 폴더 선택 창을 연다.

export interface DropEntryLike {
  isDirectory: boolean
  name: string
}

export interface DropItemLike {
  kind: string
  webkitGetAsEntry?: () => DropEntryLike | null
}

export interface DropLike {
  items?: ArrayLike<DropItemLike> | null
  files?: ArrayLike<{ name: string }> | null
}

export interface DroppedThing {
  name: string | null
  isFolder: boolean | null // 알 수 없으면 null
}

/** 끌어다 놓은 첫 항목의 이름과 폴더 여부. 아무것도 없으면 name null. */
export function droppedThing(dt: DropLike | null | undefined): DroppedThing {
  if (!dt) return { name: null, isFolder: null }
  const items = dt.items
  if (items && items.length > 0) {
    const it = items[0]
    if (it && it.kind === 'file' && typeof it.webkitGetAsEntry === 'function') {
      try {
        const entry = it.webkitGetAsEntry()
        if (entry && entry.name) return { name: entry.name, isFolder: !!entry.isDirectory }
      } catch {
        // 읽지 못하면 파일 목록으로 넘어간다
      }
    }
  }
  const files = dt.files
  if (files && files.length > 0 && files[0]?.name) return { name: files[0].name, isFolder: null }
  return { name: null, isFolder: null }
}

/** 놓은 뒤 폴더 선택 창을 열며 보일 안내. */
export function dropNotice(d: DroppedThing): string {
  if (!d.name) return '폴더를 찾는 창을 엽니다. 쓰려는 폴더를 골라 주세요.'
  if (d.isFolder === false) return `"${d.name}" 파일이 든 폴더를 찾는 창을 엽니다. 그 폴더를 골라 주세요.`
  return `"${d.name}" 폴더를 찾는 창을 엽니다. 같은 폴더를 골라 주세요.`
}

export const PICKING_TEXT = '폴더 선택 창이 열렸습니다(다른 창 뒤에 있을 수 있어요).'
export const EMPTY_TEXT = '아직 고르지 않았습니다.'

/** 경로의 마지막 폴더 이름(맥·윈도우 구분 문자 모두). */
export function folderName(path: string): string {
  const t = path.replace(/[\\/]+$/, '')
  const i = Math.max(t.lastIndexOf('/'), t.lastIndexOf('\\'))
  return i >= 0 ? t.slice(i + 1) || t : t
}

/** 폴더 위치를 손으로 넣는 칸을 어떻게 보일지. */
export type ManualInputMode = 'none' | 'open' | 'folded'

/**
 * allowManual이 false인 칸(행사 폴더)은 손으로 넣는 칸을 그리지 않는다.
 * 다만 폴더 선택 창이 오류를 돌려주면(창을 못 여는 PC) 대신 쓸 칸을 펼쳐 보인다.
 * allowManual이 true면 지금처럼 접힌 '직접 입력'.
 */
export function showManualInput(allowManual: boolean, pickError: string | null | undefined): ManualInputMode {
  if (allowManual) return 'folded'
  return pickError ? 'open' : 'none'
}

export const MANUAL_FALLBACK_TEXT = '창이 열리지 않으면 여기에 폴더 위치를 붙여 넣으세요'
