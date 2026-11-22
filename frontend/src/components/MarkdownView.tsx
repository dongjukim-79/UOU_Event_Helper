// 문서 원고(Markdown) 미리보기. 외부 의존 없이 필요한 문법만 읽는다:
// 제목, 문단(줄바꿈·앞 공백 유지), 목록(기호 글자 그대로), 표(GFM 파이프 표), 인용, 코드, 가로줄,
// 굵게·기울임·코드·링크·이스케이프, 그리고 이 앱의 원고 규칙:
//   - 고정 블록 경계 주석 <!-- block:이름 sha=… --> … <!-- /block --> (줄 단위·줄 안 모두) → 테두리로 표시
//   - 고정 블록 표식 〔표:예산〕·〔내빈:2〕 등 → 아직 안 채운 자리로 강조, 〔쪽나눔〕 → 쪽 나눔 선
//   - [확인 필요] → 주의 강조
//   - 그 밖의 HTML 주석은 숨긴다(showComments면 보임)
// XSS: HTML 문자열을 만들지 않고 React 요소로만 그린다(dangerouslySetInnerHTML 없음).
// 링크는 http·https·mailto만 링크로 만들고, 나머지는 글자로 둔다. 원문 HTML 태그는 <br>만 줄바꿈으로 읽는다.
import { forwardRef, useMemo, type ReactNode } from 'react'
import type { Finding, FindingLevel } from '../api'

// ---- 블록 파싱 -----------------------------------------------------------------------

type Align = 'left' | 'center' | 'right' | null

interface Span {
  line: number // 1부터
  end: number // 마지막 줄(포함)
}

interface ListItem {
  indent: number
  marker: string
  text: string // 이어지는 줄은 '\n'으로 붙임
  line: number
  end: number
}

interface TableRow {
  cells: string[]
  line: number
}

export type MdBlock =
  | ({ t: 'heading'; level: number; text: string } & Span)
  | ({ t: 'para'; lines: string[] } & Span)
  | ({ t: 'list'; items: ListItem[] } & Span)
  | ({ t: 'table'; header: string[]; align: Align[]; rows: TableRow[] } & Span)
  | ({ t: 'code'; text: string } & Span)
  | ({ t: 'quote'; lines: string[] } & Span)
  | ({ t: 'hr' } & Span)
  | ({ t: 'pagebreak' } & Span)
  | ({ t: 'comment'; text: string } & Span)
  | ({ t: 'region'; name: string; children: MdBlock[]; closed: boolean } & Span)

