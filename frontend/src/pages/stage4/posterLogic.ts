// 포스터 화면(화면 갈래 A)의 순수 도우미 — React 없이 돌아가서 backend/tests/test_stage4_poster_screen.py가
// esbuild + node로 묶어 백엔드 규칙(PromoInputs·apply_roles·_check_override·FactLeak·ISSUE_RULES)과 대조한다.
// AI가 쓴 HTML은 여기서 글자로만 다룬다(문서로 띄우지 않음, 질문 33): 판형별 문구 덮어쓰기의 기본 글자를 뽑을 때
// 태그를 잘라 읽기만 한다.
import type { PromoExport, PromoFormatResult, PromoInputs, PromoIssue, PromoRole, PromoVariant } from '../../api'

/** 대표 판형(contracts BASE_FORMAT). 대표 시안 미리보기·시안 썸네일은 이 판형이다. */
export const BASE_FORMAT = 'a4_p'

// ---- 입력 -------------------------------------------------------------------------------

/** 기본 콘셉트(values.DEFAULT_CONCEPTS). 콘셉트를 비우면 이 순서로 시안을 만든다. 칩을 누르면 지시 칸에 채운다. */
export const DEFAULT_CONCEPTS: ReadonlyArray<readonly [string, string]> = [
  ['단색 면 강조', '테마 바탕색을 넓은 면으로 쓰고, 제목을 크고 굵게 둔다. 장식은 단순한 도형 한두 개.'],
  ['타이포 중심', '글자 크기 대비로 위계를 만든다. 큰 제목과 넉넉한 여백, 장식은 가는 선 정도만.'],
  ['띠 구성', '판을 가로 띠 몇 개로 나눠 제목·사실·식순·신청을 차례로 쌓는다. 띠 사이 간격을 고르게.'],
]

/** 시안 N개가 쓸 콘셉트 이름(values.concepts_for와 같은 순서). */
export function conceptNames(concept: string, n: number): string[] {
  const out: string[] = []
  if (concept.trim()) out.push('사용자 지시')
  while (out.length < n) for (const [name] of DEFAULT_CONCEPTS) out.push(name)
  return out.slice(0, n)
}

/** 화면 초안 → PUT …/poster/inputs 본문. 빈 QR 주소는 null, 시안 수는 1~4로 묶는다. */
export function inputsPayload(d: PromoInputs): PromoInputs {
  const qr = (d.qr_url ?? '').trim()
  return {
    ...d,
    brief: d.brief.trim(),
    brief_confirmed: d.brief_confirmed && d.brief.trim().length > 0,
    headline: d.headline.trim(),
    subtitle: d.subtitle.trim(),
    apply_text: d.apply_text.trim(),
    contact: d.contact.trim(),
    qr_url: qr ? qr : null,
    variants: Math.min(4, Math.max(1, Math.round(Number(d.variants) || 3))),
    concept: d.concept.trim(),
    formats: [...new Set(d.formats)],
  }
}

/** 두 입력이 같은가(저장할 것이 있는가). */
export function sameInputs(a: PromoInputs | null | undefined, b: PromoInputs | null | undefined): boolean {
  if (!a || !b) return a === b
  return JSON.stringify(inputsPayload(a)) === JSON.stringify(inputsPayload(b))
}

/**
 * 이전 행사에서 가져온 입력을 지금 초안에 얹는다. 저장은 하지 않는다(사용자가 확인한 뒤 [입력 저장]).
 * - 행사 성격 한 줄은 다시 확인받는다(brief_confirmed=false) — 다른 행사의 설명이 외부로 그대로 나가지 않게
 * - 시그니처는 이 행사의 것을 지킨다(주관 부서가 다를 수 있음)
 */
export function mergeImported(cur: PromoInputs, imported: Record<string, unknown>): PromoInputs {
  const pick = <K extends keyof PromoInputs>(k: K): PromoInputs[K] =>
    (k in imported && imported[k] !== undefined ? (imported[k] as PromoInputs[K]) : cur[k])
  return {
    ...cur,
    brief: String(pick('brief') ?? ''),
    brief_confirmed: false,
    headline: String(pick('headline') ?? ''),
    subtitle: String(pick('subtitle') ?? ''),
    apply_text: String(pick('apply_text') ?? ''),
    contact: String(pick('contact') ?? ''),
    qr_url: (pick('qr_url') as string | null) ?? null,
    show_program: Boolean(pick('show_program')),
    show_program_owner: Boolean(pick('show_program_owner')),
    variants: Number(pick('variants')) || cur.variants,
    concept: String(pick('concept') ?? ''),
    formats: Array.isArray(imported.formats) ? (imported.formats as string[]) : cur.formats,
    signature: cur.signature,
  }
}

