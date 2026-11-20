// 4단계 화면 갈래 B(현수막·배너·안내 표시판·진행 슬라이드)끼리 함께 쓰는 작은 도우미.
// 공용 부품(common.tsx)은 포스터 갈래와 함께 쓰므로 고치지 않고, B 화면만 쓰는 것을 여기에 둔다.
import { useEffect, useState, type DragEvent } from 'react'
import { ApiError, errorMessage, isJobBusy, type NameCandidate } from '../../api'
import './stage4B.css'

/** 목록에서 i번째를 to 자리로 옮긴 새 배열(끌어서 순서·위/아래 단추). */
export function moveTo<T>(list: T[], from: number, to: number): T[] {
  if (from === to || from < 0 || from >= list.length) return list
  const next = list.slice()
  const [x] = next.splice(from, 1)
  next.splice(Math.max(0, Math.min(to, next.length)), 0, x)
  return next
}

/** 작업 시작(202) 실패를 화면 문구로. 같은 모듈 작업이 이미 돌면 그 뜻을 풀어 쓴다. */
export function startErrorText(e: unknown): string {
  if (isJobBusy(e)) return '이 화면의 다른 작업이 아직 돌고 있습니다. 끝난 뒤 다시 누르세요.'
  return errorMessage(e)
}

/** 422 mask_check(외부 AI로 보내기 전 이름 후보 확인)의 후보 목록. 아니면 null. */
export function maskCandidates(e: unknown): NameCandidate[] | null {
  if (!(e instanceof ApiError) || e.status !== 422 || e.code !== 'mask_check') return null
  return Array.isArray(e.detail) ? (e.detail as NameCandidate[]) : []
}

/**
 * 서버 값으로 초기화되는 편집 사본. 저장하지 않은 고침이 있으면(dirty) 서버 값이 바뀌어도 덮지 않는다.
 * key가 바뀌면(서버 응답이 새로 옴) dirty가 아닐 때만 다시 채운다.
 */
export function useDraft<T>(server: T | null | undefined, key: unknown) {
  const [draft, setDraftState] = useState<T | null>(server ?? null)
  const [dirty, setDirty] = useState(false)
  useEffect(() => {
    if (!dirty && server != null) setDraftState(server)
    // server는 key와 함께 바뀐다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  const setDraft = (v: T) => {
    setDraftState(v)
    setDirty(true)
  }
  /** 저장이 끝났거나 고침을 버린다 — 서버 값으로 되돌린다. */
  const reset = (v: T | null | undefined = server) => {
    setDraftState(v ?? null)
    setDirty(false)
  }
  return { draft, setDraft, dirty, reset }
}

/** 정수 입력 → 범위 안 정수(비거나 숫자가 아니면 fallback). */
export function intIn(raw: string, fallback: number, min: number, max: number): number {
  const n = Math.round(Number(raw))
  if (!raw.trim() || !Number.isFinite(n)) return fallback
  return Math.max(min, Math.min(max, n))
}

/** 브라우저 끌기(드래그)로 순서 바꾸기 — 행에 붙일 속성을 돌려준다. 키보드는 위/아래 단추로 한다. */
export function useDragOrder(onMove: (from: number, to: number) => void, enabled = true) {
  const [from, setFrom] = useState<number | null>(null)
  const [over, setOver] = useState<number | null>(null)
  const rowProps = (i: number) =>
    enabled
      ? {
          draggable: true,
          onDragStart: (e: DragEvent) => {
            setFrom(i)
            e.dataTransfer.effectAllowed = 'move'
            e.dataTransfer.setData('text/plain', String(i))
          },
          onDragOver: (e: DragEvent) => {
            if (from === null) return
            e.preventDefault()
            if (over !== i) setOver(i)
          },
          onDrop: (e: DragEvent) => {
            e.preventDefault()
            if (from !== null && from !== i) onMove(from, i)
            setFrom(null)
            setOver(null)
          },
          onDragEnd: () => {
            setFrom(null)
            setOver(null)
          },
        }
      : {}
  const rowClass = (i: number) => (from === i ? ' dragging' : over === i && from !== null && from !== i ? ' drop-target' : '')
  return { rowProps, rowClass }
}