const OPEN_LINE = /^[ \t]*<!--\s*block:([^\s>]+)(?:\s+sha=[0-9a-fA-F]+)?\s*-->[ \t]*$/
const CLOSE_LINE = /^[ \t]*<!--\s*\/block\s*-->[ \t]*$/
const FENCE = /^[ \t]*(`{3,}|~{3,})/
const HEADING = /^[ \t]{0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$/
const HR = /^[ \t]{0,3}([-*_])([ \t]*\1){2,}[ \t]*$/
const PAGEBREAK = /^[ \t]*〔쪽나눔〕[ \t]*$/
const LIST_ITEM = /^([ \t]*)([-*+]|\d{1,3}[.)])[ \t]+(.*)$/
const QUOTE = /^[ \t]{0,3}>[ \t]?(.*)$/
const TABLE_SEP = /^[ \t]*\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/

function isBlank(s: string): boolean {
  return s.trim() === ''
}

function indentOf(s: string): number {
  let n = 0
  for (const ch of s) {
    if (ch === ' ') n += 1
    else if (ch === '\t') n += 4
    else break
  }
  return n
}

/** 이스케이프되지 않은 '|'로 칸을 나눈다. 앞뒤 '|'는 뗀다. */
export function splitRow(line: string): string[] {
  let s = line.trim()
  if (s.startsWith('|')) s = s.slice(1)
  if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1)
  const cells: string[] = []
  let cur = ''
  for (let i = 0; i < s.length; i++) {
    const ch = s[i]
    if (ch === '\\' && s[i + 1] === '|') {
      cur += '|'
      i++
    } else if (ch === '|') {
      cells.push(cur.trim())
      cur = ''
    } else cur += ch
  }
  cells.push(cur.trim())
  return cells
}

function isTableStart(lines: string[], i: number): boolean {
  const a = lines[i]
  const b = lines[i + 1]
  return b !== undefined && a.includes('|') && b.includes('-') && TABLE_SEP.test(b) && !OPEN_LINE.test(a)
}

/** 다른 블록이 시작되는 줄인가(문단을 끊는다). */
function startsBlock(lines: string[], i: number): boolean {
  const s = lines[i]
  return (
    OPEN_LINE.test(s) ||
    CLOSE_LINE.test(s) ||
    FENCE.test(s) ||
    HEADING.test(s) ||
    HR.test(s) ||
    PAGEBREAK.test(s) ||
    QUOTE.test(s) ||
    LIST_ITEM.test(s) ||
    isTableStart(lines, i) ||
    commentEnd(lines, i) !== null
  )
}

/** i줄에서 시작하는 단독 HTML 주석이 끝나는 줄. 단독 주석이 아니면 null. */
function commentEnd(lines: string[], i: number): number | null {
  const first = lines[i]
  if (!/^[ \t]*<!--/.test(first) || OPEN_LINE.test(first) || CLOSE_LINE.test(first)) return null
  for (let j = i; j < lines.length && j < i + 200; j++) {
    const from = j === i ? first.indexOf('<!--') + 4 : 0
    const k = lines[j].indexOf('-->', from)
    if (k >= 0) return isBlank(lines[j].slice(k + 3)) ? j : null
  }
  return null
}

export function parseMarkdown(markdown: string): MdBlock[] {
  const lines = markdown.replace(/\r\n?/g, '\n').split('\n')
  const root: MdBlock[] = []
  const stack: Extract<MdBlock, { t: 'region' }>[] = []
  const out = () => (stack.length ? stack[stack.length - 1].children : root)

  let i = 0
  while (i < lines.length) {
    const s = lines[i]
    const ln = i + 1

    if (isBlank(s)) {
      i++
      continue
    }
    let m: RegExpExecArray | null
    if ((m = OPEN_LINE.exec(s))) {
      const region: Extract<MdBlock, { t: 'region' }> = { t: 'region', name: m[1], children: [], closed: false, line: ln, end: ln }
      out().push(region)
      stack.push(region)
      i++
      continue
    }
    if (CLOSE_LINE.test(s)) {
      const region = stack.pop()
      if (region) {
        region.closed = true
        region.end = ln
      }
      // 짝 없는 닫는 주석은 숨긴다
      i++
      continue
    }
    if ((m = FENCE.exec(s))) {
      const fence = m[1]
      const body: string[] = []
      let j = i + 1
      while (j < lines.length && !lines[j].trim().startsWith(fence)) body.push(lines[j++])
      out().push({ t: 'code', text: body.join('\n'), line: ln, end: Math.min(j + 1, lines.length) })
      i = j + 1
      continue
    }
    const cEnd = commentEnd(lines, i)
    if (cEnd !== null) {
      out().push({ t: 'comment', text: lines.slice(i, cEnd + 1).join('\n'), line: ln, end: cEnd + 1 })
      i = cEnd + 1
      continue
    }
    if (PAGEBREAK.test(s)) {
      out().push({ t: 'pagebreak', line: ln, end: ln })
      i++
      continue
    }
    if ((m = HEADING.exec(s))) {
      out().push({ t: 'heading', level: m[1].length, text: m[2], line: ln, end: ln })
      i++
      continue
    }
    if (isTableStart(lines, i)) {
      const header = splitRow(s)
      const align: Align[] = splitRow(lines[i + 1]).map((c) => {
        const l = c.startsWith(':')
        const r = c.endsWith(':')
        return l && r ? 'center' : r ? 'right' : l ? 'left' : null
      })
      const rows: TableRow[] = []
      let j = i + 2
      while (j < lines.length && !isBlank(lines[j]) && lines[j].includes('|') && !OPEN_LINE.test(lines[j]) && !CLOSE_LINE.test(lines[j])) {
        rows.push({ cells: splitRow(lines[j]), line: j + 1 })
        j++
      }
      out().push({ t: 'table', header, align, rows, line: ln, end: j })
      i = j
      continue
    }
    if (HR.test(s)) {
      out().push({ t: 'hr', line: ln, end: ln })
      i++
      continue
    }
    if (QUOTE.test(s)) {
      const body: string[] = []
      let j = i
      while (j < lines.length && (m = QUOTE.exec(lines[j]))) {
        body.push(m[1])
        j++
      }
      out().push({ t: 'quote', lines: body, line: ln, end: j })
      i = j
      continue
    }
    if (LIST_ITEM.test(s)) {
      const items: ListItem[] = []
      let j = i
      while (j < lines.length) {
        const cur = lines[j]
        const lm = LIST_ITEM.exec(cur)
        if (lm) {
          items.push({ indent: indentOf(lm[1]), marker: lm[2], text: lm[3], line: j + 1, end: j + 1 })
          j++
          continue
        }
        // 들여 쓴 이어지는 줄은 앞 항목에 붙인다
        const last = items[items.length - 1]
        if (!isBlank(cur) && indentOf(cur) > last.indent && !startsBlock(lines, j)) {
          last.text += '\n' + cur.trim()
          last.end = j + 1
          j++
          continue
        }
        break
      }
      out().push({ t: 'list', items, line: ln, end: j })
      i = j
      continue
    }
    // 문단: 빈 줄이나 다른 블록이 나올 때까지
    const body: string[] = [s]
    let j = i + 1
    while (j < lines.length && !isBlank(lines[j]) && !startsBlock(lines, j)) body.push(lines[j++])
    out().push({ t: 'para', lines: body, line: ln, end: j })
    i = j
  }
  // 닫지 않은 경계: 끝까지를 그 블록으로 본다
  for (const r of stack) r.end = lines.length
  return root
}

// ---- 줄 안 요소 -------------------------------------------------------------------------

const INLINE = new RegExp(
  [
    String.raw`<!--\s*block:([^\s>]+)(?:\s+sha=[0-9a-fA-F]+)?\s*-->`, // 1 경계 열기
    String.raw`<!--\s*\/block\s*-->`, // 경계 닫기
    String.raw`<!--[\s\S]*?-->`, // 그 밖의 주석
    String.raw`<br\s*\/?>`, // 줄바꿈 태그
    String.raw`〔([^〔〕\n]{1,20})〕`, // 2 고정 블록 표식
    String.raw`\[확인 필요\]`,
    String.raw`\x60([^\x60\n]+)\x60`, // 3 코드
    String.raw`\*\*([^*\n]+?)\*\*`, // 4 굵게
    String.raw`\*([^*\s][^*\n]*?)\*`, // 5 기울임
    String.raw`\[([^\]\n]+)\]\(([^)\s]+)\)`, // 6·7 링크
    String.raw`\\([\\\x60*_{}\[\]()#+\-.!|<>~])`, // 8 이스케이프
  ].join('|'),
  'g',
)

