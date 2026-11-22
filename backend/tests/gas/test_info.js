// 행사 소개(p=i, docs/event-page-design.md 6장·부록 A): op=config info 검사·크기, 접근 판정 순서, applyState_가 모집과
// 같은 결과, 닫기·정리 작업의 i1·i2 삭제, export·purge 거절, Page.html infoState(2-2 표)·applyInfoState·강조색 대비.
// 지어낸 값만 쓴다.
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const fx = require('./fixtures');
const { GAS } = require('./harness');

const IE = 'pInfo00001';
const GENERIC = '링크가 올바르지 않습니다';
const H1 = 3600e3;
const WEBAPP = 'https://script.google.com/macros/s/AKfycbVIRTUAL/exec';

function i1Of(F, o = {}) {
  const now = F.now;
  return Object.assign({
    v: 1, kind_label: '공유회', starts_at: fx.iso(now + 10 * fx.H24), ends_at: fx.iso(now + 10 * fx.H24 + 3 * H1),
    co_hosts: ['가상연구소'], headline: '가상 연구 결과를 함께 나눕니다', fee: '무료',
    audience: { text: '교내 구성원', capacity: 40 },
    notices: [{ date: '2026-11-20', text: '가상 알림 한 줄' }],
    directions: { address: '가상시 가상로 1', map_url: 'https://map.example.com/place/1', parking: '가상 주차장', transit: '가상 버스 1번',
      arrive_by: '13:50까지 도착', bring: '필기구', links: [{ name: '배치도', url: 'https://example.com/plan.pdf' }], etc: '' },
    event_status: '정상', status_note: '',
    apply: { mode: 'webapp', url: WEBAPP + '?e=' + F.e + '&p=a&t=' + F.tok.a, e: F.e,
      window: { from: fx.iso(now - fx.H24), to: fx.iso(now + fx.H24) }, status: 'open', capacity: 40, on_full: 'close', text: '' },
  }, o);
}
function i2Of(o = {}) {
  return Object.assign({
    v: 1, intro: ['가상 공유회에 초대합니다.', '두 번째 문단입니다.'],
    program: [{ start: '14:00', end: '14:10', title: '개회', section: '1부', affiliation: '', topic: '', owner: '' },
              { start: '14:10', end: '14:40', title: '발표', section: '1부', affiliation: '가상기관', topic: '가상 주제', owner: '' }],
    talks: [{ topic: '가상 주제', affiliation: '가상기관', owner: '' }],
  }, o);
}
// 소개 설정 본문(부록 A-1). x: {status, purge_by, visible_until, i1, i2, settings(덮어쓰기)}
function infoBody(F, x = {}) {
  const now = F.now;
  return {
    op: 'config', e: x.e || IE, page: 'info', status: x.status || 'open',
    settings: Object.assign({
      fmt: 1, kind: 'info',
      facts: { title: fx.FACTS.title, when: fx.FACTS.when, venue: fx.FACTS.venue, dept: fx.FACTS.organizer, contact: fx.FACTS.contact },
      purge_by: x.purge_by || fx.iso(now + 100 * fx.H24), visible_until: x.visible_until || fx.iso(now + 40 * fx.H24),
      tokens: { i: fx.tokenHash(F.tok.i) }, prev: [], rate: 600,
    }, x.settings || {}),
    info: { i1: x.i1 === undefined ? i1Of(F) : x.i1, i2: x.i2 === undefined ? i2Of() : x.i2 },
  };
}
function setup(o = {}) {
  const F = fx.setup(Object.assign({ kinds: ['apply'] }, o));
  F.tok.i = fx.newToken();
  F.info = (x) => F.post(infoBody(F, x));
  F.openInfo = (params) => F.H.get(Object.assign({ e: IE, p: 'i', t: F.tok.i }, params || {}));
  F.infoCtx = (params) => fx.ctxOf(F.openInfo(params));
  if (o.info !== false) {
    const r = F.info(o.info || {});
    if (!r.ok) throw new Error('소개 설정 실패 ' + JSON.stringify(r));
  }
  return F;
}
const field = (F, x) => { const r = F.info(x); return r.ok ? 'ok' : r.code + ':' + r.field; };

// ---- Page.html 조각(부록 A-3) -----------------------------------------------------------------------------
const PAGE = fs.readFileSync(path.join(GAS, 'Page.html'), 'utf8');
function cut(start, end) {
  const a = PAGE.indexOf(start), b = PAGE.indexOf(end);
  assert.ok(a >= 0 && b > a, start);
  return PAGE.slice(a + start.length, b);
}
// 바깥 함수 없이 새 vm에서 돌린다 — 조각이 순수함을 함께 확인한다
function infoFns() {
  const box = vm.createContext({ Date, Math, String, Number, isNaN });
  vm.runInContext(cut('// info-js:start', '// info-js:end'), box);
  return box;
}
// renderInfo 둘레의 .ics·신청 기간 함수(F 전역만 씀) — Python build_ics·window_text와 맞추는 데 쓴다
function icsFns(F) {
  const box = vm.createContext({ Date, Math, String, Number, isNaN, F });
  vm.runInContext(cut('function infoDateText', 'function infoGcal').replace(/^/, 'function infoDateText'), box);
  return box;
}
// applyInfoState가 쓰는 만큼만 흉내 낸 문서
function fakeDoc(ids) {
  const mk = (id, tag, kids = {}) => ({
    id, tagName: tag, hidden: false, textContent: '', attrs: {}, kids,
    setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; },
    querySelector(sel) { return this.kids[sel] || null; },
  });
  const nodes = {};
  for (const [id, tag] of Object.entries(ids)) nodes[id] = mk(id, tag);
  if (nodes['info-cta-mid']) nodes['info-cta-mid'].kids = { a: mk('', 'A') };
  if (nodes['info-cta-bar']) nodes['info-cta-bar'].kids = { a: mk('', 'A'), '.ip-bar-badge': mk('', 'SPAN') };
  if (nodes['info-apply-line']) nodes['info-apply-line'].kids = { '.ip-v': mk('', 'DIV') };
  if (nodes['info-window']) nodes['info-window'].kids = { '.ip-k': mk('', 'DIV'), '.ip-v': mk('', 'DIV') };
  const whens = [mk('', 'DIV'), mk('', 'DIV')];
  return { nodes, whens, getElementById: (id) => nodes[id] || null, querySelectorAll: (sel) => (sel === '.info-when' ? whens : []) };
}
const ALL_IDS = { 'info-full': 'DIV', 'info-ended': 'DIV', 'info-badge': 'SPAN', 'info-banner': 'P', 'info-when': 'P', 'info-cal': 'DIV',
  'info-cta-hero': 'A', 'info-cta-mid': 'SECTION', 'info-cta-bar': 'DIV', 'info-apply-line': 'DIV', 'info-window': 'DIV' };

