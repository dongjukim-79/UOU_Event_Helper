// 관리 요청(doPost): R2·R3·R13, ping·config·close·count·export·purge·rotate(4-1·4-3, 2-7, 2-9)
'use strict';
const assert = require('assert');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const fx = require('./fixtures');
const { GAS } = require('./harness');

const sha = (s) => crypto.createHash('sha256').update(s, 'utf8').digest('hex');

module.exports = (t) => {
  t('R13 관리: 열쇠 없음·틀림·주소 key·잘못된 JSON은 모두 forbidden 한 가지', () => {
    const F = fx.setup();
    const answers = [
      F.H.post({ op: 'ping' }),
      F.H.post({ op: 'ping', key: F.admin.slice(0, -1) + (F.admin.slice(-1) === 'A' ? 'B' : 'A') }),
      F.H.post({ op: 'ping', key: F.admin + 'x' }),
      F.H.post({ op: 'ping', key: F.admin }, { key: F.admin }),
      F.H.post('{not json'),
      F.H.post('[1,2]'),
      F.H.post({ op: 'ping', key: 123 }),
    ];
    answers.forEach((a) => assert.deepStrictEqual(a, { ok: false, code: 'forbidden' }));
  });

  t('R13 관리: ADMIN_KEY가 비었거나 32자 미만이면 같은 값을 보내도 거부', () => {
    for (const k of ['', 'x'.repeat(31), '   ' + 'y'.repeat(30) + '   ']) {
      const H = fx.create({ props: k ? { ADMIN_KEY: k } : {} });
      assert.strictEqual(H.post({ op: 'ping', key: k }).code, 'forbidden', JSON.stringify(k.length));
    }
    const H2 = fx.create({ props: { ADMIN_KEY: 'z'.repeat(32) } });
    assert.ok(H2.post({ op: 'ping', key: 'z'.repeat(32) }).ok, '32자는 받음');
  });

  t('R3 관리: 공개 토큰으로는 export·count 못 함', () => {
    const F = fx.setup();
    fx.apply(F);
    for (const k of [F.tok.a, F.tok.s]) {
      assert.strictEqual(F.H.post({ key: k, op: 'export', e: F.e, kind: 'apply' }).code, 'forbidden');
      assert.strictEqual(F.H.post({ key: k, op: 'count', e: F.e }).code, 'forbidden');
    }
  });

  t('R2 safeEq_: 길이·한 글자 차이·빈 값에서 거짓, 같으면 참', () => {
    const F = fx.setup();
    const eq = F.H.ctx.safeEq_;
    assert.strictEqual(eq('abc', 'abc'), true);
    assert.strictEqual(eq('abd', 'abc'), false);
    assert.strictEqual(eq('ab', 'abc'), false);
    assert.strictEqual(eq('abcd', 'abc'), false);
    assert.strictEqual(eq('', ''), false);
    assert.strictEqual(eq('', 'a'), false);
  });

  t('4-1 ping: 판·code_sha·page_version·page_sha·시간대·트리거만(행사 정보·열쇠 없음)', () => {
    const F = fx.setup();
    const r = F.post({ op: 'ping' });
    assert.strictEqual(r.ok, true);
    assert.strictEqual(r.app, 'uou-event-helper');
    assert.strictEqual(r.script_version, 2);   // 판 2: 행사 소개(p=i)·applyState_(event-page-design 6-1)
    assert.strictEqual(r.page_version, 3);   // 판 3: 소개 화면·학교 초록 강조색(판 2는 모집 동의 목적에 결과 보고(학내), 7단계 P-2)
    assert.strictEqual(r.schema_version, 1);
    assert.strictEqual(r.tz, 'Asia/Seoul');
    assert.strictEqual(r.page_sha, sha(fs.readFileSync(path.join(GAS, 'Page.html'), 'utf8')));
    assert.match(r.code_sha, /^[0-9a-f]{64}$/);
    assert.strictEqual(r.trigger, false);
    assert.strictEqual(r.config_fmt, 1);
    assert.deepStrictEqual(Object.keys(r).sort(), ['app', 'code_sha', 'config_fmt', 'expired', 'now', 'ok', 'page_sha', 'page_version', 'prop_bytes', 'prop_full', 'prop_quota', 'schema_version', 'script_version', 'trigger', 'tz']);
    const s = JSON.stringify(r);
    assert.ok(!s.includes(F.admin) && !s.includes(F.e) && !s.includes(fx.FACTS.title));
  });

  t('4-1 ping: Page.html을 옛 판으로 두거나 빠뜨리면 page_version으로 잡힘, 매니페스트 없으면 tz로 잡힘', () => {
    const F = fx.setup({ harness: { tz: 'America/New_York' } });
    F.H.setPage('<!-- uou-event-helper page_version: 0 -->\n<html></html>');
    const r = F.post({ op: 'ping' });
    assert.strictEqual(r.page_version, 0);
    assert.strictEqual(r.tz, 'America/New_York');
    F.H.setPage('<html>판 표시 없음</html>');
    assert.strictEqual(F.post({ op: 'ping' }).page_version, null);
  });

  t('질문 9 ping: 트리거 권한이 없으면 trigger는 null, installTrigger 뒤에는 true(두 번 실행해도 1개)', () => {
    const F = fx.setup({ harness: { noScriptApp: true } });
    assert.strictEqual(F.post({ op: 'ping' }).trigger, null);
    const G = fx.setup();
    G.H.ctx.installTrigger();
    G.H.ctx.installTrigger();
    assert.strictEqual(G.H.triggers.length, 1);
    assert.strictEqual(G.H.triggers[0].fn, 'purgeExpired');
    assert.strictEqual(G.H.triggers[0].days, 1);
    assert.strictEqual(G.post({ op: 'ping' }).trigger, true);
  });

  t('질문 29 config: settings.fmt(설정 형식 판)가 다르거나 없으면 version으로 거부(옛 스크립트가 새 형식을 잘못 읽지 않게)', () => {
    const F = fx.setup();
    const r = F.config('apply', Object.assign(F.page.apply(), { fmt: 2 }));
    assert.deepStrictEqual(r, { ok: false, code: 'version', script_version: 2, config_fmt: 1 });
    const r2 = F.config('apply', F.page.apply(), [], { raw: (env) => { delete env.settings; return env; } });
    assert.strictEqual(r2.code, 'version');
  });

  t('config: 로컬 build_page_config 봉투를 받음(e·page·status·settings·questions), 응답은 {ok, e, page, status, bytes}', () => {
    const F = fx.setup({ kinds: [] });
    const r = F.config('apply', F.page.apply(), []);
    assert.deepStrictEqual(Object.keys(r).sort(), ['bytes', 'e', 'ok', 'page', 'status']);
    assert.deepStrictEqual([r.e, r.page, r.status], [F.e, 'apply', 'open']);
    const ev = JSON.parse(F.H.props.get('ev:' + F.e));
    assert.deepStrictEqual(ev.facts, { title: fx.FACTS.title, when: fx.FACTS.when, venue: fx.FACTS.venue, organizer: fx.FACTS.organizer, contact: fx.FACTS.contact });
    assert.deepStrictEqual([ev.rate_per_min, ev.under14, ev.google_contact], [600, false, '가상 개인정보 문의 경로']);
    assert.strictEqual(F.config('apply', F.page.apply(), [], { raw: (env) => Object.assign(env, { page: 'sign' }) }).field, 'page', 'settings.kind와 page가 다름');
  });

  t('config: 접수 기간·삭제 기한 글이 없으면 웹 앱이 서울 시각으로 지음, 보유 기간 문구가 없으면 3단계 기본 문구', () => {
    const F = fx.setup({ kinds: [] });
    const pg = Object.assign(F.page.apply(), { from: '2026-12-01T00:00:00Z', to: '2026-12-03T09:00:00Z', purge_by: '2026-12-10T09:00:00Z', texts: {}, consent: undefined });
    assert.ok(F.config('apply', pg).ok);
    const page = JSON.parse(F.H.props.get('ev:' + F.e)).pages.apply;
    assert.strictEqual(page.texts.window, '2026. 12. 1.(화) 09:00 ~ 2026. 12. 3.(목) 18:00');
    assert.strictEqual(page.texts.purge_by, '2026. 12. 10.(목)');
    assert.ok(page.consent.collect_until.includes('정산 완료 후 5일') && page.consent.contact_until.includes('종료 후 5일'));
    assert.strictEqual(page.consent.parking_recipient, '교내 주차 관리 업체');
  });

  t('config: settings.prev(회전 유예 중인 옛 토큰 해시)를 받아 기한까지 열고, 7일 넘는 유예는 거부', () => {
    const F = fx.setup({ apply: { to: fx.iso(Date.now() + 5 * fx.H24) } });
    const nt = fx.newToken();
    const pg = Object.assign(F.page.apply(), { tokens: { a: fx.tokenHash(nt) }, prev: [{ p: 'a', h: fx.tokenHash(F.tok.a), until: fx.iso(Date.now() + 3600e3) }] });
    assert.ok(F.config('apply', pg).ok);
    assert.ok(fx.open(F, 'a'), '옛 토큰은 유예 중');
    assert.ok(fx.ctxOf(F.H.get({ e: F.e, p: 'a', t: nt })));
    F.H.clock.advance(3600e3 + 1000);
    assert.ok(!fx.open(F, 'a'), '유예 지나면 거부');
    const bad = Object.assign(F.page.apply(), { tokens: { a: fx.tokenHash(nt) }, prev: [{ p: 'a', h: fx.tokenHash(F.tok.a), until: fx.iso(Date.now() + 8 * fx.H24) }] });
    assert.strictEqual(F.config('apply', bad).field, 'settings.prev.until');
    const bad2 = Object.assign(F.page.apply(), { tokens: { a: fx.tokenHash(nt) }, prev: [{ p: 's', h: fx.tokenHash(F.tok.a), until: fx.iso(Date.now() + 3600e3) }] });
    assert.strictEqual(F.config('apply', bad2).field, 'settings.prev', '다른 종류 토큰의 prev');
  });

  t('config: 형식 검사(토큰 해시·상태·삭제 기한·문항·e)는 bad_request와 칸 이름만', () => {
    const F = fx.setup();
    const cur = JSON.parse(F.H.props.get('ev:' + F.e)).pages.apply;
    const pg = () => F.page.apply();
    assert.deepStrictEqual(F.config('apply', Object.assign(pg(), { tokens: { a: 'xyz' } })), { ok: false, code: 'bad_request', field: 'settings.tokens.a' });
    assert.strictEqual(F.config('apply', Object.assign(pg(), { status: 'live' })).field, 'status');
    assert.strictEqual(F.config('apply', Object.assign(pg(), { purge_by: undefined })).field, 'settings.purge_by');
    assert.strictEqual(F.config('apply', pg(), [{ id: 'q9', kind: 'choice', label: '가', options: ['나'] }]).field, 'questions.id');
    assert.strictEqual(F.config('apply', pg(), [], { e: '../x' }).field, 'e');
    assert.strictEqual(F.config('apply', Object.assign(pg(), { max: 0 })).field, 'settings.max');
    assert.deepStrictEqual(JSON.parse(F.H.props.get('ev:' + F.e)).pages.apply, cur, '실패하면 기존 설정 그대로');
  });

  t('4-2 config: 속성 크기는 UTF-8 바이트 — 한국어 30문항(글자 수로는 8,500 안쪽)은 too_large', () => {
    const F = fx.setup({ kinds: ['apply'] });
    const label = '가'.repeat(118) + '요';
    const qs = Array.from({ length: 30 }, (_, i) => ({ id: 's' + (i + 1), kind: 'scale5', label }));
    assert.ok(JSON.stringify({ questions: qs }).length < 8500, '글자 수로는 한도 안');
    const page = F.page.survey();
    const r = F.config('survey', page, qs);
    assert.strictEqual(r.code, 'too_large');
    assert.strictEqual(r.prop, 'q');
    assert.ok(r.bytes > 8500 && r.max === 8500);
    assert.ok(!F.H.props.has('q:' + F.e + ':survey'));
    const ok = F.config('survey', page, qs.slice(0, 15));
    assert.ok(ok.ok, JSON.stringify(ok));
    assert.ok(ok.bytes.q > 4000 && ok.bytes.q <= 8500);
  });

  t('4-2 하네스: 속성 값 한도는 바이트(한국어 3,100자 = 9,300바이트는 거부)', () => {
    const H = fx.create({ props: {} });
    const P = H.ctx.PropertiesService.getScriptProperties();
    assert.throws(() => P.setProperty('x', '가'.repeat(3100)), /too large/);
    P.setProperty('y', 'a'.repeat(9000));
  });

  t('config: 다른 종류 설정과 행사 사실을 함께 두고, 다시 올려도 다른 종류는 그대로', () => {
    const F = fx.setup();
    const ev = JSON.parse(F.H.props.get('ev:' + F.e));
    assert.deepStrictEqual(Object.keys(ev.pages).sort(), ['apply', 'sign', 'survey']);
    assert.ok(F.H.props.has('q:' + F.e + ':apply') && F.H.props.has('q:' + F.e + ':survey'));
    assert.ok(!F.H.props.has('q:' + F.e + ':sign'));
    const s = JSON.stringify(ev);
    assert.ok(!s.includes(F.tok.a) && !s.includes(F.tok.s), '공개 토큰 원문은 저장하지 않음(해시만)');
  });

  t('4-1 close: 판 번호 없이도 접수를 닫고, 닫힌 페이지는 화면·제출 모두 마감', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    assert.deepStrictEqual(F.post({ op: 'close', e: F.e, kind: 'apply' }), { ok: true, e: F.e, kind: 'apply', status: 'closed' });
    assert.ok(F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent().includes('마감'));
    F.H.clock.advance(3500);
    assert.strictEqual(F.H.submit(fx.payloadFor(F, ctx, { fields: { name: '가상01', affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } })).code, 'closed');
    assert.strictEqual(F.post({ op: 'close', e: 'pNope00000', kind: 'apply' }).code, 'not_found');
  });

  t('count: 종류별 남은 행(counts)·유효 신청·대기·busy·자세히(pages), 값 없음', () => {
    const F = fx.setup({ apply: { capacity: 1, on_full: 'waitlist' } });
    fx.apply(F, { name: '가상01', phone: '010-0000-0001' });
    fx.apply(F, { name: '가상02', phone: '010-0000-0002' });
    F.H.lock.failNext = 1;
    fx.apply(F, { name: '가상03', phone: '010-0000-0003' });
    const r = F.post({ op: 'count', e: F.e });
    assert.strictEqual(r.ok, true);
    assert.deepStrictEqual(r.counts, { apply: 2, sign: 0, survey: 0 });
    assert.deepStrictEqual([r.valid, r.waitlist], [1, 1]);
    assert.deepStrictEqual(r.busy, { apply: 1, sign: 0, survey: 0 });
    assert.deepStrictEqual(r.pages.apply, { exists: true, status: 'open', rows: 2, test_rows: 0, last_seq: 2, cnt: 2 });
    assert.deepStrictEqual([r.log, r.log_at, r.log_acked], [[], null, false]);
    assert.ok(!JSON.stringify(r).includes('가상0'));
  });

  t('2-7 export 만족도: 시트 answers를 지금 문항 순서 열(s·t·why_s)로 펼침', () => {
    const qs = [{ id: 's1', kind: 'scale5', label: '가', low_reason: true }, { id: 's2', kind: 'choice', label: '나', options: ['다', '라'] }, { id: 't1', kind: 'text', label: '마' }];
    const F = fx.setup({ surveyQuestions: qs });
    fx.survey(F, { s1: 1, why_s1: '가상 이유', s2: '라', t1: '=1+1' });
    fx.survey(F, { s1: 5 });
    const r = F.post({ op: 'export', e: F.e, kind: 'survey', after_seq: 0 });
    assert.deepStrictEqual(r.columns, ['rid', 'seq', 'sid', 'at', 'test', 'group', 's1', 'why_s1', 's2', 't1', 'consent_version']);
    const at = (row, c) => row[r.columns.indexOf(c)];
    assert.deepStrictEqual(['s1', 'why_s1', 's2', 't1'].map((c) => at(r.rows[0], c)), ['1', '가상 이유', '라', '=1+1']);
    assert.deepStrictEqual(['s1', 'why_s1', 's2', 't1'].map((c) => at(r.rows[1], c)), ['5', '', '', '']);
  });

  t('2-7 export: seq 커서·쪽 나누기·more·schema_version·열 목록', () => {
    const F = fx.setup();
    for (let i = 1; i <= 5; i++) fx.apply(F, { name: '가상0' + i, phone: '010-0000-000' + i });
    const p1 = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: 0, limit: 2 });
    assert.strictEqual(p1.schema_version, 1);
    assert.deepStrictEqual(p1.columns, F.H.cols('apply'));
    assert.strictEqual(p1.rows.length, 2);
    assert.strictEqual(p1.next_seq, 2);
    assert.deepStrictEqual(Object.keys(p1).sort(), ['columns', 'next_seq', 'ok', 'rows', 'schema_version'], '로컬 ExportPage(extra 금지)와 같은 키');
    const seqAt = p1.columns.indexOf('seq'), nameAt = p1.columns.indexOf('name');
    assert.deepStrictEqual(p1.rows.map((r) => r[seqAt]), ['1', '2']);
    const p2 = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: p1.next_seq, limit: 2 });
    assert.deepStrictEqual(p2.rows.map((r) => r[nameAt]), ['가상03', '가상04']);
    const p3 = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: p2.next_seq, limit: 2 });
    assert.strictEqual(p3.rows.length, 1);
    const p4 = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: p3.next_seq });
    assert.deepStrictEqual([p4.rows.length, p4.next_seq], [0, 5]);
    p1.rows.concat(p2.rows, p3.rows).forEach((r) => r.forEach((c) => assert.strictEqual(typeof c, 'string')));
  });

  t('2-7 export: 앞 행을 purge한 뒤에도 after_seq로 새 행만(커서는 값 비교)', () => {
    const F = fx.setup();
    const rids = [];
    for (let i = 1; i <= 4; i++) { fx.apply(F, { name: '가상0' + i, phone: '010-0000-000' + i }); }
    const all = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: 0 });
    all.rows.slice(0, 2).forEach((r) => rids.push(r[0]));
    const pr = F.post({ op: 'purge', e: F.e, kind: 'apply', rids });
    assert.deepStrictEqual(pr, { ok: true, e: F.e, kind: 'apply', deleted: 2, remaining: 2 });
    fx.apply(F, { name: '가상05', phone: '010-0000-0005' });
    const r = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: 2 });
    assert.deepStrictEqual(r.rows.map((x) => x[1]), ['3', '4', '5']);
    const r2 = F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: 4 });
    assert.deepStrictEqual(r2.rows.map((x) => x[1]), ['5']);
  });

  t('2-7 export: with_sig=false면 서명 열이 빠지고, 형식 밖 after_seq·limit은 bad_request, 상한 500', () => {
    const F = fx.setup();
    fx.sign(F);
    const r = F.post({ op: 'export', e: F.e, kind: 'sign', after_seq: 0, with_sig: false });
    assert.ok(!r.columns.includes('sig_png'));
    assert.strictEqual(r.rows[0].length, r.columns.length);
    const r2 = F.post({ op: 'export', e: F.e, kind: 'sign', after_seq: 0 });
    assert.ok(r2.rows[0][r2.columns.indexOf('sig_png')].startsWith('data:image/png;base64,'));
    assert.strictEqual(F.post({ op: 'export', e: F.e, kind: 'sign', after_seq: -1 }).code, 'bad_request');
    assert.strictEqual(F.post({ op: 'export', e: F.e, kind: 'sign', after_seq: 1.5 }).code, 'bad_request');
    assert.strictEqual(F.post({ op: 'export', e: F.e, kind: 'sign', limit: 0 }).code, 'bad_request');
    assert.strictEqual(F.post({ op: 'export', e: F.e, kind: 'other' }).code, 'bad_request');
    const none = F.post({ op: 'export', e: 'pNope00000', kind: 'apply', after_seq: 7 });
    assert.deepStrictEqual([none.ok, none.rows.length, none.next_seq], [true, 0, 7]);
  });

  t('2-9 purge: rids 형식(R19 정규식) 밖이면 bad_request, 상한 1000', () => {
    const F = fx.setup();
    fx.apply(F);
    for (const rids of [['../etc'], ['a'.repeat(23)], [1], [], Array.from({ length: 1001 }, () => 'A'.repeat(22))]) {
      assert.strictEqual(F.post({ op: 'purge', e: F.e, kind: 'apply', rids }).code, 'bad_request');
    }
    assert.strictEqual(F.H.rows('a_', F.e).length, 1);
  });

  t('2-9 purge all: 확인 문구가 틀리면 confirm, 맞으면 탭·속성 삭제와 링크 거부(log는 남김)', () => {
    const F = fx.setup();
    fx.apply(F); fx.sign(F); fx.survey(F);
    F.H.props.set('log:' + F.e, JSON.stringify({ at: '2026-01-01T00:00:00.000Z', items: [] }));
    assert.strictEqual(F.post({ op: 'purge', e: F.e, all: true, confirm: 'DELETE' }).code, 'confirm');
    assert.strictEqual(F.post({ op: 'purge', e: F.e, all: true }).code, 'confirm');
    const r = F.post({ op: 'purge', e: F.e, all: true, confirm: 'DELETE ' + F.e });
    assert.deepStrictEqual(r, { ok: true, e: F.e, deleted: { apply: 1, sign: 1, survey: 1 }, remaining: 0 });
    assert.strictEqual(F.H.sheets.size, 0);
    const left = [...F.H.props.keys()].filter((k) => k.includes(F.e));
    assert.deepStrictEqual(left, ['log:' + F.e]);
    assert.ok(F.H.get({ e: F.e, p: 'a', t: F.tok.a }).getContent().includes('링크가 올바르지 않습니다'));
  });

  t('2-9 purge all: 다시 올리면 page.last_seq로 커서가 뒤로 가지 않음', () => {
    const F = fx.setup();
    fx.apply(F); fx.apply(F, { name: '가상02', phone: '010-0000-0002' });
    F.post({ op: 'purge', e: F.e, all: true, confirm: 'DELETE ' + F.e });
    assert.ok(F.config('apply', Object.assign(F.page.apply(), { last_seq: 2 })).ok);
    fx.apply(F, { name: '가상03', phone: '010-0000-0003' });
    assert.deepStrictEqual(F.post({ op: 'export', e: F.e, kind: 'apply', after_seq: 2 }).rows.map((x) => x[1]), ['3']);
  });

  t('2-3 rotate: 새 공개 토큰은 바로 되고 옛 토큰은 24시간 유예 뒤 거부', () => {
    const F = fx.setup({ apply: { to: fx.iso(Date.now() + 3 * fx.H24) } });
    const nt = fx.newToken();
    assert.deepStrictEqual(F.post({ op: 'rotate', e: F.e, access: 'a', hash: fx.tokenHash(nt) }), { ok: true, e: F.e, access: 'a', prev: 1 });
    assert.ok(fx.open(F, 'a'), '옛 토큰 유예 중');
    assert.ok(fx.ctxOf(F.H.get({ e: F.e, p: 'a', t: nt })), '새 토큰');
    F.H.clock.advance(24 * 3600e3 + 1000);
    assert.ok(!fx.open(F, 'a'), '유예 지난 옛 토큰');
    assert.ok(fx.ctxOf(F.H.get({ e: F.e, p: 'a', t: nt })));
    assert.strictEqual(F.post({ op: 'rotate', e: F.e, access: 'a', hash: fx.tokenHash(nt) }).code, 'bad_request', '같은 값');
    assert.strictEqual(F.post({ op: 'rotate', e: F.e, access: 'a', hash: 'zz' }).code, 'bad_request');
  });

  t('2-3 rotate: grace_hours 0이면 옛 토큰 즉시 거부, 설정을 다시 올려도 유예 중인 prev는 남음', () => {
    const F = fx.setup();
    const n1 = fx.newToken(), n2 = fx.newToken();
    F.post({ op: 'rotate', e: F.e, access: 's', hash: fx.tokenHash(n1), grace_hours: 0 });
    assert.ok(!fx.open(F, 's'));
    F.post({ op: 'rotate', e: F.e, access: 'v', hash: fx.tokenHash(n2) });
    assert.ok(F.config('survey', Object.assign(F.page.survey(), { tokens: { v: fx.tokenHash(n2) } }), fx.SURVEY_Q).ok);
    assert.ok(fx.open(F, 'v'), '설정을 다시 올려도 옛 토큰 유예 유지');
  });

  t('bad_op: 모르는 op는 열쇠가 맞아도 bad_op', () => {
    const F = fx.setup();
    assert.deepStrictEqual(F.post({ op: 'exec' }), { ok: false, code: 'bad_op' });
  });
};
