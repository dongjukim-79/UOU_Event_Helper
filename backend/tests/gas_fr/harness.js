// 요청함 Apps Script(backend/app/feedback/gas/Code.gs)를 node vm에서 돌리는 가짜 — 5단계 하네스(tests/gas/harness.js)의
// 시트·속성·캐시·잠금 흉내를 요청함에 필요한 만큼만 옮겼다. 문서 서술(속성 9KB·전체 500KB, 캐시 만료, tryLock 반환값,
// setValues, ' 접두 글자 강제)을 흉내 낸 것이라 실제 동작과 다를 수 있다 — 실제 배포 확인은 사용자 확인 절차(M-1).
// 지어낸 값만 쓴다. 네트워크를 열지 않는다.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const crypto = require('crypto');

const GAS = path.resolve(__dirname, '..', '..', 'app', 'feedback', 'gas');
const PROP_VALUE_MAX = 9 * 1024;
const PROP_TOTAL_MAX = 500 * 1024;
const CELL_MAX = 50000;
const FORMULA_HEADS = '=+-@＝＋－＠';

const bytesSigned = (buf) => Array.from(buf, (b) => (b > 127 ? b - 256 : b));
const toBuf = (x) => (Array.isArray(x) ? Buffer.from(x.map((b) => b & 255)) : Buffer.from(String(x), 'utf8'));
const utf8Len = (s) => Buffer.byteLength(String(s), 'utf8');

function makeSheet(name, rec) {
  const rows = [];
  const sh = {
    _rows: rows, _name: name, _maxRows: 1000, _maxCols: 26, _formats: [], _frozen: 0,
    getName: () => name,
    getLastRow: () => rows.length,
    getMaxRows: () => sh._maxRows,
    getMaxColumns: () => sh._maxCols,
    setFrozenRows(n) { sh._frozen = n; },
    insertRowsAfter(after, n) { sh._maxRows += n; },
    deleteRow(r) { if (r < 1 || r > rows.length) throw new Error('row out of range'); rec.deleteRow++; rows.splice(r - 1, 1); },
    getRange(r, c, nr = 1, nc = 1) {
      if (r < 1 || c < 1 || nr < 1 || nc < 1 || r + nr - 1 > sh._maxRows) throw new Error('Range out of bounds');
      return {
        getValues: () => Array.from({ length: nr }, (_, i) => Array.from({ length: nc }, (_, j) => {
          const row = rows[r - 1 + i];
          const v = row ? row[c - 1 + j] : undefined;
          return v === undefined ? '' : v;
        })),
        setValues: (vals) => {
          if (!Array.isArray(vals) || vals.length !== nr || vals.some((row) => !Array.isArray(row) || row.length !== nc)) throw new Error('The number of rows or columns in the data does not match the range');
          vals.forEach((row, i) => {
            const target = (rows[r - 1 + i] = rows[r - 1 + i] || []);
            row.forEach((v, j) => {
              rec.raw.push(v);
              let s = v === null || v === undefined ? '' : v;
              if (typeof s === 'string') {
                if (s.length > CELL_MAX) throw new Error('Your input contains more than the maximum of 50000 characters in a single cell.');
                if (s.startsWith("'")) s = s.slice(1);                       // 시트처럼 ' 는 글자 강제 표시로 빠진다
                else {
                  const t = s.replace(/^\s+/, '');
                  if ((t && FORMULA_HEADS.includes(t[0])) || /^[\t\r\n]/.test(s)) { rec.formulas.push(s); s = '#FORMULA:' + s; }
                }
              }
              target[c - 1 + j] = s;
            });
          });
        },
        setNumberFormat: (f) => { sh._formats.push([r, c, nr, nc, f]); },
      };
    },
  };
  return sh;
}

