// 전자서명(s·k·개인 링크): 3-2 재서명·현장 모드, 4-4 서명 PNG, 2-3 개인 링크·관리 열쇠 회전
'use strict';
const assert = require('assert');
const fx = require('./fixtures');

const strip = (r) => { const o = Object.assign({}, r); delete o.rid6; delete o.next; return o; };

module.exports = (t) => {
  t('서명 공용 QR: 정상 접수, access=shared, 서명 PNG·길이·동의 기록', () => {
    const F = fx.setup();
    const sig = fx.png(300, 100);
    const r = fx.sign(F, {}, sig);
    assert.strictEqual(r.code, 'ok', JSON.stringify(r));
    const x = F.H.rows('s_', F.e)[0];
    assert.deepStrictEqual([x.access, x.ref, x.link_v, x.sig_png, x.sig_len, x.consent_abroad, x.age14, x.consent_version],
      ['shared', '', '', sig, String(sig.length), '1', '1', 'c0ffee13']);
  });

  t('4-4 서명 동의: 국외 보관·14세 확인이 없으면 거부(수집은 고지 근거)', () => {
    const F = fx.setup();
    const r = fx.submitWith(F, 's', { fields: { name: '가상11', affiliation: '가상기관' }, signature: fx.png(), consent: { abroad: true } });
    assert.deepStrictEqual([r.code, r.field], ['input', 'consent']);
    const r2 = fx.submitWith(F, 's', { fields: { name: '가상11', affiliation: '가상기관' }, signature: fx.png(), consent: { age14: true } });
    assert.strictEqual(r2.field, 'consent');
  });

  t('3-2 같은 사람 재서명(이름 + 소속): supersedes로 쓰고, 3번째까지는 건수에 세지 않고 4번째부터는 쓰되 건수에 셈', () => {
    const F = fx.setup();
    const res = [1, 2, 3, 4, 5].map(() => fx.sign(F));
    res.forEach((r) => assert.deepStrictEqual(strip(r), { ok: true, code: 'ok' }));
    const rows = F.H.rows('s_', F.e);
    assert.strictEqual(rows.length, 5, '당사자의 마지막 서명도 버리지 않음');
    assert.deepStrictEqual(rows.slice(1).map((r) => r.supersedes), rows.slice(0, 4).map((r) => r.rid));
    assert.ok(rows.every((r) => r.root === rows[0].rid));
    assert.strictEqual(F.post({ op: 'count', e: F.e }).pages.sign.cnt, 3, '1번째 + 4·5번째만 건수 상한에 셈');
  });

  t('R10 3-2 남이 같은 이름·소속으로 먼저 3번 서명해도 당사자의 서명이 기록되고 마지막(대표)이 됨', () => {
    const F = fx.setup();
    ['공격0', '공격1', '공격2'].forEach((pos) => fx.sign(F, { name: '가상11', affiliation: '가상기관', position: pos }));
    const r = fx.sign(F, { name: '가상11', affiliation: '가상기관', position: '본인' });
    assert.strictEqual(r.code, 'ok');
    const rows = F.H.rows('s_', F.e);
    assert.strictEqual(rows.length, 4);
    assert.strictEqual(rows[3].position, '본인');
    assert.strictEqual(rows[3].supersedes, rows[2].rid);
  });

  t('R10 서명 건수 상한에 닿으면 이미 서명한 사람의 재서명도 새 사람과 같은 full(서명 여부 탐침 막기)', () => {
    const F = fx.setup({ sign: { max: 2 } });
    assert.strictEqual(fx.sign(F, { name: '가상11' }).code, 'ok');
    assert.strictEqual(fx.sign(F, { name: '가상12' }).code, 'ok');
    const known = fx.sign(F, { name: '가상11' }), stranger = fx.sign(F, { name: '가상99' });
    assert.deepStrictEqual(known, stranger);
    assert.strictEqual(known.code, 'full');
    assert.strictEqual(F.H.rows('s_', F.e).length, 2, '탐침이 피해자 서명을 덮지 않음');
  });

  t('3-2 공용 서명: 이름이 같아도 소속이 다르면 다른 사람(공백·가운뎃점은 같은 이름)', () => {
    const F = fx.setup();
    fx.sign(F, { name: '가상 11', affiliation: '가상·기관' });
    fx.sign(F, { name: '가상11', affiliation: '가상기관' });
    fx.sign(F, { name: '가상11', affiliation: '가상연구소' });
    const rows = F.H.rows('s_', F.e);
    assert.strictEqual(rows[1].root, rows[0].rid);
    assert.strictEqual(rows[2].root, rows[2].rid);
  });

  t('4-4 서명 형식: 접두·JPEG·base64 깨짐·IHDR 아님·19px·1201px·45,001자 거부, 20×20과 한 획 가로선(120×60) 접수', () => {
    const F = fx.setup();
    const jpeg = 'data:image/jpeg;base64,' + Buffer.from([255, 216, 255, 224]).toString('base64');
    const notPng = 'data:image/png;base64,' + Buffer.from('GIF89a' + 'x'.repeat(40)).toString('base64');
    const noIhdr = (() => { const b = fx.pngBytes(30, 30); b.write('IHDX', 12); return 'data:image/png;base64,' + b.toString('base64'); })();
    const bad = [['', 'format'], [fx.png().replace('data:image/png;base64,', ''), 'format'], [jpeg, 'format'], ['data:image/png;base64,@@@@', 'format'],
      [notPng, 'format'], [noIhdr, 'format'], [fx.png(19, 100), 'size'], [fx.png(100, 19), 'size'], [fx.png(1201, 100), 'size'], [fx.png(100, 601), 'size'],
      ['data:image/png;base64,' + 'A'.repeat(45001 - 22), 'length'], [12345, 'format']];
    const msgs = new Set();
    for (const [s, why] of bad) {
      const r = fx.sign(F, {}, s);
      assert.deepStrictEqual([r.code, r.field], ['input', 'signature'], why + ' ' + String(s).slice(0, 30));
      msgs.add(r.message);
    }
    assert.strictEqual(F.H.rows('s_', F.e).length, 0);
    assert.strictEqual(fx.sign(F, { name: '가상12' }, fx.png(20, 20)).code, 'ok');
    assert.strictEqual(fx.sign(F, { name: '가상13' }, fx.png(120, 60)).code, 'ok');
    assert.strictEqual(fx.sign(F, { name: '가상14' }, fx.png(1200, 600)).code, 'ok');
  });

  t('4-4 서명 청크: IEND 뒤 덧붙임(ZIP 등)·글자 청크(tEXt)·IEND 없음·길이 넘침 거부, 캔버스 보조 청크(sRGB)는 받음', () => {
    const F = fx.setup();
    const base = fx.pngBytes(200, 80);
    const iend = base.length - 12;
    const url = (buf) => 'data:image/png;base64,' + buf.toString('base64');
    const withChunk = (c) => Buffer.concat([base.subarray(0, 33), c, base.subarray(33)]);
    const bad = [
      Buffer.concat([base, Buffer.from('PK\u0003\u0004가상')]),
      withChunk(fx.chunk('tEXt', Buffer.from('Comment\u0000<script>'))),
      withChunk(fx.chunk('iTXt', Buffer.from('x'))),
      base.subarray(0, iend),
      (() => { const b2 = Buffer.from(base); b2.writeUInt32BE(999999, 33); return b2; })(),
    ];
    for (const b of bad) assert.deepStrictEqual([fx.sign(F, {}, url(b)).field], ['signature']);
    assert.strictEqual(F.H.rows('s_', F.e).length, 0);
    assert.strictEqual(fx.sign(F, {}, url(withChunk(fx.chunk('sRGB', Buffer.from([0]))))).code, 'ok');
  });

  t('3-2 서명 크기 상수: Code.gs SIG가 화면 맥락으로 그대로 감(Page.html은 ctx.sig를 씀)', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 's');
    assert.deepStrictEqual(ctx.sig, { exportW: 600, exportH: 200, padMinW: 120, padMinH: 60, minW: 20, minH: 20, maxW: 1200, maxH: 600, maxChars: 45000 });
    assert.strictEqual(ctx.limits.name, 40);
  });

  t('2-3 개인 서명 링크: 유도 열쇠 K_link 서명이면 열리고 ref·access=personal로 기록', () => {
    const F = fx.setup();
    const L = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    const ctx = fx.ctxOf(F.H.get(L));
    assert.ok(ctx && ctx.personal === true && ctx.kind === 'sign');
    F.H.clock.advance(3500);
    const r = F.H.submit(fx.payloadFor(F, ctx, { fields: { name: '가상21', affiliation: '' }, signature: fx.png(), consent: { abroad: true, age14: true } }));
    assert.strictEqual(r.code, 'ok', JSON.stringify(r));
    const x = F.H.rows('s_', F.e)[0];
    assert.deepStrictEqual([x.access, x.ref, x.link_v, x.affiliation], ['personal', 'a_0123456789ab', '1', '']);
  });

  t('2-3 개인 링크: ref 바꿔치기·서명 한 글자·형식 밖 ref·만료·개인 링크 꺼짐 → 거부', () => {
    const F = fx.setup();
    const L = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    const no = (p) => assert.ok(F.H.get(p).getContent().includes('링크가 올바르지 않습니다'), JSON.stringify(p));
    no(Object.assign({}, L, { r: 'a_0123456789ac' }));
    no(Object.assign({}, L, { s: L.s.slice(0, -1) + (L.s.slice(-1) === 'A' ? 'B' : 'A') }));
    no(Object.assign({}, L, { r: '../a_0123456' }));
    no(Object.assign({}, L, { x: (parseInt(L.x, 36) + 1).toString(36) }));
    const old = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() - 60e3, v: 1 });
    assert.ok(F.H.get(old).getContent().includes('기간이 지났습니다'));
    const G = fx.setup({ sign: { personal: false } });
    const L2 = fx.personalLink(G.admin, { e: G.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    assert.ok(G.H.get(L2).getContent().includes('링크가 올바르지 않습니다'));
  });

  t('2-3 개인 링크 판 올리기: 옛 판 링크 무효, 새 판 링크 유효, 판은 올리기만', () => {
    const F = fx.setup();
    const v1 = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    assert.ok(fx.ctxOf(F.H.get(v1)));
    assert.deepStrictEqual(F.post({ op: 'rotate', e: F.e, link_v: 2 }), { ok: true, e: F.e, link_v: 2 });
    assert.ok(!fx.ctxOf(F.H.get(v1)));
    const v2 = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 2 });
    assert.ok(fx.ctxOf(F.H.get(v2)));
    assert.strictEqual(F.post({ op: 'rotate', e: F.e, link_v: 2 }).code, 'bad_request');
    assert.strictEqual(F.post({ op: 'rotate', e: F.e, link_v: 1 }).code, 'bad_request');
  });

  t('2-3 관리 열쇠 회전: 모든 개인 링크 무효·열린 화면 제출 거부·재제출이 같은 사람으로 안 잡힘', () => {
    const F = fx.setup();
    fx.apply(F);
    const L = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    const ctx = fx.ctxOf(F.H.get(L));
    const newKey = fx.newToken(32);
    F.H.props.set('ADMIN_KEY', newKey);
    assert.ok(!fx.ctxOf(F.H.get(L)), '옛 열쇠로 지은 개인 링크 무효');
    F.H.clock.advance(3500);
    assert.strictEqual(F.H.submit(fx.payloadFor(F, ctx, { fields: { name: '가상21' }, signature: fx.png(), consent: { abroad: true, age14: true } })).code, 'invalid', '렌더 서명도 무효');
    assert.strictEqual(F.post({ op: 'ping' }).code, 'forbidden', '옛 열쇠로 관리 요청 거부');
    assert.ok(F.H.post({ key: newKey, op: 'ping' }).ok);
    fx.apply(F);
    const [r1, r2] = F.H.rows('a_', F.e);
    assert.notStrictEqual(r2.root, r1.rid, '회전 뒤 재제출은 새 사람(로컬 미리보기 중복 후보로)');
    const L2 = fx.personalLink(newKey, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    assert.ok(fx.ctxOf(F.H.get(L2)));
  });

  t('2-3 개인 링크 열쇠는 행사마다 다름(같은 관리 열쇠라도 다른 e의 링크로 못 엶)', () => {
    const F = fx.setup();
    const L = fx.personalLink(F.admin, { e: 'pOther0001', r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    assert.ok(!fx.ctxOf(F.H.get(Object.assign({}, L, { e: F.e }))));
  });

  t('개인 링크 재서명: 같은 ref면 같은 사람(이름을 바꿔도)', () => {
    const F = fx.setup();
    const L = fx.personalLink(F.admin, { e: F.e, r: 'a_0123456789ab', expMs: Date.now() + 3600e3, v: 1 });
    for (const n of ['가상21', '가상22']) {
      const ctx = fx.ctxOf(F.H.get(L));
      F.H.clock.advance(3500);
      F.H.submit(fx.payloadFor(F, ctx, { fields: { name: n }, signature: fx.png(), consent: { abroad: true, age14: true } }));
    }
    const [a, b] = F.H.rows('s_', F.e);
    assert.strictEqual(b.root, a.rid);
  });

  t('질문 12 현장 모드(p=k): kiosk 맥락·무입력 초, 연속 3명 제출 → 3행(성공마다 next로 새 서명)', () => {
    const F = fx.setup({ sign: { kiosk_idle_sec: 90 } });
    const ctx = fx.open(F, 'k');
    assert.deepStrictEqual([ctx.kiosk, ctx.kiosk_idle_sec, ctx.kind], [true, 90, 'sign']);
    let rt = ctx.rt, rs = ctx.rs;
    for (let i = 1; i <= 3; i++) {
      F.H.clock.advance(4000);
      const p = fx.payloadFor(F, ctx, { fields: { name: '가상3' + i, affiliation: '가상기관' }, signature: fx.png(), consent: { abroad: true, age14: true } });
      p.rt = rt; p.rs = rs;
      const r = F.H.submit(p);
      assert.strictEqual(r.code, 'ok', JSON.stringify(r));
      rt = r.next.rt; rs = r.next.rs;
    }
    const rows = F.H.rows('s_', F.e);
    assert.deepStrictEqual(rows.map((r) => r.access), ['kiosk', 'kiosk', 'kiosk']);
    assert.strictEqual(new Set(rows.map((r) => r.sid)).size, 3);
  });

  t('설정: kiosk_idle_sec는 60~600초만', () => {
    const F = fx.setup();
    const pg = Object.assign(F.page.sign(), { kiosk_idle_sec: 30 });
    assert.strictEqual(F.config('sign', pg).field, 'settings.sign.kiosk_idle');
    assert.strictEqual(F.config('sign', Object.assign(F.page.sign(), { kiosk_idle_sec: 601 })).field, 'settings.sign.kiosk_idle');
    assert.ok(F.config('sign', Object.assign(F.page.sign(), { kiosk_idle_sec: 60 })).ok);
  });
};
