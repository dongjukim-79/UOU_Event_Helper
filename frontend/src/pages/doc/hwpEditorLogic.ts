// 한글 편집기 화면 문구(시험하기 쉽게 화면과 떼어 둔다).

export type EditorPhase = 'starting' | 'loading' | 'ready' | 'saving' | 'failed'

/** 저장 단추 옆 상태 문구. */
export function editorStatusText(phase: EditorPhase, dirty: boolean, savedAt: string | null): string {
  if (phase === 'starting') return '편집기를 여는 중…'
  if (phase === 'loading') return '문서를 불러오는 중…'
  if (phase === 'saving') return '저장하는 중… (저장하면 사실 검사를 다시 합니다)'
  if (phase === 'failed') return '편집기를 열지 못했습니다'
  if (dirty) return '저장하지 않은 수정이 있습니다'
  if (savedAt) return `저장됨 · ${savedAt}`
  return '고칠 곳을 눌러 바로 고치세요'
}

/** 편집본과 초안의 관계 알림. null이면 띄우지 않는다. */
export function draftChangedNotice(edited: { draft_changed: boolean } | null | undefined): string | null {
  if (!edited?.draft_changed) return null
  return 'AI 초안이 바뀌었습니다(새로 만들기·채택·표 다시 채우기). 지금 편집본은 예전 초안에서 시작한 것입니다.'
}

/** 편집기를 다시 불러올 열쇠: 편집본이 있으면 편집본 해시, 없으면 초안 해시. */
export function editorReloadKey(doc: { sha256: string; edited?: { sha256: string } | null }): string {
  return doc.edited ? `e:${doc.edited.sha256}` : `d:${doc.sha256}`
}

// ---- 글꼴 공급(설정 > 글꼴에서 넣은 글꼴 → 편집기 face 목록) ----

/** 넣은 글꼴 한 개(api.UserFont에서 쓰는 칸만). */
export interface FontEntry {
  name: string
  size: number
  families: string[]
  weight: number
  italic: boolean
}

export interface FontFace {
  id: string
  family: string
  fullName: string
  postscriptName: string
  style: string
  weight: number
  slant: 'normal' | 'italic'
  aliases: string[]
}

/** 넣은 글꼴 목록 → 편집기 face 목록. 첫 이름이 대표, 나머지(한글 이름 등)는 별칭. */
export function facesOf(fonts: FontEntry[]): FontFace[] {
  return fonts
    .filter((f) => f.families.length > 0)
    .map((f) => {
      const [family, ...rest] = f.families
      return {
        id: f.name,
        family,
        fullName: family,
        postscriptName: family.replace(/\s+/g, ''),
        style: f.italic ? 'Italic' : f.weight >= 700 ? 'Bold' : 'Regular',
        weight: f.weight,
        slant: f.italic ? 'italic' : 'normal',
        aliases: Array.from(new Set(rest)).slice(0, 32),
      }
    })
}

export function fontsRevision(fonts: FontEntry[]): string {
  return fonts.map((f) => `${f.name}:${f.size}`).join('|') || 'empty'
}


/** 편집기의 브라우저 자동 보관(복구 초안)을 끈다 — 저장은 앱 서버가 맡는다. 편집기와 같은 출처라 설정 칸을 공유한다. */
export function disableStudioAutosave(storage: Pick<Storage, 'getItem' | 'setItem'> = globalThis.localStorage): void {
  try {
    const raw = storage.getItem('rhwp-settings')
    const cur = raw ? (JSON.parse(raw) as Record<string, unknown>) : {}
    const auto = (cur.autosave && typeof cur.autosave === 'object' ? cur.autosave : {}) as Record<string, unknown>
    if (auto.recoveryEnabled === false && auto.idleSaveEnabled === false) return
    storage.setItem('rhwp-settings', JSON.stringify({ ...cur, autosave: { ...auto, recoveryEnabled: false, idleSaveEnabled: false } }))
  } catch {
    /* 저장소를 못 쓰면 그대로(편집기 기본값) */
  }
}


// ---- 저장·다시 불러오기 판단(편집기 상태를 보고 정한다) ----

/** 편집기 getDocumentState에서 견주는 칸만. 못 읽었으면 null. */
export interface EditorDocState {
  dirty?: boolean
  documentEpoch?: number
  changeSeq?: number
  documentSha256?: string
}

