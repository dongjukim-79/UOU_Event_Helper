// 참가 신청(a): 4-4 입력 검사, 2-7·질문 21 같은 사람, 3-1·질문 20 정원·대기, R7·R8·R10
'use strict';
const assert = require('assert');
const fx = require('./fixtures');

const RID = /^[A-Za-z0-9_-]{22}$/;
const strip = (r) => { const o = Object.assign({}, r); delete o.rid6; delete o.next; return o; };

module.exports = (t) => {
  t('신청: 정상 접수 → {ok, code, rid6, next}만(행 번호·다른 사람 값 없음)', () => {
    const F = fx.setup();
    const r = fx.apply(F);
    assert.deepStrictEqual(Object.keys(r).sort(), ['code', 'next', 'ok', 'rid6']);
    assert.strictEqual(r.code, 'ok');
    assert.match(r.rid6, /^[A-Za-z0-9_-]{6}$/);
    assert.deepStrictEqual(Object.keys(r.next).sort(), ['rs', 'rt']);
    const rows = F.H.rows('a_', F.e);
    assert.strictEqual(rows.length, 1);
    const x = rows[0];
    assert.match(x.rid, RID);
    assert.strictEqual(x.root, x.rid);
    assert.strictEqual(x.rid.slice(0, 6), r.rid6);
    assert.deepStrictEqual([x.seq, x.test, x.cancel, x.waitlist, x.attendance, x.consent_collect, x.consent_abroad, x.age14, x.consent_version],
      ['1', '0', '0', '0', '참석', '1', '1', '1', 'c0ffee12']);
    assert.ok(!isNaN(Date.parse(x.at)));
  });

  t('신청: 같은 sid 재전송 → resent·같은 rid6·행 안 늘어남', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(3500);
    const p = fx.payloadFor(F, ctx, { fields: { name: '가상01', affiliation: '가상기관', phone: '010-0000-0001' }, consent: { collect: true, contact: true, abroad: true, age14: true } });
    const a = F.H.submit(p), b = F.H.submit(p);
    assert.strictEqual(a.code, 'ok');
    assert.deepStrictEqual(b, { ok: true, code: 'resent', rid6: a.rid6 });
    assert.strictEqual(F.H.rows('a_', F.e).length, 1);
  });

  t('질문 21 같은 사람(이름 + 전화) 재제출 → 새 행에 supersedes·root, 응답은 새 접수와 같음(R10)', () => {
    const F = fx.setup();
    const a = fx.apply(F, { position: '연구원' });
    const b = fx.apply(F, { position: '교수' });
    assert.deepStrictEqual(strip(a), strip(b));
    const [r1, r2] = F.H.rows('a_', F.e);
    assert.strictEqual(r2.supersedes, r1.rid);
    assert.strictEqual(r2.root, r1.rid);
    assert.strictEqual(r2.dedupe, r1.dedupe);
    const c = fx.apply(F, { email: 'kasang01@example.com' }, { contact: true });
    const r3 = F.H.rows('a_', F.e)[2];
    assert.deepStrictEqual([r3.root, r3.supersedes], [r1.rid, r2.rid]);
    assert.deepStrictEqual(strip(c), strip(a));
  });

  t('질문 21 같은 사람(이름 + 이메일): 전화를 바꿔도 이메일이 같으면 같은 사람으로 이음', () => {
    const F = fx.setup();
    fx.apply(F, { phone: '010-0000-0001', email: 'kasang01@example.com' });
    fx.apply(F, { phone: '010-0000-0009', email: 'kasang01@example.com' });
    const [r1, r2] = F.H.rows('a_', F.e);
    assert.strictEqual(r2.root, r1.rid);
    assert.strictEqual(r2.phone, '010-0000-0009', '연락처 변경은 로컬 미리보기가 확인 필요로 격리(2-7)');
  });

  t('질문 21 이름 + 소속만 같고 전화가 다르면 다른 사람, 연락처가 없으면 판정하지 않음', () => {
    const F = fx.setup();
    fx.apply(F, { phone: '010-0000-0001' });
    fx.apply(F, { phone: '010-0000-0002' });
    fx.apply(F, { phone: '' }, { contact: false });
    fx.apply(F, { phone: '' }, { contact: false });
    const rows = F.H.rows('a_', F.e);
    assert.strictEqual(new Set(rows.map((r) => r.root)).size, 4);
    assert.strictEqual(rows[2].dedupe, '');
    assert.ok(rows.every((r) => !r.supersedes));
  });

  t('2-7 같은 사람: 앞 행을 purge한 뒤 재제출도 rt: 속성으로 같은 root', () => {
    const F = fx.setup();
    fx.apply(F);
    const r1 = F.H.rows('a_', F.e)[0];
    F.post({ op: 'purge', e: F.e, kind: 'apply', rids: [r1.rid] });
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
    fx.apply(F, { position: '교수' });
    const r2 = F.H.rows('a_', F.e)[0];
    assert.deepStrictEqual([r2.root, r2.supersedes], [r1.rid, r1.rid]);
    assert.ok(![...F.H.props.keys()].some((k) => k.includes('가상01')), '속성 키에 이름 평문 없음');
  });

  t('4-2 dedupe 열: HMAC 앞 16자(이름 평문 없음), 시트에 이름 평문 키 열 없음', () => {
    const F = fx.setup();
    fx.apply(F, { email: 'kasang01@example.com' });
    const r = F.H.rows('a_', F.e)[0];
    const ks = r.dedupe.split(' ');
    assert.strictEqual(ks.length, 2);
    ks.forEach((k) => assert.match(k, /^[A-Za-z0-9_-]{16}$/));
    assert.ok(!r.dedupe.includes('가상'));
  });

  t('4-4 동의: 수집·국외 보관·14세 확인 중 하나라도 없으면 input, 행 없음', () => {
    const F = fx.setup();
    for (const c of [{ collect: false }, { abroad: false }, { age14: false }, { collect: 'true' }]) {
      const r = fx.apply(F, {}, c);
      assert.deepStrictEqual([r.ok, r.code, r.field], [false, 'input', 'consent'], JSON.stringify(c));
    }
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
  });

  t('4-4 동의: 연락 미동의면 전화·이메일, 주차업체 미동의면 차량번호를 저장하지 않음', () => {
    const F = fx.setup();
    fx.apply(F, { phone: '010-0000-0001', email: 'kasang01@example.com', car_plate: '12가3456' }, { contact: false, parking: false });
    const r = F.H.rows('a_', F.e)[0];
    assert.deepStrictEqual([r.phone, r.email, r.car_plate, r.consent_contact, r.consent_parking], ['', '', '', '0', '0']);
    fx.apply(F, { name: '가상02', phone: '010-0000-0002', car_plate: '12가3456' }, { contact: true, parking: true });
    const r2 = F.H.rows('a_', F.e)[1];
    assert.deepStrictEqual([r2.phone, r2.car_plate, r2.consent_contact, r2.consent_parking], ['010-0000-0002', '12가3456', '1', '1']);
  });

  t('4-4 주차 없는 행사: 차량번호를 보내도 저장하지 않고 주차 동의 열은 빈칸', () => {
    const F = fx.setup({ apply: { parking: false } });
    fx.apply(F, { car_plate: '12가3456' }, { parking: true });
    const r = F.H.rows('a_', F.e)[0];
    assert.deepStrictEqual([r.car_plate, r.consent_parking], ['', '']);
  });

  t('4-4 길이·형식: 성명 41자·소속에 < ·전화 글자·이메일 형식·숫자 아닌 칸 → input(값은 메시지에 없음)', () => {
    const F = fx.setup();
    const cases = [
      [{ name: '가'.repeat(41) }, 'name'], [{ affiliation: '가상<b>기관' }, 'affiliation'], [{ position: '>' }, 'position'],
      [{ phone: '010-abcd-0000' }, 'phone'], [{ email: 'no-at-sign' }, 'email'], [{ name: '' }, 'name'], [{ name: { x: 1 } }, 'name'],
    ];
    for (const [f, field] of cases) {
      const r = fx.apply(F, f);
      assert.deepStrictEqual([r.code, r.field], ['input', field], JSON.stringify(f));
      assert.ok(!r.message.includes('abcd') && !r.message.includes('가가가'));
    }
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
  });

  t('4-4 글자 정리: 제어 문자·양방향 제어 문자 제거, NFC로 모음', () => {
    const F = fx.setup();
    const decomposed = '가상01';     // '가상01'의 자모 분해형
    fx.apply(F, { name: decomposed, affiliation: '가상‮기관\u0007', position: '연\t구원' });
    const r = F.H.rows('a_', F.e)[0];
    assert.strictEqual(r.name, '가상01');
    assert.strictEqual(r.affiliation, '가상기관');
    assert.strictEqual(r.position, '연구원');
  });

  t('rsvp: 참석 여부 필수, 불참은 유효 신청 수에 들지 않음', () => {
    const F = fx.setup({ apply: { mode: 'rsvp', capacity: 1 } });
    assert.deepStrictEqual([fx.apply(F, { attendance: '' }).field], ['attendance']);
    assert.deepStrictEqual([fx.apply(F, { attendance: 'O' }).field], ['attendance']);
    assert.strictEqual(fx.apply(F, { name: '가상01', attendance: '불참' }).code, 'ok');
    assert.strictEqual(fx.apply(F, { name: '가상02', phone: '010-0000-0002', attendance: '참석' }).code, 'ok');
    assert.strictEqual(F.post({ op: 'count', e: F.e }).valid, 1);
    assert.deepStrictEqual(F.H.rows('a_', F.e).map((r) => r.attendance), ['불참', '참석']);
  });

  t('부대행사·사용자 문항: 목록 밖 값 거부, 필수 문항, 여럿 고르기는 JSON 배열', () => {
    const qs = [
      { id: 'q1', kind: 'choice', label: '세션', options: ['가', '나'], required: true },
      { id: 'q2', kind: 'multi', label: '관심', options: ['다', '라', '마'] },
      { id: 'q3', kind: 'short', label: '하고 싶은 말' },
    ];
    const F = fx.setup({ questions: qs });
    assert.strictEqual(fx.apply(F, { sub_events: ['만찬'], q: { q1: '가' } }).field, 'sub_events');
    assert.strictEqual(fx.apply(F, { q: {} }).field, 'answers');
    assert.strictEqual(fx.apply(F, { q: { q1: '하' } }).field, 'answers');
    assert.strictEqual(fx.apply(F, { q: { q1: '가', q9: 'x' } }).field, 'answers');
    assert.strictEqual(fx.apply(F, { q: { q1: '가', q3: 'a'.repeat(101) } }).field, 'answers');
    const r = fx.apply(F, { sub_events: ['오찬', '오찬'], q: { q1: '가', q2: ['라', '다'], q3: '가상 글' } });
    assert.strictEqual(r.code, 'ok', JSON.stringify(r));
    const x = F.H.rows('a_', F.e)[0];
    assert.deepStrictEqual([x.sub_events, x.q1, x.q2, x.q3, x.q4], ['["오찬"]', '가', '["라","다"]', '가상 글', '']);
  });

  t('신청 취소: 성명 + 전화 또는 이메일 필요, 연락처는 저장하지 않고 cancel=1·같은 root', () => {
    const F = fx.setup();
    const a = fx.apply(F);
    assert.strictEqual(fx.cancel(F, { phone: '', email: '' }).field, 'contact');
    const c = fx.cancel(F);
    assert.deepStrictEqual(strip(c), strip(a), '취소 응답도 같은 코드(R10)');
    const [r1, r2] = F.H.rows('a_', F.e);
    assert.deepStrictEqual([r2.cancel, r2.root, r2.supersedes, r2.phone, r2.email, r2.attendance, r2.affiliation], ['1', r1.rid, r1.rid, '', '', '', '']);
    const u = fx.cancel(F, { name: '가상99', phone: '010-0000-0099' });
    assert.deepStrictEqual(strip(u), strip(a), '명단에 없는 사람의 취소도 같은 답');
  });

  t('3-1 정원 = 유효 신청 수(재제출 2회·취소·중간 purge·시험 행 제외)', () => {
    const F = fx.setup({ apply: { capacity: 2 } });
    assert.strictEqual(fx.apply(F, { name: '가상01', phone: '010-0000-0001' }).code, 'ok');
    assert.strictEqual(fx.apply(F, { name: '가상01', phone: '010-0000-0001', position: '교수' }).code, 'ok');
    assert.strictEqual(fx.apply(F, { name: '가상01', phone: '010-0000-0001', position: '조교' }).code, 'ok');
    assert.strictEqual(fx.cancel(F, { name: '가상98', phone: '010-0000-0098' }).code, 'ok');
    assert.strictEqual(fx.apply(F, { name: '가상02', phone: '010-0000-0002' }).code, 'ok');
    assert.strictEqual(F.post({ op: 'count', e: F.e }).valid, 2);
    assert.strictEqual(fx.apply(F, { name: '가상03', phone: '010-0000-0003' }).code, 'full');
    assert.strictEqual(fx.apply(F, { name: '가상01', phone: '010-0000-0001', position: '연구원' }).code, 'full', '정원 자동 마감 뒤에는 고침도 같은 답');
    assert.ok(fx.open(F, 'a').apply.full, '화면도 정원 마감(취소 칸만)');
    assert.strictEqual(fx.cancel(F, { name: '가상01', phone: '010-0000-0001' }).code, 'ok');
    assert.strictEqual(fx.apply(F, { name: '가상03', phone: '010-0000-0003' }).code, 'ok');
    const rids = F.H.rows('a_', F.e).map((r) => r.rid);
    F.post({ op: 'purge', e: F.e, kind: 'apply', rids });
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
    assert.strictEqual(fx.apply(F, { name: '가상04', phone: '010-0000-0004' }).code, 'full', '행 삭제로 정원이 늘지 않음');
  });

  t('질문 20 R10 대기자: 정원 뒤 waitlist·순번, 대기자 재제출은 새 사람과 같게 새 순번, 대기자는 유효 신청에 들지 않음', () => {
    const F = fx.setup({ apply: { capacity: 1, on_full: 'waitlist' } });
    assert.strictEqual(fx.apply(F, { name: '가상01', phone: '010-0000-0001' }).code, 'ok');
    const b = fx.apply(F, { name: '가상02', phone: '010-0000-0002' });
    assert.deepStrictEqual([b.ok, b.code, b.wl_no], [true, 'waitlist', 1]);
    assert.strictEqual(fx.apply(F, { name: '가상03', phone: '010-0000-0003' }).wl_no, 2);
    const b2 = fx.apply(F, { name: '가상02', phone: '010-0000-0002', position: '교수' });
    assert.deepStrictEqual([b2.code, b2.wl_no], ['waitlist', 3], '같은 순번을 돌려주면 대기 여부가 드러남(R10)');
    const rows = F.H.rows('a_', F.e);
    assert.deepStrictEqual(rows.map((r) => [r.waitlist, r.wl_no]), [['0', ''], ['1', '1'], ['1', '2'], ['1', '3']]);
    assert.strictEqual(rows[3].root, rows[1].rid, '같은 사람으로 이음');
    const cnt = F.post({ op: 'count', e: F.e });
    assert.deepStrictEqual([cnt.valid, cnt.waitlist], [1, 3]);
  });

  t('R7 건수 상한: max를 넘으면 full(재제출도 셈), 시험 행은 세지 않음', () => {
    const F = fx.setup({ apply: { max: 3 } });
    for (let i = 1; i <= 3; i++) assert.strictEqual(fx.apply(F, { name: '가상0' + i, phone: '010-0000-000' + i }).code, 'ok');
    assert.strictEqual(fx.apply(F, { name: '가상01', phone: '010-0000-0001' }).code, 'full');
    assert.strictEqual(F.H.rows('a_', F.e).length, 3);
    const G = fx.setup({ apply: { max: 1, status: 'test' } });
    for (let i = 1; i <= 3; i++) assert.strictEqual(fx.apply(G, { name: '가상0' + i }).code, 'ok');
    assert.strictEqual(G.post({ op: 'count', e: G.e }).pages.apply.cnt, 0);
  });

  t('R7 분당 상한: 넘으면 busy·행 없음, 다음 분에는 받음', () => {
    const F = fx.setup({ common: { rate_per_min: 2 } });
    F.H.clock.offset = 60000 - (Date.now() % 60000) + 1000;          // 분 경계 직후로 맞춘다
    const ctx = [fx.open(F, 'a'), fx.open(F, 'a'), fx.open(F, 'a')];
    F.H.clock.advance(3500);
    const send = (c, n) => F.H.submit(fx.payloadFor(F, c, { fields: { name: '가상0' + n, affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } }));
    assert.strictEqual(send(ctx[0], 1).code, 'ok');
    assert.strictEqual(send(ctx[1], 2).code, 'ok');
    assert.strictEqual(send(ctx[2], 3).code, 'busy');
    assert.strictEqual(F.H.rows('a_', F.e).length, 2);
    F.H.clock.advance(60000);
    assert.strictEqual(fx.apply(F, { name: '가상03' }).code, 'ok');
  });

  t('R8 렌더 시각 서명: 위조 rs·3초 안(too_fast)·2시간 넘음(stale)·rt 바꿔치기 거부', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    const body = { fields: { name: '가상01', affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } };
    assert.strictEqual(F.H.submit(fx.payloadFor(F, ctx, body)).code, 'too_fast');
    F.H.clock.advance(3500);
    const forged = fx.payloadFor(F, ctx, body); forged.rs = 'A'.repeat(22);
    assert.strictEqual(F.H.submit(forged).code, 'invalid');
    const moved = fx.payloadFor(F, ctx, body); moved.rt = String(Number(ctx.rt.split('.')[0]) - 10000) + '.' + ctx.rt.split('.')[1];
    assert.strictEqual(F.H.submit(moved).code, 'invalid', 'rt를 앞당겨도 서명이 맞지 않음');
    const none = fx.payloadFor(F, ctx, body); delete none.rs;
    assert.strictEqual(F.H.submit(none).code, 'invalid');
    const bare = fx.payloadFor(F, ctx, body); bare.rt = ctx.rt.split('.')[0];
    assert.strictEqual(F.H.submit(bare).code, 'invalid', '무작위 꼬리 없는 rt');
    F.H.clock.advance(2 * 3600e3);
    assert.strictEqual(F.H.submit(fx.payloadFor(F, ctx, body)).code, 'stale');
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
  });

  t('R8 렌더 서명은 다른 종류 화면에 못 씀(e|p에 묶임)', () => {
    const F = fx.setup();
    const a = fx.open(F, 'a'), v = fx.open(F, 'v');
    F.H.clock.advance(3500);
    const p = fx.payloadFor(F, v, { fields: { group: '', answers: { s1: 5, s2: 5 } } });
    p.rt = a.rt; p.rs = a.rs;
    assert.strictEqual(F.H.submit(p).code, 'invalid');
  });

  t('R8 한 번 쓴 (rt, rs)는 다른 sid로 다시 못 씀, 응답의 next로 다음 제출', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(3500);
    const body = (n) => ({ fields: { name: '가상0' + n, affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } });
    const r1 = F.H.submit(fx.payloadFor(F, ctx, body(1)));
    assert.strictEqual(r1.code, 'ok');
    assert.strictEqual(F.H.submit(fx.payloadFor(F, ctx, body(2))).code, 'stale');
    F.H.clock.advance(3500);
    const p = fx.payloadFor(F, ctx, body(2)); p.rt = r1.next.rt; p.rs = r1.next.rs;
    assert.strictEqual(F.H.submit(p).code, 'ok');
  });

  t('R8 같은 ms에 연 두 화면도 (rt, rs)가 달라 둘 다 제출됨', () => {
    const F = fx.setup();
    const a = fx.open(F, 'a'), b = fx.open(F, 'a');
    assert.notStrictEqual(a.rt, b.rt);
    assert.match(a.rt, /^[0-9]{13}\.[0-9a-z]{8}$/);
    F.H.clock.advance(3500);
    const body = (n) => ({ fields: { name: '가상0' + n, affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } });
    assert.strictEqual(F.H.submit(fx.payloadFor(F, a, body(1))).code, 'ok');
    assert.strictEqual(F.H.submit(fx.payloadFor(F, b, body(2))).code, 'ok');
  });

  t('R8 꿀단지: 채우면 성공처럼 답하고 행·카운터 없음', () => {
    const F = fx.setup();
    const r = fx.apply(F, {}, {}, { hp: 'https://spam.example.com' });
    assert.deepStrictEqual([r.ok, r.code], [true, 'ok']);
    assert.match(r.rid6, /^[A-Za-z0-9_-]{6}$/);
    assert.strictEqual(F.H.rows('a_', F.e).length, 0);
    assert.strictEqual(F.post({ op: 'count', e: F.e }).pages.apply.cnt, 0);
  });

  t('R10 응답 같음: 새 접수·같은 사람 고침·취소·명단 밖 취소의 키와 문구가 같음', () => {
    const F = fx.setup();
    const shapes = [fx.apply(F), fx.apply(F, { position: '교수' }), fx.cancel(F), fx.cancel(F, { name: '가상77', phone: '010-0000-0077' }), fx.apply(F, { name: '가상02', phone: '010-0000-0002' })];
    shapes.forEach((s) => assert.deepStrictEqual(strip(s), { ok: true, code: 'ok' }));
    const sizes = new Set(shapes.map((s) => JSON.stringify(Object.keys(s))));
    assert.strictEqual(sizes.size, 1);
  });

  t('제출 본문 200KB 넘음·형식 밖 sid·payload 아님 → invalid', () => {
    const F = fx.setup();
    const ctx = fx.open(F, 'a');
    F.H.clock.advance(3500);
    const big = fx.payloadFor(F, ctx, { fields: { name: '가상01', affiliation: '가상기관', pad: 'x'.repeat(200001) }, consent: { collect: true, abroad: true, age14: true } });
    assert.strictEqual(F.H.submit(big).code, 'invalid');
    const badSid = fx.payloadFor(F, ctx, { fields: { name: '가상01', affiliation: '가상기관' }, consent: { collect: true, abroad: true, age14: true } });
    for (const s of ['short', '-starts-with-dash', 'a'.repeat(65), 'bad sid!x']) { badSid.sid = s; assert.strictEqual(F.H.submit(badSid).code, 'invalid', s); }
    assert.strictEqual(F.H.ctx.submit(null).code, 'invalid');
    assert.strictEqual(F.H.ctx.submit([1]).code, 'invalid');
  });

  t('시험 상태 제출: test=1, 같은 사람 판정·정원·카운터에 들지 않음', () => {
    const F = fx.setup({ apply: { status: 'test', capacity: 1 } });
    fx.apply(F); fx.apply(F);
    const rows = F.H.rows('a_', F.e);
    assert.deepStrictEqual(rows.map((r) => [r.test, r.dedupe, r.supersedes]), [['1', '', ''], ['1', '', '']]);
    const c0 = F.post({ op: 'count', e: F.e }), c = c0.pages.apply;
    assert.deepStrictEqual([c.test_rows, c0.valid, c.cnt, c.last_seq], [2, 0, 0, 2]);
  });
};
