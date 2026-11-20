// 주차 엔진 래퍼(docs/stage3-design.md 4-2). 엔진(nicepark.js)은 고치지 않고 이 파일이 감싸 부른다.
//
// 실행: <node> parking-run.mjs   (인자 없음 — 셸을 쓰지 않고 인자 배열로 띄운다)
//   env  PARKING_ENGINE   = <engine_dir>/automation/nicepark.js   (필수)
//        PARKING_DATA_DIR = <앱 데이터>/parking   (엔진의 auth.json 위치. 엔진이 import 때 읽는다)
//        PARKING_JOURNAL  = <행사 폴더>/private/parking/runs/<run_id>.jsonl   (run 모드만)
//        PLAYWRIGHT_BROWSERS_PATH = <resources>/pw-browsers   (Electron 설치본일 때만)
// stdin 첫 줄 JSON {"mode":"run"|"login"|"check","baseUrl","headless","discount","plates":[…],"credentials":{id,pw}}
//       이후 제어 줄 {"type":"cancel"}. stdin EOF도 취소로 본다(백엔드가 죽음).
// stdout JSONL(한 줄 = 한 사건, seq 증가): hello · check · log · result · report · error
// 종료 코드: 0 완료 · 1 기타 · 2 로그인 실패(login_failed·login_timeout·session_lost) · 3 입력 오류
//            · 4 브라우저 없음 · 130 취소
//
// 지키는 것
// - 자격증명은 stdin으로만 받는다(명령줄·환경변수는 프로세스 목록에 보인다).
// - 결과는 index로만 알린다. 번호판 원문을 내보내지 않고, log·reason의 번호판 꼴은 [차량]으로 가린다.
// - result 줄은 저널 파일에 먼저 쓰고 fsync한 뒤 stdout에 쓴다("할인 적용됐는데 기록 없음" 방지).
// - 취소는 다음 onResult 경계에서 결과를 다 쓴 뒤 끝난다. onResult는 절대 던지지 않는다(엔진 이중 기록 방지).
// - 끝낼 때는 마지막 write의 콜백을 기다린 뒤 종료한다(바로 exit하면 느린 읽는 쪽에 마지막 줄이 사라진다).
// - 래퍼는 'playwright'를 import하지 않는다. 확인이 필요하면 엔진 위치 기준 createRequire로 푼다.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import readline from 'node:readline';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const ENGINE = process.env.PARKING_ENGINE || '';
const JOURNAL = process.env.PARKING_JOURNAL || '';
const STATUSES = new Set(['success', 'notfound', 'ambiguous', 'fail']);
const PLATE_FORM = /^[0-9]{1,3}[가-힣][0-9]{4}$/;
// 지역명 붙은 옛 꼴을 먼저, 그다음 엔진의 번호판 정규식과 같은 범위(앞 숫자 1~3자리)
const OLD_PLATE = /[가-힣]{2}\s?\d{1,2}\s?[가-힣]\s?\d{4}(?!\d)/g;
const PLATE = /(?<!\d)\d{1,3}\s?[가-힣]\s?\d{4}(?!\d)/g;
// 반복 중 세션 끊김으로 보는 실패 사유(추정 규칙, 4-2): 셀렉터 대기 시간 초과·로그인 화면
const SESSION_RE = /TimeoutError|Timeout \d+ms exceeded|waiting for|로그인|login/i;
const BROWSER_RE = /Executable doesn't exist|browserType\.launch|playwright install/i;
const MAX_TEXT = 2000;

let seq = 0;
let outBroken = false;
let finishing = false;
let cancelRequested = false;
let stdinClosed = false;
let mode = null;

function mask(text) {
  return String(text ?? '').replace(OLD_PLATE, '[차량]').replace(PLATE, '[차량]').slice(0, MAX_TEXT);
}

process.stdout.on('error', () => { outBroken = true; });

