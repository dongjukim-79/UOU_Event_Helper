// 통합 왕복 시험용 다리 — Code.gs를 node 하네스에서 한 번 띄워 두고, 파이썬 시험의 httpx 가짜 transport가 관리 요청
// (doPost 본문 원문)을 줄 단위로 넘기면 응답 JSON을 줄 단위로 돌려준다. 참석자 화면 열기·제출도 같은 줄로 한다.
// 요청(한 줄 JSON): {cmd:'init', admin} | {cmd:'post', body:<doPost 본문 문자열>} | {cmd:'open', params}
//   | {cmd:'submit', params, body} (화면을 열고 3.5초 뒤 제출, R8) | {cmd:'advance', ms} | {cmd:'quit'}
// 응답(한 줄 JSON): {ok:true, value} | {ok:false, error}. 시험 전용 — 지어낸 값만, 네트워크를 열지 않는다.
'use strict';
const readline = require('readline');
const { create } = require('./harness');
const fx = require('./fixtures');

let H = null;
const rl = readline.createInterface({ input: process.stdin });
const reply = (x) => process.stdout.write(JSON.stringify(x) + '\n');

rl.on('line', (line) => {
  let req;
  try { req = JSON.parse(line); } catch (e) { return reply({ ok: false, error: 'bad json' }); }
  try {
    if (req.cmd === 'init') { H = create({ props: { ADMIN_KEY: req.admin } }); return reply({ ok: true, value: null }); }
    if (!H) throw new Error('init 먼저');
    if (req.cmd === 'post') return reply({ ok: true, value: H.post(req.body) });
    if (req.cmd === 'open') return reply({ ok: true, value: fx.ctxOf(H.get(req.params)) });
    if (req.cmd === 'submit') {
      const ctx = fx.ctxOf(H.get(req.params));
      if (!ctx) return reply({ ok: true, value: { opened: false } });
      H.clock.advance(3500);
      const payload = Object.assign({ access: ctx.access, kind: ctx.kind, sid: fx.newSid(), rt: ctx.rt, rs: ctx.rs }, req.body);
      return reply({ ok: true, value: H.submit(payload) });
    }
    if (req.cmd === 'advance') { H.clock.advance(req.ms); return reply({ ok: true, value: null }); }
    if (req.cmd === 'png') return reply({ ok: true, value: fx.png(req.w || 240, req.h || 90) });
    if (req.cmd === 'quit') { reply({ ok: true, value: null }); return process.exit(0); }
    throw new Error('모르는 명령');
  } catch (e) {
    reply({ ok: false, error: String((e && e.message) || e) });
  }
});
