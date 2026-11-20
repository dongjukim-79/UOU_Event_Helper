// 관리 op: ping 판·export seq 커서·clear·reply·purge·tokens·rotate
'use strict';
const assert = require('assert');
const { ADMIN, setup, submit, admin, newToken, tokenHash } = require('./fixtures');

module.exports = (t) => {
  t('ping: 앱 이름·판·code_sha·시간대·트리거·속성 사용량', () => {
    const { H } = setup();
    const p = admin(H, 'ping');
    assert.strictEqual(p.ok, true);
    assert.strictEqual(p.app, 'uou-event-helper-inbox');
    assert.strictEqual(p.script_version, 1);
    assert.ok(/^[0-9a-f]{64}$/.test(p.code_sha));
    assert.strictEqual(p.tz, 'Asia/Seoul');
    assert.strictEqual(p.trigger, false);
    assert.ok(p.prop_bytes > 0 && p.prop_quota === 500 * 1024);
    assert.strictEqual(p.rows, 0);
    H.ctx.installTrigger();
    assert.strictEqual(admin(H, 'ping').trigger, true);
    assert.ok(!JSON.stringify(p).includes(ADMIN));
  });

  t('export: after_seq 커서·limit·sid 뺀 열·next_seq', () => {
    const { H, tok } = setup();
    for (let i = 0; i < 5; i++) submit(H, tok.c01, { text: '가상 요청 ' + i }, { sid: 'sid-export-' + i });
    const p1 = admin(H, 'export', { after_seq: 0, limit: 2 });
    assert.deepStrictEqual(p1.columns, ['fr_id', 'seq', 'at', 'label', 'kind_user', 'module_hint', 'text', 'context',
      'app_version', 'status', 'reply', 'updated_at', 'final_at']);
    assert.strictEqual(p1.schema_version, 1);
    assert.deepStrictEqual(p1.rows.map((r) => r[1]), ['1', '2']);
    assert.strictEqual(p1.next_seq, 2);
    assert.ok(p1.rows.every((r) => r.length === p1.columns.length));
    const p2 = admin(H, 'export', { after_seq: p1.next_seq, limit: 100 });
    assert.deepStrictEqual(p2.rows.map((r) => r[6]), ['가상 요청 2', '가상 요청 3', '가상 요청 4']);
    assert.strictEqual(p2.next_seq, 5);
    const p3 = admin(H, 'export', { after_seq: 5 });
    assert.deepStrictEqual([p3.rows, p3.next_seq], [[], 5]);
    assert.ok(!JSON.stringify(p2).includes('sid-export'));
  });

  t('export: after_seq·limit 형식 검사, limit 상한 500', () => {
    const { H } = setup();
    for (const a of [-1, 1.5, '3']) assert.strictEqual(admin(H, 'export', { after_seq: a }).field, 'after_seq');
    for (const l of [0, 2.5, '9']) assert.strictEqual(admin(H, 'export', { limit: l }).field, 'limit');
    assert.strictEqual(admin(H, 'export', { limit: 9999 }).ok, true);
  });

  t('clear: 가져온 행의 text·context만 비움(상태·라벨 유지), 없는 번호는 missing', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    const b = submit(H, tok.c02);
    const ghost = 'A'.repeat(22);
    const r = admin(H, 'clear', { fr_ids: [a.fr_id, ghost] });
    assert.deepStrictEqual([r.ok, r.cleared, r.missing], [true, 1, [ghost]]);
    const rows = H.rows();
    assert.deepStrictEqual([rows[0].text, rows[0].context, rows[0].status, rows[0].label], ['', '', '접수', 'c01']);
    assert.ok(rows[1].text.length > 0);
    assert.strictEqual(H.post({ op: 'status', t: tok.c01 }).items[0].fr_id, a.fr_id);   // 상태 보기는 그대로
    assert.ok(b.ok);
    assert.strictEqual(admin(H, 'clear', { fr_ids: ['bad id'] }).code, 'bad_request');
    assert.strictEqual(admin(H, 'clear', { fr_ids: [] }).code, 'bad_request');
  });

  t('reply: 상태·답·updated_at, 최종 상태면 final_at(처음 날 유지), 최종이 아니면 비움', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    let r = admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '검토 중', reply: '' }] });
    assert.deepStrictEqual([r.updated, r.missing], [1, []]);
    assert.strictEqual(H.rows()[0].final_at, '');
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '답변', reply: '설정 화면에서 바꿀 수 있습니다.' }] });
    const f1 = H.rows()[0].final_at;
    assert.ok(!isNaN(Date.parse(f1)));
    H.clock.advance(3600000);
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '반영됨', reply: '다음 판에 넣었습니다.' }] });
    assert.strictEqual(H.rows()[0].final_at, f1);
    assert.notStrictEqual(H.rows()[0].updated_at, f1);
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '보류' }] });           // 보류도 최종(결정 42) — 처음 날 유지
    assert.deepStrictEqual([H.rows()[0].final_at, H.rows()[0].reply], [f1, '']);
    admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '검토 중' }] });
    assert.strictEqual(H.rows()[0].final_at, '');
  });

  t('reply: 상태 enum·답 1,000자·중복 번호·빈 목록 거부, 답의 수식 문자는 글자로', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    assert.strictEqual(admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: 'done' }] }).field, 'status');
    assert.strictEqual(admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '답변', reply: '가'.repeat(1001) }] }).field, 'reply');
    assert.strictEqual(admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '답변' }, { fr_id: a.fr_id, status: '보류' }] }).field, 'fr_id');
    assert.strictEqual(admin(H, 'reply', { items: [] }).field, 'items');
    assert.ok(admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '답변', reply: '=IMPORTXML("https://evil.example.com")' }] }).ok);
    assert.deepStrictEqual(H.rec.formulas, []);
    assert.strictEqual(H.post({ op: 'status', t: tok.c01 }).items[0].reply, '=IMPORTXML("https://evil.example.com")');
  });

  t('purge: 번호로 지우기 · expired:true는 기한 지난 행만', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01), b = submit(H, tok.c01);
    const r = admin(H, 'purge', { fr_ids: [a.fr_id] });
    assert.deepStrictEqual([r.deleted, r.remaining], [1, 1]);
    assert.strictEqual(H.rows()[0].fr_id, b.fr_id);
    const e = admin(H, 'purge', { expired: true });
    assert.deepStrictEqual([e.ok, e.deleted, e.remaining], [true, 0, 1]);
    assert.strictEqual(admin(H, 'purge', {}).code, 'bad_request');
  });

  t('tokens: add·exists·replace(옛 토큰 폐기)·revoke·list(해시 없음)', () => {
    const { H, tok } = setup();
    const t2 = newToken();
    assert.strictEqual(admin(H, 'tokens', { action: 'add', label: 'c01', token_sha: tokenHash(t2) }).code, 'exists');
    const before = submit(H, tok.c01);
    assert.ok(admin(H, 'tokens', { action: 'add', label: 'c01', token_sha: tokenHash(t2), replace: true }).ok);
    assert.strictEqual(submit(H, tok.c01).code, 'forbidden');                 // 옛 토큰은 끊김
    assert.ok(submit(H, t2).ok);
    assert.strictEqual(H.post({ op: 'status', t: t2 }).items.length, 2);       // 같은 라벨이라 옛 요청 상태도 보임
    assert.strictEqual(before.ok, true);
    const rv = admin(H, 'tokens', { action: 'revoke', label: 'c02' });
    assert.deepStrictEqual([rv.ok, rv.revoked], [true, 1]);
    assert.strictEqual(submit(H, tok.c02).code, 'forbidden');
    const ls = admin(H, 'tokens', { action: 'list' });
    assert.deepStrictEqual(ls.tokens.map((x) => [x.label, !!x.revoked_at]), [['c01', true], ['c02', true], ['c01', false]]);
    assert.ok(!JSON.stringify(ls).match(/[0-9a-f]{64}/));
  });

  t('tokens: 라벨 형식(admin·cNN)·해시 형식·같은 해시 재사용 거부', () => {
    const { H, tok } = setup();
    for (const lb of ['가상01', 'c1', 'C01', 'admin2', '=c01']) {
      assert.strictEqual(admin(H, 'tokens', { action: 'add', label: lb, token_sha: tokenHash(newToken()) }).field, 'label');
    }
    assert.strictEqual(admin(H, 'tokens', { action: 'add', label: 'c09', token_sha: 'abc' }).field, 'token_sha');
    assert.strictEqual(admin(H, 'tokens', { action: 'add', label: 'c09', token_sha: tokenHash(tok.c01) }).field, 'token_sha');
    assert.strictEqual(admin(H, 'tokens', { action: 'grant' }).field, 'action');
    const mine = newToken();
    assert.ok(admin(H, 'tokens', { action: 'add', label: 'admin', token_sha: tokenHash(mine) }).ok);
    assert.ok(submit(H, mine).ok);
    assert.strictEqual(H.rows()[0].label, 'admin');
  });

  t('rotate: 새 열쇠로 바꿈, 옛 열쇠 거부, 응답에 열쇠 없음, 형식·같은 열쇠 거부', () => {
    const { H } = setup();
    const nk = newToken(32);
    assert.strictEqual(admin(H, 'rotate', { new_key: 'short' }).field, 'new_key');
    assert.strictEqual(admin(H, 'rotate', { new_key: ADMIN }).field, 'new_key');
    const r = H.post({ op: 'rotate', key: ADMIN, new_key: nk });
    assert.deepStrictEqual(r, { ok: true, rotated: true });
    assert.strictEqual(admin(H, 'ping').code, 'forbidden');
    assert.strictEqual(H.post({ op: 'ping', key: nk }).ok, true);
  });

  t('관리 op 잠금 실패는 busy(쓰기 0)', () => {
    const { H, tok } = setup();
    const a = submit(H, tok.c01);
    H.clock.advance(2 * 3600000);
    admin(H, 'ping');                                                     // 게으른 만료를 먼저 돌려 둔다
    H.lock.failNext = 1;
    assert.strictEqual(admin(H, 'reply', { items: [{ fr_id: a.fr_id, status: '채택' }] }).code, 'busy');
    assert.strictEqual(H.rows()[0].status, '접수');
    H.lock.failNext = 1;
    assert.strictEqual(admin(H, 'clear', { fr_ids: [a.fr_id] }).code, 'busy');
    assert.ok(H.rows()[0].text.length > 0);
  });
};
