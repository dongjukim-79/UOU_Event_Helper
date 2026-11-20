// 검토 결함 회귀 시험(2026-11-18): 잠금 대기 중 삭제·삭제 기한 뒤 제출·대기 순번 탐침·속성 저장소 한도·연락 미동의 취소
'use strict';
const assert = require('assert');
const fx = require('./fixtures');

const APPLY_BODY = { fields: { name: '가상01', affiliation: '가상기관', phone: '010-0000-0001' }, consent: { collect: true, contact: true, abroad: true, age14: true } };
const SIGN_BODY = { fields: { name: '가상11', affiliation: '가상기관', position: '' }, signature: fx.png(), consent: { abroad: true, age14: true } };

module.exports = (t) => {
  t('2-9 R9 제출이 잠금을 기다리는 사이 purge(all)가 끝나면 아무것도 쓰지 않음(지운 탭·속성을 다시 만들지 않음)', () => {
    const F = fx.setup({ kinds: ['apply'] });
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(3500);
    const orig = F.H.ctx.rate_;
    F.H.ctx.rate_ = function (v, now) {     // access_ 통과 뒤·tryLock 전에 관리자가 전부 삭제
      assert.ok(F.post({ op: 'purge', e: F.e, all: true, confirm: 'DELETE ' + F.e }).ok);
      return orig(v, now);
    };
    let r;
    try { r = F.H.submit(fx.payloadFor(F, ctx, APPLY_BODY)); } finally { F.H.ctx.rate_ = orig; }
    assert.strictEqual(r.ok, false);
    assert.strictEqual(F.H.sheet('a_', F.e), null, '탭을 다시 만들지 않음');
    assert.deepStrictEqual([...F.H.props.keys()].filter((k) => k.includes(F.e)), [], '속성도 남지 않음');
    assert.strictEqual(F.H.lock.held, false);
  });

  t('2-9 제출이 잠금을 기다리는 사이 삭제 기한이 지나면 그 행사 기한 지난 종류를 지우고 거부', () => {
    const F = fx.setup({ kinds: ['apply'], apply: { to: null, purge_by: fx.iso(Date.now() + 60e3) } });
    fx.apply(F);
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(3500);
    const orig = F.H.ctx.rate_;
    F.H.ctx.rate_ = function (v, now) { F.H.clock.advance(120e3); return orig(v, now); };
    let r;
    try { r = F.H.submit(fx.payloadFor(F, ctx, APPLY_BODY)); } finally { F.H.ctx.rate_ = orig; }
    assert.strictEqual(r.ok, false);
    assert.strictEqual(F.H.sheet('a_', F.e), null);
    assert.ok(F.H.props.has('log:' + F.e), '값 없는 만료 기록');
  });

  t('2-9 삭제 기한이 지난 페이지는 게으른 만료가 다른 행사를 먼저 지우거나 잠금을 못 잡아도 새 값을 받지 않음', () => {
    const now = Date.now();
    const F = fx.setup({ e: 'pAaaaaaaa1', kinds: ['apply'], apply: { to: null, purge_by: fx.iso(now + 60e3) } });
    assert.ok(F.config('sign', Object.assign(F.page.sign(), { to: null, purge_by: fx.iso(now + 60e3) }), undefined, { e: 'pBbbbbbbb2' }).ok);
    const FB = Object.assign({}, F, { e: 'pBbbbbbbb2' });
    const ctx = fx.open(FB, 's');
    F.H.clock.advance(120e3);
    const r = F.H.submit(fx.payloadFor(FB, ctx, SIGN_BODY));
    assert.strictEqual(r.ok, false);
    assert.strictEqual(F.H.rows('s_', 'pBbbbbbbb2').length, 0);
    // 한 행사: 게으른 만료의 tryLock 실패
    const G = fx.setup({ kinds: ['sign'], sign: { to: null, purge_by: fx.iso(Date.now() + 60e3) } });
    const c2 = fx.open(G, 's');
    G.H.clock.advance(120e3);
    G.H.lock.failNext = 1;
    const r2 = G.H.submit(fx.payloadFor(G, c2, SIGN_BODY));
    assert.strictEqual(r2.ok, false);
    assert.strictEqual(G.H.rows('s_', G.e).length, 0);
    // 화면도 열리지 않음(마감 안내)
    const H2 = fx.setup({ kinds: ['sign'], sign: { to: null, purge_by: fx.iso(Date.now() + 60e3) } });
    H2.H.clock.advance(120e3);
    H2.H.lock.failNext = 1;
    const out = H2.H.get({ e: H2.e, p: 's', t: H2.tok.s }).getContent();
    assert.ok(!/id="ctx"/.test(out), '참석자 화면 맥락 없음');
  });

  t('R10 대기 모드: 자리가 난 뒤 대기자 재제출과 새 사람이 같은 답(ok), 정원일 때도 둘 다 다음 순번', () => {
    const F = fx.setup({ apply: { capacity: 1, on_full: 'waitlist' } });
    fx.apply(F, { name: '가상01', phone: '010-0000-0001' });
    fx.apply(F, { name: '가상02', phone: '010-0000-0002' });   // 피해자 대기 1
    fx.apply(F, { name: '가상03', phone: '010-0000-0003' });   // 대기 2
    const strip = (r) => { const o = Object.assign({}, r); delete o.rid6; delete o.next; return o; };
    const victim = strip(fx.apply(F, { name: '가상02', phone: '010-0000-0002' }));
    const stranger = strip(fx.apply(F, { name: '가상09', phone: '010-0000-0009' }));
    assert.deepStrictEqual([victim.code, stranger.code], ['waitlist', 'waitlist']);
    assert.strictEqual(stranger.wl_no, victim.wl_no + 1, '순번은 들어온 차례 — 대기 여부가 드러나지 않음');
    fx.cancel(F, { name: '가상01', phone: '010-0000-0001' });
    const v2 = strip(fx.apply(F, { name: '가상02', phone: '010-0000-0002' }));
    assert.deepStrictEqual(v2, { ok: true, code: 'ok' }, '자리가 나면 대기자 재제출도 새 사람처럼 유효');
    assert.strictEqual(F.post({ op: 'count', e: F.e }).valid, 1);
  });

  t('질문 21 연락 미동의 신청자도 적은 전화로 취소가 맞고 유효 신청 수가 줄어 자리가 남(전화는 저장 안 함)', () => {
    const F = fx.setup({ apply: { capacity: 1, on_full: 'close' } });
    assert.strictEqual(fx.apply(F, { name: '가상05', phone: '010-0000-0005' }, { contact: false }).code, 'ok');
    const rows = F.H.rows('a_', F.e);
    assert.deepStrictEqual([rows[0].phone, rows[0].consent_contact], ['', '0']);
    assert.notStrictEqual(rows[0].dedupe, '', '맞추기 키(HMAC)만');
    assert.ok(!rows[0].dedupe.includes('0000'));
    assert.strictEqual(fx.cancel(F, { name: '가상05', phone: '010-0000-0005' }).code, 'ok');
    assert.strictEqual(F.post({ op: 'count', e: F.e }).valid, 0);
    assert.strictEqual(F.H.rows('a_', F.e)[1].root, rows[0].rid);
    assert.strictEqual(fx.apply(F, { name: '가상06', phone: '010-0000-0006' }).code, 'ok');
  });

  t('속성 저장소: 맞는 사람이 없는 취소는 pp·rt를 남기지 않음', () => {
    const F = fx.setup({ kinds: ['apply'] });
    const before = [...F.H.props.keys()].filter((k) => /^(pp|rt):/.test(k)).length;
    for (let i = 0; i < 5; i++) assert.strictEqual(fx.cancel(F, { name: '가상9' + i, phone: '010-0000-009' + i }).code, 'ok');
    assert.strictEqual([...F.H.props.keys()].filter((k) => /^(pp|rt):/.test(k)).length, before);
    assert.strictEqual(F.H.rows('a_', F.e).length, 5, '취소 행은 씀(로컬이 확인)');
  });

  t('속성 저장소 한도: 거의 차면 행을 쓰기 전에 unavailable(행·카운터 안 바뀜), config는 quota, ping이 알림', () => {
    const F = fx.setup({ kinds: ['apply'] });
    fx.apply(F);
    const used = (H) => [...H.props].reduce((a, [k, v]) => a + Buffer.byteLength(k) + Buffer.byteLength(v), 0);
    // 다른 행사의 속성으로 저장소를 거의 채움(한도 500KB − 1KB)
    let i = 0;
    while (used(F.H) < 500 * 1024 - 1024 - 200) { F.H.props.set('pp:pFill00001:apply:' + String(i).padStart(22, '0'), 'x'.repeat(150)); i++; }
    const seq0 = F.H.props.get('seq:' + F.e + ':apply');
    const r = fx.apply(F, { name: '가상02', phone: '010-0000-0002' });
    assert.strictEqual(r.code, 'unavailable');
    assert.strictEqual(F.H.rows('a_', F.e).length, 1, '행을 쓰지 않음');
    assert.strictEqual(F.H.props.get('seq:' + F.e + ':apply'), seq0);
    const c = F.config('sign', F.page.sign(), undefined, { e: 'pOther0001' });
    assert.deepStrictEqual([c.ok, c.code], [false, 'quota']);
    const p = F.post({ op: 'ping' });
    assert.strictEqual(p.prop_full, true);
    assert.ok(p.prop_bytes > 0.9 * p.prop_quota);
  });
};
