// 처음 실행·설정 화면의 순수 계산(행사 루트 경로 검사·제안, 오류 자리, 공급자 확인 문구).
// node 시험(frontend/tests/setup.test.mjs)이 바로 읽으므로 다른 모듈을 import하지 않는다.

/** 전체 경로처럼 보이는가 — 맥·리눅스 '/…', 홈 '~…', 윈도우 'C:\…'·'\\서버\…'. 서버가 최종 판정한다. */
export function looksAbsolute(raw: string): boolean {
  const p = raw.trim()
  return p.startsWith('/') || p.startsWith('~') || /^[A-Za-z]:[\\/]/.test(p) || p.startsWith('\\\\')
}

// '문서/행사도우미'처럼 문서 폴더를 이름으로 적은 경우 그 앞부분을 떼고 문서 폴더 아래로 본다
const DOC_PREFIX = /^(?:\.[\\/])?(?:문서|내 문서|documents)(?:[\\/]+|$)/i

/** 상대 경로를 문서 폴더 아래 전체 경로로 바꾼 제안. 비었거나 이미 전체 경로면 null. */
export function suggestUnderDocuments(raw: string, documentsDir: string, sep: string): string | null {
  const p = raw.trim()
  if (!p || looksAbsolute(p) || !documentsDir) return null
  const rest = p
    .replace(DOC_PREFIX, '')
    .replace(/^\.[\\/]/, '')
    .split(/[\\/]+/)
    .filter(Boolean)
    .join(sep)
  const base = documentsDir.replace(/[\\/]+$/, '')
  return rest ? `${base}${sep}${rest}` : base
}

/** 행사 루트 칸 아래에 바로 보일 오류인가(없는 폴더·전체 경로 아님·파일 자리 등). */
export function isRootError(code: string | undefined, message: string): boolean {
  return code === 'folder_missing' || message.includes('행사 폴더') || message.includes('행사 루트')
}

/** 공급자 삭제 확인 문구 — 마지막 공급자·전역 기본이면 결과를 분명히 쓴다. */
export function removeProviderConfirm(name: string, total: number, isDefault: boolean): string {
  const head = `'${name}' 공급자를 지울까요? 설정을 저장하면 저장된 키도 함께 지워집니다.`
  if (total <= 1)
    return `${head}\n\n남는 AI 공급자가 없어 계획서·공문 초안 등 AI 기능을 쓸 수 없게 됩니다. 다시 쓰려면 [클로드 다시 추가]를 누르세요.`
  if (isDefault) return `${head}\n\n이 공급자는 전역 기본입니다. 지우면 전역 기본이 비므로, 남은 공급자 중 하나를 [전역 기본으로] 고르세요.`
  return head
}

/** 공급자 표시 이름과 종류 이름이 겹치면 한 번만 쓴다('클로드 — 클로드 (기본 · 구독 CLI)' → '클로드 (기본 · 구독 CLI)'). */
export function providerOptionLabel(name: string, id: string, kindLabel: string): string {
  const n = (name || '').trim()
  if (!n) return `${id} — ${kindLabel}`
  return kindLabel.startsWith(n) ? kindLabel : `${n} — ${kindLabel}`
}

/** API 키 공급자의 처음 실행 필수 칸 검사. 문제가 없으면 null. */
export function apiProviderProblem(kind: string, model: string | null | undefined, hasKey: boolean): string | null {
  if (!kind.startsWith('api_')) return null
  if (!(model ?? '').trim()) return 'API 키 공급자는 모델 이름이 필요합니다. 모델 칸을 채우세요.'
  if (!hasKey) return 'API 키 공급자는 키가 필요합니다. API 키 칸을 채우세요.'
  return null
}
