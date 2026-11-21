// 로컬 껍데기: script.google.com(바깥) → 샌드박스 iframe → 사용자 iframe 이중 구조를 흉내 낸다(시제품 local-probe/server.js).
// 바깥 = http://localhost:PORT, 안쪽 두 겹 = http://127.0.0.1:PORT (다른 출처). 실행: node server.js [PORT]
// 첫 줄에 {port, e, ew, tok, tokw}를 JSON으로 찍는다. 시험 전용 — 지어낸 값만, 127.0.0.1에만 묶는다.
'use strict';
const http = require('http');
const { create, newToken, tokenHash, personalLink } = require('./harness');

const SANDBOX = 'allow-downloads allow-forms allow-modals allow-popups allow-popups-to-escape-sandbox allow-same-origin allow-scripts';
const ADMIN = newToken(32);
const H = create({ props: { ADMIN_KEY: ADMIN } });
const now = Date.now();
const iso = (ms) => new Date(ms).toISOString();
const E = 'pPage00001', EW = 'pWait00001';
const TOK = { a: newToken(), s: newToken(), k: newToken(), v: newToken() };
const TOKW = { a: newToken() };
const { envelope } = require('./fixtures');
const facts = { title: '가상 연구성과 공유회', when: '2026. 12. 4.(금) 14:00', venue: '가상관 101호', organizer: '가상학과', contact: '가상학과 052-000-0000' };
const common = { under14: false, rate_per_min: 600, google_contact: '가상 개인정보 문의 경로' };
const win = { status: 'open', from: iso(now - 864e5), to: iso(now + 3 * 864e5), purge_by: iso(now + 9 * 864e5), texts: { window: '2026. 12. 1.(화) 09:00 ~ 12. 3.(목) 18:00', purge_by: '2026. 12. 10.(목)' } };
const consent = { collect_until: '2026. 12. 9.(수)', contact_until: '2026. 12. 9.(수)', parking_until: '2026. 12. 9.(수)' };
const post = (e, kind, pg, qs) => { const r = H.post(Object.assign({ key: ADMIN }, envelope(e, kind, pg, facts, common, qs))); if (!r.ok) throw new Error(JSON.stringify(r)); };
post(E, 'apply', Object.assign({}, win, { tokens: { a: tokenHash(TOK.a) }, parking: true, sub_events: ['오찬'], consent }),
  [{ id: 'q1', kind: 'choice', label: '관심 세션', options: ['가', '나'] }]);
post(E, 'sign', Object.assign({}, win, { tokens: { s: tokenHash(TOK.s), k: tokenHash(TOK.k) }, shared: true, kiosk: true, personal: true, link_v: 1, link_exp: iso(now + 864e5), kiosk_idle_sec: 120 }));
post(E, 'survey', Object.assign({}, win, { tokens: { v: tokenHash(TOK.v) }, groups: ['학생', '교직원'] }),
  [{ id: 's1', kind: 'scale5', label: '전반적으로 만족한다', low_reason: true }, { id: 's2', kind: 'scale5', label: '내용이 목적에 맞았다' }, { id: 't1', kind: 'text', label: '좋았던 점' }]);
post(EW, 'apply', Object.assign({}, win, { tokens: { a: tokenHash(TOKW.a) }, capacity: 1, on_full: 'waitlist', consent }));
// 행사 소개(p=i, event-page-design 부록 A-1): EI는 E의 모집에 연결, EC는 닫힌(안내만) 소개
const EI = 'pInfo00001', EC = 'pInfo00002';
const TOKI = { i: newToken(), c: newToken() };
const i1 = (e) => ({
  v: 1, kind_label: '공유회', starts_at: iso(now + 10 * 864e5), ends_at: iso(now + 10 * 864e5 + 3 * 3600e3), co_hosts: ['가상연구소'],
  headline: '가상 연구 결과를 함께 나눕니다', fee: '무료', audience: { text: '교내 구성원', capacity: 40 },
  notices: [{ date: new Date(now + 9 * 3600e3).toISOString().slice(0, 10), text: '가상 알림 — 발표 순서가 바뀌었습니다' }],
  directions: { address: '가상시 가상로 1', map_url: 'https://map.example.com/place/1', parking: '가상 주차장 이용', transit: '가상 버스 1번',
    arrive_by: '13:50까지 도착', bring: '필기구', links: [{ name: '배치도', url: 'https://example.com/plan.pdf' }], etc: '' },
  event_status: '정상', status_note: '',
  apply: { mode: 'webapp', url: 'https://script.google.com/macros/s/AKfycbVIRTUAL/exec?e=' + e + '&p=a&t=' + TOK.a, e,
    window: { from: win.from, to: win.to }, status: 'open', capacity: null, on_full: 'close', text: '' },
});
const i2 = { v: 1, intro: ['가상 공유회에 초대합니다. 가상 연구의 결과를 나눕니다.', '두 번째 문단입니다.'],
  program: [{ start: '14:00', end: '14:10', title: '개회', section: '1부', affiliation: '', topic: '', owner: '' },
            { start: '14:10', end: '14:40', title: '발표', section: '1부', affiliation: '가상기관', topic: '아주 긴 가상 발표 주제가 한 줄을 넘어가도 화면 밖으로 나가지 않아야 합니다', owner: '' }],
  talks: [{ topic: '아주 긴 가상 발표 주제가 한 줄을 넘어가도 화면 밖으로 나가지 않아야 합니다', affiliation: '가상기관', owner: '' }] };
