// 파이썬 시험이 Code.gs 안 값·함수를 대조할 때 부르는 도구. 표준 입력 JSON → 표준 출력 JSON.
// 요청: {consts: true, neutral: [...], sha256: [...], derive: {admin, purpose, e, v}, link: {admin, e, params}}
'use strict';
const { create, tokenHash } = require('./harness');
const fx = require('./fixtures');

let raw = '';
process.stdin.on('data', (c) => (raw += c));
process.stdin.on('end', () => {
  const req = JSON.parse(raw || '{}');
  const out = {};
  const admin = (req.link && req.link.admin) || (req.derive && req.derive.admin) || (req.roundtrip && req.roundtrip.admin) || 'k'.repeat(43);
  const H = create({ props: { ADMIN_KEY: admin } });
  const C = H.ctx;
  const plain = (x) => JSON.parse(JSON.stringify(x));
  if (req.consts) {
    out.consts = plain({
      SCRIPT_VERSION: C.SCRIPT_VERSION, SCHEMA_VERSION: C.SCHEMA_VERSION, CONFIG_FMT: C.CONFIG_FMT, CODE_SHA: C.CODE_SHA, APP: C.APP,
      SIG: C.SIG, LIMITS: C.LIMITS, PROP_MAX_BYTES: C.PROP_MAX_BYTES, RENDER_MIN_MS: C.RENDER_MIN_MS, RENDER_MAX_MS: C.RENDER_MAX_MS,
      RESIGN_MAX: C.RESIGN_MAX, EXPORT_DEFAULT: C.EXPORT_DEFAULT, EXPORT_MAX: C.EXPORT_MAX, PURGE_RIDS_MAX: C.PURGE_RIDS_MAX,
      PREV_GRACE_H: C.PREV_GRACE_H, PREV_GRACE_MAX_H: C.PREV_GRACE_MAX_H, LOCK_MS: C.LOCK_MS, DEFAULT_MAX: C.DEFAULT_MAX,
      ACCESS: C.ACCESS, TAB: C.TAB, COLS: C.COLS, PAGE_KINDS: C.PAGE_KINDS, KIND_LABEL: C.KIND_LABEL, INFO_LIMITS: C.INFO_LIMITS,
      INFO_MAX: C.INFO_MAX, EVENT_STATUSES: C.EVENT_STATUSES,
      E_RE: C.E_RE.source, RID_RE: C.RID_RE.source, REF_RE: C.REF_RE.source,
    });
  }
  if (req.neutral) out.neutral = req.neutral.map((s) => C.neutral_(s));
  if (req.sha256) out.sha256 = req.sha256.map((s) => C.sha256hex_(s));
  if (req.sha256) out.sha256_harness = req.sha256.map((s) => tokenHash(s));
  if (req.derive) out.derive = Buffer.from(C.derive_(req.derive.purpose, req.derive.e, req.derive.v).map((b) => b & 255)).toString('hex');
  if (req.link) {
    // 개인 서명 링크를 받는 행사 하나를 올리고 파이썬이 지은 매개변수로 화면을 연다
    const now = Date.now();
    const env = fx.envelope(req.link.e, 'sign', {
      status: 'open', purge_by: new Date(now + 9 * 864e5).toISOString(), personal: true, shared: false, kiosk: false,
      link_v: req.link.v || 1, link_exp: new Date(now + 864e5).toISOString(), tokens: {} }, fx.FACTS, { under14: false, rate_per_min: 60, google_contact: '' });
    const r = H.post(Object.assign({ key: admin }, env));
    if (!r.ok) throw new Error(JSON.stringify(r));
    const html = H.get(req.link.params).getContent();
    out.link_ok = html.includes('id="ctx"');
    if (req.link.tamper) out.link_tamper_ok = H.get(Object.assign({}, req.link.params, { r: 'a_ffffffffffff' })).getContent().includes('id="ctx"');
  }
  if (req.roundtrip) {
    // 로컬 build_page_config 본문을 그대로 올리고, 종류마다 한 건씩 제출한 뒤 관리 요청 응답 원문을 돌려준다
    const R = req.roundtrip;
    const post = (b) => H.post(Object.assign({ key: admin }, b));
    out.configs = R.configs.map((c) => post(Object.assign({ op: 'config' }, c)));
    const open = (p, t) => fx.ctxOf(H.get({ e: R.e, p, t }));
    const send = (ctx, body) => { H.clock.advance(3500); return H.submit(Object.assign({ access: ctx.access, kind: ctx.kind, sid: fx.newSid(), rt: ctx.rt, rs: ctx.rs }, body)); };
    out.submits = [
      send(open('a', R.tokens.a), { fields: { name: '가상01', affiliation: '가상기관', phone: '010-0000-0001', q: { q1: '가' } }, consent: { collect: true, contact: true, abroad: true, age14: true } }),
      send(open('s', R.tokens.s), { fields: { name: '가상11', affiliation: '가상기관' }, signature: fx.png(240, 90), consent: { abroad: true, age14: true } }),
      send(open('k', R.tokens.k), { fields: { name: '가상12', affiliation: '가상기관' }, signature: fx.png(120, 60), consent: { abroad: true, age14: true } }),
      send(open('v', R.tokens.v), { fields: { group: '학생', answers: { s1: 4, t1: '가상 의견' } } }),
    ];
    out.ping = post({ op: 'ping' });
    out.count = post({ op: 'count', e: R.e });
    out.exports = {};
    for (const k of ['apply', 'sign', 'survey']) out.exports[k] = post({ op: 'export', e: R.e, kind: k, after_seq: 0, limit: 100, with_sig: true });
    out.after = (R.posts_after || []).map(post);
    out.rid_apply = out.exports.apply.rows.map((r) => r[0]);
  }
  process.stdout.write(JSON.stringify(out));
});