// ---- 422 promo_fact_leak ---------------------------------------------------------------

/** 외부로 나가는 자유 글 칸(values.outgoing_texts 이름) → 화면 칸 이름. */
export const LEAK_FIELDS = {
  '행사 성격 한 줄': 'brief',
  '머리 문구': 'headline',
  '부제': 'subtitle',
  '콘셉트 지시': 'concept',
  '수정 요청': 'request',
} as const
export type LeakField = (typeof LEAK_FIELDS)[keyof typeof LEAK_FIELDS]

/**
 * promo_fact_leak 오류 문구('…들어 있습니다: 행사 성격 한 줄(날짜), 부제(장소) — …')에서 걸린 칸과 종류를 뽑는다.
 * 화면은 그 칸을 빨갛게 짚는다(사용자가 '그대로 보냄'을 고를 수는 없다, 2-6).
 */
export function leakFields(message: string): Partial<Record<LeakField, string[]>> {
  const out: Partial<Record<LeakField, string[]>> = {}
  const listed = message.split(':').slice(1).join(':').split(' — ')[0] ?? ''
  const rx = /([^,()]+)\(([^()]+)\)/g
  let m: RegExpExecArray | null
  while ((m = rx.exec(listed)) !== null) {
    const label = m[1].trim() as keyof typeof LEAK_FIELDS
    const key = LEAK_FIELDS[label]
    if (!key) continue
    const kinds = out[key] ?? (out[key] = [])
    if (!kinds.includes(m[2].trim())) kinds.push(m[2].trim())
  }
  return out
}

// ---- 문구 표 ------------------------------------------------------------------------------

export const ROLE_LABELS: Record<string, string> = {
  eyebrow: '머리말',
  title: '제목',
  subtitle: '부제',
  facts: '사실',
  program: '식순',
  cta: '행동 문구',
  host: '주최',
  deco: '장식',
}

/** 판형별 덮어쓰기를 받는 블록(store.OVERRIDE_ROLES, 질문 15). */
export const OVERRIDE_ROLES = ['eyebrow', 'title', 'subtitle', 'cta'] as const

export interface RoleGroup {
  key: string // 'title#0'
  role: string
  index: number
  parts: PromoRole[]
}

/** 문구 표 칸을 블록(role#index) 단위로 묶는다. 순서는 받은 순서. */
export function groupRoles(roles: PromoRole[]): RoleGroup[] {
  const out: RoleGroup[] = []
  const at = new Map<string, RoleGroup>()
  for (const r of roles) {
    const key = `${r.role}#${r.index}`
    let g = at.get(key)
    if (!g) {
      g = { key, role: r.role, index: r.index, parts: [] }
      at.set(key, g)
      out.push(g)
    }
    g.parts.push(r)
  }
  return out
}

export function partKey(r: Pick<PromoRole, 'role' | 'index' | 'part'>): string {
  return `${r.role}#${r.index}#${r.part}`
}

/** 고친 칸만 PUT …/roles 본문으로. 잠긴 조각·바뀌지 않은 칸은 보내지 않는다. */
export function roleEdits(roles: PromoRole[], edits: Record<string, string>): Array<{ role: string; index: number; part: number; text: string }> {
  const out: Array<{ role: string; index: number; part: number; text: string }> = []
  for (const r of roles) {
    if (r.locked) continue
    const v = edits[partKey(r)]
    if (v === undefined || v === r.text) continue
    out.push({ role: r.role, index: r.index, part: r.part, text: v })
  }
  return out
}

/** 빈 칸으로 바꾼 조각(서버가 거절한다 — 지우려면 HTML 고치기). */
export function blankEdits(roles: PromoRole[], edits: Record<string, string>): string[] {
  return roleEdits(roles, edits)
    .filter((e) => !e.text.trim())
    .map((e) => `${ROLE_LABELS[e.role] ?? e.role} ${e.index + 1}`)
}

// ---- 판형별 문구 덮어쓰기의 기본 글자 ----------------------------------------------------------