// 한 줄 쓰기. 콜백(커널에 넘어감)까지 기다리는 Promise를 돌려준다. EPIPE면 표시만 세운다.
function emit(type, fields = {}) {
  const line = JSON.stringify({ type, seq: seq++, ...fields }) + '\n';
  if (outBroken) return Promise.resolve();
  return new Promise((resolve) => {
    try {
      process.stdout.write(line, (err) => { if (err) outBroken = true; resolve(); });
    } catch {
      outBroken = true;
      resolve();
    }
  });
}

let journalFd = null;
function journal(obj) {
  if (!JOURNAL) return;
  try {
    if (journalFd === null) journalFd = fs.openSync(JOURNAL, 'a');
    fs.writeSync(journalFd, JSON.stringify(obj) + '\n');
    fs.fsyncSync(journalFd);
  } catch (e) {
    try { process.stderr.write(`저널을 쓰지 못했습니다: ${e && e.code ? e.code : 'error'}\n`); } catch { /* 무시 */ }
  }
}

// 끝내기: 마지막 줄의 콜백까지 기다린 뒤 종료한다. 이 Promise는 돌아오지 않는다(엔진 반복을 멈춘다).
async function finish(code, error) {
  if (finishing) return new Promise(() => {});
  finishing = true;
  // boundary: 차량 하나를 처리하는 도중이 아니라 경계(반복 전·결과를 다 쓴 뒤)에서 끝났는가.
  // 처리 도중에 날 수 있는 것은 잡히지 않은 예외(uncaught)뿐이다 — 엔진은 차량별 오류를 잡아 onResult로 알리고,
  // runRegistration이 던지는 것은 반복 전(브라우저·로그인)이거나 결과를 쓴 뒤(재동기화)다.
  const boundary = !(error && error.uncaught);
  if (error) await emit('error', { code: error.code, message: mask(error.message), boundary });
  // 저널 끝 표시: 백엔드가 죽은 뒤 저널을 맞출 때 '진행 중이던 한 대'가 있었는지 가른다(records.reconcile)
  if (mode === 'run') journal({ type: 'end', code: error ? error.code : 'ok', boundary, at: new Date().toISOString() });
  process.exitCode = code;
  try { if (journalFd !== null) fs.closeSync(journalFd); } catch { /* 무시 */ }
  // 엔진이 남긴 브라우저 핸들·열린 stdin 때문에 자연 종료가 안 되므로, 다 비운 뒤 직접 끝낸다
  // (Playwright가 process 'exit'에서 Chromium을 정리한다).
  process.exit(code);
  return new Promise(() => {});
}

function isTimeout(e) {
  return (e && e.name === 'TimeoutError') || /Timeout \d+ms exceeded|TimeoutError/.test(String(e && e.message));
}

function classifyLoginMessage(message) {
  if (BROWSER_RE.test(message)) {
    return { code: 'browser_missing', exit: 4,
      message: '브라우저(Chromium)를 찾지 못했습니다: ' + message };
  }
  if (/Timeout \d+ms exceeded|TimeoutError|waitForSelector/.test(message)) {
    return { code: 'login_timeout', exit: 2,
      message: '로그인 확인 시간이 지났습니다. 비밀번호 만료·오류일 수 있습니다. nicepark 사이트에 직접 로그인해 확인하세요.' };
  }
  return { code: 'login_failed', exit: 2, message: '로그인하지 못했습니다: ' + message };
}

process.on('uncaughtException', (e) => {
  finish(1, { code: 'internal', message: '래퍼 오류: ' + (e && e.message), uncaught: true });
});
process.on('unhandledRejection', (e) => {
  finish(1, { code: 'internal', message: '래퍼 오류: ' + (e && e.message), uncaught: true });
});

// ---- stdin --------------------------------------------------------------------
let resolveConfig;
const configReady = new Promise((r) => { resolveConfig = r; });
let config;   // undefined = 아직, null = 받지 못함

