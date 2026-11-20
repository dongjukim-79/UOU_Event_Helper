// submit: 입력 길이·형식·주입 방지·상한·잠금·중복 보내기
'use strict';
const assert = require('assert');
const { ADMIN, DAY, setup, req, submit, admin } = require('./fixtures');
const FRID = /^[A-Za-z0-9_-]{22}$/;

module.exports = (t) => {
  t('submit: 한 행 추가, 라벨·접수 상태·seq 증가, 이름 칸 없음', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    const b = submit(H, tok.c02, { kind_user: 'bug', module_hint: null, context: null });
    assert.ok(a.ok && FRID.test(a.fr_id) && a.fr_id[0] !== '-' && !isNaN(Date.parse(a.at)));
    assert.ok(b.ok && b.fr_id !== a.fr_id);
    const rows = H.rows();
    assert.strictEqual(rows.length, 2);
    assert.deepStrictEqual(Object.keys(rows[0]), ['fr_id', 'seq', 'at', 'label', 'kind_user', 'module_hint', 'text', 'context',
      'app_version', 'status', 'reply', 'updated_at', 'final_at', 'sid']);
    assert.deepStrictEqual([rows[0].label, rows[0].status, rows[0].seq, rows[1].label, rows[1].seq], ['c01', '접수', '1', 'c02', '2']);
    assert.strictEqual(rows[0].app_version, 'g1a2b3c');                 // 상황 정보의 판을 옮겨 적음
    assert.deepStrictEqual(JSON.parse(rows[0].context), { app_version: 'g1a2b3c', os: 'macOS 15', route: '/events/:id/survey', module: 'survey', last_error_code: null });
    assert.strictEqual(rows[1].module_hint, '');
    assert.ok(!('seq' in a) && !('label' in a));                         // 동료에게는 번호·시각만
  });

  t('submit: kind_user는 enum만', () => {
    const { H, tok } = setup();
    for (const k of ['Feature', 'out_of_scope', '', null, 3]) {
      const r = submit(H, tok.c01, { kind_user: k });
      assert.deepStrictEqual([r.code, r.field], ['bad_request', 'kind_user']);
    }
    assert.strictEqual(H.rows().length, 0);
  });

  t('submit: module_hint는 ^[a-z0-9_]{1,40}$ 또는 빈 값', () => {
    const { H, tok } = setup();
    for (const m of ['Survey', '../x', 'a b', 'x'.repeat(41), '=1', 5]) {
      assert.strictEqual(submit(H, tok.c01, { module_hint: m }).field, 'module_hint');
    }
    assert.ok(submit(H, tok.c01, { module_hint: '' }).ok);
    assert.ok(submit(H, tok.c01, { module_hint: 'x'.repeat(40) }).ok);
  });

  t('submit: 본문 2,000자 상한·빈 본문 거부·제어문자와 방향 바꿈 문자 지움', () => {
    const { H, tok } = setup();
    assert.ok(submit(H, tok.c01, { text: '가'.repeat(2000) }).ok);
    assert.strictEqual(submit(H, tok.c01, { text: '가'.repeat(2001) }).field, 'text');
    assert.strictEqual(submit(H, tok.c01, { text: '   \n\t ' }).field, 'text');
    assert.strictEqual(submit(H, tok.c01, { text: 7 }).field, 'text');
    assert.ok(submit(H, tok.c01, { text: '첫 줄\r\n둘째\u0007 줄‮ 끝​' }).ok);
    assert.strictEqual(H.rows()[1].text, '첫 줄\n둘째 줄 끝');
  });

  t('submit: 상황 정보는 아는 칸만, route 80자·오류 코드 형식(메시지 본문 금지)', () => {
    const { H, tok } = setup();
    const ctx = { app_version: 'v1', os: 'macOS', route: '/requests', module: null, last_error_code: null };
    assert.strictEqual(submit(H, tok.c01, { context: Object.assign({}, ctx, { event_id: 'ev_1' }) }).field, 'context');
    assert.strictEqual(submit(H, tok.c01, { context: Object.assign({}, ctx, { route: '/' + 'x'.repeat(80) }) }).field, 'context.route');
    assert.strictEqual(submit(H, tok.c01, { context: Object.assign({}, ctx, { last_error_code: '저장 실패: 가상01 님' }) }).field, 'context.last_error_code');
    assert.strictEqual(submit(H, tok.c01, { context: Object.assign({}, ctx, { module: 'Roster' }) }).field, 'context.module');
    assert.strictEqual(submit(H, tok.c01, { context: { os: 'x', route: '/' } }).field, 'context.app_version');
    assert.strictEqual(submit(H, tok.c01, { context: [1] }).field, 'context');
    assert.ok(submit(H, tok.c01, { context: Object.assign({}, ctx, { last_error_code: 'webapp_key' }) }).ok);
  });

  t('submit: 셀 앞 수식 문자(= + - @, 전각, 탭)는 글자로 저장(주입 방지)', () => {
    const { H, tok } = setup();
    const evil = ['=HYPERLINK("https://evil.example.com","x")', '+1+1', '-2', '@SUM(A1)', '＝1', '－1', '\t=1', '  =1'];
    for (const s of evil) assert.ok(submit(H, tok.c01, { text: s + ' 가상 요청' }).ok);
    assert.deepStrictEqual(H.rec.formulas, []);
    const texts = H.rows().map((r) => r.text);
    assert.strictEqual(texts[0], '=HYPERLINK("https://evil.example.com","x") 가상 요청');
    assert.ok(texts.every((x) => !x.startsWith('#FORMULA')));
    assert.ok(H.rows().every((r) => FRID.test(r.fr_id)));
  });

  t('submit: 라벨(토큰)당 24시간 20건, 넘으면 rate·다른 라벨은 그대로·하루 지나면 다시', () => {
    const { H, tok } = setup();
    for (let i = 0; i < 20; i++) {
      assert.ok(submit(H, tok.c01, { text: '가상 요청 ' + i }).ok);
      H.clock.advance(61000);                                          // 분당 상한은 피한다
    }
    assert.strictEqual(submit(H, tok.c01).code, 'rate');
    assert.ok(submit(H, tok.c02).ok);
    H.clock.advance(DAY);
    assert.ok(submit(H, tok.c01).ok);
    assert.strictEqual(H.rows().length, 22);
  });

  t('submit: 전체 분당 30건, 넘으면 rate·다음 분에는 다시', () => {
    const { H, tok } = setup();
    const start = Date.now() + H.clock.offset;
    H.clock.advance(60000 - (start % 60000) + 10);                     // 분 경계 바로 뒤에서 시작
    let ok = 0;
    for (let i = 0; i < 31; i++) {
      const r = submit(H, i % 2 ? tok.c01 : tok.c02, { text: '분당 ' + i });
      if (r.ok) ok++; else assert.strictEqual(r.code, 'rate');
    }
    assert.strictEqual(ok, 30);
    H.clock.advance(60000);
    assert.ok(submit(H, tok.c01).ok);
  });

  t('submit: 하루 상한·중복으로 거절된 시도는 전체 분당 상한을 쓰지 않는다(토큰 하나로 동료 제출을 막지 못함)', () => {
    const { H, tok } = setup();
    for (let i = 0; i < 20; i++) {
      assert.ok(submit(H, tok.c01, { text: '가상 요청 ' + i }).ok);
      H.clock.advance(61000);
    }
    const start = Date.now() + H.clock.offset;
    H.clock.advance(60000 - (start % 60000) + 10);                     // 분 경계 바로 뒤
    for (let i = 0; i < 40; i++) assert.strictEqual(submit(H, tok.c01, { text: '넘침 ' + i }).code, 'rate');
    assert.ok(submit(H, tok.c02).ok);                                  // 다른 동료는 그대로 보낼 수 있다
    for (let i = 0; i < 10; i++) assert.ok(submit(H, tok.c02, { text: '중복' }, { sid: 'sid-dup-000001' }).ok);
    let ok = 0;
    for (let i = 0; i < 40; i++) if (submit(H, tok.c02, { text: '분당 ' + i }).ok) ok++;
    assert.strictEqual(ok, 18);                                        // c02의 하루 20건까지(분당 30건에는 닿지 않음)
    assert.strictEqual(H.rows().length, 20 + 20);
  });

  t('submit: 같은 sid로 다시 보내면 같은 fr_id(dup), 새 행 없음 · sid 형식 검사', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01, {}, { sid: 'sid-0001-abcd' });
    const b = submit(H, tok.c01, { text: '바뀐 글' }, { sid: 'sid-0001-abcd' });
    assert.ok(a.ok && b.ok && b.dup === true && b.fr_id === a.fr_id);
    assert.strictEqual(H.rows().length, 1);
    const c = submit(H, tok.c02, {}, { sid: 'sid-0001-abcd' });         // 다른 라벨은 따로
    assert.ok(c.ok && !c.dup && c.fr_id !== a.fr_id);
    assert.strictEqual(submit(H, tok.c01, {}, { sid: '-bad' }).field, 'sid');
  });

  t('submit: 잠금(tryLock) 실패면 busy, 아무것도 쓰지 않고 잠금을 풀지 않음', () => {
    const { H, tok } = setup();
    H.clock.advance(2 * 3600000);                                      // 게으른 만료가 잠금을 먼저 쓰지 않게 해 둔 뒤
    H.post({ op: 'status', t: tok.c01 });
    H.lock.failNext = 1;
    const before = H.lock.releaseUnheld;
    assert.strictEqual(submit(H, tok.c01).code, 'busy');
    assert.strictEqual(H.rows().length, 0);
    assert.strictEqual(H.lock.releaseUnheld, before);
    assert.strictEqual(H.lock.held, false);
  });

  t('submit: 속성 SEQ를 잃어도 seq는 시트 최대값 위로 이어진다(가져오기 커서 보존)', () => {
    const { H, tok } = setup();
    submit(H, tok.c01); submit(H, tok.c01);
    H.props.delete('SEQ');
    submit(H, tok.c01);
    assert.deepStrictEqual(H.rows().map((r) => r.seq), ['1', '2', '3']);
  });

  t('submit: req가 객체가 아니면 bad_request(req)', () => {
    const { H, tok } = setup();
    for (const r of [null, [], 'x']) assert.strictEqual(H.post({ op: 'submit', t: tok.c01, req: r }).field, 'req');
  });
};
