// 문서 화면의 한글 편집기(rhwp, 결정 42). 이 PC의 앱 서버가 내주는 /rhwp/ 편집기를 iframe으로 붙인다(외부 주소 금지).
// 연 파일: 편집본이 있으면 편집본, 없으면 AI 초안(MD)에서 만든 HWPX. [저장]하면 HWPX를 서버에 올리고
// 서버가 다시 글로 읽어 사실 검사를 돌린 DocView를 돌려준다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, errorMessage, getEditorFile, putEditorFile, type DocView } from '../../api'
import {
  disableStudioAutosave,
  editorStatusText,
  pendingReloadNotice,
  reloadDecision,
  sameEditorState,
  type EditorDocState,
  type EditorPhase,
} from './hwpEditorLogic'
import { attachHostFonts } from './hwpFonts'

// @rhwp/editor의 쓰는 부분만(패키지 타입을 그대로 들이면 화면 빌드가 무거워져 필요한 것만 적는다)
interface RhwpEditorApi {
  loadFile(data: ArrayBuffer | Uint8Array, fileName?: string, options?: { skipUnsavedGuard?: boolean; suppressDialogs?: boolean }): Promise<{ pageCount: number }>
  exportHwpx(): Promise<Uint8Array>
  notifySaved(fileName?: string): Promise<{ ok: true; wasDirty: boolean }>
  onDocumentChanged(listener: (ev: { dirty?: boolean }) => void): () => void
  // changeSeq·documentSha256: 저장하는 동안 더 고쳤는지 견줄 때 쓴다(RhwpDocumentStateV1)
  getDocumentState(): Promise<{ dirty: boolean; pageCount: number; documentEpoch: number; changeSeq: number; documentSha256: string }>
  destroy(): void
  chrome?: { set(v: Partial<{ menu: boolean; toolbar: boolean; statusbar: boolean }>): Promise<unknown> }
}

export const STUDIO_URL = '/rhwp/'
// 끼워 쓰기(embed) 모드: 편집기 안 파일 열기·저장·복구 창이 빠지고 문서 교체는 이 화면만 한다
const STUDIO_EMBED_URL = '/rhwp/?chrome=embed'

// 편집기의 위 차림표(파일·편집·보기…)는 숨기고 도구 막대(글자 모양·문단·표)만 보인다.
// chrome.set({menu:false})는 머리 전체를 숨기므로, 같은 출처 iframe 안에 작은 스타일을 넣어 도구 막대를 되살린다.
// [파일] 차림표가 없으니 편집기 안에서 따로 열기·저장하지 않고, 저장은 이 화면의 [저장]만 쓴다.
const TOOLBAR_ONLY_CSS =
  '#studio-root.rhwp-chrome-no-menu #studio-header{display:block!important}' +
  '#studio-root #menu-bar{display:none!important}' +
  '#studio-root #toolbox-basic-toggle{display:none!important}'

function showToolbarOnly(iframe: HTMLIFrameElement): void {
  const apply = () => {
    try {
      const d = iframe.contentDocument
      if (!d || d.getElementById('uou-toolbar-only')) return
      const st = d.createElement('style')
      st.id = 'uou-toolbar-only'
      st.textContent = TOOLBAR_ONLY_CSS
      d.head.appendChild(st)
    } catch {
      /* 다른 출처면 건드리지 않는다 */
    }
  }
  apply()
  iframe.addEventListener('load', apply)
}

/** 앱에 편집기가 들어 있는지(설치 때 빌드했는지). 없으면 화면은 예전 원고 편집으로 돌아간다. */
export async function studioAvailable(): Promise<boolean> {
  try {
    const res = await fetch(`${STUDIO_URL}index.html`, { method: 'GET', credentials: 'same-origin', cache: 'no-store' })
    if (!res.ok) return false
    const text = await res.text()
    return text.includes('rhwp')
  } catch {
    return false
  }
}