function requestCancel() {
  if (cancelRequested) return;
  cancelRequested = true;
  // 로그인 모드에는 할인 적용이 없으므로 바로 끝낸다. run 모드는 다음 onResult 경계에서 끝난다.
  if (mode === 'login') finish(130, { code: 'cancelled', message: '세션 만들기를 취소했습니다' });
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  if (config === undefined) {
    try { config = JSON.parse(line); } catch { config = null; }
    resolveConfig(config);
    return;
  }
  try {
    const c = JSON.parse(line);
    if (c && c.type === 'cancel') requestCancel();
  } catch { /* 모르는 줄은 무시 */ }
});
rl.on('close', () => {
  stdinClosed = true;
  if (config === undefined) { config = null; resolveConfig(null); return; }
  if (mode === 'run' || mode === 'login') requestCancel();   // EOF = 백엔드가 죽음 → 취소와 같은 경로
});

// ---- 시작 ---------------------------------------------------------------------
function engineInfo() {
  const info = { engine_sha256: '', engine_version: '', playwright: '', node: process.version };
  try { info.engine_sha256 = crypto.createHash('sha256').update(fs.readFileSync(ENGINE)).digest('hex'); } catch { /* 없음 */ }
  try {
    const pkg = JSON.parse(fs.readFileSync(path.resolve(path.dirname(ENGINE), '..', 'package.json'), 'utf8'));
    info.engine_version = String(pkg.version || '');
  } catch { /* 없음 */ }
  try {
    // 엔진 위치 기준으로 푼다 — 래퍼 폴더에는 playwright가 없다
    info.playwright = String(createRequire(ENGINE)('playwright/package.json').version || '');
  } catch { /* 없음 */ }
  return info;
}

function chromiumPresent() {
  try {
    const pw = createRequire(ENGINE)('playwright');
    const exe = pw.chromium.executablePath();
    return Boolean(exe) && fs.existsSync(exe);
  } catch {
    return false;
  }
}

