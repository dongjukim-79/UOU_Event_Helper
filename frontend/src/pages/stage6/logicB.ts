// 6단계 영수증 화면의 순수 도우미. React를 쓰지 않아 node로 돌려 백엔드 규칙과 맞춰 본다
// (backend/tests/test_stage6_screens_b.py). 영수증 값은 화면 상태에만 둔다 — 여기서 저장하지 않는다.
import type {
  EvidenceKind,
  FieldState,
  ReceiptExtract,
  ReceiptLine,
  ReceiptRecord,
  ReceiptStatus,
} from '../../api'
import { EVIDENCE_KINDS, RECEIPT_DOC_TYPES } from '../../api'

// ---- 종류 묶음(receipts.RECEIPT_KINDS·UPLOAD_KINDS) ---------------------------------------------------

/** 모델이 읽는 영수증류 9종(지급용 영수증 빼고). 이 종류만 [인식]·[확정]에 칸이 있다. */
export const RECOG_KINDS: ReadonlyArray<EvidenceKind> = RECEIPT_DOC_TYPES.filter((k) => k !== 'payment_receipt')
/** 올릴 때 고를 수 있는 종류(지급용 영수증은 올리기부터 받지 않는다, S11). */
export const UPLOAD_KINDS: ReadonlyArray<EvidenceKind> = EVIDENCE_KINDS.filter((k) => k !== 'payment_receipt')
/** 영수증 합에 드는 결제 증빙(거래명세서·견적서·사진은 같은 거래를 두 번 세지 않게 뺀다). */
export const PAYMENT_KINDS: ReadonlyArray<EvidenceKind> = [
  'card_slip', 'tax_invoice_e', 'tax_invoice_paper', 'invoice', 'cash_receipt', 'simple_receipt', 'delivery_app', 'other_receipt',
]

export function isRecogKind(kind: string): boolean {
  return (RECOG_KINDS as ReadonlyArray<string>).includes(kind)
}
export function isPaymentKind(kind: string): boolean {
  return (PAYMENT_KINDS as ReadonlyArray<string>).includes(kind)
}

// ---- 칸(ReceiptExtract) -----------------------------------------------------------------------

/** ReceiptExtract 칸 순서(contracts.ReceiptExtract.model_fields와 같다). */
export const EXTRACT_FIELDS = [
  'doc_type', 'merchant', 'supplier_biz_no', 'buyer_biz_no', 'issued_date', 'issued_time', 'approval_no',
  'supply', 'vat', 'service_fee', 'total', 'card_last4', 'cash_receipt_purpose', 'receipt_or_claim', 'lines', 'receiver_signed',
] as const satisfies ReadonlyArray<keyof ReceiptExtract>
export type ExtractField = (typeof EXTRACT_FIELDS)[number]

/** 확인 화면 칸 순서 — 금액·날짜를 맨 위에(3-2-3: 체크섬·범위로 못 잡는 오답이 남는 칸). */
export const REVIEW_TOP: ReadonlyArray<ExtractField> = ['total', 'issued_date', 'issued_time', 'supply', 'vat', 'service_fee']
export const REVIEW_REST: ReadonlyArray<ExtractField> = [
  'doc_type', 'merchant', 'supplier_biz_no', 'buyer_biz_no', 'approval_no', 'card_last4', 'cash_receipt_purpose', 'receipt_or_claim', 'receiver_signed',
]
/** 법인카드 전표의 가벼운 확인 칸(금액·일시·가맹점만 확인하면 확정, 3-2-4). */
export const LIGHT_FIELDS: ReadonlyArray<ExtractField> = ['total', 'issued_date', 'issued_time', 'merchant']

export const FIELD_LABELS: Record<ExtractField, string> = {
  doc_type: '증빙 종류',
  merchant: '상호(가맹점)',
  supplier_biz_no: '공급자 사업자번호',
  buyer_biz_no: '공급받는자 사업자번호',
  issued_date: '거래일',
  issued_time: '거래 시각',
  approval_no: '승인번호',
  supply: '공급가액',
  vat: '부가세',
  service_fee: '봉사료',
  total: '합계',
  card_last4: '카드 끝 4자리',
  cash_receipt_purpose: '현금영수증 용도',
  receipt_or_claim: '영수/청구',
  lines: '품목 줄',
  receiver_signed: '인수자 서명',
}