const ALL_ROLES = new Set(['eyebrow', 'title', 'subtitle', 'cta', 'host', 'facts', 'program', 'deco'])
const VOID = new Set(['br', 'img', 'meta', 'link', 'hr', 'input', 'wbr', 'source', 'area', 'col', 'embed', 'param', 'track', 'base'])
const SKIP = new Set(['script', 'style', 'svg', 'math', 'template', 'iframe', 'object', 'noscript', 'head', 'title', 'textarea', 'select', 'button', 'canvas', 'video', 'audio'])
const BLOCK = new Set(['div', 'p', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article', 'header', 'footer', 'aside', 'nav', 'blockquote', 'table', 'tr', 'dl', 'dt', 'dd', 'figure', 'figcaption', 'address', 'pre'])

function decodeEntities(s: string): string {
  return s.replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp|#39);/gi, (_, e: string) => {
    const k = e.toLowerCase()
    if (k === 'amp') return '&'
    if (k === 'lt') return '<'
    if (k === 'gt') return '>'
    if (k === 'quot') return '"'
    if (k === 'apos' || k === '#39') return "'"
    if (k === 'nbsp') return ' '
    const code = k.startsWith('#x') ? parseInt(k.slice(2), 16) : parseInt(k.slice(1), 10)
    return Number.isFinite(code) ? String.fromCodePoint(code) : ''
  })
}

function attr(tag: string, name: string): string | null {
  const m = new RegExp(`\\s${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i').exec(tag)
  return m ? decodeEntities(m[1] ?? m[2] ?? m[3] ?? '') : null
}

/**
 * 대표 시안 원문(GET …/poster/current의 html) → 덮어쓰기 칸의 기본 글자 { 'title#0': '…' }.
 * 사실 조각(<span class="fact" data-fact="X">)은 `{{X}}` 표식으로, <br>과 블록 경계는 줄바꿈으로 바꾼다.
 * 서버(_check_override)는 덮어쓰기가 원래 블록과 같은 표식 묶음일 때만 받으므로 표식을 그대로 남겨 둔다.
 * 블록 순번은 templates.blocks.extract와 같다(블록 안의 다른 data-role은 세지 않음).
 */
export function overrideDefaults(html: string): Record<string, string> {
  const out: Record<string, string> = {}
  const counts: Record<string, number> = {}
  const tokens = html.split(/(<!--[\s\S]*?-->|<[^>]*>)/)
  const stack: string[] = []
  let skipDepth = -1 // SKIP 태그 안(글자 무시)
  let block: { key: string; depth: number; buf: string } | null = null
  let fact: { depth: number } | null = null
  for (const tok of tokens) {
    if (!tok) continue
    if (tok.startsWith('<!--')) continue
    if (tok.startsWith('<')) {
      const m = /^<\s*(\/)?\s*([a-zA-Z][\w-]*)/.exec(tok)
      if (!m) continue
      const closing = !!m[1]
      const name = m[2].toLowerCase()
      if (closing) {
        const at = stack.lastIndexOf(name)
        if (at < 0) continue
        stack.length = at
        if (skipDepth >= 0 && at <= skipDepth) skipDepth = -1
        if (fact && at <= fact.depth) fact = null
        if (block && at <= block.depth) {
          if (OVERRIDE_ROLES.includes(block.key.split('#')[0] as (typeof OVERRIDE_ROLES)[number])) out[block.key] = tidy(block.buf)
          block = null
        } else if (block && BLOCK.has(name)) block.buf += '\n'
        continue
      }
      if (block && name === 'br') block.buf += '\n'
      const selfClose = VOID.has(name) || /\/\s*>$/.test(tok)
      if (selfClose) continue
      const depth = stack.length
      stack.push(name)
      if (skipDepth >= 0) continue
      if (SKIP.has(name)) {
        skipDepth = depth
        continue
      }
      if (fact) continue
      const role = attr(tok, 'data-role')
      if (!block && role && ALL_ROLES.has(role)) {
        const i = counts[role] ?? 0
        counts[role] = i + 1
        block = { key: `${role}#${i}`, depth, buf: '' }
        continue
      }
      if (block && name === 'span') {
        const cls = (attr(tok, 'class') ?? '').split(/\s+/)
        const f = attr(tok, 'data-fact')
        if (f && cls.includes('fact')) {
          block.buf += `{{${f}}}`
          fact = { depth }
        }
      }
      continue
    }
    if (block && skipDepth < 0 && !fact) block.buf += decodeEntities(tok).replace(/\s+/g, ' ')
  }
  return out
}