const infoPost = (e, status, tok) => {
  const r = H.post({ key: ADMIN, op: 'config', e, page: 'info', status, settings: {
    fmt: 1, kind: 'info', facts: { title: facts.title, when: facts.when, venue: facts.venue, dept: facts.organizer, contact: facts.contact },
    purge_by: iso(now + 100 * 864e5), visible_until: iso(now + 40 * 864e5), tokens: { i: tokenHash(tok) }, prev: [], rate: 600 },
    info: { i1: i1(E), i2 } });
  if (!r.ok) throw new Error(JSON.stringify(r));
};
infoPost(EI, 'open', TOKI.i);
infoPost(EC, 'closed', TOKI.c);

const SHIM = `<script>
window.google = {script: {run: (function mk(ok, bad){
  const h = {withSuccessHandler: f => mk(f, bad), withFailureHandler: f => mk(ok, f)};
  return new Proxy(h, {get(t, fn){ if (fn in t) return t[fn]; return (...args) => {
    fetch('/run', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({fn, args})})
      .then(r => r.json()).then(j => j.error ? (bad && bad(new Error(j.error))) : (ok && ok(j.value)))
      .catch(e => bad && bad(e)); }; }});
})()}};
</script>`;

function send(res, code, type, body) { res.writeHead(code, { 'content-type': type + '; charset=utf-8', 'cache-control': 'no-store' }); res.end(body); }
const plain = (x) => JSON.parse(JSON.stringify(x));

const server = http.createServer((req, res) => {
  const u = new URL(req.url, `http://${req.headers.host}`);
  const qs = u.search;
  const port = server.address().port;
  if (u.pathname === '/exec') {
    return send(res, 200, 'text/html', `<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>shell</title>
<style>html,body{margin:0;height:100%;overflow:hidden}body{display:flex;flex-direction:column}
#warn{flex:none;font:13px sans-serif;background:#f1f3f4;color:#3c4043;padding:8px 12px;border-bottom:1px solid #dadce0}
#sandboxFrame{flex:1;border:0;width:100%}</style></head><body>
<div id="warn">이 애플리케이션은 Google Apps Script 사용자가 만들었습니다(흉내 낸 배너)</div>
<iframe id="sandboxFrame" sandbox="${SANDBOX}" src="http://127.0.0.1:${port}/frame${qs}"></iframe></body></html>`);
  }
  if (u.pathname === '/frame') {
    return send(res, 200, 'text/html', `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;height:100%;overflow:hidden}
#userHtmlFrame{border:0;width:100%;height:100%;display:block}</style></head><body>
<iframe id="userHtmlFrame" sandbox="${SANDBOX}" src="/user${qs}"></iframe></body></html>`);
  }
  if (u.pathname === '/user') {
    const out = H.get(Object.fromEntries(u.searchParams));
    const html = out.getContent();
    return send(res, 200, 'text/html', html.includes('</head>') ? html.replace('</head>', SHIM + '</head>') : SHIM + html);
  }
  if (u.pathname === '/run' && req.method === 'POST') {
    let b = ''; req.on('data', (c) => (b += c)); req.on('end', () => {
      try {
        const { fn, args } = JSON.parse(b);
        if (fn !== 'submit') throw new Error('Script function not found: ' + fn);   // 화면이 부를 수 있는 함수는 submit 하나
        send(res, 200, 'application/json', JSON.stringify({ value: plain(H.ctx.submit(...args)) }));
      } catch (e) { send(res, 200, 'application/json', JSON.stringify({ error: String(e.message || e) })); }
    });
    return;
  }
  // ---- 시험 조작(로컬 시험 전용) ----
  if (u.pathname === '/t/clock') { H.clock.advance(Number(u.searchParams.get('add') || 0)); return send(res, 200, 'application/json', '{}'); }
  if (u.pathname === '/t/lockfail') { H.lock.failNext = Number(u.searchParams.get('n') || 1); return send(res, 200, 'application/json', '{}'); }
  if (u.pathname === '/t/link') {
    const L = personalLink(ADMIN, { e: E, r: u.searchParams.get('r') || 'a_0123456789ab', expMs: Date.now() + H.clock.offset + 3600e3, v: 1 });
    return send(res, 200, 'application/json', JSON.stringify(L));
  }
  if (u.pathname === '/t/rows') {
    const e = u.searchParams.get('e') || E;
    const out = {};
    for (const p of ['a_', 's_', 'v_']) out[p] = H.rows(p, e);
    return send(res, 200, 'application/json', JSON.stringify(out));
  }
  send(res, 404, 'text/plain', 'not found');
});
server.listen(Number(process.argv[2] || 0), '127.0.0.1', () => {
  process.stdout.write(JSON.stringify({ port: server.address().port, e: E, ew: EW, tok: TOK, tokw: TOKW, ei: EI, ec: EC, toki: TOKI }) + '\n');
});