export const MONEY_FIELDS: ReadonlyArray<ExtractField> = ['supply', 'vat', 'service_fee', 'total']

export function emptyExtract(): ReceiptExtract {
  return {
    doc_type: null, merchant: null, supplier_biz_no: null, buyer_biz_no: null, issued_date: null, issued_time: null,
    approval_no: null, supply: null, vat: null, service_fee: null, total: null, card_last4: null,
    cash_receipt_purpose: null, receipt_or_claim: null, lines: [], receiver_signed: null,
  }
}

/** ai_rejected 칸을 비운 값(receipts.blank_rejected). 인식 원값은 extracted에 그대로 남는다. */
export function blankRejected(x: ReceiptExtract, fieldState: Record<string, FieldState>): ReceiptExtract {
  const out: ReceiptExtract = { ...x, lines: x.lines.map((l) => ({ ...l })) }
  for (const [name, st] of Object.entries(fieldState)) {
    if (st !== 'ai_rejected' || !(EXTRACT_FIELDS as ReadonlyArray<string>).includes(name)) continue
    if (name === 'lines') out.lines = []
    else (out as unknown as Record<string, unknown>)[name] = null
  }
  return out
}

/** 확인 화면의 시작 값(receipts._base_values): 사람 확정 값 → 인식 값(비운 칸은 비운 채로) → 빈 값. */
export function baseValues(rec: Pick<ReceiptRecord, 'confirmed' | 'extracted' | 'field_state'>): ReceiptExtract {
  if (rec.confirmed) return { ...rec.confirmed, lines: rec.confirmed.lines.map((l) => ({ ...l })) }
  if (rec.extracted) return blankRejected(rec.extracted, rec.field_state)
  return emptyExtract()
}

function isEmptyValue(v: unknown): boolean {
  return v === null || v === undefined || v === '' || (Array.isArray(v) && v.length === 0)
}

/**
 * 칸 표시: 'ai'(모델이 읽음) · 'ai_rejected'(비움 — 사람이 원본을 보고 넣어야 함) · 'user'(사람) · null(값 없음·표시 없음).
 * 사람이 이 화면에서 고친 칸은 'user'로 바로 보인다.
 */
export function fieldMark(rec: Pick<ReceiptRecord, 'field_state'>, name: ExtractField, edited: boolean): FieldState | null {
  if (edited) return 'user'
  return rec.field_state[name] ?? null
}

/** 강조할 칸: 비운 칸(ai_rejected인데 아직 빈 칸) + 필수 칸(합계·거래일)이 빈 칸. */
export function emphasizedFields(rec: Pick<ReceiptRecord, 'field_state'>, values: ReceiptExtract): ExtractField[] {
  const out: ExtractField[] = []
  for (const name of EXTRACT_FIELDS) {
    const empty = isEmptyValue(values[name])
    if (!empty) continue
    if (rec.field_state[name] === 'ai_rejected' || name === 'total' || name === 'issued_date') out.push(name)
  }
  return out
}

/** 확정 전에 다시 넣어야 하는 칸 — 검사에 걸려 비웠고(ai_rejected) 아직 비어 있으며 '원본에 없음'도 아닌 칸
 *  (receipts.missing_rejected와 같은 판정). */
export function missingRejected(
  rec: Pick<ReceiptRecord, 'field_state'>,
  values: ReceiptExtract,
  blankOk: ReadonlySet<ExtractField>,
): ExtractField[] {
  return EXTRACT_FIELDS.filter(
    (n) => n !== 'doc_type' && rec.field_state[n] === 'ai_rejected' && isEmptyValue(values[n]) && !blankOk.has(n),
  )
}

function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

