// 자격 두 층(S9)·균일 응답·주소에 자격 금지·본문 형식
'use strict';
const assert = require('assert');
const { ADMIN, setup, req, submit, admin, newToken, tokenHash, create } = require('./fixtures');

module.exports = (t) => {
  t('균일 응답: 토큰 없음·틀림·폐기·섞임·주소 자격·모르는 op가 모두 같은 forbidden 원문', () => {
    const { H, tok } = setup();
    assert.strictEqual(admin(H, 'tokens', { action: 'revoke', label: 'c02' }).ok, true);
    const body = (o) => JSON.stringify(Object.assign({ op: 'submit', req: req() }, o));
    const outs = [
      H.raw(body({})),                                                 // 토큰 없음
      H.raw(body({ t: newToken() })),                                  // 등록 안 된 토큰
      H.raw(body({ t: tok.c02 })),                                     // 폐기된 토큰
      H.raw(body({ t: tok.c01, key: ADMIN })),                         // 두 자격 섞음
      H.raw(body({ t: tok.c01 }), { t: tok.c01 }),                     // 주소에 토큰
      H.raw(body({ t: tok.c01 }), { key: ADMIN }),                     // 주소에 열쇠
      H.raw(JSON.stringify({ op: 'drop_all', t: tok.c01 })),           // 모르는 op(자격 없음)
      H.raw(JSON.stringify({ op: 'export', t: tok.c01 })),             // 동료 토큰으로 관리 op
      H.raw(JSON.stringify({ op: 'export', key: 'x'.repeat(43) })),     // 틀린 관리 열쇠
      H.raw(JSON.stringify({ op: 'status', t: 'short' })),             // 형식 밖 토큰
      H.raw('not json'), H.raw('[1,2]'), H.raw(''),
    ];
    for (const o of outs) assert.strictEqual(o, '{"ok":false,"code":"forbidden"}');
    assert.strictEqual(H.rows().length, 0);
  });

  t('주소 매개변수로 온 자격은 맞는 값이어도 거부', () => {
    const { H, tok } = setup();
    assert.strictEqual(H.post({ op: 'ping', key: ADMIN }, { key: ADMIN }).code, 'forbidden');
    assert.strictEqual(H.post({ op: 'status', t: tok.c01 }, { t: tok.c01 }).code, 'forbidden');
  });

  t('관리 열쇠: 속성 없음·32자 미만이면 관리 요청 전부 거부', () => {
    const H = create({ props: {} });
    assert.strictEqual(H.post({ op: 'ping', key: ADMIN }).code, 'forbidden');
    const short = 'k'.repeat(31);
    const H2 = create({ props: { ADMIN_KEY: short } });
    assert.strictEqual(H2.post({ op: 'ping', key: short }).code, 'forbidden');
  });

  t('관리 열쇠로 동료 op(submit·status)를 부르면 거부 — 두 층을 섞지 않는다', () => {
    const { H } = setup();
    assert.strictEqual(H.post({ op: 'submit', key: ADMIN, req: req() }).code, 'forbidden');
    assert.strictEqual(H.post({ op: 'status', key: ADMIN }).code, 'forbidden');
    assert.strictEqual(H.rows().length, 0);
  });

  t('관리 열쇠가 맞고 op만 모르면 bad_op', () => {
    const { H } = setup();
    assert.strictEqual(admin(H, 'drop_all').code, 'bad_op');
    assert.strictEqual(admin(H, 'config').code, 'bad_op');               // 5단계 op는 요청함에 없다
  });

  t('doGet은 늘 forbidden(화면 없음)', () => {
    const { H } = setup();
    const out = JSON.parse(H.ctx.doGet({ parameter: { t: 'x' } }).getContent());
    assert.deepStrictEqual(out, { ok: false, code: 'forbidden' });
  });

  t('본문 상한(1,000,000자) 넘으면 거부', () => {
    const { H, tok } = setup();
    const big = JSON.stringify({ op: 'submit', t: tok.c01, req: req(), pad: 'x'.repeat(1000001) });
    assert.strictEqual(H.post(big).code, 'forbidden');
  });

  t('공개 함수는 doGet·doPost·purgeExpired·installTrigger뿐(그 밖은 이름 끝 _)', () => {
    const { H } = setup();
    const fns = Object.keys(H.ctx).filter((k) => typeof H.ctx[k] === 'function' && !k.endsWith('_'));
    const builtins = new Set(['parseInt', 'parseFloat', 'isNaN', 'String', 'Number', 'Array', 'Object', 'RegExp', 'Error', 'Boolean', 'Date']);
    assert.deepStrictEqual(fns.filter((f) => !builtins.has(f)).sort(), ['doGet', 'doPost', 'installTrigger', 'purgeExpired']);
  });

  t('로그를 남기지 않는다(토큰·열쇠·본문 0건)', () => {
    const { H, tok } = setup();
    submit(H, tok.c01);
    H.post({ op: 'status', t: tok.c01 });
    admin(H, 'export');
    H.post({ op: 'submit', t: newToken(), req: req() });
    assert.deepStrictEqual(H.rec.logs, []);
  });

  t('토큰은 해시로만 저장(tokens 탭에 원문 없음, 속성에도 없음)', () => {
    const { H, tok } = setup();
    const dump = JSON.stringify([...H.sheets.values()].map((s) => s._rows)) + JSON.stringify([...H.props]);
    assert.ok(!dump.includes(tok.c01) && !dump.includes(tok.c02));
    assert.ok(dump.includes(tokenHash(tok.c01)));
  });
};