function create(opts = {}) {
  const clock = { offset: 0, advance(ms) { this.offset += ms; } };
  const RealDate = Date;
  class FakeDate extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(RealDate.now() + clock.offset); }
    static now() { return RealDate.now() + clock.offset; }
  }
  const props = new Map(Object.entries(opts.props || {}));
  const sheets = new Map();
  const cache = new Map();
  const lock = { held: false, failNext: 0, calls: 0, released: 0, releaseUnheld: 0 };
  const rec = { raw: [], formulas: [], flush: 0, logs: [], deleteRow: 0 };
  const triggers = [];
  const propTotal = () => [...props].reduce((a, [k, v]) => a + utf8Len(k) + utf8Len(v), 0);

  const g = {
    console: { log: (...a) => rec.logs.push(a.join(' ')), error: (...a) => rec.logs.push(a.join(' ')), warn: (...a) => rec.logs.push(a.join(' ')), info: (...a) => rec.logs.push(a.join(' ')) },
    JSON, Math, Date: FakeDate, String, Number, Array, Object, RegExp, Error, parseInt, parseFloat, isNaN, Boolean,
    PropertiesService: {
      getScriptProperties: () => ({
        getProperty: (k) => (props.has(k) ? props.get(k) : null),
        setProperty: (k, v) => {
          if (utf8Len(v) > PROP_VALUE_MAX) throw new Error('Argument too large: value');
          const before = props.get(k);
          props.set(k, String(v));
          if (propTotal() > PROP_TOTAL_MAX) { if (before === undefined) props.delete(k); else props.set(k, before); throw new Error('You have exceeded the property storage quota.'); }
        },
        deleteProperty: (k) => { props.delete(k); },
        getProperties: () => Object.fromEntries(props),
      }),
    },
    CacheService: {
      getScriptCache: () => ({
        get: (k) => { const x = cache.get(k); if (!x) return null; if (x.exp <= FakeDate.now()) { cache.delete(k); return null; } return x.v; },
        put: (k, v, ttl = 600) => { cache.set(k, { v: String(v), exp: FakeDate.now() + Math.min(21600, ttl) * 1000 }); },
        remove: (k) => cache.delete(k),
      }),
    },
    LockService: {
      getScriptLock: () => ({
        tryLock: () => { lock.calls++; if (lock.failNext > 0) { lock.failNext--; return false; } if (lock.held) return false; lock.held = true; return true; },
        releaseLock: () => { if (lock.held) lock.released++; else lock.releaseUnheld++; lock.held = false; },
        hasLock: () => lock.held,
      }),
    },
    SpreadsheetApp: {
      getActiveSpreadsheet: () => ({
        getSheetByName: (n) => sheets.get(n) || null,
        insertSheet: (n) => { if (sheets.has(n)) throw new Error('A sheet with the name "' + n + '" already exists.'); const s = makeSheet(n, rec); sheets.set(n, s); return s; },
        getSheets: () => [...sheets.values()],
      }),
      flush: () => { rec.flush++; },
    },
    Utilities: {
      computeDigest: (_alg, s) => bytesSigned(crypto.createHash('sha256').update(toBuf(s)).digest()),
      DigestAlgorithm: { SHA_256: 'SHA_256' }, Charset: { UTF_8: 'UTF_8' },
      base64EncodeWebSafe: (b) => toBuf(b).toString('base64').replace(/\+/g, '-').replace(/\//g, '_'),
      newBlob: (s) => ({ getBytes: () => bytesSigned(Buffer.from(String(s), 'utf8')) }),
      getUuid: () => crypto.randomUUID(),
    },
    ContentService: {
      MimeType: { JSON: 'application/json' },
      createTextOutput: (t) => ({ _text: t, _mime: 'text/plain', setMimeType(m) { this._mime = m; return this; }, getContent() { return this._text; } }),
    },
    Session: { getScriptTimeZone: () => (opts.tz === undefined ? 'Asia/Seoul' : opts.tz) },
    ScriptApp: {
      getProjectTriggers: () => triggers.map((x) => ({ getHandlerFunction: () => x.fn, _t: x })),
      newTrigger: (fn) => {
        const t = { fn, kind: null, days: null, hour: null };
        const b = { timeBased: () => { t.kind = 'time'; return b; }, everyDays: (n) => { t.days = n; return b; }, atHour: (h) => { t.hour = h; return b; }, create: () => { triggers.push(t); return t; } };
        return b;
      },
    },
    Logger: { log: (...a) => rec.logs.push(a.join(' ')) },
  };
  const ctx = vm.createContext(g);
  vm.runInContext(fs.readFileSync(path.join(GAS, 'Code.gs'), 'utf8'), ctx, { filename: 'Code.gs' });
  const H = {
    ctx, props, sheets, cache, lock, rec, clock, triggers,
    raw(body, parameter) { return ctx.doPost({ postData: { contents: body }, parameter: parameter || {} }).getContent(); },
    post(body, parameter) { return JSON.parse(H.raw(typeof body === 'string' ? body : JSON.stringify(body), parameter)); },
    rows(tab) {
      const sh = sheets.get(tab || 'requests');
      if (!sh) return [];
      const [head, ...rest] = sh._rows;
      return rest.map((r) => Object.fromEntries(head.map((h, i) => [h, r[i]])));
    },
  };
  return H;
}

// ---- 로컬 앱 쪽 규칙(파이썬 app/feedback/gas/__init__.py와 같은 식) ------------------------------------------
const b64u = (buf) => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const newToken = (bytes = 16) => b64u(crypto.randomBytes(bytes));
const tokenHash = (t) => crypto.createHash('sha256').update(t, 'utf8').digest('hex');

module.exports = { create, newToken, tokenHash, b64u, GAS };
