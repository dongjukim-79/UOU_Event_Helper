// 요청함 Code.gs node 시험 실행기. 실행: node backend/tests/gas_fr/run.js [--json] [--list] [--only 이름]
// pytest(tests/test_stage7_gas_fr.py)가 --json으로 부르고 시험마다 결과를 나눠 보인다.
'use strict';
const fs = require('fs');
const path = require('path');

const tests = [];
function t(name, fn) {
  if (tests.some((x) => x.name === name)) throw new Error('시험 이름 중복: ' + name);
  tests.push({ name, fn });
}
for (const f of fs.readdirSync(__dirname).filter((x) => /^test_.*\.js$/.test(x)).sort()) {
  const mod = require(path.join(__dirname, f));
  mod(t);
}

const args = process.argv.slice(2);
if (args.includes('--list')) {
  process.stdout.write(JSON.stringify(tests.map((x) => x.name)));
  process.exit(0);
}
const onlyAt = args.indexOf('--only');
const only = onlyAt >= 0 ? args[onlyAt + 1] : null;
const results = [];
for (const x of tests) {
  if (only && x.name !== only) continue;
  try { x.fn(); results.push({ name: x.name, ok: true }); } catch (e) { results.push({ name: x.name, ok: false, error: String((e && e.stack) || e).slice(0, 2000) }); }
}
if (args.includes('--json')) process.stdout.write(JSON.stringify({ results }));
else {
  for (const r of results) console.log((r.ok ? 'PASS ' : 'FAIL ') + r.name + (r.ok ? '' : '\n  ' + r.error.split('\n').slice(0, 3).join('\n  ')));
  console.log(`${results.filter((r) => r.ok).length}/${results.length} 통과`);
}
process.exit(results.every((r) => r.ok) ? 0 : 1);
