// 영수증 올리기 도우미(stage6-design 3-2-1). 사진 원본은 브라우저가 인식용 파생본(긴 변 1,600px JPEG)을 만들어
// 원본과 짝으로 올린다(recog_<n>). 파생본은 메모리에서만 만들고 저장하지 않는다.
// PDF는 파생본이 없다(서버가 글을 뽑거나 사람 입력). 브라우저가 못 여는 HEIC(크롬·엣지)는 null — 맥 서버가 sips로 바꾼다.
import { RECEIPT_RECOG_LONG_SIDE } from '../../api'

const IMAGE_EXT = /\.(jpe?g|png|webp|heic)$/i

/** 이 파일이 사진(인식용 파생본을 만들 대상)인가. */
export function isPhotoFile(file: File): boolean {
  return file.type.startsWith('image/') || IMAGE_EXT.test(file.name)
}

/** 긴 변이 longSide를 넘으면 줄인 크기. 넘지 않으면 그대로. */
export function fitLongSide(w: number, h: number, longSide = RECEIPT_RECOG_LONG_SIDE): { w: number; h: number } {
  const long = Math.max(w, h)
  if (long <= longSide || long === 0) return { w, h }
  const k = longSide / long
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) }
}

/**
 * 인식용 파생본 JPEG(긴 변 ≤ 1,600px, 품질 0.9). 사진이 아니거나 브라우저가 읽지 못하면 null.
 * EXIF 방향은 createImageBitmap(imageOrientation 'from-image')이 반영한다.
 */
export async function makeRecogDerivative(file: File): Promise<Blob | null> {
  if (!isPhotoFile(file) || typeof createImageBitmap === 'undefined') return null
  let bmp: ImageBitmap
  try {
    bmp = await createImageBitmap(file, { imageOrientation: 'from-image' })
  } catch {
    return null
  }
  try {
    const { w, h } = fitLongSide(bmp.width, bmp.height)
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) return null
    ctx.fillStyle = '#fff' // 투명 PNG도 흰 바탕으로
    ctx.fillRect(0, 0, w, h)
    ctx.drawImage(bmp, 0, 0, w, h)
    return await new Promise<Blob | null>((resolve) => canvas.toBlob((b) => resolve(b), 'image/jpeg', 0.9))
  } finally {
    bmp.close()
  }
}