async function main() {
  const cfg = await configReady;
  if (!cfg || typeof cfg !== 'object') {
    return finish(3, { code: 'bad_input', message: '입력 JSON을 읽지 못했습니다' });
  }
  mode = cfg.mode;
  if (!['run', 'login', 'check'].includes(mode)) {
    return finish(3, { code: 'bad_input', message: '알 수 없는 실행 방식입니다' });
  }
  if (!ENGINE || !fs.existsSync(ENGINE)) {
    return finish(3, { code: 'bad_input', message: '주차 엔진 파일(automation/nicepark.js)을 찾지 못했습니다' });
  }
  await emit('hello', engineInfo());
  // 설정 줄 바로 뒤에 stdin이 닫혔으면(백엔드가 죽음) run·login은 취소로 본다. check는 상관없다.
  if (stdinClosed && (mode === 'run' || mode === 'login')) requestCancel();

  let engine;
  try {
    engine = await import(pathToFileURL(ENGINE).href);
  } catch (e) {
    const msg = String(e && e.message);
    return finish(1, { code: 'internal', message: '엔진을 불러오지 못했습니다: ' + msg });
  }

  if (mode === 'check') {
    await emit('check', {
      exports: Object.keys(engine).sort(),
      discounts: Object.keys(engine.DISCOUNTS || {}),
      chromium: chromiumPresent(),
      session: typeof engine.hasSession === 'function' ? Boolean(engine.hasSession()) : false,
    });
    return finish(0);
  }

  const credentials = cfg.credentials && typeof cfg.credentials === 'object'
    ? { id: String(cfg.credentials.id || ''), pw: String(cfg.credentials.pw || '') } : undefined;
  const baseUrl = String(cfg.baseUrl || '');
  const onLog = (m) => { emit('log', { msg: mask(m) }); };

  if (mode === 'login') {
    if (!credentials || !credentials.id || !credentials.pw) {
      return finish(3, { code: 'bad_input', message: '주차 계정이 저장돼 있지 않습니다' });
    }
    let r;
    try {
      r = await engine.loginAndSaveSession({ credentials, baseUrl, headless: cfg.headless === true, onLog });
    } catch (e) {
      r = { ok: false, message: String(e && e.message) };
    }
    if (r && r.ok) {
      await emit('report', { ok: true, message: mask(r.message || '') });
      return finish(0);
    }
    const c = classifyLoginMessage(String((r && r.message) || ''));
    await emit('report', { ok: false, message: mask((r && r.message) || '') });
    return finish(c.exit, c);
  }

  // ---- run ----
  // 전각 숫자(１２가３４５６) 등은 NFKC로 바꾼 뒤 본다 — 백엔드(app.privacy.patterns.extract_plate)와 같은 판정
  const plates = Array.isArray(cfg.plates)
    ? cfg.plates.map((p) => (typeof p === 'string' ? p.normalize('NFKC') : p)) : cfg.plates;
  if (!Array.isArray(plates) || plates.length === 0
      || !plates.every((p) => typeof p === 'string' && PLATE_FORM.test(p))) {
    return finish(3, { code: 'bad_input', message: '차량번호 목록이 비었거나 형식이 아닙니다' });
  }
  const discount = String(cfg.discount || '');
  if (!engine.DISCOUNTS || !Object.prototype.hasOwnProperty.call(engine.DISCOUNTS, discount)) {
    return finish(3, { code: 'bad_input', message: '엔진이 모르는 할인 종류입니다' });
  }

  const seen = new Set();
  let consecutive = 0;
  const onResult = async (r) => {
    try {
      if (finishing) return new Promise(() => {});
      const index = Number(r && r.index);
      if (!Number.isInteger(index) || index < 0 || index >= plates.length || seen.has(index)) return;
      seen.add(index);
      const status = STATUSES.has(r.status) ? r.status : 'fail';
      const rec = { index, total: plates.length, status, reason: mask((r && r.reason) || '') };
      journal({ type: 'result', ...rec, at: new Date().toISOString() });   // 디스크가 먼저
      await emit('result', rec);
      if (status === 'fail' && SESSION_RE.test(String((r && r.reason) || ''))) consecutive += 1;
      else consecutive = 0;
      if (consecutive >= 2) {
        return finish(2, { code: 'session_lost',
          message: '주차 세션이 끊긴 것 같습니다. 설정 > 주차에서 세션을 다시 만든 뒤 이어서 실행하세요.' });
      }
      if (cancelRequested) {
        return finish(130, { code: 'cancelled', message: '등록을 중지했습니다' });
      }
    } catch {
      // 절대 던지지 않는다 — 던지면 엔진이 같은 차량을 fail로 한 번 더 기록한다
    }
    return undefined;
  };

  let res;
  try {
    res = await engine.runRegistration({
      plates, discount, headless: cfg.headless !== false, credentials, baseUrl, onLog, onResult,
    });
  } catch (e) {
    const msg = String(e && e.message);
    if (BROWSER_RE.test(msg)) {
      return finish(4, { code: 'browser_missing', message: '브라우저(Chromium)를 찾지 못했습니다: ' + msg });
    }
    if (seen.size === 0 && isTimeout(e)) {
      return finish(2, classifyLoginMessage(msg));
    }
    return finish(1, { code: 'internal', message: '등록 중 오류가 났습니다: ' + msg });
  }
  const results = Array.isArray(res && res.results) ? res.results : [];
  if (seen.size === 0 && results.length === 0 && Number(res && res.fail) === plates.length) {
    return finish(2, { code: 'login_failed',
      message: '로그인 화면을 확인하지 못해 등록하지 못했습니다. 설정 > 주차에서 세션을 다시 만드세요.' });
  }
  await emit('report', {
    total: Number(res && res.total) || plates.length,
    success: Number(res && res.success) || 0,
    fail: Number(res && res.fail) || 0,
    elapsedMs: Number(res && res.elapsedMs) || 0,
    avgSec: Number(res && res.avgSec) || 0,
  });
  return finish(0);
}

main();
