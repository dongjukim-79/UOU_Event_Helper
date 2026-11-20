// 통합 왕복 시험용 다리 — 요청함 Code.gs를 node 하네스에서 한 번 띄워 두고, 파이썬 시험의 httpx 가짜 transport가
// doPost 본문 원문을 줄 단위로 넘기면 응답 JSON 원문을 줄 단위로 돌려준다(5단계 tests/gas/bridge.js 본보기).
// 요청(한 줄 JSON): {cmd:'init', admin} | {cmd:'post', body} | {cmd:'advance', ms} | {cmd:'rows', tab?}
//   | {cmd:'lockfail', n} | {cmd:'quit'}
// 응답(한 줄 JSON): {ok:true, value} | {ok:false, error}. 시험 전용 — 지어낸 값만, 네트워크를 열지 않는다.
'use strict';
const readline = require('readline');
const { create } = require('./harness');

let H = null;
const rl = readline.createInterface({ input: process.stdin });
const reply = (x) => process.stdout.write(JSON.stringify(x) + '\n');

rl.on('line', (line) => {
  let req;
  try { req = JSON.parse(line); } catch (e) { return reply({ ok: false, error: 'bad json' }); }
  try {
    if (req.cmd === 'init') { H = create({ props: req.admin ? { ADMIN_KEY: req.admin } : {} }); return reply({ ok: true, value: null }); }
    if (!H) throw new Error('init 먼저');
    if (req.cmd === 'post') return reply({ ok: true, value: H.raw(req.body, req.parameter) });
    if (req.cmd === 'advance') { H.clock.advance(req.ms); return reply({ ok: true, value: null }); }
    if (req.cmd === 'rows') return reply({ ok: true, value: H.rows(req.tab) });
    if (req.cmd === 'lockfail') { H.lock.failNext = req.n || 1; return reply({ ok: true, value: null }); }
    if (req.cmd === 'quit') { reply({ ok: true, value: null }); return process.exit(0); }
    throw new Error('모르는 명령');
  } catch (e) {
    reply({ ok: false, error: String((e && e.message) || e) });
  }
});