/**
 * 저장을 시작할 때와 서버가 받은 뒤의 편집기 상태가 같은가.
 * 같아야만 '저장됨'으로 표시한다 — 저장하는 동안 더 친 글자는 서버에 가지 않았으므로 고친 것으로 남긴다.
 * 어느 쪽이든 못 읽었거나 견줄 칸이 없으면 같다고 보지 않는다(잃는 쪽보다 한 번 더 저장하게 하는 쪽).
 */
export function sameEditorState(before: EditorDocState | null, after: EditorDocState | null): boolean {
  if (!before || !after) return false
  if (typeof before.changeSeq !== 'number' || typeof after.changeSeq !== 'number') return false
  if (before.changeSeq !== after.changeSeq) return false
  if (before.documentEpoch !== after.documentEpoch) return false
  if (typeof before.documentSha256 === 'string' && typeof after.documentSha256 === 'string') {
    return before.documentSha256 === after.documentSha256
  }
  return true
}

/**
 * 다시 불러올 열쇠가 바뀌었을 때(새 초안·채택·다시 시작) 편집기를 어떻게 할지.
 * - 'skip': 이미 그 판이 열려 있다
 * - 'hold': 고치던 것이 있다(화면 표시 또는 편집기에 직접 물은 dirty). 덮지 않고 알림만 띄운다
 * - 'load': 연다
 * liveDirty: 편집기에 물은 값(못 물었으면 null). 문서가 이미 열려 있는데 못 물었으면 덮지 않는다.
 */
export function reloadDecision(opts: {
  openedKey: string | null
  reloadKey: string
  dirty: boolean
  liveDirty: boolean | null
}): 'skip' | 'hold' | 'load' {
  if (opts.openedKey === opts.reloadKey) return 'skip'
  if (opts.dirty) return 'hold'
  if (opts.openedKey === null) return 'load'
  if (opts.liveDirty === null || opts.liveDirty) return 'hold'
  return 'load'
}

/** 고치던 것이 있어 새 판을 열지 않았을 때 편집기 위 알림. 열쇠가 'd:'면 새 초안, 'e:'면 편집본이 바뀐 것. */
export function pendingReloadNotice(reloadKey: string): string {
  return reloadKey.startsWith('d:')
    ? '새 AI 초안이 도착했습니다. 편집기에 저장하지 않은 수정이 있어 그대로 두었습니다.'
    : '저장된 편집본이 바뀌었습니다. 편집기에 저장하지 않은 수정이 있어 그대로 두었습니다.'
}

/**
 * 검사 결과의 'N번째 줄로 가기'를 누를 때: 편집기 화면이면 고급(원고 MD) 칸을 먼저 펼쳐야 그 줄이 보인다.
 * 편집본이 있으면 줄 번호가 편집본 기준이라 단추 자체를 숨긴다(null).
 */
export function goToLinePlan(opts: { editorMode: boolean; edited: boolean; mdOpen: boolean }): { openMd: boolean } | null {
  if (opts.edited) return null
  return { openMd: opts.editorMode && !opts.mdOpen }
}

/**
 * 내보낸 파일이 지금 문서보다 낡았는가(서버 stale.py와 같은 규칙).
 * - 기안 본문(approval_body): 그 part 해시(approvalSha)와. 아직 모르면(null) 낡았다고 하지 않는다
 * - 붙임(attachment): 늘 AI 초안(document.md) 해시와 — 붙임은 편집본이 있어도 초안에서 만든다
 * - 본문(main 등): 편집본이 있으면 편집본 해시, 없으면 초안 해시와
 * - 예외: 편집본에서 전자결재 본문을 찾지 못해 초안 평문으로 대신 만든 본문 txt(경고 EDITED_PLAIN_FALLBACK이
 *   붙은 기록)는 초안에서 만들었으므로 초안 해시와(서버 stale.draft_plain_fallback)
 */
export const EDITED_PLAIN_FALLBACK =
  '고친 문서에서 전자결재 본문을 찾지 못해 AI 초안 문장으로 만들었습니다 — 복사한 글을 확인하세요'

export function isExportStale(
  rec: { role: string; from_sha256: string; format?: string; warnings?: string[] },
  doc: { sha256: string; edited?: { sha256: string } | null },
  approvalSha: string | null = null,
): boolean {
  if (rec.role === 'approval_body') return approvalSha !== null && rec.from_sha256 !== approvalSha
  if (rec.role === 'attachment') return rec.from_sha256 !== doc.sha256
  const draftPlain = rec.role === 'main' && rec.format === 'txt' && !!rec.warnings?.includes(EDITED_PLAIN_FALLBACK)
  if (draftPlain) return rec.from_sha256 !== doc.sha256
  return rec.from_sha256 !== (doc.edited?.sha256 || doc.sha256)
}
