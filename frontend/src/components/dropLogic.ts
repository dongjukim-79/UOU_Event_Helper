// 파일 받는 칸 공용 부품(DropZone)의 순수 계산 — 끌어다 놓은 것 펴기(폴더 안까지), 붙여넣은 파일 꺼내기,
// 받는 형식·크기·개수 거르기, 안내 문구. node:test로 바로 시험한다(tests/dropzone.test.mjs).
// 브라우저 객체(File·DataTransfer)는 모양(…Like)만 받아서, 시험에서는 가짜 객체를 넣는다.
import { josa } from '../josa.ts'

/** 부품이 넘겨주는 한 건: 파일과 상대 경로('2026 공유회/outputs/plan/inputs.json'). 낱개 파일이면 path = 이름. */
export interface DropItem<F = File> {
  file: F
  path: string
}

export function normPath(p: string): string {
  return p.replace(/\\/g, '/').replace(/^\/+/, '')
}

// ---------------------------------------------------------------------------------------------
// 끌어다 놓은 폴더 훑기(webkitGetAsEntry)

export interface EntryLike {
  isFile: boolean
  isDirectory: boolean
  name: string
  fullPath: string
}

export interface FileEntryLike<F> extends EntryLike {
  file: (ok: (f: F) => void, fail?: (e: unknown) => void) => void
}

export interface DirEntryLike extends EntryLike {
  createReader: () => { readEntries: (ok: (es: EntryLike[]) => void, fail?: (e: unknown) => void) => void }
}

export type Collected<F> = DropItem<F>

/** 폴더 하나의 항목을 다 읽는다 — readEntries는 한 번에 일부(크롬 100개)만 주므로 빈 배열이 올 때까지 다시 부른다. */
export async function readDir(dir: DirEntryLike): Promise<EntryLike[]> {
  const reader = dir.createReader()
  const all: EntryLike[] = []
  for (;;) {
    const batch = await new Promise<EntryLike[]>((ok, fail) => reader.readEntries(ok, fail))
    if (batch.length === 0) return all
    all.push(...batch)
  }
}

/** 끌어다 놓은 항목들을 파일 목록(상대 경로 보존)으로 편다. limit을 넘으면 거기서 멈춘다(너무 큰 폴더). */
export async function readAllEntries<F>(entries: EntryLike[], limit = 5000): Promise<Collected<F>[]> {
  const out: Collected<F>[] = []
  const walk = async (e: EntryLike): Promise<void> => {
    if (out.length >= limit) return
    if (e.isFile) {
      try {
        const f = await new Promise<F>((ok, fail) => (e as FileEntryLike<F>).file(ok, fail))
        out.push({ file: f, path: normPath(e.fullPath || e.name) })
      } catch {
        // 읽지 못한 파일은 건너뛴다(권한 등)
      }
    } else if (e.isDirectory) {
      let kids: EntryLike[] = []
      try {
        kids = await readDir(e as DirEntryLike)
      } catch {
        return
      }
      for (const k of kids) await walk(k)
    }
  }
  for (const e of entries) await walk(e)
  return out
}

// ---------------------------------------------------------------------------------------------
// 놓은 것·붙여넣은 것 꺼내기

export interface FileLike {
  name: string
  size: number
  type?: string
  webkitRelativePath?: string
}

export interface DropTransferItemLike {
  kind: string
  type?: string
  webkitGetAsEntry?: () => unknown
  getAsFile?: () => FileLike | null
}

export interface DropTransferLike {
  items?: ArrayLike<DropTransferItemLike> | null
  files?: ArrayLike<FileLike> | null
}

/** [파일 선택]·[폴더 선택]·옛 브라우저의 dt.files → 한 건씩(폴더 선택은 webkitRelativePath를 경로로). */
export function itemsFromFiles<F extends FileLike>(files: ArrayLike<F> | null | undefined): DropItem<F>[] {
  return Array.from(files ?? []).map((f) => ({ file: f, path: normPath(f.webkitRelativePath || f.name) }))
}

/**
 * 놓은 그 순간에 항목(entry)을 모두 꺼낸다 — 브라우저는 drop 처리가 끝나면 dt.items를 비우므로
 * await 하기 전에 이 함수를 불러야 한다. entry를 하나도 못 얻으면(옛 브라우저) files로 대신한다.
 */
