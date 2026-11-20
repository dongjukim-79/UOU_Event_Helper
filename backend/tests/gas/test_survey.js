// 만족도(v): 4-4 척도·주관식·낮은 점수 이유, 익명(같은 사람 판정 없음), 3-3
'use strict';
const assert = require('assert');
const fx = require('./fixtures');

module.exports = (t) => {
  t('만족도: 정상 접수 → answers JSON(문항 id → 값), 이름·연락처 칸 없음', () => {
    const F = fx.setup();
    const r = fx.survey(F, { s1: 5, s2: 4, s3: '토론', t1: '가상 의견\n둘째 줄', t2: '' }, '교직원');
    assert.strictEqual(r.code, 'ok', JSON.stringify(r));
    const x = F.H.rows('v_', F.e)[0];
    assert.deepStrictEqual(Object.keys(x), F.H.cols('survey'));
    assert.deepStrictEqual(JSON.parse(x.answers), { s1: 5, s2: 4, s3: '토론', t1: '가상 의견\n둘째 줄' });
    assert.deepStrictEqual([x.group, x.test, x.consent_version], ['교직원', '0', 'c0ffee14']);
  });

  t('만족도: 척도 1~5 정수만·빠지면 거부, 모르는 문항 id·선택지 밖 값·주관식 1,001자·모르는 소속 구분 거부', () => {
    const F = fx.setup();
    const bad = [{ s1: 6, s2: 4 }, { s1: 0, s2: 4 }, { s1: '5', s2: 4 }, { s1: 4.5, s2: 4 }, { s2: 4 }, { s1: 5, s2: 4, s9: 1 },
      { s1: 5, s2: 4, s3: '강연' }, { s1: 5, s2: 4, t1: 'a'.repeat(1001) }];
    for (const a of bad) assert.deepStrictEqual([fx.survey(F, a).code], ['input'], JSON.stringify(a).slice(0, 60));
    assert.strictEqual(fx.survey(F, { s1: 5, s2: 4 }, '외계인').field, 'group');
    assert.strictEqual(F.H.rows('v_', F.e).length, 0);
  });

  t('만족도: 낮은 점수 이유는 low_reason 문항이 2 이하일 때만 저장', () => {
    const F = fx.setup();
    fx.survey(F, { s1: 2, s2: 4, why_s1: '가상 이유' });
    fx.survey(F, { s1: 4, s2: 4, why_s1: '가상 이유' });
    assert.strictEqual(fx.survey(F, { s1: 2, s2: 4, why_s2: 'x' }).code, 'input', 'low_reason 아닌 문항의 이유 칸 없음');
    const rows = F.H.rows('v_', F.e).map((r) => JSON.parse(r.answers));
    assert.deepStrictEqual(rows, [{ s1: 2, s2: 4, why_s1: '가상 이유' }, { s1: 4, s2: 4 }]);
  });

  t('만족도 익명: 같은 내용을 여러 번 내도 같은 사람 판정 없이 모두 기록(dedupe 열 없음), sid 재전송만 거름', () => {
    const F = fx.setup();
    fx.survey(F); fx.survey(F);
    assert.strictEqual(F.H.rows('v_', F.e).length, 2);
    assert.ok(!F.H.ctx.COLS.survey.includes('dedupe') && !F.H.ctx.COLS.survey.includes('name'));
    const ctx = fx.open(F, 'v');
    F.H.clock.advance(3500);
    const p = fx.payloadFor(F, ctx, { fields: { group: '', answers: { s1: 3, s2: 3 } } });
    F.H.submit(p);
    assert.strictEqual(F.H.submit(p).code, 'resent');
    assert.strictEqual(F.H.rows('v_', F.e).length, 3);
  });

  t('만족도 화면 맥락: 라벨 세트(동의형·만족형)와 값 방향(1=부정 … 5=긍정)', () => {
    const F = fx.setup({ survey: { label_set: 'satisfy' } });
    const ctx = fx.open(F, 'v');
    assert.deepStrictEqual(ctx.survey.labels, ['매우 불만족', '불만족', '보통', '만족', '매우 만족']);
    assert.deepStrictEqual(ctx.survey.questions.map((q) => q.id), ['s1', 's2', 's3', 't1', 't2']);
    const G = fx.setup();
    assert.strictEqual(fx.open(G, 'v').survey.labels[4], '매우 그렇다');
  });

  t('만족도 설정: 문항 0개·61개·형식 밖 id·고르기 선택지 없음은 bad_request', () => {
    const F = fx.setup();
    const send = (qs) => F.config('survey', F.page.survey(), qs);
    assert.strictEqual(send([]).field, 'questions');
    assert.strictEqual(send(Array.from({ length: 61 }, (_, i) => ({ id: 's' + i, kind: 'scale5', label: '가' }))).field, 'questions');
    assert.strictEqual(send([{ id: 'S1', kind: 'scale5', label: '가' }]).field, 'questions.id');
    assert.strictEqual(send([{ id: 'c1', kind: 'scale5', label: '가' }]).field, 'questions.id', '문항 id는 s·t(contracts.SurveyQuestion)');
    assert.strictEqual(send([{ id: 's1', kind: 'choice', label: '가', options: [] }]).field, 'questions.options');
    assert.strictEqual(send([{ id: 's1', kind: 'stars', label: '가' }]).field, 'questions.kind');
  });
};
