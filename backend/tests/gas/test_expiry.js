// 삭제 기한(질문 9, 2-9): 게으른 만료·매일 트리거·값 없는 log:<e>·count의 기록 받기
'use strict';
const assert = require('assert');
const fx = require('./fixtures');

module.exports = (t) => {
  t('질문 9 게으른 만료: 기한 지난 종류의 탭·속성을 지우고 값 없는 log:<e>를 남김(다른 종류는 그대로)', () => {
    const F = fx.setup({ apply: { purge_by: fx.iso(Date.now() + 3600e3) } });
    fx.apply(F); fx.apply(F, { name: '가상02', phone: '010-0000-0002' }); fx.sign(F);
    F.H.clock.advance(2 * 3600e3);
    const out = F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent();
    assert.ok(out.includes('링크가 올바르지 않습니다'), '지운 페이지 링크는 거부');
    assert.strictEqual(F.H.sheet('a_', F.e), null);
    const left = [...F.H.props.keys()].filter((k) => k.includes(F.e)).sort();
    assert.ok(!left.some((k) => /:apply/.test(k)), left.join(','));
    assert.ok(F.H.sheet('s_', F.e), '서명 탭은 기한 전이라 남음');
    const ev = JSON.parse(F.H.props.get('ev:' + F.e));
    assert.deepStrictEqual(Object.keys(ev.pages).sort(), ['sign', 'survey']);
    const log = JSON.parse(F.H.props.get('log:' + F.e));
    assert.strictEqual(log.items.length, 1);
    assert.deepStrictEqual(Object.keys(log.items[0]).sort(), ['at', 'deleted', 'kind', 'trigger']);
    assert.deepStrictEqual([log.items[0].kind, log.items[0].deleted, log.items[0].trigger], ['apply', 2, 'lazy']);
    assert.ok(!JSON.stringify(log).includes('가상'), '기록에 값 없음');
  });

  t('질문 9 게으른 만료: 다른 행사 화면·관리 요청·제출에서도 돌고, 한 번에 한 행사만', () => {
    const A = fx.setup({ e: 'pTestAAAA1', apply: { purge_by: fx.iso(Date.now() + 1000) } });
    // 같은 하네스에 두 번째·세 번째 행사
    const mk = (e) => {
      const page = Object.assign(A.page.survey(), { purge_by: fx.iso(Date.now() + 1000) });
      assert.ok(A.config('survey', page, fx.SURVEY_Q, { e }).ok);
    };
    mk('pTestBBBB2'); mk('pTestCCCC3');
    A.H.clock.advance(5000);
    const due = () => [...A.H.props.keys()].filter((k) => /^q:pTest(AAAA1:apply|BBBB2:survey|CCCC3:survey)$/.test(k)).length;
    assert.strictEqual(due(), 3);
    A.H.ctx.expireOne_(new (A.H.ctx.Date)());
    assert.strictEqual(due(), 2, '한 번에 한 행사의 한 종류');
    A.post({ op: 'ping' });
    assert.strictEqual(due(), 1, '관리 요청에서도');
    A.H.ctx.submit({});
    assert.strictEqual(due(), 0, '제출에서도');
    assert.ok(A.H.props.has('ev:pTestAAAA1'), '기한 전 종류(서명·만족도)는 남음');
    assert.ok(!A.H.props.has('ev:pTestBBBB2') && !A.H.props.has('ev:pTestCCCC3'));
  });

  t('질문 9 트리거 함수 purgeExpired: 기한 지난 행사 전부 지움, 기한 전 행사는 그대로', () => {
    const F = fx.setup({ apply: { purge_by: fx.iso(Date.now() + 600e3) }, sign: { purge_by: fx.iso(Date.now() + 600e3) }, survey: { purge_by: fx.iso(Date.now() + 10 * fx.H24) } });
    fx.apply(F); fx.sign(F); fx.survey(F);
    F.H.clock.advance(3600e3);
    const n = F.H.ctx.purgeExpired();
    assert.strictEqual(n, 2);
    assert.deepStrictEqual([...F.H.sheets.keys()], ['v_' + F.e]);
    assert.ok(F.H.props.has('ev:' + F.e));
    assert.deepStrictEqual(JSON.parse(F.H.props.get('log:' + F.e)).items.map((x) => x.kind + ':' + x.trigger).sort(), ['apply:expired', 'sign:expired']);
    assert.strictEqual(F.H.lock.held, false);
  });

  t('질문 9 모든 종류가 만료되면 행사 속성(ev·q·cnt·seq·valid·wl·rt·pp)을 모두 지우고 log만 남김', () => {
    const F = fx.setup({ apply: { purge_by: fx.iso(Date.now() + 600e3), capacity: 5 }, sign: { purge_by: fx.iso(Date.now() + 600e3) }, survey: { purge_by: fx.iso(Date.now() + 600e3) } });
    fx.apply(F); fx.sign(F); fx.survey(F);
    F.H.clock.advance(3600e3);
    F.H.ctx.purgeExpired();
    assert.deepStrictEqual([...F.H.props.keys()].filter((k) => k !== 'ADMIN_KEY'), ['log:' + F.e]);
    assert.strictEqual(F.H.sheets.size, 0);
  });

  t('2-9 count·ping이 만료 기록을 알리고, ack_log(그 시각)일 때만 지움', () => {
    const F = fx.setup({ apply: { purge_by: fx.iso(Date.now() + 600e3) } });
    fx.apply(F);
    F.H.clock.advance(3600e3);
    F.H.ctx.purgeExpired();
    const ping = F.post({ op: 'ping' });
    const at = ping.expired[F.e];
    assert.ok(at);
    const c = F.post({ op: 'count', e: F.e });
    assert.strictEqual(c.log_at, at);
    assert.deepStrictEqual(c.log.map((x) => [x.kind, x.deleted, x.trigger]), [['apply', 1, 'expired']]);
    assert.strictEqual(c.log_acked, false);
    assert.strictEqual(F.post({ op: 'count', e: F.e, ack_log: '2000-01-01T00:00:00.000Z' }).log_acked, false);
    assert.ok(F.H.props.has('log:' + F.e));
    assert.strictEqual(F.post({ op: 'count', e: F.e, ack_log: at }).log_acked, true);
    assert.ok(!F.H.props.has('log:' + F.e));
    assert.deepStrictEqual(F.post({ op: 'ping' }).expired, {});
  });

  t('질문 9 기한이 지나지 않았으면 아무것도 지우지 않음', () => {
    const F = fx.setup();
    fx.apply(F);
    F.H.clock.advance(3600e3);
    assert.strictEqual(F.H.ctx.purgeExpired(), 0);
    assert.strictEqual(F.H.rows('a_', F.e).length, 1);
    assert.ok(!F.H.props.has('log:' + F.e));
  });
};