export function grabEntries<F extends FileLike>(dt: DropTransferLike): { entries: EntryLike[]; files: DropItem<F>[] } {
  const entries: EntryLike[] = []
  for (const it of Array.from(dt.items ?? [])) {
    if (it.kind !== 'file') continue
    const entry = typeof it.webkitGetAsEntry === 'function' ? it.webkitGetAsEntry() : null
    if (entry) entries.push(entry as EntryLike)
  }
  if (entries.length > 0) return { entries, files: [] }
  return { entries, files: itemsFromFiles(dt.files as ArrayLike<F> | null | undefined) }
}

/** 놓은 것 중 폴더가 있는지(folders=false인 칸에서 안내하려고). */
export function hasFolder(entries: EntryLike[]): boolean {
  return entries.some((e) => e.isDirectory)
}

/** 클립보드(⌘V)의 파일·캡처 그림. 글자만 있으면 빈 목록 — 그때는 원래 붙여넣기를 막지 않는다. */
export function filesFromClipboard<F extends FileLike>(cd: DropTransferLike | null | undefined): F[] {
  if (!cd) return []
  const out: F[] = []
  for (const it of Array.from(cd.items ?? [])) {
    if (it.kind !== 'file' || typeof it.getAsFile !== 'function') continue
    const f = it.getAsFile()
    if (f) out.push(f as F)
  }
  if (out.length === 0) for (const f of Array.from(cd.files ?? [])) out.push(f as F)
  return out
}

const GENERIC_PASTE_NAME = /^(image|blob|untitled|clipboard|스크린샷|캡처)?(\.[a-z0-9]+)?$/i

function pad(n: number): string {
  return String(n).padStart(2, '0')
}

/** 캡처 그림은 이름이 'image.png'뿐이라 여러 장이 겹친다 → '붙여넣은 그림 20261122-143005.png'. 이름이 있으면 그대로. */
export function pastedName(name: string, type: string, now: Date, index = 0): string {
  if (name && !GENERIC_PASTE_NAME.test(name)) return name
  const ext = (/\.([a-z0-9]+)$/i.exec(name)?.[1] ?? MIME_EXT[type] ?? (type.startsWith('image/') ? type.slice(6) : 'bin')).toLowerCase()
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  const label = type.startsWith('image/') ? '붙여넣은 그림' : '붙여넣은 파일'
  return `${label} ${stamp}${index > 0 ? `-${index + 1}` : ''}.${ext}`
}

const MIME_EXT: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'image/heic': 'heic',
  'application/pdf': 'pdf',
}

/** 붙여넣기는 늘 '방금 놓은 것'처럼 다루므로 편 끝에 겹치지 않는 이름을 붙인다. 이름 바꾸기(새 File 만들기)는 부품 몫. */
export function pastedItems<F extends FileLike>(files: F[], now: Date): { file: F; path: string }[] {
  return files.map((f, i) => ({ file: f, path: pastedName(f.name, f.type ?? '', now, files.length > 1 ? i : 0) }))
}

// ---------------------------------------------------------------------------------------------
// 받는 형식·크기·개수 거르기

export interface AcceptRule {
  exts: string[] // '.pdf'(소문자)
  mimes: string[] // 'application/pdf'
  mimeGroups: string[] // 'image' ('image/*')
}

/** <input accept>와 같은 글: '.pdf,.hwpx,image/*'. 빈 글이면 무엇이든 받는다(null). */
export function parseAccept(accept: string | undefined | null): AcceptRule | null {
  const tokens = (accept ?? '')
    .split(',')
    .map((t) => t.trim().toLowerCase())
    .filter(Boolean)
  if (tokens.length === 0) return null
  const rule: AcceptRule = { exts: [], mimes: [], mimeGroups: [] }
  for (const t of tokens) {
    if (t.startsWith('.')) rule.exts.push(t)
    else if (t.endsWith('/*')) rule.mimeGroups.push(t.slice(0, -2))
    else if (t.includes('/')) rule.mimes.push(t)
    else rule.exts.push(`.${t}`)
  }
  return rule
}

export function extOf(name: string): string {
  const m = /\.[^./\\]+$/.exec(name)
  return m ? m[0].toLowerCase() : ''
}

