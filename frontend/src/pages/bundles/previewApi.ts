// 양식 묶음 미리보기 API(backend/app/bundles/api.py 미리보기 칸). 앞 요청을 끊을 수 있게(AbortSignal) 따로 둔다.
import { ApiError, SESSION_EXPIRED_MESSAGE, type BundleOptions, type OfficialHead } from '../../api'
import type { PreviewKind, PreviewResult } from './previewLogic'

const enc = encodeURIComponent

async function call<T>(method: string, path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData
  let res: Response
  try {
    res = await fetch(path, {
      method,
      credentials: 'same-origin',
      signal,
      headers: {
        Accept: 'application/json',
        ...(body !== undefined && !isForm ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new ApiError('앱 서버에 연결하지 못했습니다. 실행 창이 켜져 있는지 확인하세요.', 0, 'network')
  }
  let data: unknown = null
  try {
    const text = await res.text()
    data = text ? JSON.parse(text) : null
  } catch {
    data = null
  }
  if (!res.ok) {
    const b = data && typeof data === 'object' ? (data as { error?: unknown; code?: unknown; reason?: unknown }) : null
    if (res.status === 403 && (b?.reason === 'session' || typeof b?.error !== 'string'))
      throw new ApiError(SESSION_EXPIRED_MESSAGE, 403, 'session_expired')
    const msg = typeof b?.error === 'string' ? b.error : '미리보기를 그리지 못했습니다.'
    throw new ApiError(msg, res.status, typeof b?.code === 'string' ? b.code : 'error')
  }
  return data as T
}

export function getPreviewKinds(): Promise<PreviewKind[]> {
  return call<PreviewKind[]>('GET', '/api/bundles/preview-kinds', undefined)
}

export interface PreviewBody {
  module_id: string
  options?: BundleOptions | null
  official?: OfficialHead | null
  use_template?: boolean
}

/** 저장 전 값으로 그리기(저장하지 않음). options·official을 빼면 저장된 값. */
export function postPreview(bundleId: string, body: PreviewBody, signal?: AbortSignal): Promise<PreviewResult> {
  const clean: Record<string, unknown> = { module_id: body.module_id }
  if (body.options) clean.options = body.options
  if (body.official) clean.official = body.official
  if (body.use_template === false) clean.use_template = false
  return call<PreviewResult>('POST', `/api/bundles/${enc(bundleId)}/preview`, clean, signal)
}

/** 올린 견본으로 바로 그리기(정제만 하고 저장하지 않음). */
export function postPreviewUpload(
  bundleId: string,
  file: File,
  body: PreviewBody,
  signal?: AbortSignal,
): Promise<PreviewResult> {
  const fd = new FormData()
  fd.append('file', file, file.name)
  fd.append('module_id', body.module_id)
  if (body.options) fd.append('options', JSON.stringify(body.options))
  if (body.official) fd.append('official', JSON.stringify(body.official))
  return call<PreviewResult>('POST', `/api/bundles/${enc(bundleId)}/preview/upload`, fd, signal)
}
