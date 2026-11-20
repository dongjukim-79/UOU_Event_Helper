// 결과보고 화면 도우미. 타입·호출은 api.ts '7단계: 결과보고'(report/api.py·contracts.py)에 있고 여기서는 이름만 이어 준다.
// 이 파일에 남은 것: 서버 inputs(Record) → 화면 모양 정규화, 사진 EXIF 촬영일 읽기·브라우저 재인코딩.
import {
  api,
  EMPTY_REPORT_INPUTS,
  REPORT_PARTS,
  REPORT_PHOTO_LONG_SIDE,
  REPORT_PHOTO_SLOTS,
  REPORT_PROFILE_PARTS,
  REPORT_PROFILES,
  reportPhotoUrl,
  reportSnapshotCsvUrl,
  type ReportChange,
  type ReportInputs,
  type ReportPart,
  type ReportPhoto,
  type ReportPhotoSlot,
  type ReportProfile,
} from '../../api'

export type {
  ReportChange,
  ReportFacts,
  ReportFactsView,
  ReportInputs,
  ReportPart,
  ReportPhoto,
  ReportPhotoSlot,
  ReportPhotosView,
  ReportProfile,
  ReportSnapshot,
  ReportSnapshotView,
  ReportTarget,
} from '../../api'

export const PROFILES = REPORT_PROFILES
export const PHOTO_SLOTS = REPORT_PHOTO_SLOTS
export const PROFILE_PARTS = REPORT_PROFILE_PARTS

const str = (v: unknown, d = ''): string => (typeof v === 'string' ? v : d)
const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const arr = (v: unknown): Record<string, unknown>[] =>
  Array.isArray(v) ? v.filter((x): x is Record<string, unknown> => !!x && typeof x === 'object') : []

/** 서버 inputs(Record) → 화면 모양. 빠진 키는 서버 기본값(EMPTY_REPORT_INPUTS)과 같게. */
export function normalizeReportInputs(raw: Record<string, unknown> | null | undefined): ReportInputs {
  const o = raw ?? {}
  const profile = REPORT_PROFILES.includes(o.profile as ReportProfile) ? (o.profile as ReportProfile) : '기본'
  return {
    ...EMPTY_REPORT_INPUTS,
    profile,
    parts: Array.isArray(o.parts) ? (o.parts.filter((p) => REPORT_PARTS.includes(p as ReportPart)) as ReportPart[]) : null,
    attendance_override: numOrNull(o.attendance_override),
    attendance_note: str(o.attendance_note),
    population: numOrNull(o.population),
    targets: arr(o.targets).map((t) => ({ label: str(t.label), target: str(t.target), actual: typeof t.actual === 'string' ? t.actual : null })),
    results: arr(o.results).map((r) => ({ text: str(r.text) })),
    changes: arr(o.changes).map((c) => ({ field: str(c.field, 'date') as ReportChange['field'], before: str(c.before), reason: str(c.reason) })),
    qna: Array.isArray(o.qna) ? o.qna.filter((q): q is string => typeof q === 'string') : [],
    sign_block: o.sign_block && typeof o.sign_block === 'object' ? (o.sign_block as Record<string, string>) : {},
    previous_event_id: typeof o.previous_event_id === 'string' ? o.previous_event_id : null,
    org_count: numOrNull(o.org_count),
    press_count: numOrNull(o.press_count),
    roster_attachment: typeof o.roster_attachment === 'boolean' ? o.roster_attachment : null,
    retro_use_memo: o.retro_use_memo === true,
    retro_skip: o.retro_skip === true,
    photos: arr(o.photos) as unknown as ReportPhoto[],
  }
}

/** 옛 이름 유지(ReportPage). 새 화면은 api.ts의 api.getReportFacts 등을 바로 쓴다. */
export const reportApi = {
  facts: (id: string) => api.getReportFacts(id),
  retroFinalize: (id: string) => api.reportRetroFinalize(id),
  photos: (id: string) => api.getReportPhotos(id),
  uploadPhoto: (id: string, blob: Blob, meta: { slot: string; identifiable: boolean; taken_on: string | null }) =>
    api.uploadReportPhoto(id, blob, { ...meta, slot: meta.slot as ReportPhotoSlot }),
  photoFromReceipt: (id: string, receiptId: string, slot: string) =>
    api.reportPhotoFromReceipt(id, { receipt_id: receiptId, slot: slot as ReportPhotoSlot }),
  deletePhoto: (id: string, pid: string) => api.deleteReportPhoto(id, pid),
  photoUrl: reportPhotoUrl,
  finalize: (id: string) => api.finalizeReport(id),
  snapshot: (id: string) => api.getReportSnapshot(id),
  snapshotCsvUrl: reportSnapshotCsvUrl,
}

/** JPEG EXIF의 촬영 일시(DateTimeOriginal 꼴 'YYYY:MM:DD hh:mm:ss')만 읽는다. 위치 등 나머지는 읽지 않는다. */
export async function exifDate(file: Blob): Promise<string | null> {
  const head = new Uint8Array(await file.slice(0, 128 * 1024).arrayBuffer())
  if (head[0] !== 0xff || head[1] !== 0xd8) return null
  let text = ''
  for (let i = 0; i < head.length; i++) text += head[i] >= 0x20 && head[i] < 0x7f ? String.fromCharCode(head[i]) : ' '
  const m = /(\d{4}):(\d{2}):(\d{2}) \d{2}:\d{2}:\d{2}/.exec(text)
  if (!m) return null
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])]
  if (y < 2000 || mo < 1 || mo > 12 || d < 1 || d > 31) return null
  return `${m[1]}-${m[2]}-${m[3]}`
}

/** 브라우저가 긴 변 2,000px JPEG로 다시 그린 사본(메타 없음) + 재인코딩 전 EXIF 촬영일 후보. */
export async function reencodeForUpload(file: File, maxSide = REPORT_PHOTO_LONG_SIDE): Promise<{ blob: Blob; takenOn: string | null }> {
  const takenOn = await exifDate(file)
  if (typeof createImageBitmap === 'undefined') return { blob: file, takenOn }
  let bmp: ImageBitmap
  try {
    bmp = await createImageBitmap(file)
  } catch {
    return { blob: file, takenOn } // HEIC 등 브라우저가 못 그리는 형식은 서버가 처리(맥 sips)하거나 거부한다
  }
  const scale = Math.min(1, maxSide / Math.max(bmp.width, bmp.height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(bmp.width * scale)
  canvas.height = Math.round(bmp.height * scale)
  canvas.getContext('2d')?.drawImage(bmp, 0, 0, canvas.width, canvas.height)
  const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, 'image/jpeg', 0.88))
  return { blob: blob ?? file, takenOn }
}