const SAFE_HREF = /^(https?:\/\/|mailto:)/i

interface InlineOpts {
  showBoundaries: boolean
  showComments: boolean
}

interface Frame {
  name: string | null
  nodes: ReactNode[]
}

function renderInline(text: string, opts: InlineOpts, keyBase: string): ReactNode[] {
  const frames: Frame[] = [{ name: null, nodes: [] }]
  const top = () => frames[frames.length - 1]
  let k = 0
  const key = () => `${keyBase}.${k++}`
  const closeFrame = (closed: boolean) => {
    const f = frames.pop()!
    const parent = top()
    if (opts.showBoundaries) {
      parent.nodes.push(
        <span
          key={key()}
          className={`md-iblock${closed ? '' : ' md-unclosed'}`}
          data-block={f.name ?? undefined}
          title={`자동으로 채우는 칸: ${f.name}${closed ? '' : ' (끝 표시 줄이 없음)'}`}
        >
          {f.nodes}
        </span>,
      )
    } else parent.nodes.push(...f.nodes)
  }

  let last = 0
  // 굵게·기울임 안쪽을 다시 읽을 때(재귀) 바깥 lastIndex가 흐트러지지 않게 호출마다 새 정규식을 쓴다
  const re = new RegExp(INLINE.source, 'g')
  let m: RegExpExecArray | null
  while ((m = re.exec(text))) {
    if (m.index > last) top().nodes.push(text.slice(last, m.index))
    last = m.index + m[0].length
    const tok = m[0]
    if (m[1] !== undefined) {
      frames.push({ name: m[1], nodes: [] })
    } else if (/^<!--\s*\/block/.test(tok)) {
      if (frames.length > 1) closeFrame(true)
    } else if (tok.startsWith('<!--')) {
      if (opts.showComments) top().nodes.push(<span key={key()} className="md-comment-inline">{tok}</span>)
    } else if (/^<br/i.test(tok)) {
      top().nodes.push(<br key={key()} />)
    } else if (m[2] !== undefined) {
      top().nodes.push(<MarkerChip key={key()} name={m[2]} />)
    } else if (tok === '[확인 필요]') {
      top().nodes.push(
        <mark key={key()} className="md-check" title="사람이 확인해야 하는 자리">
          {tok}
        </mark>,
      )
    } else if (m[3] !== undefined) {
      top().nodes.push(<code key={key()}>{m[3]}</code>)
    } else if (m[4] !== undefined) {
      top().nodes.push(<strong key={key()}>{renderInline(m[4], opts, key())}</strong>)
    } else if (m[5] !== undefined) {
      top().nodes.push(<em key={key()}>{renderInline(m[5], opts, key())}</em>)
    } else if (m[6] !== undefined) {
      const href = m[7]
      top().nodes.push(
        SAFE_HREF.test(href) ? (
          <a key={key()} href={href} target="_blank" rel="noopener noreferrer">
            {renderInline(m[6], opts, key())}
          </a>
        ) : (
          tok
        ),
      )
    } else if (m[8] !== undefined) {
      top().nodes.push(m[8])
    } else {
      top().nodes.push(tok)
    }
  }
  if (last < text.length) top().nodes.push(text.slice(last))
  while (frames.length > 1) closeFrame(false)
  return frames[0].nodes
}

