// status(자기 라벨 행만·원문 없음·이슈 번호 없음)·보관(최종 + 90일 행 삭제: 게으른 만료 + 트리거)·속성
'use strict';
const assert = require('assert');
const { DAY, setup, submit, admin } = require('./fixtures');

module.exports = (t) => {
  t('status: 그 토큰 라벨의 행만, 원문·상황 정보·라벨·seq 없이(S14)', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01, { text: '가상 요청 A' });
    submit(H, tok.c02, { text: '가상 요청 B — 다른 동료' });
    const b = submit(H, tok.c01, { text: '가상 요청 C' });
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '답변', reply: '가상 답' }] });
    const s = H.post({ op: 'status', t: tok.c01 });
    assert.strictEqual(s.ok, true);
    assert.deepStrictEqual(s.items.map((x) => x.fr_id), [b.fr_id, a.fr_id]);        // 최근 것부터
    for (const it of s.items) assert.deepStrictEqual(Object.keys(it).sort(), ['at', 'fr_id', 'reply', 'status', 'updated_at']);
    assert.deepStrictEqual([s.items[1].status, s.items[1].reply], ['답변', '가상 답']);
    const dump = JSON.stringify(s);
    assert.ok(!dump.includes('가상 요청') && !dump.includes('c01') && !dump.includes('c02') && !dump.includes('issue'));
  });

  t('status: fr_ids로 거르기(남의 번호를 넣어도 안 보임)·형식 검사', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    const other = submit(H, tok.c02);
    const s = H.post({ op: 'status', t: tok.c01, fr_ids: [a.fr_id, other.fr_id] });
    assert.deepStrictEqual(s.items.map((x) => x.fr_id), [a.fr_id]);
    assert.strictEqual(H.post({ op: 'status', t: tok.c01, fr_ids: ['x'] }).code, 'bad_request');
  });

  t('보관: 최종 상태 + 90일 지난 행은 다음 요청 때 게으른 만료로 지움(최종 아님·89일은 남김)', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01, { text: '최종 A' });
    const b = submit(H, tok.c01, { text: '검토 중 B' });
    const c = submit(H, tok.c01, { text: '최종 C(늦게)' });
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '반영됨' }, { fr_id: b.fr_id, status: '검토 중' }] });
    H.clock.advance(DAY);
    admin(H, 'reply', { items: [{ fr_id: c.fr_id, status: '범위 밖', reply: '앱 범위 밖입니다.' }] });
    H.clock.advance(89 * DAY + 3600000);                          // a는 90일 지남, c는 89일
    const s = H.post({ op: 'status', t: tok.c01 });                // 동료 요청에서도 게으른 만료가 돈다
    assert.deepStrictEqual(s.items.map((x) => x.fr_id).sort(), [b.fr_id, c.fr_id].sort());
    assert.deepStrictEqual(H.rows().map((r) => r.fr_id).sort(), [b.fr_id, c.fr_id].sort());
    const log = JSON.parse(H.props.get('LOG'));
    assert.deepStrictEqual([log.deleted, log.trigger], [1, 'lazy']);
    assert.ok(!H.props.get('LOG').includes(a.fr_id));               // 기록에는 수만
  });

  t('보관: 게으른 만료는 한 시간에 한 번까지', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '답변' }] });
    H.clock.advance(90 * DAY + 10);
    admin(H, 'ping');
    assert.strictEqual(H.rows().length, 0);
    const b = submit(H, tok.c01);
    admin(H, 'reply', { items: [{ fr_id: b.fr_id, status: '답변' }] });
    H.props.set('EXP_AT', String(Date.now() + H.clock.offset + 90 * DAY));   // 방금 돈 것으로
    H.clock.advance(90 * DAY + 10);
    admin(H, 'ping');
    assert.strictEqual(H.rows().length, 1);
  });

  t('보관: 트리거 purgeExpired가 기한 지난 행을 지우고 installTrigger는 한 번만 설치', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '중복' }] });
    H.clock.advance(91 * DAY);
    assert.strictEqual(H.ctx.purgeExpired(), 1);
    assert.strictEqual(H.rows().length, 0);
    assert.strictEqual(JSON.parse(H.props.get('LOG')).trigger, 'expired');
    assert.strictEqual(H.ctx.installTrigger(), '켰습니다');
    assert.strictEqual(H.ctx.installTrigger(), '이미 켜져 있습니다');
    assert.deepStrictEqual(H.triggers.map((x) => [x.fn, x.kind, x.days]), [['purgeExpired', 'time', 1]]);
    H.lock.failNext = 1;
    assert.strictEqual(H.ctx.purgeExpired(), 0);                    // 잠금 실패면 아무것도 안 함
  });

  t('속성: 요청 데이터는 속성에 두지 않는다(ADMIN_KEY·SEQ·EXP_AT·LOG뿐), 값 하나 8,500바이트 상한 안', () => {
    const { H, tok } = setup();
    for (let i = 0; i < 5; i++) { submit(H, tok.c01, { text: '가'.repeat(2000) }); H.clock.advance(61000); }
    const keys = [...H.props.keys()].sort();
    assert.ok(keys.every((k) => ['ADMIN_KEY', 'EXP_AT', 'LOG', 'SEQ'].includes(k)), keys.join(','));
    for (const [k, v] of H.props) assert.ok(Buffer.byteLength(k + v, 'utf8') < 8500);
    assert.ok(admin(H, 'ping').prop_bytes < 1000);
  });

  t('속성: 기록(LOG)이 8,500바이트를 넘을 일이 생기면 쓰지 않는다(putJson_ 상한)', () => {
    const { H } = setup();
    assert.throws(() => H.ctx.putJson_('LOG', { pad: 'x'.repeat(9000) }), /too_large/);
    assert.ok(!H.props.has('LOG') || H.props.get('LOG').length < 8500);
  });
};