// 대비(WCAG 2.x 상대 휘도)
function lum(hex) {
  let v = hex.replace('#', '');
  if (v.length === 3) v = v.split('').map((c) => c + c).join('');
  const c = [0, 2, 4].map((i) => parseInt(v.slice(i, i + 2), 16) / 255).map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

module.exports = (t) => {
  // ============================================================== op=config (부록 A-1)
  t('소개 config: ev.pages.info·ev.facts·i1·i2로 나눠 쓰고 각 크기를 돌려줌', () => {
    const F = setup();
    const ev = JSON.parse(F.H.props.get('ev:' + IE));
    assert.deepStrictEqual(Object.keys(ev.pages), ['info']);
    const pg = ev.pages.info;
    assert.deepStrictEqual(Object.keys(pg).sort(), ['purge_by', 'status', 'texts', 'tokens', 'visible_until']);
    assert.strictEqual(pg.status, 'open');
    assert.deepStrictEqual(pg.texts, { window: '' });
    assert.deepStrictEqual(pg.tokens, { i: { h: fx.tokenHash(F.tok.i), prev: [] } });
    assert.strictEqual(ev.facts.title, fx.FACTS.title);
    assert.strictEqual(ev.facts.organizer, fx.FACTS.organizer);
    const i1 = JSON.parse(F.H.props.get('i1:' + IE)), i2 = JSON.parse(F.H.props.get('i2:' + IE));
    assert.strictEqual(i1.apply.e, F.e);
    assert.strictEqual(i1.directions.links[0].url, 'https://example.com/plan.pdf');
    assert.deepStrictEqual(i2.intro, ['가상 공유회에 초대합니다.', '두 번째 문단입니다.']);
    const r = F.info();
    assert.deepStrictEqual(Object.keys(r.bytes).sort(), ['ev', 'i1', 'i2']);
    assert.ok(r.bytes.i1 > 0 && r.bytes.i2 > 0 && r.ok && r.page === 'info');
    assert.ok(!F.H.props.has('q:' + IE + ':info'), '문항 속성 없음');
  });

  t('소개 config: 칸 모양·글자 상한(contracts 모델과 같음)·필수 칸을 bad_request(칸 경로)로 거부', () => {
    const F = setup();
    const i1 = (o) => ({ i1: i1Of(F, o) });
    assert.strictEqual(field(F, i1({ headline: '가'.repeat(80) })), 'ok');
    assert.strictEqual(field(F, i1({ headline: '가'.repeat(81) })), 'bad_request:info.i1.headline');
    assert.strictEqual(field(F, i1({ fee: '가'.repeat(41) })), 'bad_request:info.i1.fee');
    assert.strictEqual(field(F, i1({ status_note: '가'.repeat(81) })), 'bad_request:info.i1.status_note');
    assert.strictEqual(field(F, i1({ event_status: '보류' })), 'bad_request:info.i1.event_status');
    assert.strictEqual(field(F, i1({ notices: Array(6).fill({ date: '2026-11-20', text: '가' }) })), 'bad_request:info.i1.notices');
    assert.strictEqual(field(F, i1({ notices: [{ date: '2026/11/20', text: '가' }] })), 'bad_request:info.i1.notices.date');
    assert.strictEqual(field(F, i1({ notices: [{ date: '2026-11-20', text: '가'.repeat(121) }] })), 'bad_request:info.i1.notices.text');
    const d = i1Of(F).directions;
    assert.strictEqual(field(F, i1({ directions: Object.assign({}, d, { address: '가'.repeat(101) }) })), 'bad_request:info.i1.directions.address');
    assert.strictEqual(field(F, i1({ directions: Object.assign({}, d, { etc: '가'.repeat(301) }) })), 'bad_request:info.i1.directions.etc');
    assert.strictEqual(field(F, i1({ directions: Object.assign({}, d, { links: Array(6).fill(d.links[0]) }) })), 'bad_request:info.i1.directions.links');
    assert.strictEqual(field(F, i1({ starts_at: 'x' })), 'bad_request:info.i1.starts_at');
    assert.strictEqual(field(F, i1({ ends_at: fx.iso(F.now) })), 'bad_request:info.i1.ends_at', '종료가 시작보다 빠름');
    assert.strictEqual(field(F, i1({ v: 2 })), 'bad_request:info.i1.v');
    assert.strictEqual(field(F, { i1: null }), 'bad_request:info.i1');
    assert.strictEqual(field(F, { i2: i2Of({ intro: ['가'.repeat(700), '나'.repeat(501)] }) }), 'bad_request:info.i2.intro', '소개글 합계 1,200자');
    assert.strictEqual(field(F, { i2: i2Of({ intro: ['가'.repeat(600), '나'.repeat(600)] }) }), 'ok');
    assert.strictEqual(field(F, { i2: i2Of({ program: [{ start: '25:00', title: '가' }] }) }), 'bad_request:info.i2.program.start');
    assert.strictEqual(field(F, { i2: i2Of({ program: [{ start: '14:00', title: '' }] }) }), 'bad_request:info.i2.program.title');
    const ap = i1Of(F).apply;
    assert.strictEqual(field(F, i1({ apply: Object.assign({}, ap, { mode: 'other' }) })), 'bad_request:info.i1.apply.mode');
    assert.strictEqual(field(F, i1({ apply: Object.assign({}, ap, { e: 'bad' }) })), 'bad_request:info.i1.apply.e');
    assert.strictEqual(field(F, i1({ apply: Object.assign({}, ap, { status: 'gone' }) })), 'bad_request:info.i1.apply.status');
    assert.strictEqual(field(F, i1({ apply: { mode: 'none', url: '', text: '전화로 신청' } })), 'ok');
    assert.strictEqual(field(F, { settings: { tokens: {} } }), 'bad_request:settings.tokens.i');
    assert.strictEqual(field(F, { visible_until: fx.iso(F.now + 200 * fx.H24) }), 'bad_request:settings.visible_until', 'visible_until ≤ purge_by');
    assert.strictEqual(F.post(Object.assign(infoBody(F), { page: 'infox' })).field, 'page');
    assert.strictEqual(F.post(Object.assign(infoBody(F), { settings: Object.assign(infoBody(F).settings, { kind: 'apply' }) })).field, 'page');
  });

  t('소개 config: 주소 칸은 https만(javascript:·data:·http:·빈칸 거부, 필수 칸)', () => {
    const F = setup();
    const d = i1Of(F).directions, ap = i1Of(F).apply;
    for (const bad of ['javascript:alert(1)', 'data:text/html,<b>x</b>', 'http://example.com', ' https://exa mple.com', 'https://a"b']) {
      assert.strictEqual(field(F, { i1: i1Of(F, { directions: Object.assign({}, d, { map_url: bad }) }) }), 'bad_request:info.i1.directions.map_url', bad);
      assert.strictEqual(field(F, { i1: i1Of(F, { directions: Object.assign({}, d, { links: [{ name: '가', url: bad }] }) }) }), 'bad_request:info.i1.directions.links.url', bad);
      assert.strictEqual(field(F, { i1: i1Of(F, { apply: Object.assign({}, ap, { url: bad }) }) }), 'bad_request:info.i1.apply.url', bad);
    }
    assert.strictEqual(field(F, { i1: i1Of(F, { apply: Object.assign({}, ap, { url: '' }) }) }), 'bad_request:info.i1.apply.url', '모집 연결이면 주소 필수');
    assert.strictEqual(field(F, { i1: i1Of(F, { apply: { mode: 'external', url: '' } }) }), 'bad_request:info.i1.apply.url');
    assert.strictEqual(field(F, { i1: i1Of(F, { apply: { mode: 'external', url: 'https://forms.example.com/x' } }) }), 'ok');
    assert.strictEqual(field(F, { i1: i1Of(F, { directions: Object.assign({}, d, { map_url: '' }) }) }), 'ok', '지도 주소는 선택');
    const i1 = JSON.parse(F.H.props.get('i1:' + IE));
    assert.strictEqual(i1.directions.map_url, '');
  });

  t('소개 config: ev·i1·i2 각 8,500바이트 상한(too_large, 아무것도 쓰지 않음)', () => {
    const F = setup();
    const before = F.H.props.get('i2:' + IE);
    const big = Array.from({ length: 40 }, (_, i) => ({ start: '14:00', title: '가'.repeat(120), section: '나'.repeat(60), affiliation: '', topic: '', owner: '' }));
    const r = F.info({ i2: i2Of({ program: big }) });
    assert.deepStrictEqual([r.ok, r.code, r.prop, r.max], [false, 'too_large', 'i2', 8500]);
    assert.ok(r.bytes > 8500);
    assert.strictEqual(F.H.props.get('i2:' + IE), before, '옛 값 그대로');
    // i1을 크게(상한 안 칸들을 꽉 채움): 웹 앱 상한을 넘기면 i1로 거부
    F.H.ctx.INFO_LIMITS.notice = 3000;
    const r1 = F.info({ i1: i1Of(F, { notices: Array.from({ length: 5 }, () => ({ date: '2026-11-20', text: '가'.repeat(2000) })) }) });
    assert.deepStrictEqual([r1.ok, r1.code, r1.prop], [false, 'too_large', 'i1']);
  });

  t('소개 config: 전체 할당(500KB)은 같은 행사의 옛 i1·i2를 빼고 잼 — 다시 올리기는 덮어쓰기분만', () => {
    const F = setup();
    const total = () => [...F.H.props].reduce((a, [k, v]) => a + Buffer.byteLength(k) + Buffer.byteLength(v), 0);
    let n = 0;
    while (total() < 500 * 1024 - 3500) F.H.props.set('zz:' + (n++), 'x'.repeat(1000));   // 가짜 남의 몫(할당 직전까지)
    assert.ok(F.info().ok, '같은 크기 다시 올리기는 통과');
    const r = F.info({ e: 'pInfo00002' });
    assert.deepStrictEqual([r.ok, r.code], [false, 'quota'], '새 행사는 남은 공간이 모자라 거부');
    assert.ok(!F.H.props.has('i1:pInfo00002') && !F.H.props.has('ev:pInfo00002'));
    assert.strictEqual(F.post({ op: 'ping' }).prop_full, true);
  });

  t('소개 config: status closed로 올리면 i2를 쓰지 않음(안내만)', () => {
    const F = setup();
    assert.ok(F.info({ status: 'closed' }).ok);
    assert.ok(F.H.props.has('i1:' + IE) && !F.H.props.has('i2:' + IE));
    assert.strictEqual(F.infoCtx().info.ended, true);
  });

  // ============================================================== 접근 판정(6-2)
  t('6-2 p=i 판정 1: 토큰 틀림·다른 종류 토큰·없음은 단일 오류 화면(행사명 없음)', () => {
    const F = setup();
    const bad = [{ e: IE, p: 'i' }, { e: IE, p: 'i', t: F.tok.a }, { e: IE, p: 'i', t: F.tok.i.slice(0, -1) + (F.tok.i.slice(-1) === 'A' ? 'B' : 'A') },
      { e: IE, p: 'a', t: F.tok.i }, { e: F.e, p: 'i', t: F.tok.i }];
    const pages = bad.map((p) => F.H.get(p).getContent());
    pages.forEach((h) => { assert.ok(h.includes(GENERIC)); assert.ok(!h.includes(fx.FACTS.title)); });
    assert.strictEqual(new Set(pages).size, 1);
  });

  t('6-2 p=i 판정 2: purge_by 지남·i1 없음·draft는 단일 오류 화면(지워진 뒤와 같음)', () => {
    const F = setup({ info: { purge_by: fx.iso(Date.now() + H1), visible_until: fx.iso(Date.now() + 0.5 * H1) } });
    const ok = F.openInfo().getContent();
    assert.ok(ok.includes('"kind":"info"'));
    F.H.clock.advance(2 * H1);
    F.H.lock.failNext = 99;                                            // 게으른 만료가 못 돌아도 판정이 막는다
    const h = F.openInfo().getContent();
    F.H.lock.failNext = 0;
    assert.ok(h.includes(GENERIC) && !h.includes(fx.FACTS.title));
    const G = setup();
    G.H.props.delete('i1:' + IE);
    assert.ok(G.openInfo().getContent().includes(GENERIC));
    const D = setup({ info: { status: 'draft' } });
    const hd = D.openInfo().getContent();
    assert.ok(hd.includes(GENERIC) && !hd.includes(fx.FACTS.title));
  });

  t('6-2 p=i 판정 3: closed·visible_until 지남은 안내만 맥락({ended, event_status, kind_label, ends_at}만)', () => {
    const F = setup({ info: { visible_until: fx.iso(Date.now() + H1), i1: undefined } });
    F.H.clock.advance(2 * H1);
    const c = F.infoCtx();
    const stored = JSON.parse(F.H.props.get('i1:' + IE));
    assert.deepStrictEqual(c.info, { ended: true, event_status: '정상', kind_label: '공유회', ends_at: stored.ends_at });
    assert.deepStrictEqual(Object.keys(c).sort(), ['facts', 'info', 'kind', 'label', 'p', 'test']);
    assert.strictEqual(c.test, false);
    const G = setup({ info: { status: 'test' } });
    assert.ok(G.post({ op: 'close', e: IE, kind: 'info' }).ok);
    const g = G.infoCtx();
    assert.strictEqual(g.info.ended, true);
    assert.strictEqual(g.test, false, '닫힌 시험 페이지는 띠 없이 안내만');
    const html = G.openInfo().getContent();
    assert.ok(!html.includes('가상 공유회에 초대합니다'), '소개글이 화면에 없음');
  });

  t('6-2 p=i 판정 4·5: test면 test 띠, open이면 전체 맥락(I1+I2 + ended·apply_state·now), 제목은 행사명 — 안내', () => {
    const F = setup({ info: { status: 'test' } });
    const c = F.infoCtx();
    assert.strictEqual(c.test, true);
    assert.deepStrictEqual(Object.keys(c).sort(), ['facts', 'info', 'kind', 'label', 'p', 'test']);
    assert.deepStrictEqual([c.kind, c.p, c.label], ['info', 'i', '안내']);
    const keys = Object.keys(c.info).sort();
    const want = [...new Set(Object.keys(i1Of(F)).concat(Object.keys(i2Of()), ['ended', 'apply_state', 'now']))].sort();
    assert.deepStrictEqual(keys, want);
    assert.strictEqual(c.info.ended, false);
    assert.strictEqual(c.info.apply_state, 'open');
    assert.ok(!isNaN(Date.parse(c.info.now)));
    assert.ok(!('access' in c) && !('rt' in c), '제출 서명·접근 값 없음(응답을 받지 않음)');
    assert.ok(F.info({ status: 'open' }).ok);
    assert.strictEqual(F.infoCtx().test, false);
    assert.strictEqual(F.openInfo()._title, fx.FACTS.title + ' — 안내');
  });

  t('6-2 p=i: 소개 주소로는 제출할 수 없음(submit invalid, 행 없음)', () => {
    const F = setup();
    F.H.clock.advance(3500);
    const r = F.H.submit({ access: { e: IE, p: 'i', t: F.tok.i }, kind: 'info', sid: fx.newSid(), rt: '1', rs: 'x', fields: {} });
    assert.strictEqual(r.code, 'invalid');
    assert.strictEqual(F.H.sheets.size, 0);
  });

  t('6-6 p=i 토큰 회전: op=rotate access i 그대로(옛 토큰은 유예 동안만)', () => {
    const F = setup();
    const old = F.tok.i, neu = fx.newToken();
    const r = F.post({ op: 'rotate', e: IE, access: 'i', hash: fx.tokenHash(neu), grace_hours: 24 });
    assert.ok(r.ok, JSON.stringify(r));
    assert.ok(F.infoCtx({ t: neu }));
    assert.ok(F.infoCtx({ t: old }), '유예 중');
    F.H.clock.advance(25 * H1);
    assert.ok(F.openInfo({ t: old }).getContent().includes(GENERIC));
  });

  // ============================================================== applyState_ (6-5, 부록 A-2)
  const state = (F) => F.infoCtx().info.apply_state;
  const applyCtx = (F) => fx.open(F, 'a');

  t('6-5 applyState_: 모집 중 → open, 정원 참(on_full close) → full — 모집 화면 full 안내와 같은 판정', () => {
    const F = setup({ apply: { capacity: 1 } });
    assert.strictEqual(state(F), 'open');
    assert.strictEqual(applyCtx(F).apply.full, false);
    assert.strictEqual(fx.apply(F).code, 'ok');
    assert.strictEqual(state(F), 'full');
    assert.strictEqual(applyCtx(F).apply.full, true);
    assert.strictEqual(F.H.ctx.applyState_(JSON.parse(F.H.props.get('ev:' + F.e)), JSON.parse(F.H.props.get('ev:' + F.e)).pages.apply, new (F.H.ctx.Date)()), 'full');
  });

  t('6-5 applyState_: 정원 참 + on_full waitlist → waitlist(모집 화면은 full 아님)', () => {
    const F = setup({ apply: { capacity: 1, on_full: 'waitlist' } });
    fx.apply(F);
    assert.strictEqual(state(F), 'waitlist');
    assert.strictEqual(applyCtx(F).apply.full, false);
  });

  t('6-5 applyState_: under14·purge_by 지남·closed·창 뒤 → closed, draft·test·창 전 → before (모집 access_와 같은 순서)', () => {
    const cases = [
      [{ common: { under14: true } }, 'closed', 'under14'],
      [{ apply: { status: 'closed' } }, 'closed', 'closed'],
      [{ apply: { status: 'draft' } }, 'before', 'not_open'],
      [{ apply: { status: 'test' } }, 'before', null],
      [{ apply: { from: fx.iso(Date.now() + fx.H24), to: fx.iso(Date.now() + 2 * fx.H24) } }, 'before', 'not_open'],
      [{ apply: { from: fx.iso(Date.now() - 2 * fx.H24), to: fx.iso(Date.now() - fx.H24) } }, 'closed', 'closed'],
    ];
    for (const [o, want, deny] of cases) {
      const F = setup(o);
      assert.strictEqual(state(F), want, JSON.stringify(o));
      const v = F.H.ctx.access_({ e: F.e, p: 'a', t: F.tok.a }, new (F.H.ctx.Date)());
      if (deny) assert.strictEqual(v.code, deny, JSON.stringify(o)); else assert.ok(v.ok && v.test);
    }
    // 삭제 기한 지남(게으른 만료가 아직 못 지운 때)
    const P = setup({ apply: { purge_by: fx.iso(Date.now() + H1) } });
    P.H.clock.advance(2 * H1);
    P.H.lock.failNext = 99;
    assert.strictEqual(P.H.ctx.infoApplyState_(JSON.parse(P.H.props.get('i1:' + IE)).apply, new (P.H.ctx.Date)()), 'closed');
    assert.strictEqual(P.H.ctx.access_({ e: P.e, p: 'a', t: P.tok.a }, new (P.H.ctx.Date)()).code, 'closed');
  });

  t('6-5 applyState_: 모집 설정이 지워진 뒤에는 i1 창 사본으로(지났거나 없으면 closed, 신청 방법 줄로 안 넘어감)', () => {
    const F = setup();
    F.H.ctx.dropKind_(F.e, 'apply');
    assert.ok(!F.H.props.has('ev:' + F.e));
    assert.strictEqual(state(F), 'open', '사본 창 안');
    const now = new (F.H.ctx.Date)();
    const A = JSON.parse(F.H.props.get('i1:' + IE)).apply;
    const st = (o) => F.H.ctx.infoApplyState_(Object.assign({}, A, o), now);
    assert.strictEqual(st({ window: { from: null, to: fx.iso(Date.now() - 1000) } }), 'closed');
    assert.strictEqual(st({ window: { from: null, to: null } }), 'closed', '사본 없음');
    assert.strictEqual(st({ window: { from: fx.iso(Date.now() + H1), to: fx.iso(Date.now() + 2 * H1) } }), 'before');
    assert.strictEqual(st({ status: 'closed' }), 'closed');
    assert.strictEqual(st({ mode: 'external', url: 'https://forms.example.com/x' }), null, '외부 주소는 null');
    assert.strictEqual(st({ mode: 'none' }), null, '연결 없음은 null');
  });

  // ============================================================== 닫기·정리(6-3)
  t('6-3 op=close info: status closed + i2 삭제, i1은 남음(안내만)', () => {
    const F = setup();
    const r = F.post({ op: 'close', e: IE, kind: 'info' });
    assert.deepStrictEqual(r, { ok: true, e: IE, kind: 'info', status: 'closed' });
    assert.ok(F.H.props.has('i1:' + IE) && !F.H.props.has('i2:' + IE));
    assert.strictEqual(JSON.parse(F.H.props.get('ev:' + IE)).pages.info.status, 'closed');
    assert.strictEqual(F.post({ op: 'close', e: IE, kind: 'nope' }).code, 'bad_request');
    assert.strictEqual(F.post({ op: 'close', e: 'pInfo00009', kind: 'info' }).code, 'not_found');
  });

  t('6-3 visible_until 지남: 화면을 열 때·게으른 만료·트리거에서 i2를 지움(i1·설정은 남음)', () => {
    const F = setup({ info: { visible_until: fx.iso(Date.now() + H1) } });
    F.H.clock.advance(2 * H1);
    F.H.lock.failNext = 99;                                            // expireOne_가 잠금을 못 얻어도 doGet이 지운다
    F.openInfo();
    F.H.lock.failNext = 0;
    assert.ok(!F.H.props.has('i2:' + IE) && F.H.props.has('i1:' + IE));
    const G = setup({ info: { visible_until: fx.iso(Date.now() + H1) } });
    G.H.clock.advance(2 * H1);
    G.post({ op: 'ping' });                                            // 관리 요청의 게으른 만료
    assert.ok(!G.H.props.has('i2:' + IE) && G.H.props.has('i1:' + IE) && G.H.props.has('ev:' + IE));
    const T = setup({ info: { visible_until: fx.iso(Date.now() + H1) } });
    T.H.clock.advance(2 * H1);
    T.H.ctx.purgeExpired();
    assert.ok(!T.H.props.has('i2:' + IE) && T.H.props.has('i1:' + IE));
    assert.ok(!T.H.props.has('log:' + IE), '안내만 전환은 삭제 기록이 아님');
  });

  t('6-3 info purge_by 지남: 게으른 만료·트리거가 i1·i2·pages.info(소개만 있으면 ev까지)를 지우고 값 없는 기록', () => {
    const F = setup({ info: { purge_by: fx.iso(Date.now() + H1), visible_until: fx.iso(Date.now() + 0.5 * H1) } });
    F.H.clock.advance(2 * H1);
    assert.strictEqual(F.H.ctx.purgeExpired(), 1);
    assert.deepStrictEqual([...F.H.props.keys()].filter((k) => k.includes(IE)), ['log:' + IE]);
    const log = JSON.parse(F.H.props.get('log:' + IE));
    assert.deepStrictEqual(log.items.map((x) => [x.kind, x.deleted, x.trigger]), [['info', 0, 'expired']]);
    assert.ok(F.H.props.has('ev:' + F.e), '모집 행사는 그대로');
    const G = setup({ info: { purge_by: fx.iso(Date.now() + H1), visible_until: fx.iso(Date.now() + 0.5 * H1) } });
    G.H.clock.advance(2 * H1);
    G.post({ op: 'ping' });
    assert.ok(!G.H.props.has('i1:' + IE) && !G.H.props.has('ev:' + IE));
    assert.strictEqual(JSON.parse(G.H.props.get('log:' + IE)).items[0].trigger, 'lazy');
  });

  t('6-3 dropKind_ info: 같은 e에 다른 종류가 있으면 pages.info·i1·i2만 지움', () => {
    const F = setup({ info: false });
    assert.ok(F.post(infoBody(F, { e: F.e })).ok, '모집과 같은 e에도 올릴 수 있음');
    F.H.ctx.dropKind_(F.e, 'info');
    const ev = JSON.parse(F.H.props.get('ev:' + F.e));
    assert.deepStrictEqual(Object.keys(ev.pages), ['apply']);
    assert.ok(!F.H.props.has('i1:' + F.e) && !F.H.props.has('i2:' + F.e));
    assert.ok(F.H.props.has('q:' + F.e + ':apply'));
  });

  // ============================================================== 응답 경로(부록 A-1)
  t('부록 A-1 export·purge(rids)는 info를 bad_request로 거절, purge all(kind info)은 지움, count는 info 0', () => {
    const F = setup();
    assert.strictEqual(F.post({ op: 'export', e: IE, kind: 'info' }).code, 'bad_request');
    assert.strictEqual(F.post({ op: 'purge', e: IE, kind: 'info', rids: ['A'.repeat(22)] }).code, 'bad_request');
    const c = F.post({ op: 'count', e: IE });
    assert.strictEqual(c.counts.info, 0);
    assert.deepStrictEqual([c.counts.apply, c.counts.sign, c.counts.survey], [0, 0, 0]);
    assert.strictEqual(c.pages.info.status, 'open');
    assert.ok(!('info' in F.post({ op: 'count', e: F.e }).counts), '소개가 없는 행사에는 info 칸 없음');
    const r = F.post({ op: 'purge', e: IE, kind: 'info', all: true, confirm: 'DELETE ' + IE });
    assert.deepStrictEqual(r, { ok: true, e: IE, deleted: { info: 0 }, remaining: 0 });
    assert.ok(!F.H.props.has('ev:' + IE) && !F.H.props.has('i1:' + IE));
    const G = setup();
    const g = G.post({ op: 'purge', e: IE, all: true, confirm: 'DELETE ' + IE });
    assert.deepStrictEqual(g.deleted, { apply: 0, sign: 0, survey: 0, info: 0 });
    assert.ok(!G.H.props.has('i1:' + IE));
  });

  // ============================================================== Page.html (2-2 표, 부록 A-3)
  t('부록 A-3 Page.html 공유 조각 표식이 하나씩, :root에 학교 초록 강조색, 디스패치에 info', () => {
    for (const m of ['/* root:start */', '/* root:end */', '/* info-css:start */', '/* info-css:end */', '// info-js:start', '// info-js:end']) {
      assert.strictEqual(PAGE.split(m).length, 2, m);
    }
    const root = cut('/* root:start */', '/* root:end */').trim();
    assert.ok(/^:root\{[^}]*\}$/.test(root), root);
    assert.ok(root.includes('--acc:#006B3C') && root.includes('--acc-deep:#004D2B'));
    assert.ok(!PAGE.includes('#0b4ea2'), '옛 파란 강조색 없음');
    assert.ok(PAGE.includes('info: renderInfo })[CTX.kind]()'));
    const css = cut('/* info-css:start */', '/* info-css:end */');
    assert.ok(!/url\(/.test(css) && !/@import/.test(css), '외부 자원 없음');
    const box = infoFns();
    assert.strictEqual(typeof box.infoState, 'function');
    assert.strictEqual(typeof box.applyInfoState, 'function');
  });

  t('5-2 강조색 바꾼 뒤 대비 4.5:1 이상(신청·서명·만족도 단추·글자, 소개 첫 화면·꺼진 단추)', () => {
    const root = cut('/* root:start */', '/* root:end */');
    const v = Object.fromEntries([...root.matchAll(/--([a-z-]+):(#[0-9A-Fa-f]{6}|#[0-9A-Fa-f]{3})\b/g)].map((m) => [m[1], m[2]]));
    const pairs = [
      ['#ffffff', v.acc, '단추 흰 글자 / 초록 바탕(신청·서명·만족도 제출, 소개 첫 화면)'],
      [v.acc, v.bg, '초록 글자 / 흰 바탕(문항 묶음 제목)'],
      [v.acc, v.soft, '초록 띠 / 연한 바탕'],
      [v['acc-deep'], '#ffffff', '진한 초록 글자 / 흰 바탕(소개 단추·배지)'],
      [v['acc-deep'], v.canvas, '진한 초록 / 따뜻한 바탕'],
      [v.fg, v.bg, '본문'], [v.muted, v.bg, '흐린 글자'], [v.muted, v.soft, '흐린 글자 / 연한 바탕'],
      ['#4a525c', '#e3e6e9', '꺼진 단추'], [v.err, v.bg, '오류'], [v.ok, v.bg, '성공'], [v.warn, v.bg, '주의'],
    ];
    for (const [a, b, what] of pairs) assert.ok(contrast(a, b) >= 4.5, `${what}: ${contrast(a, b).toFixed(2)}`);
    assert.ok(contrast('#ffffff', v.gold) < 4.5, '금색은 큰 글자만(본문 대비 미달을 알고 씀)');
  });

  // 고정 시각: 2026-12-01 10:00 서울. 행사 2026-12-10 14:00~17:00
  const KST = (s) => Date.parse(s + '+09:00');
  const NOW = KST('2026-12-01T10:00:00');
  const baseI = (o = {}) => Object.assign({
    ended: false, starts_at: '2026-12-10T14:00:00+09:00', ends_at: '2026-12-10T17:00:00+09:00', event_status: '정상', status_note: '',
    apply: { mode: 'webapp', url: 'https://script.google.com/macros/s/X/exec?e=pTest00001&p=a&t=x', e: 'pTest00001',
      window: { from: '2026-11-25T09:00:00+09:00', to: '2026-12-05T18:00:00+09:00' }, status: 'open', capacity: null, on_full: 'close', text: '' },
    apply_state: 'open',
  }, o);
  const pick = (s) => [s.view, s.badge && s.badge.text, s.cta && s.cta.text, s.cta && s.cta.enabled, s.banner, s.when_override, s.hide_calendar, s.apply_line];

  t('2-2 infoState: 표의 줄마다 배지·단추·띠(고정 now, 서울 시각)', () => {
    const { infoState } = infoFns();
    const rows = [
      ['취소', baseI({ event_status: '취소', status_note: '사정으로 취소' }), NOW, ['full', '취소', null, null, '취소된 행사입니다 · 사정으로 취소', null, true, null]],
      ['연기', baseI({ event_status: '연기' }), NOW, ['full', '연기', null, null, '일정이 연기되었습니다', '추후 안내', true, null]],
      ['안내만(ended)', baseI({ ended: true }), NOW, ['ended', null, null, null, null, null, false, null]],
      ['안내만(visible_until, HTML 판)', baseI({ visible_until: '2026-12-01T09:00:00+09:00' }), NOW, ['ended', null, null, null, null, null, false, null]],
      ['종료', baseI(), KST('2026-12-10T17:00:01'), ['full', '종료', null, null, '종료된 행사입니다', null, true, null]],
      ['진행 중', baseI(), KST('2026-12-10T15:00:00'), ['full', '진행 중', '접수 마감', false, '진행 중인 행사입니다', null, false, null]],
      ['당일 시작 전', baseI(), KST('2026-12-10T09:00:00'), ['full', '오늘', '신청하기', true, '오늘 14:00에 시작합니다', null, false, null]],
      ['외부 신청', baseI({ apply: { mode: 'external', url: 'https://forms.example.com/x' }, apply_state: null }), NOW, ['full', '신청 받는 중', '신청하기', true, null, null, false, null]],
      ['모집 없음', baseI({ apply: { mode: 'none', url: '', text: '학과 사무실로 전화 신청' }, apply_state: null }), NOW, ['full', null, null, null, null, null, false, '학과 사무실로 전화 신청']],
      ['모집 없음(신청 방법도 없음)', baseI({ apply: { mode: 'none' }, apply_state: null }), NOW, ['full', null, null, null, null, null, false, null]],
      ['신청 예정', baseI({ apply_state: 'before' }), NOW, ['full', '신청 예정 · 11. 25.(수)', '신청 예정', false, null, null, false, null]],
      ['대기', baseI({ apply_state: 'waitlist' }), NOW, ['full', '대기 접수', '대기 신청', true, null, null, false, null]],
      ['정원 마감', baseI({ apply_state: 'full' }), NOW, ['full', '정원 마감', '정원 마감', false, null, null, false, null]],
      ['접수 마감', baseI({ apply_state: 'closed' }), NOW, ['full', '접수 마감', '접수 마감', false, null, null, false, null]],
      ['모집 중 D-n', baseI(), NOW, ['full', '모집 중 · D-4', '신청하기', true, null, null, false, null]],
      ['모집 중 D-day', baseI(), KST('2026-12-05T17:00:00'), ['full', '모집 중 · D-day', '신청하기', true, null, null, false, null]],
    ];
    for (const [what, I, now, want] of rows) assert.deepStrictEqual(pick(infoState(I, now)), want, what);
    const open = infoState(baseI(), NOW);
    assert.deepStrictEqual(JSON.parse(JSON.stringify(open.cta)), { text: '신청하기', href: baseI().apply.url, enabled: true, external: false });
    assert.strictEqual(infoState(baseI({ apply: { mode: 'external', url: 'https://forms.example.com/x' }, apply_state: null }), NOW).cta.external, true);
    assert.deepStrictEqual(Object.keys(open).sort(), ['apply_line', 'badge', 'banner', 'cta', 'hide_calendar', 'view', 'when_override', 'window_line']);
  });

  t('2-2 infoState: apply_state가 null이면(HTML 판) I.apply 창·상태와 방문자 시각으로 셈', () => {
    const { infoState } = infoFns();
    const I = (a) => baseI({ apply_state: null, apply: Object.assign({}, baseI().apply, a) });
    assert.strictEqual(infoState(I({}), NOW).badge.text, '모집 중 · D-4');
    assert.strictEqual(infoState(I({}), KST('2026-11-24T10:00:00')).badge.text, '신청 예정 · 11. 25.(수)');
    assert.strictEqual(infoState(I({}), KST('2026-12-06T10:00:00')).badge.text, '접수 마감');
    assert.strictEqual(infoState(I({ status: 'closed' }), NOW).badge.text, '접수 마감');
    assert.strictEqual(infoState(I({ status: 'test' }), NOW).badge.text, '신청 예정 · 11. 25.(수)');
    assert.strictEqual(infoState(I({ window: { from: null, to: null } }), NOW).badge.text, '접수 마감', '창 사본 없음');
    assert.strictEqual(infoState(I({ window: { from: null, to: null } }), NOW).apply_line, null, '신청 방법 줄로 안 넘어감');
    assert.strictEqual(infoState(baseI({ apply_state: undefined }), NOW).badge.text, '모집 중 · D-4');
  });

  t('2-2 infoState: https가 아닌 신청 주소는 단추를 끔, 외부 주소는 종료 뒤 숨김', () => {
    const { infoState } = infoFns();
    for (const url of ['javascript:alert(1)', 'http://forms.example.com', '', 'data:text/html,x']) {
      const s = infoState(baseI({ apply: Object.assign({}, baseI().apply, { url }) }), NOW);
      assert.deepStrictEqual([s.cta.enabled, s.cta.href], [false, null], url);
      const x = infoState(baseI({ apply: { mode: 'external', url }, apply_state: null }), NOW);
      assert.strictEqual(x.cta.enabled, false, url);
    }
    const after = infoState(baseI({ apply: { mode: 'external', url: 'https://forms.example.com/x' }, apply_state: null }), KST('2026-12-11T00:00:00'));
    assert.strictEqual(after.cta, null);
    assert.strictEqual(infoState(baseI({ ends_at: null }), KST('2026-12-10T14:00:01')).badge.text, '종료', '종료 시각 없으면 시작 시각');
  });

  t('부록 A-3 applyInfoState: id 요소를 고침(배지·띠·일시 대체·캘린더·신청 단추 세 곳·신청 방법 줄)', () => {
    const { applyInfoState } = infoFns();
    let d = fakeDoc(ALL_IDS);
    let st = applyInfoState(d, baseI(), NOW);
    const n = d.nodes;
    assert.strictEqual(st.badge.text, '모집 중 · D-4');
    assert.deepStrictEqual([n['info-full'].hidden, n['info-ended'].hidden], [false, true]);
    assert.deepStrictEqual([n['info-badge'].hidden, n['info-badge'].textContent, n['info-badge'].attrs['data-tone']], [false, '모집 중 · D-4', 'ok']);
    assert.strictEqual(n['info-banner'].hidden, true);
    assert.strictEqual(n['info-cal'].hidden, false);
    assert.strictEqual(n['info-apply-line'].hidden, true);
    const hero = n['info-cta-hero'];
    assert.deepStrictEqual([hero.hidden, hero.textContent, hero.attrs.href, hero.attrs.target, hero.attrs.rel, hero.attrs.class], [false, '신청하기', baseI().apply.url, '_top', undefined, 'ip-cta']);
    assert.strictEqual(n['info-cta-mid'].hidden, false);
    assert.strictEqual(n['info-cta-mid'].kids.a.attrs.target, '_top');
    assert.strictEqual(n['info-cta-bar'].hidden, false);
    assert.strictEqual(n['info-cta-bar'].kids['.ip-bar-badge'].textContent, '모집 중 · D-4');
    // 외부 주소: 새 창 + noopener noreferrer
    d = fakeDoc(ALL_IDS);
    applyInfoState(d, baseI({ apply: { mode: 'external', url: 'https://forms.example.com/x' }, apply_state: null }), NOW);
    assert.deepStrictEqual([d.nodes['info-cta-hero'].attrs.target, d.nodes['info-cta-hero'].attrs.rel], ['_blank', 'noopener noreferrer']);
    // 마감: 단추는 회색(href 없음), 신청 유도 구간은 숨김
    d = fakeDoc(ALL_IDS);
    applyInfoState(d, baseI({ apply_state: 'closed' }), NOW);
    const h2 = d.nodes['info-cta-hero'];
    assert.deepStrictEqual([h2.hidden, h2.attrs.href, h2.attrs['aria-disabled'], h2.attrs.class], [false, undefined, 'true', 'ip-cta ip-off']);
    assert.strictEqual(d.nodes['info-cta-mid'].hidden, true);
    // 연기: 일시 대체(모든 .info-when), 캘린더 숨김, 단추 숨김
    d = fakeDoc(ALL_IDS);
    applyInfoState(d, baseI({ event_status: '연기', status_note: '추후 공지' }), NOW);
    assert.deepStrictEqual([d.nodes['info-when'].textContent, d.whens[0].textContent, d.whens[1].textContent], ['추후 안내', '추후 안내', '추후 안내']);
    assert.strictEqual(d.nodes['info-cal'].hidden, true);
    assert.strictEqual(d.nodes['info-banner'].textContent, '일정이 연기되었습니다 · 추후 공지');
    assert.deepStrictEqual([d.nodes['info-cta-hero'].hidden, d.nodes['info-cta-bar'].hidden, d.nodes['info-cta-mid'].hidden], [true, true, true]);
    // 모집 없음: 신청 방법 줄
    d = fakeDoc(ALL_IDS);
    applyInfoState(d, baseI({ apply: { mode: 'none', text: '전화 신청' }, apply_state: null }), NOW);
    assert.deepStrictEqual([d.nodes['info-apply-line'].hidden, d.nodes['info-apply-line'].kids['.ip-v'].textContent], [false, '전화 신청']);
    // 안내만: 전체 숨김·안내만 보임, 요소가 일부 없어도 됨
    d = fakeDoc({ 'info-ended': 'DIV' });
    assert.strictEqual(applyInfoState(d, { ended: true }, NOW).view, 'ended');
    assert.strictEqual(d.nodes['info-ended'].hidden, false);
  });

  t('안내만 화면 문구: 취소·연기는 그 상태, 정상은 행사가 끝난 뒤만 종료, 끝나기 전에 닫으면 잠시 닫음', () => {
    const { infoEndedText, applyInfoState } = infoFns();
    const I = (o) => Object.assign({ ended: true, event_status: '정상', ends_at: '2026-12-10T17:00:00+09:00' }, o);
    assert.strictEqual(infoEndedText(I(), NOW), '지금은 이 행사 안내를 잠시 닫았습니다. 다시 열면 같은 주소에서 볼 수 있습니다.');
    assert.strictEqual(infoEndedText(I(), KST('2026-12-10T17:00:01')), '이 행사 안내는 종료되었습니다.');
    assert.strictEqual(infoEndedText(I({ event_status: '연기' }), KST('2026-12-20T00:00:00')), '이 행사는 일정이 연기되었습니다. 새 일정은 추후 안내합니다.');
    assert.strictEqual(infoEndedText(I({ event_status: '취소' }), NOW), '이 행사는 취소되었습니다.');
    assert.strictEqual(infoEndedText({ ended: true, starts_at: '2026-12-10T14:00:00+09:00' }, KST('2026-12-10T14:00:01')), '이 행사 안내는 종료되었습니다.', '종료 없으면 시작');
    const d = fakeDoc({ 'info-ended': 'DIV', 'info-ended-msg': 'P' });
    applyInfoState(d, I({ event_status: '연기' }), NOW);
    assert.strictEqual(d.nodes['info-ended-msg'].textContent, '이 행사는 일정이 연기되었습니다. 새 일정은 추후 안내합니다.');
  });

  t('문의처 뒤 조사: 받침 없음·ㄹ받침은 로, 그 밖 받침은 으로(숫자·로마자는 읽는 소리)', () => {
    const { infoRo } = infoFns();
    const rows = [['가상학과 052-000-0000', '으로'], ['052-000-0001', '로'], ['052-000-0003', '으로'], ['052-000-0006', '으로'],
      ['052-000-0007', '로'], ['052-000-0008', '로'], ['052-000-0009', '로'], ['x@' + 'example.com', '으로'], ['x@' + 'example.ac.kr', '로'],
      ['x@' + 'example.net', '으로'], ['가상팀', '으로'], ['가상학과', '로'], ['가상실', '로'], ['가상학과(052-000-0000)', '으로'], ['', '(으)로']];
    for (const [text, want] of rows) assert.strictEqual(infoRo(text), want, text);
    assert.ok(!/F\.contact \+ '\(으\)로/.test(PAGE), '문의처 뒤에 (으)로를 그대로 붙이지 않음');
  });

  t('부록 A-2 웹 앱 맥락을 그대로 넣으면 infoState가 같은 표를 냄(정원 참 → 정원 마감)', () => {
    const F = setup({ apply: { capacity: 1 } });
    fx.apply(F);
    const I = F.infoCtx().info;
    const { infoState } = infoFns();
    const s = infoState(I, Date.parse(I.now));
    assert.deepStrictEqual([s.badge.text, s.cta.text, s.cta.enabled], ['정원 마감', '정원 마감', false]);
  });

  // ============================================================== 웹 앱판 .ics·신청 기간(HTML 판과 같은 규칙)
  t('웹 앱판 .ics: 세미콜론·쉼표·역슬래시·줄바꿈 이스케이프가 Python _ics_text와 같음', () => {
    const { icsEsc } = icsFns({});
    assert.strictEqual(icsEsc('A;B,C\\D'), 'A\\;B\\,C\\\\D');
    assert.strictEqual(icsEsc('가\r\n나\r다\n라'), '가\\n나\\n다\\n라');
    const { infoIcs } = icsFns({ title: '세미나; 2부', venue: '가상관, 101호' });
    const ics = infoIcs({ starts_at: '2026-12-10T14:00:00+09:00', ends_at: '2026-12-10T17:00:00+09:00', now: '2026-11-21T00:00:00Z' });
    const lines = ics.split('\r\n');
    assert.ok(lines.includes('SUMMARY:세미나\\; 2부'), ics);
    assert.ok(lines.includes('LOCATION:가상관\\, 101호'), ics);
    assert.ok(lines.includes('DTSTART:20261210T050000Z'), ics);
  });

  t('웹 앱판 .ics: 75옥텟 줄 접기(한글을 쪼개지 않고 이어지는 줄은 공백 하나로 시작)', () => {
    const { icsFold } = icsFns({});
    const oct = (x) => Buffer.byteLength(x, 'utf8');
    assert.strictEqual(icsFold('SUMMARY:짧음'), 'SUMMARY:짧음');
    const long = 'SUMMARY:' + '가'.repeat(60);                // 8 + 180옥텟
    const parts = icsFold(long).split('\r\n');
    assert.ok(parts.length === 3 && parts.every((x) => oct(x) <= 75), parts.map(oct).join());
    assert.ok(parts.slice(1).every((x) => x[0] === ' ' && x[1] !== ' '));
    assert.strictEqual(parts.map((x, i) => (i ? x.slice(1) : x)).join(''), long, '펼치면 원래 줄');
    assert.deepStrictEqual(parts.map(oct), [74, 73, 43]);         // 8+22*3(다음 글자면 77) · 1+24*3 · 1+14*3
  });

  t('연기·취소면 신청 기간 줄을 바꾸거나 숨김(옛 기간이 남지 않게), 정상이면 그대로', () => {
    const { infoState, applyInfoState } = infoFns();
    assert.strictEqual(infoState(baseI(), NOW).window_line, null);
    assert.strictEqual(infoState(baseI({ event_status: '연기' }), NOW).window_line, '일정이 정해지면 다시 안내합니다');
    assert.strictEqual(infoState(baseI({ event_status: '취소' }), NOW).window_line, '');
    let d = fakeDoc(ALL_IDS);
    d.nodes['info-window'].kids['.ip-k'].textContent = '신청 기간';
    d.nodes['info-window'].kids['.ip-v'].textContent = '2026. 11. 25.(수) 09:00 ~ 2026. 12. 5.(토) 18:00';
    applyInfoState(d, baseI(), NOW);
    assert.deepStrictEqual([d.nodes['info-window'].hidden, d.nodes['info-window'].kids['.ip-k'].textContent], [false, '신청 기간']);
    applyInfoState(d, baseI({ event_status: '연기' }), NOW);
    assert.deepStrictEqual([d.nodes['info-window'].hidden, d.nodes['info-window'].kids['.ip-k'].textContent, d.nodes['info-window'].kids['.ip-v'].textContent],
      [false, '신청', '일정이 정해지면 다시 안내합니다']);
    d = fakeDoc(ALL_IDS);
    applyInfoState(d, baseI({ event_status: '취소' }), NOW);
    assert.strictEqual(d.nodes['info-window'].hidden, true);
    d = fakeDoc({ 'info-full': 'DIV' });                          // 줄이 없는 화면(모집 연결 없음)도 오류 없이
    applyInfoState(d, baseI({ event_status: '연기' }), NOW);
  });

  t('문의처: 전화번호 모양만 tel:, 이메일은 mailto:, 나머지는 글자 그대로', () => {
    const { infoContactParts } = icsFns({});
    const P = (x) => JSON.parse(JSON.stringify(infoContactParts(x)));
    assert.deepStrictEqual(P('가상학과 052-000-0000'), [{ text: '가상학과 ', href: null }, { text: '052-000-0000', href: 'tel:052-000-0000' }]);
    const mail = 'x' + '@' + 'gmail.com';
    assert.deepStrictEqual(P('가상학과 010-1111-2222, ' + mail + ' (평일)'), [
      { text: '가상학과 ', href: null }, { text: '010-1111-2222', href: 'tel:010-1111-2222' }, { text: ', ', href: null },
      { text: mail, href: 'mailto:' + mail }, { text: ' (평일)', href: null }]);
    assert.deepStrictEqual(P('내선 1234'), [{ text: '내선 1234', href: null }], '전화번호 모양이 아니면 글자');
    assert.deepStrictEqual(P('2026-000-00001'), [{ text: '2026-000-00001', href: null }], '앞뒤에 숫자가 붙으면 아님');
    assert.deepStrictEqual(P(''), []);
    assert.deepStrictEqual(P('02-123-4567').map((x) => x.href), ['tel:02-123-4567']);
  });

  t('웹 앱판 .ics: 장소+주소·문의처·행사별 UID·행사명 파일 이름', () => {
    const F = { title: '가상 연구성과 공유회', venue: '가상관 101호', organizer: '가상학과', contact: '가상학과 052-000-0000' };
    const { infoIcs, infoIcsName } = icsFns(F);
    const I = { starts_at: '2026-12-10T14:00:00+09:00', ends_at: '2026-12-10T17:00:00+09:00', now: '2026-11-21T00:00:00Z',
      directions: { address: '가상시 가상로 1' } };
    const un = (x) => x.replace(/\r\n /g, '');
    const lines = un(infoIcs(I)).split('\r\n');
    assert.ok(lines.includes('LOCATION:가상관 101호\\, 가상시 가상로 1'), lines.join('\n'));
    assert.ok(lines.includes('DESCRIPTION:문의: 가상학과 052-000-0000'), lines.join('\n'));
    assert.ok(lines.includes('METHOD:PUBLISH'));
    const uid = lines.find((x) => x.startsWith('UID:'));
    const other = un(icsFns(Object.assign({}, F, { title: '가상 연구성과 공유홰' })).infoIcs(I)).split('\r\n').find((x) => x.startsWith('UID:'));
    assert.ok(/^UID:ueh-20261210T050000Z-[0-9a-f]{8}@uou-event-helper$/.test(uid), uid);
    assert.notStrictEqual(uid, other, '제목 길이가 같아도 행사가 다르면 UID가 다름');
    assert.strictEqual(un(infoIcs(I)).split('\r\n').find((x) => x.startsWith('UID:')), uid, '같은 행사는 같은 UID');
    const bare = un(icsFns({ title: 'T', venue: '' }).infoIcs({ starts_at: I.starts_at, now: I.now })).split('\r\n');
    assert.ok(!bare.some((x) => x.startsWith('LOCATION:') || x.startsWith('DESCRIPTION:')), '빈 칸은 줄을 넣지 않음');
    assert.strictEqual(infoIcsName('가상 연구성과 공유회'), '가상 연구성과 공유회.ics');
    assert.strictEqual(infoIcsName('A/B: "C"?'), 'A B C.ics');
    assert.strictEqual(infoIcsName(''), 'event.ics');
    assert.strictEqual(infoIcsName('가'.repeat(60)), '가'.repeat(40) + '.ics');
  });

  t('소개 화면 CSS: 여러 줄 칸 줄바꿈 유지, 지도·캘린더·링크 단추 44px 이상', () => {
    const css = cut('/* info-css:start */', '/* info-css:end */');
    const rule = css.split('\n').find((x) => x.includes('white-space:pre-line'));
    assert.ok(rule && rule.includes('.ip-sec p') && rule.includes('.ip-v') && rule.includes('.ip-notice>span'), rule);
    const btn = css.split('\n').find((x) => x.startsWith('.ip-cal a,.ip-link{'));
    assert.ok(btn && /min-height:44px/.test(btn), btn);
  });

  t('웹 앱판 신청 기간 문구: Python window_text와 같은 세 갈래', () => {
    const { infoWindowText } = icsFns({});
    const a = '2026-11-20T09:00:00+09:00', b = '2026-12-05T18:00:00+09:00';
    assert.strictEqual(infoWindowText({ from: a, to: b }), '2026. 11. 20.(금) 09:00 ~ 2026. 12. 5.(토) 18:00');
    assert.strictEqual(infoWindowText({ from: null, to: b }), '2026. 12. 5.(토) 18:00까지');
    assert.strictEqual(infoWindowText({ from: a, to: null }), '2026. 11. 20.(금) 09:00부터');
    assert.strictEqual(infoWindowText({ from: null, to: null }), '');
    assert.strictEqual(infoWindowText(null), '');
  });
};
