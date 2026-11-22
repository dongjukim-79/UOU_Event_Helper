// 설정 'Claude 데스크톱 연결(MCP)' 카드의 순수 계산 시험(node:test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/pages/mcpCardLogic.ts'

test('읽기만과 그 위 사이를 넘나들 때만 다시 등록', () => {
  assert.equal(L.needsReRegister('read', 'write'), true)
  assert.equal(L.needsReRegister('write', 'read'), true)
  assert.equal(L.needsReRegister('read', 'brief'), true)
  assert.equal(L.needsReRegister('brief', 'write'), false)
  assert.equal(L.needsReRegister('write', 'brief'), false)
  assert.equal(L.needsReRegister('write', 'off'), false)
  assert.equal(L.needsReRegister('read', 'off'), false)
  assert.equal(L.needsReRegister('off', 'read'), true)
  assert.equal(L.needsReRegister('off', 'write'), true)
})

test('mcpServers 묶음은 항목을 감싸고 끝에 쉼표', () => {
  const entry = '    "uou-event-helper": {\n      "command": "x"\n    }'
  const block = L.serversBlock(entry)
  assert.ok(block.startsWith('  "mcpServers": {\n'))
  assert.ok(block.endsWith('\n  },'))
  // 바깥 괄호로 감싸 다른 설정과 함께 두면 올바른 JSON이 된다
  const file = `{\n${block}\n  "other": 1\n}`
  assert.deepEqual(JSON.parse(file), { mcpServers: { 'uou-event-helper': { command: 'x' } }, other: 1 })
})
