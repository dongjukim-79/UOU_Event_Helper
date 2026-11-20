// 요청함 시험 공용 준비물 — 지어낸 값만(가상NN, example.com).
'use strict';
const assert = require('assert');
const { create, newToken, tokenHash } = require('./harness');

const ADMIN = newToken(32);                               // 43자 시험 관리 열쇠(지어낸 값)
const DAY = 86400000;

// 관리 열쇠가 든 하네스 + 동료 토큰 두 개(c01·c02)를 등록해 둔다
function setup(opts = {}) {
  const H = create(Object.assign({ props: { ADMIN_KEY: ADMIN } }, opts));
  const tok = { c01: newToken(), c02: newToken(), admin: newToken() };
  for (const label of opts.labels || ['c01', 'c02']) {
    const r = H.post({ op: 'tokens', key: ADMIN, action: 'add', label, token_sha: tokenHash(tok[label]) });
    assert.strictEqual(r.ok, true, JSON.stringify(r));
  }
  return { H, tok };
}

function req(over = {}) {
  return Object.assign({
    kind_user: 'feature', module_hint: 'survey', text: '만족도 결과를 막대그래프로 보고 싶습니다.',
    context: { app_version: 'g1a2b3c', os: 'macOS 15', route: '/events/:id/survey', module: 'survey', last_error_code: null },
  }, over);
}

const submit = (H, t, r, extra) => H.post(Object.assign({ op: 'submit', t, req: req(r) }, extra || {}));
const admin = (H, op, args) => H.post(Object.assign({ op, key: ADMIN }, args || {}));

module.exports = { ADMIN, DAY, setup, req, submit, admin, newToken, tokenHash, create };