export function matchesAccept(name: string, type: string | undefined, rule: AcceptRule | null): boolean {
  if (!rule) return true
  const ext = extOf(name)
  if (ext && rule.exts.includes(ext)) return true
  const t = (type ?? '').toLowerCase()
  if (t && rule.mimes.includes(t)) return true
  if (t && rule.mimeGroups.some((g) => t.startsWith(`${g}/`))) return true
  // 그림 확장자인데 브라우저가 형식을 비워 보낸 경우(HEIC 등)
  if (!t && rule.mimeGroups.includes('image') && /^\.(jpe?g|png|gif|webp|heic|heif|bmp)$/.test(ext)) return true
  return false
}

export interface DropLimits {
  accept?: string
  /** 한 번에 받는 개수(multiple=false면 1). 넘치면 앞에서부터 이만큼만 받는다. */
  maxFiles?: number
  /** 파일 하나 크기(바이트). */
  maxFileSize?: number
  /** 이번에 받는 것 모두 더한 크기(바이트). */
  maxTotalSize?: number
  multiple?: boolean
  /** 숨김 파일(.DS_Store·Thumbs.db 등)을 뺄지(기본 true). */
  skipHidden?: boolean
}

export type RejectKind = 'format' | 'big' | 'total' | 'count' | 'hidden'

export interface Rejected<F = File> {
  item: DropItem<F>
  kind: RejectKind
}

export interface Screened<F = File> {
  keep: DropItem<F>[]
  rejected: Rejected<F>[]
}

const HIDDEN_NAMES = new Set(['.ds_store', 'thumbs.db', 'desktop.ini'])

export function isHiddenPath(path: string): boolean {
  return normPath(path)
    .split('/')
    .some((seg) => seg.startsWith('.') || seg.startsWith('~$') || HIDDEN_NAMES.has(seg.toLowerCase()))
}

/** 받는 형식 → 크기 → 합계 → 개수 순으로 거른다. 남은 것은 들어온 순서 그대로. */
export function screenItems<F extends FileLike>(items: DropItem<F>[], lim: DropLimits = {}): Screened<F> {
  const rule = parseAccept(lim.accept)
  const maxFiles = lim.multiple === false ? 1 : lim.maxFiles
  const keep: DropItem<F>[] = []
  const rejected: Rejected<F>[] = []
  let total = 0
  for (const it of items) {
    const name = it.path.split('/').pop() || it.file.name
    if (lim.skipHidden !== false && isHiddenPath(it.path)) rejected.push({ item: it, kind: 'hidden' })
    else if (!matchesAccept(name, it.file.type, rule)) rejected.push({ item: it, kind: 'format' })
    else if (lim.maxFileSize != null && it.file.size > lim.maxFileSize) rejected.push({ item: it, kind: 'big' })
    else if (lim.maxTotalSize != null && total + it.file.size > lim.maxTotalSize) rejected.push({ item: it, kind: 'total' })
    else if (maxFiles != null && keep.length >= maxFiles) rejected.push({ item: it, kind: 'count' })
    else {
      keep.push(it)
      total += it.file.size
    }
  }
  return { keep, rejected }
}

// ---------------------------------------------------------------------------------------------
// 안내 문구(쉬운 말)

export function formatBytes(n: number): string {
  if (n >= 1024 * 1024 * 1024) return `${+(n / 1024 / 1024 / 1024).toFixed(1)}GB`
  if (n >= 1024 * 1024) return `${+(n / 1024 / 1024).toFixed(1)}MB`
  if (n >= 1024) return `${Math.round(n / 1024)}KB`
  return `${n}바이트`
}

const KIND_NAME: Record<string, string> = {
  '.pdf': 'PDF',
  '.hwp': '한글',
  '.hwpx': '한글',
  '.docx': '워드',
  '.doc': '워드',
  '.xlsx': '엑셀',
  '.xls': '엑셀',
  '.csv': '엑셀(CSV)',
  '.pptx': '파워포인트',
  '.txt': '글',
  '.md': '글',
  '.zip': '압축(zip)',
  '.ttf': '글꼴',
  '.otf': '글꼴',
  '.ttc': '글꼴',
  '.jpg': '그림',
  '.jpeg': '그림',
  '.png': '그림',
  '.webp': '그림',
  '.heic': '그림',
  '.gif': '그림',
}

const MIME_NAME: Record<string, string> = { image: '그림', text: '글', audio: '소리', video: '동영상' }