function tidy(s: string): string {
  return s
    .split('\n')
    .map((l) => l.replace(/\s+/g, ' ').trim())
    .filter((l, i, a) => l || (i > 0 && a[i - 1]))
    .join('\n')
    .replace(/\n{2,}/g, '\n')
    .trim()
}

/** 글자 속 표식 이름(정렬). 덮어쓰기는 원래 블록과 이 목록이 같아야 받는다. */
export function markersOf(text: string): string[] {
  const out: string[] = []
  const rx = /\{\{\s*([^{}\s][^{}]*?)\s*\}\}/g
  let m: RegExpExecArray | null
  while ((m = rx.exec(text)) !== null) out.push(m[1])
  return out.sort()
}

/** 덮어쓰기 글자가 원래 블록과 같은 표식을 갖는가(_check_override와 같은 규칙). */
export function overrideOk(original: string, text: string): boolean {
  if (/[<>]/.test(text)) return false
  return JSON.stringify(markersOf(original)) === JSON.stringify(markersOf(text))
}

// ---- 판형 결과 ------------------------------------------------------------------------------

/** 측정 항목(checks.promo.ISSUE_RULES) → [종류, 수준, 설명]. 모르는 항목은 그대로 '주의'. */
export const ISSUE_RULES: Record<string, readonly [string, '오류' | '주의' | '정보', string]> = {
  out_of_page: ['넘침', '오류', '글자가 판 밖으로 나갑니다'],
  page_overflow: ['넘침', '오류', '내용이 한 쪽을 넘칩니다'],
  clipped: ['넘침', '오류', '글자가 상자에 잘립니다'],
  text_spills: ['넘침', '오류', '글자가 자기 상자 밖으로 넘칩니다'],
  clipped_by_ancestor: ['넘침', '오류', '글자가 바깥 상자에 잘립니다'],
  image_out_of_page: ['넘침', '오류', '그림이 판 밖으로 나갑니다'],
  svg_text_outside: ['넘침', '오류', '그림 속 글자가 그림 밖으로 나갑니다'],
  fit_failed: ['넘침', '오류', '글자를 줄여도(맞춤 고리) 넘침·겹침이 남았습니다'],
  overlap: ['겹침', '오류', '블록끼리 글자·그림이 겹칩니다'],
  occluded: ['겹침', '오류', '글자가 다른 요소에 가립니다'],
  invisible: ['겹침', '오류', '글자가 투명해 보이지 않습니다'],
  pixel_no_text: ['겹침', '오류', '글자색 화소가 보이지 않습니다(가림·투명)'],
  safe_area: ['안전 여백', '주의', '글자가 안전 여백 안으로 들어왔습니다'],
  image_safe_area: ['안전 여백', '주의', '그림이 안전 여백 안으로 들어왔습니다'],
  keepout: ['안전 여백', '주의', '아일렛 등 금지 구역과 겹칩니다'],
  font_small: ['글자 크기', '주의', '글자가 판형 하한보다 작습니다'],
  midword_break: ['줄바꿈', '주의', '어절 중간에서 줄이 바뀝니다'],
  slot_missing: ['슬롯', '오류', '자리가 없습니다'],
  slot_count: ['슬롯', '오류', '자리가 두 개 이상입니다'],
  slot_hidden: ['슬롯', '오류', '자리가 그려지지 않습니다(숨은 슬롯)'],
  pseudo_text: ['슬롯', '정보', '의사 요소(::before·::after) 글자가 있어 넘침을 잴 수 없습니다'],
  empty_area: ['빈 공간', '정보', '판에 크게 빈 곳이 있습니다'],
  contrast_css: ['대비', '주의', '글자와 바탕의 대비가 낮습니다'],
  contrast_pixel: ['대비', '주의', '글자와 바탕의 대비가 낮습니다(화소 측정)'],
  filter: ['금지 요소', '주의', '글자에 filter·backdrop-filter가 걸려 PDF에서 그림이 됩니다'],
  logo_small: ['로고', '주의', '로고 높이가 하한보다 작습니다(앱 기본값, CIS 규정 아님)'],
  qr_small: ['QR', '주의', 'QR 한 변이 판형 하한보다 작습니다'],
  qr_module: ['QR', '주의', 'QR 모듈이 하한(화면 6px)보다 작습니다'],
  glyph_fallback: ['글꼴 대체', '주의', '글꼴에 없는 글자가 다른 글꼴로 그려집니다'],
  blocked_requests: ['외부 자원', '주의', '렌더 중 외부 요청을 막았습니다'],
  png_capped: ['화소', '정보', 'PNG 화소 상한으로 해상도를 낮췄습니다'],
  png_retry: ['화소', '정보', '빈 PNG를 잡아 해상도를 낮춰 다시 찍었습니다'],
  png_blank: ['화소', '주의', 'PNG가 끝까지 비어 축소 표본 해상도로 냈습니다'],
}

