// 접근·화면(R1·R3·R4·R6, 4-3·4-6, 2-8 국외 보관 고지)
'use strict';
const assert = require('assert');
const fx = require('./fixtures');

const GENERIC = '링크가 올바르지 않습니다';

module.exports = (t) => {
  t('R1 doGet: 토큰 없음·한 글자 틀림·다른 종류 토큰이 모두 같은 일반 화면(행사명 없음)', () => {
    const F = fx.setup();
    const bad = [
      { e: F.e, p: 'a' },
      { e: F.e, p: 'a', t: F.tok.a.slice(0, -1) + (F.tok.a.slice(-1) === 'A' ? 'B' : 'A') },
      { e: F.e, p: 's', t: F.tok.a },
      { e: F.e, p: 'v', t: F.tok.s },
      { e: F.e, p: 'x', t: F.tok.a },
      {},
    ];
    const pages = bad.map((p) => F.H.get(p).getContent());
    pages.forEach((h) => { assert.ok(h.includes(GENERIC)); assert.ok(!h.includes(fx.FACTS.title)); assert.ok(!h.includes('ctx')); });
    assert.strictEqual(new Set(pages).size, 1, '실패 이유를 구분하지 않는 한 가지 답');
  });

  t('R1 doGet: e 경로 주입·형식 밖 e는 거부', () => {
    const F = fx.setup();
    for (const e of ['../pTest00001', 'pTest00001/..', 'PTEST00001', 'p123', 'pTest00001x', 'pTest0000!', '']) {
      assert.ok(F.H.get({ e, p: 'a', t: F.tok.a }).getContent().includes(GENERIC), e);
    }
  });

  t('R1 submit: 화면을 연 뒤 토큰을 바꿔 내면 거부(안에서 다시 검사)', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(3500);
    const p = fx.payloadFor(F, ctx, { fields: { name: '가상01', affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } });
    p.access = Object.assign({}, p.access, { t: F.tok.s });
    assert.strictEqual(F.H.submit(p).code, 'invalid');
    p.access = { e: F.e, p: 'a' };
    assert.strictEqual(F.H.submit(p).code, 'invalid');
    p.access = Object.assign({}, ctx.access);
    p.kind = 'sign';
    assert.strictEqual(F.H.submit(p).code, 'invalid', '종류 불일치');
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
  });

  t('R3 doGet: 주소에 key가 오면 올바른 토큰이어도 거부', () => {
    const F = fx.setup();
    assert.ok(F.H.get({ e: F.e, p: 'a', t: F.tok.a, key: F.admin }).getContent().includes(GENERIC));
    assert.ok(F.H.get({ e: F.e, p: 'a', t: F.tok.a, key: '' }).getContent().includes(GENERIC));
  });

  t('R4 doGet: 일반 오류 화면에 서비스 이름·판·행사 목록 없음', () => {
    const F = fx.setup();
    const h = F.H.get({ health: '1' }).getContent();
    assert.ok(h.includes(GENERIC));
    for (const s of ['uou-event-helper', 'script_version', 'version', F.e, 'Code.gs']) assert.ok(!h.includes(s), s);
  });

  t('4-3 doGet: 올바른 토큰 → Page 템플릿, viewport는 addMetaTag, 제목은 setTitle, ALLOWALL 없음', () => {
    const F = fx.setup();
    const out = F.H.get({ e: F.e, p: 'a', t: F.tok.a });
    assert.strictEqual(out._meta.viewport, 'width=device-width, initial-scale=1');
    assert.strictEqual(out._title, fx.FACTS.title + ' — 참가 신청');
    assert.strictEqual(F.H.rec.xframe.length, 0);
    const ctx = fx.ctxOf(out);
    assert.strictEqual(ctx.kind, 'apply');
    assert.ok(!('tokens' in ctx) && !JSON.stringify(ctx).includes(F.admin), '맥락에 관리 열쇠·토큰 해시 없음');
    assert.ok(!JSON.stringify(ctx).includes('"h":'), '토큰 해시 없음');
  });

  t('4-4 ctxJson: 행사명에 </script>가 있어도 스크립트가 끊기지 않음(<?!= ?>는 ctxJson 한 곳)', () => {
    const F = fx.setup({ facts: { title: '가상 </script><script>alert(1)</script> 행사' } });
    const html = F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent();
    const inside = html.split('<script id="ctx" type="application/json">')[1].split('</script>')[0];
    assert.ok(!inside.includes('<'), 'ctx 안에 < 없음');
    assert.strictEqual(fx.ctxOf(F.H.get({ e: F.e, p: 'a', t: F.tok.a })).facts.title, '가상 </script><script>alert(1)</script> 행사');
  });

  t('R6 시간 창: 열기 전·마감 뒤 화면은 행사명·기간과 안내, 제출은 closed/not_open', () => {
    const F = fx.setup({ apply: { from: fx.iso(Date.now() + 3600e3), to: fx.iso(Date.now() + 7200e3) } });
    const h = F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent();
    assert.ok(h.includes('접수 기간이 아닙니다') && h.includes(fx.FACTS.title) && h.includes('2026. 12. 1.(화)'));
    F.H.clock.advance(3 * 3600e3);
    const h2 = F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent();
    assert.ok(h2.includes('마감되었습니다'));
  });

  t('R6 시간 창: 화면을 연 뒤 마감 시각이 지나면 제출은 closed', () => {
    const F = fx.setup({ apply: { to: fx.iso(Date.now() + 10e3) } });
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(20e3);
    const r = F.H.submit(fx.payloadFor(F, ctx, { fields: { name: '가상01', affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } }));
    assert.strictEqual(r.code, 'closed');
  });

  t('상태: draft는 not_open, closed는 마감, test는 시간 창 밖이어도 열림(시험 제출)', () => {
    const F = fx.setup({ apply: { status: 'draft' } });
    assert.ok(F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent().includes('접수 기간이 아닙니다'));
    const G = fx.setup({ apply: { status: 'test', from: fx.iso(Date.now() + 30 * fx.H24), to: fx.iso(Date.now() + 31 * fx.H24) } });
    const ctx = fx.open(G, 'a');
    assert.ok(ctx && ctx.test === true);
    const r = fx.apply(G);
    assert.strictEqual(r.code, 'ok');
    assert.strictEqual(G.H.rows('a_', G.e)[0].test, '1');
  });

  t('질문 5 under14: 신청·서명 화면과 제출을 막고 만족도는 연다', () => {
    const F = fx.setup({ common: { under14: true } });
    assert.ok(F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent().includes('법정대리인'));
    assert.ok(F.H.get({ e: F.e, p: 's', t: F.tok.s }).getContent().includes('법정대리인'));
    assert.ok(fx.open(F, 'v'), '만족도는 열림');
    const G = fx.setup();
    const ctx = fx.open(G, 'a');
    // 화면을 연 뒤 under14로 바뀐 경우
    const ev = JSON.parse(G.H.props.get('ev:' + G.e)); ev.under14 = true; G.H.props.set('ev:' + G.e, JSON.stringify(ev));
    G.H.clock.advance(3500);
    assert.strictEqual(G.H.submit(fx.payloadFor(G, ctx, { fields: { name: '가상01', affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } })).code, 'under14');
  });

  t('2-8 국외 보관 고지 ⓐ: 신청 페이지가 저장하는 개인정보 열이 모두 항목에 있음', () => {
    const F = fx.setup();
    const items = fx.open(F, 'a').abroad_items;
    const M = F.H.ctx.ABROAD_ITEM;
    for (const col of ['name', 'affiliation', 'position', 'phone', 'email', 'car_plate', 'attendance', 'sub_events']) assert.ok(items.includes(M[col]), col);
    assert.ok(items.includes(M.q) && items.includes(M.consent));
    const sitems = fx.open(F, 's').abroad_items;
    for (const col of ['name', 'affiliation', 'position', 'sig_png', 'at']) assert.ok(sitems.includes(M[col]), col);
    const vitems = fx.open(F, 'v').abroad_items;
    for (const k of ['score', 'text', 'group']) assert.ok(vitems.includes(M[k]), k);
  });

  t('2-8 국외 보관 고지 ⓐ: 묻지 않는 칸은 항목에서 빠짐(실제 저장 열 그대로)', () => {
    const F = fx.setup({ apply: { ask: { position: false, phone: false, email: true, car: false }, parking: false, sub_events: [] } });
    const items = fx.open(F, 'a').abroad_items;
    const M = F.H.ctx.ABROAD_ITEM;
    assert.ok(!items.includes(M.position) && !items.includes(M.phone) && !items.includes(M.car_plate) && !items.includes(M.sub_events));
    assert.ok(items.includes(M.email));
  });

  t('2-8 화면 맥락: 동의 문구에 끼울 값(삭제 기한·이전받는 자 연락처·문의처)만 있고 동의 상자 기본값은 화면 몫', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    assert.strictEqual(ctx.purge_by, '2026. 12. 10.(목)');
    assert.strictEqual(ctx.google_contact, '가상 개인정보 문의 경로');
    assert.strictEqual(ctx.facts.contact, fx.FACTS.contact);
    assert.strictEqual(ctx.apply.consent.parking_recipient, '가상 주차 관리 업체');
  });

  t('공개 토큰: 서명 공용 QR을 끈 행사는 p=s 토큰으로 못 엶, 현장 모드를 끈 행사는 p=k 못 엶', () => {
    const F = fx.setup({ sign: { shared: false, kiosk: false, personal: true } });
    assert.ok(F.H.get({ e: F.e, p: 's', t: F.tok.s }).getContent().includes(GENERIC));
    assert.ok(F.H.get({ e: F.e, p: 'k', t: F.tok.k }).getContent().includes(GENERIC));
  });
};