export interface HwpEditorProps {
  eventId: string
  module: string
  doc: DocView
  // 다시 불러오게 하는 값(새 초안·채택·다시 시작 뒤 바뀜)
  reloadKey: string
  fileName: string
  onSaved: (v: DocView) => void
  onDirtyChange: (dirty: boolean) => void
  // 저장 함수를 밖(떠나기 확인 창의 [저장])에서 부를 수 있게
  saveRef?: React.MutableRefObject<(() => Promise<boolean>) | null>
  // 충돌 뒤 [다시 불러오기]로 저장된 문서를 새로 열었을 때 — 화면(DocView: 검사 결과·배지·내보내기 비교)도 새로 받게
  onReloaded?: () => void
}

/** 편집기 상태를 읽는다. 못 읽으면 null(문서를 바꾸는 중 등). */
async function readState(ed: RhwpEditorApi): Promise<EditorDocState | null> {
  try {
    const st = await ed.getDocumentState()
    return st && typeof st === 'object' ? st : null
  } catch {
    return null
  }
}

export default function HwpEditor({ eventId, module, doc, reloadKey, fileName, onSaved, onDirtyChange, saveRef, onReloaded }: HwpEditorProps) {
  const boxRef = useRef<HTMLDivElement | null>(null)
  const editorRef = useRef<RhwpEditorApi | null>(null)
  const openedRef = useRef<{ source: 'edited' | 'draft'; sha: string; fromMdSha: string | null } | null>(null)
  // 지금 편집기에 열린 판의 열쇠(editorReloadKey와 같은 꼴). 내가 저장해 바뀐 열쇠면 다시 불러오지 않는다
  const openedKeyRef = useRef<string | null>(null)
  const [phase, setPhase] = useState<EditorPhase>('starting')
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [savedAt, setSavedAt] = useState<string | null>(null)
  const [editorReady, setEditorReady] = useState(false)
  const dirtyRef = useRef(false)
  // 저장이 도는 중인지(두 번 눌러 같은 base로 두 번 올리면 두 번째가 거짓 충돌 409가 된다)
  const savingRef = useRef(false)
  // 고치던 것이 있어 열지 않은 새 판의 열쇠(알림과 [불러오기] 단추를 띄운다)
  const [pendingKey, setPendingKey] = useState<string | null>(null)
  // 저장하는 동안 더 고친 것이 있어 '저장됨'으로 만들지 않았을 때 알림
  const [savedPartly, setSavedPartly] = useState(false)
  const nameRef = useRef(fileName)
  nameRef.current = fileName

  const markDirty = useCallback(
    (d: boolean) => {
      dirtyRef.current = d
      setDirty(d)
      onDirtyChange(d)
    },
    [onDirtyChange],
  )

  // 편집기 만들기(한 번)
  useEffect(() => {
    let cancelled = false
    let off: (() => void) | null = null
    const box = boxRef.current
    if (!box) return
    setPhase('starting')
    import('@rhwp/editor')
      .then(async (mod) => {
        disableStudioAutosave()
        const ed = (await mod.createEditor(box, { studioUrl: STUDIO_EMBED_URL, height: '100%' })) as unknown as RhwpEditorApi
        if (cancelled) {
          ed.destroy()
          return
        }
        editorRef.current = ed
        // 쉬운 화면: 위 차림표는 숨기고 도구 막대만(글자 모양·표 고치기는 도구 막대에 있다)
        try {
          await ed.chrome?.set({ menu: false, toolbar: true, statusbar: true })
        } catch {
          /* 옛 판 편집기는 chrome이 없다 */
        }
        const iframe = box.querySelector('iframe')
        if (iframe) {
          showToolbarOnly(iframe)
          void attachHostFonts(iframe)
        }
        off = ed.onDocumentChanged((ev) => {
          if (ev && typeof ev.dirty === 'boolean') markDirty(ev.dirty)
          else markDirty(true)
        })
        setEditorReady(true)
      })
      .catch((e) => {
        if (cancelled) return
        setError(`한글 편집기를 띄우지 못했습니다 — ${errorMessage(e)}`)
        setPhase('failed')
      })
    return () => {
      cancelled = true
      off?.()
      editorRef.current?.destroy()
      editorRef.current = null
      setEditorReady(false)
    }
  }, [markDirty])

  const load = useCallback(
    async (source: 'auto' | 'draft' = 'auto'): Promise<boolean> => {
      const ed = editorRef.current
      if (!ed) return false
      setPhase('loading')
      setError(null)
      setConflict(false)
      setSavedPartly(false)
      try {
        const f = await getEditorFile(eventId, module, source)
        const name = nameRef.current
        await ed.loadFile(f.data, name.endsWith('.hwpx') ? name : `${name}.hwpx`, {
          skipUnsavedGuard: true,
          suppressDialogs: true,
        })
        openedRef.current = { source: f.source, sha: f.sha, fromMdSha: f.fromMdSha }
        openedKeyRef.current = `${f.source === 'edited' ? 'e' : 'd'}:${f.sha}`
        markDirty(false)
        setPendingKey(null)
        setPhase('ready')
        return true
      } catch (e) {
        setError(errorMessage(e))
        setPhase('failed')
        return false
      }
    },
    [eventId, module, markDirty],
  )

  // 편집기가 준비되면, 그리고 다시 불러올 값이 바뀌면 연다. 고치던 것이 있으면 덮지 않는다.
  // 사람이 친 글자는 1초 확인으로만 알 수 있어 dirtyRef가 늦을 수 있다 — 열기 전에 편집기에 직접 묻는다.
  useEffect(() => {
    if (!editorReady) return
    let alive = true
    void (async () => {
      const ed = editorRef.current
      if (!ed) return
      const base = { openedKey: openedKeyRef.current, reloadKey, dirty: dirtyRef.current }
      let decision = reloadDecision({ ...base, liveDirty: false })
      if (decision === 'load' && base.openedKey !== null) {
        if (savingRef.current) {
          // 저장 중에는 덮지 않는다. 저장이 끝나 열쇠가 맞춰지면 알림이 스스로 사라진다
          setPendingKey(reloadKey)
          return
        }
        const st = await readState(ed)
        if (!alive) return
        const liveDirty = st && typeof st.dirty === 'boolean' ? st.dirty : null
        decision = reloadDecision({ ...base, dirty: dirtyRef.current, liveDirty })
        if (liveDirty) markDirty(true)
      }
      if (!alive) return
      if (decision === 'skip') setPendingKey(null)
      else if (decision === 'hold') setPendingKey(reloadKey)
      else await load()
    })()
    return () => {
      alive = false
    }
  }, [editorReady, reloadKey, load, markDirty])

  const save = useCallback(async (): Promise<boolean> => {
    const ed = editorRef.current
    const opened = openedRef.current
    if (!ed || !opened) return false
    // 이미 저장 중이면 또 올리지 않는다(⌘S 연타·떠나기 창의 [저장] 등)
    if (savingRef.current) return false
    savingRef.current = true
    setPhase('saving')
    setError(null)
    setSavedPartly(false)
    try {
      // 저장을 시작한 판을 적어 둔다 — 서버에 가는 동안에도 편집기는 고칠 수 있다
      const before = await readState(ed)
      const bytes = await ed.exportHwpx()
      const base = opened.source === 'edited' ? opened.sha : ''
      const v = await putEditorFile(eventId, module, bytes, base, opened.fromMdSha ?? (doc.sha256 || null))
      if (v.edited) {
        openedRef.current = { source: 'edited', sha: v.edited.sha256, fromMdSha: v.edited.from_md_sha256 }
        openedKeyRef.current = `e:${v.edited.sha256}`
      }
      const after = await readState(ed)
      if (sameEditorState(before, after)) {
        try {
          await ed.notifySaved()
        } catch {
          /* 알림 실패는 저장과 무관 */
        }
        markDirty(false)
      } else {
        // 저장하는 동안 더 고친 글자는 서버에 가지 않았다 — 고친 것으로 남겨 다시 저장하게 한다
        markDirty(true)
        setSavedPartly(true)
      }
      setSavedAt(new Date().toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' }))
      setPhase('ready')
      onSaved(v)
      return true
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(true)
      setError(errorMessage(e))
      setPhase('ready')
      return false
    } finally {
      savingRef.current = false
    }
  }, [eventId, module, doc.sha256, markDirty, onSaved])

  useEffect(() => {
    if (saveRef) saveRef.current = save
    return () => {
      if (saveRef) saveRef.current = null
    }
  }, [save, saveRef])

  // 사람이 친 글자는 onDocumentChanged로 오지 않는다(바깥 명령만 알린다) — 1초마다 편집기 상태(dirty)를 묻는다
  useEffect(() => {
    if (phase !== 'ready') return
    let alive = true
    const t = window.setInterval(() => {
      const ed = editorRef.current
      if (!ed) return
      ed.getDocumentState()
        .then((st) => {
          if (alive && st && typeof st.dirty === 'boolean' && st.dirty !== dirtyRef.current) markDirty(st.dirty)
        })
        .catch(() => {
          /* 문서를 바꾸는 중이면 다음 번에 */
        })
    }, 1000)
    return () => {
      alive = false
      window.clearInterval(t)
    }
  }, [phase, markDirty])

  // ⌘S / Ctrl+S — 바깥 화면에 초점이 있을 때(편집기 안 단축키는 편집기가 받는다)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's' && (dirtyRef.current || savingRef.current)) {
        // 저장 중에도 브라우저의 '페이지 저장' 창은 막고, 저장은 한 번만 돈다
        e.preventDefault()
        if (!savingRef.current) void save()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [save])

  const status = editorStatusText(phase, dirty, savedAt)

  return (
    <div className="hwp-editor">
      <div className="hwp-editor-bar row-gap wrap">
        <button type="button" disabled={!dirty || phase === 'saving' || conflict} onClick={() => void save()}>
          {phase === 'saving' ? '저장 중…' : '저장'}
        </button>
        <span className={`small ${dirty ? 'warn-text' : 'muted'}`} role="status">
          {status}
        </span>
      </div>
      {conflict && (
        <div className="notice notice-error" role="alert">
          <strong>다른 곳에서 이 문서가 바뀌었습니다.</strong> 내 수정은 아직 저장되지 않았습니다.
          <div className="notice-actions row-gap wrap">
            <button
              type="button"
              className="secondary small-btn"
              onClick={() => {
                if (window.confirm('내 수정을 버리고 지금 저장된 문서를 불러올까요?')) {
                  markDirty(false)
                  void load().then((ok) => {
                    if (ok) onReloaded?.()
                  })
                }
              }}
            >
              다시 불러오기 (내 수정 버림)
            </button>
          </div>
        </div>
      )}
      {pendingKey && !conflict && (
        <div className="notice notice-caution" role="note">
          {pendingReloadNotice(pendingKey)} 지금 수정을 [저장]하거나, 새 문서를 불러오세요.
          <div className="notice-actions row-gap wrap">
            <button
              type="button"
              className="secondary small-btn"
              disabled={phase === 'saving' || phase === 'loading'}
              onClick={() => {
                if (window.confirm('편집기에서 저장하지 않은 수정을 버리고 새 문서를 불러올까요?')) {
                  markDirty(false)
                  void load()
                }
              }}
            >
              새 문서 불러오기 (내 수정 버림)
            </button>
          </div>
        </div>
      )}
      {savedPartly && dirty && (
        <p className="small warn-text" role="status">
          저장하는 동안 더 고친 내용은 아직 저장되지 않았습니다. 한 번 더 [저장]을 누르세요.
        </p>
      )}
      {error && !conflict && (
        <p className="small error-text" role="alert">
          {error}
        </p>
      )}
      <div ref={boxRef} className="hwp-editor-frame" aria-label="한글 문서 편집기" />
    </div>
  )
}