const UNIT: Record<string, string> = { font_small: 'px', qr_small: 'px', qr_module: 'px', logo_small: 'px', contrast_css: ':1', contrast_pixel: ':1' }

export interface IssueLine {
  level: '오류' | '주의' | '정보'
  kind: string
  text: string
}

function num(v: number): string {
  return Number.isInteger(v) ? String(v) : v.toFixed(1)
}

/** 판형 측정 결과 한 건 → 화면 한 줄(문구 없이 항목·자리·값만). */
export function issueLine(i: PromoIssue): IssueLine {
  const rule = ISSUE_RULES[i.check]
  const [kind, level, desc] = rule ?? [i.check, '주의' as const, i.check]
  const u = UNIT[i.check] ?? ''
  let text = desc
  if (i.where) text += ` — ${i.where}`
  if (i.value != null && i.limit != null) text += ` (${num(i.value)}${u} / 하한 ${num(i.limit)}${u})`
  else if (i.value != null) text += ` (${num(i.value)}${u})`
  return { level, kind, text }
}

/** 판형 결과의 오류·주의 수. */
export function resultCounts(r: PromoFormatResult): { errors: number; cautions: number } {
  let errors = 0
  let cautions = 0
  for (const i of r.issues) {
    const l = issueLine(i).level
    if (l === '오류') errors++
    else if (l === '주의') cautions++
  }
  return { errors, cautions }
}

export const FRAME_LABELS: Record<string, string> = {
  portrait: '세로 틀',
  landscape: '가로 틀',
  tall: '긴 세로 틀',
  strip: '띠 틀',
}

/** 판형 결과(같은 판형이 글꼴별로 여럿이면 마지막 것). */
export function resultFor(results: PromoFormatResult[], fid: string): PromoFormatResult | null {
  let best: PromoFormatResult | null = null
  for (const r of results) if (r.format_id === fid) best = r
  return best
}

// ---- 미리보기 고르기 ---------------------------------------------------------------------------

export interface PreviewPick {
  /** 'export' = 출력한 PNG, 'thumb' = 고른 시안 썸네일, null = 그림 없음 */
  source: 'export' | 'thumb' | null
  file?: string
  vid?: string
  /** 그림이 지금 대표 시안(current_sha256)과 같은 판인가 */
  fresh: boolean
}

/**
 * 대표 시안 미리보기로 무엇을 보일지. 대표 판형 PNG 출력 중 가장 최근 것이 있으면 그것(지금 판이면 fresh),
 * 없고 아직 손대지 않았으면 고른 시안 썸네일(fresh), 고쳤는데 다시 렌더하지 않았으면 낡은 그림 + fresh=false.
 */
export function pickPreview(
  files: PromoExport[],
  chosen: string | null,
  currentSha: string | null,
  userEdited: boolean,
  fid: string = BASE_FORMAT,
): PreviewPick {
  let png: PromoExport | null = null
  for (const f of files) if (f.format === 'png' && f.format_id === fid && (!png || f.at > png.at)) png = f
  if (png && currentSha && png.from_sha256 === currentSha) return { source: 'export', file: png.file, fresh: true }
  if (chosen && !userEdited && fid === BASE_FORMAT) return { source: 'thumb', vid: chosen, fresh: true }
  if (png) return { source: 'export', file: png.file, fresh: false }
  if (chosen && fid === BASE_FORMAT) return { source: 'thumb', vid: chosen, fresh: false }
  return { source: null, fresh: false }
}

/** 시안 목록(새 것 먼저). */
export function sortVariants(vs: PromoVariant[]): PromoVariant[] {
  return [...vs].sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0))
}

/** 이 판형만 AI 시안으로 만든 것(새 것 먼저). */
export function formatVariants(vs: PromoVariant[], fid: string): PromoVariant[] {
  return sortVariants(vs).filter((v) => v.origin === 'format_ai' && v.for_format === fid)
}
