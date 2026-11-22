// 설정 'Claude 데스크톱 연결(MCP)' 카드의 순수 계산(node:test로 시험한다 — tests/mcpcard.test.mjs).
export type Level = 'off' | 'read' | 'brief' | 'write'

/** 데스크톱 등록 문구가 '읽기 전용'인지 '초안 포함'인지 — 이 둘 사이를 넘나들면 등록을 다시 해야 한다. */
export function bridgeClass(level: Level): 'none' | 'read' | 'draft' {
  if (level === 'off') return 'none'
  return level === 'read' ? 'read' : 'draft'
}

/** 범위를 바꿨을 때 데스크톱 등록을 다시 해야 하는가(끄기로 바꾸거나 같은 묶음 안에서 바꾸면 필요 없다). */
export function needsReRegister(before: Level, after: Level): boolean {
  const a = bridgeClass(before)
  const b = bridgeClass(after)
  if (b === 'none' || a === b) return false
  return a === 'read' || b === 'read' || a === 'none'
}

/** 설정 파일에 'mcpServers'가 없고 다른 설정만 있을 때 맨 앞에 넣을 묶음(항목을 감싼 꼴). */
export function serversBlock(entry: string): string {
  return `  "mcpServers": {\n${entry}\n  },`
}