function MarkerChip({ name }: { name: string }) {
  if (name === '쪽나눔') {
    return (
      <span className="md-marker md-marker-page" title="내보낼 때 쪽을 나누는 자리">
        〔쪽나눔〕
      </span>
    )
  }
  return (
    <span className="md-marker" title="고정 블록 표식 — 아직 채우지 않은 자리입니다. 내보내기 전에 채워야 합니다">
      〔{name}〕
    </span>
  )
}

/** 원고에 남은 고정 블록 표식 key(〔쪽나눔〕 제외, 나온 순서, 중복 없음). 경계 주석 밖·안 모두 센다. */
export function findMarkers(markdown: string): string[] {
  const seen = new Set<string>()
  const re = /〔([^〔〕\n]{1,20})〕/g
  let m: RegExpExecArray | null
  while ((m = re.exec(markdown))) if (m[1] !== '쪽나눔') seen.add(m[1])
  return [...seen]
}

// ---- 사실 대조 강조 ---------------------------------------------------------------------

type LineLevels = Map<number, { level: FindingLevel; messages: string[] }>

function lineLevels(findings: Finding[] | undefined): LineLevels {
  const map: LineLevels = new Map()
  for (const f of findings ?? []) {
    if (f.line == null) continue
    const cur = map.get(f.line)
    if (!cur) map.set(f.line, { level: f.level, messages: [`${f.level} · ${f.kind}: ${f.message}`] })
    else {
      if (f.level === '오류') cur.level = '오류'
      cur.messages.push(`${f.level} · ${f.kind}: ${f.message}`)
    }
  }
  return map
}

