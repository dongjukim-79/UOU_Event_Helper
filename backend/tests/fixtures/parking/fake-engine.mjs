// 시험용 가짜 주차 엔진 — 실제 nicepark.js와 같은 내보내기 모양, 브라우저·접속 없음.
// 시험이 임시 폴더에 '<root>/automation/nicepark.js'로 복사해 쓴다(옆에 가짜 playwright 패키지).
// 값은 모두 지어낸 것이다. 결과는 번호판 가운데 글자로 정한다:
//   가 success · 나 notfound · 다 ambiguous(사유에 제3자 번호판) · 라 fail(알림)
//   마 fail(셀렉터 시간 초과 — 연속 2건이면 래퍼가 session_lost) · 바 FAKE_PARKING_DELAY_MS 뒤 success
//   자 끝나지 않음(취소에도 반응 없음 — 강제 종료 시험)
// 계정 id로 로그인 경로를 고른다: timeout(TimeoutError) · noform(results 없음) · nobrowser(브라우저 없음)
// FAKE_PARKING_NOISE=n 이면 차량마다 1KB 로그를 n줄 낸다(느린 읽는 쪽 시험).
import { chromium } from 'playwright';   // 엔진 파일 위치 기준으로 풀려야 한다
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DATA_DIR = process.env.PARKING_DATA_DIR || path.resolve(__dirname, '../data');
const AUTH_PATH = path.join(DATA_DIR, 'auth.json');
const noop = () => {};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export const DISCOUNTS = {
  '1시간 무료': { match: '1시간' },
  '10시간 유료': { match: '10시간' },
};

export function last4(plate) {
  const d = String(plate).replace(/\D/g, '');
  return d.slice(-4);
}

export function hasSession() { return fs.existsSync(AUTH_PATH); }

export function clearSession() {
  if (fs.existsSync(AUTH_PATH)) { fs.unlinkSync(AUTH_PATH); return true; }
  return false;
}

export async function loginAndSaveSession({ credentials, baseUrl, headless = true, onLog = noop } = {}) {
  if (!credentials?.id || !credentials?.pw) return { ok: false, message: '로그인 정보가 비어 있습니다.' };
  if (credentials.id === 'timeout') {
    return { ok: false, message: "page.waitForSelector: Timeout 15000ms exceeded." };
  }
  if (credentials.id === 'slowlogin') await sleep(60000);
  fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.writeFileSync(AUTH_PATH, JSON.stringify({ cookies: [], origins: [] }));
  onLog(`접속: ${baseUrl} (headless=${headless})`);
  return { ok: true, message: '로그인 세션 저장 완료' };
}

async function registerOne(plate) {
  const delay = Number(process.env.FAKE_PARKING_DELAY_MS || 0);
  const mid = (String(plate).match(/[가-힣]/) || [''])[0];
  const l4 = last4(plate);
  switch (mid) {
    case '가': return { status: 'success' };
    case '나': return { status: 'notfound', reason: '검색 결과 없음' };
    case '다': return { status: 'ambiguous', reason: `동일 4자리 2건 [${plate}, 서울1다${l4}, 7다 ${l4}]` };
    case '라': return { status: 'fail', reason: '알림: 처리 실패' };
    case '마': {
      const e = new Error(`page.waitForSelector: Timeout 5000ms exceeded.\nwaiting for locator('#search') ${plate}`);
      e.name = 'TimeoutError';
      throw e;
    }
    case '바': await sleep(delay); return { status: 'success' };
    case '자': await new Promise(() => {}); return { status: 'fail' };
    default: return { status: 'fail', reason: '모르는 꼴' };
  }
}

export async function runRegistration({
  plates, discount, headless = true, credentials, baseUrl, onLog = noop, onResult = noop,
}) {
  const results = [];
  const id = credentials?.id || '';
  onLog(`대상 ${plates.length}대 / 할인: ${discount} / headless=${headless} / ${baseUrl}`);
  if (id === 'nobrowser') {
    throw new Error("browserType.launch: Executable doesn't exist at /nowhere/chrome");
  }
  await chromium.launch({ headless });
  if (id === 'timeout') {
    const e = new Error("page.waitForSelector: Timeout 15000ms exceeded.\nwaiting for locator('#logout') to be visible");
    e.name = 'TimeoutError';
    throw e;
  }
  if (id === 'noform') return { total: plates.length, success: 0, fail: plates.length, results: [] };
  fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.writeFileSync(AUTH_PATH, JSON.stringify({ cookies: [], origins: [] }));   // 엔진처럼 세션을 덮어쓴다
  const noise = Number(process.env.FAKE_PARKING_NOISE || 0);
  const started = Date.now();
  for (let i = 0; i < plates.length; i++) {
    const plate = plates[i];
    for (let k = 0; k < noise; k++) onLog(`잡음 ${k} ${plate} ` + 'ㅁ'.repeat(330));
    try {
      const r = await registerOne(plate);
      results.push({ plate, ...r });
      onLog(`[${i + 1}/${plates.length}] ${plate} → ${r.status}${r.reason ? ' (' + r.reason + ')' : ''}`);
      await onResult({ plate, ...r, index: i, total: plates.length });
    } catch (err) {
      results.push({ plate, status: 'fail', reason: err.message });
      onLog(`[${i + 1}/${plates.length}] ${plate} → 오류: ${err.message}`);
      await onResult({ plate, status: 'fail', reason: err.message, index: i, total: plates.length });
    }
  }
  const success = results.filter((r) => r.status === 'success').length;
  const elapsedMs = Date.now() - started;
  return { total: plates.length, success, fail: results.length - success, results,
    elapsed: `${elapsedMs}ms`, elapsedMs, avgSec: 0 };
}
