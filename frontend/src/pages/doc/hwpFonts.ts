// 설정 > 글꼴에서 넣은 글꼴을 한글 편집기 화면에 쓰게 한다(rhwp-studio HOST_FONTS.md).
// 편집기는 같은 출처(/rhwp/) iframe이라 그 창의 window.rhwpStudio.fonts.setProvider를 직접 부를 수 있다.
// 글꼴 바이트는 앱 서버(/api/fonts/{이름}/file)에서만 읽는다 — 파일 경로는 편집기에 넘기지 않는다.
import { fontsApi, type UserFont as UserFontView } from '../../api'
import { facesOf, fontsRevision, type FontFace } from './hwpEditorLogic'

interface StudioFonts {
  setProvider(
    provider: {
      getSnapshot(signal?: AbortSignal): Promise<{ revision: string; faces: FontFace[] }>
      readFace(id: string, revision: string, signal?: AbortSignal): Promise<{ bytes: ArrayBuffer; faceIndex: number }>
      subscribe?(onChange: () => void): () => void
    } | null,
    options?: { layout?: boolean },
  ): Promise<unknown>
}

function studioFonts(iframe: HTMLIFrameElement): StudioFonts | null {
  try {
    const w = iframe.contentWindow as unknown as { rhwpStudio?: { fonts?: StudioFonts } } | null
    return w?.rhwpStudio?.fonts ?? null
  } catch {
    return null // 다른 출처면 접근할 수 없다(그럴 일은 없지만 화면을 막지 않게)
  }
}

/** 편집기가 뜨기를 기다렸다가 글꼴 공급을 붙인다. 넣은 글꼴이 없으면 아무것도 하지 않는다. */
export async function attachHostFonts(iframe: HTMLIFrameElement, timeoutMs = 20000): Promise<boolean> {
  let list: UserFontView[]
  try {
    list = (await fontsApi.list()).fonts
  } catch {
    return false
  }
  if (list.length === 0) return false
  const started = Date.now()
  let fonts = studioFonts(iframe)
  while (!fonts && Date.now() - started < timeoutMs) {
    await new Promise((r) => setTimeout(r, 300))
    fonts = studioFonts(iframe)
  }
  if (!fonts) return false
  const revision = fontsRevision(list)
  const faces = facesOf(list)
  try {
    await fonts.setProvider({
      async getSnapshot() {
        return { revision, faces }
      },
      async readFace(id, rev, signal) {
        if (rev !== revision) throw new Error('글꼴 목록이 바뀌었습니다')
        const res = await fetch(`/api/fonts/${encodeURIComponent(id)}/file`, { credentials: 'same-origin', signal })
        if (!res.ok) throw new Error('글꼴을 읽지 못했습니다')
        return { bytes: await res.arrayBuffer(), faceIndex: 0 }
      },
    })
    return true
  } catch {
    return false
  }
}