function rangeMark(levels: LineLevels, from: number, to: number): { className: string; title?: string } {
  let level: FindingLevel | null = null
  const msgs: string[] = []
  for (let l = from; l <= to; l++) {
    const v = levels.get(l)
    if (!v) continue
    if (v.level === '오류' || level === null) level = v.level
    msgs.push(...v.messages)
  }
  if (!level) return { className: '' }
  return { className: level === '오류' ? ' md-hl-error' : ' md-hl-caution', title: msgs.join('\n') }
}

// ---- 그리기 -----------------------------------------------------------------------------

interface RenderCtx extends InlineOpts {
  levels: LineLevels
}

function renderBlocks(blocks: MdBlock[], ctx: RenderCtx, keyBase: string): ReactNode[] {
  return blocks.map((b, idx) => renderBlock(b, ctx, `${keyBase}-${idx}`))
}

function renderBlock(b: MdBlock, ctx: RenderCtx, key: string): ReactNode {
  const mark = b.t === 'region' ? { className: '' } : rangeMark(ctx.levels, b.line, b.end)
  const common = { 'data-line': b.line, title: mark.title }
  switch (b.t) {
    case 'heading': {
      const Tag = `h${Math.min(b.level + 1, 6)}` as 'h2' // 화면 제목(h1)과 겹치지 않게 한 단계 내린다
      return (
        <Tag key={key} className={`md-h md-h${b.level}${mark.className}`} {...common}>
          {renderInline(b.text, ctx, key)}
        </Tag>
      )
    }
    case 'para':
      return (
        <p key={key} className={`md-p${mark.className}`} {...common}>
          {b.lines.flatMap((l, i) => (i === 0 ? renderInline(l, ctx, `${key}.${i}`) : ['\n', ...renderInline(l, ctx, `${key}.${i}`)]))}
        </p>
      )
    case 'list':
      return (
        <ul key={key} className="md-list" data-line={b.line}>
          {b.items.map((it, i) => {
            const im = rangeMark(ctx.levels, it.line, it.end)
            return (
              <li
                key={i}
                className={`md-li${im.className}`}
                style={{ paddingLeft: `calc(${it.indent}ch + 1.6em)` }}
                data-line={it.line}
                title={im.title}
              >
                <span className="md-li-marker" aria-hidden="true">
                  {it.marker}
                </span>
                {renderInline(it.text, ctx, `${key}.${i}`)}
              </li>
            )
          })}
        </ul>
      )
    case 'table': {
      const hm = rangeMark(ctx.levels, b.line, b.line + 1)
      const width = Math.max(b.header.length, ...b.rows.map((r) => r.cells.length))
      const pad = (cells: string[]) => [...cells, ...Array(Math.max(0, width - cells.length)).fill('')]
      return (
        <div key={key} className="table-wrap md-table-wrap" data-line={b.line}>
          <table className="md-table">
            <thead>
              <tr className={hm.className.trim() || undefined} data-line={b.line} title={hm.title}>
                {pad(b.header).map((c, i) => (
                  <th key={i} style={b.align[i] ? { textAlign: b.align[i]! } : undefined}>
                    {renderInline(c, ctx, `${key}.h${i}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {b.rows.map((r, ri) => {
                const rm = rangeMark(ctx.levels, r.line, r.line)
                return (
                  <tr key={ri} className={rm.className.trim() || undefined} data-line={r.line} title={rm.title}>
                    {pad(r.cells).map((c, i) => (
                      <td key={i} style={b.align[i] ? { textAlign: b.align[i]! } : undefined}>
                        {renderInline(c, ctx, `${key}.${ri}.${i}`)}
                      </td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )
    }
    case 'code':
      return (
        <pre key={key} className={`md-code${mark.className}`} {...common}>
          <code>{b.text}</code>
        </pre>
      )
    case 'quote':
      return (
        <blockquote key={key} className={`md-quote${mark.className}`} {...common}>
          {b.lines.flatMap((l, i) => (i === 0 ? renderInline(l, ctx, `${key}.${i}`) : ['\n', ...renderInline(l, ctx, `${key}.${i}`)]))}
        </blockquote>
      )
    case 'hr':
      return <hr key={key} className="md-hr" data-line={b.line} />
    case 'pagebreak':
      return (
        <div key={key} className="md-pagebreak" data-line={b.line} role="separator" aria-label="쪽 나눔">
          <span>쪽 나눔</span>
        </div>
      )
    case 'comment':
      return ctx.showComments ? (
        <pre key={key} className="md-comment" data-line={b.line}>
          {b.text}
        </pre>
      ) : null
    case 'region': {
      const children = renderBlocks(b.children, ctx, key)
      if (!ctx.showBoundaries) return <div key={key} data-line={b.line}>{children}</div>
      return (
        <section
          key={key}
          className={`md-region${b.closed ? '' : ' md-unclosed'}`}
          data-line={b.line}
          data-block={b.name}
          aria-label={`자동으로 채우는 표 ${b.name}`}
        >
          <span className="md-region-label">
            자동으로 채우는 표 · {b.name}
            {!b.closed && ' (끝 표시 줄이 없음)'}
          </span>
          {children}
        </section>
      )
    }
  }
}

// ---- 컴포넌트 ---------------------------------------------------------------------------

export interface MarkdownViewProps {
  markdown: string
  /** 사실 대조 결과. line이 있는 것은 그 줄(블록·표 행)을 오류·주의 색으로 칠하고, 마우스를 올리면 문구가 뜬다. */
  findings?: Finding[]
  /** 고정 블록 경계를 테두리와 이름표로 보인다(기본 켬). 끄면 내용만 보인다. */
  showBoundaries?: boolean
  /** 경계 밖 HTML 주석을 글자로 보인다(기본 끔). */
  showComments?: boolean
  className?: string
  /** 원고가 비었을 때 문구. */
  emptyText?: string
}

/**
 * 원고 미리보기. ref로 받은 바깥 div를 scrollToLine(ref.current, n)에 넘기면 n번째 줄로 옮겨 간다.
 * 예: <MarkdownView ref={viewRef} markdown={doc.markdown} findings={doc.findings} />
 */
export const MarkdownView = forwardRef<HTMLDivElement, MarkdownViewProps>(function MarkdownView(
  { markdown, findings, showBoundaries = true, showComments = false, className, emptyText = '아직 원고가 없습니다.' },
  ref,
) {
  const blocks = useMemo(() => parseMarkdown(markdown), [markdown])
  const levels = useMemo(() => lineLevels(findings), [findings])
  const content = useMemo(
    () => renderBlocks(blocks, { showBoundaries, showComments, levels }, 'b'),
    [blocks, showBoundaries, showComments, levels],
  )
  return (
    <div ref={ref} className={`md-view${className ? ` ${className}` : ''}`}>
      {blocks.length === 0 ? <p className="muted">{emptyText}</p> : content}
    </div>
  )
})

/**
 * 원고 n번째 줄(1부터)이 든 요소로 옮겨 가고 잠깐 강조한다. 찾은 요소를 돌려준다.
 * 사실 대조 목록에서 항목을 누를 때 쓴다.
 */
export function scrollToLine(root: HTMLElement | null, line: number): HTMLElement | null {
  if (!root) return null
  let best: HTMLElement | null = null
  let bestLine = -1
  root.querySelectorAll<HTMLElement>('[data-line]').forEach((el) => {
    const l = Number(el.dataset.line)
    // 같은 줄이면 더 안쪽(나중에 나온) 요소 — 표 행·목록 항목 — 를 고른다
    if (l <= line && l >= bestLine) {
      best = el
      bestLine = l
    }
  })
  const el = best as HTMLElement | null
  if (el) {
    el.scrollIntoView({ block: 'center', behavior: 'smooth' })
    el.classList.add('md-flash')
    setTimeout(() => el.classList.remove('md-flash'), 1600)
  }
  return el
}

export default MarkdownView