/** [확정]에 보낼 칸 — 시작 값과 다른 칸만(보내지 않은 칸은 서버의 지금 값, 가벼운 확인). */
export function confirmPatch(base: ReceiptExtract, form: ReceiptExtract): Partial<ReceiptExtract> {
  const out: Record<string, unknown> = {}
  for (const name of EXTRACT_FIELDS) {
    if (!sameValue(base[name], form[name])) out[name] = form[name]
  }
  return out as Partial<ReceiptExtract>
}

/** 고친 칸 이름(화면 표시용). */
export function editedFields(base: ReceiptExtract, form: ReceiptExtract): Set<ExtractField> {
  return new Set(EXTRACT_FIELDS.filter((n) => !sameValue(base[n], form[n])))
}

// ---- 입력 다듬기 --------------------------------------------------------------------------------

/** ASCII 숫자만(contracts.digits_only — 전각 숫자는 NFKC로 먼저 바꾼다). */
export function digitsOnly(value: string | null | undefined): string {
  return Array.from((value ?? '').normalize('NFKC'))
    .filter((ch) => ch >= '0' && ch <= '9')
    .join('')
}

/** 금액 칸 '1,234원' → 1234. 숫자가 없으면 null. */
export function parseWon(text: string): number | null {
  const d = digitsOnly(text)
  if (!d) return null
  const n = Number(d)
  return Number.isSafeInteger(n) ? n : null
}

/** 카드는 끝 4자리만(S10) — 어떤 값을 넣어도 숫자 끝 4자리만 남긴다. */
export function last4(text: string | null | undefined): string {
  return digitsOnly(text).slice(-4)
}

/** 화면 표시 '**** 1234'. 없으면 '—'. */
export function maskedCard(v: string | null | undefined): string {
  const d = last4(v)
  return d ? `**** ${d}` : '—'
}

/** 빈 글은 null로. */
export function textOrNull(text: string): string | null {
  const t = text.trim()
  return t ? t : null
}

export function emptyLine(): ReceiptLine {
  return { item: '', spec: '', qty: null, unit_price: null, amount: null }
}

// ---- 올리기 -------------------------------------------------------------------------------------

/** 올릴 파일 검사(서버와 같은 한도 — 확장자·한 파일 20MB). 문제 없으면 null. */
export function uploadProblem(name: string, size: number, limit: number, accept: string): string | null {
  const ext = (/\.[^.]+$/.exec(name)?.[0] ?? '').toLowerCase()
  const allowed = accept.split(',').map((s) => s.trim().toLowerCase())
  if (!allowed.includes(ext)) return `올릴 수 없는 형식입니다(${accept.replace(/\./g, '').toUpperCase()}만).`
  if (size > limit) return `한 파일은 ${Math.round(limit / 1024 / 1024)}MB까지입니다.`
  if (size === 0) return '빈 파일입니다.'
  return null
}

/** n개씩 나누기(한 번에 RECEIPT_MAX_FILES장까지). */
export function chunk<T>(items: T[], n: number): T[][] {
  const out: T[][] = []
  for (let i = 0; i < items.length; i += Math.max(1, n)) out.push(items.slice(i, i + Math.max(1, n)))
  return out
}