/** 받는 형식을 사람 말로: '.pdf,.hwpx,image/*' → 'PDF·한글·그림'. 받는 형식이 없으면 ''. */
export function describeAccept(accept: string | undefined | null): string {
  const rule = parseAccept(accept)
  if (!rule) return ''
  const names: string[] = []
  const push = (n: string) => {
    if (!names.includes(n)) names.push(n)
  }
  for (const e of rule.exts) push(KIND_NAME[e] ?? e.slice(1).toUpperCase())
  for (const m of rule.mimes) push(MIME_EXT[m] ? (KIND_NAME[`.${MIME_EXT[m]}`] ?? MIME_EXT[m].toUpperCase()) : '정해진 형식')
  for (const g of rule.mimeGroups) push(MIME_NAME[g] ?? '정해진 형식')
  return names.join('·')
}

/** 거른 것 한 줄 안내. 없으면 ''. 예: '2개는 넣지 않았습니다 — 받지 않는 형식 1개(PDF·그림만 받습니다), 너무 큼 1개(10MB까지).' */
export function rejectNotice<F>(rejected: Rejected<F>[], lim: DropLimits = {}): string {
  if (rejected.length === 0) return ''
  const n: Record<RejectKind, number> = { format: 0, big: 0, total: 0, count: 0, hidden: 0 }
  for (const r of rejected) n[r.kind] += 1
  const parts: string[] = []
  if (n.format) {
    const kinds = describeAccept(lim.accept)
    parts.push(`받지 않는 형식 ${n.format}개${kinds ? `(${kinds}만 받습니다)` : ''}`)
  }
  if (n.big) parts.push(`너무 큼 ${n.big}개${lim.maxFileSize != null ? `(하나에 ${formatBytes(lim.maxFileSize)}까지)` : ''}`)
  if (n.total) parts.push(`모두 합쳐 너무 큼 ${n.total}개${lim.maxTotalSize != null ? `(합쳐 ${formatBytes(lim.maxTotalSize)}까지)` : ''}`)
  if (n.count) {
    const max = lim.multiple === false ? 1 : lim.maxFiles
    parts.push(max === 1 ? `한 번에 하나만 받아 ${n.count}개를 뺐습니다` : `너무 많음 ${n.count}개${max != null ? `(한 번에 ${max}개까지)` : ''}`)
  }
  if (n.hidden) parts.push(`숨김 파일 ${n.hidden}개`)
  return `${rejected.length}개는 넣지 않았습니다 — ${parts.join(', ')}.`
}

/** 폴더를 받지 않는 칸에 폴더를 놓았을 때. */
export const FOLDER_NOT_ALLOWED = '이 칸은 폴더를 받지 않습니다 — 폴더 안의 파일을 골라 넣으세요.'
export const READING_TEXT = '폴더 안 파일을 살피는 중…'

/** 붙여넣기 단축키 이름: 맥이면 '⌘V', 아니면 'Ctrl+V'. 모르면 둘 다. */
export function pasteKeyLabel(platform: string | undefined | null): string {
  if (!platform) return '⌘V·Ctrl+V'
  return /mac|iphone|ipad/i.test(platform) ? '⌘V' : 'Ctrl+V'
}

/** 칸 안 기본 안내: 무엇을 어떻게 넣는지. 예: '파일·폴더를 여기로 끌어다 놓거나 붙여 넣으세요(⌘V)'. */
export function defaultHint(opts: { folders?: boolean; paste?: boolean; pasteKey?: string }): string {
  const what = opts.folders ? '파일·폴더' : '파일'
  const how = opts.paste ? `여기로 끌어다 놓거나 붙여 넣으세요(${opts.pasteKey ?? '⌘V·Ctrl+V'})` : '여기로 끌어다 놓으세요'
  return `${what}${josa(what, '을', '를')} ${how}`
}

/** 화면 전역 붙여넣기에서 무시할 자리: 글자 칸에 붙여 넣는 중이면 원래대로 둔다. */
export function isEditableTarget(t: { tagName?: string; isContentEditable?: boolean; type?: string } | null | undefined): boolean {
  if (!t) return false
  if (t.isContentEditable) return true
  const tag = (t.tagName ?? '').toUpperCase()
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (tag !== 'INPUT') return false
  return !['button', 'checkbox', 'radio', 'file', 'submit', 'reset', 'range', 'color'].includes((t.type ?? 'text').toLowerCase())
}
