// Code.gs 시험 공통 — 지어낸 행사 설정과 제출 도우미(지어낸 값만, 설계 9장).
'use strict';
const crypto = require('crypto');
const zlib = require('zlib');
const { create, newToken, tokenHash, personalLink } = require('./harness');

const FACTS = { title: '가상 연구성과 공유회', when: '2026. 12. 4.(금) 14:00', venue: '가상관 101호', organizer: '가상학과', contact: '가상학과 052-000-0000' };
const H24 = 24 * 3600e3;
const iso = (ms) => new Date(ms).toISOString();

// PNG(실제 형식: 시그니처 + IHDR + IDAT + IEND, CRC 맞음)
const CRC_TABLE = (() => { const t = []; for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
function crc32(buf) { let c = 0xffffffff; for (const b of buf) c = CRC_TABLE[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
function chunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function pngBytes(w, h) {
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 6;
  const raw = Buffer.alloc(h * (1 + w * 4));
  for (let y = 0; y < h; y++) { const x = Math.floor(w / 2); raw[y * (1 + w * 4) + 1 + x * 4 + 3] = 255; }   // 세로 한 줄
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}
const png = (w = 300, h = 100) => 'data:image/png;base64,' + pngBytes(w, h).toString('base64');

function newSid() { return crypto.randomUUID(); }

function applyPage(o, tok, now) {
  return Object.assign({
    status: 'open', from: iso(now - H24), to: iso(now + H24), purge_by: iso(now + 9 * H24), max: 500, last_seq: 0,
    consent_version: 'c0ffee12', texts: { window: '2026. 12. 1.(화) 09:00 ~ 2026. 12. 3.(목) 18:00', purge_by: '2026. 12. 10.(목)' },
    tokens: { a: tokenHash(tok.a) }, mode: 'apply', capacity: null, on_full: 'close',
    ask: { position: true, phone: true, email: true, car: true }, parking: true, sub_events: ['오찬'],
    consent: { collect_until: '2026. 12. 9.(수)', contact_until: '2026. 12. 9.(수)', parking_recipient: '가상 주차 관리 업체', parking_until: '2026. 12. 9.(수)' },
  }, o.apply || {});
}
function signPage(o, tok, now) {
  return Object.assign({
    status: 'open', from: iso(now - H24), to: iso(now + H24), purge_by: iso(now + 9 * H24), max: 300, last_seq: 0,
    consent_version: 'c0ffee13', texts: { window: '2026. 12. 4.(금) 13:30 ~ 17:30', purge_by: '2026. 12. 11.(금)' },
    tokens: { s: tokenHash(tok.s), k: tokenHash(tok.k) }, shared: true, personal: true, kiosk: true, link_v: 1,
    link_exp: iso(now + H24), kiosk_idle_sec: 120,
  }, o.sign || {});
}
function surveyPage(o, tok, now) {
  return Object.assign({
    status: 'open', from: iso(now - H24), to: iso(now + H24), purge_by: iso(now + 9 * H24), max: 300, last_seq: 0,
    consent_version: 'c0ffee14', texts: { window: '~ 2026. 12. 11.(금)', purge_by: '2026. 12. 18.(금)' },
    tokens: { v: tokenHash(tok.v) }, groups: ['학생', '교직원', '기업', '기관', '기타'], label_set: 'agree',
  }, o.survey || {});
}
const SURVEY_Q = [
  { id: 's1', kind: 'scale5', label: '전반적으로 만족한다', low_reason: true },
  { id: 's2', kind: 'scale5', label: '내용이 행사 목적에 맞았다' },
  { id: 's3', kind: 'choice', label: '다음에 바라는 형식', options: ['발표', '토론'] },
  { id: 't1', kind: 'text', label: '좋았던 점' },
  { id: 't2', kind: 'text', label: '개선할 점' },
];

// op=config 본문(로컬 app/attendee/config.build_page_config 모양). pg는 시험이 쓰기 쉬운 평평한 명세
function envelope(e, kind, pg, facts, common, questions) {
  const sub = {
    apply: () => ({ intro: pg.intro, mode: pg.mode, capacity: pg.capacity, on_full: pg.on_full, deadline: pg.to, ask: pg.ask, parking: pg.parking, sub_events: pg.sub_events }),
    sign: () => ({ shared: pg.shared, personal: pg.personal, link_v: pg.link_v, link_exp: pg.link_exp, kiosk: pg.kiosk, kiosk_idle: pg.kiosk_idle_sec, offlist: true }),
    survey: () => ({ label_set: pg.label_set, groups: pg.groups }),
  }[kind]();
  const texts = pg.texts || {};
  return {
    op: 'config', e, page: kind, status: pg.status,
    settings: Object.assign({
      fmt: pg.fmt === undefined ? 1 : pg.fmt, kind,
      facts: { title: facts.title, when: facts.when, starts_at: '2026-12-04T14:00:00+09:00', ends_at: null, venue: facts.venue, dept: facts.organizer, contact: facts.contact },
      window: { from: pg.from, to: pg.to }, window_text: texts.window, max: pg.max, rate: common.rate_per_min, purge_by: pg.purge_by,
      under14: common.under14, last_seq: pg.last_seq, tokens: pg.tokens, prev: pg.prev || [],
      consent: Object.assign({ dept: facts.organizer, contact: facts.contact, google_contact: common.google_contact, purge_by_text: texts.purge_by, version: pg.consent_version }, pg.consent || {}),
    }, { [kind]: sub }),
    questions: questions || [],
  };
}

function setup(o = {}) {
  const admin = o.admin || newToken(32);
  const H = create(Object.assign({ props: { ADMIN_KEY: admin } }, o.harness || {}));
  const tok = { a: newToken(), s: newToken(), k: newToken(), v: newToken() };
  const e = o.e || 'pTest00001';
  const now = Date.now();
  const post = (b) => H.post(Object.assign({ key: admin }, b));
  const facts = Object.assign({}, FACTS, o.facts || {});
  const common = Object.assign({ under14: false, rate_per_min: 600, google_contact: '가상 개인정보 문의 경로' }, o.common || {});
  // 평평한 페이지 명세로 설정 올리기. x: {e, facts, common, raw(봉투를 고치는 함수)}
  const config = (kind, pg, questions, x = {}) => {
    const env = envelope(x.e || e, kind, pg, Object.assign({}, facts, x.facts || {}), Object.assign({}, common, x.common || {}), questions);
    return post(x.raw ? x.raw(env) : env);
  };
  const kinds = o.kinds || ['apply', 'sign', 'survey'];
  const res = {};
  if (kinds.includes('apply')) res.apply = config('apply', applyPage(o, tok, now), o.questions || []);
  if (kinds.includes('sign')) res.sign = config('sign', signPage(o, tok, now));
  if (kinds.includes('survey')) res.survey = config('survey', surveyPage(o, tok, now), o.surveyQuestions || SURVEY_Q);
  for (const k of Object.keys(res)) if (!res[k].ok) throw new Error('설정 실패 ' + k + ' ' + JSON.stringify(res[k]));
  return { H, admin, tok, e, post, config, now, page: { apply: () => applyPage(o, tok, now), sign: () => signPage(o, tok, now), survey: () => surveyPage(o, tok, now) } };
}

function ctxOf(out) {
  const html = out.getContent();
  const m = /<script id="ctx" type="application\/json">([\s\S]*?)<\/script>/.exec(html);
  if (!m) return null;
  return JSON.parse(m[1]);
}
function open(F, p, params) {
  const out = F.H.get(Object.assign({ e: F.e, p, t: F.tok[p] }, params || {}));
  return ctxOf(out);
}
function payloadFor(F, ctx, body) {
  return Object.assign({ access: ctx.access, kind: ctx.kind, sid: newSid(), rt: ctx.rt, rs: ctx.rs }, body);
}
// 화면을 열고 3.5초 뒤 제출(R8 렌더 시각 하한)
function submitWith(F, p, body, params) {
  const ctx = open(F, p, params);
  if (!ctx) throw new Error('화면이 열리지 않음');
  F.H.clock.advance(3500);
  return F.H.submit(payloadFor(F, ctx, body));
}
const APPLY_FIELDS = { name: '가상01', affiliation: '가상기관', position: '연구원', phone: '010-0000-0001', email: '', car_plate: '12가3456', attendance: '', sub_events: [], q: {} };
const ALL_CONSENT = { collect: true, contact: true, parking: true, abroad: true, age14: true };
function apply(F, fields, consent, extra) {
  return submitWith(F, 'a', Object.assign({ fields: Object.assign({}, APPLY_FIELDS, fields || {}), consent: Object.assign({}, ALL_CONSENT, consent || {}) }, extra || {}));
}
function cancel(F, fields) {
  return submitWith(F, 'a', { cancel: true, fields: Object.assign({ name: '가상01', phone: '010-0000-0001', email: '' }, fields || {}), consent: { abroad: true, age14: true } });
}
function sign(F, fields, sig, params, p) {
  return submitWith(F, p || 's', { fields: Object.assign({ name: '가상11', affiliation: '가상기관', position: '' }, fields || {}), signature: sig === undefined ? png() : sig, consent: { abroad: true, age14: true } }, params);
}
function survey(F, answers, group) {
  return submitWith(F, 'v', { fields: { group: group === undefined ? '학생' : group, answers: answers || { s1: 5, s2: 4, s3: '발표', t1: '가상 의견', t2: '' } } });
}

module.exports = { envelope, setup, open, ctxOf, payloadFor, submitWith, apply, cancel, sign, survey, png, pngBytes, chunk, newSid, iso, H24, FACTS, SURVEY_Q, personalLink, tokenHash, newToken, create };