/** 사람이 읽는 크기 '1.2MB'. */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n}B`
  if (n < 1024 * 1024) return `${Math.round(n / 1024)}KB`
  return `${(n / 1024 / 1024).toFixed(1)}MB`
}

// ---- 인식 ---------------------------------------------------------------------------------------

/** [인식]을 걸 수 있는 기록: 영수증류·아직 확정·제외 전(서버 run_recognition이 건너뛰는 것을 뺀다). */
export function recognizable(rec: Pick<ReceiptRecord, 'kind' | 'status'>): boolean {
  return isRecogKind(rec.kind) && (rec.status === 'uploaded' || rec.status === 'recognized')
}

/** 기본으로 고르는 기록: 아직 한 번도 읽지 않은 것(method none). */
export function recognizeDefault(rec: Pick<ReceiptRecord, 'kind' | 'status' | 'method'>): boolean {
  return recognizable(rec) && rec.status === 'uploaded' && rec.method === 'none'
}

export interface RecogOutcome {
  done: string[] // 읽음(검사 통과)
  rejected: string[] // 읽었지만 오류 — 칸을 비움
  manual: string[] // 사람 입력(스캔 PDF·읽지 못함)
  removed: string[] // 지급용 영수증 — 지움
  unchanged: string[]
}

/**
 * 인식 작업 뒤 결과 나누기. 작업 결과 경로가 없어(7-3 구현 차이) 화면이 기록을 다시 읽어 전후를 비교한다
 * (receipts.RecogSummary와 같은 무리).
 */
export function recogOutcome(ids: string[], before: ReceiptRecord[], after: ReceiptRecord[]): RecogOutcome {
  const pre = new Map(before.map((r) => [r.id, r]))
  const post = new Map(after.map((r) => [r.id, r]))
  const out: RecogOutcome = { done: [], rejected: [], manual: [], removed: [], unchanged: [] }
  for (const id of ids) {
    const a = post.get(id)
    const b = pre.get(id)
    if (!a) {
      out.removed.push(id)
      continue
    }
    const changed = !b || JSON.stringify(b.extracted) !== JSON.stringify(a.extracted) || b.method !== a.method || b.status !== a.status
    if (!changed) out.unchanged.push(id)
    else if (a.status === 'recognized' && a.extracted) {
      if (Object.values(a.field_state).includes('ai_rejected')) out.rejected.push(id)
      else out.done.push(id)
    } else if (a.method === 'manual') out.manual.push(id)
    else out.unchanged.push(id)
  }
  return out
}

// ---- 목록·합계 ------------------------------------------------------------------------------------

/** 검사·대조에 쓰는 값(receipts.effective): 확정 값 → 인식 값(비운 칸은 비운 채로). */
export function effectiveValues(rec: Pick<ReceiptRecord, 'confirmed' | 'extracted' | 'field_state'>): ReceiptExtract | null {
  if (rec.confirmed) return rec.confirmed
  if (rec.extracted) return blankRejected(rec.extracted, rec.field_state)
  return null
}

export const LIST_FILTERS = ['all', 'todo', 'confirmed', 'excluded'] as const
export type ListFilter = (typeof LIST_FILTERS)[number]
export const LIST_FILTER_LABELS: Record<ListFilter, string> = {
  all: '전체',
  todo: '확인할 것',
  confirmed: '확정',
  excluded: '제외',
}

export function filterReceipts(records: ReceiptRecord[], f: ListFilter): ReceiptRecord[] {
  switch (f) {
    case 'all':
      return records
    case 'todo':
      return records.filter((r) => r.status === 'uploaded' || r.status === 'recognized')
    case 'confirmed':
      return records.filter((r) => r.status === 'confirmed')
    case 'excluded':
      return records.filter((r) => r.status === 'excluded')
  }
}

const STATUS_ORDER: Record<ReceiptStatus, number> = { recognized: 0, uploaded: 1, confirmed: 2, excluded: 3 }

/** 확인 차례: 인식함 → 올림 → 확정 → 제외, 같은 무리는 올린 순. */
export function reviewOrder(records: ReceiptRecord[]): ReceiptRecord[] {
  return records
    .map((r, i) => ({ r, i }))
    .sort((a, b) => STATUS_ORDER[a.r.status] - STATUS_ORDER[b.r.status] || a.i - b.i)
    .map((x) => x.r)
}

export interface ReceiptSummary {
  total: number
  byStatus: Partial<Record<ReceiptStatus, number>>
  confirmedPayTotal: number // 확정 결제 증빙 합계(집행액 — 결과보고·회고가 쓰는 셈)
}

export function receiptSummary(records: ReceiptRecord[]): ReceiptSummary {
  const byStatus: Partial<Record<ReceiptStatus, number>> = {}
  let confirmedPayTotal = 0
  for (const r of records) {
    byStatus[r.status] = (byStatus[r.status] ?? 0) + 1
    if (isPaymentKind(r.kind) && r.confirmed) confirmedPayTotal += r.confirmed.total ?? 0
  }
  return { total: records.length, byStatus, confirmedPayTotal }
}

